"""
O734: a half-pair punch followed up until the day is entered; a submitted appraisal reopened; a hire reversed
for a no-show, the opening open again.
"""

import datetime

from django.core.exceptions import ValidationError

from apps.web.checks import CHECKS

from .appraisals import Appraisal, AppraisalStatus
from .attendance import AttendanceDay, AttendanceStatus, import_punches
from .models import Employee
from .punches import HalfPunch, open_half_punches
from .recruitment import Applicant, JobOpening, OpeningStatus, Stage
from .tests_attendance import AttendanceTestCase
from .tests_people import JUNE_1, PeopleTestCase

D = datetime.date

PUNCHES = """employee_number,date,shift,in,out
W1,2026-10-05,,06:03,14:10
W1,2026-10-06,,06:00,
"""


def morning_count(day):
    return next(check for check in CHECKS if check.key == "half_punches").count(day)


class AHalfPunchIsFollowedUpTests(AttendanceTestCase):
    def test_kept_until_the_day_is_entered_or_dismissed(self):
        import_punches(PUNCHES)
        self.assertFalse(HalfPunch.objects.exists())  # a dry run keeps nothing
        import_punches(PUNCHES, commit=True)
        punch = HalfPunch.objects.get()
        self.assertEqual((punch.on, punch.time_in, punch.time_out), (D(2026, 10, 6), datetime.time(6, 0), None))
        self.assertEqual(morning_count(D(2026, 10, 7)), 1)
        self.assertEqual(morning_count(D(2026, 10, 6)), 0)  # the day itself is not yet a day missed
        # Read again, the file says it again: still one.
        import_punches(PUNCHES, commit=True)
        self.assertEqual(HalfPunch.objects.count(), 1)
        # The day entered by hand settles it; deleted, it is open again.
        day = self.mark(6, AttendanceStatus.PRESENT, time_in=datetime.time(6, 0))
        self.assertEqual(morning_count(D(2026, 10, 7)), 0)
        day.delete()
        self.assertEqual(list(open_half_punches(D(2026, 10, 7))), [punch])
        # Dismissed with a reason, and its reverse.
        with self.assertRaisesMessage(ValidationError, "Say why"):
            punch.dismiss("")
        punch.dismiss("Card swiped by the shift supervisor for a visitor")
        self.assertEqual(morning_count(D(2026, 10, 7)), 0)
        punch.reopen()
        self.assertEqual(morning_count(D(2026, 10, 7)), 1)
        with self.assertRaisesMessage(ValidationError, "dismiss it instead"):
            punch.delete()

    def test_a_half_punch_on_a_day_entered_already_is_not_sent_to_be_entered(self):
        # hr14: the 6th entered by hand first; the file's half punch for it was listed "to enter by hand".
        self.mark(6, AttendanceStatus.PRESENT, time_in=datetime.time(6, 0), time_out=datetime.time(14, 0))
        report = import_punches(PUNCHES, commit=True)
        self.assertEqual(report["to_enter"], [])
        self.assertEqual([said for _row, said in report["kept"]],
                         [f"{self.worker} on 06-10-2026 punched in only; the day is entered already and is kept as entered."])
        # Kept all the same, settled by the day; deleted, the day is open again in the morning checks.
        self.assertEqual(morning_count(D(2026, 10, 7)), 0)
        AttendanceDay.objects.get(on=D(2026, 10, 6)).delete()
        self.assertEqual(morning_count(D(2026, 10, 7)), 1)

    def test_hr_dismisses_through_the_api_and_self_service_is_refused(self):
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        import_punches(PUNCHES, commit=True)
        punch = HalfPunch.objects.get()

        def as_(role):
            user = User.objects.create_user(role.replace(" ", "-").lower())
            user.groups.add(Group.objects.get(name=role))
            client = APIClient()
            client.force_authenticate(user)
            return client

        hr = as_("HR Admin")
        listed = hr.get("/api/hr/half-punches/", {"open": "true"})
        self.assertEqual(listed.status_code, 200, listed.content)
        self.assertEqual([row["id"] for row in listed.json()], [punch.pk])
        made = hr.post(f"/api/hr/half-punches/{punch.pk}/dismiss/", {"reason": "On leave"}, format="json")
        self.assertEqual(made.status_code, 200, made.content)
        self.assertEqual((made.json()["open"], made.json()["dismissed_reason"]), (False, "On leave"))
        self.assertEqual(hr.get("/api/hr/half-punches/", {"open": "true"}).json(), [])
        self.assertEqual(as_("Payroll Officer").post(f"/api/hr/half-punches/{punch.pk}/reopen/", {},
                                                     format="json").status_code, 200)
        self.assertEqual(as_("Employee Self Service").get("/api/hr/half-punches/").status_code, 403)
        self.assertEqual(as_("Line Manager").post(f"/api/hr/half-punches/{punch.pk}/dismiss/", {"reason": "x"},
                                                  format="json").status_code, 403)


