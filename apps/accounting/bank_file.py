"""
Bank transfer files, salaries and vendors alike: one code path (w3).

A bank's bulk upload is rows of a beneficiary, their account, its IFSC and an amount, with a narration and a
total. What every such file shares lives here, and hr's salary file (apps/hr/bank_file.py) and the vendor
file below both use it:

- TransferFileBase and TransferBase: the file as it was written for the bank, and each row's beneficiary and
  amount as written. The party's or the person's details can be corrected later; the file is what the bank
  was sent, and a row keeps it (the account number itself is each kind's own column: a person's is sealed,
  apps.core.sealed, a vendor's is not, as the vendor's page keeps it).
- write(): the text in a layout, every cell guarded so a spreadsheet opening the file before upload reads
  text, never a formula (review RP10).
- refuse_without_details() and refuse_unconfirmed(): nobody goes in a file without an account, and no account
  goes in one until somebody other than whoever entered or changed it confirmed it (g98, g101): one person
  cannot send money to an account of their choosing.
- returned_once() and return_day(): a transfer comes back once, from a file the bank was given, on a day not
  before it was paid nor still to come (O658).

How each kind is paid, and what a return books, differ, and stay with the kind:

- A salary file is paid by one payment out of its total against net pay payable (mark_paid), and a row the
  bank sends back is a receipt of that row into net pay payable, which unpays that slip alone.
- A vendor file (VendorTransferFile) is a set of draft payments, one a vendor, each to the confirmed account
  it names. Marked sent, every payment posts on the value date. A row the bank sends back is that payment
  returned unpaid exactly as a bounced cheque is (cheques.returned_unpaid): voided on the day of the return,
  the bank's charges booked, and what it settled owed again, because every reader stops counting the
  allocations of a voided payment and each side's follow-up releases what they realised (mistake 1). The
  vendor is paid again by a new payment; the return stays as it happened.

Reverse paths. A file written and not sent is deleted, and its payments are drafts again, free for another
file or to be posted alone. A sent file is never deleted or unsent: the bank was told to pay. Each row of it
is returned on its own; a return is final, as a cheque's bounce is.
"""

import csv
import datetime
import io
from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.models import AuditModel, Company, DocumentSequence, correction_date, lock_rows, serialised, to_date
from apps.core.models import takes_back  # noqa: E402  (O354: a correction step)


# -- shared by every transfer file --------------------------------------------------------------------------------

class TransferFileBase(AuditModel):
    """A file as it was written for the bank: its number, narration, total and text."""

    number = models.CharField(max_length=32, unique=True)
    narration = models.CharField(max_length=30)
    total = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    text = models.TextField(editable=False, help_text="The file as it was written for the bank.")

    class Meta:
        abstract = True

    def __str__(self):
        return self.number


class TransferBase(AuditModel):
    """One row of a file: the beneficiary and the amount as they were written."""

    holder = models.CharField(max_length=255)
    ifsc = models.CharField(max_length=11)
    amount = models.DecimalField(max_digits=18, decimal_places=2)

    class Meta:
        abstract = True


def cell(text):
    """Text as data, never a spreadsheet formula (review RP10): the file is opened in a spreadsheet before upload."""
    text = str(text)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


@dataclass(frozen=True)
class Layout:
    """A bank's columns: the header, a row's cells, and the closing total row's."""

    header: tuple
    row: object  # (row) -> cells
    footer: object  # (rows, total) -> cells


def write(layout, rows, total):
    """The file's text: the header, a line a row, the total; CRLF, as the banks' upload screens expect."""
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow([cell(text) for text in layout.header])
    for row in rows:
        writer.writerow([cell(text) for text in layout.row(row)])
    writer.writerow([cell(text) for text in layout.footer(rows, total)])
    return out.getvalue()


def refuse_without_details(names, how_else):
    """Nobody is paid by the bank without an account: every one of `names` named at once."""
    if names:
        raise ValidationError(f"No bank account on {', '.join(names)}: the bank pays an account. {how_else}")


