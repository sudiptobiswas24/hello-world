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

from apps.core.models import AuditModel, to_date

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

    def owed(self, rate, this, year_before, untaxed_before, *, thresholds):
        """
        (base, tax, caught up) on a bill of `this`, with `year_before` already
        billed by the party this year and `untaxed_before` of it never taxed.
        `caught up`: the base takes in those earlier bills, which are then
        covered by this deduction. `thresholds`, (one bill, the year), are the
        bill's day's (thresholds_on), and must be given: the section's own are a
        template a broker's bill read in their place, so the next budget's row
        changed vendors' deductions and not brokers' (L14, review of w3-gst).
        """
        this, year_before = Decimal(this), Decimal(year_before)
        single, annual = thresholds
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


# ---------------------------------------------------------------------------------------------------------------
# What the law charges for TDS paid or filed late (w3-gst part 2): s.201(1A) interest and the s.234E fee, as dated
# figures; the quarterly statements as filed; and the arithmetic of "a month or part of a month".
# ---------------------------------------------------------------------------------------------------------------

from django.db import transaction  # noqa: E402

from .dated_rates import add_months, standing  # noqa: E402

TDS_FIGURES_SCREEN = "TDS figures"


class TdsFigureKind(models.TextChoices):
    LATE_DEDUCTION = "late_deduction_interest", "Interest on tax deducted late, % a month or part (s.201(1A)(i))"
    LATE_DEPOSIT = "late_deposit_interest", "Interest on tax deposited late, % a month or part (s.201(1A)(ii))"
    LATE_FILING = "late_filing_fee", "Fee a day on a statement filed late (s.234E)"


# Readers of whether a charge was worked at a figure row, registered by the module that keeps the charges.
FIGURE_USES = []


def register_figure_use(reader):
    if reader not in FIGURE_USES:
        FIGURE_USES.append(reader)


