"""
Tax the company deducts from what it owes a vendor, and pays over by
challan.

A deduction is made on a posted bill, under a section, at the vendor's
rate, on the bill's taxable value: Dr Payable / Cr TDS payable. It reduces
what the bill has due, so the payment is the net and the payable account
clears to nothing. A challan pays a month's deductions under one section
over to the government: Dr TDS payable / Cr Bank.

Both have their reverse here: a deduction is reversed until a challan pays
it, and a challan is voided, which frees what it paid.

A lower-deduction certificate's rate applies up to the amount it states
(O598). A bill that crosses what is left on it is deducted in two rows,
as the return lists them: the part up to the amount at the certificate's
rate, the rest at the section's. The two are one deduction: reversed
together, paid over together.

A certificate at a nil rate deducts nothing, and the return still lists
each payment it covered, under it, with no tax (O618). So a part at a nil
rate is a row of its own with nothing deducted and no entry: what the
certificate has used is counted against its amount like any other's, and
past the amount the section's rate applies. Such a row moves no money, so
no challan pays it over; reversed, it takes its day and nothing else.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import F, Q, Sum

from apps.accounting.challans import PaidBeside, PaidChallan
from apps.accounting.models import Account, AccountingPeriod, JournalEntry, JournalLine, TdsSection
from apps.accounting.restatement import AsksTheRestatement
from apps.accounting.statutory_names import period_names
from apps.accounting.tds import deduction_terms, financial_year, rupees
from apps.core.models import AuditModel, Company, correction_date, lock_rows, serialised, to_date


from apps.core.models import takes_back  # noqa: E402  (O354: a correction step)

def taxable_net(bill):
    """The bill's taxable value, less its posted debit notes'."""
    return bill.subtotal() - sum(
        (note.subtotal() for note in bill.debit_notes.all() if note.posted), Decimal("0"))


def _live(queryset):
    return queryset.filter(reversed_on__isnull=True)


class TdsYearToDate(AuditModel):
    """
    What the old books credited to a vendor under a section earlier in the financial year the books opened in, and
    how much of it no tax was deducted on (O715). A vendor's year started at go-live without it: after a mid-year
    go-live one already near or past a threshold was under-deducted, and 194Q's 50 lakh counted from nothing.
    _owed counts it with the year's bills; a deduction that catches its untaxed part up says so (took_year_to_date),
    and no later one catches it up again. Brought in once, at go-live (the tds_year_to_date import).
    """

    vendor = models.ForeignKey("core.Party", on_delete=models.PROTECT, related_name="+")
    section = models.ForeignKey(TdsSection, on_delete=models.PROTECT, related_name="+")
    year_start = models.DateField(help_text="The financial year's first day, 1 April.")
    credited = models.DecimalField(max_digits=18, decimal_places=2,
                                   help_text="What the old books credited to the vendor under the section in the "
                                             "year before the books opened, as each bill's taxable value.")
    untaxed = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"),
                                  help_text="Of it, what no tax was deducted on there.")
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-year_start", "vendor", "section"]
        constraints = [
            models.UniqueConstraint(fields=["vendor", "section", "year_start"], name="tds_year_to_date_once"),
            models.CheckConstraint(check=Q(credited__gte=0) & Q(untaxed__gte=0) & Q(untaxed__lte=F("credited")),
                                   name="tds_year_to_date_untaxed_within_credited"),
        ]

    def __str__(self):
        return f"{self.vendor} under {self.section.code}, the year from {self.year_start:%d %b %Y} before go-live"


class TdsDeduction(AsksTheRestatement, AuditModel):
    RESTATES = ("bill",)
    bill = models.ForeignKey("purchasing.Bill", on_delete=models.PROTECT, related_name="tds_deductions")
    section = models.ForeignKey(TdsSection, on_delete=models.PROTECT, related_name="+")
    # What the deduction was made at, kept: a rate or PAN changed on the
    # vendor later does not change what was deducted.
    base = models.DecimalField(max_digits=18, decimal_places=2)
    rate_percent = models.DecimalField(max_digits=7, decimal_places=4)
    rate = models.ForeignKey(
        "accounting.TdsRate", null=True, blank=True, on_delete=models.PROTECT, related_name="deductions",
        editable=False,
        help_text="The section's rate row it was deducted at, as it stood on its day (O233); empty for a "
                  "lower-deduction certificate's rate, and for deductions made before rates were dated.")
    pan = models.CharField(max_length=10, blank=True)
    certificate = models.CharField(
        max_length=64, blank=True, default="", db_default="", editable=False,
        help_text="The lower-deduction certificate (section 197) its rate was, as the vendor's profile named it on "
                  "the day: the return lists the row as a lower deduction under it (O597). Empty at the section's "
                  "rate and at a deductee's own class, and on deductions made before it was kept.")
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    date = models.DateField()
    covered_bills = models.ManyToManyField(
        "purchasing.Bill", related_name="+",
        help_text="The bills its base is made of: this one, and under 194C the year's earlier "
                  "ones untaxed until the threshold was passed.")
    took_year_to_date = models.BooleanField(
        default=False, editable=False,
        help_text="Its base took in the old books' untaxed part of the year before go-live (O715): no later "
                  "deduction takes it in again while this one stands.")
    journal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="What it posted; none on a row at a certificate's nil rate, which deducts nothing (O618).")
    reversed_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False)
    reversed_on = models.DateField(
        null=True, blank=True, editable=False,
        help_text="The day it was taken back: its reversal entry's, or, on a row at a nil rate, which has no "
                  "entry to reverse, the day it was reversed on (O618). Empty while it stands.")
    posted_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="The TDS payable account it posted to, as the section named it that day: where the challan "
                  "that pays it over goes, whatever the section says later.")
    challan = models.ForeignKey("purchasing.TdsChallan", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="deductions", editable=False)

    # Read at the event, kept, and never through the section again (audit_invariants).
    KEPT_FROM = {"section": ("payable_account",)}

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [
            # An amount over nothing, posted; or, at a certificate's nil rate, nothing and no entry (O618).
            models.CheckConstraint(
                check=Q(amount__gt=0, journal_entry__isnull=False)
                | (Q(amount=0, rate_percent=0, journal_entry__isnull=True) & ~Q(certificate="")),
                name="tds_deduction_positive_or_nil_at_a_certificate"),
            # Standing; or taken back on a day, by a reversal entry where it posted one and by none where not.
            models.CheckConstraint(
                check=Q(reversed_on__isnull=True, reversed_entry__isnull=True)
                | Q(reversed_on__isnull=False, journal_entry__isnull=False, reversed_entry__isnull=False)
                | Q(reversed_on__isnull=False, journal_entry__isnull=True, reversed_entry__isnull=True),
                name="tds_deduction_reversed_whole"),
            models.CheckConstraint(check=Q(posted_account__isnull=False), name="tds_deduction_keeps_its_account"),
            # One standing deduction per bill and section, which a certificate's amount splits in two at most
            # (O598): the part at the certificate, and the part past it at the section's rate (no certificate).
            models.UniqueConstraint(fields=["bill", "section", "certificate"],
                                    condition=Q(reversed_on__isnull=True),
                                    name="one_standing_tds_per_bill_section_and_certificate"),
        ]

    def __str__(self):
        return f"{self.section.code} {self.amount} on {self.bill}"

    def is_paid_over(self):
        return bool(self.challan_id and self.challan.voided_entry_id is None)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            # The mirror of TcsCollection.save (review F16): what was deducted, into which account, and the
            # challan that paid it, are facts; reverse() takes a deduction back.
            before = TdsDeduction.objects.get(pk=self.pk)
            if any(getattr(before, name) != getattr(self, name)
                   for name in ("bill_id", "section_id", "base", "rate_percent", "rate_id", "pan", "certificate",
                                "amount", "date", "journal_entry_id", "posted_account_id", "challan_id")) or (
                    before.reversed_on is not None and (before.reversed_on, before.reversed_entry_id)
                    != (self.reversed_on, self.reversed_entry_id)):
                raise ValidationError("What was deducted is a fact, and so is the challan that paid it over; "
                                      "reverse the deduction instead.")
        super().save(*args, **kwargs)

    def parts(self):
        """
        The rows of the one deduction this row is part of (O598): itself, and the other part where a certificate's
        amount split the bill's base in two, in key order. A bill holds one standing deduction per section, so
        its standing rows under the section are the parts.
        """
        if self.reversed_on:
            return [self]
        return list(_live(TdsDeduction.objects.filter(bill_id=self.bill_id, section_id=self.section_id))
                    .order_by("pk"))

    def parts_before_it(self):
        """The part of its deduction made before it, held before it (rows of a model are locked in key order)."""
        return [part for part in self.parts() if part.pk < self.pk]

    @serialised("reversed_on", "reversed_entry", "challan", held_first="parts_before_it")
    @takes_back
    def reverse(self, on_date=None):
        """
        Take a deduction back: made under the wrong section, or the bill
        corrected. On its own date by default, so the month it was owed in
        nets to what is still owed. A deduction split at a certificate's
        amount is taken back whole, both rows (O598): one part alone would
        leave the bill deducted on part of its base, and the certificate's
        amount counting the wrong part as used. A row at a nil rate posted
        nothing, so it takes the day alone (O618).
        """
        if self.reversed_on:
            raise ValidationError("This deduction has already been reversed.")
        later = [part for part in self.parts() if part.pk > self.pk]
        if later:
            lock_rows(*later)
        parts = [part for part in self.parts() if part.pk < self.pk] + [self] + later
        for part in parts:
            if part.reversed_on:
                raise ValidationError("This deduction has already been reversed.")
            if part.is_paid_over():
                raise ValidationError(f"Challan {part.challan} has paid this over; void the challan first.")
            # Interest booked on it was worked from it: taken back first, so no charge stands on tax never owed.
            if part.charges.filter(reversed_on__isnull=True).exists():
                raise ValidationError(f"Interest is booked on {part}; reverse it first (TDS interest and fees).")
        day = correction_date(to_date(on_date) or self.date, self.date, f"{self} is not reversed on",
                              "it was deducted")
        for part in parts:
            if part.journal_entry_id:
                part.reversed_entry = part.journal_entry.create_reversal(
                    entry_date=day, memo=f"Reversed: {part.journal_entry.memo}")
            else:
                # Posted nothing, so nothing posts to take it back; its day is asked as an entry's is (O618).
                AccountingPeriod.refuse_closed(day, f"a deduction at a nil rate is not reversed on {day}")
            part.reversed_on = day
            part.save(update_fields=["reversed_entry", "reversed_on", "updated_at"])
        return self.reversed_entry


def due_on(bill, on_date=None):
    """
    The day tax on `bill` falls due, and is deducted at the rate standing
    on: the bill's own day (the credit), or a later one given (the
    payment's). Never before the bill, nor a day still to come.
    """
    if on_date is None:
        return to_date(bill.bill_date)
    return correction_date(on_date, bill.bill_date, f"TDS is not deducted from {bill.number or bill} on",
                           "it falls due on the bill's own day, or on its payment after it, and the bill is dated")


def _owed(bill, section, rate, day=None):
    """
    (base, tax, caught up, the earlier bills it takes in, the old books' untaxed part it takes in) on `bill` under
    `section` at `rate`, at the thresholds the law sets on `day` (the bill's own by default): the rate row standing
    then (TdsSection.thresholds_on, L14), never one dated after it.
    """
    from .models import Bill

    start, end = financial_year(to_date(bill.bill_date))
    year = Bill.objects.filter(
        vendor=bill.vendor, posted=True, debits__isnull=True, bill_date__gte=start, bill_date__lte=end,
    ).exclude(is_prepayment=True).exclude(is_opening_balance=True).prefetch_related(
        "lines__taxes", "debit_notes__lines__taxes")
    # Not the opening balances (O711): each is only what the old books still owed, not what was credited in the
    # year, so counted it caught tax up on an old bill whose tax was the old books' to deduct, and put the unpaid
    # part of the year before go-live into the year's threshold. The year's billing before go-live is not carried.
    earlier = [other for other in year
               if (to_date(other.bill_date), other.pk) < (to_date(bill.bill_date), bill.pk or 0)]
    covered = set(_live(TdsDeduction.objects.filter(section=section, covered_bills__in=earlier))
                  .values_list("covered_bills", flat=True))
    untaxed = [other for other in earlier if other.pk not in covered]
    nets = {other.pk: taxable_net(other) for other in earlier}
    # What the old books credited in the year before go-live (O715): in the year's total, and its untaxed part
    # until a deduction has caught it up.
    brought = TdsYearToDate.objects.filter(vendor=bill.vendor, section=section, year_start=start).first()
    credited = brought.credited if brought else Decimal("0")
    owing = brought.untaxed if brought and not _live(TdsDeduction.objects.filter(
        section=section, bill__vendor=bill.vendor, took_year_to_date=True, date__gte=start, date__lte=end,
    )).exists() else Decimal("0")
    base, amount, caught_up = section.owed(
        rate, taxable_net(bill), sum(nets.values(), Decimal("0")) + credited,
        sum((nets[other.pk] for other in untaxed), Decimal("0")) + owing,
        thresholds=section.thresholds_on(day or to_date(bill.bill_date)))
    return base, amount, caught_up, untaxed, owing if caught_up else Decimal("0")


def worked_at_its_thresholds(row):
    """
    Whether a standing deduction at a party's own rate (a certificate's, an individual's) fell in `row`'s days:
    it was worked at the row's thresholds and names no row (TdsDeduction.rate is the section's rate row, empty at
    a rate of the party's own), so the row's figures are a fact as a deduction at its rate makes them (L14).
    """
    later = row.section.rates.filter(applies_from__gt=row.applies_from).order_by("applies_from").first()
    within = _live(TdsDeduction.objects.filter(section=row.section, rate__isnull=True, date__gte=row.applies_from))
    if later is not None:
        within = within.filter(date__lt=later.applies_from)
    return within.exists()


def certificate_left(party, section, day):
    """
    What is left on `party`'s lower-deduction certificate under `section` on `day` (O598): the amount it states,
    less the base deducted at it between its days and still standing. None where no amount is followed: no
    certificate standing that day, a nil-rate one (O618), or one entered before its amount was asked (Health).
    """
    profile = getattr(party, "tax_profile", None)
    if (profile is None or profile.tds_rate_basis != "certificate" or profile.tds_rate_limit is None
            or profile.own_tds_rate_on(section, day) is None):
        return None
    used = _live(TdsDeduction.objects.filter(
        bill__vendor=party, section=section, certificate=profile.tds_rate_reference,
        date__gte=profile.tds_rate_from, date__lte=profile.tds_rate_until)).aggregate(total=Sum("base"))["total"]
    return max(Decimal("0"), profile.tds_rate_limit - (used or Decimal("0")))


def deducted_under(party, reference):
    """
    The days tax stands deducted under `party`'s certificate `reference`, a row at a nil rate included (O618): what
    certificate_left counts, under any section and on any day, so a certificate once used keeps its terms (O631).
    """
    return list(_live(TdsDeduction.objects.filter(bill__vendor=party, certificate=reference))
                .values_list("date", flat=True))


def at_the_certificate(base, rate, left):
    """
    How much of `base` is deducted at a certificate's `rate` with `left` on its amount (O598); the rest goes at the
    section's. A part whose tax rounds to nothing at a rate above nil goes at the section's with the rest: it
    cannot be recorded (a deduction at a rate is more than nothing), so its use would never be counted. At a nil
    rate the part is recorded at nothing, as the certificate says (O618).
    """
    if left is None:
        return base
    part = min(base, left)
    return part if Decimal(rate) == 0 or rupees(part * Decimal(rate) / 100) > 0 else Decimal("0")


def refuse_posting_without_a_rate(bill):
    """
    A bill its vendor's section taxes, posted with no confirmed rate standing
    on its day, is refused in words: deducted at nothing, the plant loses the
    expense under section 40(a)(ia) (integrator's decision, g22). Asked of
    the vendor's own section; a rate of its own standing on the bill's day needs
    no row (a certificate's only between its dates, O247, and only up to its
    amount, O598); a bill under the section's thresholds needs none either.
    """
    profile = getattr(bill.vendor, "tax_profile", None)
    section = profile.tds_section if profile else None
    if section is None or not section.is_active or bill.is_debit_note() or bill.is_prepayment:
        return
    if bill.is_opening_balance:
        # Nothing is deducted from what the old books still owed (deduct refuses it, O711), so no rate is asked:
        # a contractor's unpaid old bill was refused at the import for want of a rate on its old day.
        return
    if bill.currency_id not in (None, Company.get().base_currency_id):
        return
    day = to_date(bill.bill_date)
    own = profile.own_tds_rate_on(section, day)
    base, *_ = _owed(bill, section, Decimal("0"))
    if base <= 0:
        return
    if own is not None and at_the_certificate(base, own, certificate_left(bill.vendor, section, day)) == base:
        return
    try:
        section.rate_on(day)
    except ValidationError:
        raise ValidationError(
            f"{bill.vendor} is deducted under {section.code} and this bill is taxed under it, but no confirmed "
            f"{section.code} rate stands on {day:%d %b %Y}: nothing would be deducted. The accountant confirms it "
            "under Settings > TDS rates, then the bill posts.") from None


def deduct(bill, section=None, on_date=None):
    """
    Deduct tax from a posted bill under `section`, or its vendor's.
    Locks the vendor: the year's other bills are read, and two deductions
    at once could both catch up the same untaxed ones.
    """

    with transaction.atomic():
        lock_rows(bill.vendor, bill)
        if not bill.posted:
            raise ValidationError("Tax is deducted from a posted bill.")
        if bill.is_debit_note():
            raise ValidationError("A debit note reduces the bill it corrects; deduct on that bill.")
        if getattr(bill, "is_prepayment", False):
            raise ValidationError("Deduct on the bill the prepayment is drawn against.")
        if bill.is_opening_balance:
            # What the old books still owed: its tax was theirs to deduct, on the bill it came from (O711).
            raise ValidationError(f"{bill} is an opening balance brought in from the old books; tax on it was "
                                  "deducted there, or is put right there, not here.")
        if bill.currency_id not in (None, Company.get().base_currency_id):
            raise ValidationError("Tax on a payment abroad is section 195, which is not built.")
        # The day it falls due, which is the day its rate is read for (O233): the bill's own day,
        # or its payment's when deducted as it is paid. Never a day before the bill: dated earlier,
        # it picked the rate before a change and landed in the quarter before (review F1).
        day = due_on(bill, on_date)
        section, rate, pan, rate_row = deduction_terms(bill.vendor, section, day)
        # Read at the event and kept (O597): the return names the certificate a lower deduction rested on, and
        # the profile's reference may name the next one by the time the return is filed.
        profile = getattr(bill.vendor, "tax_profile", None)
        certificate = (profile.tds_rate_reference
                       if rate_row is None and profile is not None and profile.tds_rate_basis == "certificate" else "")
        if rate_row is not None:
            rate = _still_confirmed(section, rate_row).percent_for(pan)
        if section.payable_account_id is None:
            raise ValidationError(f"{section} has no payable account to owe the tax into.")
        if _live(bill.tds_deductions.filter(section=section)).exists() or _live(
                TdsDeduction.objects.filter(section=section, covered_bills=bill)).exists():
            raise ValidationError(f"Tax under {section.code} has already been deducted on {bill}.")

        base, amount, caught_up, untaxed, took_year_to_date = _owed(bill, section, rate, day)
        # (base, rate, rate row, certificate) of each row. Past what is left on a certificate's amount, the rest of
        # the base goes at the section's confirmed rate (O598); read under the vendor's lock, so two bills
        # deducted at once cannot both take what is left.
        parts = [(base, rate, rate_row, certificate)]
        if certificate:
            at_certificate = at_the_certificate(base, rate, certificate_left(bill.vendor, section, day))
            if at_certificate < base:
                section_row = _still_confirmed(section, section.rate_on(day))
                # A part whose tax rounds to nothing is no row: a deduction is more than nothing. The part at the
                # certificate never does (at_the_certificate); the rest can, past a certificate a few rupees short
                # of the base (10 at 2%), and goes untaxed as the rounding leaves it. A part at a nil rate is a row
                # at nothing (O618).
                parts = [part for part in [(at_certificate, rate, None, certificate),
                                           (base - at_certificate, section_row.percent_for(pan), section_row, "")]
                         if _at_nil(part, base) or rupees(part[0] * part[1] / 100) > 0]
                amount = sum((rupees(part_base * part_rate / 100) for part_base, part_rate, _, _ in parts),
                             Decimal("0"))
        if amount <= 0 and not any(_at_nil(part, base) for part in parts):
            raise ValidationError(
                f"Nothing to deduct under {section.code}: {bill.vendor}'s bills this year have not "
                "passed its threshold.")
        if amount > bill.amount_due():
            raise ValidationError(
                f"{amount} is due under {section.code} but only {bill.amount_due()} is left to pay on "
                f"{bill}; deduct it on the vendor's next bill instead.")

        # Deducted when the bill is booked, which is when the law says it is
        # owed (on credit or payment, whichever is first): the challan for
        # the bill's month is the one that pays it. An entry for each row, as
        # each is a row of its own in the bill's history and the return.
        account = section.payable_account  # read once at the event, kept with the deduction
        made = []
        for part in parts:
            part_base, part_rate, part_row, part_certificate = part
            part_amount = amount if len(parts) == 1 else rupees(part_base * part_rate / 100)
            entry = None
            if not _at_nil(part, base):
                memo = f"TDS {section.code} on {bill.number}"
                if len(parts) > 1:
                    memo += (f", at certificate {part_certificate}" if part_certificate
                             else ", past the certificate's amount")
                entry = JournalEntry.objects.create(date=day, reference=bill.number, memo=memo)
                JournalLine.objects.create(entry=entry, account=bill.payable_account, party=bill.vendor,
                                           debit=part_amount, description=memo)
                JournalLine.objects.create(entry=entry, account=account, party=bill.vendor,
                                           credit=part_amount, description=memo)
                entry.post()
            else:
                # Nothing deducted and nothing posted, in a period still open for what the row records (O618).
                AccountingPeriod.refuse_closed(day, f"a deduction at a nil rate is not recorded on {day}")
            deduction = TdsDeduction.objects.create(
                bill=bill, section=section, base=part_base, rate_percent=part_rate, rate=part_row, pan=pan,
                certificate=part_certificate, amount=part_amount, date=day, journal_entry=entry,
                posted_account=account, took_year_to_date=took_year_to_date > 0)
            # The earlier bills only when this deduction took them in: taxed alone
            # past the single limit, they stay untaxed for the year's limit to catch.
            deduction.covered_bills.set([bill, *untaxed] if caught_up else [bill])
            made.append(deduction)
        # Split at a certificate's amount, the part at the certificate; the other is beside it (parts()).
        return made[0]


def _at_nil(part, base):
    """A part (base, rate, rate row, certificate) at a certificate's nil rate, on some of the base (O618)."""
    part_base, part_rate, _, part_certificate = part
    return bool(part_certificate) and Decimal(part_rate) == 0 and 0 < part_base <= base


def _still_confirmed(section, rate_row):
    """
    `rate_row` read again under its lock, which an edit of the row takes too (review F4): changed as this
    deducted, the row waits for the accountant again and nothing is taken at it.
    """
    lock_rows(rate_row)
    if rate_row.confirmed_on is None:
        raise ValidationError(f"The {section.code} rate from {rate_row.applies_from:%d %b %Y} was changed "
                              "as this deducted; it waits for the accountant's confirmation again.")
    return rate_row


class TdsChallan(PaidChallan, AuditModel):
    """One payment of a month's deductions under one section to the government."""

    section = models.ForeignKey(TdsSection, on_delete=models.PROTECT, related_name="+")
    month = models.DateField(help_text="The month the deductions were made in (its first day).")
    date = models.DateField(help_text="The day it was paid.")
    bank_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    challan_number = models.CharField(max_length=16, help_text="The challan serial number.")
    bsr_code = models.CharField(max_length=7, help_text="The bank branch's BSR code.")
    amount = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    journal_entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="+", editable=False)
    voided_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False)
    # Facts of the payment, kept as they stood on it: the company's TAN, the challan's name and the section of
    # the Act the deductions were made under, on their month (accounting.statutory_names).
    tan = models.CharField(max_length=10, blank=True, default="", db_default="", editable=False, verbose_name="TAN")
    form = models.CharField(max_length=32, blank=True, default="", db_default="", editable=False, help_text="The challan's name on its day.")
    section_code = models.CharField(max_length=32, blank=True, default="", db_default="", editable=False,
                                    help_text="The section of the Act the deductions were made under.")

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [models.CheckConstraint(check=Q(amount__gt=0), name="tds_challan_positive")]

    def __str__(self):
        return f"{self.bsr_code}/{self.challan_number} {self.section.code}"

    @classmethod
    def pay(cls, section, month, date, bank_account, challan_number, bsr_code, amount=None):
        """Pay over everything deducted under `section` in `month` and not yet paid (challans.pay_over, shared with TCS)."""
        from apps.accounting.challans import pay_over

        month = to_date(month).replace(day=1)
        following = (month.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
        # A row at a nil rate deducted nothing, so there is nothing of it to pay over (O618).
        waiting = (TdsDeduction.objects.filter(section=section, date__gte=month, date__lt=following, amount__gt=0)
                   .filter(Q(challan__isnull=True) | Q(challan__voided_entry__isnull=False)))
        # And the 194H deducted on brokers' bills in the month (O833): sales keeps the bill, this side the challan.
        brokers = PaidBeside(
            broker_bills_waiting(section=section, bill_date__gte=month, bill_date__lt=following),
            lambda rows: rows.filter(voided_entry__isnull=True), amount=lambda bill: bill.tds_amount,
            day=lambda bill: bill.bill_date, account=lambda bill: bill.payable_account_id,
            booked=lambda bill: bill.created_at,
            mark=lambda bills, challan: [BrokerBillDeposit.objects.create(broker_bill=bill, challan=challan)
                                         for bill in bills])
        return pay_over(
            section, waiting, _live, bank_account, date, challan_number, bsr_code,
            what=f"deducted under {section.code} in {month:%B %Y}",
            memo=f"TDS {section.code} for {month:%B %Y}, challan {challan_number}",
            make_challan=lambda total, entry, **kept: cls.objects.create(
                **kept, section=section, month=month, date=to_date(date), bank_account=bank_account,
                challan_number=challan_number, bsr_code=bsr_code, amount=total, journal_entry=entry),
            period=month, paid=amount, beside=[brokers])

    @classmethod
    def pay_charges(cls, section, date, bank_account, challan_number, bsr_code, amount=None):
        """
        Pay over the interest and fees booked under `section` (TdsCharge) and not yet paid, by one challan, through
        the path tax is paid by (challans.pay_over): the counterfoil's amount, the CIN asked, the rows locked.
        """
        from apps.accounting.challans import pay_over

        waiting = TdsCharge.objects.filter(section=section).filter(
            Q(challan__isnull=True) | Q(challan__voided_entry__isnull=False))
        month = to_date(date).replace(day=1)
        return pay_over(
            section, waiting, lambda rows: rows.filter(reversed_on__isnull=True), bank_account, date,
            challan_number, bsr_code, what=f"booked as interest or fee under {section.code}",
            memo=f"TDS interest and fees {section.code}, challan {challan_number}",
            make_challan=lambda total, entry, **kept: cls.objects.create(
                **kept, section=section, month=month, date=to_date(date), bank_account=bank_account,
                challan_number=challan_number, bsr_code=bsr_code, amount=total, journal_entry=entry),
            period=month, paid=amount)

    def pays(self):
        """What it paid over: tax (its deductions) or interest and fees (its charges). Derived, not kept."""
        return "charges" if self.charges.exists() else "tax"

    @serialised("voided_entry")
    @takes_back
    def void(self, on_date=None):
        """The payment did not go through: the tax is owed again, and its deductions wait for another."""
        from apps.accounting.challans import void_challan

        return void_challan(self, on_date)


class BrokerBillDeposit(AuditModel):
    """
    A challan that paid a broker bill's 194H over (O833). The bill is sales' (sales.brokers.BrokerBill), and sales may
    not know purchasing's challans, so the pointer is here, on the side that depends on the other. One row each time
    a challan pays the bill's tax: a challan voided keeps its row, and the bill waits for the next challan, which
    adds its own. Paid over while a live challan's row stands (broker_bills_waiting is the rest). Never edited or
    deleted; the bill is not voided while a live challan pays it (refuse_voiding_a_bill_paid_over).
    """

    broker_bill = models.ForeignKey("sales.BrokerBill", on_delete=models.PROTECT, related_name="tds_deposits",
                                    editable=False)
    challan = models.ForeignKey(TdsChallan, on_delete=models.PROTECT, related_name="broker_bills", editable=False)

    class Meta:
        ordering = ["id"]
        constraints = [models.UniqueConstraint(fields=["broker_bill", "challan"], name="one_deposit_per_broker_bill_and_challan")]

    def __str__(self):
        return f"{self.broker_bill} paid over by {self.challan}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("The challan that paid a broker bill's tax over is a fact; void the challan instead.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("The challan that paid a broker bill's tax over is a fact; void the challan instead.")


def broker_bills_waiting(**on):
    """Brokers' bills (filtered by `on`) whose 194H no live challan has paid over, standing or voided."""
    from apps.sales.brokers import BrokerBill

    paid = BrokerBillDeposit.objects.filter(challan__voided_entry__isnull=True).values("broker_bill")
    return BrokerBill.objects.filter(tds_amount__gt=0, **on).exclude(pk__in=paid)


def broker_bill_paid_by(bill):
    """The live challan that paid `bill`'s 194H over, or None."""
    deposit = (BrokerBillDeposit.objects.filter(broker_bill=bill, challan__voided_entry__isnull=True)
               .select_related("challan").first())
    return deposit.challan if deposit is not None else None


def refuse_voiding_a_bill_paid_over(sender, instance, update_fields=None, **kwargs):
    """
    A broker bill is not voided while a live challan pays its 194H over, as a deduction is not reversed (O833): the
    challan would have paid over tax no longer deducted, and the quarter's return would not add up to it. Void the
    challan first. Asked as the void is written (a pre_save of sales.BrokerBill), because the bill's void is sales'
    and may not ask purchasing; it runs inside the void's transaction, so its reversal goes with the refusal.
    """
    if instance._state.adding or not instance.voided_entry_id or not instance.tds_amount:
        return
    if update_fields is not None and "voided_entry" not in update_fields:
        return
    challan = broker_bill_paid_by(instance)
    if challan is not None:
        raise ValidationError(f"Challan {challan} has paid {instance}'s TDS of {instance.tds_amount} over; void the "
                              "challan first.")
    # Interest booked on it was worked from its tax: taken back first, as a deduction's is (review of w3-gst).
    if instance.tds_charges.filter(reversed_on__isnull=True).exists():
        raise ValidationError(f"Interest is booked on {instance}'s TDS; reverse it first.")


from django.db.models.signals import pre_save  # noqa: E402

pre_save.connect(refuse_voiding_a_bill_paid_over, sender="sales.BrokerBill", weak=False,
                 dispatch_uid="purchasing.tds.refuse_voiding_a_bill_paid_over")


def challans_paid():
    """
    The entries challans paid tax over by, and those that voided them: money
    through the bank that no Payment carries (accounting.register_bank_movements).
    """
    paid = TdsChallan.objects.values("journal_entry")
    voided = TdsChallan.objects.filter(voided_entry__isnull=False).values("voided_entry")
    return JournalEntry.objects.filter(Q(pk__in=paid) | Q(pk__in=voided))


def tds_return(start, end):
    """
    The quarter's deductions as the return lists them: who, their PAN,
    under what, how much was credited and deducted, and the challan that
    paid it over.

    As the books stood at the quarter's end: a deduction of the quarter
    reversed afterwards is still listed, and its reversal is a row of the
    quarter it was made in, taking the amount back. Listed only while it
    stood today, 700 deducted on 10 June and reversed on 5 July dropped out
    of the April-June return while the ledger held 700 that quarter, and
    the July-September return never said it went.

    The 194H deducted on brokers' bills is listed the same way (O833): a bill
    of the quarter voided after it still listed, its void a row of the
    quarter it was voided in. Each row's `key` names it ("deduction-12",
    "broker-bill-3"); `deduction` is empty on a broker bill's.
    """
    start, end = to_date(start), to_date(end)
    deducted = TdsDeduction.objects.filter(date__gte=start, date__lte=end).filter(
        Q(reversed_on__isnull=True) | Q(reversed_on__gt=end))
    taken_back = TdsDeduction.objects.filter(date__lt=start, reversed_on__gte=start, reversed_on__lte=end)
    rows = []
    for row, sign in [(row, 1) for row in deducted.select_related("bill__vendor", "section", "challan")] + \
            [(row, -1) for row in taken_back.select_related("bill__vendor", "section", "challan")]:
        paid = sign > 0 and row.is_paid_over()
        rows.append({
            "key": f"deduction-{row.pk}" + ("-reversed" if sign < 0 else ""),
            "deduction": row.pk, "broker_bill": None, "date": row.date if sign > 0 else row.reversed_on,
            "section": period_names("tds", row.date, row.section)["section"], "vendor": row.bill.vendor.name,
            "pan": row.pan or "PANNOTAVBL", "bill": row.bill.number, "base": sign * row.base,
            # + 0: a row at nil taken back is nothing, not -0.00 (O618).
            "rate_percent": row.rate_percent, "amount": sign * row.amount + 0,
            # A lower deduction under section 197 names its certificate (O597); at a nil rate, with nothing
            # deducted, it is listed all the same (O618).
            "certificate": row.certificate,
            "challan": f"{row.challan.bsr_code}/{row.challan.challan_number}" if paid else "",
            "paid_on": row.challan.date if paid else None,
            "reverses": row.date if sign < 0 else None,
        })
    rows.extend(_broker_rows(start, end))
    return sorted(rows, key=lambda row: (row["section"], row["date"], row["deduction"] or 0,
                                         row["broker_bill"] or 0, row["amount"] < 0))


def _broker_rows(start, end):
    """The quarter's 194H on brokers' bills, as tds_return lists deductions (O833): as the books stood at its end."""
    from apps.sales.brokers import BrokerBill

    billed = BrokerBill.objects.filter(bill_date__gte=start, bill_date__lte=end, tds_amount__gt=0).filter(
        Q(voided_on__isnull=True) | Q(voided_on__gt=end))
    voided = BrokerBill.objects.filter(bill_date__lt=start, tds_amount__gt=0, voided_on__gte=start,
                                       voided_on__lte=end)
    rows = []
    for bill, sign in [(bill, 1) for bill in billed.select_related("broker", "section")] + \
            [(bill, -1) for bill in voided.select_related("broker", "section")]:
        challan = broker_bill_paid_by(bill) if sign > 0 else None
        rows.append({
            "key": f"broker-bill-{bill.pk}" + ("-voided" if sign < 0 else ""),
            "deduction": None, "broker_bill": bill.pk, "date": bill.bill_date if sign > 0 else bill.voided_on,
            "section": period_names("tds", bill.bill_date, bill.section)["section"], "vendor": bill.broker.name,
            "pan": bill.pan or "PANNOTAVBL", "bill": bill.number, "base": sign * bill.tds_base,
            "rate_percent": bill.tds_rate, "amount": sign * bill.tds_amount, "certificate": "",
            "challan": f"{challan.bsr_code}/{challan.challan_number}" if challan else "",
            "paid_on": challan.date if challan else None,
            "reverses": bill.bill_date if sign < 0 else None,
        })
    return rows


def deposit_due(month):
    """The day TDS deducted in `month` is deposited by (Income-tax Rules, rule 30(2)): the 7th of the next month,
    and for March, 30 April; read from the dated due-date rows (accounting.dated_rates), never a constant."""
    from apps.accounting.dated_rates import statutory_due

    return statutory_due("tds_deposit", to_date(month))


def tds_deposited(period):
    """
    Close check: TDS deducted in `period`, past its deposit day (deposit_due) and not paid over by a live challan.
    Closed with it overdue, the month would be signed off with tax held for the government still in hand and the
    interest on it unprovided, and 26Q would name deductions no challan paid. TDS not yet due is a liability like
    any other and does not hold the close: October closes on the 31st with its TDS due on 7 November. Deposited by
    challan (TdsChallan.pay); a challan voided puts its deductions back on the list.
    """
    from django.utils import timezone

    today = timezone.localdate()
    waiting = _live(TdsDeduction.objects.filter(date__gte=period.start_date, date__lte=period.end_date, amount__gt=0)
                    .filter(Q(challan__isnull=True) | Q(challan__voided_entry__isnull=False)))
    overdue = {}
    for deduction in waiting.select_related("section").order_by("date", "pk"):
        due = deposit_due(deduction.date)
        if due < today:
            key = (deduction.section.code, due)
            overdue[key] = overdue.get(key, Decimal("0")) + deduction.amount
    # And the 194H on brokers' bills of the period (O833), standing and not paid over by a live challan.
    for bill in broker_bills_waiting(bill_date__gte=period.start_date, bill_date__lte=period.end_date,
                                     voided_entry__isnull=True).select_related("section").order_by("bill_date", "pk"):
        due = deposit_due(bill.bill_date)
        if due < today:
            key = (bill.section.code, due)
            overdue[key] = overdue.get(key, Decimal("0")) + bill.tds_amount
    if not overdue:
        return []
    named = ", ".join(f"{code} {format(total.normalize(), 'f')} due {due:%d %b %Y}"
                      for (code, due), total in sorted(overdue.items()))
    return [f"TDS deducted in it is past its deposit day and not deposited: {named}. Pay it over by challan first."]


# A deduction at a party's own rate is worked at its day's thresholds without naming the row (L14): registered with
# the rate rows so their thresholds stand once something was worked at them.
def broker_bills_at_its_thresholds(row):
    """
    Whether a standing broker's bill (sales.brokers.BrokerBill) fell in `row`'s days under its section: worked at the
    row's thresholds (L14), at the section's rate or the broker's own, so the row's figures are a fact for it as for a
    deduction. A bill names its rate row only at the section's rate, and the row's deductions are none of a broker's.
    """
    from apps.sales.brokers import BrokerBill

    later = row.section.rates.filter(applies_from__gt=row.applies_from).order_by("applies_from").first()
    within = BrokerBill.objects.filter(section=row.section, bill_date__gte=row.applies_from, amount__gt=0,
                                       voided_on__isnull=True)
    if later is not None:
        within = within.filter(bill_date__lt=later.applies_from)
    return within.exists()


from apps.accounting.tds import register_threshold_use  # noqa: E402

register_threshold_use(worked_at_its_thresholds)
register_threshold_use(broker_bills_at_its_thresholds)


# ---------------------------------------------------------------------------------------------------------------
# Interest on TDS deducted or deposited late (s.201(1A)) and the fee on a statement filed late (s.234E), booked as
# a charge and paid over by challan through the one challan path (accounting.challans.pay_over), w3-gst part 2.
# ---------------------------------------------------------------------------------------------------------------

from apps.accounting.tds import (  # noqa: E402
    TdsFigure, TdsFigureKind, TdsStatement, calendar_months, interest_base, interest_on, months_or_part,
    quarter_of, statement_due, statement_label, statement_name, statement_tax, statement_words, tds_figure_on)


class ChargeKind(models.TextChoices):
    LATE_DEDUCTION = "late_deduction", "Interest: deducted late (s.201(1A)(i))"
    LATE_DEPOSIT = "late_deposit", "Interest: deposited late (s.201(1A)(ii))"
    LATE_FILING = "late_filing", "Fee: statement filed late (s.234E)"


FIGURE_OF = {ChargeKind.LATE_DEDUCTION: TdsFigureKind.LATE_DEDUCTION,
             ChargeKind.LATE_DEPOSIT: TdsFigureKind.LATE_DEPOSIT, ChargeKind.LATE_FILING: TdsFigureKind.LATE_FILING}


class TdsCharge(AuditModel):
    """
    Interest or a fee the law charges for TDS deducted, deposited or filed late, as booked: Dr the expense account
    chosen / Cr the section's TDS payable, then paid over by challan as tax is (TdsChallan.pay_charges). What it was
    worked from is kept on it (the days, the months, the figure, the base, the due date read): a figure or due date
    changed later moves nothing booked (mistake 4). A row books what the working comes to less what stood booked
    before it, so a fee booked to the day it was paid and a statement filed two days later is a second row of 400.
    Never edited or deleted; reversed while no live challan has paid it.
    """

    kind = models.CharField(max_length=16, choices=ChargeKind.choices, editable=False)
    section = models.ForeignKey(TdsSection, on_delete=models.PROTECT, related_name="+", editable=False)
    deduction = models.ForeignKey(TdsDeduction, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="charges", editable=False,
                                  help_text="The deduction interest is worked on; empty on a fee.")
    broker_bill = models.ForeignKey("sales.BrokerBill", null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="tds_charges", editable=False,
                                    help_text="The broker's bill whose 194H interest is worked on, in place of a "
                                              "deduction (review of w3-gst); empty on a fee.")
    form = models.CharField(max_length=4, blank=True, editable=False, help_text="The statement a fee is for.")
    quarter_start = models.DateField(null=True, blank=True, editable=False)
    worked_from = models.DateField(editable=False, help_text="Interest: the day it began to run. A fee: the due "
                                                             "date.")
    worked_to = models.DateField(editable=False, help_text="Interest: the day deducted or paid. A fee: the day the "
                                                           "statement was filed, or worked to.")
    due_on = models.DateField(editable=False, help_text="The due date read: deposit, or the statement's.")
    due_rule = models.ForeignKey("accounting.DueDateRule", null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="+", editable=False)
    months = models.PositiveSmallIntegerField(default=0, editable=False)
    days = models.PositiveIntegerField(default=0, editable=False)
    figure = models.ForeignKey(TdsFigure, on_delete=models.PROTECT, related_name="charges", editable=False)
    rate = models.DecimalField(max_digits=18, decimal_places=4, editable=False,
                               help_text="% a month, or rupees a day, as the figure stood.")
    base = models.DecimalField(max_digits=18, decimal_places=2, editable=False,
                               help_text="Interest: the tax rounded down to 100 (rule 119A(c)). A fee: its ceiling, "
                                         "the statement's tax.")
    worked = models.DecimalField(max_digits=18, decimal_places=2, editable=False,
                                 help_text="The whole charge to its day; the row books it less what stood booked.")
    amount = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    date = models.DateField(editable=False, help_text="The day it was booked.")
    expense_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+", editable=False)
    posted_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+", editable=False,
                                       help_text="The TDS payable account it was owed into, as the section named it.")
    journal_entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="+", editable=False)
    reversed_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
                                       related_name="+", editable=False)
    reversed_on = models.DateField(null=True, blank=True, editable=False)
    challan = models.ForeignKey("purchasing.TdsChallan", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="charges", editable=False)

    KEPT_FROM = {"section": ("payable_account",)}

    class Meta:
        ordering = ["-date", "-id"]
        verbose_name = "TDS interest or fee"
        constraints = [
            models.CheckConstraint(check=Q(amount__gt=0), name="tds_charge_positive"),
            models.CheckConstraint(
                check=(Q(kind="late_filing", deduction__isnull=True, broker_bill__isnull=True,
                         quarter_start__isnull=False) & ~Q(form=""))
                | (Q(kind__in=("late_deduction", "late_deposit"), quarter_start__isnull=True, form="")
                   & (Q(deduction__isnull=False, broker_bill__isnull=True)
                      | Q(deduction__isnull=True, broker_bill__isnull=False))),
                name="tds_charge_names_what_it_is_on"),
            models.CheckConstraint(
                check=Q(reversed_on__isnull=True, reversed_entry__isnull=True)
                | Q(reversed_on__isnull=False, reversed_entry__isnull=False),
                name="tds_charge_reversed_whole"),
        ]

    def __str__(self):
        on = f"{statement_words(self.form, self.quarter_start)} {self.quarter_start:%b %Y}" \
            if self.kind == ChargeKind.LATE_FILING else str(self.deduction if self.deduction_id else self.broker_bill)
        return f"{self.get_kind_display()} {self.amount} on {on}"

    def is_paid_over(self):
        return bool(self.challan_id and self.challan.voided_entry_id is None)

    def save(self, *args, **kwargs):
        if not self._state.adding:
            before = TdsCharge.objects.get(pk=self.pk)
            fixed = [field.attname for field in self._meta.concrete_fields
                     if field.attname not in ("reversed_entry_id", "reversed_on", "challan_id", "updated_at",
                                              "updated_by_id")]
            if any(getattr(before, name) != getattr(self, name) for name in fixed) or (
                    before.reversed_on is not None and (before.reversed_on, before.reversed_entry_id)
                    != (self.reversed_on, self.reversed_entry_id)):
                raise ValidationError("A charge is kept as it was booked; reverse it and book again.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A charge is kept as it was booked; reverse it and book again.")

    @serialised("reversed_on", "reversed_entry", "challan")
    @takes_back
    def reverse(self, on_date=None):
        """Take a charge back: booked wrongly, or worked to a day the statement was not filed on. Not once paid."""
        if self.reversed_on:
            raise ValidationError("This charge has already been reversed.")
        if self.is_paid_over():
            raise ValidationError(f"Challan {self.challan} has paid this over; void the challan first.")
        day = correction_date(to_date(on_date) or self.date, self.date, f"{self} is not reversed on",
                              "it was booked")
        self.reversed_entry = self.journal_entry.create_reversal(entry_date=day,
                                                                 memo=f"Reversed: {self.journal_entry.memo}")
        self.reversed_on = day
        self.save(update_fields=["reversed_entry", "reversed_on", "updated_at"])
        return self.reversed_entry


