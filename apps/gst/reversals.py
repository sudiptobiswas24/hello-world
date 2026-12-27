"""
Credit taken back from the input-tax-credit ledger, and given back: each a fact with its entry.

- Rule 37: a supplier not paid within 180 days of the invoice. The credit claimed on what is still unpaid
  is reversed in the GSTR-3B of the month that follows (4(B)(2)), and reclaimed in the month it is paid
  (4(A)(5), shown again in 4(D)(1)). `review` works it out for every bill whose credit a filed return
  claimed, as the payments stand today, and books only the difference from what stands reversed: a part
  payment reclaims its share, a payment voided reverses it again. The forward and reverse path are one
  function, so neither can be written without the other.
- Section 17(5): credit the law blocks (a motor car, food, works on immovable property...). The GST Officer
  flags the bill line (BlockedCredit). Its tax is claimed in 4(A)(5) and taken back in 4(B)(1) of the same
  GSTR-3B (circular 170/02/2022), so it is never credit in the ledger; the entry moves it from the input tax
  account to the blocked-credit expense as the filing is recorded, from the figures that return kept. A line
  flagged after its bill's claim was filed is taken back by the review in the next open return. A debit note
  on a blocked line gives back what it takes off. A flag stands once a filed return reported its bill.
  A reverse-charge line's tax is not in the bill's claim: its credit is claimed in 4(A)(3) once a challan pays
  it (reverse_charge.ReverseChargeCredit). Section 17(5) blocks it all the same (rent-a-cab is often reverse
  charge), so the credit standing on a flagged line is taken back in 4(B)(1) of the return whose 4(A)(3) holds
  it, or the first open after (s17_5r), as the credit is claimed or taken back and by the review for a flag
  set or taken off later; from the input account the credit went to.
- Section 16(4): credit not claimed by 30 November after the GST year of the invoice is lost. The review
  writes it off (4(D)(2)) from the input tax account to the lapsed-credit expense; a debit note on the bill
  after that gives back the share it takes off. The tax of its 17(5) lines, which no return took back because
  none claimed it, goes at the same time to the blocked-credit expense (s16_4b, also in 4(D)(2): never in the
  portal's ledger, so never in 4(B)(1)); a flag set or taken off after the write-off moves it between the two.

- Section 17(5)(h): goods given away as free samples (O848). A free sample's delivery books the goods' cost to
  samples (sales/samples.py); the credit on those goods is blocked, so the review takes it back in 4(B)(1), from
  the input tax accounts to the blocked-credit expense, and gives back the share of goods that came back (a
  return of the sample). Worked line by line on the cost each line booked, less what its returns brought back, at
  the input tax the purchase that brought the goods in claimed, in the heads it claimed it in (IGST stays IGST),
  read when the delivery's reversal is first booked and kept on it (`worked`); goods no purchase bill brought in
  (made here) take the item's own GST taxes. A later bill or change to the item's taxes moves nothing booked, and
  a return is given back at the rates the credit was taken back at. A drop-shipped free sample is worked the same
  way from the vendor's receipt that booked its cost (less the vendor's returns of it) and the vendor's bill that
  claimed its credit: nothing is due until that bill is posted. Reported in the first open GSTR-3B from the
  delivery's (or its latest return's) day. The forward and reverse path are the one difference, as for the other
  kinds.

Each event is a CreditReversal: the figures by head, the month whose GSTR-3B reports it (the first whose
return is still open on its day: a filed return is not moved), the accounts it used and its entry, on a purchase
document (`bill`) or, for 17(5)(h), on the free sample's delivery (`delivery`). Never edited or deleted.
"""

import datetime
from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from apps.core.models import AuditModel

ZERO = Decimal("0")
HEADS = ("igst", "cgst", "sgst", "cess")
RULE_37_DAYS = 180

KINDS = [
    ("rule37", "Rule 37: reversed, supplier not paid in 180 days"),
    ("rule37_reclaim", "Rule 37: reclaimed, supplier paid"),
    ("s17_5", "Section 17(5): blocked credit taken back"),
    ("s17_5_reclaim", "Section 17(5): blocked credit given back by a debit note"),
    ("s16_4", "Section 16(4): credit lapsed, not claimed in time"),
    ("s16_4_reclaim", "Section 16(4): lapsed credit given back by a debit note"),
    ("s16_4b", "Section 16(4): blocked tax of a bill no return claimed, written off"),
    ("s16_4b_reclaim", "Section 16(4): blocked tax written off, given back by a debit note"),
    ("s17_5r", "Section 17(5): blocked reverse-charge credit taken back"),
    ("s17_5r_reclaim", "Section 17(5): blocked reverse-charge credit given back"),
    ("s17_5h", "Section 17(5)(h): credit on goods given as free samples taken back"),
    ("s17_5h_reclaim", "Section 17(5)(h): sample goods came back, their credit given back"),
]
# Where each kind is reported in GSTR-3B, and with which sign (circular 170/02/2022).
TABLE_OF = {"rule37": ("4B2", 1), "rule37_reclaim": ("4D1", 1), "s17_5": ("4B1", 1), "s17_5_reclaim": ("4B1", -1),
            "s16_4": ("4D2", 1), "s16_4_reclaim": ("4D2", -1), "s16_4b": ("4D2", 1), "s16_4b_reclaim": ("4D2", -1),
            "s17_5r": ("4B1", 1), "s17_5r_reclaim": ("4B1", -1), "s17_5h": ("4B1", 1), "s17_5h_reclaim": ("4B1", -1)}
