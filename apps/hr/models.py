"""
People, and the days they are not at work.

The first version of this module modelled employees and leave requests
and enforced almost none of what it said it enforced: every rule lived
in `clean()`, Django never calls `full_clean()` on save, and every test
called it by hand. A probe that created records the way code does found
thirteen holes out of thirteen checks — a leaver booking next summer's
holiday, an employee managing themselves, two approved requests for the
same week, and an approval with no way back.

So the rules live in `save()` here. `clean()` still holds them too, for
forms and the admin, but nothing depends on it being called.
"""

import datetime
import hashlib
import hmac
import secrets
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.sealed import SealedCharField
from apps.core.models import (
    require_role,
    numbering_first,
    Extensible, AuditModel, correction_date, Party, PartyRole, documents_it_answers_to, lock_rows, serialised, to_date,
)

from .calendars import (  # noqa: F401
    DEFAULT_WORKING_DAYS,
    PublicHoliday,
    completed_months,
    parse_working_days,
    working_days,
)


class EmploymentStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    ON_LEAVE = "on_leave", "On Leave"
    TERMINATED = "terminated", "Terminated"


class Department(AuditModel):
    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=255)
    manager = models.ForeignKey(
        "Employee", null=True, blank=True, on_delete=models.SET_NULL,
        related_name="managed_departments",
    )
    cost_centre = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
        help_text="Where this department's payroll is charged. Falls back to the "
                  "company default when blank.",
    )
    centre = models.ForeignKey(
        "accounting.CostCentre", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="The cost centre this department's wages are read under in the analytic view "
                  "(accounting/analytic.py); stamped on the payroll's ledger lines when a run posts.",
    )

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} - {self.name}"


def pin_digest(pin):
    return hmac.new(
        settings.SECRET_KEY.encode(), f"station-pin:{pin}".encode(), hashlib.sha256
    ).hexdigest()