def _booked(charges):
    return sum((row.amount for row in charges.filter(reversed_on__isnull=True)), Decimal("0"))


def _paid_on(deduction):
    """The day a live challan paid `deduction` over, or None."""
    return deduction.challan.date if deduction.is_paid_over() else None


def _interest_rows(on, tax, credited, deducted, paid, as_of, charges):
    """
    The s.201(1A) rows on tax deducted on `deducted` for a sum credited on `credited` and paid over on `paid` (None:
    not yet): (i) deducted late, from the credit to the deduction; (ii) deposited late, from the deduction to the
    day paid, past its deposit day. Unpaid past its deposit day, the interest still runs: shown to `as_of`, not
    booked until it is paid. `on`: what each row names (the deduction or the broker's bill); `charges`: what is
    booked on it. The one working for a purchase bill's deduction and a broker's bill (review of w3-gst).
    """
    spans = []
    if deducted > credited:
        spans.append((ChargeKind.LATE_DEDUCTION, credited, deducted, credited, True, ""))
    due = deposit_due(deducted)
    if paid is not None and paid > due:
        spans.append((ChargeKind.LATE_DEPOSIT, deducted, paid, due, True, ""))
    elif paid is None and as_of > due:
        spans.append((ChargeKind.LATE_DEPOSIT, deducted, as_of, due, False,
                      f"Not deposited: interest runs from {deducted:%d %b %Y} until it is paid, and is booked "
                      "once the challan is."))
    rows = []
    for kind, start, end, due_day, bookable, why in spans:
        figure = tds_figure_on(FIGURE_OF[kind], start)
        months = months_or_part(start, end)
        worked = interest_on(tax, figure.value, months)
        booked = _booked(charges.filter(kind=kind))
        traces = calendar_months(start, end)
        rows.append({
            "kind": kind, "kind_label": ChargeKind(kind).label, **on, "tax": tax, "worked_from": start,
            "worked_to": end, "due_on": due_day, "months": months, "calendar_months": traces, "rate": figure.value,
            "base": interest_base(tax), "worked": worked, "booked": booked,
            "to_book": worked - booked if bookable else Decimal("0"), "bookable": bookable, "why": why,
            "figure": figure.pk,
            # TRACES counts calendar months (the w3-gst report): said where it would ask more, so nobody is surprised.
            "traces": interest_on(tax, figure.value, traces) if traces != months else None,
        })
    return rows


