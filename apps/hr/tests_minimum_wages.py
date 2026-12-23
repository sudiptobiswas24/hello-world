"""
L33: every wage against the minimum wage. Figures from calc_w1-hr/l33_minimum_wage.py: 9,000 basic and 1,000 VDA,
10,000 a month in WB for the test's employment, unskilled; 384.62 a day over 26 days.
"""
import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.models import Party

from .contract_labour import ContractWorker, LabourContractor
from .models import LeavePolicy, LeaveRequest, LeaveType
from .pay_details import EmployeePayDetails
from .statutory import MinimumWage, Skill
from .tests_payroll import PayrollTestCase

D = Decimal


class MinimumWageTestCase(PayrollTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        controller = User.objects.create_user("controller-l33")
        controller.groups.add(Group.objects.get(name="Controller"))
        MinimumWage.objects.create(state="WB", employment="Sacks", skill=Skill.UNSKILLED,
                                   effective_from=datetime.date(2026, 1, 1), basic=D("9000"), vda=D("1000"),
                                   source="test").confirm(controller)
        self.salary.is_ordinary_wages = True
        self.salary.save()

    def scheduled(self, code, amount, **kwargs):
        person = self.employee(code, work_state="WB", **kwargs)
        EmployeePayDetails.objects.create(employee=person, scheduled_employment="Sacks", skill=Skill.UNSKILLED)
        self.pay(person, self.salary, amount)
        return person


class APayslipBelowTheMinimumTests(MinimumWageTestCase):
    def test_it_is_refused_at_post_with_the_shortfall_named(self):
        self.scheduled("W1", "9500")
        run = self.pay_run()
        run.calculate()
        with self.assertRaisesMessage(ValidationError, "short by 500"):
            run.post()

    def test_at_the_minimum_it_posts(self):
        self.scheduled("W2", "10000")
        run = self.pay_run()
        run.calculate()
        run.post()

    def test_a_month_cut_by_unpaid_leave_is_held_to_the_days_paid(self):
        # 17 of June's 22 days paid: the minimum is 7,727.27; 9,500 pays 7,340.91, short by 386.36.
        unpaid = LeavePolicy.objects.create(code="LWP", name="Unpaid", leave_type="unpaid", allows_negative=True,
                                            is_paid=False)
        boss = self.employee("B3")
        person = self.scheduled("W3", "9500", manager=boss)
        LeaveRequest.objects.create(employee=person, policy=unpaid, leave_type=LeaveType.UNPAID,
                                    start_date=datetime.date(2026, 6, 8),
                                    end_date=datetime.date(2026, 6, 12)).approve(by=boss)
        run = self.pay_run()
        run.calculate()
        with self.assertRaisesMessage(ValidationError, "short by 386.36"):
            run.post()

    def test_someone_under_no_notification_is_not_held_to_one(self):
        self.pay(self.employee("W4"), self.salary, "5000")
        run = self.pay_run()
        run.calculate()
        run.post()


class AContractWorkersDailyWageTests(MinimumWageTestCase):
    def worker(self, wage):
        party = Party.objects.create(code=f"LC-{wage}", name=f"Contractor {wage}")
        contractor = LabourContractor.objects.create(
            party=party, licence_number="L1", licence_valid_to=datetime.date(2030, 3, 31), work_nature="Loading",
            max_workers=5)
        return ContractWorker(contractor=contractor, name="Gopal", gender="male", daily_wage=D(wage),
                              joined_on=datetime.date(2026, 6, 1), work_state="WB", scheduled_employment="Sacks",
                              skill=Skill.UNSKILLED)

    def test_below_the_days_minimum_it_is_refused_and_at_it_it_stands(self):
        with self.assertRaisesMessage(ValidationError, "short by 4.62"):
            self.worker("380").save()
        worker = self.worker("384.62")
        worker.save()
        # A wage lowered under it later is refused the same way.
        worker.daily_wage = D("300")
        with self.assertRaisesMessage(ValidationError, "short by 84.62"):
            worker.save()

    def test_a_revision_that_leaves_a_wage_short_is_listed(self):
        worker = self.worker("384.62")
        worker.save()
        controller = User.objects.get(username="controller-l33")
        MinimumWage.objects.create(state="WB", employment="Sacks", skill=Skill.UNSKILLED,
                                   effective_from=datetime.date(2026, 7, 1), basic=D("9000"), vda=D("1260"),
                                   source="test").confirm(controller)
        hr = User.objects.create_user("hr-l33")
        hr.groups.add(Group.objects.get(name="HR Admin"))
        client = APIClient()
        client.force_authenticate(hr)
        rows = client.get("/api/hr/contract-workers/?below_minimum=true").json()
        rows = rows["results"] if isinstance(rows, dict) else rows
        self.assertEqual([row["id"] for row in rows], [worker.pk])