class ASubmittedAppraisalIsReopenedTests(PeopleTestCase):
    def appraisal(self):
        return Appraisal.objects.create(employee=self.riley, reviewer=self.manager, period_start=D(2026, 1, 1),
                                        period_end=D(2026, 6, 30), rating=3, strengths="Steady")

    def test_back_to_the_reviewer_until_acknowledged(self):
        appraisal = self.appraisal()
        with self.assertRaisesMessage(ValidationError, "only a submitted appraisal is reopened"):
            appraisal.reopen("Rating typed wrong")
        appraisal.submit()
        with self.assertRaisesMessage(ValidationError, "Say why"):
            appraisal.reopen(" ")
        appraisal.reopen("Rating typed wrong")
        appraisal.refresh_from_db()
        self.assertEqual((appraisal.status, appraisal.submitted_at, appraisal.reopen_reason),
                         (AppraisalStatus.DRAFT, None, "Rating typed wrong"))
        appraisal.rating = 4
        appraisal.save()
        appraisal.submit()
        appraisal.acknowledge("Thank you")
        with self.assertRaisesMessage(ValidationError, "the person's comment answers it"):
            appraisal.reopen("Again")

    def test_its_reviewer_reopens_through_the_api_and_nobody_else(self):
        appraisal = self.appraisal()
        appraisal.submit()
        refused = self.as_(self.other.user).post(f"/api/hr/appraisals/{appraisal.pk}/reopen/", {"reason": "x"},
                                                format="json")
        self.assertIn(refused.status_code, (403, 404))
        self.assertEqual(self.as_(self.riley.user).post(f"/api/hr/appraisals/{appraisal.pk}/reopen/",
                                                        {"reason": "x"}, format="json").status_code, 403)
        made = self.as_(self.manager.user).post(f"/api/hr/appraisals/{appraisal.pk}/reopen/",
                                                {"reason": "Rating typed wrong"}, format="json")
        self.assertEqual(made.status_code, 200, made.content)
        self.assertEqual((made.json()["status"], made.json()["reopen_reason"]), ("draft", "Rating typed wrong"))


