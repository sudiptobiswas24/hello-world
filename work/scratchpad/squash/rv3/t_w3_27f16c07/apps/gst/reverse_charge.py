"""
Reverse charge after the books: the self-invoice, the payment voucher, the
tax paid in cash, and the electronic cash ledger it is paid through.

The law, as it stood on 26 October 2026 (the report to the tax adviser lists
what was not confirmed from the Gazette text):

- Self-invoice. CGST Act s.31(3)(f), as amended by the Finance (No. 2) Act
  2024 (s.117, in force 1 November 2024, notification 17/2024-CT): a
  registered person liable under s.9(3) or 9(4) issues an invoice for what
  it receives from a supplier "who is not registered on the date of receipt".
  CGST Rule 47A (notification 20/2024-CT, 8 October 2024, from 1 November
  2024): within thirty days from the date of receipt of the supply. Rule 46
  sets its contents and a consecutive serial number in one or more series.
  Circular 211/5/2024-GST: the credit's s.16(4) year is the year the
  self-invoice is issued.
- Payment voucher. s.31(3)(g) and Rule 52: at the time of paying the supplier
  of any supply under reverse charge, registered or not.
- Paid in cash. s.2(82): output tax excludes tax payable on reverse charge;
  s.49(4): the electronic credit ledger pays only output tax. So reverse
  charge is paid from the electronic cash ledger (s.49(1), deposited by
  challan, Rule 87 and form PMT-06, identified by its CPIN), and GSTR-3B
  table 6.1 shows it in the cash column.
- Credit after payment. Rule 36(1)(b): credit on a self-invoice is "subject
  to the payment of tax"; s.16(2)(c) generally. So 4(A)(3) reads what was paid
  (gst.returns), never what was owed.

Decided here (g24 brief): a self-invoice is numbered from its own series
(gst.self_invoice), made from the bill (as the bill posts when that is within
the thirty days, g38: raise_self_invoice), refused past the thirty days, and
taken back only by a cancellation; the reverse-charge tax is cleared only by
a GstCashPayment; a debit note that takes the whole supply back cancels its
self-invoice; a void of the supplier's payment cancels its voucher.
"""

import datetime
import re
from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounting.challans import PaidChallan
from apps.accounting.mixins import tax_in_parts
from apps.accounting.models import Account, AccountType, JournalEntry, JournalLine, Payment, round_money
from apps.core.models import (
    AuditModel,
    Company,
    DocumentSequence,
    correction_date,
    day_that_has_come,
    lock_rows,
    numbering_first,
    serialised,
    takes_back,
    to_date,
)
from apps.purchasing.models import Bill, BillLineTax, BillPayment

ZERO = Decimal("0")
HEADS = ("igst", "cgst", "sgst", "cess")
# CGST Rule 47A: within thirty days from the date of receipt of the supply.
SELF_INVOICE_DAYS = 30
CPIN = re.compile(r"^\d{14}$")


def reported_bills():
    """The bills a return reports: posted, no prepayment, nothing brought in at go-live (as returns._bills)."""
    return Bill.objects.filter(posted=True, is_prepayment=False, is_opening_balance=False).exclude(
        debits__is_prepayment=True).exclude(debits__is_opening_balance=True, corrects_old_supply=False)


def _base(row, bill):
    return round_money(row.amount * (bill.exchange_rate or Decimal("1")))


def reverse_charge_figures(bill):
    """{taxable, igst, cgst, sgst, cess} the bill bore under reverse charge, in base, as it posted."""
    figures = {head: ZERO for head in HEADS} | {"taxable": ZERO}
    for line in bill.lines.all():
        rows = [row for row in line.recorded_taxes.all() if row.reverse_charge and row.gst_head in HEADS]
        if rows:
            figures["taxable"] += round_money(line.net_amount() * (bill.exchange_rate or Decimal("1")))
        for row in rows:
            figures[row.gst_head] += _base(row, bill)
    return figures


def _figures_after_notes(bill):
    """{head: tax} of the bill's reverse-charge tax less what its posted debit notes took back, in base."""
    figures = {head: reverse_charge_figures(bill)[head] for head in HEADS}
    for note in bill.debit_notes.filter(posted=True):
        noted = reverse_charge_figures(note)
        figures = {head: figures[head] - noted[head] for head in HEADS}
    return figures


def _left_after_notes(bill):
    """The bill's reverse-charge tax less what its posted debit notes took back, in base."""
    return sum(_figures_after_notes(bill).values(), ZERO)


def received_on(bill):
    """
    The day the supply was received, which Rule 47A's thirty days count from: the first goods receipt of the
    order lines the bill bills, when there is one; the bill's own date only when there is none (a service, or
    goods billed with no receipt). Never the earlier of the two: a bill dated 1 September for goods received on
    the 20th ran the limit out on 1 October instead of 20 October (review_rcm F3).
    """
    from apps.purchasing.models import _receipt_dates

    received = [day for line in bill.lines.all() if line.order_line_id
                for day, quantity in _receipt_dates(line.order_line) if quantity > 0]
    return min(received) if received else to_date(bill.bill_date)


