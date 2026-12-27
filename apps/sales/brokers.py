"""
Broker commission (w2-sal, part 2; calc_w2-sal/part2_scenarios.py, BROKER COMMISSION).

A broker who brought an order is paid a commission on what it bills: a percent of the goods' value, or an amount
for each unit of goods, written on the order (from a scheme, or typed) and kept there, so a scheme changed later
moves nothing already agreed. Freight and other charges billed beside the goods earn none.

- Accrued as each invoice posts: Dr brokerage (an expense) / Cr brokerage accrued, the broker named on the line.
  Kept as a BrokerCommission with the value and units it was worked on and the accounts it posted to.
- Taken back as a credit note on that invoice posts, in proportion to the goods' value it gives back. Worked on
  the running total, so the parts add to the whole: 1.5% of 3,333.33 is 50.00, and three thirds taken back are
  16.67, 16.66 and 16.67. A note after the broker has billed leaves the accrual owed back by the broker: the
  broker's next bill nets it, and where more is taken back than accrued since, the bill is a recovery (less than
  nothing: Dr broker payable / Cr brokerage accrued), so the accrual clears and the payable carries what is owed.
- Billed by the broker (BrokerBill): every accrual and take-back not yet billed, up to the bill's day, in one bill,
  dated no earlier than the broker's latest standing bill of the year (its deduction counted the year to then).
  Tax is deducted under section 194H at the rate the statutory data dates for the day (accounting.tds, confirmed
  by the accountant; 2% with a PAN, 20% without) once the year's commission to the broker passes 20,000, and the
  year's earlier untaxed bills are caught up with the bill that passes it (TdsSection.owed, the arithmetic shared
  with every other deduction). Dr brokerage accrued / Cr broker payable (the net) / Cr TDS payable. The broker is
  paid against the payable like any other party (accounting Payment).
- A bill is voided, never edited: its entry reversed on a day correction_date allows, its accruals free for the
  next bill. Refused once paid (the payable no longer holds its net), and while a later bill of the year stands
  (that bill's deduction counted this one: void the later first).

What is still to come here: the deductions are listed for 26Q and paid over by challan in purchasing, which knows
only its own bills; until it reads broker_tds_rows (left in the w2-sal report) a 194H challan pays only bills'.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.accounting.models import Account, JournalEntry, JournalLine, round_money
from apps.accounting.tds import deduction_terms, financial_year
from apps.core.models import (AuditModel, DocumentSequence, Party, PartyRole, correction_date, lock_rows,
                              require_role, serialised, to_date)

ZERO = Decimal("0")


class BrokerBasis(models.TextChoices):
    PERCENT = "percent", "Percent of the goods' value"
    PER_UNIT = "per_unit", "An amount for each unit of goods"


class BrokerScheme(AuditModel):
    """A commission a broker is usually paid: picked on an order, which keeps its basis and rate."""

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=128)
    basis = models.CharField(max_length=16, choices=BrokerBasis.choices, default=BrokerBasis.PERCENT)
    rate = models.DecimalField(max_digits=12, decimal_places=4,
                               help_text="The percent of the goods' value, or the amount for each unit.")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]
        constraints = [models.CheckConstraint(check=Q(rate__gt=0), name="broker_scheme_rate_positive")]

    def __str__(self):
        return f"{self.code} {self.name}"


def settle_the_orders_broker(order, before):
    """
    SalesOrder.save asks it: a broker is a party paid as a vendor; a scheme picked writes its basis and rate onto
    the order; a broker carries a basis and a rate, and nothing does without one. Fixed once an invoice of the
    order has posted: the commission was accrued at those terms.
    """
    if order.broker_scheme_id and (before is None or before.get("broker_scheme_id") != order.broker_scheme_id
                                   or order.broker_rate is None):
        order.broker_basis, order.broker_rate = order.broker_scheme.basis, order.broker_scheme.rate
    if order.broker_id is None:
        if order.broker_scheme_id or order.broker_rate is not None:
            raise ValidationError({"broker": ["Name the broker the commission is paid to."]})
        order.broker_basis = ""
    else:
        require_role(order.broker, PartyRole.VENDOR)
        if order.broker_rate is None or order.broker_rate <= 0 or not order.broker_basis:
            raise ValidationError({"broker_rate": ["Give the broker's commission: a scheme, or a basis and a rate."]})
    if before is not None and (before["broker_id"], before["broker_basis"], before["broker_rate"]) != (
            order.broker_id, order.broker_basis, order.broker_rate):
        from .models import Invoice, OrderStatus

        # Part of what was confirmed (and approved, where it needed approval): a broker added or a rate raised on a
        # confirmed order is commission nobody confirmed. A rep put a 25% broker on a confirmed 10,000.00 order and
        # its invoice accrued 2,500.00 (review of w2-sal, probe test_F; "approve, then add a line", mistake 5).
        if before["status"] != OrderStatus.DRAFT:
            raise ValidationError({"broker": [f"{order} has been confirmed with its broker's terms as they stood; "
                                              "they cannot change now. Cancel it and take a new order, which is "
                                              "confirmed (and approved) again."]})
        if Invoice.objects.filter(posted=True, credits__isnull=True, debits__isnull=True, is_down_payment=False
                                  ).filter(Q(sales_order=order) | Q(lines__order_line__order=order)).exists():
            raise ValidationError({"broker": [f"{order} has been invoiced, and commission accrued on the broker's "
                                              "terms as they stood; they cannot change now."]})


def refuse_typing_broker_terms(order, attrs, user):
    """
    The order's API asks it of what is sent: a broker's scheme is the sales manager's (BrokerScheme), and a rep
    picks one; typing a basis or a rate that is not the picked scheme's is setting a scheme, asked as such
    (sales.change_brokerscheme). A scheme picked writes its own terms (settle_the_orders_broker), so they are
    not typed.
    """
    if "broker_basis" not in attrs and "broker_rate" not in attrs:
        return
    stored_scheme = order.broker_scheme if order is not None else None
    scheme = attrs.get("broker_scheme", stored_scheme)
    stored = (order.broker_basis, order.broker_rate) if order is not None else ("", None)
    basis, rate = attrs.get("broker_basis", stored[0]), attrs.get("broker_rate", stored[1])
    if scheme is not None and (scheme != stored_scheme or rate is None):
        return  # the scheme just picked writes its terms over what was sent
    if (basis, rate) == stored or not rate:
        return
    if scheme is not None and (basis, rate) == (scheme.basis, scheme.rate):
        return
    if not user.has_perm("sales.change_brokerscheme"):
        from rest_framework.exceptions import PermissionDenied

        raise PermissionDenied("A broker's commission is a scheme the sales manager keeps: pick one. You may not "
                               "type a basis or a rate of your own.")


def _origin(line):
    """
    The invoice line a note's line corrects, followed back to the invoice that billed the goods: a credit note's
    line its credited line, a debit note's its debited line (O844), a credit note on a debit note through both.
    """
    while line.credits_line_id or line.debits_line_id:
        line = line.credits_line if line.credits_line_id else line.debits_line
    return line


def _raises_the_price(line):
    """A debit note's line, or a credit note's line taking one back: value with no goods of its own (O844)."""
    while line.credits_line_id:
        line = line.credits_line
    return bool(line.debits_line_id)


def _order_id_of(line):
    """The order whose goods an invoice line bills: its order line's, else its invoice's; a note's line, its invoice
    line's (a note names no order)."""
    source = _origin(line)
    if source.order_line_id:
        return source.order_line.order_id
    return source.invoice.sales_order_id


