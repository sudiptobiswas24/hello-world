"""
A rate the law sets, from the day it applies: TCS (accounting.tcs.TcsRate)
and TDS (accounting.tds.TdsRate) keep theirs the one way, here, so the two
cannot drift.

Each rate is a row with the day it applies from, the rate on a party with a
PAN on file and on one without, and the accountant's confirmation. Nothing
is taken at a rate until it is confirmed: a figure seeded by a setup command
or typed by anyone else waits, and the document meanwhile is refused in
words rather than taxed at a guess. A rate something was taken at is a
fact: changing its figures is refused, and a new rate is a new row from the
day it applies. What a document took is kept on it, with the row, as the
rate stood (O233: TDS rates were a table of today's figures).
"""

import datetime
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone
from django.utils.dateparse import parse_date

from apps.core.models import lock_rows


def _same(stored, given):
    """Whether a figure as stored is the one a request read, given as text or as the value."""
    if given is None or given == "":
        return stored in (None, "")
    if isinstance(stored, Decimal):
        try:
            return Decimal(str(given)) == stored
        except InvalidOperation:
            return False
    if isinstance(stored, datetime.date):
        return (given if isinstance(given, datetime.date) else parse_date(str(given))) == stored
    return str(stored) == str(given)


class DatedRate:
    """
    The rules of a dated rate row. The model has `section` (its rates as
    `section.rates`), `applies_from`, `rate_percent`, `no_pan_rate_percent`,
    `confirmed_by` and `confirmed_on`, and names:
      FIGURES, the fields a confirmation vouches for;
      OPTIONAL_FIGURES, those of them a confirmation vouches for only where
        the reader names them (a figure added to the row after its screens
        and callers were written: the screen sends it, an older caller is not
        refused for not knowing it, L14);
      TAKEN_BY, the related name of what was taken at the rate, or a tuple of
        them where more than one kind of record is (L14: a deduction at the
        rate and one worked at its thresholds);
      TAKEN_WORDS, those documents in words ("Invoices collected").

    A row need not hang from a section: the GST figures (gst.figures) are
    keyed by what they are, the GST rates (gst.rates) by HSN. `standing()`
    reads any set of rows by the day; rate_standing() is it for a section.
    """

    FIGURES = ("section_id", "applies_from", "rate_percent", "no_pan_rate_percent")
    OPTIONAL_FIGURES = ()
    TAKEN_BY = ""
    TAKEN_WORDS = ""

    @classmethod
    def _taken_by(cls):
        return (cls.TAKEN_BY,) if isinstance(cls.TAKEN_BY, str) else tuple(cls.TAKEN_BY)

    def taken(self):
        return any(getattr(self, name).exists() for name in self._taken_by() if name)

    @classmethod
    def with_taken(cls, queryset):
        """
        The rows, each with `was_taken` asked in the one query: a list read `taken()` once a row, an EXISTS for
        each (O568). Only for what is shown; delete() asks again, as it is refused.
        """
        names = [name for name in cls._taken_by() if name]
        if not names:
            return queryset
        asked = None
        for name in names:
            relation = cls._meta.get_field(name)
            exists = Exists(relation.related_model._default_manager.filter(**{relation.field.name: OuterRef("pk")}))
            asked = exists if asked is None else asked | exists
        return queryset.annotate(was_taken=asked)

    def save(self, *args, **kwargs):
        if self._state.adding:
            return super().save(*args, **kwargs)
        # Under the row's lock, which a deduction or collection reading it holds too: edited as a bill
        # deducted, the deduction kept 2% on a row that then said 5% (review F4).
        with transaction.atomic():
            lock_rows(self, refresh=False)
            before = type(self).objects.get(pk=self.pk)
            changed = any(getattr(before, name) != getattr(self, name) for name in self.FIGURES)
            if changed and self.taken():
                raise ValidationError(f"{self.TAKEN_WORDS} at this rate; a new rate is a new row from the day "
                                      "it applies.")
            if changed:
                # A changed figure is a new figure: the accountant confirms it again.
                self.confirmed_by, self.confirmed_on = None, None
            return super().save(*args, **kwargs)

    def kept_because(self, taken=None):
        """
        Why the row may not be deleted, in words, or "" where it may. delete() refuses in these words and the
        screen reads them to offer Delete or not (O556), so the two cannot disagree. `taken` is whether it was
        taken, where a list asked it of every row at once (with_taken); asked here otherwise.
        """
        if taken is None:
            taken = self.taken()
        return f"{self.TAKEN_WORDS} at this rate; it stays." if taken else ""

    def delete(self, *args, **kwargs):
        if reason := self.kept_because():
            raise ValidationError(reason)
        return super().delete(*args, **kwargs)

    def confirm(self, user, seen=None):
        """
        The accountant's word that the rate is the law's: from now it is taken
        at. It vouches for the figures the accountant read (`seen`, as a request
        gives them; by default this row as it was read), and is refused if the
        row has changed since, or is confirmed already: a screen read at 2%,
        edited to 20% by another, then confirmed, confirmed 20% (review F9).
        """
        read = seen if seen is not None else {name: getattr(self, name) for name in self.FIGURES}
        with transaction.atomic():
            lock_rows(self, refresh=False)
            stored = type(self).objects.get(pk=self.pk)
            if stored.confirmed_on is not None:
                raise ValidationError(f"{stored} is already confirmed, on {stored.confirmed_on:%d %b %Y}.")
            moved = [name.removesuffix("_id").replace("_", " ") for name in self.FIGURES
                     if (name in read or name not in self.OPTIONAL_FIGURES)
                     and not _same(getattr(stored, name), read.get(name))]
            if moved:
                raise ValidationError(
                    f"{stored} is not what was read: its {', '.join(moved)} differ. Read it again, and confirm "
                    "what it says now.")
            stored.confirmed_by, stored.confirmed_on = user, timezone.localdate()
            super(DatedRate, stored).save(update_fields=["confirmed_by", "confirmed_on", "updated_at"])
        self.confirmed_by, self.confirmed_on = stored.confirmed_by, stored.confirmed_on

    def percent_for(self, pan):
        """The rate on a party with `pan` on file, or the no-PAN rate."""
        return self.rate_percent if pan else self.no_pan_rate_percent


