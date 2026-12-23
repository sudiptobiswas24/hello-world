"""
The input-tax-credit ledger: for each purchase document, the month its credit was claimed in.

A bill's credit is claimed in one GSTR-3B and only one. Which one is a fact of the filing, not
something a later compile works out again (mistake 4): when a GSTR-3B's filing is recorded, every
document whose credit that return claimed is written here (CreditClaim) with the figures claimed. A
later compile of that month reads them back; a later month's leaves them out.

A document not yet claimed is claimed in the first month it may be whose GSTR-3B is still open:
- its own month (the month its return reports it in, which for a bill keyed after that month's
  return was filed is the month it was booked: Bill.reported_in, O727);
- never before the month its supplier's invoice shows in GSTR-2B (s.16(2)(aa), O534; see `credit`);
- and, if that month's return was filed without it, the first month after whose return is not.

A month filed before this ledger existed kept its figures without a ledger beside them: a document
posted before that filing was recorded was claimed there by the rule then (its own month), and is not
claimed again; one posted after it was missed there, and is claimed now.
"""

from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models

from apps.core.models import AuditModel

ZERO = Decimal("0")
HEADS = ("igst", "cgst", "sgst", "cess")
TABLES = [("4A1", "4(A)(1) import of goods"), ("4A5", "4(A)(5) all other credit")]


class CreditClaim(AuditModel):
    """
    One purchase document's credit as a filed GSTR-3B claimed it: the month, the table, the figures.
    Written when the filing is recorded (record_claims), never edited or deleted: a filed return is
    corrected in a later one.
    """

    bill = models.OneToOneField("purchasing.Bill", on_delete=models.PROTECT, related_name="credit_claim",
                                editable=False)
    filing = models.ForeignKey("accounting.GstReturnFiled", on_delete=models.PROTECT,
                               related_name="credit_claims", editable=False)
    period = models.CharField(max_length=7, editable=False, help_text="YYYY-MM: the GSTR-3B that claimed it.")
    table = models.CharField(max_length=4, choices=TABLES, default="4A5", editable=False)
    igst = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    cgst = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    sgst = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    cess = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)

    class Meta:
        ordering = ["period", "bill_id"]
        verbose_name = "input tax credit claimed"

    def __str__(self):
        return f"{self.bill} claimed in {self.period}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("Credit claimed in a filed return is kept as claimed; correct it in a later return.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Credit claimed in a filed return is kept as claimed; correct it in a later return.")

    def figures(self):
        return {head: getattr(self, head) for head in HEADS}


def next_period(period):
    year, month = int(period[:4]), int(period[5:])
    return f"{year + month // 12}-{month % 12 + 1:02d}"


def reported_period(document):
    """The month whose return reports `document`: kept at posting (O727), or its own date's for one posted before."""
    return getattr(document.source, "reported_in", "") or f"{document.date:%Y-%m}"


class Filings:
    """Which GSTR-3Bs are filed, and which of them claimed through this ledger, read once per compile."""

    def __init__(self, compiling, recording):
        from apps.accounting.gst import GstReturnFiled

        self.compiling, self.recording = compiling, recording
        self.by_period = {filing.period: filing for filing in
                          GstReturnFiled.objects.filter(return_name="gstr3b").select_related("figures")}

    def kept_with_ledger(self, period):
        """Filed, and its figures kept with the list of what it claimed (the ledger's own era)."""
        filing = self.by_period.get(period)
        record = getattr(filing, "figures", None) if filing is not None else None
        return record is not None and isinstance(record.figures, dict) and "itc" in record.figures

    def closed(self, period):
        """Whether `period` takes no more credit: filed, unless it is the return whose filing is being recorded."""
        if period == self.compiling and self.recording:
            return False
        return period in self.by_period

    def claimed_before_the_ledger(self, document, period):
        """A document reported in a month filed before the ledger, posted before that filing was recorded."""
        filing = self.by_period.get(period)
        if filing is None or self.kept_with_ledger(period) or (period == self.compiling and self.recording):
            return False
        posted_at = getattr(document.source, "posted_at", None)
        return posted_at is None or posted_at <= filing.created_at

    def first_open(self, period):
        while self.closed(period) and period < self.compiling:
            period = next_period(period)
        return period