def brokered_order(invoice):
    """
    The brokered order whose goods `invoice` bills, or None: the order it names, or an order one of its lines
    names. An invoice naming no order whose line billed a brokered order's goods accrued nothing (review of w2-sal,
    probe test_T). One invoice billing two brokered orders' goods is refused: one commission an invoice.
    """
    from .models import SalesOrder

    ids = {_order_id_of(line) for line in invoice.lines.all() if not _origin(line).is_charge()} - {None}
    brokered = list(SalesOrder.objects.filter(pk__in=ids, broker__isnull=False).select_related("broker")
                    .order_by("pk"))
    if len(brokered) > 1:
        raise ValidationError(f"{invoice.number or 'This invoice'} bills the goods of {brokered[0]} and "
                              f"{brokered[1]}, each with its own broker: invoice each order apart.")
    return brokered[0] if brokered else None


def _units(line):
    """A goods line's quantity in its item's stocking unit (a sack), and that unit: 10 dozen is 120 each."""
    source = line.credits_line if line.credits_line_id else line
    uom = source.order_line.uom if source.order_line_id else None
    if line.item_id is None:
        return line.quantity, None
    return line.item.to_stock_quantity(line.quantity, uom), line.item.uom


def _goods(invoice, order, basis):
    """
    (value in rupees, units) of `invoice`'s goods lines of `order` a commission is worked on: charges earn none.
    Units are counted in the items' stocking unit: summed as each line was written, 10 dozen and 30 each were 40
    and paid 0.15 a sack as 6.00 where 150 sacks earn 22.50 (review of w2-sal, probe test_B). A per-unit commission
    on goods counted in two kinds of unit has no one count, and is refused.
    """
    lines = [line for line in invoice.lines.all() if not _origin(line).is_charge() and _order_id_of(line) == order.pk]
    value = sum((line.net_amount() for line in lines), ZERO)
    # A debit note raises the price of goods already billed and counted (O844): it carries value and no units, and
    # a credit note on it gives back value alone.
    counted = [_units(line) for line in lines if not _raises_the_price(line)]
    units = sum((quantity for quantity, _uom in counted), ZERO)
    kinds = {uom.pk: uom for _quantity, uom in counted if uom is not None}
    if basis == BrokerBasis.PER_UNIT and len(kinds) > 1:
        named = " and ".join(sorted(str(uom) for uom in kinds.values()))
        raise ValidationError(f"{order.broker} is paid for each unit of goods, and {invoice.number or 'this invoice'} "
                              f"bills goods counted in {named}: there is no one count. Invoice them apart.")
    rate = invoice.exchange_rate or Decimal("1")
    return round_money(value * rate), units