class AHireIsReversedForANoShowTests(PeopleTestCase):
    def hired(self):
        opening = JobOpening.objects.create(title="Loom operator", department=self.weaving, openings=1,
                                            opened_on=JUNE_1)
        asha = Applicant.objects.create(opening=opening, name="Asha Devi", phone="98765", applied_on=JUNE_1)
        asha.advance(Stage.OFFERED)
        employee = asha.hire("E101", hire_date=D(2026, 7, 1))
        opening.refresh_from_db()
        self.assertEqual(opening.status, OpeningStatus.FILLED)
        return opening, asha, employee

    def test_the_employee_is_taken_off_and_the_opening_open_again(self):
        opening, asha, employee = self.hired()
        with self.assertRaisesMessage(ValidationError, "Say what happened"):
            asha.no_show("")
        asha.no_show("Took another job; did not come on 1 July")
        asha.refresh_from_db()
        opening.refresh_from_db()
        self.assertEqual((asha.stage, asha.employee, asha.rejected_reason),
                         (Stage.NO_SHOW, None, "Took another job; did not come on 1 July"))
        self.assertFalse(Employee.objects.filter(employee_number="E101").exists())
        self.assertEqual((opening.status, opening.closed_on), (OpeningStatus.OPEN, None))
        with self.assertRaisesMessage(ValidationError, "only a hire is reversed"):
            asha.no_show("Again")
        with self.assertRaisesMessage(ValidationError, "the record stands"):
            asha.notes = "x"
            asha.save()
        # The opening takes the next applicant.
        bala = Applicant.objects.create(opening=opening, name="Bala", applied_on=JUNE_1)
        bala.advance(Stage.OFFERED)
        bala.hire("E101", hire_date=D(2026, 7, 8))

    def test_a_salary_row_or_a_leave_recorded_for_them_is_not_taken_off_with_them(self):
        """Review of O734: these cascade with the person, and only a protected row refused."""
        from decimal import Decimal

        from .models import EmployeeCompensation, LeavePolicy, LeaveRequest
        from .payroll import ComponentBasis, ComponentKind, PayComponent

        from apps.accounting.models import Account, AccountType

        wages = Account.objects.create(code="6990", name="Wages, no-show test", account_type=AccountType.EXPENSE)
        basic = PayComponent.objects.create(code="BASIC-N", name="Basic", kind=ComponentKind.EARNING,
                                            basis=ComponentBasis.FIXED, expense_account=wages)
        casual = LeavePolicy.objects.create(code="CL-N", name="Casual", leave_type="other", annual_days=12,
                                            allows_negative=True)
        for record in ("salary", "leave"):
            with self.subTest(record):
                opening, asha, employee = self.hired() if record == "salary" else self.hired_again()
                if record == "salary":
                    row = EmployeeCompensation.objects.create(employee=employee, component=basic,
                                                              amount=Decimal("12000"), effective_from=D(2026, 7, 1))
                else:
                    row = LeaveRequest.objects.create(employee=employee, policy=casual, start_date=D(2026, 7, 10),
                                                      end_date=D(2026, 7, 10))
                row.refresh_from_db()
                with self.assertRaisesMessage(ValidationError, f"{row} is recorded against {employee}: they joined"):
                    asha.no_show("Did not come")
                self.assertTrue(type(row).objects.filter(pk=row.pk).exists())
                asha.refresh_from_db()
                self.assertEqual(asha.stage, Stage.HIRED)

    def hired_again(self):
        opening = JobOpening.objects.create(title="Doffer", department=self.weaving, openings=1, opened_on=JUNE_1)
        bala = Applicant.objects.create(opening=opening, name="Bala", phone="98766", applied_on=JUNE_1)
        bala.advance(Stage.OFFERED)
        return opening, bala, bala.hire("E102", hire_date=D(2026, 7, 1))

    def test_someone_who_came_is_not_reversed(self):
        opening, asha, employee = self.hired()
        AttendanceDay.objects.create(employee=employee, on=D(2026, 7, 1), status=AttendanceStatus.PRESENT)
        with self.assertRaisesMessage(ValidationError, "they joined"):
            asha.no_show("Did not come")
        asha.refresh_from_db()
        opening.refresh_from_db()
        self.assertEqual((asha.stage, opening.status), (Stage.HIRED, OpeningStatus.FILLED))

    def test_hr_reverses_it_through_the_api_and_a_manager_is_refused(self):
        _opening, asha, _employee = self.hired()
        self.assertEqual(self.as_(self.manager.user).post(f"/api/hr/applicants/{asha.pk}/no-show/",
                                                          {"reason": "x"}, format="json").status_code, 403)
        made = self.as_(self.hr).post(f"/api/hr/applicants/{asha.pk}/no-show/", {"reason": "Did not come"},
                                      format="json")
        self.assertEqual(made.status_code, 200, made.content)
        self.assertEqual((made.json()["stage"], made.json()["employee"]), ("no_show", None))
