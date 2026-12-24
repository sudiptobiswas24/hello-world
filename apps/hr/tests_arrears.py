"""
O720: a pay revision dated back into paid months. Figures from calc_w1-hr/o720_arrears.py: SAL 4,400 revised to
5,500 from 1 March 2026, keyed in after March, April and May were paid.
"""
import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from .arrears import ArrearsMonth, PayRevision
from .models import EmployeeCompensation, PayRun
from .tests_payroll import PayrollTestCase

D = Decimal


def month(year, number):
    start = datetime.date(year, number, 1)
    end = (start + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
    return start, end


class ArrearsTestCase(PayrollTestCase):
    def setUp(self):
        super().setUp()
        self.person = self.employee("R1")
        self.old = self.pay(self.person, self.salary, "4400")
        self.paid = [self.posted(2026, number) for number in (3, 4, 5)]

    def posted(self, year, number):
        start, end = month(year, number)
        run = PayRun.objects.create(period_start=start, period_end=end, pay_date=end, name=f"{start:%b}")
        run.calculate()
        run.post()
        return run

    def june(self):
        run = self.pay_run()
        run.calculate()
        return run

    def revise(self, **kwargs):
        return PayRevision.objects.create(employee=self.person, component=self.salary, amount=D("5500"),
                                          effective_from=kwargs.pop("since", datetime.date(2026, 3, 1)), **kwargs)


class ARevisionIntoPaidMonthsTests(ArrearsTestCase):
    def test_it_is_a_new_rate_from_its_day_and_each_paid_month_owes_its_difference(self):
        revision = self.revise()
        self.old.refresh_from_db()
        self.assertEqual(self.old.effective_to, datetime.date(2026, 2, 28))
        self.assertEqual(revision.new_rate.effective_from, datetime.date(2026, 3, 1))
        self.assertEqual([(m.period_start.month, m.paid, m.due, m.arrears, m.tax_year)
                          for m in revision.months.all()],
                         [(3, D("4400.00"), D("5500.00"), D("1100.00"), 2025),
                          (4, D("4400.00"), D("5500.00"), D("1100.00"), 2026),
                          (5, D("4400.00"), D("5500.00"), D("1100.00"), 2026)])

    def test_the_next_run_pays_the_arrears_and_posting_it_settles_them(self):
        revision = self.revise()
        run = self.june()
        slip = run.payslips.get()
        self.assertEqual(slip.gross(), D("8800.00"))
        self.assertEqual(sorted(line.description for line in slip.lines.all()),
                         ["Salary", "Salary, arrears Apr 2026", "Salary, arrears Mar 2026",
                          "Salary, arrears May 2026"])
        run.post()
        self.assertEqual([m.received_in() for m in revision.months.all()], [2026, 2026, 2026])
        # Paid once: July pays the new rate and no arrears.
        july = self.pay_run(*month(2026, 7), pay_date=datetime.date(2026, 7, 31))
        july.calculate()
        self.assertEqual(july.payslips.get().gross(), D("5500.00"))
        # A month whose arrears are paid is not voided under them, or it is paid twice.
        with self.assertRaisesMessage(ValidationError, "void that run first"):
            self.paid[1].void()
        with self.assertRaisesMessage(ValidationError, "has paid this revision's arrears"):
            revision.withdraw()

    def test_withdrawn_before_the_next_run_posts_the_arrears_go(self):
        revision = self.revise()
        run = self.june()
        revision.withdraw()
        self.old.refresh_from_db()
        self.assertIsNone(self.old.effective_to)
        self.assertFalse(EmployeeCompensation.objects.filter(effective_from=datetime.date(2026, 3, 1)).exists())
        # Calculated with them, the run is refused until worked out again.
        with self.assertRaises(ValidationError):
            run.post()
        run.calculate()
        self.assertEqual(run.payslips.get().gross(), D("4400.00"))
        run.post()
        self.assertFalse(ArrearsMonth.objects.filter(paid_on__isnull=False).exists())

    def test_what_a_revision_is_not(self):
        with self.assertRaisesMessage(ValidationError, "is not above"):
            PayRevision.objects.create(employee=self.person, component=self.salary, amount=D("4000"),
                                       effective_from=datetime.date(2026, 3, 1))
        with self.assertRaisesMessage(ValidationError, "starts on its first day"):
            self.revise(since=datetime.date(2026, 4, 16))
        with self.assertRaisesMessage(ValidationError, "not a fixed earning"):
            PayRevision.objects.create(employee=self.person, component=self.tax, amount=D("5"),
                                       effective_from=datetime.date(2026, 3, 1))
        revision = self.revise()
        revision.amount = D("6000")
        with self.assertRaisesMessage(ValidationError, "not edited"):
            revision.save()
        with self.assertRaisesMessage(ValidationError, "withdrawn, not deleted"):
            revision.delete()


class ThePayrollOfficerRevisesThroughTheApiTests(ArrearsTestCase):
    def test_entered_read_and_withdrawn_as_the_role(self):
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("payroll")
        user.groups.add(Group.objects.get(name="Payroll Officer"))
        client = APIClient()
        client.force_authenticate(user)
        # hr10: the form's component list is what a revision can revise, an open rate somebody is paid. BON is a
        # fixed earning nobody is paid; offered, it was refused once chosen ("has no open BON rate").
        offered = client.get("/api/hr/pay-components/", {"basis": "fixed", "kind": "earning", "revisable": "true"})
        self.assertEqual([row["code"] for row in offered.json()], ["SAL"])
        answer = client.post("/api/hr/pay-revisions/", {
            "employee": self.person.pk, "component": self.bonus.pk, "amount": "500", "effective_from": "2026-03-01"},
            format="json")
        self.assertEqual(answer.status_code, 400)
        answer = client.post("/api/hr/pay-revisions/", {
            "employee": self.person.pk, "component": self.salary.pk, "amount": "5500",
            "effective_from": "2026-03-01"}, format="json")
        self.assertEqual(answer.status_code, 201, answer.content)
        body = answer.json()
        self.assertEqual([(m["tax_year"], m["arrears"]) for m in body["months"]],
                         [(2025, "1100.00"), (2026, "1100.00"), (2026, "1100.00")])
        answer = client.post(f"/api/hr/pay-revisions/{body['id']}/withdraw/")
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertIsNotNone(answer.json()["withdrawn_at"])
        own = User.objects.create_user("self")
        own.groups.add(Group.objects.get(name="Employee Self Service"))
        client.force_authenticate(own)
        self.assertEqual(client.get("/api/hr/pay-revisions/").status_code, 403)


class ASecondRevisionBuildsOnTheFirstTests(ArrearsTestCase):
    """
    Review of O720: a second revision entered before the first one's arrears are paid. Figures from
    calc_w1-hr/review_arrears.py: 4,400 to 5,500 from 1 March, then to 6,000 from 1 April.
    """

    def test_its_months_count_what_the_first_already_owes_them(self):
        first = self.revise()
        second = PayRevision.objects.create(
            employee=self.person, component=self.salary, amount=D("6000"), effective_from=datetime.date(2026, 4, 1))
        self.assertEqual([(m.period_start.month, m.paid, m.due, m.arrears) for m in second.months.all()],
                         [(4, D("5500.00"), D("6000.00"), D("500.00")), (5, D("5500.00"), D("6000.00"), D("500.00"))])
        slip = self.june().payslips.get()
        self.assertEqual(slip.gross(), D("10300.00"))
        # The first stands under the second: withdrawn, the second's months would be short of it.
        with self.assertRaisesMessage(ValidationError, "withdraw it first"):
            first.withdraw()
        second.withdraw()
        first.withdraw()

    def test_a_month_paid_at_the_first_rate_with_its_arrears_owes_only_the_step(self):
        self.revise()
        june = self.june()
        june.post()
        second = PayRevision.objects.create(employee=self.person, component=self.salary, amount=D("6000"),
                                            effective_from=datetime.date(2026, 4, 1))
        self.assertEqual([(m.period_start.month, m.arrears) for m in second.months.all()],
                         [(4, D("500.00")), (5, D("500.00")), (6, D("500.00"))])
        july = self.pay_run(*month(2026, 7), pay_date=datetime.date(2026, 7, 31))
        july.calculate()
        self.assertEqual(july.payslips.get().gross(), D("7500.00"))


class ARevisionWhoseNewRateWasPaidStandsTests(ArrearsTestCase):
    def test_it_is_not_withdrawn_once_a_posted_run_paid_its_new_rate(self):
        revision = self.revise(since=datetime.date(2026, 6, 1))
        self.assertFalse(revision.months.exists())
        june = self.june()
        june.post()
        self.assertEqual(june.payslips.get().gross(), D("5500.00"))
        with self.assertRaisesMessage(ValidationError, "has been paid on"):
            revision.withdraw()
        revision.refresh_from_db()
        self.assertIsNone(revision.withdrawn_at)
        # Voided, the run no longer paid it, and the revision can go.
        june.void()
        revision.withdraw()
        self.old.refresh_from_db()
        self.assertIsNone(self.old.effective_to)
