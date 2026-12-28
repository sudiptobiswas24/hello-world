"""
The figures the GST law sets, as dated rows (L14): the interest on tax paid
late, the late fee a day and its ceilings, and the e-invoice reporting
window. The set-off and the e-invoice once held them as constants in their
code, so the next notification meant a release; now it is a row from the
day it applies, confirmed by the accountant, on the one dated-rate
mechanism TDS and TCS use (accounting.dated_rates).

**A row dated after a day never applies to it.** The set-off works its
interest day by day at the rate standing on each day of the delay, so a
change in the middle of a delay splits it: 15 days at 18% and 15 at 12%
on 10,000 is 123.29, not 147.95 (calc_w3-gst/scenarios.py). The late fee
is the fee a day standing on each day, to the ceiling standing on the day
the return fell due.

**Where they come from.** statutory/gst_figures.csv, a row with its source
each. A kind with no row at all (a new plant, a test database built
without migrations) is seeded from the file the first time it is asked
for, confirmed as carried: they are the figures the code applied before
L14, and refusing the set-off until somebody confirmed them would stop a
plant that has paid at them for years. A later figure is a row the
accountant adds on the screen (Settings > GST figures) and confirms.
"""

import datetime
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounting.dated_rates import DatedRate, row_on, standing
from apps.core.models import AuditModel, numbering_first, to_date

ZERO = Decimal("0")
SCREEN = "GST figures"


class FigureKind(models.TextChoices):
    INTEREST = "interest_percent", "Interest on tax paid late, % a year (s.50(1))"
    LATE_FEE = "late_fee_per_day", "Late fee a day under each of CGST and SGST (s.47)"
    NIL_LATE_FEE = "nil_late_fee_per_day", "Late fee a day on a nil return, under each"
    CEILING_1_5 = "late_fee_ceiling_1_5", "Late fee ceiling, turnover up to 1.5 crore, under each"
    CEILING_5 = "late_fee_ceiling_5", "Late fee ceiling, turnover up to 5 crore, under each"
    CEILING_ABOVE = "late_fee_ceiling_above", "Late fee ceiling, turnover above 5 crore, under each"
    NIL_CEILING = "nil_late_fee_ceiling", "Late fee ceiling on a nil return, under each"
    EINVOICE_DAYS = "einvoice_report_days", "Days after its date an invoice may still be e-invoiced"
    EINVOICE_TURNOVER = "einvoice_report_turnover", "Turnover from which that limit applies"


# The ceiling of each turnover band (GstLedgers.BANDS).
CEILING_OF_BAND = {"1.5": FigureKind.CEILING_1_5, "5": FigureKind.CEILING_5, "above": FigureKind.CEILING_ABOVE}
# What a set-off is worked at; the others are read for a warning and take nothing.
SET_OFF_KINDS = {FigureKind.INTEREST, FigureKind.LATE_FEE, FigureKind.NIL_LATE_FEE, FigureKind.CEILING_1_5,
                 FigureKind.CEILING_5, FigureKind.CEILING_ABOVE, FigureKind.NIL_CEILING}


