"""
Cheques, post-dated cheques and the ones the bank returns (L19).

A buyer hands over three cheques dated the 5th of the next three months. Until each date comes it is not money:
the bank will not pay it, and the books would say cash is in the bank that is not. So a cheque is a payment with its
instrument, number and date (`Payment.instrument`, `cheque_number`, `cheque_date`), and one dated ahead is held as a
draft: the **register of cheques held** is every draft cheque, oldest date first (`held()`), and the morning checks
name those whose date has come (`due_for_deposit`).

**Deposited, on or after its date.** `deposit()` posts the payment on the day it goes to the bank, which is never
before the date written on it (`refuse_before_the_cheque_date`, asked by Payment.post itself, so no other path posts
a cheque early) and never a day still to come.

**Bounced, the reverse.** `bounce()` is the bank returning it unpaid: the payment is voided on the day of the return
(Payment.void, so what it settled is owed again and dunning chases it), and the charges the bank took are booked from
the same bank to the charges account, kept on the payment as booked (`bounce_charges`, `bounce_charges_account`,
`bounce_charges_entry`). The bank's statement shows two lines, the cheque coming back and the charges: the first is
matched to the voided payment as before (BankStatementLine.match, returned_payment), the second to the charges entry
(booked_entry). A cheque presented again is a new receipt: the returned one stays as it happened.

What a bounce books is taken back only with the bounce, and a bounce is final: the bank's return happened. The
charges entry is kept by its payment, so the journal refuses to reverse it alone.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.core.models import correction_date, day_that_has_come, lock_rows, to_date

CENTS = Decimal("0.01")


def refuse_cheque_without_particulars(payment):
    """A cheque names its number and the date on it, from the moment it is entered: both are on the paper."""
    from .models import Instrument

    if payment.instrument != Instrument.CHEQUE:
        if payment.cheque_number or payment.cheque_date:
            raise ValidationError({"instrument": ["A cheque number or date is a cheque's: say it is one."]})
        return
    missing = {}
    if not (payment.cheque_number or "").strip():
        missing["cheque_number"] = ["A cheque has a number."]
    if not payment.cheque_date:
        missing["cheque_date"] = ["A cheque has a date written on it."]
    if missing:
        raise ValidationError(missing)


def refuse_before_the_cheque_date(payment, day):
    """Asked by Payment.post: a cheque moves money on or after the date written on it, never before."""
    from .models import Instrument

    if payment.instrument == Instrument.CHEQUE and payment.cheque_date and to_date(day) < to_date(payment.cheque_date):
        raise ValidationError(
            f"Cheque {payment.cheque_number} is dated {to_date(payment.cheque_date):%d %b %Y}; it is not deposited or "
            f"paid on {to_date(day):%d %b %Y}, before its date. Hold it until then.")


def held(direction=None):
    """The register: cheques in hand (draft cheque payments), soonest date first."""
    from .models import Instrument, Payment

    rows = Payment.objects.filter(instrument=Instrument.CHEQUE, posted=False)
    if direction:
        rows = rows.filter(direction=direction)
    return rows.order_by("cheque_date", "pk")


def due_for_deposit(day=None):
    """Cheques received and held whose date has come by `day`: the morning's reminder to bank them."""
    from .models import PaymentDirection

    day = to_date(day) or timezone.localdate()
    return held(PaymentDirection.RECEIPT).filter(cheque_date__lte=day)


def deposit(payment, day=None):
    """Post a held cheque on the day it is deposited (or ours presented): today unless given; not before its date."""
    from .models import Instrument, Payment

    with transaction.atomic():
        lock_rows(payment)
        payment = Payment.objects.get(pk=payment.pk)
        if payment.instrument != Instrument.CHEQUE:
            raise ValidationError(f"{payment} is not a cheque; post it as it is.")
        if payment.posted:
            raise ValidationError(f"Cheque {payment.cheque_number} is already deposited, as {payment.number}.")
        day = day_that_has_come(to_date(day) or timezone.localdate(),
                                f"Cheque {payment.cheque_number} is not deposited on")
        refuse_before_the_cheque_date(payment, day)
        payment.payment_date = day
        payment.save(update_fields=["payment_date", "updated_at"])
        payment.post()
        return payment