# Where each kind's credit goes (a GstLedgers field), and the reason it is booked with.
ACCOUNT_OF = {"rule37": "credit_on_hold", "s17_5": "blocked_credit", "s16_4": "lapsed_credit", "s16_4b": "blocked_credit",
              "s17_5r": "blocked_credit", "s17_5h": "blocked_credit"}

CLAUSES = [
    ("a", "17(5)(a): motor vehicles and conveyances"),
    ("aa", "17(5)(aa): vessels and aircraft"),
    ("ab", "17(5)(ab): insurance, servicing and repair of those"),
    ("b", "17(5)(b): food, beauty, health, membership, travel benefits"),
    ("c", "17(5)(c): works contract for immovable property"),
    ("d", "17(5)(d): goods or services to construct immovable property on own account"),
    ("e", "17(5)(e): tax paid under composition"),
    ("fa", "17(5)(fa): corporate social responsibility"),
    ("g", "17(5)(g): personal consumption"),
    ("h", "17(5)(h): goods lost, stolen, destroyed, written off, or given as gifts or free samples"),
    ("i", "17(5)(i): tax paid under sections 74, 129 or 130"),
]


class CreditReversal(AuditModel):
    """
    One reversal or reclaim of input credit, as booked: a fact of the day. On a purchase document, or on the delivery
    that gave goods away as a free sample (17(5)(h)).
    """

    bill = models.ForeignKey("purchasing.Bill", null=True, blank=True, on_delete=models.PROTECT,
                             related_name="credit_reversals", editable=False)
    delivery = models.ForeignKey("sales.Delivery", null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="credit_reversals", editable=False,
                                 help_text="The free sample's delivery whose goods' credit 17(5)(h) blocks (O848).")
    kind = models.CharField(max_length=16, choices=KINDS, editable=False)
    reason = models.TextField(blank=True, editable=False)
    date = models.DateField(editable=False)
    period = models.CharField(max_length=7, editable=False, help_text="YYYY-MM: the GSTR-3B that reports it.")
    igst = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    cgst = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    sgst = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    cess = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    account = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+", editable=False,
                                help_text="The other side of the input accounts: where the credit went, or came from.")
    input_accounts = models.JSONField(default=dict, editable=False,
                                      help_text="{head: account id}: the input tax account each head moved.")
    journal_entry = models.ForeignKey("accounting.JournalEntry", on_delete=models.PROTECT, related_name="+",
                                      editable=False)
    worked = models.JSONField(default=dict, blank=True, editable=False,
                              help_text="What a 17(5)(h) reversal was worked from, kept: each delivery line's cost "
                                        "and the GST rates it was taken back at.")

    class Meta:
        ordering = ["date", "id"]
        constraints = [models.CheckConstraint(
            check=(models.Q(bill__isnull=False, delivery__isnull=True)
                   | models.Q(bill__isnull=True, delivery__isnull=False)),
            name="credit_reversal_on_one_document")]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.document()} {self.total()}"

    def document(self):
        """The bill (or note) whose credit it moved, or the free sample's delivery."""
        return self.bill if self.bill_id else self.delivery

    def total(self):
        return sum((getattr(self, head) for head in HEADS), ZERO)

    def figures(self):
        return {head: getattr(self, head) for head in HEADS}

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("A credit reversal is a fact of its day; a later one corrects it.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A credit reversal is a fact of its day; a later one corrects it.")