class Employee(Extensible, AuditModel):
    """
    An Employee is always backed by a core.Party with the EMPLOYEE role —
    HR doesn't invent its own idea of "a person" any more than Sales
    invents its own idea of "a customer".
    """

    party = models.OneToOneField(Party, on_delete=models.PROTECT, related_name="employee_profile")
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="employee",
        help_text="The login this person signs in with. Decisions they take in the "
                  "office application (approving a colleague's leave) are taken as "
                  "this employee, and they read their own requests and their reports'.",
    )
    employee_number = models.CharField(max_length=32, unique=True)
    department = models.ForeignKey(
        Department, null=True, blank=True, on_delete=models.SET_NULL, related_name="employees"
    )
    manager = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.SET_NULL, related_name="direct_reports"
    )
    job_title = models.CharField(max_length=255, blank=True)
    hire_date = models.DateField()
    termination_date = models.DateField(null=True, blank=True)
    employment_status = models.CharField(
        max_length=16, choices=EmploymentStatus.choices, default=EmploymentStatus.ACTIVE
    )
    working_days = models.CharField(
        max_length=7, default=DEFAULT_WORKING_DAYS,
        help_text="ISO weekday numbers this person works: 1 is Monday, 7 is Sunday. "
                  "A four-day week is '1234'. Leave is counted against this, so a "
                  "part-timer is not charged for days they were never going to work.",
    )
    holiday_region = models.CharField(
        max_length=32, blank=True,
        help_text="Which public holidays apply. Blank means the company-wide set only.",
    )
    paid_by_attendance = models.BooleanField(
        default=False,
        help_text="A day-rated worker: paid for the days the attendance register shows and no "
                  "other, so a pay run waits until every working day of theirs is marked.",
    )
    pin_digest = models.CharField(
        max_length=64, null=True, blank=True, unique=True, editable=False,
        help_text="A keyed digest of the person's shop-floor PIN, never the PIN. "
                  "Unique, because a station knows who you are from the PIN alone.",
    )
    # Sealed in the database, as the pay details are (apps.core.sealed, O686).
    uan = SealedCharField(
        max_length=12, blank=True,
        help_text="The provident fund's Universal Account Number, twelve digits: what the "
                  "monthly ECR file names the person by.",
    )
    esi_number = SealedCharField(
        max_length=17, blank=True,
        help_text="The ESI insurance number (IP number), ten digits: what the monthly "
                  "contribution file names the person by.",
    )
    gender = models.CharField(
        max_length=8, blank=True, choices=[("female", "Female"), ("male", "Male"), ("other", "Other")],
        help_text="Read where the law treats people differently: Maharashtra's professional tax exempts a "
                  "woman's salary up to 25,000, a man's up to 7,500 (O461).")
    work_state = models.CharField(
        max_length=32, blank=True,
        help_text="The state they work in, whose professional tax and welfare fund schedules apply. Blank "
                  "serves when the schedules name one state only.",
    )
    hours_a_day = models.DecimalField(
        max_digits=4, decimal_places=2, default=Decimal("8"),
        help_text="The hours of their working day: a day's ordinary rate of wages over these is the hour's "
                  "overtime is paid on.",
    )

    class Meta:
        ordering = ["employee_number"]

    def __str__(self):
        return f"{self.employee_number} - {self.party.name}"

    def reports(self):
        """
        The pks of everyone this person manages: direct reports, theirs in
        turn, and everyone in a department they manage, however deep. A
        reporting line drawn in a circle stops where it began.
        """
        found, frontier = set(), {self.pk}
        while frontier:
            below = set(Employee.objects.filter(
                Q(manager_id__in=frontier) | Q(department__manager_id__in=frontier)
            ).values_list("pk", flat=True)) - found - {self.pk}
            found |= below
            frontier = below
        return found

    # -- the shop-floor PIN ------------------------------------------------

    @serialised("pin_digest", "employment_status", "termination_date")
    def issue_pin(self, by=None):
        """
        Give this person a new six-digit PIN and return it, once.

        Re-issuing replaces the old one: the old PIN signs nobody in, and a
        station session it opened ends on its next request, as a revoke's
        does. Refused for somebody who has left: by_pin would refuse them
        anyway, so the PIN would be a credential nobody can use.

        Issued rather than chosen. A PIN is the whole of a station
        login, so no two people may share one — and a person choosing
        theirs would learn, from the refusal, somebody else's.

        Kept as a keyed digest (HMAC with the site's secret), not a slow
        password hash: a station finds the person from the PIN alone,
        which a salted hash cannot do without trying every employee.
        That makes the digest only as private as SECRET_KEY; the station
        lockout, not the digest, is what stops guessing.
        """
        if self.employment_status == EmploymentStatus.TERMINATED or (
                self.termination_date is not None and self.termination_date < timezone.localdate()):
            raise ValidationError(f"{self.party.name} has left: a station PIN is for somebody who works here.")
        fields = ["pin_digest", "updated_at"]
        if by is not None:
            self.updated_by = by
            fields.append("updated_by")
        for _ in range(50):
            pin = f"{secrets.randbelow(10**6):06d}"
            digest = pin_digest(pin)
            if len(set(pin)) > 1 and not Employee.objects.filter(pin_digest=digest).exists():
                self.pin_digest = digest
                super().save(update_fields=fields)
                return pin
        raise ValidationError("Could not find a free PIN; ask again.")

    @serialised("pin_digest")
    def revoke_pin(self, by=None):
        """
        Take this person's PIN away; the next station sign-in with it is
        refused (by_pin finds nobody). A station session it opened ends on
        its next request: the station asks the PIN's digest again each
        time (StationViewSet._operator). A new PIN is issue_pin().

        Refused when there is none to take, so a second click says so
        rather than reporting a revocation that did nothing.
        """
        if not self.pin_digest:
            raise ValidationError(f"{self.party.name} holds no station PIN.")
        self.pin_digest = None
        fields = ["pin_digest", "updated_at"]
        if by is not None:
            self.updated_by = by
            fields.append("updated_by")
        super().save(update_fields=fields)

    @classmethod
    def by_pin(cls, pin, on_date=None):
        """The person this PIN belongs to, if they work here on `on_date`."""
        pin = str(pin or "").strip()
        person = cls.objects.select_related("party").filter(
            pin_digest=pin_digest(pin)
        ).first()
        if person is None or person.employment_status != EmploymentStatus.ACTIVE:
            return None
        if not person.is_employed_on(on_date or timezone.localdate()):
            return None
        return person

    def is_working_on(self, on_date):
        """Active, and employed on that day: who may sign or approve for the plant."""
        return self.employment_status == EmploymentStatus.ACTIVE and self.is_employed_on(on_date)

    def is_employed_on(self, on_date):
        on_date = to_date(on_date)
        if on_date < self.hire_date:
            return False
        return self.termination_date is None or on_date <= self.termination_date

    def _check_statutory_ids(self):
        if self.uan and not (self.uan.isdigit() and len(self.uan) == 12):
            raise ValidationError({"uan": ["A UAN is twelve digits."]})
        if self.esi_number and not (self.esi_number.isdigit() and len(self.esi_number) in (10, 17)):
            raise ValidationError({"esi_number": ["An ESI number is ten digits (seventeen with its sub-code)."]})

    def clean(self):
        self._check_statutory_ids()
        # Django lets an ISO string be assigned to a DateField and does not
        # coerce it until a refresh, so every comparison below would be a
        # string against a date. Normalising here rather than at each use
        # keeps the next reader from having to know that.
        self.hire_date = to_date(self.hire_date)
        self.termination_date = to_date(self.termination_date)
        require_role(self.party, PartyRole.EMPLOYEE)
        if self.manager_id and self.manager_id == self.pk:
            raise ValidationError("An employee cannot be their own manager.")
        hours = Decimal(str(self.hours_a_day)) if self.hours_a_day is not None else None
        if hours is None or not Decimal("0") < hours <= Decimal("24"):
            # Review RP7: overtime's hourly rate is a day's over these; 0 stopped every run holding overtime
            # for the person with a bare DivisionByZero, and 0.01 would pay overtime 800 times over.
            raise ValidationError({"hours_a_day": [
                f"A working day of {self.hours_a_day} hours? It is more than none and at most 24."]})
        if self.termination_date and self.employment_status != EmploymentStatus.TERMINATED:
            raise ValidationError(
                "employment_status must be 'terminated' when a termination_date is set."
            )
        if self.employment_status == EmploymentStatus.TERMINATED and not self.termination_date:
            # O302: the other direction. Every run, register and approval asks the leaving date, so a status
            # with no date kept the person employed and paid while the station stopped their PIN.
            raise ValidationError({"termination_date": [
                "Terminated on which day? Set the leaving date (terminate), and the status goes with it."]})
        if self.termination_date and self.termination_date < self.hire_date:
            raise ValidationError("A termination date cannot precede the hire date.")
        parse_working_days(self.working_days)
        self._check_no_management_cycle()

    def _check_no_management_cycle(self):
        """
        A reports to B reports to A is not a hierarchy, and every walk up
        it — an approval chain, an org chart, a payroll authorisation —
        runs forever. The self-reference check caught only the shortest
        case of it.
        """
        seen = {self.pk} if self.pk else set()
        node = self.manager
        while node is not None:
            if node.pk in seen:
                raise ValidationError(
                    f"{self} would report to itself through {node}; a management line "
                    "cannot loop."
                )
            seen.add(node.pk)
            node = node.manager

    def dangling_after(self, on_date):
        """
        Approved leave and claimed hours that fall after a date.

        Asked before somebody's leaving date is set, because an approved
        holiday in March does not survive a December departure and time
        claimed after the last day was never worked — but both records
        look entirely reasonable on their own, and nothing would have
        said so.
        """
        on_date = to_date(on_date)
        if on_date is None or not self.pk:
            return [], []
        leave = list(
            self.leave_requests.filter(
                status=LeaveStatus.APPROVED, end_date__gt=on_date
            ).order_by("start_date")
        )
        from .timesheets import TimesheetEntry

        hours = list(
            TimesheetEntry.objects.filter(
                timesheet__employee=self, date__gt=on_date
            ).order_by("date")
        )
        return leave, hours

    @serialised("termination_date", "employment_status")
    def terminate(self, on_date, cancel_future=False):
        """
        Set a leaving date, having dealt with what lies beyond it.

        `cancel_future` cancels approved leave that starts after the date
        and removes time claimed after it, and says what it did. Without
        it the save below refuses and names the first thing in the way,
        because cancelling somebody's holiday is a decision rather than a
        side effect of editing a field.
        """
        on_date = to_date(on_date)
        cancelled, removed = [], []
        if cancel_future:
            leave, hours = self.dangling_after(on_date)
            for request in leave:
                if request.start_date <= on_date:
                    # Splitting somebody's holiday across their last day is
                    # a decision too, and not one to make for them.
                    raise ValidationError(
                        f"{request} spans {on_date}. Shorten or cancel it before "
                        "setting a leaving date inside it."
                    )
                # HR's decision, taken with the leaving date, not the person's: the leaving day is the
                # cancel's day, and none of the leave is taken on it, so it is cancelled whole (O32).
                request.cancel(on_date=on_date, as_hr=True, leaving=True)
                cancelled.append(request)
            for entry in hours:
                entry.timesheet.send_back() if entry.timesheet.status != "draft" else None
                entry.delete()
                removed.append(entry)
        self.termination_date = on_date
        self.employment_status = EmploymentStatus.TERMINATED
        self.save()
        return cancelled, removed

    def _check_nothing_dangling(self):
        if self.termination_date is None:
            return
        previous = Employee.objects.filter(pk=self.pk).first() if self.pk else None
        if previous is not None and previous.termination_date == self.termination_date:
            return
        leave, hours = self.dangling_after(self.termination_date)
        if leave:
            raise ValidationError(
                f"{self} has approved leave to {leave[0].end_date}, after the leaving "
                f"date of {self.termination_date}. Cancel it first, or use "
                "terminate(cancel_future=True)."
            )
        if hours:
            raise ValidationError(
                f"{self} has time claimed on {hours[0].date}, after the leaving date "
                f"of {self.termination_date}. Remove it first, or use "
                "terminate(cancel_future=True)."
            )

    def _check_not_paid_on(self):
        """
        A posted pay run paid this person for the days they were employed
        as they stood, and a start or leaving date moved across those days
        restates it: June paid all 22 days, a leaving date of 15 June set
        afterwards left the slip reading 11 days employed, and June's ESI
        file filed 11. Leave, the register, timesheets and rates refuse the
        same under a posted run; the run is voided to change it.
        """
        from .payroll import posted_slip_over

        previous = Employee.objects.filter(pk=self.pk).values("hire_date", "termination_date").first() \
            if self.pk else None
        if previous is None:
            return
        moved = []
        before, after = previous["termination_date"], self.termination_date
        if before != after:
            # Employed or not from the day after the earlier of the two, to
            # the later, or for good when either is open.
            first = min(day for day in (before, after) if day is not None) + datetime.timedelta(days=1)
            moved.append(("leaving date", first, max(before, after) if before and after else None))
        before, after = previous["hire_date"], self.hire_date
        if before != after:
            moved.append(("start date", min(before, after), max(before, after) - datetime.timedelta(days=1)))
        for what, first, last in moved:
            paid = posted_slip_over(self.pk, first, last)
            if paid is not None:
                raise ValidationError(
                    f"{paid.run} is posted and paid {self} for {paid.run.period_start}..{paid.run.period_end} "
                    f"on the days they were employed then; void the run to change their {what}.")
        if moved:
            # The edit path of the gratuity payout's guard: it was worked out on the service as it stood.
            from .gratuity import standing_payout

            standing = standing_payout(self.pk)
            if standing is not None:
                raise ValidationError(f"{standing} was worked out on {self}'s service to {standing.left_on}; "
                                      f"void it to change their {moved[0][0]}.")

    def save(self, *args, **kwargs):
        self._check_statutory_ids()
        # In save() and not only clean(), because Django never calls
        # full_clean() for you and nothing here is created through a form.
        # Every rule this class claimed to enforce was decorative until a
        # probe created records the way the rest of the codebase does.
        self.clean()
        self._check_nothing_dangling()
        before = Employee.objects.filter(pk=self.pk).values_list("termination_date", flat=True).first() \
            if self.pk else None
        if self.pk and before != to_date(self.termination_date):
            # The settlement was worked out on the leaving day (L34): asked first, since it names what to undo first.
            from .settlement import refuse_under_a_settlement

            refuse_under_a_settlement(self.pk, "moving their leaving date")
        self._check_not_paid_on()
        super().save(*args, **kwargs)
        self._switch_login(before)

    def has_left_by(self, day):
        """Gone by `day`: a leaving date before it. The leaving day itself is still worked (is_employed_on)."""
        return self.termination_date is not None and to_date(day) > to_date(self.termination_date)

    def _switch_login(self, left_before):
        """
        A leaver's login is switched off once their leaving date has passed, and on again when the
        leaving date is withdrawn or moved past today (O300). A leaving date still to come leaves it
        on: from the day after it, login_ended (registered in apps.py) refuses the login whatever its
        switch says, at sign-in, on every request and at every approval.
        """
        if not self.user_id:
            return
        today = timezone.localdate()
        gone = self.has_left_by(today)
        was_gone = left_before is not None and to_date(today) > to_date(left_before)
        if gone and not was_gone and self.user.is_active:
            self.user.is_active = False
            self.user.save(update_fields=["is_active"])
            # Kept as a fact, who and when: only a login the leaving switched off is switched on again.
            # Read off the login's state instead, one an administrator had switched off before the
            # leaving date was set came back on when it was withdrawn (review of O300).
            LeaverLoginSwitch.objects.create(user=self.user, employee=self, switched_off_by=self.updated_by)
        elif was_gone and not gone:
            switch = LeaverLoginSwitch.objects.filter(user=self.user, switched_on_at__isnull=True).order_by("-pk").first()
            if switch is not None:
                switch.switched_on_at, switch.switched_on_by = timezone.now(), self.updated_by
                switch.save(update_fields=["switched_on_at", "switched_on_by"])
                if not self.user.is_active:
                    self.user.is_active = True
                    self.user.save(update_fields=["is_active"])