def interest_owed(deduction, as_of=None):
    """
    What s.201(1A) charges on `deduction`, a row each for (i) deducted late and (ii) deposited late where either
    ran: {kind, worked_from, worked_to, months, calendar_months, rate, base, worked, booked, to_book, bookable, why,
    due_on, figure}. Deducted late: credited on the bill's day (the bill posts to the vendor's account) and deducted
    on a later day, at its payment. Deposited late: paid past its deposit day, from the day deducted to the day a
    live challan paid it. A deduction reversed or at nothing owes none.
    """
    from django.utils import timezone

    as_of = to_date(as_of) or timezone.localdate()
    if deduction.reversed_on or deduction.amount <= 0:
        return []
    on = {"deduction": deduction.pk, "broker_bill": None, "section": deduction.section_id,
          "section_code": deduction.section.code, "vendor": deduction.bill.vendor.name, "bill": deduction.bill.number}
    return _interest_rows(on, deduction.amount, to_date(deduction.bill.bill_date), to_date(deduction.date),
                          _paid_on(deduction), as_of, deduction.charges)


def broker_interest_owed(bill, as_of=None):
    """
    What s.201(1A) charges on the 194H deducted on a broker's bill (sales.brokers.BrokerBill), as interest_owed on a
    deduction (review of w3-gst: interest on a broker's TDS paid over late was never listed, booked or paid). The
    tax is deducted as the bill credits the broker, so it is never deducted late; it is deposited late when the
    month's 194H challan paid it past its deposit day. A bill voided, or deducting nothing, owes none.
    """
    from django.utils import timezone

    as_of = to_date(as_of) or timezone.localdate()
    if bill.voided_on or bill.tds_amount <= 0:
        return []
    challan = broker_bill_paid_by(bill)
    on = {"deduction": None, "broker_bill": bill.pk, "section": bill.section_id, "section_code": bill.section.code,
          "vendor": bill.broker.name, "bill": bill.number}
    return _interest_rows(on, bill.tds_amount, bill.bill_date, bill.bill_date,
                          challan.date if challan is not None else None, as_of, bill.tds_charges)