def credit_of(document):
    """
    {head: amount} of input tax on `document` (signed: a debit note takes it back), or None when its
    supplier's tax is not claimable: only a registered, regular supplier's is. Reverse charge is claimed
    in 4(A)(3) once paid (reverse_charge.credit_claimed), not here.
    """
    if not (document.registered and document.registration == "regular"):
        return None
    sign = document.sign
    figures = {head: ZERO for head in HEADS}
    for line in document.lines:
        if line.reverse_charge or line.nature != "taxed":
            continue
        for head in HEADS:
            figures[head] += sign * getattr(line, head)
    return figures


def _row(document, figures, table="4A5", period=None, reason=""):
    source = document.source
    row = {"bill": source.pk, "number": source.number, "reference": source.reference,
           "vendor": str(source.vendor), "date": document.date, "table": table, **figures}
    if period is not None:
        row["claimed_in"] = period
    if reason:
        row["reason"] = reason
    return row


def credit(start, end, state, recording=False):
    """
    {"claimed": [...], "held": [...]}: the documents whose credit the GSTR-3B for the month of `start`
    claims, and those of the month or before still waiting, with why. `recording`: the return's filing
    is being recorded, so the month is still open to what it claims (record_claims writes them after).
    """
    from .gstr2b import _gst_year_start, credit_lapsed
    from .returns import _bills

    period = f"{start:%Y-%m}"
    filings = Filings(period, recording)
    claims = {claim.bill_id: claim for claim in CreditClaim.objects.select_related("bill__vendor")}
    result = {"claimed": [], "held": []}
    for claim in claims.values():
        if claim.period == period:
            bill = claim.bill
            result["claimed"].append({
                "bill": bill.pk, "number": bill.number, "reference": bill.reference, "vendor": str(bill.vendor),
                "date": bill.bill_date, "table": claim.table, "claimed_in": period, **claim.figures()})
    if filings.kept_with_ledger(period) and not recording:
        return result
    # Filed before the ledger: what it claimed by the rule then, its own month's documents posted before.
    legacy = filings.closed(period)
    year = _gst_year_start(start)
    read_from = year.replace(year=year.year - 1)
    for document in _bills(read_from, end, state):
        if document.source.pk in claims:
            continue
        figures = credit_of(document)
        if figures is None or not any(figures.values()):
            continue
        own = reported_period(document)
        if legacy:
            if own == period and filings.claimed_before_the_ledger(document, own):
                result["claimed"].append(_row(document, figures))
            continue
        if own > period or filings.claimed_before_the_ledger(document, own):
            continue
        if credit_lapsed(document.date, end):
            continue
        if filings.first_open(own) == period:
            result["claimed"].append(_row(document, figures))
    result["claimed"].sort(key=lambda row: (row["date"], row["number"]))
    return result


def totals(rows, table):
    total = {head: ZERO for head in HEADS}
    for row in rows:
        if row["table"] == table:
            for head in HEADS:
                total[head] += row[head]
    return total


def record_claims(filing):
    """
    Registered with accounting after keep_filed_figures (GstConfig.ready): recording a GSTR-3B's filing
    writes down what it claimed, read from its figures as kept, so the ledger and the return filed are
    one list. A return whose figures could not be kept claims nothing here.
    """
    from .returns import revived

    record = getattr(filing, "figures", None)
    if filing.return_name != "gstr3b" or record is None or not isinstance(record.figures, dict):
        return
    rows = revived(record.figures).get("itc", {}).get("claimed", [])
    claimed = set(CreditClaim.objects.filter(bill_id__in=[row["bill"] for row in rows]).values_list(
        "bill_id", flat=True))
    CreditClaim.objects.bulk_create([
        CreditClaim(bill_id=row["bill"], filing=filing, period=filing.period, table=row["table"],
                    created_by=filing.created_by, updated_by=filing.updated_by,
                    **{head: row[head] for head in HEADS})
        for row in rows if row["bill"] not in claimed])


def ledger(period_from, period_to):
    """The claims of the months asked for, by month: what each filed GSTR-3B claimed."""
    by_month = defaultdict(list)
    for claim in CreditClaim.objects.filter(period__gte=period_from, period__lte=period_to).select_related(
            "bill__vendor", "filing"):
        by_month[claim.period].append({
            "bill": claim.bill_id, "number": claim.bill.number, "reference": claim.bill.reference,
            "vendor": str(claim.bill.vendor), "date": claim.bill.bill_date, "table": claim.table,
            "filed_on": claim.filing.filed_on, **claim.figures()})
    return dict(by_month)