def refuse_unconfirmed(names, where):
    """No account goes in a file until somebody other than whoever entered or changed it has confirmed it."""
    if names:
        raise ValidationError(f"The bank account of {', '.join(names)} is not confirmed: someone other than "
                              f"whoever entered or changed it confirms it on {where}, before the bank is told to "
                              "pay it.")


def returned_once(row, *, sent, returned_by, not_sent="has not been paid"):
    """A transfer comes back only from a file the bank was given, and only once."""
    if not sent:
        raise ValidationError(f"{row.file} {not_sent}; nothing was sent to return.")
    if returned_by is not None:
        raise ValidationError(f"{row} has already been returned, by {returned_by}.")


def return_day(on_date, paid_on, what):
    """The day a transfer comes back: not before the bank paid it, nor a day still to come (O658)."""
    return correction_date(on_date, paid_on, f"{what} is not returned on", "it was paid")


# -- vendor payments by bank file ---------------------------------------------------------------------------------

class TransferMode(models.TextChoices):
    NEFT = "neft", "NEFT"
    RTGS = "rtgs", "RTGS"


# The least RTGS moves, from the day it applies, with where it is written. NEFT has no floor and no ceiling.
# The RBI's RTGS System Regulations put the floor at 2,00,000 rupees; the day it rose from 1,00,000 is before
# any file this system writes, and the row is dated from the 2013 regulations that state it (a question for the
# tax adviser in the report: confirm the day).
RTGS_FLOOR = (
    (datetime.date(2013, 4, 1), Decimal("200000.00"),
     "Reserve Bank of India, RTGS System Regulations, 2013: minimum amount 2,00,000 rupees"),
)


def rtgs_floor(day):
    """(floor, source) for RTGS on `day`, or (None, '') before the first row."""
    day = to_date(day)
    found = (None, "")
    for since, floor, source in RTGS_FLOOR:
        if since <= day:
            found = (floor, source)
    return found


def _neft_rtgs_row(row):
    file = row.file
    return [file.get_mode_display(), file.value_date.strftime("%d/%m/%Y"), file.bank_account.number_at_bank,
            row.holder, row.account_number, row.ifsc, f"{row.amount:.2f}", row.reference, file.narration]


NEFT_RTGS = Layout(
    header=("Payment type", "Value date", "Debit account", "Beneficiary name", "Account number", "IFSC", "Amount",
            "Reference", "Narration"),
    row=_neft_rtgs_row,
    footer=lambda rows, total: ["Total", "", "", "", "", "", f"{total:.2f}", "", f"{len(rows)} transfers"],
)

# What a payment on a file was written with: changed on the draft, the file would say one thing and the books
# another. The file is deleted and written again instead.
WRITTEN_WITH = ("party_id", "direction", "amount", "currency_id", "bank_account_id", "counterpart_account_id",
                "paid_to_id", "instrument", "payment_date")


