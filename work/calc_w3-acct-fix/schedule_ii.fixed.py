"""
Book depreciation under Schedule II to the Companies Act, 2013 (w3).

What the law says, as read here (the official text could not be read from this machine; every reading below
is for the company's adviser to confirm, and the Part C lives are loaded with their source named by
`manage.py load_schedule_ii`):
  - Part A (1): the depreciable amount is the cost less the residual value, allocated over the useful life.
  - Part A (3)(i): the useful life is not ordinarily other than Part C's, and the residual value not more than
    5% of the original cost; where it is, the financial statements disclose the justification. Here: a
    category's life different from Part C's, or a residual above 5%, is refused without the justification,
    which the notes print.
  - Part A (4) and Part C's note that its lives are for the whole asset: a significant part with a life of
    its own is depreciated separately. Here: a component is a fixed asset of its own whose `parent` is the
    machine, with its own life and its own charges and entries; replacing it takes the old part off at its
    book value and puts the new one on.
  - Part C's note on shift working: the lives are for single-shift working; for the period an asset works
    double shift the depreciation is 50% more, triple shift 100% more, except where Part C marks the class
    NESD (no extra shift depreciation). Here: the shift record is entered as spans of days on the machine
    (`ShiftWorking`), and each month's extra is charged beside its normal charge, as an entry of its own.
  - Part C's note on additions and disposals: depreciation is pro rata from the date of addition and up to
    the date of sale. Here: a month's charge is the year's charge / 12, and a part month takes the share of
    its days in service; a sale on day D is in service to D - 1.
A change of useful life is a change of estimate (AS 10, Ind AS 16): it applies from its date, never to
months already charged. A category's life is dated (`CategoryLife`); from the first of the month it applies
from, what is left to depreciate is spread over the new life less the months already served.

How each month's charge is worked out (and so how a test reconstructs it by hand):
  - Straight line. Within a span of one life, starting at T with B left to depreciate and N months of life
    left (the life less the months served since it went into service, a part month counting its share):
    the charge through a month is round(B x months served since T / N), and each month takes that less
    what the months before it in the span took (total first, divide last). The month its life ends in
    takes all that is left.
  - Written-down value. The rate is 1 - (residual / cost) ^ (12 / life months), to four places (18.10%
    for fifteen years at 5%); after a change of life, from the value left and the months left. Each
    financial year's base is the written-down value at its start (or at T); the charge through a month is
    round(base x rate x months served in the year / 12), less what the year's months before it took.
  - Extra shift: round(B x (days double / 2 + days triple) / (days in the month x N)) under straight line,
    round(base x rate x (days double / 2 + days triple) / (12 x days in the month)) under written-down
    value. Never more than is left to depreciate after the month's normal charge.
Months already charged count at what was charged: the schedule is replayed from where this system took the
asset on, reading posted months as posted, and only months not yet charged are worked out.
"""

import calendar
import datetime
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, localcontext
from fractions import Fraction

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounting.models import AccountingPeriod
from apps.core.models import AuditModel, lock_rows, to_date

NORMAL, EXTRA_SHIFT = "normal", "extra_shift"
# The most Schedule II lets a residual be without a justification in the notes: Part A (3)(i).
RESIDUAL_LIMIT_PERCENT = Decimal("5")
# What Part C's shift note adds for a day worked: double shift half again, triple shift as much again.
SHIFT_FACTORS = {2: Fraction(1, 2), 3: Fraction(1)}
DAY = datetime.timedelta(days=1)


def month_end(day):
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def next_month(day):
    return month_end(day) + DAY


def add_months(day, count):
    """The day `count` months after `day`, on the last day of a shorter month."""
    index = day.year * 12 + day.month - 1 + count
    year, month = divmod(index, 12)
    return datetime.date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def _money(fraction):
    """A Fraction of rupees, half up to the paisa."""
    value = Decimal(fraction.numerator) / Decimal(fraction.denominator)
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def wdv_rate(residual, value, life_months):
    """
    The written-down-value rate that takes `value` to `residual` over `life_months`: 1 - (residual / value)
    ^ (12 / months), to four places. Worked in Decimal, so the same everywhere.
    """
    residual, value = Decimal(residual), Decimal(value)
    if residual <= 0 or value <= residual or life_months <= 0:
        return Decimal("1")
    with localcontext() as context:
        context.prec = 28
        months = Fraction(life_months)
        months = Decimal(months.numerator) / Decimal(months.denominator)
        power = ((residual / value).ln() * Decimal(12) / months).exp()
    return (Decimal(1) - power).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)


