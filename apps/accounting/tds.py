"""
Tax deducted at source: the sections, and the arithmetic of what one
bill owes under one.

Two shapes of threshold, and they are not the same rule twice:

- On the excess (194Q, goods bought): nothing until the year's purchases
  from a seller pass the threshold, then tax on what they pass it by.
- On the whole (194C contractors, 194J professionals, 194I rent): a bill
  past the single limit is taxed, that bill alone; once the year passes
  the annual limit, everything in the year not yet taxed is, earlier
  bills included. The catch-up is the rule, not a correction, but only
  the annual limit makes it: s.194C(5) spares a sum not over 30,000
  unless the year's aggregate exceeds a lakh, so 20,000 then 35,000 taxes
  35,000 (700), and the 20,000 waits for the year to cross a lakh.

Tax is a whole number of rupees (section 288B), rounded half up. The base
is the taxable value, GST left out, as the CBDT reads it when the bill
shows GST separately.

The rates and thresholds are the plant's to keep: they change with every
budget, and a rate written here would be wrong by the next one. Both are
dated, on the one row the law's figures for a section take from a day
(TdsRate, L14): a bill is worked at the rate and the thresholds of the row
standing on its day, and a row dated after it never applies to it, so the
next budget is a new row, not an edit. The section's own two thresholds are
what a new row starts from when it states none.
"""

import datetime
import re
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from apps.core.models import AuditModel

from .dated_rates import DatedRate, rate_standing

PAN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")


def rupees(amount):
    return Decimal(amount).quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def financial_year(day):
    """The April-to-March year a day falls in, as (first day, last day)."""
    start = datetime.date(day.year if day.month >= 4 else day.year - 1, 4, 1)
    return start, datetime.date(start.year + 1, 3, 31)


def validate_pan(value):
    pan = (value or "").strip().upper()
    if not PAN.match(pan):
        raise ValidationError(f"{value!r} is not a PAN: five letters, four digits, a letter.")
    return pan


class ThresholdMode(models.TextChoices):
    EXCESS = "excess", "On what the year passes the threshold by (194Q)"
    WHOLE = "whole", "On the whole year once a limit is passed (194C, 194J)"