class LeaverLoginSwitch(models.Model):
    """
    The leaving switched this login off: who and when, and, once the leaving date was withdrawn or
    moved past today, who switched it on again and when (O300). Written by Employee.save only; the
    one thing it decides is whether a withdrawn leaving date may switch the login back on.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="leaver_switches",
                             editable=False)
    employee = models.ForeignKey("hr.Employee", on_delete=models.CASCADE, related_name="login_switches",
                                 editable=False)
    switched_off_at = models.DateTimeField(default=timezone.now, editable=False)
    switched_off_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                        related_name="+", editable=False)
    switched_on_at = models.DateTimeField(null=True, blank=True, editable=False)
    switched_on_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                       related_name="+", editable=False)

    class Meta:
        ordering = ["-switched_off_at", "-id"]

    def __str__(self):
        return f"{self.user} switched off for {self.employee} on {self.switched_off_at:%d-%m-%Y}"


def left_by(day, path=""):
    """
    Employee.has_left_by as a query: a leaving date before `day`. `path` reaches the employee from
    another model ("employee__" from a login). The one rule both a login's Ended mark (leaver_login)
    and the Logins list's filter (leavers_logins) are built from (O469).
    """
    return Q(**{f"{path}termination_date__lt": to_date(day)})


def leaver_login(user, day):
    """core.models.login_ended's question for hr: the login of somebody who has left by `day`."""
    person = Employee.objects.filter(left_by(day), user=user).select_related("party").first()
    if person is not None:
        return (f"{person} has left (leaving date {to_date(person.termination_date):%d-%m-%Y}); their login "
                "no longer signs in or decides for the plant.")
    return None


def leavers_logins(day):
    """core.models.logins_ended's query for hr: leaver_login's rule over the logins."""
    return left_by(day, "employee__")


def check_still_working(by, on_date=None):
    """
    Every decision a person takes for the plant (leave, hours, claims) is taken by someone employed
    here on its day (O300). A manager who left on 1 June does not approve a report's leave in
    October. Employed is enough: a manager On Leave, still on the roll, may decide (O332).
    """
    day = to_date(on_date) if on_date is not None else timezone.localdate()
    if by is None:
        return
    if by.has_left_by(day):
        raise ValidationError(f"{by} has left (leaving date {to_date(by.termination_date):%d-%m-%Y}); "
                              "somebody still here decides.")
    if by.employment_status == EmploymentStatus.TERMINATED or not by.is_employed_on(day):
        raise ValidationError(f"{by} is not employed here on {day:%d-%m-%Y}; somebody who is decides.")