def fee_owed(form, quarter_start, as_of=None):
    """
    The s.234E fee on `form`'s statement for the quarter from `quarter_start`: 200 a day (the figure standing the day
    after the due date) from the day after its due date to the day it was filed or, not filed yet, to `as_of`, at
    most the tax the statement deducted. {due_on, filed_on, worked_to, days, rate, base, worked, booked, to_book}.
    """
    from django.utils import timezone

    as_of = to_date(as_of) or timezone.localdate()
    start, end = quarter_of(to_date(quarter_start))
    due = statement_due(form, start)
    filed = TdsStatement.objects.filter(form=form, quarter_start=start).first()
    to_day = filed.filed_on if filed is not None else as_of
    days = max((to_day - due).days, 0)
    booked = _booked(TdsCharge.objects.filter(kind=ChargeKind.LATE_FILING, form=form, quarter_start=start))
    row = {"form": form, "form_label": statement_label(form, start), "quarter_start": start, "quarter_end": end,
           "due_on": due,
           "filed_on": filed.filed_on if filed is not None else None, "worked_to": to_day, "days": days,
           "rate": Decimal("0"), "base": Decimal("0"), "worked": Decimal("0"), "booked": booked, "figure": None}
    if days:
        figure = tds_figure_on(TdsFigureKind.LATE_FILING, due + datetime.timedelta(days=1))
        ceiling = statement_tax(form, start, end)
        row.update(rate=figure.value, base=ceiling, worked=min(figure.value * days, ceiling).quantize(Decimal("0.01")),
                   figure=figure.pk)
    row["to_book"] = row["worked"] - booked
    return row