def row_on(rows, day):
    """The row of `rows` that applies on `day`: the latest dated on or before it, confirmed or not; None before any."""
    return rows.filter(applies_from__lte=day).order_by("-applies_from", "-pk").first()


def standing(rows, day, what, taken, screen, figure=None):
    """
    The row of `rows` that applies on `day`, confirmed by the accountant; refused in words otherwise. A row
    dated after `day` never applies to it, however long after the day it was entered: the next budget's row
    leaves every document before it as it was. `what` names the figure ("GST interest under s.50(1)"), `taken`
    what is done at it, `screen` where it is kept, `figure(row)` the row's figure in words for a refusal.
    """
    row = row_on(rows, day)
    if row is None:
        raise ValidationError(f"{what} has no figure from {day:%d %b %Y} or before, so this cannot be worked: the "
                              f"accountant enters the figure the law sets and the day it applies from, under "
                              f"Settings > {screen}.")
    if row.confirmed_on is None:
        shown = f" at {figure(row)}" if figure is not None else ""
        raise ValidationError(
            f"{what}{shown} from {row.applies_from:%d %b %Y} is not confirmed by the accountant, so this cannot be "
            f"worked and nothing is {taken} at it yet: confirm it, or correct it, under Settings > {screen}.")
    return row


def rate_standing(section, day, tax, taken, screen):
    """
    The rate row of `section` that applies on `day`, confirmed by the
    accountant; refused in words otherwise. `tax` is "TCS" or "TDS", `taken`
    what is done at it ("collected", "deducted"), `screen` where it is kept.
    """
    # The words name the tax, its section and the screen it is confirmed on: a supply the law taxes at source
    # is never posted taking nothing (g22, integrator's decision), and the person refused must know where to go.
    rate = row_on(section.rates, day)
    if rate is None:
        raise ValidationError(f"{tax} under {section.code} has no rate from {day:%d %b %Y} or before, so this "
                              f"cannot be posted: the accountant enters the rate the law sets and the day it "
                              f"applies from, under Settings > {screen}.")
    if rate.confirmed_on is None:
        raise ValidationError(
            f"{tax} under {section.code} at {rate.rate_percent.normalize():f}% from {rate.applies_from:%d %b %Y} "
            f"is not confirmed by the accountant, so this cannot be posted and nothing is {taken} at it yet: "
            f"confirm it, or correct it, under Settings > {screen}.")
    return rate