def keep_as_issued(document):
    """
    What a self-invoice or payment voucher prints of the plant, kept as it is issued (O552): the recipient's GSTIN
    and the letterhead. The printout read GstSettings.active() and the company as they stood on the day it was
    printed, so a GSTIN changed in 2027 reprinted SI-2026-00001 with the new one. Read here, at the event, once.
    """
    from apps.accounting.gst import GstSettings
    from apps.core.documents import issuer

    registration = GstSettings.active()
    document.recipient_gstin = registration.gstin if registration else ""
    document.letterhead = issuer(Company.get())


class SelfInvoice(AuditModel):
    """
    The invoice the company issues itself for a supply under reverse charge from a supplier not registered
    on the date of receipt (s.31(3)(f), Rule 47A). Posts nothing: the bill booked the tax. Cancelled, never
    edited or deleted.
    """

    number = models.CharField(max_length=32, unique=True, editable=False)
    bill = models.ForeignKey(Bill, on_delete=models.PROTECT, related_name="self_invoices")
    date = models.DateField(help_text="The day it was issued: within thirty days of receiving the supply.")
    received_on = models.DateField(editable=False, help_text="The day the supply was received, as it was issued.")
    supplier_name = models.CharField(max_length=255, editable=False)
    place_of_supply = models.CharField(max_length=2, blank=True, editable=False)
    taxable = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    igst = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    cgst = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    sgst = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    cess = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    cancelled_on = models.DateField(null=True, blank=True, editable=False)
    cancellation_reason = models.CharField(max_length=255, blank=True, editable=False)
    recipient_gstin = models.CharField(
        max_length=15, blank=True, editable=False,
        help_text="The plant's GSTIN as it was issued under: the recipient's, who pays the tax (Rule 46).")
    letterhead = models.JSONField(
        default=dict, blank=True, editable=False,
        help_text="The company as the page's head and foot printed it when issued (core.documents.issuer).")

    # Why it was cancelled too, as cancel() wrote it (super().save, past this); its cancellation itself is kept by
    # core's correction_stands (O637).
    FIXED = ("number", "bill_id", "date", "received_on", "supplier_name", "place_of_supply", "taxable",
             *HEADS, "recipient_gstin", "letterhead", "cancellation_reason")
    # The printout reads only what is kept (audit_invariants: kept_settings_read_live).
    PRINTED_BY = ("render_self_invoice_pdf",)

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [models.UniqueConstraint(fields=["bill"], condition=Q(cancelled_on__isnull=True),
                                               name="one_standing_self_invoice_per_bill")]

    def __str__(self):
        return self.number

    def save(self, *args, **kwargs):
        if self._state.adding:
            keep_as_issued(self)
        else:
            before = SelfInvoice.objects.get(pk=self.pk)
            if any(getattr(before, field) != getattr(self, field) for field in self.FIXED):
                raise ValidationError("A self-invoice issued is not changed; cancel it and issue another.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A self-invoice issued is a document of the series; cancel it.")

    def tax(self):
        return sum((getattr(self, head) for head in HEADS), ZERO)

    @classmethod
    def issue(cls, bill, on_date=None):
        with transaction.atomic():
            lock_rows(bill)  # one self-invoice per bill: a second issue waits, then finds the first
            day = day_that_has_come(on_date or timezone.localdate(), f"A self-invoice for {bill} is not issued on")
            if not bill.posted or bill.is_debit_note() or bill.is_prepayment or bill.is_opening_balance:
                raise ValidationError(f"{bill} is not a posted bill for a supply received; a self-invoice is "
                                      "made from one.")
            figures = reverse_charge_figures(bill)
            if not any(figures[head] for head in HEADS):
                raise ValidationError(f"{bill.number} bears no tax under reverse charge; its supplier's invoice is "
                                      "the document.")
            if bill.party_gstin:
                raise ValidationError(
                    f"{bill.vendor} was registered ({bill.party_gstin}) when {bill.number} posted: the supplier's "
                    "own tax invoice is the document, and no self-invoice is issued (s.31(3)(f)).")
            standing = cls.objects.filter(bill=bill, cancelled_on__isnull=True).first()
            if standing is not None:
                # Named, with why one may stand unasked: raised as the bill posted (raise_self_invoice), within
                # thirty days of receipt counted to the day it posted. A fixture that posts such a bill near the day
                # the suite runs and issues by hand meets this on some days only (O553).
                raise ValidationError(
                    f"{bill.number} has a self-invoice standing, {standing.number} of {standing.date:%d-%m-%Y} (a "
                    "bill that posts within Rule 47A's thirty days of receipt is given one as it posts); cancel it "
                    "before issuing another.")
            if _left_after_notes(bill) <= 0:
                raise ValidationError(f"Debit notes took back all of {bill.number}'s supply; there is nothing "
                                      "received to invoice.")
            received = received_on(bill)
            if day < received:
                raise ValidationError(f"A self-invoice for {bill.number} is not issued on {day}: the supply was "
                                      f"received on {received}.")
            last = received + datetime.timedelta(days=SELF_INVOICE_DAYS)
            if day > last:
                raise ValidationError(
                    f"The self-invoice for {bill.number} was due within {SELF_INVOICE_DAYS} days of receiving the "
                    f"supply on {received:%d %b %Y}, by {last:%d %b %Y} (CGST Rule 47A); it is not issued on "
                    f"{day:%d %b %Y} here. Take it to the tax adviser: a late one carries interest and may "
                    "carry a penalty.")
            number = DocumentSequence.next_for("gst.self_invoice", day, name="Self-invoices (reverse charge)",
                                               prefix="SI-")
            made = cls.objects.create(
                number=number, bill=bill, date=day, received_on=received, supplier_name=bill.vendor.name,
                place_of_supply=bill.place_of_supply, taxable=figures["taxable"],
                **{head: figures[head] for head in HEADS})
            # Tax already paid in cash waited for this document; its credit is claimed now.
            take_credit(_paid_rows_of(bill), day)
            return made

    @serialised("cancelled_on")
    @takes_back
    def cancel(self, reason="", on_date=None):
        if self.cancelled_on:
            raise ValidationError(f"{self.number} was cancelled on {self.cancelled_on}.")
        reason = str(reason or "").strip()
        if not reason:
            raise ValidationError({"reason": "Say why the self-invoice is cancelled."})
        self.cancelled_on = correction_date(on_date, self.date, f"{self.number} is not cancelled on", "it was issued")
        self.cancellation_reason = reason[:255]
        super().save(update_fields=["cancelled_on", "cancellation_reason", "updated_at"])
        # The credit rested on this document (s.16(2)(a)): without it, what was claimed is taken back.
        take_back_credit(ReverseChargeCredit.objects.filter(
            paid__in=_paid_rows_of(self.bill), taken_back_entry__isnull=True), self.cancelled_on,
            f"Credit taken back: self-invoice {self.number} cancelled")
        return self