class LeavePolicy(AuditModel):
    """
    How much of a given kind of leave a year buys.

    Separate from the request so that changing next year's entitlement is
    a policy change rather than an edit to everybody's history, and so
    that an individual arrangement can override it without either of them
    having to know about the other.
    """

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=255)
    leave_type = models.CharField(max_length=16, choices=[
        ("vacation", "Vacation"), ("sick", "Sick"), ("unpaid", "Unpaid"), ("other", "Other"),
        ("maternity", "Maternity"), ("esi", "ESI benefit"), ("half_pay", "Half pay"), ("comp_off", "Comp-off"),
    ], help_text="Half pay pays half of each day taken; ESI benefit is paid by ESIC, not the plant, so its "
                 "policy pays nothing. Comp-off grants what comp-off grants earned, not annual days.")
    annual_days = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0"),
        help_text="Working days a full year grants.",
    )
    accrues_monthly = models.BooleanField(
        default=False,
        help_text="Earn it a twelfth at a time rather than all of it on day one. "
                  "A joiner in November has not earned a year's holiday.",
    )
    carry_over_limit = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0"),
        help_text="Most days that may be carried into the next year. Anything above "
                  "it lapses.",
    )
    allows_negative = models.BooleanField(
        default=False,
        help_text="Permit booking beyond the balance — for sick leave, which is not "
                  "earned, and for companies that let holiday go overdrawn.",
    )
    is_paid = models.BooleanField(default=True)
    sandwich = models.BooleanField(
        default=False,
        help_text="Weekly offs and holidays between days of leave count as leave: inside one request, and between "
                  "a request and the one before it that ends on the last working day before it (L35).")
    # No requires_approval (O223): it was stored and never read, so a policy said
    # "no approval needed" while every request under it still waited for a manager.
    # Leave here is a manager's decision about a colleague, always (check_approver).
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]
        verbose_name_plural = "leave policies"

    def __str__(self):
        return f"{self.code} - {self.name}"

    def save(self, *args, **kwargs):
        """
        A change of the annual days applies from the next leave year (O359, decided): the class says changing
        it is a policy change rather than an edit to everybody's history, and raising 12 to 15 turned 2026's
        12 into 15 for everybody (O307), then the year it was made in. The figure that stood is kept for the
        years up to this one. Changed again the same year, the year keeps the figure it started with and the
        next takes the latest; changed back, both read the same figure.
        """
        if self.leave_type == "half_pay" and not self.is_paid:
            raise ValidationError({"is_paid": ["Half-pay leave pays half of each day; mark it paid."]})
        if self.sandwich and (not self.is_paid or self.leave_type in ("half_pay", "esi", "unpaid")):
            raise ValidationError({"sandwich": [
                "The sandwich rule is for paid leave: the run pays a weekly off whatever the leave around it."]})
        if self.leave_type == "comp_off" and not self.is_paid:
            raise ValidationError({"is_paid": ["Comp-off is time off already earned; mark it paid."]})
        if self.leave_type == "esi" and self.is_paid:
            raise ValidationError({"is_paid": [
                "ESI benefit is paid by ESIC, not the plant: the policy pays nothing, or the day is paid twice."]})
        with transaction.atomic():
            if self.pk:
                numbering_first()  # a raw row lock, after the company's numbering row (O257)
                before = LeavePolicy.objects.select_for_update(no_key=True).filter(pk=self.pk).values_list(
                    "annual_days", flat=True).first()
                if before is not None and before != self.annual_days:
                    this_year = timezone.localdate().year
                    if not self.years.filter(year__gte=this_year).exists():
                        LeavePolicyYear.objects.create(policy=self, year=this_year, annual_days=before)
            super().save(*args, **kwargs)

    def annual_days_for(self, year):
        """The annual days `year` was granted: the earliest kept figure for it or a later year, else the policy's."""
        kept = self.years.filter(year__gte=year).order_by("year").first()
        return kept.annual_days if kept is not None else self.annual_days

    def entitlement_for(self, employee, year, as_of=None):
        """
        Days this employee has earned under this policy by `as_of`.

        Prorated for a mid-year joiner or leaver, because a full year's
        holiday for somebody who was here for two months of it is a
        number nobody can defend. Monthly accrual prorates again within
        the year, so the balance is what has been earned rather than what
        will eventually be earned.
        """
        if self.leave_type == "comp_off":
            # What the year's standing grants earned (compoff.py, L35), by `as_of` where given.
            from .compoff import CompOffGrant

            grants = CompOffGrant.objects.filter(employee=employee, voided_at__isnull=True, worked_on__year=year)
            if as_of is not None:
                grants = grants.filter(worked_on__lte=to_date(as_of))
            return (grants.aggregate(days=models.Sum("days"))["days"] or Decimal("0")).quantize(Decimal("0.01"))
        override = LeaveEntitlement.objects.filter(
            employee=employee, policy=self, year=year
        ).first()
        # A row with no days of its own is there for a carry (the year-end close makes those): the policy's days.
        annual = override.days if override and override.days is not None else self.annual_days_for(year)
        carried = override.carried_over if override else Decimal("0")

        year_start = datetime.date(year, 1, 1)
        year_end = datetime.date(year, 12, 31)
        start = max(year_start, employee.hire_date)
        end = min(year_end, employee.termination_date or year_end)
        if end < start:
            return Decimal("0")

        earned = annual
        served = (end - start).days + 1
        whole_year = (year_end - year_start).days + 1
        if served < whole_year:
            earned = (annual * Decimal(served) / Decimal(whole_year))

        if self.accrues_monthly:
            # A twelfth at a time, which is what the field says and what a
            # leave policy actually does. Accruing by the day instead
            # would be a different rule wearing the same name, and it puts
            # a fraction of a day on every balance somebody reads.
            as_of = to_date(as_of) or timezone.localdate()
            months = completed_months(start, end)
            if months:
                earned_months = completed_months(start, min(as_of, end))
                earned = earned * Decimal(earned_months) / Decimal(months)

        return (earned + carried).quantize(Decimal("0.01"))


class LeavePolicyYear(AuditModel):
    """
    The annual days a policy granted up to and including `year`, kept when the policy's figure changed (O307).
    Written by LeavePolicy.save, never by hand: what a past year granted is a fact, not a setting.
    """

    policy = models.ForeignKey(LeavePolicy, on_delete=models.CASCADE, related_name="years", editable=False)
    year = models.PositiveIntegerField(editable=False)
    annual_days = models.DecimalField(max_digits=6, decimal_places=2, editable=False)

    class Meta:
        ordering = ["policy", "year"]
        constraints = [models.UniqueConstraint(fields=["policy", "year"], name="one_kept_figure_a_policy_year")]

    def __str__(self):
        return f"{self.policy.code} to {self.year}: {self.annual_days}"


class LeaveEntitlement(AuditModel):
    """
    One person's allowance for one year, where it differs from the policy.

    A row exists only when somebody negotiated something: the policy is
    the answer otherwise. Writing a row per employee per year whether or
    not it differs would make the policy unchangeable in practice, since
    changing it would touch nothing.
    """

    employee = models.ForeignKey(Employee, on_delete=models.CASCADE, related_name="entitlements")
    policy = models.ForeignKey(LeavePolicy, on_delete=models.PROTECT, related_name="entitlements")
    year = models.PositiveIntegerField()
    days = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True,
                               help_text="The year's days where they differ from the policy; blank is the policy's.")
    carried_over = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0"),
        help_text="Brought in from last year, already capped by that year's policy.",
    )
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-year", "employee"]
        constraints = [
            models.UniqueConstraint(
                fields=["employee", "policy", "year"], name="one_entitlement_per_year"
            ),
            models.CheckConstraint(check=Q(days__gte=0), name="entitlement_days_not_negative"),
        ]

    def __str__(self):
        return f"{self.employee} {self.policy.code} {self.year}: {self.days}"

    def save(self, *args, **kwargs):
        """
        The help text said "already capped by that year's policy" and nothing capped it (O307): limit 5,
        10 carried in, and the year had 30 days where 25 is right.

        The cap is asked when the carry is entered, against the limit standing then (O364). A carry recorded
        under a limit since lowered is a fact of that year, kept as it was: lowering 5 to 2 left a row
        carrying 5 that could not have its days edited at all. So the limit is asked of a new row, of a carry
        moved to another person, policy or year (a carry into a different year is a new carry), and of a carry
        raised; a carry corrected downwards is never more than the limit it was entered under allowed. A
        lowered limit caps the next carry entered, next year's included.
        """
        with transaction.atomic():
            kept = None
            if self.pk:
                numbering_first()  # a raw row lock, after the company's numbering row (O257)
                kept = LeaveEntitlement.objects.select_for_update(no_key=True).filter(pk=self.pk).values_list(
                    "employee_id", "policy_id", "year", "carried_over").first()
            same_carry = kept is not None and kept[:3] == (self.employee_id, self.policy_id, self.year)
            if not getattr(self, "_by_close", False):
                self._check_years_open(kept)
            # A leaver's unused leave was encashed on this allowance (L34). The close of the year before the
            # leaving one reads the leaver too; the settlement waits for that close
            # (settlement.refuse_while_the_year_before_is_open), so a close never meets one here.
            from .settlement import refuse_under_a_settlement

            for person in {self.employee_id, *(kept[:1] if kept else ())}:
                refuse_under_a_settlement(person, "a change to their leave allowance")
            limit = self.policy.carry_over_limit
            if (self.carried_over is not None and self.carried_over > limit
                    and not (same_carry and self.carried_over <= kept[3])):
                raise ValidationError({"carried_over": [
                    f"{self.policy.code} carries at most {format(limit.normalize(), 'f')} days into a year; the "
                    "rest lapses. Enter what carries."]})
            super().save(*args, **kwargs)

    def _check_years_open(self, kept):
        """
        A closed year's allowance was read by its close, and the next year's carry is the close's figure
        (O719): changed by hand, reopening would put back a figure nobody entered.
        """
        from .leave_year import refuse_if_closed

        stored = LeaveEntitlement.objects.filter(pk=self.pk).values_list("days", flat=True).first() if kept else None
        if kept is not None and kept[:3] != (self.employee_id, self.policy_id, self.year):
            refuse_if_closed(kept[1], kept[2], "change its allowances")
            refuse_if_closed(kept[1], kept[2] - 1, "change the carry")
        if kept is None or stored != self.days:
            refuse_if_closed(self.policy_id, self.year, "change its allowances")
        carry_before = kept[3] if kept is not None and kept[:3] == (self.employee_id, self.policy_id, self.year) \
            else Decimal("0")
        if carry_before != self.carried_over:
            refuse_if_closed(self.policy_id, self.year - 1, "change the carry")

    @transaction.atomic
    def delete(self, *args, **kwargs):
        from .leave_year import refuse_if_closed
        from .settlement import refuse_under_a_settlement

        # Asked of the close's reverse too, as save() asks it (review of L34): a reopened year took back a carry
        # row a standing settlement had encashed.
        refuse_under_a_settlement(self.employee_id, "a change to their leave allowance")
        if getattr(self, "_by_close", False):  # the close's reverse, taking back the row it made
            return super().delete(*args, **kwargs)
        refuse_if_closed(self.policy_id, self.year, "change its allowances")
        if self.carried_over:
            refuse_if_closed(self.policy_id, self.year - 1, "change the carry")
        return super().delete(*args, **kwargs)


