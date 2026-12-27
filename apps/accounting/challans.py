"""
Paying tax held for the government over to it by challan: TDS the company
deducted from vendors, TCS it collected from buyers. One mechanism, so a
fix to either is a fix to both (mistake 5): the TDS challan's locks were
found missing once (O64), and a second copy would have needed finding again.
"""

import re
from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from apps.core.models import numbering_first, correction_date, lock_rows, to_date

from .models import JournalEntry, JournalLine


from apps.core.models import takes_back  # noqa: E402  (O354: a correction step)

# The challans paid over, TDS's and TCS's, registered by the side that keeps each (accounting imports neither):
# both are challan 281, so one CIN stands on one of them (O633).
CHALLAN_MODELS = []


class PaidChallan:
    """
    What every challan model keeps: TDS's, TCS's and the GST cash challan's
    (O635). A payment over to the government happened, so each field it was
    paid with stays as it was paid, its CIN among them: changed by a save, a
    challan could carry the CIN of another live one (O633) and the return
    name a payment the bank never made. Nor is it deleted (review F16). Its
    one change is its void, written by void_challan, which core's
    correction_stands keeps from being undone or moved, as it keeps every
    model's (O637): a voided 700 saved with no void stood live again, its
    deductions reading as paid while its reversal stood and the bank showed
    nothing paid. Kept by core's kept_as_made (O639), as every record that
    names what is written after it is made: three hand copies here each kept
    a different part of it, and the station's figures and the settlement
    discount a fourth and a fifth.
    """

    # What a paid challan may still have written: its void, once.
    WRITTEN_AFTER = ("voided_entry",)
    CORRECTED_BY = "voided, and the payment recorded again"


def register_challan_model(model, tax):
    """`model` keeps the challans that pay `tax` ("TDS") over."""
    if (model, tax) not in CHALLAN_MODELS:
        CHALLAN_MODELS.append((model, tax))


def refuse_a_cin_recorded(bsr_code, challan_number, day):
    """
    A challan is known by its CIN: the branch's BSR code (seven digits),
    the day it was paid and its serial (five). One payment is one challan:
    a second live one, TDS or TCS, with the CIN of one recorded would pay
    over again what the bank paid once (O633). A voided one frees its CIN,
    for the payment entered wrongly and recorded again. Asked under the
    company's numbering row, which every challan paid takes first.
    """
    if not re.fullmatch(r"\d{7}", bsr_code):
        raise ValidationError({"bsr_code": f"A BSR code is the branch's seven digits, as the counterfoil prints "
                                           f"them; {bsr_code!r} is not."})
    if not re.fullmatch(r"\d{5}", challan_number):
        raise ValidationError({"challan_number": f"A challan's serial is its five digits, as the counterfoil "
                                                 f"prints them (00042, not 42); {challan_number!r} is not."})
    for model, tax in CHALLAN_MODELS:
        standing = (model.objects.filter(bsr_code=bsr_code, challan_number=challan_number, date=day,
                                         voided_entry__isnull=True).select_related("section").order_by("pk").first())
        if standing is not None:
            raise ValidationError({"challan_number": (
                f"Challan {bsr_code}/{challan_number} of {day:%d %b %Y} is recorded already, paying {tax} under "
                f"{standing.section.code} over: {standing.amount}. One payment is one challan; if that one was "
                "entered wrongly, void it and record this again.")})


def company_tan(doing):
    """The company's TAN, for `doing` ("a TDS challan"); refused in words while it has none."""
    from apps.core.models import Company

    company = Company.get()
    tan = company.tan if company is not None else ""
    if not tan:
        raise ValidationError(f"The company has no TAN, and {doing} carries it: enter it under Settings > Company "
                              "(four letters, five digits and a letter).")
    return tan


def _what_the_bank_paid(owed, paid, day, signed, what):
    """The rows the counterfoil's `paid` paid over (O634): all that waits, or what was booked by `day`."""
    from apps.core.api import plain

    if sum((signed(row) for row in owed), Decimal("0")) == paid:
        return owed
    booked = [row for row in owed if to_date(row.created_at) <= day]
    if booked and sum((signed(row) for row in booked), Decimal("0")) == paid:
        return booked
    named = "; ".join(f"{row}, booked {to_date(row.created_at):%d %b %Y}" for row in owed[:12])
    more = f"; and {len(owed) - 12} more" if len(owed) > 12 else ""
    raise ValidationError(
        f"The counterfoil says {plain(paid)} was paid; what is {what} comes to "
        f"{plain(sum((signed(row) for row in owed), Decimal('0')))}, and what was booked by {day:%d %b %Y} to "
        f"{plain(sum((signed(row) for row in booked), Decimal('0')))}: {named}{more}. A challan records what the "
        "bank paid: check the amount on the counterfoil, and what was booked after it was paid.")


class PaidBeside:
    """
    Rows of another kind that one challan pays over beside the caller's own (O833): tax kept by a module that may
    not know the challan, as sales keeps the 194H deducted on a broker's bill, which purchasing's TDS challan pays
    with the month's deductions from purchase bills. pay_over locks `rows` (a queryset of that model) in key order
    after the caller's, reads `live(rows)` again under the lock, takes each row's tax (`amount`), its day (`day`),
    the payable account it was kept into (`account`, an id) and when it was booked (`booked`), and hands what the
    challan paid to `mark(rows, challan)`, which records it on the side that keeps the pointer.
    """

    def __init__(self, rows, live, amount, day, account, booked, mark):
        self.rows, self.live, self.amount, self.day, self.account = rows, live, amount, day, account
        self.booked, self.mark = booked, mark