def raise_self_invoice(bill):
    """
    Bill.post's follow-up (purchasing.AFTER_BILL_POSTED), inside its transaction: a bill that posts with tax
    under reverse charge from a supplier not registered is given its self-invoice there and then, dated the
    day it posts, from the series (s.31(3)(f)). Whether a supply is under reverse charge is decided nowhere
    here: it is what the bill recorded on its lines (reverse_charge_figures), as issue() reads it.

    Not raised where Rule 47A's thirty days from receipt have run out, or the supply is dated ahead of
    today: the bill still posts, stays on awaiting_self_invoice(), which the health check names, and a
    person issues it or takes the late one to the tax adviser. Its reverse is the debit note that takes the
    whole supply back (cancel_with_a_whole_debit_note); issued, it is cancelled, never edited or deleted.
    """
    if bill.is_debit_note() or bill.is_prepayment or bill.is_opening_balance or bill.party_gstin:
        return None
    if not any(reverse_charge_figures(bill)[head] for head in HEADS):
        return None
    today, received = timezone.localdate(), received_on(bill)
    if not received <= today <= received + datetime.timedelta(days=SELF_INVOICE_DAYS):
        return None
    if SelfInvoice.objects.filter(bill=bill, cancelled_on__isnull=True).exists():
        return None
    return SelfInvoice.issue(bill, on_date=today)


def cancel_with_a_whole_debit_note(note):
    """A debit note that leaves its bill no reverse-charge tax cancels the bill's self-invoice, on its date."""
    bill = note.debits
    if bill is None:
        return
    standing = SelfInvoice.objects.filter(bill=bill, cancelled_on__isnull=True).first()
    if standing is not None and _left_after_notes(bill) <= 0:
        standing.cancel(f"Supply wholly taken back by debit note {note.number}",
                        on_date=max(to_date(note.bill_date), standing.date))


def awaiting_self_invoice(day=None):
    """
    [(bill, received, last day)] for every reverse-charge supply from a supplier unregistered when its bill
    posted that has no self-invoice standing and was not wholly debited back, oldest first.
    """
    standing = SelfInvoice.objects.filter(cancelled_on__isnull=True).values("bill")
    bills = (reported_bills().filter(debits__isnull=True, party_gstin="",
                                     lines__recorded_taxes__reverse_charge=True)
             .exclude(pk__in=standing).distinct().order_by("bill_date", "id"))
    found = []
    for bill in bills:
        if _left_after_notes(bill) <= 0:
            continue
        received = received_on(bill)
        found.append((bill, received, received + datetime.timedelta(days=SELF_INVOICE_DAYS)))
    return found