class LeaveStatus(models.TextChoices):
    PENDING = "pending", "Pending"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"
    CANCELLED = "cancelled", "Cancelled"


# Kept as a plain list of choices for the requests that predate policies,
# so a company can run leave without configuring one.
def days_said(days):
    """A count of days in words, as a person writes it: "1 day", "1.5 days"; "1.00 day(s)" read as a form (hr13)."""
    days = Decimal(days)
    figure = format(days.normalize(), "f")
    return f"{figure} day" if days == 1 else f"{figure} days"


class LeaveType(models.TextChoices):
    VACATION = "vacation", "Vacation"
    SICK = "sick", "Sick"
    UNPAID = "unpaid", "Unpaid"
    OTHER = "other", "Other"
    MATERNITY = "maternity", "Maternity"
    ESI = "esi", "ESI benefit"
    HALF_PAY = "half_pay", "Half pay"
    COMP_OFF = "comp_off", "Comp-off"



# What a pay run reads of a person, by model, and the path to the person:
# each holds that person before it changes (hold_the_employee), as
# PayRun.post holds everyone it pays before it works each slip out again
# (O20). audit_invariants (pay_inputs_not_holding_their_employee) asks
# every hr model naming an employee to be one of these or say why not.
PAY_INPUTS = {
    "hr.AttendanceDay": "employee",
    "hr.LeaveRequest": "employee",
    "hr.EmployeeCompensation": "employee",
    "hr.Timesheet": "employee",
    "hr.TimesheetEntry": "timesheet.employee",
    "hr.SalaryAdvance": "employee",
    "hr.EmployeePayDetails": "employee",
    "hr.EmployeeTaxYear": "employee",
    "hr.PayRevision": "employee",
    # Overtime hours taken as time off are not paid as overtime (L35).
    "hr.CompOffGrant": "employee",
}
NOT_PAY_INPUTS = {
    "hr.Appraisal": "a review of the person; no run reads it",
    "hr.ExpenseClaim": "paid by its own payment, not by a run",
    "hr.LeaveEntitlement": "the days a person may take; a run reads the leave taken, not the allowance",
    "hr.Payslip": "the run's own record, written under the run's lock and the person's",
    "hr.Applicant": "not yet an employee; no run pays them",
    "hr.Department": "names its manager; the run reads a department's cost centre as it posts, not a pay figure",
    "hr.Employee": "the person: an edit of the row waits on the lock the run holds on it",
    "hr.LeaverLoginSwitch": "whether the leaving switched a login off; no run reads it",
    "hr.BonusDeclarationLine": "what the year's bonus declaration posted for the person; a run reads the payout "
                               "row it puts on their pay (EmployeeCompensation, which holds the person), not this",
    "hr.GratuityPayout": "paid on leaving by its own payment, after the last run; no run reads it",
    "hr.LeaveYearCloseLine": "what a person's allowance carried and lapsed at a year's end; a run reads leave "
                             "taken, not the allowance (the close holds the people it reads all the same)",
    "hr.FullAndFinalSettlement": "paid on leaving after the final run, which it reads posted; no run reads it",
    "hr.HalfPunch": "what the reader's file said of a day; a run reads the attendance day entered for it",
    "hr.EmployeeDocument": "a paper the plant holds for the person; no run reads it",
    "hr.TrainingRecord": "a course the person attended; no run reads it",
    "hr.Accident": "the Factories Act's report of an injury; no run reads it (time off is the register's)",
}


def hold_the_employee(*employees):
    """
    Shared rule (O20): a change to anything a pay run reads holds the
    person first, in key order.

    PayRun.post holds every employee it pays, then works each slip out
    again; a change that asked "has a posted run paid on this?" without
    that lock went through as the run posted, and the run was posted at a
    figure that no longer stood: leave cancelled as its run posted left the
    day docked, and a rate edited inside a paid period read 14,000 under a
    run that paid 13,500. Call it first, inside the change's transaction,
    and name the person in the record's locked_before_it(), so an edit
    through the API holds them in the same order.
    """
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("hold_the_employee() outside a transaction holds nothing.")
    lock_rows(*employees, refresh=False)