def _book_tds_charge(kind, section, worked_row, expense_account, on_date, memo, **on):
    from apps.accounting.dated_rates import due_rule, period_of
    from apps.accounting.models import AccountType

    if expense_account is None or expense_account.account_type != AccountType.EXPENSE:
        raise ValidationError({"expense_account": "Interest and fees on TDS are booked to an expense account."})
    if section.payable_account_id is None:
        raise ValidationError(f"{section} has no payable account to owe it into.")
    amount = worked_row["to_book"]
    if amount <= 0:
        if amount < 0:
            raise ValidationError(f"More is booked than is owed ({worked_row['booked']} booked, {worked_row['worked']} "
                                  "owed): reverse what was booked and book again.")
        raise ValidationError("Nothing more is owed: " + (
            worked_row.get("why") or ("it was paid or filed by its due date." if not worked_row["booked"] else
                                      f"{worked_row['booked']} is booked already.")))
    day = correction_date(to_date(on_date) or None, worked_row["worked_to"], f"{memo} is not booked on",
                          "it was worked to")
    rule = None
    if kind == ChargeKind.LATE_DEPOSIT:
        start, end = period_of("tds_deposit", worked_row["worked_from"])
        rule = due_rule("tds_deposit", start, end)
    elif kind == ChargeKind.LATE_FILING:
        from apps.accounting.dated_rates import STATEMENT_FORMS

        obligation = {name: key for key, name in STATEMENT_FORMS.items()}[on["form"]]
        start, end = period_of(obligation, on["quarter_start"])
        rule = due_rule(obligation, start, end)
    figure = TdsFigure.objects.get(pk=worked_row["figure"])
    account = section.payable_account  # read once at the event, kept on the charge
    entry = JournalEntry.objects.create(date=day, reference=f"TDS {section.code}", memo=memo)
    JournalLine.objects.create(entry=entry, account=expense_account, debit=amount, description=memo)
    JournalLine.objects.create(entry=entry, account=account, credit=amount, description=memo)
    entry.post()
    return TdsCharge.objects.create(
        kind=kind, section=section, worked_from=worked_row["worked_from"] if kind != ChargeKind.LATE_FILING
        else worked_row["due_on"], worked_to=worked_row["worked_to"], due_on=worked_row["due_on"], due_rule=rule,
        months=worked_row.get("months", 0) if kind != ChargeKind.LATE_FILING else 0,
        days=worked_row.get("days", 0) if kind == ChargeKind.LATE_FILING else 0, figure=figure,
        rate=worked_row["rate"], base=worked_row["base"], worked=worked_row["worked"], amount=amount, date=day,
        expense_account=expense_account, posted_account=account, journal_entry=entry, **on)