def months_served(since, before):
    """Months in service from `since` to the day before `before`: a part first month counts its share of days."""
    since, before = to_date(since), to_date(before)
    if before <= since:
        return Fraction(0)
    served, cursor = Fraction(0), since
    while cursor < before:
        last = min(month_end(cursor), before - DAY)
        served += Fraction((last - cursor).days + 1, calendar.monthrange(cursor.year, cursor.month)[1])
        cursor = last + DAY
    return served


class UsefulLifeClass(AuditModel):
    """
    An entry of Schedule II Part C: a class of asset the law gives a useful life, and whether it earns extra
    shift depreciation (NESD where it does not). Its life is dated (`UsefulLife`).
    """

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=255)
    part_c = models.CharField(max_length=64, blank=True, help_text="Where Part C lists it, as \"IV(i)(a)\".")
    extra_shift = models.BooleanField(
        default=False, help_text="Extra shift depreciation applies (Part C does not mark it NESD).")

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return f"{self.part_c or self.code} {self.name}"

    def life_on(self, day):
        """The useful life Part C gives the class on `day`, in years, or None."""
        row = self.lives.filter(applies_from__lte=to_date(day)).order_by("-applies_from").first()
        return row.life_years if row else None


class UsefulLife(AuditModel):
    """The life Part C gives a class, from the day the law sets it. Never posted: what a category's life is
    measured against, and what the notes print beside it."""

    life_class = models.ForeignKey(UsefulLifeClass, on_delete=models.PROTECT, related_name="lives")
    applies_from = models.DateField()
    life_years = models.PositiveSmallIntegerField()
    authority = models.CharField(max_length=255, help_text="Where the figure comes from: the Act, the schedule, "
                                                           "the notification.")

    class Meta:
        ordering = ["life_class", "-applies_from"]
        constraints = [
            models.UniqueConstraint(fields=["life_class", "applies_from"], name="one_useful_life_a_day"),
            models.CheckConstraint(check=Q(life_years__gt=0), name="useful_life_years_positive"),
        ]

    def __str__(self):
        return f"{self.life_class.part_c or self.life_class.code}: {self.life_years} years from {self.applies_from}"


def statutory_class(category):
    """The Part C class a category is measured against, or None."""
    return category.life_class


def following_assets(category):
    """The assets of `category` whose life is the category's, on the books: what a change of its life moves."""
    from .models import AssetStatus, FixedAsset

    return (FixedAsset.objects.filter(category=category, parent__isnull=True, method__in=SCHEDULE_II_METHODS,
                                      status__in=(AssetStatus.IN_SERVICE, AssetStatus.DISPOSED))
            .order_by("pk"))


def last_charged(assets, since):
    """The standing charge latest on or after `since` among `assets`, or None."""
    from .models import DepreciationEntry

    return (DepreciationEntry.objects.filter(asset__in=assets, reversal__isnull=True, period_end__gte=since)
            .select_related("asset").order_by("-period_end", "-pk").first())


