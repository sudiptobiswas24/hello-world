"""
Credit taken back from the input-tax-credit ledger, and given back: each a fact with its entry.

- Rule 37: a supplier not paid within 180 days of the invoice. The credit claimed on what is still unpaid
  is reversed in the GSTR-3B of the month that follows (4(B)(2)), and reclaimed in the month it is paid
  (4(A)(5), shown again in 4(D)(1)). `review` works it out for every bill whose credit a filed return
  claimed, as the payments stand today, and books only the difference from what stands reversed: a part
  payment reclaims its share, a payment voided reverses it again. The forward and reverse path are one
  function, so neither can be written without the other.

Each event is a CreditReversal: the figures by head, the month whose GSTR-3B reports it (the first whose
return is still open on its day: a filed return is not moved), the accounts it used and its entry. Never
edited or deleted.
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
]
# Where each kind is reported in GSTR-3B (circular 170/02/2022).
TABLE_OF = {"rule37": "4B2", "rule37_reclaim": "4D1"}


class CreditReversal(AuditModel):
    """One reversal or reclaim of a purchase document's input credit, as booked: a fact of the day."""

    bill = models.ForeignKey("purchasing.Bill", on_delete=models.PROTECT, related_name="credit_reversals",
                             editable=False)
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

    class Meta:
        ordering = ["date", "id"]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.bill} {self.total()}"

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
    """The bill's claimed credit less what its posted debit notes took back, by head."""
    from apps.accounting.gst import GstSettings

    from .itc import credit_of
    from .returns import _document

    state = GstSettings.active().state
    net = claim.figures()
    for note in bill.debit_notes.filter(posted=True):
        figures = credit_of(_document(note, note.bill_date, state, True)) or {}
        for head in HEADS:
            net[head] += figures.get(head, ZERO)
    return {head: max(amount, ZERO) for head, amount in net.items()}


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


def standing(bill, reversed_kind, reclaimed_kind):
    """{head: reversed less reclaimed} for `bill`."""
    total = {head: ZERO for head in HEADS}
    for row in CreditReversal.objects.filter(bill=bill, kind__in=(reversed_kind, reclaimed_kind)):
        sign = 1 if row.kind == reversed_kind else -1
        for head in HEADS:
            total[head] += sign * getattr(row, head)
    return total


def _book(bill, kind, figures, day, account, input_accounts, reason):
    """Write the event and its entry: Dr `account` / Cr each input account, or the other way for a reclaim."""
    from apps.accounting.models import JournalEntry, JournalLine

    back = kind.endswith("_reclaim")
    memo = f"{dict(KINDS)[kind]}: {bill.number} ({bill.reference})"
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
        bill=bill, kind=kind, reason=reason, date=day, period=open_month(day), account=account,
        input_accounts={head: input_accounts[head] for head in HEADS if figures[head]}, journal_entry=entry,
        **figures)


def _input_accounts(ledgers):
    return {head: getattr(ledgers, f"input_{head}_id") for head in HEADS}


def _rule37(claim, day, ledgers, dry_run):
    """Book the difference between what Rule 37 has reversed on `day` and what stands reversed."""
    bill = claim.bill
    due = rule37_due(bill, claim, day)
    held = standing(bill, "rule37", "rule37_reclaim")
    more = {head: max(due[head] - held[head], ZERO) for head in HEADS}
    back = {head: max(held[head] - due[head], ZERO) for head in HEADS}
    done = []
    for kind, figures in (("rule37", more), ("rule37_reclaim", back)):
        if not any(figures.values()):
            continue
        reason = (f"Not paid within {RULE_37_DAYS} days of {bill.bill_date:%d %b %Y}: {bill.amount_due()} unpaid."
                  if kind == "rule37" else f"Paid: {bill.amount_due()} unpaid now.")
        if dry_run:
            done.append({"bill": bill.pk, "number": bill.number, "kind": kind, "reason": reason, **figures})
            continue
        if kind == "rule37":
            account, accounts = ledgers.credit_on_hold, _input_accounts(ledgers)
        else:
            # Given back to the accounts it was taken from (mistake 4): the last reversal's.
            last = CreditReversal.objects.filter(bill=bill, kind="rule37").order_by("-pk").first()
            account, accounts = last.account, {head: last.input_accounts.get(head) for head in HEADS}
        done.append(_book(bill, kind, figures, day, account, accounts, reason))
    return done


def review(dry_run=False):
    """
    The credit review, as at the plant's today: every bill whose credit a filed GSTR-3B claimed, Rule 37
    worked again on its payments as they stand, and the difference booked. With `dry_run`, what it would book,
    and nothing written (the GSTR-3B warns with it). One review at a time: it holds the ledger accounts' row.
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
        claims = CreditClaim.objects.filter(table="4A5", bill__debits__isnull=True).select_related("bill").order_by(
            "bill_id")
        for claim in claims:
            done.extend(_rule37(claim, day, ledgers, dry_run))
        return done


def reported(period):
    """{table: {head: amount}} and the rows: what the events reported in `period`'s GSTR-3B come to."""
    tables = defaultdict(lambda: {head: ZERO for head in HEADS})
    rows = []
    for row in CreditReversal.objects.filter(period=period).select_related("bill"):
        table = TABLE_OF[row.kind]
        for head in HEADS:
            tables[table][head] += getattr(row, head)
        rows.append({"id": row.pk, "bill": row.bill_id, "number": row.bill.number, "reference": row.bill.reference,
                     "kind": row.kind, "table": table, "date": row.date, "reason": row.reason, **row.figures()})
    return {table: dict(figures) for table, figures in tables.items()}, rows