class BlockedCredit(AuditModel):
    """
    A bill line whose tax section 17(5) gives no credit for: a flag the GST Officer sets, with the clause.
    Its tax is reported claimed and taken back in the same return, and booked to the blocked-credit expense.
    """

    bill_line = models.OneToOneField("purchasing.BillLine", on_delete=models.PROTECT, related_name="blocked_credit")
    clause = models.CharField(max_length=2, choices=CLAUSES)
    reason = models.TextField(blank=True)

    class Meta:
        ordering = ["id"]
        verbose_name = "blocked credit (s.17(5))"

    def __str__(self):
        return f"{self.bill_line.bill} line {self.bill_line_id}: {self.get_clause_display()}"

    def _refuse_once_reported(self, bill_line, doing):
        from .itc import CreditClaim

        bill = bill_line.bill
        if bill.debits_id is not None:
            raise ValidationError({"bill_line": "Flag the bill's own line: a debit note on it follows its flag."})
        claim = CreditClaim.objects.filter(bill=bill).first()
        if claim is not None and doing:
            raise ValidationError(f"{doing}: GSTR-3B {claim.period} reported {bill.number}'s credit as it stood. "
                                  "It is not undone here; correct it in a later return.")
        if doing:
            from apps.accounting.gst import GstReturnFiled

            filed = GstReturnFiled.objects.filter(return_name="gstr3b").values("period")
            taken = CreditReversal.objects.filter(bill=bill, kind="s17_5r", period__in=filed).first()
            if taken is not None:
                raise ValidationError(f"{doing}: GSTR-3B {taken.period} took back {bill.number}'s reverse-charge "
                                      "credit as blocked. It is not undone here; correct it in a later return.")

    def save(self, *args, **kwargs):
        if self._state.adding:
            self._refuse_once_reported(self.bill_line, "")
        else:
            was = BlockedCredit.objects.get(pk=self.pk)
            if was.bill_line_id != self.bill_line_id:
                raise ValidationError({"bill_line": "A flag stays on its line: remove it and flag the other."})
            if was.clause != self.clause:
                self._refuse_once_reported(self.bill_line, "The clause cannot change")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        self._refuse_once_reported(self.bill_line, "The flag stays")
        return super().delete(*args, **kwargs)


def blocked_of(document):
    """{head: amount} of `document`'s input tax on lines section 17(5) blocks (signed, as credit_of is)."""
    figures = {head: ZERO for head in HEADS}
    lines = [line for line in document.lines if line.nature == "taxed" and line.source is not None]
    if not lines:
        return figures
    ids = set()
    for line in lines:
        ids.add(line.source.pk)
        if getattr(line.source, "debits_line_id", None):
            ids.add(line.source.debits_line_id)
    flagged = set(BlockedCredit.objects.filter(bill_line_id__in=ids).values_list("bill_line_id", flat=True))
    for line in lines:
        if line.source.pk in flagged or getattr(line.source, "debits_line_id", None) in flagged:
            for head in HEADS:
                figures[head] += document.sign * getattr(line, head)
    return figures


def open_month(day):
    """The first month from `day`'s whose GSTR-3B is not filed: where an event of `day` is reported."""
    from apps.accounting.gst import GstReturnFiled

    from .itc import next_period

    period = f"{day:%Y-%m}"
    filed = set(GstReturnFiled.objects.filter(return_name="gstr3b", period__gte=period).values_list("period", flat=True))
    while period in filed:
        period = next_period(period)
    return period


def _net_credit(bill, claim):
    """
    The bill's claimed credit less what its posted debit notes took back, and less what section 17(5) took
    back (never credit in the ledger, so nothing for Rule 37 to reverse), by head.
    """
    from apps.accounting.gst import GstSettings

    from .itc import credit_of
    from .returns import _document

    state = GstSettings.active().state
    net = claim.figures()
    blocked = standing(bill, "s17_5", "s17_5_reclaim")
    for note in bill.debit_notes.filter(posted=True):
        document = _document(note, note.bill_date, state, True)
        figures = credit_of(document) or {}
        for head in HEADS:
            net[head] += figures.get(head, ZERO)
        blocked_back = standing(note, "s17_5", "s17_5_reclaim")
        for head in HEADS:
            blocked[head] += blocked_back[head]
    return {head: max(net[head] - blocked[head], ZERO) for head in HEADS}


def rule37_due(bill, claim, day):
    """
    {head: amount} of credit Rule 37 has reversed on `day`: none until 180 days from the invoice have passed;
    then the credit claimed in proportion to what is still unpaid of its value, tax included.
    """
    from apps.accounting.models import round_money

    if day <= bill.bill_date + datetime.timedelta(days=RULE_37_DAYS):
        return {head: ZERO for head in HEADS}
    value = bill.total() - bill.amount_debited()
    unpaid = max(bill.amount_due(), ZERO)
    if value <= 0 or not unpaid:
        return {head: ZERO for head in HEADS}
    return {head: round_money(amount * unpaid / value) for head, amount in _net_credit(bill, claim).items()}


def _on(document):
    """The CreditReversal field `document` is kept under: a purchase bill (or note), or a delivery (17(5)(h))."""
    return {"delivery": document} if document._meta.label == "sales.Delivery" else {"bill": document}


def standing(bill, reversed_kind, reclaimed_kind):
    """{head: reversed less reclaimed} for `bill` (a bill or note, or a free sample's delivery)."""
    total = {head: ZERO for head in HEADS}
    for row in CreditReversal.objects.filter(**_on(bill), kind__in=(reversed_kind, reclaimed_kind)):
        sign = 1 if row.kind == reversed_kind else -1
        for head in HEADS:
            total[head] += sign * getattr(row, head)
    return total