class VendorTransferFile(TransferFileBase):
    """Vendor payments in the bank's bulk-upload format, NEFT or RTGS, from one of our bank accounts."""

    bank_account = models.ForeignKey(
        "accounting.Account", on_delete=models.PROTECT, related_name="+",
        help_text="Our account the bank pays from; every payment on the file goes through it.")
    mode = models.CharField(max_length=8, choices=TransferMode.choices,
                            help_text="NEFT, or RTGS for transfers of 2,00,000.00 and above.")
    value_date = models.DateField(help_text="The day the bank pays; the payments post on it.")
    sent_at = models.DateTimeField(null=True, blank=True, editable=False,
                                   help_text="When it was marked sent, and its payments posted.")

    class Meta:
        ordering = ["-id"]
        constraints = [models.CheckConstraint(check=Q(total__gt=0), name="vendor_file_total_positive")]

    @classmethod
    def prepare(cls, payments, *, bank_account, mode, value_date, narration="", **audit):
        """
        Write the file of `payments`, drafts paid out through `bank_account`, each to the confirmed account it
        names (or its party's primary one); `audit` is who wrote it, from the API. Every refusal names every
        payment it is about at once.
        """
        from .models import Instrument, Payment, PaymentDirection

        with transaction.atomic():
            payments = sorted({payment.pk: payment for payment in payments}.values(), key=lambda p: p.pk)
            if not payments:
                raise ValidationError({"payments": ["Choose the payments the file pays."]})
            if mode not in TransferMode.values:
                raise ValidationError({"mode": ["NEFT or RTGS."]})
            value_date = to_date(value_date)
            if value_date is None:
                raise ValidationError({"value_date": ["Say the day the bank is to pay."]})
            if value_date < timezone.localdate():
                raise ValidationError({"value_date": [
                    f"The bank pays today or on a day to come, not on {value_date:%d %b %Y}, which has gone."]})
            lock_rows(*payments)
            payments = list(Payment.objects.filter(pk__in=[p.pk for p in payments]).select_related(
                "party", "currency", "paid_to").order_by("pk"))

            def named(rows):
                return ", ".join(f"{p.party.code} {p.amount}" for p in rows)

            refused = [
                ([p for p in payments if p.posted], "{} posted already: that money has left the bank."),
                ([p for p in payments if p.direction != PaymentDirection.DISBURSEMENT],
                 "{} money in: a bank file pays money out."),
                ([p for p in payments if p.instrument not in ("", Instrument.TRANSFER)],
                 "{} paid by cheque, cash or draft, on paper: a bank file pays by transfer."),
                ([p for p in payments if p.bank_account_id != bank_account.pk],
                 f"{{}} paid through another account than {bank_account}, which this file is uploaded to."),
                ([p for p in payments if p.currency_id not in (None, Company.get().base_currency_id)],
                 "{} in a foreign currency: NEFT and RTGS move rupees."),
            ]
            for rows, words in refused:
                if rows:
                    raise ValidationError({"payments": [words.format(f"Payment {named(rows)} is" if len(rows) == 1
                                                                     else f"Payments {named(rows)} are")]})
            taken = {row.payment_id: row.file for row in VendorTransfer.objects.filter(
                payment__in=payments).select_related("file")}
            if taken:
                raise ValidationError({"payments": [
                    "; ".join(f"{p.party.code} {p.amount} is on {taken[p.pk]} already" for p in payments
                              if p.pk in taken) + ". Delete that file to write it on another."]})
            accounts = {p.pk: p.where_it_goes() for p in payments}
            refuse_without_details([p.party.code for p in payments if accounts[p.pk] is None],
                                   "Enter it on their page, or pay them by cheque.")
            archived = [p.party.code for p in payments if not accounts[p.pk].is_active]
            if archived:
                raise ValidationError({"payments": [
                    f"The account named for {', '.join(archived)} is archived; pay into an account in use."]})
            refuse_unconfirmed([p.party.code for p in payments if accounts[p.pk].confirmed_at is None],
                               "the party's page")
            unfit = [p.party.code for p in payments
                     if not accounts[p.pk].ifsc or not accounts[p.pk].account_number
                     or len(accounts[p.pk].account_number) > 18]
            if unfit:
                raise ValidationError({"payments": [
                    f"The account of {', '.join(unfit)} has no IFSC, or no account number of up to 18 characters "
                    "(an IBAN alone is paid abroad): NEFT and RTGS pay an Indian account at a branch."]})
            if mode == TransferMode.RTGS:
                floor, source = rtgs_floor(value_date)
                under = [p for p in payments if floor is not None and p.amount < floor]
                if under:
                    raise ValidationError({"mode": [
                        f"RTGS moves {floor:,.2f} and above ({source}); {named(under)} "
                        f"{'is' if len(under) == 1 else 'are'} less. Send {'it' if len(under) == 1 else 'them'} "
                        "by NEFT."]})
            if not bank_account.number_at_bank:
                raise ValidationError({"bank_account": [
                    f"{bank_account} has no account number at the bank: the file names the account it pays from. "
                    "Enter it on the account."]})
            number = DocumentSequence.next_for("accounting.vendortransferfile", value_date,
                                               name="Vendor bank files", prefix="VBF-")
            narration = (narration or f"Payment from {Company.get().name}")[:30]
            made = cls(number=number, bank_account=bank_account, mode=mode, value_date=value_date,
                       narration=narration, total=sum((p.amount for p in payments), Decimal("0.00")), **audit)
            made.text = ""
            made.save()
            rows = []
            for index, payment in enumerate(payments, start=1):
                account = accounts[payment.pk]
                # The draft names what the file says: the account, the transfer, the value date.
                payment.paid_to, payment.instrument, payment.payment_date = account, Instrument.TRANSFER, value_date
                payment.save(update_fields=["paid_to", "instrument", "payment_date", "updated_at"])
                rows.append(VendorTransfer.objects.create(
                    file=made, payment=payment, bank_account=account, holder=account.account_name[:255],
                    account_number=account.account_number, ifsc=account.ifsc, amount=payment.amount,
                    reference=f"{number}-{index}", **audit))
            made.text = write(NEFT_RTGS, rows, made.total)
            super(VendorTransferFile, made).save(update_fields=["text"])
            return made

    def is_sent(self):
        """Taken by the bank: its payments posted, the file fixed; a row sent back is returned, not deleted."""
        return self.sent_at is not None

    @serialised("sent_at")
    def send(self):
        """
        The bank took the file: every payment on it posts on the value date, to the account the file names. Not
        before the value date (the bank has not paid), and not when a payee's account changed since the file was
        written: the bank was sent the old one.
        """
        from .models import Payment

        if self.is_sent():
            raise ValidationError(f"{self} was marked sent on {to_date(self.sent_at):%d %b %Y}.")
        if self.value_date > timezone.localdate():
            raise ValidationError(f"{self} is to be paid on {self.value_date:%d %b %Y}; mark it sent on the day the "
                                  "bank pays it, when the money has left.")
        rows = list(self.rows.select_related("bank_account").order_by("payment_id"))
        # The payments in key order, then the accounts they go to in key order, before any posts (the lock order:
        # each post re-locks its payment and its account, already held, so nothing is taken out of order).
        lock_rows(*[row.payment for row in rows])
        lock_rows(*sorted((row.bank_account for row in rows), key=lambda account: account.pk))
        payments = {payment.pk: payment for payment in Payment.objects.filter(
            pk__in=[row.payment_id for row in rows]).select_related("party")}
        moved = [row for row in rows if payments[row.payment_id].posted]
        if moved:
            raise ValidationError(f"{', '.join(str(payments[row.payment_id]) for row in moved)} posted since the "
                                  f"file was written. Delete {self} and write it again.")
        changed = [row.holder for row in rows
                   if (row.bank_account.account_number, row.bank_account.ifsc) != (row.account_number, row.ifsc)]
        if changed:
            raise ValidationError(f"The account of {', '.join(changed)} changed since {self} was written: the bank "
                                  "was sent the old one. Delete the file and write it again.")
        for row in rows:
            payment = payments[row.payment_id]
            if not payment.reference:
                payment.reference = row.reference
                payment.save(update_fields=["reference", "updated_at"])
            payment._sent_with = self.pk
            payment.post()
        self.sent_at = timezone.now()
        super().save(update_fields=["sent_at", "updated_at"])
        return self

    @transaction.atomic
    def delete(self, *args, **kwargs):
        # FOR UPDATE: the row is deleted, and a row being inserted that names it must wait (O257).
        lock_rows(self, refresh=False, deleting=True)
        if VendorTransferFile.objects.filter(pk=self.pk, sent_at__isnull=False).exists():
            raise ValidationError(f"{self} has been sent; a transfer the bank sends back is returned, the file stays.")
        return super().delete(*args, **kwargs)