# -- The payment voucher -------------------------------------------------------

class PaymentVoucher(AuditModel):
    """
    The voucher issued at the time of paying the supplier of a supply under reverse charge (s.31(3)(g),
    Rule 52): one per payment and bill it settles. Cancelled with the payment's void, or when the allocation
    it was issued for is deleted, re-sized or re-pointed (cancel_voucher_of_allocation, O678); never edited.
    """

    number = models.CharField(max_length=32, unique=True, editable=False)
    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="+")
    bill = models.ForeignKey(Bill, on_delete=models.PROTECT, related_name="payment_vouchers")
    date = models.DateField(editable=False, help_text="The payment's date: issued at the time of paying.")
    amount = models.DecimalField(max_digits=18, decimal_places=2, editable=False,
                                 help_text="What the payment settled of the bill, in base.")
    igst = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    cgst = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    sgst = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    cess = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    cancelled_on = models.DateField(null=True, blank=True, editable=False)
    recipient_gstin = models.CharField(
        max_length=15, blank=True, editable=False,
        help_text="The plant's GSTIN as it was issued under: the recipient's, who pays the tax (Rule 52).")
    letterhead = models.JSONField(
        default=dict, blank=True, editable=False,
        help_text="The company as the page's head and foot printed it when issued (core.documents.issuer).")

    FIXED = ("number", "payment_id", "bill_id", "date", "amount", *HEADS, "recipient_gstin", "letterhead")
    PRINTED_BY = ("render_payment_voucher_pdf",)

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [models.UniqueConstraint(fields=["payment", "bill"], condition=Q(cancelled_on__isnull=True),
                                               name="one_standing_voucher_per_payment_and_bill"),
                       models.CheckConstraint(check=Q(amount__gt=0), name="payment_voucher_positive")]

    def __str__(self):
        return self.number

    def save(self, *args, **kwargs):
        if self._state.adding:
            keep_as_issued(self)
        else:
            before = PaymentVoucher.objects.get(pk=self.pk)
            if any(getattr(before, field) != getattr(self, field) for field in self.FIXED):
                raise ValidationError("A payment voucher issued is not changed; it is cancelled with its payment.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A payment voucher issued is a document of the series; void its payment.")

    @classmethod
    def issue_for(cls, payment):
        """A voucher for each reverse-charge bill the payment settles that has none standing."""
        with transaction.atomic():
            # The bills with the payment: two payments of one bill vouchered at once would each read the
            # other's voucher as not there, and both take the remainder.
            bills = list(Bill.objects.filter(payment_allocations__payment=payment).distinct().order_by("pk"))
            lock_rows(payment, *bills)
            if not payment.posted or payment.is_voided():
                raise ValidationError(f"Payment {payment.number or payment.pk} is not a posted payment standing.")
            made = []
            for allocation in _unvouchered(BillPayment.objects.filter(payment=payment)):
                bill = allocation.bill
                paid = round_money(allocation.amount * (payment.exchange_rate or Decimal("1")))
                # Each payment's share of the tax is what the payments so far carry, rounded once, less what
                # their vouchers took, and the payment that settles the bill takes what is left of it
                # (tax_in_parts). Rounded payment by payment, three thirds each rounded up came to 500.01 on
                # a tax of 500 (review_rcm F4), and a last payment of 0.01 then took -0.01 a head (O677).
                # The bill is what is left of it after its debit notes, its tax likewise: measured against
                # the bill as posted, a bill paid in full after a note never settled, and its vouchers took
                # 12.51 a head where 12.50 was left (O677). Measured in the bill's currency, as is paid of it.
                standing = PaymentVoucher.objects.filter(bill=bill, cancelled_on__isnull=True)
                before = sum(BillPayment.objects.filter(bill=bill, payment__in=standing.values("payment"))
                             .values_list("amount", flat=True), ZERO)
                whole = (bill.posted_total or bill.total()) - sum(
                    (note.posted_total or note.total() for note in bill.debit_notes.filter(posted=True)), ZERO)
                figures = _figures_after_notes(bill)
                share = dict(tax_in_parts(
                    [(head, figures[head]) for head in HEADS], allocation.amount, before, whole,
                    {head: sum(standing.values_list(head, flat=True), ZERO) for head in HEADS}, key=str))
                number = DocumentSequence.next_for("gst.payment_voucher", payment.payment_date,
                                                   name="Payment vouchers (reverse charge)", prefix="PV-")
                made.append(cls.objects.create(
                    number=number, payment=payment, bill=bill, date=payment.payment_date, amount=paid, **share))
            if not made:
                raise ValidationError(f"Payment {payment.number} settles no reverse-charge bill without a voucher.")
            return made