def _book(bill, kind, figures, day, account, input_accounts, reason, period=None, worked=None):
    """
    Write the event and its entry: Dr `account` / Cr each input account, or the other way for a reclaim. `bill` is
    the purchase document, or the free sample's delivery (17(5)(h)); `worked`, what a 17(5)(h) reversal was worked from.
    """
    from apps.accounting.models import JournalEntry, JournalLine

    back = kind.endswith("_reclaim")
    memo = f"{dict(KINDS)[kind]}: {bill.number}" + (f" ({bill.reference})" if bill.reference else "")
    entry = JournalEntry.objects.create(date=day, reference=bill.number, memo=memo)
    total = sum(figures.values(), ZERO)
    JournalLine.objects.create(entry=entry, account=account, debit=ZERO if back else total,
                               credit=total if back else ZERO, description=memo)
    for head in HEADS:
        amount = figures[head]
        if amount:
            JournalLine.objects.create(entry=entry, account_id=input_accounts[head], debit=amount if back else ZERO,
                                       credit=ZERO if back else amount, description=f"{head.upper()}: {memo}")
    entry.post()
    return CreditReversal.objects.create(
        **_on(bill), kind=kind, reason=reason, date=day, period=period or open_month(day), account=account,
        input_accounts={head: input_accounts[head] for head in HEADS if figures[head]}, journal_entry=entry,
        worked=worked or {}, **figures)


def _input_accounts(ledgers):
    return {head: getattr(ledgers, f"input_{head}_id") for head in HEADS}


def _settle(bill, kind, due, day, ledgers, dry_run, reasons, period=None, inputs=None, worked=None):
    """
    Book the difference between what `kind` takes back on `day` (`due`, by head, signed) and what stands
    taken back: more is taken back, less is given back. The forward and the reverse path of every kind.
    `inputs`: {head: account id} the credit sits in, where it is not the ledger's input account. `worked`: what
    the figures were worked from, kept on what is booked.
    """
    held = standing(bill, kind, f"{kind}_reclaim")
    more = {head: max(due[head] - held[head], ZERO) for head in HEADS}
    back = {head: max(held[head] - due[head], ZERO) for head in HEADS}
    done = []
    for this, figures in ((kind, more), (f"{kind}_reclaim", back)):
        if not any(figures.values()):
            continue
        reason = reasons[0] if this == kind else reasons[1]
        if dry_run:
            on = _on(bill)
            done.append({"bill": bill.pk if "bill" in on else None, "delivery": bill.pk if "delivery" in on else None,
                         "number": bill.number, "kind": this, "reason": reason, **figures})
            continue
        last = CreditReversal.objects.filter(**_on(bill), kind=kind).order_by("-pk").first()
        if this == kind or last is None:
            account, accounts = getattr(ledgers, ACCOUNT_OF[kind]), {**_input_accounts(ledgers), **(inputs or {})}
        else:
            # Given back to the accounts it was taken from (mistake 4): the last one's.
            account, accounts = last.account, {head: last.input_accounts.get(head) for head in HEADS}
            accounts = {head: accounts[head] or _input_accounts(ledgers)[head] for head in HEADS}
        done.append(_book(bill, this, figures, day, account, accounts, reason, period=period, worked=worked))
    return done


def _rule37(claim, day, ledgers, dry_run):
    """Book the difference between what Rule 37 has reversed on `day` and what stands reversed."""
    bill = claim.bill
    reasons = (f"Not paid within {RULE_37_DAYS} days of {bill.bill_date:%d %b %Y}: {bill.amount_due()} unpaid.",
               f"Paid: {bill.amount_due()} unpaid now.")
    return _settle(bill, "rule37", rule37_due(bill, claim, day), day, ledgers, dry_run, reasons)


def _document_of(bill):
    from apps.accounting.gst import GstSettings

    from .returns import _document

    return _document(bill, bill.bill_date, GstSettings.active().state, bill.debits_id is not None)


def _blocked(bill, day, ledgers, dry_run, period=None):
    """Section 17(5): the blocked tax on the bill's flagged lines, against what stands taken back."""
    due = blocked_of(_document_of(bill))
    clauses = ", ".join(sorted({flag.get_clause_display().split(":")[0] for flag in BlockedCredit.objects.filter(
        bill_line__bill_id__in=[bill.pk, bill.debits_id or bill.pk])}))
    reasons = (f"Blocked under {clauses or 'section 17(5)'}.", "A debit note gives back blocked tax it takes off.")
    if bill.debits_id is not None:
        # A note's figures are negative: what it takes off is given back, never more taken.
        due = {head: min(amount, ZERO) for head, amount in due.items()}
    return _settle(bill, "s17_5", due, day, ledgers, dry_run, reasons, period=period)


def _flagged(lines):
    """The pks of the bill lines 17(5) blocks among `lines` and the bill lines `lines` debit."""
    ids = {line.pk for line in lines} | {line.debits_line_id for line in lines if line.debits_line_id}
    return set(BlockedCredit.objects.filter(bill_line_id__in=ids).values_list("bill_line_id", flat=True))