class BrokerCommission(AuditModel):
    """What one posted invoice accrued for its order's broker, or one credit note on it took back (signed)."""

    invoice = models.OneToOneField("sales.Invoice", on_delete=models.PROTECT, related_name="broker_commission",
                                   editable=False)
    broker = models.ForeignKey(Party, on_delete=models.PROTECT, related_name="broker_commissions", editable=False)
    date = models.DateField(editable=False)
    basis = models.CharField(max_length=16, choices=BrokerBasis.choices, editable=False)
    rate = models.DecimalField(max_digits=12, decimal_places=4, editable=False)
    value = models.DecimalField(max_digits=18, decimal_places=2, editable=False,
                                help_text="The goods' value in rupees it was worked on; on a note, what it gave back.")
    quantity = models.DecimalField(max_digits=18, decimal_places=4, editable=False)
    amount = models.DecimalField(max_digits=18, decimal_places=2, editable=False,
                                 help_text="Accrued (more than nothing) or taken back (less).")
    takes_back = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="taken_back",
                                   editable=False)
    journal_entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="+", editable=False)
    expense_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+", editable=False)
    accrued_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+", editable=False)
    broker_bill = models.ForeignKey("sales.BrokerBill", null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="commissions", editable=False)

    # Kept as made (core.models.kept_as_made): only the bill that takes it in, and lets it go when voided.
    WRITTEN_AFTER = ("broker_bill",)
    WRITTEN_AGAIN = {"broker_bill": "taken in by the broker's bill, and let go when that bill is voided"}
    CORRECTED_BY = "taken back by a credit note on its invoice"

    class Meta:
        ordering = ["date", "pk"]
        constraints = [
            models.CheckConstraint(check=~Q(amount=0), name="broker_commission_moves_money"),
            models.CheckConstraint(check=Q(value__gte=0) & Q(quantity__gte=0), name="broker_commission_on_goods"),
        ]

    def __str__(self):
        return f"{self.broker} {self.amount} on {self.invoice}"

    def delete(self, *args, **kwargs):
        raise ValidationError("A commission accrued is a posted fact: a credit note takes it back.")