class LeaveRequest(AuditModel):
    employee = models.ForeignKey(Employee, related_name="leave_requests", on_delete=models.CASCADE)
    policy = models.ForeignKey(
        LeavePolicy, null=True, blank=True, on_delete=models.PROTECT, related_name="requests",
        help_text="Which allowance this draws against. Without one the request is "
                  "recorded and counts against nothing.",
    )
    leave_type = models.CharField(max_length=16, choices=LeaveType.choices)
    start_date = models.DateField()
    end_date = models.DateField()
    half_day = models.BooleanField(
        default=False,
        help_text="A single day taken as a half. Only meaningful when the request "
                  "is one day long.",
    )
    status = models.CharField(max_length=16, choices=LeaveStatus.choices, default=LeaveStatus.PENDING)
    reason = models.TextField(blank=True)
    decided_by = models.ForeignKey(
        Employee, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    decided_at = models.DateTimeField(null=True, blank=True)
    sandwiched_with = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="sandwiched_by", editable=False,
        help_text="The request before it whose last day, with the days off between, this one counts from (L35).")
    days_taken = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True, editable=False,
        help_text="Working days this cost, frozen when it was approved. The working "
                  "pattern and the public holiday list both change; what an approved "
                  "holiday cost does not.",
    )

    class Meta:
        ordering = ["-start_date"]
        permissions = [
            ("decide_leaverequest", "Can approve or reject leave requests"),
            ("view_every_leaverequest", "Can read everyone's leave requests, not only their own and their reports'"),
            ("decide_any_leaverequest", "Can decide anyone's leave, as HR"),
        ]
        constraints = [
            models.CheckConstraint(
                check=Q(end_date__gte=models.F("start_date")),
                name="leave_ends_after_it_starts",
            ),
        ]

    def __str__(self):
        return f"{self.employee} {self.leave_type} {self.start_date}..{self.end_date} [{self.status}]"

    def is_open(self):
        """Booked or taken: the states that hold days against a balance."""
        return self.status in (LeaveStatus.PENDING, LeaveStatus.APPROVED)

    def days(self):
        """
        Working days this request covers, for this person's pattern.

        Once approved the frozen figure is returned instead. What a
        holiday cost is a fact recorded when it was granted; recomputing
        it after the working pattern or the holiday calendar changed
        would silently restate last year's balances.
        """
        if self.days_taken is not None:
            return self.days_taken
        return self.compute_days()

    def compute_days(self):
        total = Decimal(working_days(
            self.start_date, self.end_date,
            pattern=self.employee.working_days,
            region=self.employee.holiday_region,
        ))
        if self.half_day and self.start_date == self.end_date and total:
            total = total / 2
        elif total and self.policy_id and self.policy.sandwich:
            total += self._sandwiched_days()
        return total.quantize(Decimal("0.01"))

    def _calendar(self):
        from .calendars import WorkingCalendar

        return WorkingCalendar(pattern=self.employee.working_days, region=self.employee.holiday_region or "")

    def _sandwiched_days(self):
        """
        The sandwich rule (L35): days off between the request's first and last working days, and between it and an
        open request of the same policy ending on the last working day before it (sandwiched_before).
        """
        calendar = self._calendar()
        first = calendar.next_working(self.start_date)
        last = calendar.next_working(self.end_date, forwards=False)
        inside = sum(1 for n in range((last - first).days + 1)
                     if not calendar.is_working(first + datetime.timedelta(days=n))) if last >= first else 0
        before = self.sandwiched_before()
        between = (first - before.end_date).days - 1 if before is not None else 0
        return Decimal(inside + between)

    def sandwiched_before(self):
        """The open request of the same sandwich policy whose last day is the last working day before this one."""
        if not (self.policy_id and self.policy.sandwich):
            return None
        calendar = self._calendar()
        first = calendar.next_working(self.start_date)
        previous = calendar.next_working(first - datetime.timedelta(days=1), forwards=False)
        if (first - previous).days <= 1:
            return None
        return LeaveRequest.objects.filter(
            employee_id=self.employee_id, policy_id=self.policy_id, end_date=previous,
            status__in=(LeaveStatus.PENDING, LeaveStatus.APPROVED)).exclude(pk=self.pk).first()

    def refuse_if_sandwiching(self, doing):
        """An earlier request a later open one counted the days off from is not taken away under it (L35)."""
        later = self.sandwiched_by.filter(status__in=(LeaveStatus.PENDING, LeaveStatus.APPROVED)).first()
        if later is not None:
            raise ValidationError(f"{later} counted the days off between it and this one: cancel it before you "
                                  f"{doing} this.")

    def clean(self):
        self.start_date = to_date(self.start_date)
        self.end_date = to_date(self.end_date)
        if self.end_date < self.start_date:
            raise ValidationError("end_date cannot be before start_date.")
        if self.half_day and self.start_date != self.end_date:
            raise ValidationError("A half day is one day; give it the same start and end.")
        if self.start_date.year != self.end_date.year:
            # An allowance is annual, so days either side of new year come
            # out of two different ones. Charging all of them to the year
            # the holiday started in overspends one and underspends the
            # other, and a single frozen total cannot be split afterwards.
            raise ValidationError(
                "This leave crosses a year end, and an allowance is annual. Book the "
                "days either side of it as two requests."
            )
        if self.employee_id:
            self._check_within_employment()
            self._check_no_overlap()
        if self.policy_id and self.leave_type and self.policy.leave_type != self.leave_type:
            raise ValidationError(
                f"{self.policy} grants {self.policy.get_leave_type_display().lower()} "
                f"leave, not {self.get_leave_type_display().lower()}."
            )

    def _check_within_employment(self):
        if not self.employee.is_employed_on(self.start_date):
            raise ValidationError(
                f"{self.employee} is not employed on {self.start_date}; leave cannot be "
                "booked outside employment."
            )
        if not self.employee.is_employed_on(self.end_date):
            raise ValidationError(
                f"{self.employee} is not employed on {self.end_date}; leave cannot run "
                "past the end of employment."
            )

    def _check_no_overlap(self):
        """
        The same day cannot be booked off twice.

        Pending counts as well as approved: two requests for the same week
        sitting in a manager's queue is the same double booking, found a
        week later.
        """
        if not self.is_open():
            return
        clashes = LeaveRequest.objects.filter(
            employee=self.employee,
            status__in=(LeaveStatus.PENDING, LeaveStatus.APPROVED),
            start_date__lte=self.end_date,
            end_date__gte=self.start_date,
        )
        if self.pk:
            clashes = clashes.exclude(pk=self.pk)
        clash = clashes.first()
        if clash is not None:
            raise ValidationError(
                f"{self.employee} already has leave booked from {clash.start_date} to "
                f"{clash.end_date}; the same days cannot be taken off twice."
            )

    def locked_before_it(self):
        """The person, as every change of a request holds them first (hold_the_employee, O20)."""
        return documents_it_answers_to(self, "employee")

    @transaction.atomic
    def save(self, *args, **kwargs):
        hold_the_employee(*self.locked_before_it())
        if self.pk:
            previous = LeaveRequest.objects.filter(pk=self.pk).first()
            if previous is not None and previous.employee_id != self.employee_id:
                # Approved for one person, an edit handed it to another, with
                # their first person's manager's yes on it and the days docked
                # from a run that had paid the first.
                raise ValidationError(
                    "Leave is asked for by one person and is not moved to another. Raise theirs, "
                    "and cancel this one."
                )
            if previous is not None and previous.status == LeaveStatus.APPROVED:
                changed = (
                    previous.start_date != self.start_date
                    or previous.end_date != self.end_date
                    or previous.half_day != self.half_day
                    or previous.policy_id != self.policy_id
                    or previous.leave_type != self.leave_type
                )
                if changed:
                    # An approval covers the dates somebody actually agreed
                    # to. Moving them afterwards is a different request.
                    raise ValidationError(
                        "This leave has been approved; its dates can no longer change. "
                        "Cancel it and raise another."
                    )
        self.clean()
        previous = LeaveRequest.objects.filter(pk=self.pk).values(
            "policy_id", "start_date", "end_date", "half_day", "status").first() if self.pk else None
        if previous is None or previous != {"policy_id": self.policy_id, "start_date": self.start_date,
                                            "end_date": self.end_date, "half_day": self.half_day,
                                            "status": self.status}:
            if previous is not None:
                self._check_year_open(previous["policy_id"], previous["start_date"].year)
            self._check_year_open(self.policy_id, self.start_date.year)
            # The leaver's unused leave was encashed on what was taken (L34): a change under it is refused.
            from .settlement import refuse_under_a_settlement

            refuse_under_a_settlement(self.employee_id, "a change to their leave")
        super().save(*args, **kwargs)

    def _check_year_open(self, policy_id=None, year=None, doing="change leave in"):
        """A closed leave year's days are what its close carried and lapsed (O719); shared by every path."""
        from .leave_year import refuse_if_closed

        refuse_if_closed(policy_id if year is not None else self.policy_id,
                         year if year is not None else self.start_date.year, f"{doing} it")

    @transaction.atomic
    def delete(self, *args, **kwargs):
        hold_the_employee(*self.locked_before_it())
        self._check_year_open()
        # An approval is undone by cancelling it, which asks whether its days
        # have been taken or paid on. Deleted, approved unpaid leave that a
        # posted run had docked went with nothing asked, and the payslip kept
        # a deduction no leave stood behind.
        stored = LeaveRequest.objects.filter(pk=self.pk).values_list("status", flat=True).first()
        if stored == LeaveStatus.APPROVED:
            raise ValidationError(
                "This leave has been approved: cancel it rather than delete it, and what it took "
                "is given back as far as it can be."
            )
        self.refuse_if_sandwiching("delete")
        return super().delete(*args, **kwargs)

    # -- the decision, and its reverse ----------------------------------

    def check_approver(self, by, as_hr=False):
        """
        Who may decide this.

        Not core.ApprovableMixin: that records an approval against a
        policy threshold an amount has breached, keyed to a login. This
        is a manager's decision about a colleague, always required rather
        than triggered by a limit, and made by an Employee. Bending the
        mixin to fit would leave approval_reasons() saying nothing and
        requires_approval() always true.
        """
        if by is None:
            raise ValidationError("Somebody has to decide this; say who.")
        check_still_working(by)
        if by.pk == self.employee_id:
            raise ValidationError(
                f"{self.employee} cannot decide their own leave."
            )
        # Their manager, a manager above, or their department's: anyone
        # else's yes was recorded as a decision nobody with the standing
        # to make it had made. And HR (as_hr, the view's
        # hr.decide_any_leaverequest), for anyone: the plant's choice,
        # so someone with no manager is never left undecided.
        if as_hr:
            return
        if self.employee_id not in by.reports():
            raise ValidationError(
                f"{by} does not manage {self.employee}: their manager, a manager above "
                "them, or their department's manager decides their leave.")

    @serialised("status", held_first=True)
    def approve(self, by, note="", as_hr=False):
        if self.status != LeaveStatus.PENDING:
            raise ValidationError("Only a pending leave request can be approved.")
        # The balance is read below; two of this person's requests approved
        # at once must not both find the same days left.
        lock_rows(self.employee)
        self.check_approver(by, as_hr)
        self._check_year_open(doing="approve leave in")
        # Asked again where it is decided (O306): leave asked for before a leaving date was set ran past it,
        # and was approved after it, five days off for somebody gone. The check the request was made under.
        self._check_within_employment()
        self._check_balance()
        self._check_not_worked()
        self._check_not_paid_on(self.start_date, self.end_date, "approve")
        # Freeze what it cost. The working pattern and the public holiday
        # list both change, and what an approved holiday cost does not.
        self.days_taken = self.compute_days()
        # The request before it whose days off it counted (the sandwich rule, L35): kept, so that one is not
        # taken away under it.
        self.sandwiched_with = self.sandwiched_before()
        self.status = LeaveStatus.APPROVED
        self.decided_by = by
        self.decided_at = timezone.now()
        if note:
            self.reason = note
        super().save(update_fields=[
            "status", "decided_by", "decided_at", "days_taken", "sandwiched_with", "reason", "updated_at",
        ])
        return self

    def _check_not_worked(self):
        """
        A day is not both taken off and worked. The register and the
        timesheet each refuse a day of approved leave; asked here as well,
        for the order it usually comes in: the day marked or the hours
        filed, and the leave asked for after. An absence in the register is
        what leave excuses and stands. Half a day off leaves the other half
        to have been worked, so only a full day in the register is against it.
        """
        from .attendance import AttendanceDay, AttendanceStatus, works_on
        from .calendars import holidays_between
        from .timesheets import TimesheetEntry

        holidays = holidays_between(self.start_date, self.end_date, self.employee.holiday_region)
        worked = [AttendanceStatus.PRESENT] + ([] if self.half_day else [AttendanceStatus.HALF_DAY])
        for day in AttendanceDay.objects.filter(employee=self.employee, status__in=worked,
                                                on__range=(self.start_date, self.end_date)).order_by("on"):
            if works_on(self.employee, day.on, holidays):
                raise ValidationError(
                    f"{self.employee} is marked {day.get_status_display().lower()} on {day.on}: a day "
                    "is not both worked and taken off. Correct the register, or ask for the days "
                    "either side of it.")
        if self.half_day:
            return
        for entry in TimesheetEntry.objects.filter(timesheet__employee=self.employee,
                                                   date__range=(self.start_date, self.end_date)).order_by("date"):
            if works_on(self.employee, entry.date, holidays):
                raise ValidationError(
                    f"{self.employee} has {entry.hours} hours on a timesheet for {entry.date}: a day "
                    "is not both worked and taken off. Take them off the timesheet, or ask for the "
                    "days either side of it.")

    def _check_not_paid_on(self, first, last, doing):
        """
        A posted pay run paid on these days as they stood. Unpaid leave came
        off the salary, an absence the leave covers did not, and a day-rated
        worker's day off was paid on the leave's word; changing the leave
        under the run leaves the payslip saying what the records no longer
        do. The register refuses the same inside a posted run, and so does
        a timesheet. Paid leave on a day the run read nothing for changes
        nothing it paid, and is not refused.
        """
        from .attendance import UNPAID, AttendanceDay
        from .payroll import posted_slip_over

        read_by_pay = (
            (self.policy_id is not None and not self.policy.is_paid)
            or self.employee.paid_by_attendance
            or AttendanceDay.objects.filter(employee=self.employee, on__range=(first, last),
                                            status__in=list(UNPAID)).exists()
        )
        if not read_by_pay:
            return
        paid = posted_slip_over(self.employee, first, last)
        if paid is not None:
            raise ValidationError(
                f"{paid.run} is posted and paid {self.employee} on these days as they stood; "
                f"void the run to {doing} this leave.")

    def _check_balance(self):
        if self.policy_id is None or self.policy.allows_negative:
            return
        if self.policy.leave_type == "comp_off":
            # Asked of the grants, each with its own last day (s.52(1)), not of the calendar year: a day worked
            # in late December is taken in January, and one past its last day is not taken at all.
            from .compoff import short_of_grants

            short = short_of_grants(self.employee, adding=self)
            if short is not None:
                request, wanted = short
                which = "this request" if request is self else f"the comp-off from {request.start_date:%d-%m-%Y}"
                raise ValidationError(
                    f"{self.employee} has no comp-off earned before and still to be taken on "
                    f"{request.start_date:%d-%m-%Y} for {days_said(wanted)} of {which}.")
            return
        wanted = self.compute_days()
        available = leave_balance(
            self.employee, self.policy, self.start_date.year, as_of=self.start_date
        )
        # This request is still pending, so it is already counted against
        # the balance; adding it again would refuse every request that
        # exactly used up the remainder.
        available += wanted if self.is_open() else Decimal("0")
        if wanted > available:
            # In words, as the comp-off refusal above: "2.00 day(s) ... this request is 3.00" read as a form (hr13).
            raise ValidationError(
                f"{self.employee} has {days_said(available)} of {self.policy.name} left "
                f"in {self.start_date.year} and this request is for {days_said(wanted)}."
            )

    @serialised("status", held_first=True)
    def withdraw_approval(self, by, note="", as_hr=False):
        """
        Put an approved request back in the queue.

        The mirror of approve(), written with it. Without it an approval
        given by mistake can only be cancelled, which throws away the
        request as well as the decision — and a manager who meant to
        approve next week rather than this one has to ask the employee to
        type it again.
        """
        if self.status != LeaveStatus.APPROVED:
            raise ValidationError("Only an approved leave request can be sent back.")
        # Whoever may give the decision may take it back; `by` was taken
        # and never asked, so anyone could undo a manager's yes.
        self.check_approver(by, as_hr)
        self._check_year_open(doing="send back leave in")
        self._check_not_paid_on(self.start_date, self.end_date, "send back")
        # As cancel() asks: days already taken are not given back. Sent back
        # and then cancelled, a June holiday was given back in October.
        today = timezone.localdate()
        if self.end_date < today:
            raise ValidationError(
                f"This leave ended on {self.end_date}; it has been taken and its approval is not sent "
                "back. Adjust the entitlement if it was recorded wrongly."
            )
        if self.start_date < today:
            raise ValidationError(
                f"This leave began on {self.start_date}, and the days taken since stay taken. Cancel it "
                "from today instead, and the rest is given back."
            )
        self.refuse_if_sandwiching("send back")
        self.sandwiched_with = None
        self.status = LeaveStatus.PENDING
        self.decided_by = None
        self.decided_at = None
        self.days_taken = None
        if note:
            self.reason = note
        super().save(update_fields=[
            "status", "decided_by", "decided_at", "days_taken", "sandwiched_with", "reason", "updated_at",
        ])
        return self

    @serialised("status", held_first=True)
    def reject(self, by, reason=None, as_hr=False):
        if self.status != LeaveStatus.PENDING:
            raise ValidationError("Only a pending leave request can be rejected.")
        self.check_approver(by, as_hr)
        self.refuse_if_sandwiching("reject")
        self._check_year_open(doing="reject leave in")
        self.status = LeaveStatus.REJECTED
        self.decided_by = by
        self.decided_at = timezone.now()
        if reason:
            self.reason = reason
        super().save(update_fields=[
            "status", "decided_by", "decided_at", "reason", "updated_at",
        ])
        return self

    def check_canceller(self, by, as_hr=False, may_decide=False):
        """
        Who may give the days back: the person themselves, or whoever
        decides their leave (`may_decide`, the view's hr.decide_leaverequest,
        and managing them; `as_hr`, hr.decide_any_leaverequest, anyone's).

        The cancel action asked only add_leaverequest, which everyone who
        may ask for leave holds, and cancel() asked nobody: a manager with
        no say over a colleague cancelled their approved holiday.
        """
        if as_hr or (by is not None and by.pk == self.employee_id):
            return
        if by is None:
            raise ValidationError("Say who is cancelling it: the person, or whoever decides their leave.")
        if not may_decide:
            raise ValidationError(f"{self.employee}'s leave is cancelled by them, or by whoever decides it.")
        self.check_approver(by)

    @serialised("status", held_first=True)
    def cancel(self, on_date=None, by=None, as_hr=False, may_decide=False, leaving=False):
        """
        Give the days back, as `by` (see check_canceller).

        The first version accepted only pending requests, which made an
        approved holiday permanent: somebody who comes back early, or
        whose plans fall through, had no way to return the days and the
        balance stayed spent. Leave already taken is a different matter —
        those days are gone — so only the future can be given back.

        It gives back only the days not yet taken on the cancel's day (O32,
        the integrator's rule after review F2). That day is today, or the
        first day of a leave not yet begun, which cancels it whole and is
        its default: dated earlier, a cancel gave back days already gone
        (a leave taken a month ago, dated on its first day, came back
        whole), and a day still to come is refused (correction_date). A
        leaving date (`leaving`, from Employee.terminate) is the cancel's
        day as given: the person is gone from it.
        """
        self.check_canceller(by, as_hr, may_decide)
        if self.status in (LeaveStatus.CANCELLED, LeaveStatus.REJECTED):
            raise ValidationError("This leave request is already closed.")
        self._check_year_open(doing="cancel leave in")
        # Shortened or cancelled, its last day moves: a later request that counted the days off after it stays.
        self.refuse_if_sandwiching("cancel")
        if leaving:
            on_date = to_date(on_date)
        else:
            today = timezone.localdate()
            original = max(self.start_date, today)
            on_date = correction_date(
                on_date, original, f"{self} is not cancelled on",
                "it begins" if original > today else "the days before today are taken; it is cancelled")
        if self.status == LeaveStatus.APPROVED and self.end_date < on_date:
            raise ValidationError(
                f"This leave ended on {self.end_date}; it has been taken and cannot be "
                "cancelled. Adjust the entitlement if it was recorded wrongly."
            )
        if self.status == LeaveStatus.APPROVED:
            # Only the days given back change what a run read.
            self._check_not_paid_on(max(self.start_date, on_date), self.end_date, "cancel")
        if self.status == LeaveStatus.APPROVED and self.start_date < on_date:
            # Under way: back on `on_date`, the days before it were taken. Cancelled whole, the
            # leave gave every day back, the ones already gone with them.
            self.end_date = on_date - datetime.timedelta(days=1)
            self.days_taken = self.compute_days()
            super().save(update_fields=["end_date", "days_taken", "updated_at"])
            return self
        self.status = LeaveStatus.CANCELLED
        self.days_taken = None
        self.sandwiched_with = None
        super().save(update_fields=["status", "days_taken", "sandwiched_with", "updated_at"])
        return self