# ---------------------------------------------------------------------------------------------------------------
# The days the law sets for paying and filing (w3-gst part 2): dated rows on the same mechanism, read by the TDS
# deposit check and its interest, the 234E fee, the GST set-off and the statutory calendar (gst.duedates).
# ---------------------------------------------------------------------------------------------------------------

from django.conf import settings as _settings  # noqa: E402
from django.db import models as _models  # noqa: E402

from apps.core.models import AuditModel as _AuditModel  # noqa: E402


class Obligation(_models.TextChoices):
    GSTR1 = "gstr1", "GSTR-1"
    GSTR3B = "gstr3b", "GSTR-3B"
    GSTR9 = "gstr9", "GSTR-9"
    GSTR9C = "gstr9c", "GSTR-9C"
    TDS_DEPOSIT = "tds_deposit", "TDS deposit"
    TCS_DEPOSIT = "tcs_deposit", "TCS deposit"
    # What each statement reports, never its form's number: the law names that for the quarter (accounting.tds
    # statement_name), Form 26Q to March 2026 and Form 140 from April (O967).
    STATEMENT_24Q = "24q", "Quarterly statement, tax deducted from salary"
    STATEMENT_26Q = "26q", "Quarterly statement, tax deducted from residents"
    STATEMENT_27Q = "27q", "Quarterly statement, tax deducted from non-residents"
    STATEMENT_27EQ = "27eq", "Quarterly statement, tax collected"
    PF = "pf", "Provident fund"
    ESI = "esi", "ESI"
    PT = "pt", "Professional tax"
    ADVANCE_TAX = "advance_tax", "Advance tax instalment"


# How long a period each obligation is for: what it is paid or filed for.
PERIOD_OF = {
    Obligation.GSTR1: "month", Obligation.GSTR3B: "month", Obligation.TDS_DEPOSIT: "month",
    Obligation.TCS_DEPOSIT: "month", Obligation.PF: "month", Obligation.ESI: "month", Obligation.PT: "month",
    Obligation.STATEMENT_24Q: "quarter", Obligation.STATEMENT_26Q: "quarter", Obligation.STATEMENT_27Q: "quarter",
    Obligation.STATEMENT_27EQ: "quarter", Obligation.ADVANCE_TAX: "quarter",
    Obligation.GSTR9: "year", Obligation.GSTR9C: "year",
}
# The quarterly statements: the statement each obligation is for, by its key (accounting.tds.STATEMENT_CHOICES),
# and back.
STATEMENT_FORMS = {Obligation.STATEMENT_24Q: "24Q", Obligation.STATEMENT_26Q: "26Q",
                   Obligation.STATEMENT_27Q: "27Q", Obligation.STATEMENT_27EQ: "27EQ"}
DUE_DATE_SCREEN = "Due dates"


def month_end(year, month):
    import calendar

    return datetime.date(year, month, calendar.monthrange(year, month)[1])


def add_months(day, months):
    """`day` moved by `months` calendar months, the day of the month kept where the month has it, else its last."""
    year, index = divmod(day.month - 1 + months, 12)
    year, month = day.year + year, index + 1
    return datetime.date(year, month, min(day.day, month_end(year, month).day))


