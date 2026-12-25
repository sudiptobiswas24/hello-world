"""
Compensatory time off (L35): earned by working a weekly off or a holiday, or by taking overtime hours as time off
instead of pay, and spent as leave under a policy of the comp-off kind.

- A holiday worked: the register shows the person present (a whole day) or half a day on a day their pattern or the
  holiday list gives off: one day, or half (the Factories Act s.52, the OSH Code s.26: a substituted holiday).
- Overtime as time off: hours of a day's overtime, at the person's hours a day: four hours of an eight-hour day are
  half a day. Those hours are not paid as overtime as well (attendance.paid_overtime), so a day already paid by a
  posted run is refused.
- Spent: a request under a comp-off policy is leave like any other, asked against the grants, not the calendar
  year: each request (in date order) draws on standing grants earned before its first day whose last day it is
  not past, the earliest-lapsing first (short_of_grants). A day worked on 27 December is taken on 5 January; one
  not taken by its last day lapses. The policy's allowance for a year (LeavePolicy.entitlement_for) is what the
  year's grants earned: what a summary shows, not what a request is asked against.

Each grant must be taken within the month it was earned in or the two following (s.52(1)); the last day is kept on
it and a request after it does not draw on it. Reverse: void, refused while a request taken or booked would be
left without a grant to stand on, or while the run that would have paid its hours is posted. The attendance day it stands on is not changed under it.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.core.models import AuditModel, documents_it_answers_to, month_end, serialised, takes_back, to_date

from .models import Employee, days_said, hold_the_employee

# s.52(1): within the month the holiday was due or the two months immediately following.
TAKEN_WITHIN_MONTHS = 2


class EarnedBy(models.TextChoices):
    HOLIDAY = "holiday", "A holiday or weekly off worked"
    OVERTIME = "overtime", "Overtime taken as time off"


def taken_by(day):
    """The last day of the second month after the one `day` is in."""
    first = day.replace(day=1)
    for _month in range(TAKEN_WITHIN_MONTHS):
        first = (first + datetime.timedelta(days=32)).replace(day=1)
    return month_end(first)


def is_day_off(employee, day):
    from .attendance import works_on
    from .calendars import holidays_between

    return not works_on(employee, day, holidays_between(day, day, employee.holiday_region or ""))


def hours_taken_off(employee, start, end):
    """{day: overtime hours taken as time off} by standing grants, for the days from `start` to `end`."""
    return hours_taken_off_by([employee], start, end).get(employee.pk, {})


def hours_taken_off_by(employees, start, end):
    """{employee id: {day: hours}}, hours_taken_off for each of `employees`, in one query whoever they are."""
    rows = CompOffGrant.objects.filter(employee__in=employees, earned_by=EarnedBy.OVERTIME, voided_at__isnull=True,
                                       worked_on__range=(start, end)).values("employee", "worked_on").annotate(
        hours=Sum("hours"))
    found = {}
    for row in rows:
        found.setdefault(row["employee"], {})[row["worked_on"]] = row["hours"]
    return found


def short_of_grants(employee, adding=None, besides=None):
    """
    The first comp-off request of `employee` (pending or approved, `adding` with them) that the standing grants,
    less `besides`, do not cover, and the days it lacks; else None. Requests are met in date order, each from the
    grants earned before its first day and lapsing on it or after, the earliest-lapsing first: a grant used by an
    earlier request is not there for a later one. One rule for a request asked and for a grant voided.
    """
    from .models import LeaveRequest, LeaveStatus

    grants = CompOffGrant.objects.filter(employee=employee, voided_at__isnull=True)
    if besides is not None:
        grants = grants.exclude(pk=besides.pk)
    left = [[grant.worked_on, grant.take_by, grant.days] for grant in grants.order_by("take_by", "worked_on", "pk")]
    requests = list(LeaveRequest.objects.filter(
        employee=employee, policy__leave_type="comp_off", status__in=(LeaveStatus.PENDING, LeaveStatus.APPROVED)))
    if adding is not None:
        requests = [request for request in requests if request.pk != adding.pk] + [adding]
    for request in sorted(requests, key=lambda request: (request.start_date, request.pk or 0)):
        wanted = request.days() if request.pk and request is not adding else request.compute_days()
        for grant in left:
            if wanted <= 0:
                break
            if grant[0] < request.start_date <= grant[1] and grant[2] > 0:
                drawn = min(grant[2], wanted)
                grant[2] -= drawn
                wanted -= drawn
        if wanted > 0:
            return request, wanted
    return None


def refuse_a_day_under_a_grant(day, status, overtime_hours):
    """For AttendanceDay.save and delete: what a standing grant earned on the day stays (`status` None: deleted)."""
    from .attendance import AttendanceStatus

    grants = list(CompOffGrant.objects.filter(employee_id=day.employee_id, worked_on=day.on, voided_at__isnull=True))
    if not grants:
        return
    if status is None:
        raise ValidationError(f"{grants[0]} was earned on this day. Void it before deleting the day.")
    hours = sum((grant.hours for grant in grants if grant.earned_by == EarnedBy.OVERTIME), Decimal("0"))
    if overtime_hours < hours:
        raise ValidationError({"overtime_hours": f"{hours} of the day's overtime were taken as time off; void that "
                                                 "first."})
    holiday = [grant for grant in grants if grant.earned_by == EarnedBy.HOLIDAY]
    if holiday and status == AttendanceStatus.ABSENT:
        raise ValidationError({"status": f"{holiday[0]} was earned by working this day. Void it first."})
    if holiday and status == AttendanceStatus.HALF_DAY and holiday[0].days > Decimal("0.5"):
        raise ValidationError({"status": f"{holiday[0]} gave a whole day for it. Void it first."})


class CompOffGrant(AuditModel):
    employee = models.ForeignKey(Employee, on_delete=models.PROTECT, related_name="comp_offs")
    worked_on = models.DateField(help_text="The day worked: a day off worked, or the day of the overtime.")
    earned_by = models.CharField(max_length=10, choices=EarnedBy.choices)
    hours = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0"),
                                help_text="Overtime as time off: the hours of the day's overtime taken off instead "
                                          "of paid.")
    days = models.DecimalField(max_digits=4, decimal_places=2, editable=False)
    take_by = models.DateField(editable=False, help_text="Taken by the end of the second month after it was earned.")
    note = models.CharField(max_length=255, blank=True)
    voided_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-worked_on", "-id"]
        permissions = [("void_compoffgrant", "Can void a comp-off grant")]
        constraints = [
            models.CheckConstraint(check=Q(hours__gte=0), name="comp_off_hours_not_negative"),
            models.CheckConstraint(check=Q(days__gt=0), name="comp_off_earns_something"),
        ]

    def __str__(self):
        return f"Comp-off of {days_said(self.days)} for {self.employee}, worked {self.worked_on:%d-%m-%Y}"

    def stands(self):
        return self.voided_at is None

    def locked_before_it(self):
        return documents_it_answers_to(self, "employee")

    @transaction.atomic
    def save(self, *args, **kwargs):
        from .attendance import AttendanceDay, AttendanceStatus, _refuse_if_paid

        if self.pk is not None:
            raise ValidationError(f"{self} is the record of what was earned; void it and grant again.")
        hold_the_employee(*self.locked_before_it())
        employee = Employee.objects.get(pk=self.employee_id)
        self.worked_on = to_date(self.worked_on)
        if self.worked_on is None or self.worked_on > timezone.localdate():
            raise ValidationError({"worked_on": "Comp-off is earned by a day already worked."})
        day = AttendanceDay.objects.filter(employee=employee, on=self.worked_on).first()
        if day is None or day.status == AttendanceStatus.ABSENT:
            raise ValidationError({"worked_on": f"The register shows {employee} did not work on {self.worked_on}."})
        if self.earned_by == EarnedBy.HOLIDAY:
            if not is_day_off(employee, self.worked_on):
                raise ValidationError({"worked_on": f"{self.worked_on} was a working day for {employee}: comp-off is "
                                                    "earned by working a weekly off or a holiday."})
            if CompOffGrant.objects.filter(employee=employee, worked_on=self.worked_on, earned_by=EarnedBy.HOLIDAY,
                                           voided_at__isnull=True).exists():
                raise ValidationError({"worked_on": f"{employee}'s work on {self.worked_on} already earned its day."})
            self.hours = Decimal("0")
            self.days = Decimal("1") if day.status == AttendanceStatus.PRESENT else Decimal("0.5")
        elif self.earned_by == EarnedBy.OVERTIME:
            if not self.hours or self.hours <= 0:
                raise ValidationError({"hours": "Say how many of the day's overtime hours are taken as time off."})
            taken = hours_taken_off(employee, self.worked_on, self.worked_on).get(self.worked_on, Decimal("0"))
            if self.hours > day.overtime_hours - taken:
                raise ValidationError({"hours": (
                    f"{employee} has {day.overtime_hours - taken} hours of overtime on {self.worked_on} not taken "
                    f"off, not {self.hours}.")})
            # The hours would no longer be paid: not once a posted run has paid them.
            _refuse_if_paid(employee, self.worked_on)
            if not employee.hours_a_day or employee.hours_a_day <= 0:
                raise ValidationError(f"{employee} has no hours a day to turn hours into days.")
            self.days = (self.hours / employee.hours_a_day).quantize(Decimal("0.01"))
            if self.days <= 0:
                raise ValidationError({"hours": "Too few hours to earn any time off."})
        else:
            raise ValidationError({"earned_by": "A holiday worked, or overtime taken as time off."})
        self.take_by = taken_by(self.worked_on)
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        hold_the_employee(*self.locked_before_it())
        raise ValidationError(f"{self} is a record of what was earned: void it instead.")

    @serialised("voided_at", held_first=True)
    @takes_back
    def void(self, on_date=None, memo=""):
        """Not earned after all: refused while it has been taken, or while a posted run has left its hours unpaid."""
        from .attendance import _refuse_if_paid

        if self.voided_at is not None:
            raise ValidationError(f"{self} has already been voided.")
        if self.earned_by == EarnedBy.OVERTIME:
            _refuse_if_paid(self.employee, self.worked_on)
        short = short_of_grants(self.employee, besides=self)
        if short is not None:
            request, wanted = short
            raise ValidationError(
                f"{self.employee}'s comp-off from {request.start_date:%d-%m-%Y} would be {days_said(wanted)} short of "
                "the grants that can be taken then without this one. Cancel the leave first.")
        self.voided_at = timezone.now()
        super().save(update_fields=["voided_at", "updated_at"])
        return self