def reverse_charge_blocked(bill):
    """
    The reverse-charge credit on `bill`'s lines 17(5) blocks: ({head: amount} standing on challans for them and
    for its debit notes' lines on them, {head: input account id} the credit went to, the first day of the
    earliest month whose 4(A)(3) any credit on the bill was claimed in, or None).
    """
    from .reverse_charge import ReverseChargeCredit

    credits = list(ReverseChargeCredit.objects.filter(
        models.Q(paid__row__line__bill=bill) | models.Q(paid__row__line__bill__debits=bill)).select_related(
        "paid__row__line", "paid__payment").order_by("pk"))
    flagged = _flagged([credit.paid.row.line for credit in credits])
    figures, accounts, first = {head: ZERO for head in HEADS}, {}, None
    for credit in credits:
        month = credit.paid.payment.month
        first = month if first is None else min(first, month)
        line = credit.paid.row.line
        if line.pk not in flagged and line.debits_line_id not in flagged:
            continue
        head = credit.paid.head
        accounts.setdefault(head, credit.paid.row.credit_account_id)
        if credit.taken_back_entry_id is None:
            figures[head] += credit.amount
    return figures, accounts, first


def _blocked_reverse_charge(bill, day, ledgers, dry_run):
    """Section 17(5) on reverse charge: the credit standing on flagged lines, against what stands taken back."""
    figures, accounts, first = reverse_charge_blocked(bill)
    due = {head: max(amount, ZERO) for head, amount in figures.items()}
    reasons = ("Blocked under section 17(5): reverse-charge credit claimed in 4(A)(3) is taken back in 4(B)(1).",
               "Given back: the credit was taken back, a debit note took it off, or the line is no longer flagged.")
    # Beside the 4(A)(3) that claimed it while that return is open; else in the first open after (open_month).
    return _settle(bill, "s17_5r", due, day, ledgers, dry_run, reasons, period=open_month(first or day),
                   inputs=accounts)


def _reverse_charge_flagged():
    """Posted bills with a flagged reverse-charge line, or with blocked reverse-charge credit booked."""
    from apps.purchasing.models import Bill

    return Bill.objects.filter(posted=True, debits__isnull=True).filter(
        models.Q(lines__blocked_credit__isnull=False, lines__recorded_taxes__reverse_charge=True)
        | models.Q(credit_reversals__kind__in=("s17_5r", "s17_5r_reclaim"))).distinct().order_by("pk")


def settle_reverse_charge_blocked(bills, day):
    """
    Called by reverse_charge.take_credit and take_back_credit as the credit of `bills` (originals or notes) is
    claimed or taken back: the blocked share of it is taken back or given back in the same breath, so 4(A)(3)
    never carries blocked credit 4(B)(1) does not take back. Nothing for a bill with no flagged line.
    """
    from apps.core.models import lock_rows

    from .models import GstLedgers

    originals = sorted({bill.debits_id or bill.pk for bill in bills})
    found = list(_reverse_charge_flagged().filter(pk__in=originals))
    if not found:
        return []
    with transaction.atomic():
        ledgers = GstLedgers.get()
        lock_rows(ledgers)  # as the review does: one booking of the credit ledger's entries at a time
        done = []
        for bill in found:
            done.extend(_blocked_reverse_charge(bill, day, ledgers, False))
        return done


def record_blocked(filing):
    """
    Registered with accounting after record_claims (GstConfig.ready): the blocked tax a GSTR-3B reported in
    4(B)(1) beside its claims is booked as it filed it, from its kept figures, in its own period.
    """
    from .itc import CreditClaim
    from .models import GstLedgers
    from .returns import revived

    record = getattr(filing, "figures", None)
    if filing.return_name != "gstr3b" or record is None or not isinstance(record.figures, dict):
        return
    rows = [row for row in revived(record.figures).get("itc", {}).get("claimed", []) if row.get("blocked")
            and any(row["blocked"].values())]
    if not rows:
        return
    ledgers = GstLedgers.get()
    day = timezone.localdate()
    for row in rows:
        claim = CreditClaim.objects.select_related("bill").get(bill_id=row["bill"])
        bill = claim.bill
        blocked = row["blocked"]
        figures = {head: max(blocked.get(head, ZERO), ZERO) for head in HEADS}
        given = {head: max(-blocked.get(head, ZERO), ZERO) for head in HEADS}
        reason = "Blocked under section 17(5): reported in 4(B)(1) beside its claim."
        if any(figures.values()):
            _book(bill, "s17_5", figures, day, ledgers.blocked_credit, _input_accounts(ledgers), reason,
                  period=filing.period)
        if any(given.values()):
            _book(bill, "s17_5_reclaim", given, day, ledgers.blocked_credit, _input_accounts(ledgers),
                  "A debit note gives back blocked tax it takes off.", period=filing.period)