def _unvouchered(allocations):
    standing = PaymentVoucher.objects.filter(cancelled_on__isnull=True)
    return [allocation for allocation in allocations.select_related("bill", "payment").order_by("id")
            if allocation.amount > 0 and not allocation.bill.is_debit_note()
            and any(reverse_charge_figures(allocation.bill)[head] for head in HEADS)
            and not standing.filter(payment_id=allocation.payment_id, bill_id=allocation.bill_id).exists()]


def awaiting_payment_voucher():
    """Allocations of standing payments to reverse-charge bills with no voucher standing."""
    allocations = BillPayment.objects.filter(
        payment__posted=True, payment__voided_entry__isnull=True,
        bill__lines__recorded_taxes__reverse_charge=True).distinct()
    return [allocation for allocation in _unvouchered(allocations) if not allocation.payment.is_voided()]


def _cancel_vouchers(vouchers, on_date):
    """Cancelled on `on_date`, or the day each was issued when that is later."""
    for voucher in vouchers.filter(cancelled_on__isnull=True).order_by("id"):
        voucher.cancelled_on = max(to_date(on_date), voucher.date)
        voucher.save(update_fields=["cancelled_on", "updated_at"])


def cancel_vouchers_of(payment, on_date):
    """A void follow-up (accounting.register_void_follow_up): the payment did not happen, nor its voucher."""
    _cancel_vouchers(PaymentVoucher.objects.filter(payment=payment), on_date)


def cancel_voucher_of_allocation(stored, on_date):
    """
    An allocation follow-up (accounting.settlement.register_allocation_follow_up): the voucher said what its
    payment paid of its bill, and once that allocation is deleted, re-sized or re-pointed it does not. It is
    cancelled, and the allocation as it now stands awaits its own (awaiting_payment_voucher), measured by
    tax_in_parts as any other. Left standing, 600.00 vouchered at 15.00 a head and then deleted still stood,
    and the whole bill paid after was vouchered 10.01 a head; re-pointed, it stood on the bill it left while
    the other awaited its own (O678).
    """
    if isinstance(stored, BillPayment):
        _cancel_vouchers(PaymentVoucher.objects.filter(payment_id=stored.payment_id, bill_id=stored.bill_id),
                         on_date)


# -- The tax paid in cash ------------------------------------------------------