def _post(day, reference, memo, broker, debit_account, credit_account, amount):
    entry = JournalEntry.objects.create(date=day, reference=reference, memo=memo)
    JournalLine.objects.create(entry=entry, account=debit_account, party=broker, debit=amount, description=memo)
    JournalLine.objects.create(entry=entry, account=credit_account, party=broker, credit=amount, description=memo)
    entry.post()
    return entry


def accrue(invoice):
    """Invoice.post asks it, inside its transaction: the commission its order's broker earns, or a note takes back."""
    from .sales_settings import SalesSettings

    if invoice.is_down_payment or invoice.is_opening_balance:
        return None
    if invoice.credits_id:
        return _take_back(invoice)
    order = brokered_order(invoice)
    if order is None:
        return None
    if invoice.debits_id and order.broker_basis != BrokerBasis.PERCENT:
        # A debit note raises the price, not the goods: a broker paid by the unit earns nothing more on it. One paid a
        # percentage earns it on the raise as on the goods (O844): a 10,000.00 debit note at 2% accrues 200.00, and a
        # credit note on the debit note takes it back as any credit note does.
        return None
    value, units = _goods(invoice, order, order.broker_basis)
    amount = round_money(value * order.broker_rate / 100 if order.broker_basis == BrokerBasis.PERCENT
                         else units * order.broker_rate)
    if amount <= 0:
        return None
    expense = SalesSettings.account("brokerage_expense", f"{invoice.number} accrues {amount} for {order.broker}")
    accrued = SalesSettings.account("brokerage_accrued", f"{invoice.number} accrues {amount} for {order.broker}")
    memo = f"Brokerage to {order.broker.name} on {invoice.number}"
    entry = _post(invoice.invoice_date, invoice.number, memo, order.broker, expense, accrued, amount)
    return BrokerCommission.objects.create(
        invoice=invoice, broker=order.broker, date=invoice.invoice_date, basis=order.broker_basis,
        rate=order.broker_rate, value=value, quantity=units, amount=amount, journal_entry=entry,
        expense_account=expense, accrued_account=accrued)


def _take_back(note):
    original = BrokerCommission.objects.filter(invoice_id=note.credits_id).first()
    if original is None:
        return None
    lock_rows(original)
    order = brokered_order(original.invoice)
    if order is None:
        return None
    value, units = _goods(note, order, original.basis)
    if value <= 0:
        return None
    earlier = original.taken_back.aggregate(value=Sum("value"), amount=Sum("amount"))
    given_back = (earlier["value"] or ZERO) + value
    taken = -(earlier["amount"] or ZERO)
    # The running total, so the parts add to the whole; all of the value given back takes back all that is left.
    target = original.amount if given_back >= original.value else round_money(
        original.amount * given_back / original.value)
    amount = target - taken
    if amount <= 0:
        return None
    memo = f"Brokerage to {original.broker.name} taken back by {note.number}"
    entry = _post(note.invoice_date, note.number, memo, original.broker, original.accrued_account,
                  original.expense_account, amount)
    return BrokerCommission.objects.create(
        invoice=note, broker=original.broker, date=note.invoice_date, basis=original.basis, rate=original.rate,
        value=value, quantity=units, amount=-amount, takes_back=original, journal_entry=entry,
        expense_account=original.expense_account, accrued_account=original.accrued_account)


def _standing_bills(broker, start, end):
    return BrokerBill.objects.filter(broker=broker, bill_date__gte=start, bill_date__lte=end,
                                     voided_entry__isnull=True)