def book_interest(on, kind, expense_account, on_date=None):
    """
    Book what s.201(1A) charges under `kind` and is not booked yet on `on`: a deduction from a purchase bill, or a
    broker's bill (its 194H). Refused where nothing is.
    """
    from apps.sales.brokers import BrokerBill

    broker = isinstance(on, BrokerBill)
    with transaction.atomic():
        lock_rows(on)
        owed = broker_interest_owed(on, on_date) if broker else interest_owed(on, on_date)
        found = [row for row in owed if row["kind"] == kind]
        if not found:
            raise ValidationError(f"Nothing is owed on {on} as {ChargeKind(kind).label.lower()}: "
                                  + ("it was deposited by its due date." if kind == ChargeKind.LATE_DEPOSIT else
                                     "it was deducted on the day it was credited."))
        if not found[0]["bookable"]:
            raise ValidationError(found[0]["why"])
        return _book_tds_charge(kind, on.section, found[0], expense_account, on_date,
                                f"{ChargeKind(kind).label} on {found[0]['bill']}, {found[0]['section_code']}",
                                **({"broker_bill": on} if broker else {"deduction": on}))


def book_fee(form, quarter_start, section, expense_account, on_date=None):
    """Book the s.234E fee on `form`'s statement for the quarter, to the day filed (or today), less what stands booked."""
    with transaction.atomic():
        lock_rows(section)
        worked = fee_owed(form, quarter_start, on_date)
        start = worked["quarter_start"]
        return _book_tds_charge(ChargeKind.LATE_FILING, section, worked, expense_account, on_date,
                     f"Fee under s.234E, {statement_name(form, start)} for the quarter from {start:%b %Y}", form=form,
                     quarter_start=start)


