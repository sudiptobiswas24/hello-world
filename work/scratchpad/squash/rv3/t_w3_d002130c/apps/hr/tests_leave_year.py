"""
O719: leave policies and allowances made on the screens, and the leave year's end with its reverse. Figures from
calc_w1-hr/o719_year_end.py: EL grants 18 a year and carries at most 10.
"""
import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.models import Party, PartyRole, PartyRoleAssignment

from .leave_year import LeaveYearClose
from .models import (Employee, LeaveEntitlement, LeavePolicy, LeaveRequest, LeaveStatus, LeaveType, PayRun,
                     leave_balance)
from .tests_payroll import PayrollTestCase

D = Decimal


class LeaveYearTestCase(TestCase):
    def setUp(self):
        call_command("setup_roles", verbosity=0)
        self.year = timezone.localdate().year - 1  # ended, whatever day the suite runs
        self.policy = LeavePolicy.objects.create(code="EL", name="Earned leave", leave_type="vacation",
                                                 annual_days=D("18"), carry_over_limit=D("10"))
        self.boss = self.employee("BOSS", datetime.date(2020, 1, 1))
        self.asha = self.employee("ASHA", datetime.date(2020, 1, 1))
        self.bimal = self.employee("BIMAL", datetime.date(2020, 1, 1))
        self.chitra = self.employee("CHITRA", datetime.date(self.year, 7, 1))
        self.taken(self.asha, self.year, 5)
        self.taken(self.bimal, self.year, 15)
        self.taken(self.boss, self.year, 18)

    def employee(self, code, hire):
        party = Party.objects.create(code=f"P-{code}", name=code)
        PartyRoleAssignment.objects.create(party=party, role=PartyRole.EMPLOYEE)
        return Employee.objects.create(party=party, employee_number=code, hire_date=hire,
                                       manager=getattr(self, "boss", None))

    def taken(self, person, year, days, month=3):
        """Approved leave of `days`, recorded as its fact (days_taken) so the figure is the test's, not a calendar's."""
        request = LeaveRequest.objects.create(employee=person, policy=self.policy, leave_type=LeaveType.VACATION,
                                              start_date=datetime.date(year, month, 2),
                                              end_date=datetime.date(year, month, 2))
        LeaveRequest.objects.filter(pk=request.pk).update(status=LeaveStatus.APPROVED, days_taken=D(days))
        return request

    def as_(self, role):
        user = User.objects.create_user(f"{role.replace(' ', '_')}-{User.objects.count()}")
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client


class PoliciesAreMadeOnTheScreensTests(LeaveYearTestCase):
    def test_hr_makes_a_policy_and_an_allowance_through_the_api(self):
        hr = self.as_("HR Admin")
        answer = hr.post("/api/hr/leave-policies/", {
            "code": "ML", "name": "Maternity", "leave_type": "maternity", "annual_days": "182",
            "carry_over_limit": "0", "is_paid": True}, format="json")
        self.assertEqual(answer.status_code, 201, answer.content)
        policy = LeavePolicy.objects.get(code="ML")
        answer = hr.post("/api/hr/leave-entitlements/", {
            "employee": self.asha.pk, "policy": policy.pk, "year": self.year + 1, "days": "84"}, format="json")
        self.assertEqual(answer.status_code, 201, answer.content)
        answer = hr.patch(f"/api/hr/leave-policies/{policy.pk}/", {"annual_days": "180"}, format="json")
        self.assertEqual(answer.status_code, 200, answer.content)

    def test_self_service_reads_the_policies_and_makes_none(self):
        own = self.as_("Employee Self Service")
        self.assertEqual(own.get("/api/hr/leave-policies/").status_code, 200)
        self.assertEqual(own.post("/api/hr/leave-policies/", {"code": "X", "name": "X", "leave_type": "other"},
                                  format="json").status_code, 403)
        self.assertEqual(own.post("/api/hr/leave-year-closes/", {"policy": self.policy.pk, "year": self.year},
                                  format="json").status_code, 403)

    def test_esi_benefit_is_not_paid_by_the_plant_and_half_pay_is_paid(self):
        with self.assertRaisesMessage(ValidationError, "paid by ESIC"):
            LeavePolicy.objects.create(code="ESI", name="ESI", leave_type="esi", is_paid=True)
        with self.assertRaisesMessage(ValidationError, "mark it paid"):
            LeavePolicy.objects.create(code="HP", name="Half pay", leave_type="half_pay", is_paid=False)


