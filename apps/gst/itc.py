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


def period_of(bill):
    """The month whose return reports `bill`: kept at posting (O727), or its own date's for one posted before."""
    return getattr(bill, "reported_in", "") or f"{bill.bill_date:%Y-%m}"


def reported_period(document):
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

    def claimed_before_the_ledger(self, bill, period):
        """A bill reported in a month filed before the ledger, posted before that filing was recorded."""
        filing = self.by_period.get(period)
        if filing is None or self.kept_with_ledger(period) or (period == self.compiling and self.recording):
            return False
        posted_at = getattr(bill, "posted_at", None)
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


def _shown_in_2b(period):
    """
    ({bill pk: (2B month, credit available, figures differ)}, {bill of entry pk: (2B month, IGST differs)}):
    the purchase bills a GSTR-2B to `period` carries, and the bills of entry its IMPG table carries.
    """
    from .gstr2b import reconcile

    pairing = reconcile(period)
    bills = {row["bill"]["id"]: (row["line"]["statement"], row["line"]["itc_available"], kind == "differs")
             for kind in ("matched", "differs") for row in pairing[kind]}
    entries = {row["entry"]["id"]: (row["line"]["statement"], kind == "differs")
               for kind in ("matched", "differs") for row in pairing["imports"][kind]}
    return bills, entries


def _imports(read_from, end, period, claims, filings, shown, result):
    """
    4(A)(1): IGST paid at customs on each standing bill of entry (O726), claimed once its IMPG row shows in
    GSTR-2B, through the ledger by its duty bill. Not read off the duty bill's lines, which carry no tax row.
    """
    from apps.purchasing.imports import standing_entries

    from .gstr2b import credit_lapsed

    for entry in standing_entries(read_from, end).select_related("duty_bill", "customs_party").order_by("be_date", "pk"):
        bill = entry.duty_bill
        igst = entry.totals()["igst"]
        if bill is None or bill.pk in claims or not igst:
            continue
        own = period_of(bill)
        if own > period or filings.claimed_before_the_ledger(bill, own) or credit_lapsed(entry.be_date, end):
            continue
        row = {"bill": bill.pk, "number": entry.number, "reference": f"BE {entry.be_number} {entry.port_code}",
               "vendor": str(entry.customs_party), "date": entry.be_date, "table": "4A1",
               "igst": igst, "cgst": ZERO, "sgst": ZERO, "cess": ZERO}
        when, differs = shown.get(entry.pk, (None, False))
        reason = (f"Not in the IMPG table of any GSTR-2B to {period}." if when is None else
                  f"GSTR-2B {when} shows other IGST for it: have the bill of entry corrected." if differs else "")
        if reason:
            result["held"].append({**row, "reason": reason})
        elif filings.first_open(max(own, when)) == period:
            result["claimed"].append(row)