class CategoryLife(AuditModel):
    """
    A category's useful life from the first of a month: the company's estimate, which Schedule II measures
    against Part C. A change of life is a new row from the month it applies; it moves only months not yet
    charged, and a row is fixed once a month at it is charged.
    """

    category = models.ForeignKey("assets.AssetCategory", on_delete=models.PROTECT, related_name="lives")
    applies_from = models.DateField(help_text="The first of the month the life applies from.")
    life_months = models.PositiveSmallIntegerField(
        default=None, help_text="Part C's life for the category's class on that day, if left empty.")
    justification = models.TextField(
        blank=True, help_text="Why the life differs from Part C's: Schedule II asks the notes to disclose it.")

    class Meta:
        ordering = ["category", "-applies_from"]
        constraints = [
            models.UniqueConstraint(fields=["category", "applies_from"], name="one_category_life_a_day"),
            models.CheckConstraint(check=Q(life_months__gt=0), name="category_life_months_positive"),
        ]

    def __str__(self):
        return f"{self.category.code}: {self.life_months} months from {self.applies_from}"

    def statutory_months(self):
        """Part C's life for the category's class on the day this applies from, in months, or None."""
        category = self.category
        years = category.life_class.life_on(self.applies_from) if category.life_class_id else None
        return years * 12 if years else None

    def _refuse_once_charged(self, since, doing, categories=None):
        """
        `doing` refused when an asset following any of `categories` (its own, if none are named) is charged for a
        month from `since`. Their assets are held in one call, in key order, whichever category each follows.
        """
        assets = {asset.pk: asset for category in (categories or [self.category])
                  for asset in following_assets(category)}
        assets = [assets[pk] for pk in sorted(assets)]
        lock_rows(*assets, refresh=False)
        charged = last_charged(assets, since)
        if charged is not None:
            raise ValidationError(
                f"{doing}: {charged.asset} is charged through {charged.period_end:%d %b %Y} at the life then in "
                f"force, and a change of life applies only to months not yet charged. Date it from "
                f"{next_month(charged.period_end):%d %b %Y} or later.")

    @transaction.atomic
    def save(self, *args, **kwargs):
        self.applies_from = to_date(self.applies_from)
        if self.applies_from is None or self.applies_from.day != 1:
            raise ValidationError({"applies_from": [
                "A life applies from the first of a month: a month is the period charged."]})
        statutory = self.statutory_months()
        if self.life_months is None:
            if statutory is None:
                raise ValidationError({"life_months": [
                    f"{self.category} has no Part C class with a life on {self.applies_from:%d %b %Y}: say the life."]})
            self.life_months = statutory
        if statutory is not None and self.life_months != statutory and not self.justification.strip():
            raise ValidationError({"justification": [
                f"Part C gives {self.category} ({statutory_class(self.category)}) {statutory} months from "
                f"{self.applies_from:%d %b %Y}; "
                f"a life of {self.life_months} months is used only with the justification Schedule II asks the "
                "notes to disclose."]})
        if self.pk:
            before = CategoryLife.objects.select_related("category").get(pk=self.pk)
            if (before.category_id, before.applies_from, before.life_months) != (
                    self.category_id, self.applies_from, self.life_months):
                # Both categories: moved off one, its assets lose a life they were charged at; asked of the new one
                # alone, a life charged at was taken from under them (the w3-acct review, finding 5).
                self._refuse_once_charged(min(before.applies_from, self.applies_from), f"{before} is not changed",
                                          categories=[before.category, self.category])
        else:
            self._refuse_once_charged(self.applies_from, f"{self.category} takes no life from "
                                                         f"{self.applies_from:%d %b %Y}")
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        # As stored, not as this object was last changed in memory: what the charges read.
        stored = CategoryLife.objects.select_related("category").get(pk=self.pk)
        stored._refuse_once_charged(stored.applies_from, f"{stored} is not removed")
        return super().delete(*args, **kwargs)