def leave_taken(employee, policy, year, statuses=None):
    """
    Days held against an allowance: approved, and pending because a
    request in a queue is a claim on the same days.
    """
    statuses = statuses or (LeaveStatus.PENDING, LeaveStatus.APPROVED)
    total = Decimal("0")
    for request in LeaveRequest.objects.filter(
        employee=employee, policy=policy, status__in=statuses,
        start_date__year=year,
    ):
        total += request.days()
    return total.quantize(Decimal("0.01"))


def leave_balance(employee, policy, year, as_of=None):
    """
    Earned minus spoken for, derived every time.

    Never stored. A running balance drifts the moment a request is
    cancelled, a date is corrected or an entitlement is revised, and the
    only way to find out is an employee counting their own days and
    disagreeing.
    """
    return (
        policy.entitlement_for(employee, year, as_of=as_of)
        - leave_taken(employee, policy, year)
    ).quantize(Decimal("0.01"))


def leave_summary(employee, year, as_of=None):
    """Every allowance this employee has, and where each stands."""
    rows = []
    for policy in LeavePolicy.objects.filter(is_active=True):
        entitled = policy.entitlement_for(employee, year, as_of=as_of)
        taken = leave_taken(employee, policy, year, statuses=(LeaveStatus.APPROVED,))
        booked = leave_taken(employee, policy, year, statuses=(LeaveStatus.PENDING,))
        if not (entitled or taken or booked):
            continue
        rows.append({
            "policy": policy,
            "entitled": entitled,
            "taken": taken,
            "booked": booked,
            "balance": (entitled - taken - booked).quantize(Decimal("0.01")),
        })
    return rows