def credit(start, end, state, recording=False):
    """
    {"claimed": [...], "held": [...]}: the documents whose credit the GSTR-3B for the month of `start`
    claims, and those of the month or before still waiting, with why. `recording`: the return's filing
    is being recorded, so the month is still open to what it claims (record_claims writes them after).

    A bill's credit waits for the month its supplier's invoice shows in GSTR-2B (s.16(2)(aa), O534): not
    in any 2B to the month, marked not available there, or there with other figures, it is held, and
    claimed in the month it appears. A debit note takes credit back in its own month, once the credit
    it takes back has been claimed (or at once, on a supply the old system booked); until then it waits
    with its bill.
    """
    from django.db.models import Q

    from .gstr2b import _gst_year_start, credit_lapsed
    from .returns import _bills

    period = f"{start:%Y-%m}"
    filings = Filings(period, recording)
    year = _gst_year_start(start)
    read_from = year.replace(year=year.year - 1)
    claims = {claim.bill_id: claim for claim in CreditClaim.objects.filter(
        Q(period=period) | Q(bill__bill_date__gte=read_from)).select_related("bill__vendor")}
    result = {"claimed": [], "held": []}
    from .reversals import CreditReversal, blocked_of, blocked_reported

    result["lapsed"] = []
    for claim in claims.values():
        if claim.period == period:
            bill = claim.bill
            row = {"bill": bill.pk, "number": bill.number, "reference": bill.reference, "vendor": str(bill.vendor),
                   "date": bill.bill_date, "table": claim.table, "claimed_in": period, **claim.figures()}
            # The 17(5) tax it reported beside the claim, as booked (reversals.record_blocked).
            blocked = blocked_reported(bill, period)
            if any(blocked.values()):
                row["blocked"] = blocked
            result["claimed"].append(row)
    if filings.kept_with_ledger(period) and not recording:
        return result
    # Filed before the ledger: what it claimed by the rule then, its own month's documents posted before.
    legacy = filings.closed(period)
    shown, shown_imports = ({}, {}) if legacy else _shown_in_2b(period)
    claimed_now = set()
    documents = _bills(read_from, end, state)
    # Bills before the notes on them: a note waits on its bill's claim, this month's included.
    for document in sorted(documents, key=lambda row: row.is_note):
        source = document.source
        if source.pk in claims:
            continue
        figures = credit_of(document)
        if figures is None or not any(figures.values()):
            continue
        own = reported_period(document)
        if legacy:
            if own == period and filings.claimed_before_the_ledger(source, own):
                result["claimed"].append(_row(document, figures))
            continue
        if own > period or filings.claimed_before_the_ledger(source, own):
            continue
        if credit_lapsed(document.date, end):
            # Lost under s.16(4): listed until the credit review writes it off (4(D)(2)), never dropped unseen.
            if not document.is_note and not CreditReversal.objects.filter(bill=source, kind__in=("s16_4", "s16_4b")).exists():
                result["lapsed"].append(_row(document, figures, reason=(
                    f"Not claimed by 30 November after its GST year (s.16(4)): the credit review writes it off.")))
            continue
        if document.is_note:
            original = source.debits
            if not (original.is_opening_balance or original.pk in claims or original.pk in claimed_now
                    or filings.claimed_before_the_ledger(original, period_of(original))):
                result["held"].append(_row(document, figures, reason=(
                    f"It takes back credit on {original.number}, which is not claimed yet: it waits with it.")))
                continue
            eligible = own
        else:
            when, available, differs = shown.get(source.pk, (None, True, False))
            reason = (f"Not in any GSTR-2B to {period}." if when is None else
                      f"GSTR-2B {when} marks its credit not available." if not available else
                      f"GSTR-2B {when} shows other figures: correct the bill, or have the supplier amend it."
                      if differs else "")
            if reason:
                result["held"].append(_row(document, figures, reason=reason))
                continue
            eligible = max(own, when)
        if filings.first_open(eligible) == period:
            row = _row(document, figures)
            # Section 17(5): claimed here and taken back in 4(B)(1) of the same return (circular 170/02/2022).
            blocked = blocked_of(document)
            if any(blocked.values()):
                row["blocked"] = blocked
            result["claimed"].append(row)
            claimed_now.add(source.pk)
    if not legacy:
        _imports(read_from, end, period, claims, filings, shown_imports, result)
    result["claimed"].sort(key=lambda row: (row["date"], row["number"]))
    result["held"].sort(key=lambda row: (row["date"], row["number"]))
    result["lapsed"].sort(key=lambda row: (row["date"], row["number"]))
    return result


def refuse_taking_back_a_claim(bill, doing):
    """
    Registered with accounting (GstConfig.ready): a document whose credit a filed return claimed stays. Claimed is
    what the ledger wrote at the filing, or, for a month filed before the ledger kept what each return claimed, a
    document of that month posted before the filing, as credit() takes it (claimed_before_the_ledger). The bill of
    entry's void asked its own month's filing instead, and refused an IGST no return claimed (O739).
    """
    claim = CreditClaim.objects.filter(bill=bill).select_related("filing").first()
    if claim is not None:
        raise ValidationError(f"{doing}: its credit is claimed in GSTR-3B {claim.period}, filed on "
                              f"{claim.filing.filed_on}. Correct it in a later return instead.")
    period = period_of(bill)
    filings = Filings(period, recording=False)
    if filings.claimed_before_the_ledger(bill, period):
        filing = filings.by_period[period]
        raise ValidationError(f"{doing}: its credit is in {filing}, filed on {filing.filed_on} before what each "
                              "return claimed was kept here, so it is taken as claimed. Correct it in a later "
                              "return instead.")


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
