"""
Prepaid expenses and deferred income: paid or received once, released month by month.

The fire policy is paid in April for the year: 1,20,000 to Prepaid insurance, through the bill or payment that paid
it. A schedule then releases a twelfth of it to Insurance at each month's end, so each month carries its own share.
An AMC billed to a customer for the year is the same thing the other way: received into Deferred income, released to
Service income month by month.

**The plan is fixed as it starts.** `start()` writes every month's release, the amounts worked as total first and
divided last (month k is round(amount * k / months) less round(amount * (k - 1) / months)), so the months add to the
amount to the paisa and no month is a rounded rate multiplied back up. The accounts are kept on the schedule and
frozen with it: a setting read later is not what a posted release did.

**Released on its day, not before.** A release is dated at its month's end and posted once that day has come: by the
morning's `generate_recurring` (`release_due`), or at start for the months already past. A period does not close
while a release dated in it is owed (`releases_owed`).

**Void, the reverse path.** `void()` takes back every release posted, each no earlier than its own month's end (dated
on the first one's, every month comes back to nothing), and makes none of the rest. What was paid stays where the
payment put it, in the holding account, to be released by a schedule drawn again or taken back with the payment.
A release's entry is kept by its release, so the journal refuses to reverse it alone (JournalEntry.recorded_by).
"""

import calendar
import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from apps.core.models import AuditModel, correction_date, lock_rows, serialised, takes_back, to_date

CENTS = Decimal("0.01")
ZERO = Decimal("0")


class PrepaidKind(models.TextChoices):
    PREPAID = "prepaid", "Prepaid expense"
    DEFERRED = "deferred", "Deferred income"


class PrepaidStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    RUNNING = "running", "Running"
    VOIDED = "voided", "Voided"


def month_end(day, months_on=0):
    """The last day of the month `months_on` months after `day`'s."""
    index = day.year * 12 + day.month - 1 + months_on
    year, month = divmod(index, 12)
    return datetime.date(year, month + 1, calendar.monthrange(year, month + 1)[1])


def shares(amount, months):
    """Each month's share of `amount`, total first and divided last: they add to `amount` exactly."""
    worked = [(amount * k / months).quantize(CENTS, rounding=ROUND_HALF_UP) for k in range(months + 1)]
    return [worked[k] - worked[k - 1] for k in range(1, months + 1)]


