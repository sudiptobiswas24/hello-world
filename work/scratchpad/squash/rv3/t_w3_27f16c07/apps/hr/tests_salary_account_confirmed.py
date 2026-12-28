"""
Where a person's pay goes is confirmed by somebody other than whoever entered or changed it (g101), as a vendor's
bank account is (g98), by the one shared rule (core.models.ConfirmedBySomeoneElse). Without it one Payroll Officer
could put their own account number on a colleague's record, write the month's file, and the bank would pay it.
Refusals first.
"""

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.utils import timezone

from rest_framework.test import APIClient

from apps.core.permissions import MONEY_FROM_THE_PLANT

from .bank_file import SalaryTransferFile
from .pay_details import EmployeePayDetails
from .tests_pay_outputs import OutputsTestCase


class ASalaryAccountNeedsASecondPersonTests(OutputsTestCase):
    def setUp(self):
        super().setUp()
        self.people = [self.employee(code) for code in ("E1", "E2")]
        for person in self.people:
            self.pay(person, self.salary, "12000")
        self.run_ = self.june()
        self.officer, self.officer_user = self.login("Payroll Officer")
        self.controller, self.controller_user = self.login("Controller")

    def login(self, role):
        user = User.objects.create_user(role.replace(" ", "_").lower())
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client, user

    def entered(self, person, by):
        """Entered on Bank and PAN, as the screen does."""
        response = by.post("/api/hr/pay-details/", {"employee": person.pk, "account_holder": f"{person} Das",
                                                    "account_number": f"3001{person.pk:08d}", "ifsc": "SBIN0001234"},
                           format="json")
        self.assertEqual(response.status_code, 201, response.content)
        return EmployeePayDetails.objects.get(pk=response.json()["id"])

    def confirm(self, details, by, **where):
        return by.post(f"/api/hr/pay-details/{details.pk}/confirm/", {}, format="json", **where)

    def test_the_file_pays_no_account_nobody_else_confirmed_naming_whose(self):
        for person in self.people:
            self.entered(person, self.officer)
        self.confirm(EmployeePayDetails.objects.get(employee=self.people[0]), self.controller)
        with self.assertRaisesMessage(ValidationError, "The bank account of E2 is not confirmed"):
            SalaryTransferFile.prepare(self.run_)

    def test_whoever_entered_it_cannot_confirm_it_and_one_without_the_right_cannot(self):
        details = self.entered(self.people[0], self.officer)
        mine = self.confirm(details, self.officer)
        self.assertEqual(mine.status_code, 400, mine.content)
        self.assertIn("somebody else approves it", mine.content.decode())
        self.assertIn(self.confirm(details, self.as_role("HR Admin")).status_code, (403, 404))
        details.refresh_from_db()
        self.assertIsNone(details.confirmed_at)
        done = self.confirm(details, self.controller)
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual(done.json()["confirmed_by_name"], self.controller_user.get_username())
        again = self.confirm(details, self.controller)
        self.assertIn("confirmed already", again.content.decode())

    def test_a_change_to_where_the_pay_goes_takes_the_confirmation_away_and_nothing_else_does(self):
        details = self.entered(self.people[0], self.officer)
        self.confirm(details, self.controller)
        for field, value in (("pan", "ABCPD1234K"), ("skill", "skilled")):
            with self.subTest(field=field):
                self.officer.patch(f"/api/hr/pay-details/{details.pk}/", {field: value}, format="json")
                details.refresh_from_db()
                self.assertIsNotNone(details.confirmed_at)
        for field, value in (("account_number", "300199998888"), ("ifsc", "HDFC0001234"),
                             ("account_holder", "Someone Else")):
            with self.subTest(field=field):
                EmployeePayDetails.objects.filter(pk=details.pk).update(confirmed_at=timezone.now())
                changed = self.officer.patch(f"/api/hr/pay-details/{details.pk}/", {field: value}, format="json")
                self.assertEqual(changed.status_code, 200, changed.content)
                details.refresh_from_db()
                self.assertIsNone(details.confirmed_at)
        # And the one who changed it is among its authors now: someone else confirms the new account.
        self.assertEqual(self.confirm(details, self.officer).status_code, 400)

    def test_confirmed_by_the_controller_the_file_pays_it(self):
        for person in self.people:
            self.confirm(self.entered(person, self.officer), self.controller)
        self.assertEqual(SalaryTransferFile.prepare(self.run_).total, 24000)

    def test_an_account_the_controller_brought_in_is_confirmed_by_payroll(self):
        # The Controller writes no pay details on the screen; a go-live file is how they bring one in (g101).
        from apps.imports.importer import run

        report = run("employees", "employee_number,name,hire_date,account_holder,account_number,ifsc\n"
                                  "N-1,New Person,2026-01-05,New Person,300100001111,SBIN0001234\n",
                     commit=True, user=self.controller_user)
        self.assertTrue(report.committed, report.errors)
        details = EmployeePayDetails.objects.get(employee__employee_number="N-1")
        self.assertIsNone(details.confirmed_at)
        self.assertEqual(self.confirm(details, self.controller).status_code, 400)
        self.assertEqual(self.confirm(details, self.officer).status_code, 200)

    def test_outside_the_plant_an_account_is_read_and_not_confirmed(self):
        details = self.entered(self.people[0], self.officer)
        with override_settings(PLANT_NETWORKS=["10.20.0.0/16"]):
            outside = {"REMOTE_ADDR": "203.0.113.5"}
            refused = self.confirm(details, self.controller, **outside)
            self.assertEqual((refused.status_code, refused.json()["detail"]), (403, MONEY_FROM_THE_PLANT))
            self.assertEqual(self.confirm(details, self.controller, REMOTE_ADDR="10.20.4.7").status_code, 200)

    def test_the_model_refuses_one_without_the_right_whatever_reaches_it(self):
        details = self.entered(self.people[0], self.officer)
        _client, hr_admin = self.login("HR Admin")
        with self.assertRaisesMessage(ValidationError, "is for someone who may"):
            details.confirm(hr_admin)

    def test_go_live_check_names_salary_accounts_nobody_confirmed(self):
        from io import StringIO

        from django.core.management import CommandError, call_command

        details = self.entered(self.people[0], self.officer)
        out = StringIO()
        try:
            call_command("go_live_check", stdout=out)
        except CommandError:
            pass
        self.assertIn("WARN  Salary accounts not confirmed: 1 people's", out.getvalue())
        self.confirm(details, self.controller)
        out = StringIO()
        try:
            call_command("go_live_check", stdout=out)
        except CommandError:
            pass
        self.assertNotIn("Salary accounts not confirmed", out.getvalue())