def _lapse_parts(bill, day):
    """
    Section 16(4): ({head: amount} of credit on `bill` lost on `day`, {head: amount} of its 17(5) tax), once the
    open return is past 30 November after its GST year and no return claimed it; each less what its debit notes
    took back. The credit goes to the lapsed-credit expense. The 17(5) tax is not credit: no return claimed it,
    so none took it back (4(B)(1) beside a claim, record_blocked), and it goes to the blocked-credit expense.
    """
    from .gstr2b import credit_lapsed
    from .itc import credit_of
    from .returns import month

    zero = {head: ZERO for head in HEADS}
    if not credit_lapsed(bill.bill_date, month(open_month(day))[1]):
        return zero, dict(zero)
    net = credit_of(_document_of(bill)) or dict(zero)
    blocked = blocked_of(_document_of(bill))
    for note in bill.debit_notes.filter(posted=True):
        document = _document_of(note)
        figures = credit_of(document) or {}
        note_blocked = blocked_of(document)
        for head in HEADS:
            net[head] += figures.get(head, ZERO)
            blocked[head] += note_blocked[head]
    return ({head: max(net[head] - blocked[head], ZERO) for head in HEADS},
            {head: max(blocked[head], ZERO) for head in HEADS})


def _lapsed(bill, day, ledgers, dry_run):
    from .gstr2b import _last_day_for_credit

    last_day = _last_day_for_credit(bill.bill_date)
    lapsed, blocked = _lapse_parts(bill, day)
    reasons = (f"Not claimed by {last_day:%d %b %Y} (s.16(4)).", "A debit note gives back lapsed credit it takes off.")
    blocked_reasons = (f"Blocked under section 17(5) and not claimed by {last_day:%d %b %Y}: no return took it back.",
                       "Given back: a debit note took it off, or the line is no longer flagged.")
    # Both at once, so a flag set or taken off after the write-off moves its tax between the two expenses.
    return (_settle(bill, "s16_4", lapsed, day, ledgers, dry_run, reasons)
            + _settle(bill, "s16_4b", blocked, day, ledgers, dry_run, blocked_reasons))


def _lapse_candidates(day):
    """Posted bills (not notes) no return claimed, from a GST year whose time for credit may be over."""
    from apps.purchasing.models import Bill

    from .gstr2b import _gst_year_start
    from .itc import Filings, period_of

    filings = Filings(open_month(day), False)
    bills = Bill.objects.filter(posted=True, debits__isnull=True, is_opening_balance=False,
                                credit_claim__isnull=True, bill_date__lt=_gst_year_start(day)).order_by("pk")
    return [bill for bill in bills if not filings.claimed_before_the_ledger(bill, period_of(bill))]


def _gst_rates(item):
    """{head: percent} of the goods' own GST taxes: the item's sales taxes that name a GST head, by percentage."""
    from apps.accounting.models import TaxComputation

    rates = {}
    for tax in item.sales_taxes.all() if item is not None else []:
        if tax.gst_head in HEADS and tax.computation == TaxComputation.PERCENTAGE and tax.rate:
            rates[tax.gst_head] = rates.get(tax.gst_head, ZERO) + tax.rate
    return rates


def _claimed_rates(bill_line):
    """
    {head: percent} of the input tax a purchase bill line claimed, in the heads it claimed it in, as the bill recorded
    them when it posted: IGST on goods bought from another state, CGST and SGST on goods bought within it, nothing on
    goods bought without GST. Reverse-charge tax is not in it (its credit is the challan's, reverse_charge.py).
    """
    rates = {}
    for row in bill_line.recorded_taxes.all():
        if row.gst_head in HEADS and not row.reverse_charge and row.rate:
            rates[row.gst_head] = rates.get(row.gst_head, ZERO) + row.rate
    return rates


def _bought_in(item, day):
    """
    The purchase bill line that last brought `item` in on or before `day`: posted, its taxes recorded, not a debit
    note or an opening balance. None where none did (made here, or on the shelf before the books opened).
    """
    from apps.purchasing.models import BillLine

    if item is None:
        return None
    return (BillLine.objects.filter(item=item, bill__posted=True, bill__taxes_recorded=True,
                                    bill__debits__isnull=True, bill__is_opening_balance=False,
                                    bill__bill_date__lte=day)
            .select_related("bill").prefetch_related("recorded_taxes")
            .order_by("-bill__bill_date", "-bill_id", "-pk").first())


def _rates_of_stock(item, day):
    """
    (rates, where they came from) for goods given away off the shelf: the input tax the purchase that last brought
    them in claimed, by its heads (review of w3-gst: credit claimed as IGST is taken back as IGST, never as CGST and
    SGST from accounts that never held it). Goods no bill brought in take the item's own GST taxes.
    """
    bought = _bought_in(item, day)
    if bought is None:
        return _gst_rates(item), "the item's GST taxes: no purchase bill brought it in"
    return _claimed_rates(bought), f"{bought.bill.number}, bought on {bought.bill.bill_date:%d %b %Y}"