class VendorTransfer(TransferBase):
    """One payment on a vendor file: the account it was written to, and its reference to the bank."""

    file = models.ForeignKey(VendorTransferFile, on_delete=models.CASCADE, related_name="rows")
    payment = models.OneToOneField("accounting.Payment", on_delete=models.PROTECT, related_name="bank_transfer")
    bank_account = models.ForeignKey("core.PartyBankAccount", on_delete=models.PROTECT, related_name="+",
                                     help_text="The party's account it was written to.")
    account_number = models.CharField(max_length=18)
    reference = models.CharField(max_length=40, help_text="Ours, to the bank: it comes back on the statement.")

    class Meta:
        ordering = ["file", "id"]
        constraints = [models.CheckConstraint(check=Q(amount__gt=0), name="vendor_transfer_positive")]

    def __str__(self):
        return f"{self.reference} {self.holder} {self.amount}"

    def is_returned(self):
        """
        Read off its payment, never stored: sent back by the bank is its payment returned unpaid (the bounce's
        bounced_on, as return_unpaid records it). A transfer recalled is voided from its payment, and is not this.
        """
        return self.file.is_sent() and self.payment.bounced_on is not None

    def returned_on(self):
        return self.payment.bounced_on if self.is_returned() else None

    @takes_back
    def return_unpaid(self, on_date=None, charges=None, charges_account=None, reason=""):
        """
        The bank sent this transfer back on `on_date`: its payment is returned unpaid as a bounced cheque is
        (cheques.returned_unpaid), voided on that day with the bank's `charges`, if any, booked to
        `charges_account`; every bill it paid reads owed again.
        """
        from .cheques import returned_unpaid
        from .models import Instrument

        def is_on_a_sent_file(payment):
            lock_rows(self.file, refresh=False)
            self.file.refresh_from_db(fields=["sent_at"])
            returned_once(self, sent=self.file.is_sent(),
                          returned_by=payment if payment.bounced_on is not None else None, not_sent="has not been sent")
            if payment.is_voided():
                raise ValidationError(f"{self} was voided from its payment {payment}, recalled: the bank paid nothing "
                                      "and has nothing to send back.")
            if payment.instrument != Instrument.TRANSFER:
                raise ValidationError(f"{payment} is not a transfer.")

        return returned_unpaid(self.payment, on_date=on_date, charges=charges, charges_account=charges_account,
                               asked=is_on_a_sent_file, what=lambda payment: f"Transfer {self.reference}",
                               since="it was paid", memo=reason)