class TheYearEndCarriesAndLapsesTests(LeaveYearTestCase):
    def close(self):
        answer = self.as_("HR Admin").post("/api/hr/leave-year-closes/", {"policy": self.policy.pk,
                                                                          "year": self.year}, format="json")
        self.assertEqual(answer.status_code, 201, answer.content)
        return answer.json()

    def test_each_balance_carries_up_to_the_limit_and_the_rest_lapses(self):
        lines = {line["employee_name"]: line for line in self.close()["lines"]}
        self.assertEqual({name: (line["balance"], line["carried"], line["lapsed"]) for name, line in lines.items()}, {
            "ASHA": ("13.00", "10.00", "3.00"), "BIMAL": ("3.00", "3.00", "0.00"),
            "CHITRA": ("9.07", "9.07", "0.00"), "BOSS": ("0.00", "0.00", "0.00")})
        next_year = self.year + 1
        end = datetime.date(next_year, 12, 31)
        self.assertEqual([leave_balance(person, self.policy, next_year, as_of=end)
                          for person in (self.asha, self.bimal, self.chitra, self.boss)],
                         [D("28.00"), D("21.00"), D("27.07"), D("18.00")])
        # Nothing to carry, no row: the policy still answers for the boss's year.
        self.assertFalse(LeaveEntitlement.objects.filter(employee=self.boss).exists())

    def test_a_year_not_ended_waiting_or_closed_already_is_refused(self):
        with self.assertRaisesMessage(ValidationError, "has not ended"):
            LeaveYearClose.close(self.policy, self.year + 1)
        waiting = LeaveRequest.objects.create(employee=self.asha, policy=self.policy, leave_type=LeaveType.VACATION,
                                              start_date=datetime.date(self.year, 9, 1),
                                              end_date=datetime.date(self.year, 9, 1))
        with self.assertRaisesMessage(ValidationError, "waits for a decision"):
            LeaveYearClose.close(self.policy, self.year)
        waiting.delete()
        self.close()
        with self.assertRaisesMessage(ValidationError, "already closed"):
            LeaveYearClose.close(self.policy, self.year)

    def test_a_closed_years_leave_and_allowances_stand(self):
        self.close()
        with self.assertRaisesMessage(ValidationError, "is closed"):
            LeaveRequest.objects.create(employee=self.asha, policy=self.policy, leave_type=LeaveType.VACATION,
                                        start_date=datetime.date(self.year, 11, 2),
                                        end_date=datetime.date(self.year, 11, 2))
        with self.assertRaisesMessage(ValidationError, "is closed"):
            LeaveEntitlement.objects.create(employee=self.asha, policy=self.policy, year=self.year, days=D("30"))
        # hr7: each sentence ends where its caller's words end; "...to change its allowances it." had one "it" too many.
        answer = self.as_("HR Admin").post("/api/hr/leave-entitlements/", {
            "employee": self.asha.pk, "policy": self.policy.pk, "year": self.year, "days": "11"}, format="json")
        self.assertEqual(answer.status_code, 400)
        self.assertTrue(str(answer.json()).endswith(
            f"Reopen {self.year} under Leave year ends to change its allowances.']"), answer.json())
        with self.assertRaisesMessage(ValidationError, f"Reopen {self.year} under Leave year ends to change leave in it."):
            LeaveRequest.objects.create(employee=self.asha, policy=self.policy, leave_type=LeaveType.VACATION,
                                        start_date=datetime.date(self.year, 11, 3),
                                        end_date=datetime.date(self.year, 11, 3))
        carry = LeaveEntitlement.objects.get(employee=self.asha, policy=self.policy, year=self.year + 1)
        answer = self.as_("HR Admin").patch(f"/api/hr/leave-entitlements/{carry.pk}/", {"carried_over": "4"},
                                            format="json")
        self.assertEqual(answer.status_code, 400)
        self.assertIn("change the carry", str(answer.json()))
        with self.assertRaisesMessage(ValidationError, "change the carry"):
            carry.delete()
        # The year's own days of the next year are still HR's to set.
        carry.days = D("20")
        carry.save()
        with self.assertRaisesMessage(ValidationError, "reopen it instead"):
            LeaveYearClose.objects.get().delete()

    def test_reopening_puts_back_what_stood_before(self):
        kept = LeaveEntitlement.objects.create(employee=self.bimal, policy=self.policy, year=self.year + 1,
                                               days=D("20"), carried_over=D("1"))
        close = self.close()
        kept.refresh_from_db()
        self.assertEqual(kept.carried_over, D("3.00"))
        answer = self.as_("HR Admin").post(f"/api/hr/leave-year-closes/{close['id']}/reopen/")
        self.assertEqual(answer.status_code, 200, answer.content)
        kept.refresh_from_db()
        self.assertEqual(kept.carried_over, D("1.00"))
        self.assertFalse(LeaveEntitlement.objects.filter(employee__in=(self.asha, self.chitra)).exists())
        # Open again: the year's leave may be changed, and closed again at the same figures.
        self.taken(self.asha, self.year, 1, month=4)
        again = LeaveYearClose.close(self.policy, self.year)
        self.assertEqual(again.lines.get(employee=self.asha).carried, D("10.00"))
        self.assertEqual(again.lines.get(employee=self.asha).lapsed, D("2.00"))

    def test_reopening_is_refused_once_the_carry_is_spent(self):
        close = self.close()
        self.taken(self.asha, self.year + 1, 20)
        answer = self.as_("HR Admin").post(f"/api/hr/leave-year-closes/{close['id']}/reopen/")
        self.assertEqual(answer.status_code, 400)
        self.assertIn("leaves -2", str(answer.json()))
        self.assertIsNone(LeaveYearClose.objects.get().reopened_at)

    def test_the_payroll_officer_reads_and_does_not_close(self):
        payroll = self.as_("Payroll Officer")
        self.assertEqual(payroll.get("/api/hr/leave-year-closes/").status_code, 200)
        self.assertEqual(payroll.post("/api/hr/leave-year-closes/", {"policy": self.policy.pk, "year": self.year},
                                      format="json").status_code, 403)


class HalfPayLeaveTests(PayrollTestCase):
    def test_half_of_each_day_is_not_paid_and_the_days_stay_wage_days(self):
        # calc_w1-hr/o719_year_end.py: 4,400 x (22 - 5/2) / 22 = 3,900.00; no NCP days.
        policy = LeavePolicy.objects.create(code="HP", name="Half pay", leave_type="half_pay",
                                            annual_days=D("20"), is_paid=True)
        boss = self.employee("H2")
        person = self.employee("H1", manager=boss)
        self.pay(person, self.salary, "4400")
        LeaveRequest.objects.create(employee=person, policy=policy, leave_type=LeaveType.HALF_PAY,
                                    start_date=datetime.date(2026, 6, 8),
                                    end_date=datetime.date(2026, 6, 12)).approve(by=boss)
        run = self.pay_run()
        run.calculate()
        slip = run.payslips.get()
        self.assertEqual(slip.gross(), D("3900.00"))
        self.assertEqual(slip.kept_ncp_days, D("0"))