class GstCashPayment(PaidChallan, AuditModel):
    """
    One challan (PMT-06) paying a month's reverse-charge tax in cash: deposited into the electronic cash
    ledger from the bank, and set off from it against the tax the bills owed. Dr cash ledger / Cr bank, and
    Dr each kept reverse-charge account / Cr cash ledger, by head. Voided, never edited.
    """

    month = models.DateField(help_text="The month whose reverse-charge tax it pays (its first day).")
    date = models.DateField(help_text="The day it was paid.")
    cpin = models.CharField(max_length=14, unique=True, help_text="The challan's CPIN, 14 digits.")
    bank_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    cash_ledger_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name="+",
        help_text="The account that stands for the electronic cash ledger.")
    igst = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    cgst = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    sgst = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    cess = models.DecimalField(max_digits=18, decimal_places=2, default=ZERO, editable=False)
    journal_entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="+", editable=False)
    voided_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+", editable=False)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return f"CPIN {self.cpin}"

    def total(self):
        return sum((getattr(self, head) for head in HEADS), ZERO)

    @classmethod
    def pay(cls, month, date, bank_account, cash_ledger_account, cpin):
        """Pay in cash everything owed under reverse charge in `month` and not yet paid."""
        from apps.accounting.money import refuse_as_money_account

        from .returns import month as month_range

        start, end = month_range(f"{to_date(month):%Y-%m}") if not isinstance(month, str) else month_range(month[:7])
        cpin = str(cpin or "").strip()
        if not CPIN.match(cpin):
            raise ValidationError({"cpin": "A CPIN is the challan's 14 digits."})
        if cash_ledger_account.account_type != AccountType.ASSET or cash_ledger_account.pk == bank_account.pk:
            raise ValidationError({"cash_ledger_account": "The electronic cash ledger is money the government "
                                                          "holds for the company: an asset account of its own."})
        day = day_that_has_come(date, "A challan is not paid on")
        with transaction.atomic():
            refuse_as_money_account(bank_account)
            numbering_first()  # a raw row lock, after the company's numbering row (O257)
            waiting = _waiting(start, end)
            list(BillLineTax.objects.select_for_update(no_key=True).filter(pk__in=list(
                waiting.values_list("pk", flat=True))).order_by("pk").values_list("pk", flat=True))
            rows = list(_waiting(start, end).select_related("line__bill").order_by("pk"))  # read again, held
            if not rows:
                raise ValidationError(f"No reverse-charge tax of {start:%B %Y} is waiting to be paid.")
            latest = max(to_date(row.line.bill.bill_date) for row in rows)
            if day < latest:
                raise ValidationError(f"A challan pays tax already owed: the last of it is dated {latest:%d %b %Y}, "
                                      f"after {day:%d %b %Y}.")
            by_head, by_account, signed = defaultdict(Decimal), defaultdict(Decimal), []
            for row in rows:
                bill = row.line.bill
                amount = _base(row, bill) * (-1 if bill.is_debit_note() else 1)
                if row.owed_account_id is None:
                    raise ValidationError(f"{bill.number} kept no account its reverse charge was owed into.")
                by_head[row.gst_head] += amount
                by_account[row.owed_account_id] += amount
                signed.append((row, amount))
            if any(amount < 0 for amount in by_head.values()) or sum(by_head.values(), ZERO) <= 0:
                raise ValidationError(
                    f"Reverse-charge tax of {start:%B %Y} nets to "
                    + ", ".join(f"{head.upper()} {amount}" for head, amount in sorted(by_head.items()))
                    + ": more was taken back than owed, and nothing is paid in cash. Take it to the tax adviser.")
            memo = f"GST reverse charge for {start:%B %Y}, CPIN {cpin}"
            entry = JournalEntry.objects.create(date=day, reference=cpin, memo=memo)
            total = sum(by_head.values(), ZERO)
            for head in HEADS:
                if by_head.get(head):
                    JournalLine.objects.create(entry=entry, account=cash_ledger_account, debit=by_head[head],
                                               description=f"{head.upper()} deposited, CPIN {cpin}")
            JournalLine.objects.create(entry=entry, account=bank_account, credit=total, description=memo)
            for account_id, amount in sorted(by_account.items()):
                if amount:
                    JournalLine.objects.create(entry=entry, account_id=account_id, debit=max(amount, ZERO),
                                               credit=max(-amount, ZERO), description=memo)
            for head in HEADS:
                if by_head.get(head):
                    JournalLine.objects.create(entry=entry, account=cash_ledger_account, credit=by_head[head],
                                               description=f"{head.upper()} set off against reverse charge")
            entry.post()
            payment = cls.objects.create(month=start, date=day, cpin=cpin, bank_account=bank_account,
                                         cash_ledger_account=cash_ledger_account, journal_entry=entry,
                                         **{head: by_head.get(head, ZERO) for head in HEADS})
            GstCashPaymentRow.objects.bulk_create([
                GstCashPaymentRow(payment=payment, row=row, head=row.gst_head, account_id=row.owed_account_id,
                                  amount=amount) for row, amount in signed])
            # Paid: the credit of each tax whose document stands is claimed now; the rest waits for its
            # self-invoice (Rule 36(1)(b), s.16(2)(a)).
            take_credit(GstCashPaymentRow.objects.filter(payment=payment), day)
            return payment

    @serialised("voided_entry")
    @takes_back
    def void(self, on_date=None):
        """The challan did not go through: the tax is owed again, and its rows wait for another."""
        from apps.accounting.challans import void_challan

        entry = void_challan(self, on_date)
        # Not paid after all: the credit it earned is taken back on the void's day.
        take_back_credit(ReverseChargeCredit.objects.filter(paid__payment=self, taken_back_entry__isnull=True),
                         to_date(entry.date), f"Credit taken back: challan CPIN {self.cpin} voided")
        return entry