class TdsFigure(DatedRate, AuditModel):
    """One figure the Income-tax Act sets for TDS paid or filed late, from the day it applies; worked at only once the
    accountant confirms it. Interest is read at the first day of the delay; the fee at the day after the due date."""

    kind = models.CharField(max_length=32, choices=TdsFigureKind.choices)
    applies_from = models.DateField(help_text="The first day the law sets this figure for.")
    value = models.DecimalField(max_digits=18, decimal_places=4,
                                help_text="A percentage a month, or rupees a day, as its kind says.")
    authority = models.CharField(max_length=255, blank=True, help_text="Where it comes from: the section.")
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+", editable=False)
    confirmed_on = models.DateField(null=True, blank=True, editable=False,
                                    help_text="When the accountant confirmed it, or when it was carried from the "
                                              "statutory file. Until then nothing is worked at it.")

    FIGURES = ("kind", "applies_from", "value")
    TAKEN_WORDS = "Interest or a fee was booked"

    class Meta:
        ordering = ["kind", "-applies_from"]
        verbose_name = "TDS figure"
        permissions = [("confirm_tdsfigure", "Can confirm a TDS figure as the law's")]
        constraints = [
            models.UniqueConstraint(fields=["kind", "applies_from"], name="one_tds_figure_a_kind_a_day"),
            models.CheckConstraint(check=Q(value__gte=0), name="tds_figure_not_negative"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.value.normalize():f} from {self.applies_from}"

    def save(self, *args, **kwargs):
        if self.value is not None and Decimal(self.value) < 0:
            raise ValidationError({"value": ["A figure the law sets is nothing or more."]})
        if self.kind not in TdsFigureKind.values:
            raise ValidationError({"kind": [f"{self.kind!r} is not a figure kept here."]})
        return super().save(*args, **kwargs)

    def taken(self):
        return self.pk is not None and any(reader(self) for reader in FIGURE_USES)

    def span_end(self):
        later = TdsFigure.objects.filter(kind=self.kind, applies_from__gt=self.applies_from).order_by(
            "applies_from").first()
        return later.applies_from - datetime.timedelta(days=1) if later is not None else None


def _seed_figures(kind):
    from django.utils import timezone

    from apps.core.models import numbering_first

    from .statutory_load import rows

    with transaction.atomic():
        numbering_first()
        if TdsFigure.objects.filter(kind=kind).exists():
            return
        for row in rows("tds_figures"):
            if row["kind"] == kind:
                TdsFigure.objects.create(kind=kind, applies_from=datetime.date.fromisoformat(row["applies_from"]),
                                         value=Decimal(row["value"]), authority=row["source"][:255],
                                         confirmed_on=timezone.localdate())


def tds_figure_rows(kind):
    if not TdsFigure.objects.filter(kind=kind).exists():
        _seed_figures(kind)
    return TdsFigure.objects.filter(kind=kind)


def tds_figure_on(kind, day):
    """The confirmed figure of `kind` standing on `day`, as the row; refused in words otherwise."""
    return standing(tds_figure_rows(kind), day, TdsFigureKind(kind).label, "worked", TDS_FIGURES_SCREEN,
                    figure=lambda row: f"{row.value.normalize():f}")


def months_or_part(start, end):
    """
    The months or part of a month from `start` to `end` (s.201(1A): "for every month or part of a month ... from the
    date on which ... to the date on which"): `start` excluded and `end` counted (General Clauses Act s.9), each
    month a British calendar month reckoned from `start` (s.3(35)), so a month from 31 January ends on the last day
    of February. Part of a month is a month (rule 119A(b)). TRACES counts calendar months instead (calendar_months);
    which the law means is a question for the tax adviser (the w3-gst report).
    """
    if end <= start:
        return 0
    months = 1
    while add_months(start, months) < end:
        months += 1
    return months


def calendar_months(start, end):
    """Every calendar month the span touches, both ends included: how TRACES counts it."""
    if end <= start:
        return 0
    return (end.year * 12 + end.month) - (start.year * 12 + start.month) + 1


def interest_base(tax):
    """Rule 119A(c): interest is worked on the tax rounded down to a multiple of 100 rupees."""
    return (Decimal(tax) / 100).quantize(Decimal("1"), rounding="ROUND_FLOOR") * 100


def interest_on(tax, rate_percent, months):
    """Interest on `tax` at `rate_percent` a month for `months`: on the base rule 119A(c) sets, in whole rupees."""
    return rupees(interest_base(tax) * Decimal(rate_percent) * months / 100)


# The quarterly statements kept here, by the key each is stored and asked for under (the 1961 Act's form, as the
# return utility still knows it), with what it reports. Never shown as a name: the law names each for its quarter
# (statement_name), Form 26Q to March 2026 and Form 140 from April (statutory/names.csv, O967).
STATEMENT_CHOICES = [("24Q", "Tax deducted from salary"), ("26Q", "Tax deducted from residents"),
                     ("27Q", "Tax deducted from non-residents"), ("27EQ", "Tax collected")]
# The key in statutory/names.csv each statement's name is kept under.
STATEMENT_NAMES = {"24Q": "salary_tds_return", "26Q": "tds_return", "27Q": "nonresident_tds_return",
                   "27EQ": "tcs_return"}


def statement_name(form, quarter_start):
    """
    The name the law gives `form`'s statement for the quarter holding `quarter_start`, at the quarter's end as every
    return is named (statutory_names.heading): "Form 26Q" to March 2026, "Form 140" from April. Refused where
    names.csv names none for the quarter (27Q from April 2026, until the tax adviser names its form).
    """
    from .statutory_names import name_on

    return name_on(STATEMENT_NAMES[form], quarter_of(to_date(quarter_start))[1])


def statement_words(form, quarter_start):
    """`form`'s statement for the quarter, for a sentence: its name then, or what it reports where none is named yet."""
    try:
        return statement_name(form, quarter_start)
    except ValidationError:
        return f"the statement of {dict(STATEMENT_CHOICES)[form].lower()}"


def statement_label(form, quarter_start):
    """`form`'s statement for the quarter on a screen: "Form 140, tax deducted from residents"; what it reports alone
    where no name is given for the quarter, never the 1961 Act's name on a later quarter."""
    what = dict(STATEMENT_CHOICES)[form]
    try:
        return f"{statement_name(form, quarter_start)}, {what[0].lower()}{what[1:]}"
    except ValidationError:
        return what


def statement_choices():
    """The statements kept here, by key, with what each reports: a screen's choices, never a form's number."""
    return [{"form": form, "label": label} for form, label in STATEMENT_CHOICES]
# What each form's statement deducted or collected in a quarter, read by the module that keeps it (purchasing: 26Q;
# the statutory calendar's module for 24Q and 27EQ): the ceiling of its s.234E fee.
STATEMENT_TAX = {}


def register_statement_tax(form, reader):
    """`reader(start, end)`: the tax `form`'s statement for the quarter deducted or collected."""
    STATEMENT_TAX[form] = reader


def statement_tax(form, start, end):
    reader = STATEMENT_TAX.get(form)
    if reader is None:
        raise ValidationError(f"What {statement_words(form, start)} deducts is not kept here, so its late fee cannot "
                              "be worked.")
    return reader(start, end)


def quarter_of(day):
    """(first day, last day) of the quarter `day` falls in."""
    from .dated_rates import period_of

    return period_of("26q", day)


def statement_due(form, quarter_start):
    from .dated_rates import STATEMENT_FORMS, statutory_due

    obligation = {name: key for key, name in STATEMENT_FORMS.items()}[form]
    return statutory_due(obligation, quarter_start)


class TdsStatement(AuditModel):
    """
    A quarterly TDS or TCS statement as filed: the form, the quarter, the day it was filed and the receipt number
    the utility gave. Recorded by whoever filed it, since nothing here files. Never edited and never deleted: a
    statement is corrected by a correction statement on the portal. The day filed decides its s.234E fee.
    """

    form = models.CharField(max_length=4, choices=STATEMENT_CHOICES)
    quarter_start = models.DateField(help_text="The quarter's first day: 1 April, 1 July, 1 October or 1 January.")
    filed_on = models.DateField()
    receipt = models.CharField(max_length=32, blank=True, help_text="The provisional receipt number (token) the "
                                                                     "portal gave, fifteen digits.")

    class Meta:
        ordering = ["-quarter_start", "form"]
        verbose_name = "TDS statement filed"
        constraints = [models.UniqueConstraint(fields=["form", "quarter_start"], name="one_tds_statement_a_quarter")]

    def __str__(self):
        end = quarter_of(self.quarter_start)[1]
        words = statement_words(self.form, self.quarter_start)
        return f"{words[0].upper()}{words[1:]} for {self.quarter_start:%b %Y} to {end:%b %Y}"

    def save(self, *args, **kwargs):
        from django.utils import timezone

        if not self._state.adding:
            raise ValidationError("A statement is recorded as it was filed; it is corrected on the portal by a "
                                  "correction statement, not edited here.")
        problems = {}
        if self.form not in dict(STATEMENT_CHOICES):
            problems["form"] = [f"{self.form!r} is not a statement kept here."]
        start = self.quarter_start
        if start is not None and (start.day != 1 or start.month not in (1, 4, 7, 10)):
            problems["quarter_start"] = ["A quarter's first day: 1 April, 1 July, 1 October or 1 January."]
        if self.receipt and not re.fullmatch(r"\d{15}", self.receipt.strip()):
            problems["receipt"] = ["The receipt (token) number is the fifteen digits the portal gave."]
        if not problems and start is not None:
            # A statement the law names no form for in its quarter is not recorded under the 1961 Act's (O967).
            try:
                statement_name(self.form, start)
            except ValidationError as exc:
                problems["form"] = exc.messages
        if problems:
            raise ValidationError(problems)
        if self.filed_on and self.filed_on > timezone.localdate():
            raise ValidationError({"filed_on": ["That day has not come."]})
        end = quarter_of(start)[1]
        if self.filed_on and self.filed_on <= end:
            raise ValidationError({"filed_on": [f"A statement for the quarter to {end:%d %b %Y} is filed after it "
                                                "ends."]})
        self.receipt = self.receipt.strip()
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A statement filed stays filed: it is corrected on the portal by a correction statement.")

    def due(self):
        return statement_due(self.form, self.quarter_start)