def period_of(obligation, day):
    """(first day, last day) of the period of `obligation` that `day` falls in: its month, its quarter of the April
    year, or the April year itself."""
    kind = PERIOD_OF[Obligation(obligation)]
    if kind == "month":
        return day.replace(day=1), month_end(day.year, day.month)
    if kind == "quarter":
        first_month = day.month - (day.month - 1) % 3
        start = day.replace(month=first_month, day=1)
        return start, month_end(start.year, first_month + 2)
    start = datetime.date(day.year if day.month >= 4 else day.year - 1, 4, 1)
    return start, datetime.date(start.year + 1, 3, 31)


# Readers of whether something was worked from a due-date row (a TDS charge, a GST set-off), registered by the
# module that keeps it: accounting imports neither. `reader(rule)` is True when a standing record read its due.
DUE_DATE_USES = []


def register_due_date_use(reader):
    if reader not in DUE_DATE_USES:
        DUE_DATE_USES.append(reader)


class DueDateRule(DatedRate, _AuditModel):
    """
    The day the law sets for paying or filing one obligation, for periods from a day: so many months after the
    period's last month, on a day of that month (past its end, its last day). A row that names the period's last
    month (`period_end_month`) is for those periods alone (March's TDS, deposited by 30 April; the fourth quarter's
    statement, by 31 May); 0 is every other period. Professional tax is the state's: `region` names it.

    Read at the period's first day: a notification "for the tax periods from January 2021" is a row from 1 January
    2021, and never moves a period before it. Taken at only once the accountant confirms it, as every dated row.
    """

    obligation = _models.CharField(max_length=16, choices=Obligation.choices)
    region = _models.CharField(max_length=4, blank=True, default="",
                               help_text="The state for professional tax (MH); empty where the law is the country's.")
    applies_from = _models.DateField(help_text="The first period (by its first day) the law sets this day for.")
    period_end_month = _models.PositiveSmallIntegerField(
        default=0, help_text="1 to 12: for periods ending in this month only (March's TDS); 0: every other period.")
    months_after = _models.PositiveSmallIntegerField(
        help_text="Months after the period's last month: 1 is the month after, 0 the period's own last month.")
    day = _models.PositiveSmallIntegerField(help_text="The day of that month; past its end, its last day (31: the "
                                                      "last day of any month).")
    portion_percent = _models.DecimalField(
        max_digits=7, decimal_places=4, null=True, blank=True,
        help_text="For an advance tax instalment: the share of the year's tax paid by this day, all instalments to "
                  "date (s.211).")
    authority = _models.CharField(max_length=255, blank=True,
                                  help_text="Where it comes from: the section, the rule, the notification.")
    confirmed_by = _models.ForeignKey(_settings.AUTH_USER_MODEL, null=True, blank=True,
                                      on_delete=_models.PROTECT, related_name="+", editable=False)
    confirmed_on = _models.DateField(null=True, blank=True, editable=False,
                                     help_text="When the accountant confirmed it, or when it was carried from the "
                                               "statutory file. Until then no due is read from it.")

    FIGURES = ("obligation", "region", "applies_from", "period_end_month", "months_after", "day", "portion_percent")
    TAKEN_WORDS = "A charge or set-off was worked from this due date"

    class Meta:
        app_label = "accounting"
        ordering = ["obligation", "region", "period_end_month", "-applies_from"]
        verbose_name = "due date"
        permissions = [("confirm_duedaterule", "Can confirm a due date as the law's")]
        constraints = [
            _models.UniqueConstraint(fields=["obligation", "region", "period_end_month", "applies_from"],
                                     name="one_due_date_rule_a_day"),
            _models.CheckConstraint(check=_models.Q(day__gte=1, day__lte=31, period_end_month__lte=12,
                                                    months_after__lte=12),
                                    name="due_date_rule_in_the_calendar"),
        ]

    def __str__(self):
        which = f" (periods ending in month {self.period_end_month})" if self.period_end_month else ""
        return f"{self.get_obligation_display()}{which}: day {self.day}, {self.months_after} month(s) after, from " \
               f"{self.applies_from}"

    def save(self, *args, **kwargs):
        # A serializer runs neither clean() nor the constraint's words.
        problems = {}
        if self.obligation not in Obligation.values:
            problems["obligation"] = [f"{self.obligation!r} is not an obligation kept here."]
        if self.day is not None and not 1 <= int(self.day) <= 31:
            problems["day"] = ["A day of the month, 1 to 31 (31: the last day of any month)."]
        if self.period_end_month is not None and not 0 <= int(self.period_end_month) <= 12:
            problems["period_end_month"] = ["A month, 1 to 12, or 0 for every period."]
        if self.months_after is not None and int(self.months_after) > 12:
            problems["months_after"] = ["At most twelve months after the period."]
        if self.portion_percent is not None and not 0 < Decimal(self.portion_percent) <= 100:
            problems["portion_percent"] = ["A share of the year's tax, above nothing and at most 100."]
        if problems:
            raise ValidationError(problems)
        self.region = (self.region or "").strip().upper()
        return super().save(*args, **kwargs)

    def taken(self):
        return self.pk is not None and any(reader(self) for reader in DUE_DATE_USES)

    def span(self):
        """(first, last) period start this row is read for: to the day before its next row, or None while it stands."""
        later = DueDateRule.objects.filter(obligation=self.obligation, region=self.region,
                                           period_end_month=self.period_end_month,
                                           applies_from__gt=self.applies_from).order_by("applies_from").first()
        return self.applies_from, (later.applies_from - datetime.timedelta(days=1) if later is not None else None)

    def due_for(self, period_end):
        """The day this row sets for the period ending `period_end`."""
        month = add_months(period_end.replace(day=1), self.months_after)
        return month.replace(day=min(self.day, month_end(month.year, month.month).day))