def charges_owed(as_of=None):
    """
    Every interest and fee the TDS kept here owes to `as_of`: each standing deduction and broker's bill whose tax
    ran late (paid or not), and each quarter's 26Q from the first deduction kept, filed or past its due date. What
    the screen lists.
    """
    from django.utils import timezone

    as_of = to_date(as_of) or timezone.localdate()
    interest = []
    for deduction in _live(TdsDeduction.objects.filter(amount__gt=0)).select_related(
            "bill__vendor", "section", "challan").order_by("date", "pk"):
        interest.extend(interest_owed(deduction, as_of))
    from apps.sales.brokers import BrokerBill

    # And the 194H deducted on brokers' bills (review of w3-gst), standing ones.
    for bill in BrokerBill.objects.filter(tds_amount__gt=0, voided_on__isnull=True).select_related(
            "broker", "section").order_by("bill_date", "pk"):
        interest.extend(broker_interest_owed(bill, as_of))
    fees = []

    # The first quarter a 26Q was owed for: the first deduction kept, from a purchase bill or a broker's (O833).
    first = min(filter(None, [TdsDeduction.objects.order_by("date").values_list("date", flat=True).first(),
                              BrokerBill.objects.filter(tds_amount__gt=0).order_by("bill_date")
                              .values_list("bill_date", flat=True).first()]), default=None)
    statements = set(TdsStatement.objects.values_list("form", "quarter_start"))
    if first is not None:
        start = quarter_of(first)[0]
        while start <= as_of:
            if statement_due("26Q", start) < as_of or ("26Q", start) in statements:
                fees.append(fee_owed("26Q", start, as_of))
            start = quarter_of(quarter_of(start)[1] + datetime.timedelta(days=1))[0]
    for form, start in sorted(statements):
        if form != "26Q":
            try:
                fees.append(fee_owed(form, start, as_of))
            except ValidationError:
                continue
    return {"as_of": as_of, "interest": interest, "fees": [row for row in fees if row["worked"] or row["booked"]]}


def _statement_26q(start, end):
    """What the quarter's 26Q deducted, net of what it took back: the ceiling of its s.234E fee."""
    return sum((row["amount"] for row in tds_return(start, end)), Decimal("0"))


def _charges_at_figure(row):
    return TdsCharge.objects.filter(figure=row, reversed_on__isnull=True).exists()


def _charges_at_due(rule):
    return TdsCharge.objects.filter(due_rule=rule, reversed_on__isnull=True).exists()


from apps.accounting.dated_rates import register_due_date_use  # noqa: E402
from apps.accounting.tds import register_figure_use, register_statement_tax  # noqa: E402

register_statement_tax("26Q", _statement_26q)
register_figure_use(_charges_at_figure)
register_due_date_use(_charges_at_due)
