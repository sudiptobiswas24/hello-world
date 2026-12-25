"""
The leaver's full-and-final settlement (L34). Figures from /home/user/work/calc_w1-hr/l34_settlement.py.

K: hired 1 Jun 2019, basic 12,000 + DA 3,000, resigns with 25 of 30 days' notice served, leaves Monday 30 Nov 2026.
   Earned leave 15 a year: 13.73 earned to 30 Nov, 5 taken, 8.73 encashed at 15,000/26: 5,036.54.
   Notice short 5 days at 15,000/30: 2,500.00 recovered. Gratuity 7 years: 60,576.92.
   Bonus, October and November at 7,000 counted: 1,166.20 owed at 8.33%, 1,166.20 accrued.
   An advance of 5,000 recovered from December: the settlement takes 3,702.74, what is left after the notice;
   1,297.26 stays owed. Net 60,576.92, gratuity alone. Due Wednesday 2 Dec.
   Short notice given by the employer instead: notice pay 2,500.00, all 5,000 recovered, net 64,279.66.
H: 2,00,000 a month, a previous employer's 15,00,000 salary and 1,00,000 tax this year. November's final slip
   deducts 30,000. Terminated by the employer, notice short 15 days: 1,00,000; leave 13.73 days, 1,05,615.38, all
   exempt; tax on the whole 20,800; gratuity 8,07,692.31; net 9,92,507.69.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from rest_framework.test import APIClient

from apps.accounting.models import Account, AccountType, JournalLine

from .advances import SalaryAdvance
from .bonus import bonus_statement
from .gratuity import GratuityPayout, LeavingReason
from .models import LeaveEntitlement, LeavePolicy, LeaveRequest, LeaveStatus, LeaveType
from .pay_details import EmployeePayDetails
from .payroll import ComponentBasis, ComponentKind, EmployeeCompensation, PayComponent, PayRun, Rounding, \
    Statutory, _deducted
from .salary_tax import EmployeeTaxYear, SalaryTaxSchedule
from .settlement import FullAndFinalSettlement, NoticeBy
from .statutory import BONUS_CEILING, FigureKind, MinimumWage, Skill, StatutoryFigure
from .tests_gratuity import GratuityTestCase
from .tests_salary_tax import NEW, OLD, YEAR

D = datetime.date
M = Decimal
LEFT = D(2026, 11, 30)


class SettlementTestCase(GratuityTestCase):
    def setUp(self):
        super().setUp()
        acc = lambda code, name, kind: Account.objects.create(code=code, name=name, account_type=kind)  # noqa: E731
        self.recovered = acc("4950", "Notice pay recovered", AccountType.INCOME)
        self.receivable = acc("1300", "Advances to staff", AccountType.ASSET)
        self.bonus_payable = acc("2450", "Bonus payable", AccountType.LIABILITY)
        self.bonus_expense = acc("6110", "Bonus", AccountType.EXPENSE)
        self.tds_payable = acc("2480", "TDS on salary payable", AccountType.LIABILITY)
        component = lambda code, kind, **more: PayComponent.objects.create(  # noqa: E731
            code=code, name=code, kind=kind, basis=ComponentBasis.FIXED, **more)
        component("LEAVE-ENC", ComponentKind.EARNING, expense_account=self.wages, sequence=45)
        component("NOTICE-PAY", ComponentKind.EARNING, expense_account=self.wages, sequence=46)
        component("NOTICE-REC", ComponentKind.DEDUCTION, liability_account=self.recovered, sequence=850)
        self.adv = component("ADV", ComponentKind.DEDUCTION, liability_account=self.receivable, sequence=700)
        self.bonus = PayComponent.objects.create(
            code="BONUS", name="Statutory bonus, accrued", kind=ComponentKind.EMPLOYER_COST,
            basis=ComponentBasis.PERCENT_OF_GROSS, expense_account=self.bonus_expense,
            liability_account=self.bonus_payable, sequence=110, rounding=Rounding.PAISA, ceiling_figure=BONUS_CEILING)
        self.bonus.base_components.set([self.basic, self.da])
        self.bonus.coverage_components.set([self.basic, self.da])
        PayComponent.objects.create(
            code="TDS", name="Income tax on salary (TDS)", kind=ComponentKind.DEDUCTION,
            basis=ComponentBasis.SALARY_TAX, statutory=Statutory.TDS, rounding=Rounding.RUPEE, sequence=900,
            liability_account=self.tds_payable)
        self.controller = User.objects.create_user("settlement-controller")
        for figures in (NEW, OLD):
            SalaryTaxSchedule.objects.create(effective_from=YEAR, **figures).confirm(self.controller)
        for kind, value in ((FigureKind.BONUS_FLOOR, "7000"), (FigureKind.BONUS_ELIGIBILITY, "21000"),
                            (FigureKind.BONUS_MINIMUM_PERCENT, "8.33"), (FigureKind.BONUS_MAXIMUM_PERCENT, "20"),
                            (FigureKind.LEAVE_ENCASHMENT_EXEMPTION, "2500000")):
            StatutoryFigure.objects.create(kind=kind, effective_from=D(2023, 4, 1), value=M(value),
                                           source="test").confirm(self.controller)
        MinimumWage.objects.create(state="WB", employment="Sacks", skill=Skill.UNSKILLED, effective_from=D(2025, 4, 1),
                                   basic=M("6500"), source="test").confirm(self.controller)
        self.el = LeavePolicy.objects.create(code="EL", name="Earned leave", leave_type="vacation",
                                             annual_days=M("15"))

    def k(self):
        """K, with October's and November's runs posted, five days of leave taken and an advance from December."""
        person = self.person("K", D(2019, 6, 1))
        person.work_state = "WB"
        person.save()
        EmployeePayDetails.objects.create(employee=person, scheduled_employment="Sacks", skill=Skill.UNSKILLED,
                                          pan="ABCDE1234F")
        EmployeeCompensation.objects.create(employee=person, component=self.bonus, amount=M("8.33"),
                                            effective_from=D(2019, 6, 1))
        leave = LeaveRequest.objects.create(employee=person, policy=self.el, leave_type=LeaveType.VACATION,
                                            start_date=D(2026, 3, 2), end_date=D(2026, 3, 6))
        LeaveRequest.objects.filter(pk=leave.pk).update(status=LeaveStatus.APPROVED, days_taken=M("5"))
        self.advance = SalaryAdvance.objects.create(
            employee=person, payment=self.money(person, "5000", account=self.receivable, day=D(2026, 11, 16)),
            component=self.adv, amount=M("5000"), instalment=M("1000"), recover_from=D(2026, 12, 1))
        person.terminate(LEFT)
        self.october = self.month(2026, 10, person)
        self.november = self.month(2026, 11, person)
        return person

    def month(self, year, month, *people):
        start = D(year, month, 1)
        end = (start + datetime.timedelta(days=32)).replace(day=1) - datetime.timedelta(days=1)
        run = PayRun.objects.create(period_start=start, period_end=end, pay_date=end)
        run.calculate(employees=list(people))
        run.post()
        return run

    def settle(self, person, by=NoticeBy.EMPLOYEE, reason=LeavingReason.RESIGNATION, given=D(2026, 11, 6), **more):
        return FullAndFinalSettlement.objects.create(employee=person, reason=reason, notice_required_days=30,
                                                     notice_given_on=given, notice_by=by, **more)

    def as_role(self, role):
        user = User.objects.create_user(f"{role.replace(' ', '-').lower()}-{User.objects.count()}")
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client


class TheRefusalsTests(SettlementTestCase):
    def test_someone_still_working_is_not_settled(self):
        person = self.person("W", D(2019, 6, 1))
        with self.assertRaisesMessage(ValidationError, "has not left"):
            self.settle(person)

    def test_the_last_salary_is_posted_first(self):
        person = self.person("N", D(2019, 6, 1), left=LEFT)
        self.month(2026, 10, person)
        with self.assertRaisesMessage(ValidationError, "work out and post their last salary first"):
            self.settle(person)

    def test_one_settlement_stands_at_a_time(self):
        person = self.k()
        self.settle(person)
        with self.assertRaisesMessage(ValidationError, "stands. Void it before settling"):
            self.settle(person)

    def test_what_it_was_worked_out_on_is_not_changed_under_it(self):
        person = self.k()
        settlement = self.settle(person)
        with self.assertRaisesMessage(ValidationError, "moving their leaving date is refused"):
            person.termination_date = D(2026, 11, 27)
            person.save()
        person.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "Void it first"):
            self.november.void()
        with self.assertRaisesMessage(ValidationError, "a change to their leave is refused"):
            LeaveRequest.objects.create(employee=person, policy=self.el, leave_type=LeaveType.VACATION,
                                        start_date=D(2026, 11, 2), end_date=D(2026, 11, 3))
        with self.assertRaisesMessage(ValidationError, "a change to their leave allowance is refused"):
            LeaveEntitlement.objects.create(employee=person, policy=self.el, year=2026, days=M("20"))
        with self.assertRaisesMessage(ValidationError, "recovered 3702.74"):
            self.advance.void()
        with self.assertRaisesMessage(ValidationError, "gratuity, 60576.92"):
            self.pay(person, self.money(person, "60576.92"))
        settlement.void()
        self.november.void()  # and once it is voided, each goes through

    def test_posted_is_neither_edited_nor_deleted(self):
        settlement = self.settle(self.k())
        with self.assertRaisesMessage(ValidationError, "void it and settle again"):
            settlement.save()
        with self.assertRaisesMessage(ValidationError, "void it instead"):
            settlement.delete()


class TheFiguresTests(SettlementTestCase):
    def test_k_resigns_short_and_owes_an_advance(self):
        person = self.k()
        settlement = self.settle(person)
        self.assertEqual(
            (settlement.leave_days, settlement.leave_encashment, settlement.notice_short_days,
             settlement.notice_owed, settlement.notice_recovery, settlement.notice_pay, settlement.gratuity_years,
             settlement.gratuity, settlement.bonus, settlement.bonus_accrued, settlement.tds, settlement.net,
             settlement.due_on),
            (M("8.73"), M("5036.54"), 5, M("2500.00"), M("2500.00"), M("0.00"), 7, M("60576.92"), M("1166.20"),
             M("1166.20"), M("0"), M("60576.92"), D(2026, 12, 2)))
        self.assertEqual([(row.advance, row.amount) for row in settlement.recoveries.all()],
                         [(self.advance, M("3702.74"))])
        self.assertEqual(self.advance.balance(), M("1297.26"))
        self.assertEqual(settlement.last_payslip.run, self.november)
        self.assertEqual(settlement.last_salary, settlement.last_payslip.net())
        entry = settlement.journal_entry
        self.assertTrue(entry.posted)
        booked = {(line.account.code, line.debit, line.credit) for line in entry.lines.all()}
        self.assertEqual(booked, {("6000", M("5036.54"), M("0")), ("2450", M("1166.20"), M("0")),
                                  ("2470", M("60576.92"), M("0")), ("4950", M("0"), M("2500.00")),
                                  ("1300", M("0"), M("3702.74")), ("2300", M("0"), M("60576.92"))})
        # The year's bonus reads it as paid.
        row = next(row for row in bonus_statement(2026)["rows"] if row["number"] == "K")
        self.assertEqual((row["owed"], row["paid"]), (M("1166.20"), M("1166.20")))

    def test_k_given_short_notice_by_the_plant_is_paid_it(self):
        settlement = self.settle(self.k(), by=NoticeBy.EMPLOYER, reason=LeavingReason.TERMINATION)
        self.assertEqual((settlement.notice_pay, settlement.notice_recovery, settlement.net),
                         (M("2500.00"), M("0.00"), M("64279.66")))
        self.assertEqual(self.advance.balance(), M("0.00"))

    def test_h_tax_on_the_whole(self):
        person = self.person("H", D(2020, 1, 1))
        EmployeeCompensation.objects.filter(employee=person, component=self.basic).update(amount=M("150000"))
        EmployeeCompensation.objects.filter(employee=person, component=self.da).update(amount=M("50000"))
        EmployeePayDetails.objects.create(employee=person, pan="ABCDE1234F")
        EmployeeTaxYear.objects.create(employee=person, year_start=YEAR, previous_salary=M("1500000"),
                                       previous_tax=M("100000"))
        person.terminate(LEFT)
        run = self.month(2026, 11, person)
        slip_tax = run.payslips.get().lines.get(kept_statutory=Statutory.TDS).amount
        self.assertEqual(slip_tax, M("30000"))
        settlement = self.settle(person, by=NoticeBy.EMPLOYER, reason=LeavingReason.TERMINATION,
                                 given=D(2026, 11, 16), date=D(2026, 12, 1))
        self.assertEqual(
            (settlement.notice_pay, settlement.leave_encashment, settlement.leave_exempt, settlement.taxable,
             settlement.tds, settlement.gratuity, settlement.net),
            (M("100000.00"), M("105615.38"), M("105615.38"), M("100000.00"), M("20800"), M("807692.31"),
             M("992507.69")))
        # The quarter's return and the year's statement carry it.
        from .salary_tax import salary_tax_year, salary_tds_return

        row = next(row for row in salary_tds_return(D(2026, 10, 1), D(2026, 12, 31)) if row["line"] is None)
        self.assertEqual((row["salary"], row["tax"]), (M("100000.00"), M("20800")))
        year = salary_tax_year(YEAR, employee=person)[0]
        self.assertEqual((year["salary_here"], year["deducted_here"], year["tax"]),
                         (M("300000.00"), M("50800.00"), M("150800.00")))
        # The month's tax to pay over counts it, and stops counting it once voided.
        self.assertEqual(_deducted(self.tds_payable, D(2026, 12, 1)), M("20800"))
        settlement.void(on_date=D(2026, 12, 1))
        self.assertEqual(_deducted(self.tds_payable, D(2026, 12, 1)), M("0"))


class LastYearsLeaveIsClosedBeforeTheSettlementTests(SettlementTestCase):
    """
    Review of L34: someone leaving in January, before the year before is closed. Figures from
    calc_w1-hr/review_settlement_leave.py: EL 15 a year, carry limit 30, nothing taken in 2025, left 10 Jan 2026.
    """

    def test_the_settlement_waits_for_the_close_and_then_pays_the_carry(self):
        from .leave_year import LeaveYearClose

        self.el.carry_over_limit = Decimal("30")
        self.el.save()
        for figures in (NEW, OLD):  # the tax year January 2026 is in
            SalaryTaxSchedule.objects.create(effective_from=D(2025, 4, 1), **figures).confirm(self.controller)
        person = self.person("J", D(2019, 6, 1), left=D(2026, 1, 10))
        self.month(2026, 1, person)
        with self.assertRaisesMessage(ValidationError, "EL leave for 2025 is not closed"):
            self.settle(person, given=D(2025, 12, 10))
        close = LeaveYearClose.close(self.el, 2025)
        settlement = self.settle(person, given=D(2025, 12, 10))
        self.assertEqual(settlement.leave_days, Decimal("15.41"))
        self.assertTrue(close.lines.get(employee=person).made_entitlement)


class TheYearOpenRefusalSaysWhatIsPaidTests(SettlementTestCase):
    """hr8: casual leave is not paid out on leaving; its open year still holds the settlement, and says why truly."""

    def test_an_open_casual_leave_year_is_named_without_claiming_it_is_paid(self):
        from .leave_year import LeaveYearClose

        casual = LeavePolicy.objects.create(code="CL", name="Casual leave", leave_type="other", annual_days=M("8"),
                                            carry_over_limit=Decimal("5"))
        self.el.carry_over_limit = Decimal("30")
        self.el.save()
        for figures in (NEW, OLD):
            SalaryTaxSchedule.objects.create(effective_from=D(2025, 4, 1), **figures).confirm(self.controller)
        person = self.person("J", D(2019, 6, 1), left=D(2026, 1, 10))
        self.month(2026, 1, person)
        LeaveYearClose.close(self.el, 2025)
        with self.assertRaisesMessage(ValidationError, (
                f"CL leave for 2025 is not closed. CL is not paid out on leaving, but closing 2025 writes what {person} "
                "carries into 2026, and that close is refused once this settlement stands. Close CL 2025 first.")):
            self.settle(person, given=D(2025, 12, 10))
        LeaveYearClose.close(casual, 2025)
        settlement = self.settle(person, given=D(2025, 12, 10))
        # EL alone is paid: 15 a year, none taken in 2025, carried, and January's ten days of 2026 (calc of L34).
        self.assertEqual(settlement.leave_days, Decimal("15.41"))


class AClosedYearIsNotReopenedUnderASettlementTests(SettlementTestCase):
    """
    Review of L34: the close of 2025 made a 2026 row for J's carry of 15 days; J left on 10 January 2026 and was
    paid for them. Reopening 2025 would take the row back from under the settlement.
    """

    def test_reopening_the_year_is_refused_while_the_settlement_stands(self):
        from .leave_year import LeaveYearClose

        self.el.carry_over_limit = Decimal("30")
        self.el.save()
        for figures in (NEW, OLD):
            SalaryTaxSchedule.objects.create(effective_from=D(2025, 4, 1), **figures).confirm(self.controller)
        person = self.person("J", D(2019, 6, 1), left=D(2026, 1, 10))
        self.month(2026, 1, person)
        close = LeaveYearClose.close(self.el, 2025)
        settlement = self.settle(person, given=D(2025, 12, 10))
        self.assertEqual(settlement.leave_days, Decimal("15.41"))
        with self.assertRaisesMessage(ValidationError, f"{settlement} was worked out on it"):
            close.reopen()
        close.refresh_from_db()
        self.assertIsNone(close.reopened_at)
        self.assertTrue(LeaveEntitlement.objects.filter(employee=person, policy=self.el, year=2026).exists())
        settlement.void()
        close.reopen()


class OnePaymentSettlesOneThingTests(SettlementTestCase):
    """Review of L34: a leaver's last slip and their settlement are both owed in net pay payable, to one party."""

    def test_a_payment_that_paid_the_settlement_does_not_pay_the_last_slip(self):
        person = self.k()
        settlement = self.settle(person)
        payment = self.money(person, "60576.92", account=self.net_pay, day=D(2026, 12, 2))
        settlement.pay(payment)
        slip = self.november.payslips.get(employee=person)
        with self.assertRaisesMessage(ValidationError, f"That payment already settles {settlement}"):
            slip.pay(payment)
        slip.refresh_from_db()
        self.assertIsNone(slip.payment_id)

    def test_a_payment_that_paid_the_last_slip_does_not_pay_the_settlement(self):
        person = self.k()
        settlement = self.settle(person)
        slip = self.november.payslips.get(employee=person)
        payment = self.money(person, str(slip.net()), account=self.net_pay, day=D(2026, 12, 2))
        slip.pay(payment)
        with self.assertRaisesMessage(ValidationError, f"settles {slip} already"):
            settlement.pay(payment)