class ShiftWorking(AuditModel):
    """
    Days a machine worked double or triple shift, from the shift record: every day from `from_date` to
    `to_date`, both counted. A span may cross a month end; each month's extra depreciation takes its own
    days. Entered on the machine, it counts for each of its components too. Entered before the months it
    covers are charged; once charged it is a fact, kept as charged.
    """

    asset = models.ForeignKey("assets.FixedAsset", on_delete=models.PROTECT, related_name="shift_workings")
    from_date = models.DateField()
    to_date = models.DateField()
    shifts = models.PositiveSmallIntegerField(choices=((2, "Double shift"), (3, "Triple shift")))
    note = models.CharField(max_length=255, blank=True, help_text="The shift record it is from.")

    class Meta:
        ordering = ["asset", "from_date", "pk"]
        constraints = [
            models.CheckConstraint(check=Q(shifts__in=(2, 3)), name="shift_working_double_or_triple"),
            models.CheckConstraint(check=Q(to_date__gte=models.F("from_date")), name="shift_working_in_order"),
        ]

    def __str__(self):
        return f"{self.asset} {self.get_shifts_display().lower()} {self.from_date} to {self.to_date}"

    def days(self):
        return (to_date(self.to_date) - to_date(self.from_date)).days + 1

    @staticmethod
    def _hold(machine):
        """
        The machine and the parts whose charges its record still moves, held (in key order), the machine read again
        as held. Everything the record's save or delete asks of them is asked after this: the overlap asked before
        it let two clerks keying the same days at once both through, and the extra shift was charged twice (the
        w3-acct review's race on PostgreSQL).

        A part disposed of (scrapped, or replaced by a new one) is not among them: it was charged to the day before
        at the record as it then stood, and that stands, as every charged month does. Counted, its part month held
        up the machine's own month, which was not charged, so a month-end record of a machine whose part was
        replaced mid-month could never be keyed for the days before the replacement.
        """
        from .models import AssetStatus

        parts = list(machine.components.exclude(status=AssetStatus.DISPOSED).order_by("pk"))
        lock_rows(machine, *parts, refresh=False)
        machine.refresh_from_db()
        return [machine, *parts]

    @staticmethod
    def _refuse_on_charged_or_closed(machine_and_parts, first, last, doing):
        """Refuse `doing` for days first..last where a month of the machine or a part it holds is charged or closed."""
        charged = last_charged(machine_and_parts, first)
        if charged is not None:
            raise ValidationError(
                f"{doing}: {charged.asset} is charged through {charged.period_end:%d %b %Y}, and the extra "
                "shift for those days would be charged on nothing. The shift record comes before the month's "
                "depreciation run; once charged, what was charged stands.")
        cursor = first
        while cursor <= last:
            period = AccountingPeriod.blocking(month_end(cursor))
            if period is not None:
                raise ValidationError(f"{doing}: {cursor:%B %Y} falls in {period}, which is closed.")
            cursor = next_month(cursor)

    @transaction.atomic
    def save(self, *args, **kwargs):
        from apps.core.models import day_that_has_come

        from .models import AssetStatus

        self.from_date, self.to_date = to_date(self.from_date), to_date(self.to_date)
        asset = self.asset
        if asset.parent_id:
            raise ValidationError({"asset": [
                f"{asset} is a component of {asset.parent}: the shift record is the machine's, entered on "
                f"{asset.parent}, and counts for each of its parts."]})
        if self.pk and ShiftWorking.objects.filter(pk=self.pk).exclude(asset_id=self.asset_id).exists():
            raise ValidationError({"asset": ["A shift record stays on its machine: remove it and enter another."]})
        held = self._hold(asset)
        if asset.status != AssetStatus.IN_SERVICE:
            raise ValidationError({"asset": [f"{asset} is not in service; it worked no shifts for the books."]})
        if not earns_extra_shift(asset):
            raise ValidationError({"asset": [
                f"{asset} earns no extra shift depreciation: only an asset depreciated under Schedule II whose "
                "Part C class is not marked NESD does."]})
        if self.to_date < self.from_date:
            raise ValidationError({"to_date": ["A span ends on or after the day it starts."]})
        if self.from_date < to_date(asset.in_service_date):
            raise ValidationError({"from_date": [
                f"{asset} went into service on {to_date(asset.in_service_date):%d %b %Y}."]})
        day_that_has_come(self.to_date, f"{asset}'s shifts are not recorded to")
        overlapping = (ShiftWorking.objects.filter(asset=asset, from_date__lte=self.to_date,
                                                   to_date__gte=self.from_date).exclude(pk=self.pk).first())
        if overlapping is not None:
            raise ValidationError(f"{overlapping} already covers some of these days.")
        first = self.from_date
        if self.pk:
            first = min(first, to_date(ShiftWorking.objects.get(pk=self.pk).from_date))
        self._refuse_on_charged_or_closed(held, first, max(self.to_date, first), f"{asset}'s shift record from "
                                                                                f"{first:%d %b %Y} is not kept")
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        # As stored: the days it covered are what a charge may have read.
        stored = ShiftWorking.objects.select_related("asset").get(pk=self.pk)
        held = self._hold(stored.asset)
        self._refuse_on_charged_or_closed(held, to_date(stored.from_date), to_date(stored.to_date),
                                          f"{self} is not removed")
        return super().delete(*args, **kwargs)


