"""
October 2026, six days a week: 27 working days (Sundays the 4th, 11th,
18th and 25th off). A worker on 13,500 a month is absent twice and in
for half a day once, so 2.5 unpaid days: 13,500 × 24.5 / 27 = 12,250.00.
Six hours of overtime at 125 is 750. A day-rated worker with a working
day unmarked stops the run; the register inside a posted run is kept.

The clock wraps: 00:10 is 130 minutes late for a 22:00 shift, 21:50 is
on time, and 06:17 is 17 minutes late for 06:00.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TransactionTestCase, tag
from rest_framework.test import APIClient

from .attendance import AttendanceDay, AttendanceStatus, import_punches, minutes_late, unmarked_days
from .models import LeavePolicy, LeaveRequest, LeaveType
from .payroll import ComponentBasis, ComponentKind, EmployeeCompensation, PayComponent, PayRunStatus
from .tests_payroll import PayrollTestCase

D = datetime.date
OCT = (D(2026, 10, 1), D(2026, 10, 31))


class AttendanceTestCase(PayrollTestCase):
    def setUp(self):
        super().setUp()
        self.boss = self.employee("B1")
        self.worker = self.employee("W1", working_days="123456", manager=self.boss)
        self.pay(self.worker, self.salary, "13500")
        self.overtime = PayComponent.objects.create(
            code="OT", name="Overtime", kind=ComponentKind.EARNING, basis=ComponentBasis.PER_OVERTIME_HOUR,
            expense_account=self.wages, sequence=15)
        self.pay(self.worker, self.overtime, "125")

    def mark(self, day, status=AttendanceStatus.PRESENT, person=None, **extra):
        made = AttendanceDay(employee=person or self.worker, on=D(2026, 10, day), status=status, **extra)
        # A day is the punch file's only as the file writes it (O304); a fixture standing for one says so.
        made._from_the_punch_file = extra.get("source") == "import"
        made.save()
        return made

    def october(self):
        return self.pay_run(*OCT, pay_date=OCT[1])


class RefusedTests(AttendanceTestCase):
    def test_once_a_day_and_not_before_they_joined(self):
        self.mark(5)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.mark(5)
        late_joiner = self.employee("W2", hire=D(2026, 10, 15))
        with self.assertRaisesMessage(ValidationError, "was not employed on 2026-10-05"):
            self.mark(5, person=late_joiner)

    def test_absent_has_no_time_in_and_no_overtime(self):
        with self.assertRaisesMessage(ValidationError, "no time in and no overtime"):
            self.mark(5, AttendanceStatus.ABSENT, overtime_hours=Decimal("2"))

    def test_not_on_a_day_of_approved_leave(self):
        policy = LeavePolicy.objects.create(code="HOL", name="Holiday", leave_type="vacation", annual_days=Decimal("12"))
        leave = LeaveRequest.objects.create(employee=self.worker, policy=policy, leave_type=LeaveType.VACATION,
                                            start_date=D(2026, 10, 6), end_date=D(2026, 10, 6))
        leave.approve(by=self.boss)
        with self.assertRaisesMessage(ValidationError, "is on approved leave on 2026-10-06"):
            self.mark(6)

    def test_overtime_is_an_earning(self):
        with self.assertRaisesMessage(ValidationError, "overtime is something earned"):
            PayComponent.objects.create(code="OTD", name="Wrong", kind=ComponentKind.DEDUCTION,
                                        basis=ComponentBasis.PER_OVERTIME_HOUR, liability_account=self.tax_payable)


class LateTests(AttendanceTestCase):
    def test_minutes_after_the_start_on_a_clock_that_wraps(self):
        self.assertEqual(minutes_late(datetime.time(6), datetime.time(6, 17)), 17)
        self.assertEqual(minutes_late(datetime.time(22), datetime.time(0, 10)), 130)
        self.assertEqual(minutes_late(datetime.time(22), datetime.time(21, 50)), 0)


class OnThePayslipTests(AttendanceTestCase):
    def test_absences_and_half_days_come_off_the_salary_and_overtime_is_paid(self):
        self.mark(5, AttendanceStatus.ABSENT)
        self.mark(6, AttendanceStatus.ABSENT)
        self.mark(7, AttendanceStatus.HALF_DAY, time_in=datetime.time(6))
        self.mark(8, overtime_hours=Decimal("4"))
        self.mark(9, overtime_hours=Decimal("2"))
        run = self.october()
        run.calculate()
        lines = {line.component.code: line.amount for line in run.payslips.get().lines.all()}
        self.assertEqual((lines["SAL"], lines["OT"]), (Decimal("12250.00"), Decimal("750.00")))

    def test_overtime_is_paid_at_the_rate_of_the_day_it_was_worked(self):
        # 125 to 15 October, 150 from the 16th: 4 hours on the 8th and 2 on the 20th.
        row = EmployeeCompensation.objects.get(employee=self.worker, component=self.overtime)
        row.effective_to = D(2026, 10, 15)
        row.save()
        self.pay(self.worker, self.overtime, "150", since=D(2026, 10, 16))
        self.mark(8, overtime_hours=Decimal("4"))
        self.mark(20, overtime_hours=Decimal("2"))
        run = self.october()
        run.calculate()
        self.assertEqual(sorted((line.rate, line.amount)
                                for line in run.payslips.get().lines.filter(component=self.overtime)),
                         [(Decimal("125.0000"), Decimal("500.00")), (Decimal("150.0000"), Decimal("300.00"))])

    # What the run says of overtime its slips paid nothing for (hr4): the register's hours against the hours the
    # slip's overtime lines carry, so a row in force that pays nothing is said as well as no row at all.
    UNPAID_ADVICE = ("Overtime is paid by an overtime component in force on the day, and one at the ordinary rate "
                     "only while a component marked as ordinary wages is in force too.")

    def worked_out_by_the_officer(self, pay_run):
        call_command("setup_roles", verbosity=0)
        clerk, _made = User.objects.get_or_create(username="kiran")
        clerk.groups.add(Group.objects.get(name="Payroll Officer"))
        api = APIClient()
        api.force_authenticate(clerk)
        answer = api.post(f"/api/hr/pay-runs/{pay_run.pk}/calculate/", {}, format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        return answer.json()["overtime_unpaid"]

    def test_overtime_nothing_pays_is_said_by_the_run(self):
        # hr4: the overtime row ends on the 15th; 4 hours on the 8th are paid (500.00), 2 on the 20th by nothing.
        row = EmployeeCompensation.objects.get(employee=self.worker, component=self.overtime)
        row.effective_to = D(2026, 10, 15)
        row.save()
        self.mark(8, overtime_hours=Decimal("4"))
        self.mark(20, overtime_hours=Decimal("2"))
        run = self.october()
        self.assertEqual(self.worked_out_by_the_officer(run), [
            "W1 W1: 2 h of the overtime on the register (08-10-2026 4 h, 20-10-2026 2 h) is paid nothing on their "
            f"payslip. {self.UNPAID_ADVICE}"])
        line = run.payslips.get().lines.get(component=self.overtime)
        self.assertEqual((line.amount, line.quantity), (Decimal("500.00"), Decimal("4.0000")))
        # A rate from the 16th pays it, and nothing is said.
        self.pay(self.worker, self.overtime, "150", since=D(2026, 10, 16))
        self.assertEqual(self.worked_out_by_the_officer(run), [])

    def test_overtime_nothing_pays_is_on_the_run_whoever_reads_it_to_post(self):
        # Review of hr4: it was said only in the calculate answer, the toast after "Work it out". The run carries
        # it, so the Controller reading the run to post it reads it too; a list of runs does not work it out.
        EmployeeCompensation.objects.filter(employee=self.worker, component=self.overtime).delete()
        self.mark(20, overtime_hours=Decimal("2"))
        run = self.october()
        said = [f"W1 W1: overtime on the register (20-10-2026 2 h) is paid nothing on their payslip. {self.UNPAID_ADVICE}"]
        self.assertEqual(self.worked_out_by_the_officer(run), said)
        controller = User.objects.create_user("anita")
        controller.groups.add(Group.objects.get(name="Controller"))
        api = APIClient()
        api.force_authenticate(controller)
        read = api.get(f"/api/hr/pay-runs/{run.pk}/")
        self.assertEqual(read.status_code, 200, read.content)
        self.assertEqual((read.json()["status"], read.json()["overtime_unpaid"], read.json()["not_taken"]),
                         ("calculated", said, []))
        listed = api.get("/api/hr/pay-runs/")
        self.assertEqual([(row["id"], row["overtime_unpaid"]) for row in listed.json()], [(run.pk, None)])

    def test_overtime_a_row_in_force_pays_nothing_for_is_said_by_the_run(self):
        # Review of hr4: an overtime row at the ordinary rate is in force, and none of the person's pay is marked
        # as ordinary wages, so its rate is nothing: 2 hours on the 20th paid 0.00, and the run said nothing.
        EmployeeCompensation.objects.filter(employee=self.worker, component=self.overtime).delete()
        self.assertFalse(self.salary.is_ordinary_wages)
        doubled = PayComponent.objects.create(code="OTX", name="Overtime at twice", kind=ComponentKind.EARNING,
                                              basis=ComponentBasis.OVERTIME_ORDINARY, expense_account=self.wages,
                                              sequence=16)
        self.pay(self.worker, doubled, "1")
        self.mark(20, overtime_hours=Decimal("2"))
        run = self.october()
        self.assertEqual(self.worked_out_by_the_officer(run), [
            f"W1 W1: overtime on the register (20-10-2026 2 h) is paid nothing on their payslip. {self.UNPAID_ADVICE}"])
        slip = run.payslips.get()
        self.assertEqual((slip.gross(), [line.component.code for line in slip.lines.all()]),
                         (Decimal("13500.00"), ["SAL"]))
        # Salary marked as ordinary wages: 13,500 over October's 27 days is 500 a day, 2 hours of a day of 8 at
        # twice is 250.00, and nothing is said.
        self.salary.is_ordinary_wages = True
        self.salary.save()
        self.assertEqual(self.worked_out_by_the_officer(run), [])
        line = run.payslips.get().lines.get(component=doubled)
        self.assertEqual((line.amount, line.quantity, line.rate),
                         (Decimal("250.00"), Decimal("2.0000"), Decimal("125.0000")))

    def test_overtime_at_the_ordinary_rate_carries_only_the_hours_it_paid(self):
        # The salary, the only ordinary wages, ends on the 15th: 2 hours on the 8th are paid at 125 an hour,
        # 250.00, and 2 on the 20th at nothing. The line carries the 2 hours it paid, at 125, not 4 at 62.50,
        # and the run says the other 2.
        EmployeeCompensation.objects.filter(employee=self.worker, component=self.overtime).delete()
        self.salary.is_ordinary_wages = True
        self.salary.save()
        row = EmployeeCompensation.objects.get(employee=self.worker, component=self.salary)
        row.effective_to = D(2026, 10, 15)
        row.save()
        doubled = PayComponent.objects.create(code="OTX", name="Overtime at twice", kind=ComponentKind.EARNING,
                                              basis=ComponentBasis.OVERTIME_ORDINARY, expense_account=self.wages,
                                              sequence=16)
        self.pay(self.worker, doubled, "1")
        self.mark(8, overtime_hours=Decimal("2"))
        self.mark(20, overtime_hours=Decimal("2"))
        run = self.october()
        self.assertEqual(self.worked_out_by_the_officer(run), [
            "W1 W1: 2 h of the overtime on the register (08-10-2026 2 h, 20-10-2026 2 h) is paid nothing on their "
            f"payslip. {self.UNPAID_ADVICE}"])
        line = run.payslips.get().lines.get(component=doubled)
        self.assertEqual((line.amount, line.quantity, line.rate),
                         (Decimal("250.00"), Decimal("2.0000"), Decimal("125.0000")))

    def test_an_absence_on_a_sunday_costs_nothing(self):
        self.mark(4, AttendanceStatus.ABSENT)
        run = self.october()
        run.calculate()
        self.assertEqual(run.payslips.get().lines.get(component=self.salary).amount, Decimal("13500.00"))

    def test_a_day_rated_worker_with_a_day_unmarked_stops_the_run(self):
        self.worker.paid_by_attendance = True
        self.worker.save()
        for day in range(1, 32):
            if D(2026, 10, day).isoweekday() != 7 and day != 20:
                self.mark(day)
        self.assertEqual(unmarked_days(self.worker, *OCT), [D(2026, 10, 20)])
        run = self.october()
        with self.assertRaisesMessage(ValidationError, "1 working day(s) in this period are not marked, the first 2026-10-20"):
            run.calculate()
        self.mark(20, AttendanceStatus.ABSENT)
        run.calculate()
        self.assertEqual(run.payslips.get().lines.get(component=self.salary).amount, Decimal("13000.00"))

    def test_the_register_inside_a_posted_run_is_kept(self):
        marked = self.mark(5, AttendanceStatus.ABSENT)
        run = self.october()
        run.calculate()
        run.post()
        self.assertEqual(run.status, PayRunStatus.POSTED)
        with self.assertRaisesMessage(ValidationError, "is posted and paid on this register"):
            self.mark(6, AttendanceStatus.ABSENT)
        marked.status = AttendanceStatus.PRESENT
        with self.assertRaisesMessage(ValidationError, "is posted and paid on this register"):
            marked.save()
        with self.assertRaisesMessage(ValidationError, "is posted and paid on this register"):
            marked.delete()
        self.assertEqual(self.mark(5, AttendanceStatus.ABSENT, person=self.boss).status, AttendanceStatus.ABSENT)


PUNCHES = """employee_number,date,shift,in,out
W1,2026-10-05,,06:03,14:10
W1,2026-10-06,,06:00,
"""


class PunchFileTests(AttendanceTestCase):
    def test_a_dry_run_keeps_nothing_and_a_commit_keeps_the_whole_days(self):
        report = import_punches(PUNCHES)
        self.assertEqual((report["rows"], report["created"], report["errors"]), (2, 1, []))
        self.assertEqual([row[0] for row in report["to_enter"]], [3])
        self.assertFalse(AttendanceDay.objects.exists())
        import_punches(PUNCHES, commit=True)
        day = AttendanceDay.objects.get()
        self.assertEqual((day.on, day.status, day.time_out, day.source),
                         (D(2026, 10, 5), AttendanceStatus.PRESENT, datetime.time(14, 10), "import"))

    def test_a_bad_row_keeps_the_whole_file_out(self):
        report = import_punches(PUNCHES + "W9,2026-10-07,,06:00,14:00\n", commit=True)
        self.assertEqual(report["errors"], [(4, "employee_number", "No employee numbered 'W9'.")])
        self.assertFalse(AttendanceDay.objects.exists())

    def test_a_day_entered_by_hand_is_kept(self):
        self.mark(5, AttendanceStatus.HALF_DAY, note="Sent home ill")
        report = import_punches(PUNCHES, commit=True)
        self.assertEqual(report["created"], 0)
        self.assertEqual(len(report["kept"]), 1)
        self.assertEqual(AttendanceDay.objects.get(on=D(2026, 10, 5)).status, AttendanceStatus.HALF_DAY)


class AttendanceApiTests(AttendanceTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def as_(self, role):
        user = User.objects.create_user(role.replace(" ", "_").lower())
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_supervisor_marks_and_payroll_reads_the_gaps(self):
        self.worker.paid_by_attendance = True
        self.worker.save()
        supervisor = self.as_("Production Supervisor")
        made = supervisor.post("/api/hr/attendance/", {
            "employee": self.worker.pk, "on": "2026-10-05", "status": "present", "time_in": "06:17",
            "time_out": "14:05", "overtime_hours": "0"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        payroll = self.as_("Payroll Officer")
        [row] = payroll.get("/api/hr/attendance/unmarked/", {"start": "2026-10-05", "end": "2026-10-07"}).json()
        self.assertEqual((row["employee_number"], row["days"]), ("W1", ["2026-10-06", "2026-10-07"]))
        checked = payroll.post("/api/hr/attendance/punches/", {"text": PUNCHES}, format="json").json()
        self.assertEqual((checked["created"], checked["committed"]), (0, False))
        self.assertEqual(len(checked["kept"]), 1)
        self.assertEqual(self.as_("Warehouse Staff").get("/api/hr/attendance/").status_code, 403)


class AHandCorrectionOfAPunchedDayTests(AttendanceTestCase):
    """O304: a punched day changed by anything but the punch file is the hand's, and the next file keeps it."""

    PUNCH = "employee_number,date,shift,in,out\nW1,2026-10-07,,06:00,14:00\n"

    def test_set_to_half_a_day_in_code_it_survives_the_next_file(self):
        from .attendance import AttendanceSource, import_punches

        import_punches(self.PUNCH, commit=True)
        day = AttendanceDay.objects.get(employee=self.worker, on=D(2026, 10, 7))
        self.assertEqual(day.source, AttendanceSource.IMPORT)
        day.status = AttendanceStatus.HALF_DAY
        day.save()
        said = import_punches(self.PUNCH, commit=True)
        day.refresh_from_db()
        self.assertEqual((day.source, day.status, len(said["kept"])),
                         (AttendanceSource.MANUAL, AttendanceStatus.HALF_DAY, 1))