class BrokerBill(AuditModel):
    """A broker's bill for the commission accrued and not yet billed, with tax deducted under 194H."""

    number = models.CharField(max_length=32, blank=True, editable=False)
    broker = models.ForeignKey(Party, on_delete=models.PROTECT, related_name="broker_bills")
    bill_date = models.DateField()
    reference = models.CharField(max_length=64, blank=True, help_text="The broker's own bill number.")
    amount = models.DecimalField(max_digits=18, decimal_places=2, editable=False,
                                 help_text="Billed (more than nothing), or taken back from the broker (less): a "
                                           "recovery of commission given back after they billed it.")
    section = models.ForeignKey("accounting.TdsSection", on_delete=models.PROTECT, related_name="+", editable=False)
    tds_rate = models.DecimalField(max_digits=7, decimal_places=4, editable=False)
    rate_row = models.ForeignKey("accounting.TdsRate", null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="+", editable=False,
                                 help_text="The section's dated rate it was deducted at; empty at the broker's own.")
    pan = models.CharField(max_length=10, blank=True, editable=False)
    tds_base = models.DecimalField(max_digits=18, decimal_places=2, editable=False,
                                   help_text="What the tax was worked on: this bill, and earlier ones it caught up.")
    tds_amount = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    caught_up_by = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="caught_up",
                                     editable=False,
                                     help_text="The later bill whose deduction took this untaxed one in.")
    journal_entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="+", editable=False)
    accrued_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+", editable=False)
    broker_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+", editable=False,
                                       help_text="The broker payable its net was credited to.")
    payable_account = models.ForeignKey(Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                        editable=False, help_text="The section's TDS payable, as it stood: kept.")
    voided_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+", editable=False)
    voided_on = models.DateField(null=True, blank=True, editable=False)
    void_reason = models.CharField(max_length=255, blank=True, editable=False)

    # What it read off the section as it billed, kept: a section moved to another account later moves nothing here.
    KEPT_FROM = {"section": ("payable_account",)}
    # Kept as made (core.models.kept_as_made): a void is written once; a later bill catching it up may come and go.
    WRITTEN_AFTER = ("voided_entry", "voided_on", "void_reason", "caught_up_by")
    WRITTEN_AGAIN = {"caught_up_by": "taken in by a later bill's deduction, and let go when that bill is voided"}
    CORRECTED_BY = "voided, saying why, and the broker billed again"

    class Meta:
        ordering = ["-bill_date", "-pk"]
        constraints = [
            models.UniqueConstraint(fields=["number"], condition=~Q(number=""), name="unique_broker_bill_number"),
            # Billed (more than nothing, tax deducted or not) or recovered (less, nothing deducted on it).
            models.CheckConstraint(check=~Q(amount=0) & Q(tds_amount__gte=0) & (Q(amount__gt=0) | Q(tds_amount=0)),
                                   name="broker_bill_moves_money"),
        ]

    def __str__(self):
        return self.number or "Broker bill"

    def net(self):
        return self.amount - self.tds_amount

    def delete(self, *args, **kwargs):
        raise ValidationError(f"{self} is posted: void it instead, saying why.")

    @classmethod
    def bill(cls, broker, bill_date, reference="", user=None):
        """
        Bill everything accrued for `broker` up to `bill_date` and not yet billed; tax deducted as it stands. Its
        number is taken in the one transaction that makes the bill, so a refusal gives it back with everything else.
        """
        from apps.accounting.models import TdsSection

        from .sales_settings import SalesSettings

        bill_date = to_date(bill_date)
        if bill_date is None:
            raise ValidationError({"bill_date": ["The day of the broker's bill."]})
        with transaction.atomic():
            lock_rows(broker)
            rows = list(BrokerCommission.objects.select_for_update(no_key=True).filter(
                broker=broker, broker_bill__isnull=True, date__lte=bill_date).order_by("pk"))
            amount = sum((row.amount for row in rows), ZERO)
            if amount == 0:
                owed = "nothing" if not rows else "nothing: what was taken back meets what was accrued"
                raise ValidationError(f"{broker} is owed {owed} in commission up to {bill_date:%d %b %Y}.")
            start, end = financial_year(bill_date)
            # The year's deduction is worked on the bills dated up to this one. A bill dated before one already
            # standing would leave that bill's deduction counted without it, and the year past 20,000 with nothing
            # deducted (review of w2-sal, probe test_G): 12,000 and 7,000 billed on 10 and 20 June, then 5,000 on
            # 15 June, and the 480.00 owed on 24,000 was never deducted. The void asks the same of later bills.
            later = _standing_bills(broker, start, end).filter(bill_date__gt=bill_date).order_by("-bill_date",
                                                                                                "-pk").first()
            if later is not None:
                raise ValidationError({"bill_date": [
                    f"{later} is dated {later.bill_date:%d %b %Y}, and its deduction counted the year to then: date "
                    f"this bill on or after it, or void {later} first."]})
            profile = getattr(broker, "tax_profile", None)
            section = (profile.tds_section if profile is not None and profile.tds_section_id else None) or \
                TdsSection.objects.filter(code="194H").first()
            if section is None:
                raise ValidationError("No section 194H is set up: load the statutory data (setup_statutory).")
            year = _standing_bills(broker, start, bill_date)
            untaxed = list(year.filter(tds_base=0, caught_up_by__isnull=True))
            if amount > 0:
                section, rate, pan, rate_row = deduction_terms(broker, section, bill_date)
                year_before = year.aggregate(total=Sum("amount"))["total"] or ZERO
                base, tax, caught_up = section.owed(rate, amount, year_before, sum((b.amount for b in untaxed), ZERO))
            else:
                # More taken back than accrued, after the broker billed it: a recovery (a debit note to the broker).
                # Left on brokerage accrued, the debit could be cleared only by a later bill large enough to net it,
                # and with no more business it stayed there for good (review of w2-sal, probe test_J). Moved to
                # the broker's payable, where their next payment nets it or they pay it back. Nothing is deducted
                # on it; it lowers the year's commission the next bill's deduction counts.
                rate, pan, rate_row = ZERO, (profile.pan if profile is not None else ""), None
                base, tax, caught_up = ZERO, ZERO, False
            if tax and section.payable_account_id is None:
                raise ValidationError(f"{section} has no TDS payable account: name one on the section first.")
            accrued = {row.accrued_account_id for row in rows}
            if len(accrued) != 1:
                raise ValidationError("These accruals sit on more than one account; bill each account's apart.")
            payable = SalesSettings.account("broker_payable", f"{broker}'s bill for {amount} is owed somewhere")
            number = DocumentSequence.next_for("sales.broker_bill", bill_date, name="Broker Bills", prefix="BB-")
            memo = (f"Brokerage billed by {broker.name}" if amount > 0 else
                    f"Brokerage taken back from {broker.name}") + (f", their bill {reference}" if reference else "")
            entry = JournalEntry.objects.create(date=bill_date, reference=number, memo=memo)
            accrued_account = rows[0].accrued_account
            if amount > 0:
                JournalLine.objects.create(entry=entry, account=accrued_account, party=broker, debit=amount,
                                           description=memo)
                JournalLine.objects.create(entry=entry, account=payable, party=broker, credit=amount - tax,
                                           description=memo)
            else:
                JournalLine.objects.create(entry=entry, account=payable, party=broker, debit=-amount, description=memo)
                JournalLine.objects.create(entry=entry, account=accrued_account, party=broker, credit=-amount,
                                           description=memo)
            if tax:
                JournalLine.objects.create(entry=entry, account=section.payable_account, party=broker, credit=tax,
                                           description=f"TDS {section.code} on {number}")
            entry.post()
            bill = BrokerBill.objects.create(
                number=number, broker=broker, bill_date=bill_date, reference=reference, amount=amount,
                section=section, tds_rate=rate, rate_row=rate_row, pan=pan, tds_base=base, tds_amount=tax,
                journal_entry=entry, accrued_account=accrued_account, broker_account=payable,
                payable_account=section.payable_account if tax else None, created_by=user, updated_by=user)
            BrokerCommission.objects.filter(pk__in=[row.pk for row in rows]).update(broker_bill=bill)
            if caught_up:
                BrokerBill.objects.filter(pk__in=[b.pk for b in untaxed]).update(caught_up_by=bill)
            return bill

    def payable_left(self):
        """What the payable still holds for the broker: what this bill's net may be paid from."""
        rows = JournalLine.objects.filter(account=self.broker_account, party=self.broker, entry__posted=True
                                          ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
        return (rows["credit"] or ZERO) - (rows["debit"] or ZERO)

    def locked_before_it(self):
        """What a void reaches besides the bill: its broker's year, and the earlier untaxed bills it caught up."""
        return [self.broker, *BrokerBill.objects.filter(caught_up_by=self).order_by("pk")]

    @serialised("voided_entry", held_first=True)
    def void(self, reason, on_date=None):
        """The bill was wrong: its entry reversed, its accruals free for the next bill, earlier ones it caught up untaxed."""
        reason = (reason or "").strip()
        if not reason:
            raise ValidationError({"reason": ["Say why the bill is voided."]})
        if self.voided_entry_id:
            raise ValidationError(f"{self} was voided on {self.voided_on:%d %b %Y}.")
        with transaction.atomic():
            start, end = financial_year(self.bill_date)
            later = _standing_bills(self.broker, start, end).filter(
                Q(bill_date__gt=self.bill_date) | Q(bill_date=self.bill_date, pk__gt=self.pk)).first()
            if later is not None:
                raise ValidationError(f"{later} came after {self} and its deduction counted it: void {later} first.")
            if self.payable_left() < self.net():
                raise ValidationError(f"{self} has been paid: the broker's payable holds less than its {self.net()}. "
                                      "Take the payment back first.")
            day = correction_date(on_date, self.bill_date, f"{self} is not voided on", "it was billed")
            self.voided_entry = self.journal_entry.create_reversal(entry_date=day, memo=f"Voided: {self.journal_entry.memo}")
            self.voided_on = day
            self.void_reason = reason[:255]
            super().save(update_fields=["voided_entry", "voided_on", "void_reason", "updated_at"])
            BrokerCommission.objects.filter(broker_bill=self).update(broker_bill=None)
            BrokerBill.objects.filter(caught_up_by=self).update(caught_up_by=None)
        return self


def broker_tds_rows(start, end):
    """The quarter's 194H deductions on broker bills, as the TDS return lists them (for purchasing's tds_return)."""
    start, end = to_date(start), to_date(end)
    rows = []
    for bill in BrokerBill.objects.filter(bill_date__gte=start, bill_date__lte=end, tds_amount__gt=0).filter(
            Q(voided_on__isnull=True) | Q(voided_on__gt=end)).select_related("broker", "section"):
        rows.append({"bill": bill.number, "date": bill.bill_date, "section": bill.section.code,
                     "vendor": bill.broker.name, "pan": bill.pan or "PANNOTAVBL", "base": bill.tds_base,
                     "rate_percent": bill.tds_rate, "amount": bill.tds_amount})
    return rows


def brokers_owed(as_of=None):
    """Each broker's commission: accrued, taken back, billed, tax deducted, and what is still to bill."""
    as_of = to_date(as_of) or timezone.localdate()
    out = {}
    for row in BrokerCommission.objects.filter(date__lte=as_of).select_related("broker"):
        line = out.setdefault(row.broker_id, {"broker": row.broker_id, "name": row.broker.name, "accrued": ZERO,
                                              "taken_back": ZERO, "billed": ZERO, "tds": ZERO, "to_bill": ZERO})
        line["accrued" if row.amount > 0 else "taken_back"] += abs(row.amount)
        if row.broker_bill_id is None:
            line["to_bill"] += row.amount
    for bill in BrokerBill.objects.filter(bill_date__lte=as_of, voided_entry__isnull=True).select_related("broker"):
        line = out.setdefault(bill.broker_id, {"broker": bill.broker_id, "name": bill.broker.name, "accrued": ZERO,
                                               "taken_back": ZERO, "billed": ZERO, "tds": ZERO, "to_bill": ZERO})
        line["billed"] += bill.amount
        line["tds"] += bill.tds_amount
    return sorted(out.values(), key=lambda line: line["name"])