SCHEDULE_II_METHODS = ("schedule_ii_slm", "schedule_ii_wdv")


def is_schedule_ii(asset):
    return asset.stands_on("method") in SCHEDULE_II_METHODS


def life_class_of(asset):
    """
    Its Part C class: its category's while a draft, and kept as it went into service after (none, if its category
    had none then: a class given to the category since is for assets to come).
    """
    from .models import AssetStatus

    if asset.status == AssetStatus.DRAFT:
        return asset.stands_on("life_class") if asset.category_id else None
    return asset.life_class


def earns_extra_shift(asset):
    life_class = life_class_of(asset)
    return is_schedule_ii(asset) and life_class is not None and life_class.extra_shift


@dataclass(frozen=True)
class Charge:
    period_end: datetime.date
    amount: Decimal
    kind: str = NORMAL


class Replay:
    """
    An asset's Schedule II charges month by month, from where this system took it on: posted months as
    posted, the rest worked out by the rule in the module's words. `state` after a run is the span in force
    in the last month replayed: (base, months left, written-down base, rate).
    """

    def __init__(self, asset, since=None):
        self.asset = asset
        self.since = to_date(since or asset.in_service_date)
        self.wdv = asset.stands_on("method") == "schedule_ii_wdv"
        taken = to_date(asset.depreciated_before)
        start = self.since
        if taken and taken >= self.since:
            last_old_month = taken if taken == month_end(taken) else taken.replace(day=1) - DAY
            start = max(self.since, last_old_month + DAY)
        self.start = start
        self.opening = (asset.opening_depreciation or Decimal("0")) if taken else Decimal("0")
        self.lives = None
        if asset.parent_id is None and is_schedule_ii(asset):
            self.lives = list(asset.category.lives.order_by("applies_from").values_list("applies_from", "life_months"))
        self.spans = []
        if earns_extra_shift(asset):
            machine = asset.parent if asset.parent_id else asset
            self.spans = list(machine.shift_workings.values_list("from_date", "to_date", "shifts"))
        self.posted = {}
        if asset.pk:
            for entry in asset.depreciation_entries.filter(reversal__isnull=True, period_end__gte=start):
                key = (to_date(entry.period_end), entry.kind)
                self.posted[key] = self.posted.get(key, Decimal("0")) + entry.amount
        self.state = None

    def life_on(self, day):
        """The life in force on `day`, in months: the category's dated life, or the asset's own."""
        if self.lives:
            found = [months for applies_from, months in self.lives if applies_from <= day]
            if found:
                return found[-1]
        return self.asset.life_months

    def _extra_weight(self, first, last):
        weight = Fraction(0)
        for start, end, shifts in self.spans:
            days = (min(last, end) - max(first, start)).days + 1
            if days > 0:
                weight += SHIFT_FACTORS[shifts] * days
        return weight

    def run(self, through, until=None):
        """
        [Charge] for every month from the start through `through` (a month end): normal and extra shift, each
        with its month end; the month of `until` (the day before a sale) ends there and its charges carry it.
        """
        asset = self.asset
        cost, residual = asset.cost, asset.salvage_value or Decimal("0")
        remaining = cost - residual - self.opening
        charges, cursor, life, span = [], self.start, None, None
        last_month = month_end(until) if until else through
        while cursor <= last_month and remaining > 0:
            first = cursor
            last = month_end(cursor)
            if until and last >= until:
                last = until
            days_in_month = calendar.monthrange(first.year, first.month)[1]
            if last < first:
                cursor = next_month(cursor)
                continue
            month_life = self.life_on(first.replace(day=1))
            if life is None or month_life != life:
                life = month_life
                left = Fraction(life) - months_served(self.since, first)
                span = {"start": first, "base": remaining, "left": left, "end": add_months(self.since, life) - DAY,
                        "served": Fraction(0), "year_base": None, "year_served": Fraction(0), "rate": None}
                if self.wdv:
                    # The asset's rate by its life as it went into service; after a change of life, the rate that
                    # takes what is left to the residual over the months left.
                    span["rate"] = (wdv_rate(residual, cost, life) if first == self.start
                                    else wdv_rate(residual, residual + remaining, left))
            part = Fraction((last - first).days + 1, days_in_month)
            reaches_end = last >= span["end"] or span["left"] <= 0
            weight = self._extra_weight(first, last)
            if self.wdv:
                if span["year_base"] is None or (first.month == 4 and first.day == 1):
                    span["year_base"], span["year_served"] = residual + remaining, Fraction(0)
                yearly = Fraction(span["year_base"]) * Fraction(span["rate"])
                before = _money(yearly * span["year_served"] / 12)
                span["year_served"] += part
                normal = remaining if reaches_end else _money(yearly * span["year_served"] / 12) - before
                extra = _money(yearly * weight / (12 * days_in_month)) if weight else Decimal("0")
            else:
                base, left = Fraction(span["base"]), span["left"]
                before = _money(base * span["served"] / left) if left > 0 else Decimal("0")
                span["served"] += part
                normal = remaining if reaches_end else _money(base * span["served"] / left) - before
                extra = _money(base * weight / (days_in_month * left)) if weight and left > 0 else Decimal("0")
            normal = max(min(normal, remaining), Decimal("0"))
            extra = max(min(extra, remaining - normal), Decimal("0"))
            # A month charged counts at what was charged.
            if (last, NORMAL) in self.posted:
                normal = self.posted[(last, NORMAL)]
                extra = self.posted.get((last, EXTRA_SHIFT), Decimal("0"))
            remaining -= normal + extra
            charges.append(Charge(last, normal, NORMAL))
            if extra:
                charges.append(Charge(last, extra, EXTRA_SHIFT))
            self.state = span
            cursor = next_month(cursor)
        return charges