@tag("migration")
class PunchedDaysCorrectedByHandMigrate(TransactionTestCase):
    """
    O365: days the punch file wrote and a hand corrected before O304 kept source=import, and the next file put
    them back to present. The file writes a present day with both times and nothing else: a day marked as its
    that holds another status, one time, overtime or a note was a hand's. One with only a time changed cannot be
    told, and stays the file's.
    """

    before = [("hr", "0042_the_gratuity_ceiling_is_a_dated_figure")]
    after = [("hr", "0043_punched_days_a_hand_corrected")]

    def test_a_day_holding_what_the_file_never_writes_is_marked_as_entered(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        apps = executor.loader.project_state(self.before).apps
        now = executor.loader.project_state(executor.loader.graph.leaf_nodes()).apps
        party = now.get_model("core", "Party").objects.create(code="E", name="E")
        person = apps.get_model("hr", "Employee").objects.create(
            party_id=party.pk, employee_number="E", hire_date=datetime.date(2020, 1, 1))
        day = apps.get_model("hr", "AttendanceDay")
        nine, six = datetime.time(9), datetime.time(18)
        cases = {
            1: dict(status="present", time_in=nine, time_out=six),                       # the file's, untouched
            2: dict(status="half_day", time_in=nine, time_out=six),                      # set to half a day
            3: dict(status="absent"),                                                    # set absent
            4: dict(status="present", time_in=nine, time_out=six, overtime_hours=Decimal("2")),
            5: dict(status="present", time_in=nine, time_out=six, note="Left early, approved"),
            6: dict(status="present", time_in=nine, time_out=datetime.time(17)),         # a time only: not told
        }
        for n, values in cases.items():
            day.objects.create(employee_id=person.pk, on=datetime.date(2026, 6, n), source="import", **values)
        day.objects.create(employee_id=person.pk, on=datetime.date(2026, 6, 7), source="manual", status="present")
        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        day = executor.loader.project_state(self.after).apps.get_model("hr", "AttendanceDay")
        self.assertEqual(dict(day.objects.order_by("on").values_list("on__day", "source")),
                         {1: "import", 2: "manual", 3: "manual", 4: "manual", 5: "manual", 6: "import", 7: "manual"})
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