def refuse_posting_off_its_file(payment):
    """A payment check (Payment.post asks): a draft on a file not yet sent posts only as the file is marked sent."""
    row = VendorTransfer.objects.filter(payment_id=payment.pk).select_related("file").first()
    if row is None or row.file.is_sent() or getattr(payment, "_sent_with", None) == row.file_id:
        return None
    return (f"{payment} is on {row.file}, written for the bank: it posts when the file is marked sent. Delete the "
            "file to post it on its own.")


def refuse_change_on_a_file(payment):
    """
    Payment.save asks: a draft on a file not yet sent keeps what the file was written with (WRITTEN_WITH), and is
    not deleted while on it. The file is deleted and written again instead.
    """
    if payment.pk is None:
        return
    row = VendorTransfer.objects.filter(payment_id=payment.pk).select_related("file").first()
    if row is None:
        return
    from .models import Payment

    stored = Payment.objects.filter(pk=payment.pk).values(*WRITTEN_WITH).first()

    def given(name):
        value = getattr(payment, name)
        if name == "payment_date":
            return to_date(value)
        return Decimal(str(value)) if name == "amount" and value is not None else value

    changed = [name for name in WRITTEN_WITH if stored and stored[name] != given(name)]
    if changed:
        raise ValidationError(f"{payment} is on {row.file}, written for the bank with what it says now. Delete the "
                              "file to change it, and write it again.")