# Payroll lives in its own module because it is a posting path rather
# than a description of people, but Django only discovers models this
# one pulls in. Last, so Employee and LeaveRequest are fully defined
# before payroll imports them back.
from .timesheets import (  # noqa: E402,F401
    Timesheet,
    TimesheetEntry,
    TimesheetStatus,
    approved_hours,
    hours_by_account,
)
from .payroll import (  # noqa: E402,F401
    ComponentBasis,
    ComponentKind,
    EmployeeCompensation,
    PayComponent,
    PayRun,
    PayRunStatus,
    Payslip,
    PayslipLine,
)


from .attendance import AttendanceDay  # noqa: E402,F401
from .contract_labour import ContractWorker, LabourContractor  # noqa: E402,F401
from .expenses import ClaimStatus, ExpenseClaim, ExpenseLine  # noqa: E402,F401
from .appraisals import Appraisal, AppraisalStatus  # noqa: E402,F401
from .recruitment import Applicant, JobOpening, OpeningStatus, Source, Stage  # noqa: E402,F401
from .statutory import MinimumWage, StatutoryFigure  # noqa: E402,F401
from .pay_details import EmployeePayDetails  # noqa: E402,F401
from .advances import SalaryAdvance  # noqa: E402,F401
from .shortfalls import ShortfallSettlement  # noqa: E402,F401
from .bonus import BonusDeclaration, BonusDeclarationLine  # noqa: E402,F401
from .gratuity import GratuityPayout  # noqa: E402,F401
from .leave_year import LeaveYearClose, LeaveYearCloseLine  # noqa: E402,F401
from .arrears import ArrearsMonth, PayRevision  # noqa: E402,F401
from .bank_file import SalaryTransfer, SalaryTransferFile  # noqa: E402,F401
from .pf_charges import PfMonthCharge  # noqa: E402,F401
from .salary_tax import EmployeeTaxYear, SalaryTaxSchedule  # noqa: E402,F401
from .settlement import FullAndFinalSettlement, SettlementRecovery  # noqa: E402,F401
from .compoff import CompOffGrant  # noqa: E402,F401
from .punches import HalfPunch  # noqa: E402,F401
from .people_records import Accident, EmployeeDocument, TrainingRecord  # noqa: E402,F401