def bounce(payment, on_date=None, charges=None, charges_account=None, memo=""):
    """
    The bank returned a deposited cheque unpaid on `on_date`: void the payment on that day and book `charges` (what
    the bank took for it, if anything) from its bank to `charges_account`, an expense. Returns the payment.
    """
    from .models import Instrument

    def is_a_cheque(payment):
        if payment.instrument != Instrument.CHEQUE:
            raise ValidationError(f"{payment} is not a cheque; a transfer recalled is voided, not bounced.")
        if not payment.posted:
            raise ValidationError(f"Cheque {payment.cheque_number} was never deposited; a cheque held does not bounce.")

    return returned_unpaid(payment, on_date=on_date, charges=charges, charges_account=charges_account,
                           asked=is_a_cheque, what=lambda payment: f"Cheque {payment.cheque_number}",
                           since="it was deposited", memo=memo)


def returned_unpaid(payment, *, on_date, charges, charges_account, asked, what, since, memo=""):
    """
    The one way money the bank sent back is booked, a cheque bounced (bounce) or a transfer a bank file sent and the
    bank returned (bank_file.VendorTransfer.return_unpaid): `asked(payment)` refuses what this kind is not, read
    under the payment's lock; then the payment is voided on the day of the return, never before it moved nor on a day
    to come (Payment.void, so what it settled is owed again: its allocations stop counting and each side's follow-up
    releases what they realised, mistake 1), and the bank's charges are booked from its bank to `charges_account`.
    `what(payment)` names it in words ("Cheque 004512", "Transfer VBF-2026-00001-1"); `since`, what happened on its day.
    """
    from .models import Account, AccountType, JournalEntry, JournalLine, Payment

    charges = Decimal(str(charges or "0"))
    if charges < 0 or charges != charges.quantize(CENTS):
        raise ValidationError({"charges": ["Charges are an amount in rupees and paise, not less than nothing."]})
    with transaction.atomic():
        lock_rows(payment)
        payment = Payment.objects.get(pk=payment.pk)
        asked(payment)
        name = what(payment)
        if payment.bounced_on or payment.voided_entry_id:
            raise ValidationError(f"{payment.number} is already voided"
                                  f"{f', returned on {payment.bounced_on:%d %b %Y}' if payment.bounced_on else ''}.")
        day = correction_date(on_date, payment.payment_date, f"{name} is not returned on", since)
        account = None
        if charges:
            account = charges_account if isinstance(charges_account, Account) else (
                Account.objects.filter(pk=charges_account).first() if charges_account else None)
            if account is None:
                raise ValidationError({"charges_account": ["Say where the bank's charges go: an expense account."]})
            if account.account_type != AccountType.EXPENSE or account.holds_money:
                raise ValidationError({"charges_account": [f"{account} is not an expense account."]})
            bank = payment.bank_account
            from apps.core.models import Company

            if bank.currency_id and bank.currency_id != Company.get().base_currency_id:
                raise ValidationError({"charges": [
                    f"{bank} is kept in {bank.currency.code}; its charges are a payment in that currency, keyed "
                    "on their own."]})
        # The void says it was a return, whatever reason is given: the reason alone ('Funds insufficient') read
        # on the ledger as if the payment had been voided for any cause.
        payment.void(memo=f"{name} returned unpaid{f': {memo}' if memo else ''}", on_date=day)
        entry = None
        if charges:
            entry = JournalEntry.objects.create(
                date=day, reference=payment.number,
                memo=f"Bank charges on {name[:1].lower()}{name[1:]} returned unpaid ({payment.number})")
            JournalLine.objects.create(entry=entry, account=account, debit=charges,
                                       description=f"{name} returned")
            JournalLine.objects.create(entry=entry, account=payment.bank_account, credit=charges,
                                       description=f"{name} returned")
            entry.post()
        payment.bounced_on = day
        payment.bounce_charges = charges if charges else None
        payment.bounce_charges_account = account
        payment.bounce_charges_entry = entry
        super(Payment, payment).save(update_fields=["bounced_on", "bounce_charges", "bounce_charges_account",
                                                    "bounce_charges_entry", "updated_at"])
        return payment


def charges_booked():
    """The bank charges booked on returned cheques: money moved through a bank without a Payment of its own, so a
    statement line is matched to the entry (register_bank_movements) rather than posted a second time."""
    from .models import JournalEntry, Payment

    return JournalEntry.objects.filter(
        pk__in=Payment.objects.filter(bounce_charges_entry__isnull=False).values("bounce_charges_entry"))