class GstCashPaymentRow(models.Model):
    """One reverse-charge tax a challan paid, at what it paid it, in base: a fact of the payment."""

    payment = models.ForeignKey(GstCashPayment, on_delete=models.PROTECT, related_name="rows")
    row = models.ForeignKey(BillLineTax, on_delete=models.PROTECT, related_name="+")
    head = models.CharField(max_length=8)
    account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=18, decimal_places=2)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.payment} {self.head} {self.amount}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("What a challan paid is a fact; void the challan.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("What a challan paid is a fact; void the challan.")


def _waiting(start, end):
    paid = GstCashPaymentRow.objects.filter(payment__voided_entry__isnull=True).values("row")
    return BillLineTax.objects.filter(
        reverse_charge=True, gst_head__in=HEADS, line__bill__in=reported_bills().filter(
            bill_date__gte=start, bill_date__lte=end)).exclude(pk__in=paid)


def paid_in_cash(start, end):
    """{head: amount} paid by challans standing for the months from `start` to `end`: what 6.1 and 4(A)(3) read."""
    paid = {head: ZERO for head in HEADS}
    for payment in GstCashPayment.objects.filter(month__gte=start.replace(day=1), month__lte=end,
                                                 voided_entry__isnull=True):
        for head in HEADS:
            paid[head] += getattr(payment, head)
    return paid


def cash_ledger(account):
    """
    The electronic cash ledger as the books hold it: by head, what was deposited (credit to the ledger) and
    what was set off from it (debit), the voids taking both back, against the account's balance.
    """
    from .setoff import challans_into

    heads = {head: {"deposited": ZERO, "set_off": ZERO} for head in HEADS}
    for payment in GstCashPayment.objects.filter(cash_ledger_account=account):
        sign = 0 if payment.voided_entry_id else 1
        for head in HEADS:
            heads[head]["deposited"] += sign * getattr(payment, head)
            heads[head]["set_off"] += sign * getattr(payment, head)
    # The month's set-off pays its cash by its own challan (setoff.py), tax, interest and fee: deposited and set
    # off at once. Left out, the ledger showed only reverse-charge challans (drive gst5).
    for made, deposited in challans_into(account.pk):
        sign = 0 if made.voided_on else 1
        for head in HEADS:
            heads[head]["deposited"] += sign * deposited[head]
            heads[head]["set_off"] += sign * deposited[head]
    for totals in heads.values():
        totals["balance"] = totals["deposited"] - totals["set_off"]
    lines = JournalLine.objects.filter(account=account, entry__posted=True)
    ledger = sum((line.debit - line.credit for line in lines), ZERO)
    balance = sum((totals["balance"] for totals in heads.values()), ZERO)
    return {"account": account, "heads": heads, "balance": balance, "ledger": ledger,
            "difference": ledger - balance}


def owed_against_the_ledger():
    """
    The reverse-charge tax still to be paid in cash, footed to the books as they stand: for each account
    it was owed into (kept on the bill's tax row as it posted), what every bill a return reports owed there
    (reported_bills, the set GstCashPayment.pay pays from), a debit note's taken off, less what the challans
    standing paid of it, beside the account's own balance in the ledger (credit less debit). They agree
    unless something else moved the account: a journal made by hand, a balance brought in at go-live. {accounts: [{account, code, name, owed, paid, to_pay, ledger,
    difference}], owed, paid, to_pay, ledger, difference, agrees}.
    """
    owed, paid = defaultdict(Decimal), defaultdict(Decimal)
    # The bills a return reports, as the challan pays: a bill brought in at go-live had its tax paid in the old
    # system, and counted here as still to pay it stood owed with no challan able to pay it (O554). The ledger
    # still holds it, and it shows as the difference, as a balance brought in at go-live should.
    rows = BillLineTax.objects.filter(reverse_charge=True, gst_head__in=HEADS, owed_account__isnull=False,
                                      line__bill__in=reported_bills()).select_related("line__bill")
    for row in rows:
        bill = row.line.bill
        owed[row.owed_account_id] += _base(row, bill) * (-1 if bill.is_debit_note() else 1)
    for row in GstCashPaymentRow.objects.filter(payment__voided_entry__isnull=True):
        paid[row.account_id] += row.amount
    accounts = []
    for account in Account.objects.filter(pk__in=set(owed) | set(paid)).order_by("code"):
        lines = JournalLine.objects.filter(account=account, entry__posted=True)
        ledger = sum((line.credit - line.debit for line in lines), ZERO)
        to_pay = owed[account.pk] - paid[account.pk]
        accounts.append({"account": account.pk, "code": account.code, "name": account.name,
                         "owed": owed[account.pk], "paid": paid[account.pk], "to_pay": to_pay,
                         "ledger": ledger, "difference": ledger - to_pay})
    totals = {name: sum((row[name] for row in accounts), ZERO)
              for name in ("owed", "paid", "to_pay", "ledger", "difference")}
    return {"accounts": accounts, **totals, "agrees": not totals["difference"]}


def ledger_accounts():
    """What the cash-ledger view may be asked about: the cash ledger accounts and the reverse-charge payables."""
    owed = BillLineTax.objects.filter(reverse_charge=True).values("owed_account")
    return Account.objects.filter(Q(pk__in=cash_ledger_accounts()) | Q(pk__in=owed))


def cash_ledger_accounts():
    """The accounts a challan paid into as the electronic cash ledger: a reverse-charge one's or a set-off's."""
    from .setoff import challans_into

    set_off = {made.accounts.get("cash_ledger") for made, _ in challans_into()}
    return Account.objects.filter(Q(pk__in=GstCashPayment.objects.values("cash_ledger_account"))
                                  | Q(pk__in=set_off - {None})).order_by("code")


def challans_paid():
    """The entries GST challans moved money by, and the voids (accounting.register_bank_movements)."""
    paid = GstCashPayment.objects.values("journal_entry")
    voided = GstCashPayment.objects.filter(voided_entry__isnull=False).values("voided_entry")
    return JournalEntry.objects.filter(Q(pk__in=paid) | Q(pk__in=voided))


# -- The credit, once paid and documented ---------------------------------------

class ReverseChargeCredit(models.Model):
    """
    The credit of one reverse-charge tax a challan paid, claimed once its document stood: the self-invoice for a
    supplier not registered when billed, the supplier's own invoice (the bill) for one who was (Rule 36(1)(b),
    s.16(2)(a)). Dr the kept credit account / Cr the kept waiting account. Taken back by a reversal when the
    challan is voided or the self-invoice cancelled; 4(A)(3) reads the credits standing.
    """

    paid = models.ForeignKey(GstCashPaymentRow, on_delete=models.PROTECT, related_name="credits")
    amount = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    date = models.DateField(editable=False)
    journal_entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="+", editable=False)
    taken_back_on = models.DateField(null=True, blank=True, editable=False)
    taken_back_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
                                         related_name="+", editable=False)

    class Meta:
        ordering = ["id"]
        constraints = [models.UniqueConstraint(fields=["paid"], condition=Q(taken_back_entry__isnull=True),
                                               name="one_standing_credit_per_paid_tax")]

    def __str__(self):
        return f"{self.paid} credit {self.amount}"

    def save(self, *args, **kwargs):
        if self.pk:
            before = ReverseChargeCredit.objects.get(pk=self.pk)
            if (before.paid_id, before.amount, before.date, before.journal_entry_id) != (
                    self.paid_id, self.amount, self.date, self.journal_entry_id) or before.taken_back_entry_id:
                raise ValidationError("A credit claimed is a fact; it is taken back, never changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A credit claimed is a fact; it is taken back, never deleted.")