class PaidAndVoidedTests(SettlementTestCase):
    def test_paid_by_a_payment_of_the_net_then_voided_once_the_payment_is(self):
        person = self.k()
        settlement = self.settle(person)
        with self.assertRaisesMessage(ValidationError, "the net owed 60576.92"):
            settlement.pay(self.money(person, "60000", account=self.net_pay, day=D(2026, 12, 2)))
        payment = self.money(person, "60576.92", account=self.net_pay, day=D(2026, 12, 2))
        settlement.pay(payment)
        self.assertEqual(settlement.days_late(), 0)
        with self.assertRaisesMessage(ValidationError, "Void that payment first"):
            settlement.void()
        payment.void()
        settlement.refresh_from_db()
        settlement.void()
        self.assertEqual(self.advance.balance(), M("5000.00"))
        lines = JournalLine.objects.filter(entry__in=[settlement.journal_entry, settlement.voided_entry])
        self.assertEqual(sum(line.debit - line.credit for line in lines.filter(account=self.provision)), M("0"))
        row = next(row for row in bonus_statement(2026)["rows"] if row["number"] == "K")
        self.assertEqual(row["paid"], M("0.00"))
        # Settled again, the same figures.
        self.assertEqual(self.settle(person).net, M("60576.92"))


class TheApiTests(SettlementTestCase):
    def test_the_controller_posts_and_voids_payroll_previews_self_service_is_refused(self):
        person = self.k()
        body = {"employee": person.pk, "reason": "resignation", "notice_required_days": 30,
                "notice_given_on": "2026-11-06", "notice_by": "employee"}
        payroll = self.as_role("Payroll Officer")
        found = payroll.get("/api/hr/final-settlements/preview/", body)
        self.assertEqual(found.status_code, 200, found.content)
        self.assertEqual((found.json()["net"], found.json()["leave_encashment"]), ("60576.92", "5036.54"))
        # hr12: the advance by what the clerk knows it by, not "Salary advance 1 to K 5000.00".
        label = "Salary advance of 5,000.00, recovered from 01-12-2026"
        # With the advance's own figures, which the worksheet says in the app's forms.
        self.assertEqual(found.json()["recoveries"], [{"advance": self.advance.pk, "label": label, "kind": "Salary advance",
                                                       "given": "5000.00", "recover_from": "2026-12-01",
                                                       "amount": "3702.74"}])
        self.assertEqual(payroll.post("/api/hr/final-settlements/", body, format="json").status_code, 403)
        controller = self.as_role("Controller")
        made = controller.post("/api/hr/final-settlements/", body, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual((made.json()["net"], made.json()["due_on"]), ("60576.92", "2026-12-02"))
        self.assertEqual([(row["advance_label"], row["kind"], row["given"], row["recover_from"])
                          for row in made.json()["recoveries"]], [(label, "Salary advance", "5000.00", "2026-12-01")])
        again = controller.post("/api/hr/final-settlements/", body, format="json")
        self.assertEqual(again.status_code, 400)
        voided = controller.post(f"/api/hr/final-settlements/{made.json()['id']}/void/", {}, format="json")
        self.assertEqual(voided.status_code, 200, voided.content)
        self.assertIsNotNone(voided.json()["voided_at"])
        self.assertEqual(self.as_role("Employee Self Service").get("/api/hr/final-settlements/").status_code, 403)


class PayOffersOnlyWhatCanPayTheSettlementTests(SettlementTestCase):
    """
    hr0: a settlement's Pay offered every payment, receipts and drafts included. It asks now for what its screen
    sends: money paid out to this employee's party, posted and applied to nothing, against net pay payable. And a
    payment a settlement took reads as applied (O383's shape): it was offered again to the next settlement.
    """

    def test_the_picker_lists_the_one_payment_that_can_pay_and_nothing_once_it_has(self):
        from apps.accounting.models import PaymentDirection

        person = self.k()
        settlement = self.settle(person)
        other = self.person("L", D(2019, 6, 1))
        day = D(2026, 12, 2)
        right = self.money(person, "60576.92", account=self.net_pay, day=day)
        self.money(person, "60576.92", account=self.net_pay, day=day, post=False)  # a draft
        self.money(person, "60576.92", account=self.net_pay, day=day, direction=PaymentDirection.RECEIPT)
        self.money(other, "60576.92", account=self.net_pay, day=day)  # to somebody else
        slip = self.november.payslips.get(employee=person)
        slip.pay(self.money(person, str(slip.net()), account=self.net_pay, day=day))  # the last slip's
        voided = self.money(person, "60576.92", account=self.net_pay, day=day)
        voided.void()
        # The advance's payment, against what staff owe back, is K's too.
        controller = self.as_role("Controller")
        record = controller.get(f"/api/hr/final-settlements/{settlement.pk}/").json()
        self.assertEqual((record["employee_party"], record["net_pay_account"]), (person.party_id, self.net_pay.pk))
        asked = {"direction": "disbursement", "unapplied": "true", "net_pay": "true", "party": record["employee_party"]}

        def offered():
            answer = controller.get("/api/accounting/payments/", asked)
            self.assertEqual(answer.status_code, 200, answer.content)
            return [row["id"] for row in answer.json()]

        self.assertEqual(offered(), [right.pk])
        paid = controller.post(f"/api/hr/final-settlements/{settlement.pk}/pay/", {"payment": right.pk}, format="json")
        self.assertEqual(paid.status_code, 200, paid.content)
        self.assertEqual(paid.json()["payment_number"], right.number)
        self.assertEqual(offered(), [])


class PayingPaymentsAreWhatEachPaySideCheckTakesTests(SettlementTestCase):
    """
    review2 of hr0: an advance's Paid by, like Owed back's and a bank file's pickers, asked the payments list with no
    query and offered every payment in the company. /api/hr/payments/ narrows by the pay-side record a form is
    making: the person (?employee), the account the advance's component recovers into (?recovered_by), with the
    payments list's own direction and unapplied. Figures: calc_w1g-hr/review2_payment_pickers.py.
    """

    def test_an_advance_is_offered_only_a_standing_payment_out_to_the_person_against_its_components_account(self):
        from apps.accounting.models import PaymentDirection

        person = self.k()
        other = self.person("L", D(2019, 6, 1))
        day = D(2026, 12, 2)
        right = self.money(person, "2000", account=self.receivable, day=day)
        self.money(other, "2000", account=self.receivable, day=day)  # to somebody else
        net_pay = self.money(person, "2000", account=self.net_pay, day=day)  # against what payroll owes, not advances
        self.money(person, "2000", account=self.receivable, day=day, direction=PaymentDirection.RECEIPT)
        self.money(person, "2000", account=self.receivable, day=day, post=False)  # a draft
        voided = self.money(person, "2000", account=self.receivable, day=day)
        voided.void()
        # And the payment that gave K's December advance: taken by it, so it gives nothing else.
        controller = self.as_role("Controller")

        def offered(**asked):
            answer = controller.get("/api/hr/payments/", asked)
            self.assertEqual(answer.status_code, 200, answer.content)
            return [row["id"] for row in answer.json()]

        advance = {"direction": "disbursement", "unapplied": "true", "employee": person.pk}
        self.assertEqual(offered(**advance, recovered_by=self.adv.pk), [right.pk])
        # Before the component is chosen, the person alone narrows: theirs against net pay is still among them.
        self.assertEqual({right.pk, net_pay.pk} - set(offered(**advance)), set())
        # Asked before the person or the component is chosen: nothing, not everybody's.
        self.assertEqual(offered(direction="disbursement", unapplied="true", employee=""), [])
        self.assertEqual(offered(**advance, recovered_by=""), [])
        self.assertEqual(offered(**advance, recovered_by=self.bonus.pk), [])  # an earning recovers into nothing
        refused = controller.get("/api/hr/payments/", {"employee": "K"})
        self.assertEqual(refused.status_code, 400, refused.content)
        # The one a picker shows by name is read whatever it settles: the advance's own, taken, still reads.
        read = controller.get(f"/api/hr/payments/{self.advance.payment_id}/")
        self.assertEqual((read.status_code, read.json()["number"]), (200, self.advance.payment.number))
        # Read only: a payment is made on Money paid.
        made = controller.post("/api/hr/payments/", {"amount": "1"}, format="json")
        self.assertEqual(made.status_code, 405, made.content)

    def test_a_settlements_pay_asks_the_same_list_and_is_offered_the_one_payment(self):
        person = self.k()
        settlement = self.settle(person)
        right = self.money(person, "60576.92", account=self.net_pay, day=D(2026, 12, 2))
        controller = self.as_role("Controller")
        asked = {"direction": "disbursement", "unapplied": "true", "net_pay": "true", "party": person.party_id}
        answer = controller.get("/api/hr/payments/", asked)
        self.assertEqual([row["id"] for row in answer.json()], [right.pk])
        paid = controller.post(f"/api/hr/final-settlements/{settlement.pk}/pay/", {"payment": right.pk}, format="json")
        self.assertEqual(paid.status_code, 200, paid.content)
        self.assertEqual(controller.get("/api/hr/payments/", asked).json(), [])