class TdsSection(AuditModel):
    code = models.CharField(max_length=16, unique=True, help_text="The plant's code for it: 194Q, 194C, 194J")
    name = models.CharField(max_length=128)
    # The section of each Act it is under: the return, the challan and the screens name the 1961 Act's for a
    # period before 1 April 2026 and the 2025 Act's from it (statutory_names.section_on).
    section_1961 = models.CharField(max_length=32, blank=True, default="", db_default="",
                                    help_text="Its section of the Income-tax Act 1961: 194C.")
    section_2025 = models.CharField(max_length=32, blank=True, default="", db_default="",
                                    help_text="Its section of the Income-tax Act 2025: 393(1).")
    # The rates are dated rows (TdsRate), confirmed by the accountant, as TCS's are (O233).
    mode = models.CharField(max_length=8, choices=ThresholdMode.choices, default=ThresholdMode.WHOLE)
    # What a new rate row starts from when it states none (L14). A bill is worked at the thresholds of the rate
    # row standing on its day (thresholds_on), never these: edited later, they change no row and no bill.
    single_threshold = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True,
        help_text="What a new rate row takes as its one-bill threshold when it states none. A bill is worked at "
                  "its day's rate row's. Empty for none.")
    annual_threshold = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True,
        help_text="What a new rate row takes as its year's threshold when it states none. A bill is worked at its "
                  "day's rate row's. Empty for none.")
    payable_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Where tax the company deducts is owed until a challan pays it over.")
    receivable_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Where tax a customer deducted waits to be claimed against Form 26AS.")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]
        constraints = [
            models.CheckConstraint(
                check=~Q(mode="excess") | Q(annual_threshold__isnull=False),
                name="tds_excess_has_an_annual_threshold"),
        ]

    def __str__(self):
        return f"{self.code} {self.name}"

    def save(self, *args, **kwargs):
        from .money import refuse_money_kept_as, settings_fields

        refuse_money_kept_as(self, *settings_fields(TdsSection))
        super().save(*args, **kwargs)

    def rate_on(self, day):
        """The rate row that applies on `day`, confirmed by the accountant; refused in words otherwise."""
        return rate_standing(self, day, "TDS", "deducted", "TDS rates")

    def code_on(self, day):
        """The section of the Act standing on `day` (statutory_names.section_on), as TcsSection.code_on."""
        from .statutory_names import section_on

        return section_on(self, day)

    def thresholds_on(self, day):
        """
        (one bill, the year) the law sets for the section on `day`: the rate row standing that day's (L14), a row
        dated after the day never; before any row, what the section was set up with. Whether the row is confirmed
        is asked where something is deducted at it (rate_on), not here: the posting check reads the thresholds of
        a row the accountant has still to confirm to say a bill is under them.
        """
        from .dated_rates import row_on

        row = row_on(self.rates, day)
        if row is None:
            return self.single_threshold, self.annual_threshold
        return row.single_threshold, row.annual_threshold

    def owed(self, rate, this, year_before, untaxed_before, thresholds=None):
        """
        (base, tax, caught up) on a bill of `this`, with `year_before` already
        billed by the party this year and `untaxed_before` of it never taxed.
        `caught up`: the base takes in those earlier bills, which are then
        covered by this deduction. `thresholds`, (one bill, the year), are the
        bill's day's (thresholds_on); not given, the section's own, which a
        caller still to pass its day's reads (L14: sales.brokers).
        """
        this, year_before = Decimal(this), Decimal(year_before)
        single, annual = thresholds if thresholds is not None else (self.single_threshold, self.annual_threshold)
        if self.mode == ThresholdMode.EXCESS:
            if annual is None:
                raise ValidationError(f"{self.code} taxes what the year passes its threshold by, and its rate row "
                                      "states no year's threshold. Give it one under Settings > TDS rates.")
            limit = annual
            base = max(Decimal("0"), year_before + this - limit) - max(Decimal("0"), year_before - limit)
            return base, rupees(base * Decimal(rate) / 100), False
        no_limit = single is None and annual is None
        year_crossed = annual is not None and year_before + this > annual
        if no_limit or year_crossed:
            base, caught_up = Decimal(untaxed_before) + this, True
        elif single is not None and this > single:
            # Past the single limit, the bill is taxed alone (s.194C(5)): the
            # year's earlier bills under it are spared until the year passes
            # its own limit.
            base, caught_up = this, False
        else:
            base, caught_up = Decimal("0"), False
        return base, rupees(base * Decimal(rate) / 100), caught_up


# Readers of whether a rate row's thresholds were worked at by something its `deductions` do not name (L14): a
# deduction at a party's own rate reads the section's thresholds of its day and points at no row. Registered by the
# module that keeps such deductions (purchasing.tds), so accounting imports neither trading module.
THRESHOLD_USES = []


def register_threshold_use(reader):
    """`reader(row)`: whether a record stands that was worked at `row`'s thresholds without naming the row."""
    if reader not in THRESHOLD_USES:
        THRESHOLD_USES.append(reader)