def documented(bill):
    """Whether the document the credit rests on stands: the supplier's invoice, or the self-invoice."""
    original = bill.debits if bill.debits_id else bill
    if original.party_gstin:
        return True
    return SelfInvoice.objects.filter(bill=original, cancelled_on__isnull=True).exists()


def _paid_rows_of(bill):
    """The reverse-charge taxes of a bill and its debit notes that standing challans paid."""
    return GstCashPaymentRow.objects.filter(payment__voided_entry__isnull=True).filter(
        Q(row__line__bill=bill) | Q(row__line__bill__debits=bill))


def _credit_entry(paid_rows, day, memo, back):
    """Dr credit / Cr waiting by each row's kept accounts, or the other way to take it back."""
    by_pair = defaultdict(Decimal)
    for paid in paid_rows:
        by_pair[(paid.row.credit_account_id, paid.row.waiting_account_id)] += paid.amount
    entry = JournalEntry.objects.create(date=day, memo=memo)
    for (credit, waiting), amount in sorted(by_pair.items()):
        amount = -amount if back else amount
        if not amount:
            continue
        for account, debit in ((credit, amount), (waiting, -amount)):
            JournalLine.objects.create(entry=entry, account_id=account, debit=max(debit, ZERO),
                                       credit=max(-debit, ZERO), description=memo)
    entry.post()
    return entry


def take_credit(paid_rows, day):
    """Claim the credit of every paid tax here whose document stands and that has none standing."""
    rows = [paid for paid in paid_rows.select_related("row__line__bill", "payment").order_by("pk")
            if documented(paid.row.line.bill) and not paid.credits.filter(taken_back_entry__isnull=True).exists()]
    rows = [paid for paid in rows if paid.amount]
    if not rows:
        return None
    # Claimed when both have happened: the payment and the document.
    day = max([to_date(day)] + [to_date(paid.payment.date) for paid in rows])
    entry = _credit_entry(rows, day, "Reverse-charge credit claimed: paid in cash, its document standing", False)
    ReverseChargeCredit.objects.bulk_create([
        ReverseChargeCredit(paid=paid, amount=paid.amount, date=day, journal_entry=entry) for paid in rows])
    # Section 17(5): what of it a flagged line carries is taken back in 4(B)(1) at once (reversals.py).
    from .reversals import settle_reverse_charge_blocked

    settle_reverse_charge_blocked([paid.row.line.bill for paid in rows], day)
    return entry


def take_back_credit(credits, day, memo):
    """Take the standing `credits` back, on `day` or the last of their own days if later."""
    credits = list(credits.select_related("paid__row").order_by("pk"))
    if not credits:
        return None
    day = max([to_date(day)] + [credit.date for credit in credits])
    entry = _credit_entry([credit.paid for credit in credits], day, memo, True)
    ReverseChargeCredit.objects.filter(pk__in=[credit.pk for credit in credits]).update(
        taken_back_on=day, taken_back_entry=entry)
    # And the 17(5) share of it taken back as blocked is given back with it (reversals.py).
    from .reversals import settle_reverse_charge_blocked

    settle_reverse_charge_blocked([credit.paid.row.line.bill for credit in credits], day)
    return entry


def credit_claimed(start, end):
    """{head: amount} of credit standing on challans for the months from `start` to `end`: 4(A)(3)."""
    claimed = {head: ZERO for head in HEADS}
    for credit in ReverseChargeCredit.objects.filter(
            taken_back_entry__isnull=True, paid__payment__month__gte=start.replace(day=1),
            paid__payment__month__lte=end).select_related("paid"):
        claimed[credit.paid.head] += credit.amount
    return claimed