class PrepaidSchedule(AuditModel):
    TERMS = ("kind", "held_in", "release_account", "amount", "first_month", "months", "cost_centre")

    code = models.CharField(max_length=32, unique=True)
    description = models.CharField(max_length=255, help_text="What was paid or received: written on every release.")
    kind = models.CharField(max_length=16, choices=PrepaidKind.choices, default=PrepaidKind.PREPAID)
    held_in = models.ForeignKey(
        "accounting.Account", on_delete=models.PROTECT, related_name="+",
        help_text="Where it waits: a prepaid asset, or deferred income (a liability).")
    release_account = models.ForeignKey(
        "accounting.Account", on_delete=models.PROTECT, related_name="+",
        help_text="Where each month's share goes: an expense, or income.")
    cost_centre = models.ForeignKey("accounting.CostCentre", null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+")
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    first_month = models.DateField(help_text="Any day of the first month released; each release is a month's end.")
    months = models.PositiveSmallIntegerField(help_text="How many months it covers: 12 for a year's policy.")
    status = models.CharField(max_length=16, choices=PrepaidStatus.choices, default=PrepaidStatus.DRAFT,
                              editable=False)
    started_at = models.DateTimeField(null=True, blank=True, editable=False)
    voided_on = models.DateField(null=True, blank=True, editable=False)
    void_memo = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ["-first_month", "code"]
        constraints = [
            models.CheckConstraint(condition=models.Q(amount__gt=0), name="prepaid_amount_positive"),
            models.CheckConstraint(condition=models.Q(months__gte=1) & models.Q(months__lte=240),
                                   name="prepaid_months_in_range"),
        ]

    def __str__(self):
        return f"{self.code} - {self.description}"

    def save(self, *args, **kwargs):
        if self.pk:
            before = PrepaidSchedule.objects.filter(pk=self.pk).values("status", *[
                f"{name}_id" if name in ("held_in", "release_account", "cost_centre") else name
                for name in self.TERMS]).first()
            if before and before["status"] != PrepaidStatus.DRAFT:
                changed = [name for name in self.TERMS
                           if before[f"{name}_id" if name in ("held_in", "release_account", "cost_centre") else name]
                           != getattr(self, f"{name}_id" if name in ("held_in", "release_account", "cost_centre")
                                      else name)]
                if changed:
                    raise ValidationError(
                        f"{self.code} is {before['status']}; its {', '.join(changed)} are fixed. Void it and "
                        "draw a new schedule.")
        self._check_terms()
        super().save(*args, **kwargs)

    def _check_terms(self):
        from .models import AccountType

        if self.amount is not None and Decimal(self.amount) <= 0:
            raise ValidationError({"amount": ["The amount is more than nothing."]})
        if self.months is not None and not 1 <= int(self.months) <= 240:
            raise ValidationError({"months": ["From 1 to 240 months."]})
        if self.amount is not None and self.months and Decimal(self.amount) < CENTS * int(self.months):
            raise ValidationError({"amount": [f"Too little to release a paisa a month over {self.months} months."]})
        if not (self.held_in_id and self.release_account_id):
            return
        held, released = self.held_in, self.release_account
        if self.kind == PrepaidKind.PREPAID:
            wanted_held, wanted_released = AccountType.ASSET, AccountType.EXPENSE
        else:
            wanted_held, wanted_released = AccountType.LIABILITY, AccountType.INCOME
        if held.account_type != wanted_held or held.holds_money:
            raise ValidationError({"held_in": [
                f"{held} is not where a {self.get_kind_display().lower()} waits: that is "
                f"{'an asset' if wanted_held == AccountType.ASSET else 'a liability'} that is not a bank or cash."]})
        if released.account_type != wanted_released:
            raise ValidationError({"release_account": [
                f"{released} is not {'an expense' if wanted_released == AccountType.EXPENSE else 'income'}; "
                f"a {self.get_kind_display().lower()} is released to one."]})

    @serialised("status")
    def delete(self, *args, **kwargs):
        if self.status != PrepaidStatus.DRAFT:
            raise ValidationError(f"{self.code} is {self.status}: what it posted stands. Void it instead.")
        return super().delete(*args, **kwargs)

    def plan(self):
        """[(month's end, share)] as the schedule stands."""
        first = to_date(self.first_month)
        return [(month_end(first, k), share) for k, share in enumerate(shares(Decimal(self.amount), self.months))]

    @serialised("status")
    def start(self):
        """Write the plan and post every release whose day has come. Returns the releases posted."""
        if self.status != PrepaidStatus.DRAFT:
            raise ValidationError(f"{self.code} is already {self.status}.")
        self._check_terms()
        for day, share in self.plan():
            PrepaidRelease.objects.create(schedule=self, month_end=day, amount=share)
        self.status = PrepaidStatus.RUNNING
        self.started_at = timezone.now()
        super().save(update_fields=["status", "started_at", "updated_at"])
        return self._release_through(timezone.localdate())

    def _release_through(self, as_of):
        posted = []
        for release in self.releases.filter(entry__isnull=True, month_end__lte=as_of).order_by("month_end"):
            release.post()
            posted.append(release)
        return posted

    @serialised("status")
    @takes_back
    def void(self, on_date=None, memo=""):
        """
        Take back every release posted, each dated `on_date` (from the first release's day to today; blank is
        today) or its own month's end if later; none of the rest is made. Returns the reversals.
        """
        if self.status != PrepaidStatus.RUNNING:
            raise ValidationError(f"{self.code} is {self.status}; only a running schedule is voided.")
        posted = list(self.releases.filter(entry__isnull=False, voided_entry__isnull=True).order_by("month_end"))
        first = posted[0].month_end if posted else to_date(self.first_month)
        day = correction_date(on_date, first, f"{self.code} is not voided on", "its first release is dated")
        said = memo or f"Void of {self.code}"
        reversals = []
        for release in posted:
            lock_rows(release)
            reversal = release.entry.create_reversal(
                entry_date=correction_date(max(day, release.month_end), release.month_end,
                                           f"{self.code}'s release is not voided on", "it is dated"),
                memo=f"{said}: release of {release.month_end:%b %Y}")
            release.voided_entry = reversal
            release.save(update_fields=["voided_entry", "updated_at"])
            reversals.append(reversal)
        self.status = PrepaidStatus.VOIDED
        self.voided_on = day
        self.void_memo = memo[:255]
        super().save(update_fields=["status", "voided_on", "void_memo", "updated_at"])
        return reversals

    def released(self):
        """What has been released and stands: derived from the releases, never stored."""
        return sum((release.amount for release in self.releases.all()
                    if release.entry_id and not release.voided_entry_id), ZERO).quantize(CENTS)


class PrepaidRelease(AuditModel):
    """One month's share of a schedule: planned as it starts, posted on its month's end."""

    schedule = models.ForeignKey(PrepaidSchedule, on_delete=models.CASCADE, related_name="releases",
                                 editable=False)
    month_end = models.DateField(editable=False)
    amount = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    entry = models.OneToOneField("accounting.JournalEntry", null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="prepaid_release", editable=False)
    voided_entry = models.OneToOneField("accounting.JournalEntry", null=True, blank=True, on_delete=models.PROTECT,
                                        related_name="voids_prepaid_release", editable=False)

    class Meta:
        ordering = ["schedule", "month_end"]
        constraints = [models.UniqueConstraint(fields=["schedule", "month_end"], name="one_release_a_month"),
                       models.CheckConstraint(condition=models.Q(amount__gt=0), name="prepaid_release_positive")]

    def __str__(self):
        return f"{self.schedule.code} {self.month_end:%b %Y}"

    def save(self, *args, **kwargs):
        if self.pk and not kwargs.get("update_fields"):
            raise ValidationError("A release is written by its schedule; void the schedule to change it.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.entry_id:
            raise ValidationError(f"{self} is posted; void its schedule instead.")
        return super().delete(*args, **kwargs)

    @serialised("entry")
    def post(self):
        """Post this month's share, once: its row is held and `entry` read again first."""
        from .models import JournalEntry, JournalLine

        if self.entry_id:
            return self.entry
        if self.month_end > timezone.localdate():
            raise ValidationError(f"{self} is released on {self.month_end}: that day has not come.")
        schedule = self.schedule
        entry = JournalEntry.objects.create(
            date=self.month_end, reference=schedule.code,
            memo=f"{schedule.description}: {self.month_end:%b %Y} of {schedule.months} month(s)")
        if schedule.kind == PrepaidKind.PREPAID:
            debit, credit = schedule.release_account, schedule.held_in
        else:
            debit, credit = schedule.held_in, schedule.release_account
        JournalLine.objects.create(entry=entry, account=debit, debit=self.amount, description=schedule.description,
                                   cost_centre=schedule.cost_centre if debit == schedule.release_account else None)
        JournalLine.objects.create(entry=entry, account=credit, credit=self.amount,
                                   description=schedule.description,
                                   cost_centre=schedule.cost_centre if credit == schedule.release_account else None)
        entry.post()
        self.entry = entry
        self.save(update_fields=["entry", "updated_at"])
        return entry


def release_due(as_of=None):
    """
    (posted, refused): every running schedule's releases whose day has come by `as_of`, and [(code, why)] for
    each schedule refused (its month closed, an account switched off). One refusal does not stop the rest.
    """
    as_of = to_date(as_of) or timezone.localdate()
    posted, refused = [], []
    due = PrepaidSchedule.objects.filter(
        status=PrepaidStatus.RUNNING, releases__entry__isnull=True, releases__month_end__lte=as_of,
    ).distinct().order_by("code")
    for schedule in due:
        try:
            with transaction.atomic():
                lock_rows(schedule)
                if schedule.status == PrepaidStatus.RUNNING:
                    posted += schedule._release_through(as_of)
        except ValidationError as why:
            refused.append((schedule.code, " ".join(why.messages)))
    return posted, refused


def releases_owed(period):
    """Close check: releases of running schedules dated in `period` and not posted."""
    owed = list(PrepaidRelease.objects.filter(
        schedule__status=PrepaidStatus.RUNNING, entry__isnull=True,
        month_end__gte=period.start_date, month_end__lte=period.end_date,
    ).select_related("schedule").order_by("month_end", "schedule__code"))
    if not owed:
        return []
    named = ", ".join(f"{release.schedule.code} for {release.month_end:%b %Y}" for release in owed[:10])
    return [f"{len(owed)} prepaid or deferred release(s) are dated in it and not posted: {named}. The morning's "
            "generate_recurring posts them on their day; run it, or void the schedule."]