class TdsRate(DatedRate, AuditModel):
    """
    What the law sets for a section from a day: the rate with a PAN and without, and the thresholds (L14). Deducted
    at only once the accountant confirms it; a new budget is a new row from its day.
    """

    section = models.ForeignKey(TdsSection, on_delete=models.PROTECT, related_name="rates")
    applies_from = models.DateField(help_text="The first day the law sets this rate for.")
    rate_percent = models.DecimalField(max_digits=7, decimal_places=4,
                                       help_text="Deducted from a party whose PAN is on file.")
    no_pan_rate_percent = models.DecimalField(
        max_digits=7, decimal_places=4,
        help_text="Deducted from a party with no PAN on file (section 206AA).")
    single_threshold = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True,
        help_text="From this day, one bill above this is taxed. Empty for none. Left out when the row is made, "
                  "the section's figure.")
    annual_threshold = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True,
        help_text="From this day, the year's bills from one party above this are taxed (194Q: what they pass it "
                  "by). Empty for none. Left out when the row is made, the section's figure.")
    authority = models.CharField(max_length=128, blank=True,
                                 help_text="Where the rate comes from: the section, the notification.")
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+", editable=False)
    confirmed_on = models.DateField(null=True, blank=True, editable=False,
                                    help_text="When the accountant confirmed it. Until then nothing is "
                                              "deducted at it.")

    # The dated-rate rules, shared with TCS (accounting.dated_rates). The thresholds are figures a confirmation
    # vouches for; named by the screen, and not asked of a caller written before they were dated (L14).
    FIGURES = ("section_id", "applies_from", "rate_percent", "no_pan_rate_percent", "single_threshold",
               "annual_threshold")
    OPTIONAL_FIGURES = ("single_threshold", "annual_threshold")
    TAKEN_BY = "deductions"
    TAKEN_WORDS = "Bills were deducted"

    class Meta:
        ordering = ["section", "-applies_from"]
        verbose_name = "TDS rate"
        permissions = [("confirm_tdsrate", "Can confirm a TDS rate as the law's")]
        constraints = [
            models.UniqueConstraint(fields=["section", "applies_from"], name="one_tds_rate_per_section_and_day"),
            models.CheckConstraint(check=Q(rate_percent__gte=0) & Q(no_pan_rate_percent__gte=0),
                                   name="tds_rate_rows_not_negative"),
        ]

    def __str__(self):
        return f"{self.section.code} {self.rate_percent.normalize():f}% from {self.applies_from}"

    def taken(self):
        return super().taken() or any(reader(self) for reader in THRESHOLD_USES)

    def save(self, *args, **kwargs):
        if self._state.adding and self.single_threshold is None and self.annual_threshold is None \
                and self.section_id is not None:
            # Stated nowhere, the row takes the section's figures as they stand now, and keeps them (L14).
            self.single_threshold, self.annual_threshold = (self.section.single_threshold,
                                                            self.section.annual_threshold)
        for name in ("single_threshold", "annual_threshold"):
            value = getattr(self, name)
            if value is not None and Decimal(value) < 0:
                raise ValidationError({name: "A threshold is nothing or more."})
        if self.section_id is not None and self.section.mode == ThresholdMode.EXCESS and self.annual_threshold is None:
            raise ValidationError({"annual_threshold": (
                f"{self.section.code} taxes what the year passes its threshold by: give the year's threshold from "
                f"{self.applies_from:%d %b %Y}." if self.applies_from else "give the year's threshold.")})
        return super().save(*args, **kwargs)


def deduction_terms(party, section=None, day=None):
    """
    (section, rate, PAN, rate row) a party is deducted at on `day`: the
    section given, or the one on its profile; its own rate standing that day
    (no row: an individual's, or a lower-deduction certificate's between its
    dates, O247), or the section's confirmed rate standing that day
    (TdsRate), with a PAN or without.
    """
    profile = getattr(party, "tax_profile", None)
    section = section or (profile.tds_section if profile else None)
    if section is None:
        raise ValidationError(f"{party} has no TDS section on its tax profile; say which section.")
    if not section.is_active:
        raise ValidationError(f"{section} is no longer in use.")
    pan = profile.pan_on_file() if profile else ""
    own = profile.own_tds_rate_on(section, day) if profile else None
    if own is not None:
        return section, own, pan, None
    rate = section.rate_on(day)
    return section, rate.percent_for(pan), pan, rate