class GstFigure(DatedRate, AuditModel):
    """One figure the GST law sets, from the day it applies; worked at only once the accountant confirms it."""

    kind = models.CharField(max_length=32, choices=FigureKind.choices)
    applies_from = models.DateField(help_text="The first day the law sets this figure for.")
    value = models.DecimalField(max_digits=18, decimal_places=4,
                                help_text="The figure: a percentage, rupees, days or rupees of turnover, as its kind "
                                          "says.")
    authority = models.CharField(max_length=255, blank=True,
                                 help_text="Where it comes from: the section, the notification, the advisory.")
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+", editable=False)
    confirmed_on = models.DateField(null=True, blank=True, editable=False,
                                    help_text="When the accountant confirmed it, or when it was carried from the "
                                              "statutory file. Until then nothing is worked at it.")

    FIGURES = ("kind", "applies_from", "value")
    TAKEN_WORDS = "A GST set-off was worked"

    class Meta:
        ordering = ["kind", "-applies_from"]
        verbose_name = "GST figure"
        permissions = [("confirm_gstfigure", "Can confirm a GST figure as the law's")]
        constraints = [
            models.UniqueConstraint(fields=["kind", "applies_from"], name="one_gst_figure_a_kind_a_day"),
            models.CheckConstraint(check=Q(value__gte=0), name="gst_figure_not_negative"),
        ]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.value.normalize():f} from {self.applies_from}"

    def save(self, *args, **kwargs):
        # A serializer runs neither clean() nor the constraint's words.
        if self.value is not None and Decimal(self.value) < 0:
            raise ValidationError({"value": ["A figure the law sets is nothing or more."]})
        if self.kind not in FigureKind.values:
            raise ValidationError({"kind": [f"{self.kind!r} is not a figure kept here."]})
        return super().save(*args, **kwargs)

    def span_end(self):
        """The last day it applies: the day before the next row of its kind, or None while it stands."""
        later = GstFigure.objects.filter(kind=self.kind, applies_from__gt=self.applies_from).order_by(
            "applies_from").first()
        return later.applies_from - datetime.timedelta(days=1) if later is not None else None

    def taken(self):
        """A standing set-off made on one of its days was worked at it; the e-invoice window takes nothing."""
        if self.kind not in SET_OFF_KINDS or self.pk is None:
            return False
        from .setoff import GstSetOff

        made = GstSetOff.objects.filter(voided_on__isnull=True, date__gte=self.applies_from)
        end = self.span_end()
        if end is not None:
            made = made.filter(date__lte=end)
        return made.exists()


def _seed(kind):
    """The kind's rows from statutory/gst_figures.csv, where it has none: confirmed as carried (module docstring)."""
    from apps.accounting.statutory_load import rows

    with transaction.atomic():
        numbering_first()
        if GstFigure.objects.filter(kind=kind).exists():
            return
        today = timezone.localdate()
        for row in rows("gst_figures"):
            if row["kind"] != kind:
                continue
            GstFigure.objects.create(kind=kind, applies_from=to_date(row["applies_from"]), value=Decimal(row["value"]),
                                     authority=row["source"][:255], confirmed_on=today)


def _rows(kind):
    if not GstFigure.objects.filter(kind=kind).exists():
        _seed(kind)
    return GstFigure.objects.filter(kind=kind)


def figure_on(kind, day):
    """The figure of `kind` standing on `day`, confirmed; refused in words otherwise."""
    row = standing(_rows(kind), day, FigureKind(kind).label, "worked", SCREEN,
                   figure=lambda row: f"{row.value.normalize():f}")
    return row.value


def figure_or_none(kind, day):
    """The confirmed figure standing on `day`, or None: for a warning that says nothing before its rule began."""
    row = row_on(_rows(kind), day)
    return row.value if row is not None and row.confirmed_on is not None else None


def spans(kind, first, last):
    """
    [(figure, days)] covering `first` to `last`, both counted: each confirmed row of `kind` for the days it stood.
    A row dated after `last` takes nothing; a day no confirmed row covers is refused in words.
    """
    if last < first:
        return []
    rows = _rows(kind)
    found, day = [], first
    while day <= last:
        row = standing(rows, day, FigureKind(kind).label, "worked", SCREEN,
                       figure=lambda row: f"{row.value.normalize():f}")
        later = rows.filter(applies_from__gt=row.applies_from, applies_from__lte=last).order_by("applies_from").first()
        until = later.applies_from - datetime.timedelta(days=1) if later is not None else last
        found.append((row.value, (until - day).days + 1))
        day = until + datetime.timedelta(days=1)
    return found


def crore(value):
    """Rupees of turnover in the words the law uses: 100000000 is "10 crore"."""
    amount = Decimal(value) / Decimal("10000000")
    return f"{amount.normalize():f} crore"