def _made_by(delivery):
    """
    {delivery line id: the receipt line that made it} for a drop-ship delivery: the vendor's receipt it was posted from
    (its reference), line for line in the order both were made. Nothing came off a shelf here: the vendor's receipt
    booked the goods' cost to cost of sales (GoodsReceiptLine.drop_ship_cost), and the vendor's bill claimed their
    credit.
    """
    from apps.purchasing.models import GoodsReceiptLine

    waiting = list(GoodsReceiptLine.objects.filter(
        receipt__number=delivery.reference, receipt__posted=True, receipt__reverses__isnull=True,
        receipt__purchase_order__drop_ship_for=delivery.sales_order_id,
        order_line__sales_order_line__isnull=False).select_related("order_line__item").order_by("pk"))
    made = {}
    for line in delivery.lines.order_by("pk"):
        for receipt_line in waiting:
            if receipt_line.order_line.sales_order_line_id == line.order_line_id:
                made[line.pk] = receipt_line
                waiting.remove(receipt_line)
                break
    return made


def _drop_ship_cost(receipt_line):
    """What a drop-ship receipt line booked to cost of sales, less what the vendor's posted returns of it took back."""
    from apps.purchasing.models import GoodsReceiptLine

    if receipt_line.accrued_unit_cost is None:
        return ZERO  # an unstocked item: the receipt booked no cost (GoodsReceipt._post_drop_ship)
    cost = receipt_line.drop_ship_cost()
    for back in GoodsReceiptLine.objects.filter(reverses_line=receipt_line, receipt__posted=True):
        if back.accrued_unit_cost is not None:
            cost -= back.drop_ship_cost()
    return cost


def _rates_of_drop_ship(receipt_line):
    """
    (rates, where they came from, awaiting) for goods the vendor shipped straight to the customer: the input tax the
    vendor's posted bill for that order line claimed, in its heads. Not billed yet, no credit was claimed and there
    is nothing to take back until it is (`awaiting`: the next review reads the bill).
    """
    from apps.purchasing.models import BillLine

    billed = (BillLine.objects.filter(order_line=receipt_line.order_line, bill__posted=True, bill__taxes_recorded=True,
                                      bill__debits__isnull=True)
              .select_related("bill").prefetch_related("recorded_taxes")
              .order_by("-bill__bill_date", "-bill_id", "-pk").first())
    if billed is None:
        return {}, f"{receipt_line.order_line.order}: the vendor's bill is not posted yet", True
    return _claimed_rates(billed), f"{billed.bill.number}, the vendor's bill", False


def _kept_rates(delivery):
    """{line key: worked} kept on the delivery's 17(5)(h) reversals: each line's as first booked with its rates known."""
    kept = {}
    for row in CreditReversal.objects.filter(delivery=delivery, kind="s17_5h").order_by("pk"):
        for key, worked in (row.worked or {}).get("lines", {}).items():
            if key not in kept or kept[key].get("awaiting"):
                kept[key] = worked
    return kept


def free_sample_due(delivery):
    """
    Section 17(5)(h): ({head: amount} of input credit blocked on the goods `delivery` gave away as a free sample, what
    it was worked from). Each line's cost is what it booked (its allocations), less what the delivery's posted returns
    brought back of it. Its rates are the input tax the purchase that brought the goods in claimed, in its own heads
    (_rates_of_stock); once a reversal is booked, those it kept. Each head is rounded once a line, on the line's
    whole cost (never a rate times a rounded unit cost).
    """
    from apps.accounting.models import round_money
    from apps.sales.models import DeliveryAllocation

    kept = _kept_rates(delivery)
    if delivery.is_drop_ship:
        return _drop_shipped_due(delivery, kept)
    costs, items = defaultdict(lambda: ZERO), {}
    for row in (DeliveryAllocation.objects.filter(line__delivery=delivery)
                .select_related("line__order_line__item", "movement")):
        costs[row.line_id] += row.value()
        items[row.line_id] = row.line.order_line.item
    for row in (DeliveryAllocation.objects.filter(line__delivery__reverses=delivery, line__delivery__posted=True,
                                                  line__reverses_line__isnull=False).select_related("line", "movement")):
        costs[row.line.reverses_line_id] -= row.value()
    figures, worked = {head: ZERO for head in HEADS}, {}
    for line_id in sorted(costs):
        if str(line_id) in kept and not kept[str(line_id)].get("awaiting"):
            rates = {head: Decimal(rate) for head, rate in kept[str(line_id)]["rates"].items()}
            source = kept[str(line_id)].get("from", "")
        else:
            rates, source = _rates_of_stock(items.get(line_id), delivery.delivery_date)
        cost = max(costs[line_id], ZERO)
        worked[str(line_id)] = {"cost": str(cost), "rates": {head: str(rate) for head, rate in rates.items()},
                                "from": source}
        for head, rate in rates.items():
            figures[head] += round_money(cost * rate / 100)
    return figures, {"lines": worked}