def charges(asset, months, since=None, until=None):
    """
    The Schedule II charges for `months` (month ends, ascending) not yet charged, by the rule in the module's
    words; with `until`, the month of `until` is charged to that day and its charges carry it.
    """
    months = [to_date(month) for month in months]
    if not months:
        return []
    wanted = set(months)
    if until:
        wanted.add(to_date(until))
    replay = Replay(asset, since=since)
    return [charge for charge in replay.run(max(months), until=to_date(until) if until else None)
            if (charge.period_end in wanted or (until and charge.period_end == to_date(until)))
            and (charge.period_end, NORMAL) not in replay.posted and charge.amount > 0]


def monthly_charge(asset, day=None):
    """A full month's normal charge under the span in force on `day` (today): what the register shows."""
    from .models import AssetStatus

    day = to_date(day) or timezone.localdate()
    cost, residual = asset.cost, asset.salvage_value or Decimal("0")
    wdv = asset.stands_on("method") == "schedule_ii_wdv"
    if asset.status != AssetStatus.IN_SERVICE or not asset.in_service_date:
        life = asset.life_months
        if asset.parent_id is None and asset.category_id:
            life = asset.category.life_on(day) or life
        if not life:
            return Decimal("0")
        return _money(Fraction(cost) * Fraction(wdv_rate(residual, cost, life)) / 12) if wdv \
            else _money(Fraction(cost - residual) / life)
    replay = Replay(asset)
    replay.run(max(month_end(day), month_end(replay.start)))
    span = replay.state
    if span is None or asset.remaining_to_depreciate() <= 0:
        return Decimal("0")
    if wdv:
        return _money(Fraction(span["year_base"]) * Fraction(span["rate"]) / 12)
    return _money(Fraction(span["base"]) / span["left"]) if span["left"] > 0 else Decimal("0")