def _seed_due_dates(obligation):
    """The obligation's rows from statutory/due_dates.csv, where it has none: confirmed as carried (gst.figures)."""
    from django.utils import timezone

    from apps.core.models import numbering_first

    from .statutory_load import rows

    with transaction.atomic():
        numbering_first()
        if DueDateRule.objects.filter(obligation=obligation).exists():
            return
        today = timezone.localdate()
        for row in rows("due_dates"):
            if row["obligation"] != obligation:
                continue
            DueDateRule.objects.create(
                obligation=obligation, region=row["region"], applies_from=parse_date(row["applies_from"]),
                period_end_month=int(row["period_end_month"] or 0), months_after=int(row["months_after"]),
                day=int(row["day"]), portion_percent=Decimal(row["portion_percent"]) if row["portion_percent"] else None,
                authority=row["source"][:255], confirmed_on=today)


def due_date_rows(obligation, region=""):
    if not DueDateRule.objects.filter(obligation=obligation).exists():
        _seed_due_dates(obligation)
    return DueDateRule.objects.filter(obligation=obligation, region=region)


def due_rule(obligation, period_start, period_end, region=""):
    """The confirmed row that sets `obligation`'s due for the period: its own month's row if one stands, else the
    row for every period; refused in words where none is confirmed."""
    label = Obligation(obligation).label
    rows = due_date_rows(obligation, region)
    own = rows.filter(period_end_month=period_end.month)
    if row_on(own, period_start) is not None:
        return standing(own, period_start, f"The due date of {label} for periods ending in {period_end:%B}",
                        "read", DUE_DATE_SCREEN, figure=lambda row: f"day {row.day}")
    return standing(rows.filter(period_end_month=0), period_start, f"The due date of {label}", "read",
                    DUE_DATE_SCREEN, figure=lambda row: f"day {row.day}")


def statutory_due(obligation, day, region=""):
    """The day `obligation` for the period `day` falls in is due: read from its confirmed dated row."""
    start, end = period_of(obligation, day)
    return due_rule(obligation, start, end, region).due_for(end)