class _Beside:
    """A PaidBeside row as pay_over reads every row: its tax, day, kept account and when it was booked."""

    def __init__(self, row, kind):
        self.row, self.kind, self.pk = row, kind, row.pk
        self.amount, self.date = kind.amount(row), kind.day(row)
        self.posted_account_id, self.created_at = kind.account(row), kind.booked(row)

    def __str__(self):
        return str(self.row)


def pay_over(section, waiting, live, bank_account, date, challan_number, bsr_code, what, memo, make_challan,
             signed=lambda row: row.amount, tax="tds", period=None, paid=None, beside=()):
    """
    Pay over the rows of `waiting` (a queryset of one model, each with an
    `amount`, a `challan` and the `posted_account` it was owed into) that
    `live` keeps, under `section`: Dr each row's kept payable account / Cr
    bank. Never the section's account as it stands: moved after a row
    posted, the challan cleared an account that never held the tax (review
    F3). `make_challan(amount, entry, tan=, form=, section_code=)` creates the challan the
    rows are then marked paid by, keeping the company's TAN (refused without
    one) and the challan's name on its day (statutory_names): facts of the
    payment, not read again from today's settings. Its CIN (`bsr_code`,
    `date`, `challan_number`) stands on no other live challan (O633).

    `paid` is what the bank's counterfoil says was paid, which the screen
    asks (O634). A challan records what the bank paid, not what waits when it
    is typed in: when the two differ, the rows booked by the day it was paid
    are taken if they come to it, and the rest wait for the next challan; a
    bill posted on 8 July after the bank paid June's on the 7th is not on it.
    Otherwise it is refused, naming the rows. Left out (a caller in code),
    it pays what waits.

    The bank is held as money inside the transaction that moves it; the
    section is locked first, then the rows in key order, and they are read
    again under the lock: read unlocked, a deduction was reversed as the
    challan paid it over, and 700 was paid for nothing (O64).

    `beside`: PaidBeside kinds of row the same challan pays with these, each
    locked after them, read the same way and totalled with them (O833).
    """
    from .money import refuse_as_money_account
    from .statutory_names import period_names

    tan = company_tan(f"a {tax.upper()} challan")
    # Named by the period it pays, not the day it is paid (review p12, p17).
    names = period_names(tax, period or date, section)
    own_signed = signed

    def signed(row):
        return row.amount if isinstance(row, _Beside) else own_signed(row)

    with transaction.atomic():
        refuse_as_money_account(bank_account)
        lock_rows(section)
        model = waiting.model
        numbering_first()  # a raw row lock, after the company's numbering row (O257)
        # Under the numbering row, so two challans paid at once, under any section, TDS or TCS, ask it in turn.
        refuse_a_cin_recorded(bsr_code, challan_number, to_date(date))
        for rows in [waiting, *(kind.rows for kind in beside)]:
            list(rows.model.objects.select_for_update(no_key=True).filter(
                pk__in=list(rows.values_list("pk", flat=True))).order_by("pk").values_list("pk", flat=True))
        owed = list(live(waiting)) + [_Beside(row, kind) for kind in beside for row in kind.live(kind.rows)]
        if not owed:
            raise ValidationError(f"Nothing {what} is waiting to be paid over.")
        if paid is not None:
            owed = _what_the_bank_paid(owed, paid, to_date(date), signed, what)
        latest = max(to_date(row.date) for row in owed)
        if to_date(date) < latest:
            # Paid over before it was held: a challan dated 1 September for tax collected on the 10th (review F16).
            raise ValidationError(f"A challan pays over tax already {what.split(' ', 1)[0]}: the last of it is dated "
                                  f"{latest:%d %b %Y}, after {to_date(date):%d %b %Y}.")
        by_account = defaultdict(Decimal)
        for row in owed:
            by_account[row.posted_account_id] += signed(row)
        total = sum(by_account.values(), Decimal("0"))
        if total <= 0:
            raise ValidationError(
                f"What is waiting under {section.code} nets to {total}: more was given back than collected, "
                "and nothing is paid over. It is set against a later month's.")
        entry = JournalEntry.objects.create(date=to_date(date), reference=challan_number, memo=memo)
        for account_id, amount in sorted(by_account.items()):
            if amount:
                JournalLine.objects.create(entry=entry, account_id=account_id, debit=max(amount, Decimal("0")),
                                           credit=max(-amount, Decimal("0")), description=memo)
        JournalLine.objects.create(entry=entry, account=bank_account, credit=total, description=memo)
        entry.post()
        challan = make_challan(total, entry, tan=tan, form=names["challan_form"], section_code=names["section"])
        model.objects.filter(pk__in=[row.pk for row in owed if not isinstance(row, _Beside)]).update(challan=challan)
        for kind in beside:
            paid_here = [row.row for row in owed if isinstance(row, _Beside) and row.kind is kind]
            if paid_here:
                kind.mark(paid_here, challan)
        return challan


@takes_back
def void_challan(challan, on_date=None):
    """
    The payment over did not go through: the tax is owed again, and the
    challan's rows wait for another. On the challan's day by default, never
    before it nor on a day still to come (correction_date). The caller
    holds the challan (@serialised).
    """
    if challan.voided_entry_id:
        raise ValidationError("This challan has already been voided.")
    day = correction_date(on_date or challan.date, challan.date, f"Challan {challan} is not voided on",
                          "it was paid")
    challan.voided_entry = challan.journal_entry.create_reversal(
        entry_date=day, memo=f"Voided: {challan.journal_entry.memo}")
    challan.save(update_fields=["voided_entry", "updated_at"])
    return challan.voided_entry
