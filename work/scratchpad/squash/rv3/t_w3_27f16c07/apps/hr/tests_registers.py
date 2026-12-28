"""
L35: the hours the law allows, sandwich leave, comp-off, and the muster roll, wages and overtime registers.
Figures from /home/user/work/calc_w1-hr/l35_registers.py: Monday to Friday, eight hours a day; limits 10 a day,
60 a week, 50 hours of overtime a quarter.
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from .attendance import AttendanceDay, AttendanceStatus
from .calendars import PublicHoliday
from .compoff import CompOffGrant, EarnedBy
from .labour_registers import muster_roll, overtime_register, wages_register
from .models import LeavePolicy, LeaveRequest, LeaveStatus, LeaveType, leave_balance
from .payroll import ComponentBasis, ComponentKind, PayComponent
from .statutory import FigureKind, StatutoryFigure
from .tests_payroll import PayrollTestCase

D = datetime.date
M = Decimal
NOV = (D(2026, 11, 1), D(2026, 11, 30))


class RegistersTestCase(PayrollTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.boss = self.employee("B1")
        self.worker = self.employee("W1", working_days="12345", manager=self.boss)
        self.pay(self.worker, self.salary, "13500")
        self.overtime = PayComponent.objects.create(
            code="OT", name="Overtime", kind=ComponentKind.EARNING, basis=ComponentBasis.PER_OVERTIME_HOUR,
            expense_account=self.wages, sequence=15)
        self.pay(self.worker, self.overtime, "125")
        self.controller = User.objects.create_user("registers-controller")

    def limits(self, confirm=True):
        for kind, value in ((FigureKind.OVERTIME_DAY_HOURS, "10"), (FigureKind.OVERTIME_WEEK_HOURS, "60"),
                            (FigureKind.OVERTIME_QUARTER_HOURS, "50")):
            figure = StatutoryFigure.objects.create(kind=kind, effective_from=D(2020, 1, 1), value=M(value),
                                                    source="test")
            if confirm:
                figure.confirm(self.controller)

    def mark(self, day, status=AttendanceStatus.PRESENT, overtime="0", person=None):
        return AttendanceDay.objects.create(employee=person or self.worker, on=day, status=status,
                                            overtime_hours=M(overtime))

    def leave(self, policy, start, end, approve=True):
        request = LeaveRequest.objects.create(employee=self.worker, policy=policy, leave_type=policy.leave_type,
                                              start_date=start, end_date=end)
        if approve:
            request.approve(by=self.boss)
        return request

    def as_role(self, role):
        user = User.objects.create_user(f"{role.replace(' ', '-').lower()}-{User.objects.count()}")
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client


class TheHoursTheLawAllowsTests(RegistersTestCase):
    def test_a_day_over_ten_hours_is_refused(self):
        self.limits()
        with self.assertRaisesMessage(ValidationError, "would work 11 hours on 2026-11-02"):
            self.mark(D(2026, 11, 2), overtime="3")
        self.mark(D(2026, 11, 2), overtime="2")

    def test_a_week_over_sixty_is_refused(self):
        self.limits()
        for day in range(2, 7):
            self.mark(D(2026, 11, day), overtime="2")
        self.mark(D(2026, 11, 7), overtime="2")
        with self.assertRaisesMessage(ValidationError, "would work 68 hours in the week of 2026-11-02"):
            self.mark(D(2026, 11, 8))

    def test_a_quarter_over_fifty_hours_of_overtime_is_refused(self):
        self.limits()
        day, marked = D(2026, 10, 1), 0
        while marked < 25:
            if day.isoweekday() <= 5:
                self.mark(day, overtime="2")
                marked += 1
            day += datetime.timedelta(days=1)
        while day.isoweekday() > 5:
            day += datetime.timedelta(days=1)
        with self.assertRaisesMessage(ValidationError, "52 hours of overtime in the quarter from 2026-10-01"):
            self.mark(day, overtime="2")

    def test_a_figure_not_yet_confirmed_holds_nobody(self):
        self.limits(confirm=False)
        self.mark(D(2026, 11, 2), overtime="3")


class SandwichLeaveTests(RegistersTestCase):
    def setUp(self):
        super().setUp()
        self.cl = LeavePolicy.objects.create(code="CL", name="Casual", leave_type="vacation", annual_days=M("12"),
                                             sandwich=True)
        self.plain = LeavePolicy.objects.create(code="PL", name="Plain", leave_type="vacation", annual_days=M("12"))
        # Leave not yet begun is what is cancelled whole: the plant's day is before November's requests.
        today = mock.patch("django.utils.timezone.localdate", return_value=D(2026, 11, 2))
        today.start()
        self.addCleanup(today.stop)

    def test_the_weekend_inside_a_request_counts(self):
        self.assertEqual(self.leave(self.cl, D(2026, 11, 6), D(2026, 11, 9)).days(), M("4.00"))
        self.assertEqual(self.leave(self.plain, D(2026, 11, 20), D(2026, 11, 23)).days(), M("2.00"))

    def test_a_holiday_inside_counts(self):
        PublicHoliday.objects.create(date=D(2026, 11, 11), name="Holiday")
        self.assertEqual(self.leave(self.cl, D(2026, 11, 10), D(2026, 11, 12)).days(), M("3.00"))

    def test_friday_and_monday_apart_count_the_weekend_on_monday_and_its_reverse_is_held(self):
        friday = self.leave(self.cl, D(2026, 11, 13), D(2026, 11, 13))
        monday = self.leave(self.cl, D(2026, 11, 16), D(2026, 11, 16))
        self.assertEqual((friday.days(), monday.days()), (M("1.00"), M("3.00")))
        with self.assertRaisesMessage(ValidationError, "counted the days off between"):
            friday.cancel(by=self.boss, as_hr=True, may_decide=True)
        monday.cancel(by=self.boss, as_hr=True, may_decide=True)
        friday.cancel(by=self.boss, as_hr=True, may_decide=True)

    def test_an_unpaid_policy_is_not_sandwiched(self):
        with self.assertRaisesMessage(ValidationError, "paid leave"):
            LeavePolicy.objects.create(code="LWP", name="Unpaid", leave_type="unpaid", is_paid=False, sandwich=True)


class CompOffTests(RegistersTestCase):
    def setUp(self):
        super().setUp()
        self.comp = LeavePolicy.objects.create(code="CO", name="Comp-off", leave_type="comp_off")
        self.saturday = self.mark(D(2026, 11, 7))
        self.wednesday = self.mark(D(2026, 11, 4), overtime="6")

    def grants(self):
        holiday = CompOffGrant.objects.create(employee=self.worker, worked_on=D(2026, 11, 7),
                                              earned_by=EarnedBy.HOLIDAY)
        overtime = CompOffGrant.objects.create(employee=self.worker, worked_on=D(2026, 11, 4),
                                               earned_by=EarnedBy.OVERTIME, hours=M("4"))
        return holiday, overtime

    def test_earned_by_a_day_off_worked_and_by_overtime_and_spent_as_leave(self):
        holiday, overtime = self.grants()
        self.assertEqual((holiday.days, overtime.days, holiday.take_by), (M("1"), M("0.50"), D(2027, 1, 31)))
        self.assertEqual(leave_balance(self.worker, self.comp, 2026), M("1.50"))
        # Asked and cancelled before the day it is taken: the plant's day is 10 November.
        with mock.patch("django.utils.timezone.localdate", return_value=D(2026, 11, 10)):
            taken = self.leave(self.comp, D(2026, 11, 19), D(2026, 11, 19))
            self.assertEqual(leave_balance(self.worker, self.comp, 2026), M("0.50"))
            with self.assertRaisesMessage(ValidationError, "Cancel the leave first"):
                holiday.void()
            taken.cancel(by=self.boss, as_hr=True, may_decide=True)
            holiday.void()
        self.assertEqual(leave_balance(self.worker, self.comp, 2026), M("0.50"))

    def test_a_working_day_earns_nothing_and_the_day_is_held_under_it(self):
        with self.assertRaisesMessage(ValidationError, "was a working day"):
            CompOffGrant.objects.create(employee=self.worker, worked_on=D(2026, 11, 4), earned_by=EarnedBy.HOLIDAY)
        with self.assertRaisesMessage(ValidationError, "not taken off, not 7"):
            CompOffGrant.objects.create(employee=self.worker, worked_on=D(2026, 11, 4), earned_by=EarnedBy.OVERTIME,
                                        hours=M("7"))
        _holiday, _overtime = self.grants()
        self.wednesday.overtime_hours = M("2")
        with self.assertRaisesMessage(ValidationError, "taken as time off"):
            self.wednesday.save()
        with self.assertRaisesMessage(ValidationError, "Void it before deleting"):
            self.saturday.delete()

    def test_hours_taken_off_are_not_paid_as_overtime(self):
        self.grants()
        run = self.pay_run(*NOV, pay_date=NOV[1])
        run.calculate(employees=[self.worker])
        line = run.payslips.get(employee=self.worker).lines.get(component=self.overtime)
        self.assertEqual(line.amount, M("250.00"))  # 6 hours less 4 taken off, at 125
        run.post()
        with self.assertRaisesMessage(ValidationError, "PAY-"):
            CompOffGrant.objects.create(employee=self.worker, worked_on=D(2026, 11, 4), earned_by=EarnedBy.OVERTIME,
                                        hours=M("1"))
        with self.assertRaisesMessage(ValidationError, "PAY-"):
            CompOffGrant.objects.get(earned_by=EarnedBy.OVERTIME).void()

    def test_granted_by_payroll_through_the_api_and_refused_to_self_service(self):
        payroll = self.as_role("Payroll Officer")
        made = payroll.post("/api/hr/comp-offs/", {"employee": self.worker.pk, "worked_on": "2026-11-07",
                                                   "earned_by": "holiday"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.json()["days"], "1.00")
        voided = payroll.post(f"/api/hr/comp-offs/{made.json()['id']}/void/", {}, format="json")
        self.assertEqual(voided.status_code, 200, voided.content)
        self.assertEqual(self.as_role("Employee Self Service").get("/api/hr/comp-offs/").status_code, 403)


class CompOffIsTakenWithinItsOwnMonthsTests(RegistersTestCase):
    """
    Review of L35: a Sunday worked on 27 December 2026 is due by 28 February 2027 (s.52(1)), whatever the calendar
    year. The plant's day is 4 January 2027.
    """

    def test_a_december_day_is_taken_in_january_and_not_after_its_last_day(self):
        comp = LeavePolicy.objects.create(code="CO", name="Comp-off", leave_type="comp_off")
        with mock.patch("django.utils.timezone.localdate", return_value=D(2027, 1, 4)):
            self.mark(D(2026, 12, 27))
            grant = CompOffGrant.objects.create(employee=self.worker, worked_on=D(2026, 12, 27),
                                                earned_by=EarnedBy.HOLIDAY)
            self.assertEqual(grant.take_by, D(2027, 2, 28))
            january = self.leave(comp, D(2027, 1, 5), D(2027, 1, 5))
            self.assertEqual(january.days(), M("1.00"))
            # Used once: a second day off on it is refused.
            # hr13: "1 day", not "1.00 day(s)".
            with self.assertRaisesMessage(ValidationError, "for 1 day of this request"):
                self.refused(comp, D(2027, 1, 6), D(2027, 1, 6))
            with self.assertRaisesMessage(ValidationError, f"{self.worker}'s comp-off from 05-01-2027 would be 1 day short of "
                                                           "the grants that can be taken then without this one."):
                grant.void()
            self.assertEqual(str(grant), f"Comp-off of 1 day for {self.worker}, worked 27-12-2026")
            january.cancel(by=self.boss, as_hr=True, may_decide=True)
            # Past its last day it has lapsed.
            with self.assertRaisesMessage(ValidationError, "on 01-03-2027 for 1 day of this request"):
                self.refused(comp, D(2027, 3, 1), D(2027, 3, 1))
            # Nor is it taken before the day that earned it.
            with self.assertRaisesMessage(ValidationError, "on 24-12-2026"):
                self.refused(comp, D(2026, 12, 24), D(2026, 12, 24))
            grant.void()

    def refused(self, policy, start, end):
        """Asked, and refused where it is decided: the request is taken off again, so it claims nothing."""
        request = self.leave(policy, start, end, approve=False)
        try:
            request.approve(by=self.boss)
        finally:
            request.delete()


class TheRegistersTests(RegistersTestCase):
    def test_the_muster_roll_wages_and_overtime_registers_of_november(self):
        policy = LeavePolicy.objects.create(code="EL", name="Earned", leave_type="vacation", annual_days=M("12"))
        self.mark(D(2026, 11, 2), overtime="2")
        self.mark(D(2026, 11, 3), status=AttendanceStatus.ABSENT)
        self.mark(D(2026, 11, 4), status=AttendanceStatus.HALF_DAY)
        self.leave(policy, D(2026, 11, 5), D(2026, 11, 5))
        self.mark(D(2026, 11, 7), overtime="1")
        roll = muster_roll(D(2026, 11, 1))
        row = next(row for row in roll["rows"] if row["employee"] == "W1")
        self.assertEqual(row["marks"][:8], ["WO", "P", "A", "H", "L", "", "W", "WO"])
        self.assertEqual((row["present"], row["absent"], row["leave"]), (M("2.5"), M("1.5"), M("1")))
        overtime = overtime_register(D(2026, 11, 1))
        self.assertEqual([(row["on"], row["hours"], row["quarter_to_date"]) for row in overtime["rows"]],
                         [(D(2026, 11, 2), M("2"), M("2")), (D(2026, 11, 7), M("1"), M("3"))])
        run = self.pay_run(*NOV, pay_date=NOV[1])
        run.calculate(employees=[self.worker])
        run.post()
        wages = wages_register(D(2026, 11, 1))
        row = next(row for row in wages["rows"] if row["employee"] == "W1")
        self.assertEqual(row["earnings"]["OT"], M("375.00"))  # 3 hours at 125
        self.assertEqual(overtime_register(D(2026, 11, 1))["paid"], [{"employee": "W1", "amount": M("375.00")}])
        # hr11: each register ends in its totals, to set beside the run. B1 marked nothing: W1's figures are the month's.
        self.assertEqual({key: roll["totals"][key] for key in ("present", "absent", "leave")},
                         {"present": M("2.5"), "absent": M("1.5"), "leave": M("1")})
        self.assertEqual(overtime_register(D(2026, 11, 1))["totals"],
                         {"hours": M("3"), "taken_off": M("0"), "paid": M("375.00")})
        self.assertEqual((wages["totals"]["gross"], wages["totals"]["net"], wages["totals"]["earnings"]["OT"]),
                         (run.gross(), run.net(), M("375.00")))
        payroll = self.as_role("Payroll Officer")
        for kind in ("muster", "wages", "overtime"):
            got = payroll.get("/api/hr/labour-registers/", {"kind": kind, "month": "2026-11"})
            self.assertEqual(got.status_code, 200, got.content)
        self.assertEqual(self.as_role("Employee Self Service").get(
            "/api/hr/labour-registers/", {"kind": "muster", "month": "2026-11"}).status_code, 403)