def _drop_shipped_due(delivery, kept):
    """
    free_sample_due for a drop-shipped free sample (review of w3-gst): each line's cost is what the vendor's receipt
    booked for it, less what the vendor's posted returns took back; its rates are those the vendor's bill claimed.
    """
    from apps.accounting.models import round_money

    figures, worked = {head: ZERO for head in HEADS}, {}
    for line_id, receipt_line in sorted(_made_by(delivery).items()):
        key = str(line_id)
        if key in kept and not kept[key].get("awaiting"):
            rates = {head: Decimal(rate) for head, rate in kept[key]["rates"].items()}
            source, awaiting = kept[key].get("from", ""), False
        else:
            rates, source, awaiting = _rates_of_drop_ship(receipt_line)
        cost = max(_drop_ship_cost(receipt_line), ZERO)
        worked[key] = {"cost": str(cost), "rates": {head: str(rate) for head, rate in rates.items()}, "from": source}
        if awaiting:
            worked[key]["awaiting"] = True
        for head, rate in rates.items():
            figures[head] += round_money(cost * rate / 100)
    return figures, {"lines": worked}


def _free_samples():
    """
    Free samples' posted deliveries (not their returns), whose goods' credit 17(5)(h) blocks: off the shelf or
    drop-shipped by the vendor (review of w3-gst: the vendor's bill claimed the credit all the same).
    """
    from apps.sales.models import Delivery
    from apps.sales.samples import SampleKind

    return Delivery.objects.filter(posted=True, reverses__isnull=True, sales_order__sample=SampleKind.FREE
                                   ).select_related("sales_order").order_by("pk")


def _given_away(delivery, day, ledgers, dry_run):
    """Section 17(5)(h): the credit on a free sample's goods, against what stands taken back for its delivery."""
    from apps.sales.models import Delivery

    from apps.accounting.models import round_money

    due, worked = free_sample_due(delivery)
    cost = round_money(sum((Decimal(line["cost"]) for line in worked["lines"].values()), ZERO))
    latest = max([delivery.delivery_date, *Delivery.objects.filter(reverses=delivery, posted=True)
                  .values_list("delivery_date", flat=True)])
    reasons = (f"Given away as a free sample ({delivery.sales_order}): goods costing {cost} (s.17(5)(h)).",
               f"Sample goods came back: goods costing {cost} stay given away.")
    return _settle(delivery, "s17_5h", due, day, ledgers, dry_run, reasons, period=open_month(latest), worked=worked)


def review(dry_run=False):
    """
    The credit review, as at the plant's today: every bill whose credit a filed GSTR-3B claimed, Rule 37 and
    section 17(5) worked again as its payments and flags stand; every bill no return claimed, section 16(4);
    every bill with a flagged reverse-charge line, section 17(5) on the credit its challans earned; every free
    sample shipped, section 17(5)(h) on the goods' credit, less what came back; the difference booked. With
    `dry_run`, what it would book, and nothing written (the GSTR-3B warns with it).
    One review at a time: it holds the ledger accounts' row.
    """
    from apps.core.models import lock_rows

    from .itc import CreditClaim
    from .models import GstLedgers

    day = timezone.localdate()
    with transaction.atomic():
        ledgers = None
        if not dry_run:
            ledgers = GstLedgers.get()
            lock_rows(ledgers)
        done = []
        claims = CreditClaim.objects.filter(table="4A5").select_related("bill").order_by("bill_id")
        for claim in claims:
            if claim.bill.debits_id is None:
                done.extend(_rule37(claim, day, ledgers, dry_run))
            done.extend(_blocked(claim.bill, day, ledgers, dry_run))
        for bill in _lapse_candidates(day):
            done.extend(_lapsed(bill, day, ledgers, dry_run))
        for bill in _reverse_charge_flagged():
            done.extend(_blocked_reverse_charge(bill, day, ledgers, dry_run))
        for delivery in _free_samples():
            done.extend(_given_away(delivery, day, ledgers, dry_run))
        return done


def reported(period):
    """{table: {head: amount}} and the rows: what the events reported in `period`'s GSTR-3B come to."""
    tables = defaultdict(lambda: {head: ZERO for head in HEADS})
    rows = []
    for row in CreditReversal.objects.filter(period=period).select_related("bill", "delivery"):
        table, sign = TABLE_OF[row.kind]
        for head in HEADS:
            tables[table][head] += sign * getattr(row, head)
        document = row.document()
        rows.append({"id": row.pk, "bill": row.bill_id, "delivery": row.delivery_id, "number": document.number,
                     "reference": document.reference, "kind": row.kind, "table": table, "date": row.date,
                     "reason": row.reason, **row.figures()})
    return {table: dict(figures) for table, figures in tables.items()}, rows


def blocked_reported(bill, period):
    """{head: amount} of 17(5) tax booked for `bill` in `period`: a filed month's claim row reads it back."""
    figures = {head: ZERO for head in HEADS}
    for row in CreditReversal.objects.filter(bill=bill, period=period, kind__in=("s17_5", "s17_5_reclaim")):
        sign = 1 if row.kind == "s17_5" else -1
        for head in HEADS:
            figures[head] += sign * getattr(row, head)
    return figures
