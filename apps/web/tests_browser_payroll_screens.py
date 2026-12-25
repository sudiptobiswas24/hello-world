"""
Payroll screens as kiran (HR Admin and Payroll Officer) and the Controller read them, from the second round of the
December 2026 drive: what the lists and reports print, and a leaver paid from the screens end to end.
"""

import datetime
import re
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from rest_framework.test import APIClient

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.accounting.models import Account, AccountType
from apps.hr.advances import SalaryAdvance
from apps.hr.tests_arrears import ArrearsTestCase
from apps.hr.tests_attendance import AttendanceTestCase
from apps.hr.tests_pay_outputs import OutputsTestCase
from apps.hr.tests_people import PeopleTestCase
from apps.hr.tests_registers import RegistersTestCase
from apps.hr.tests_settlement import SettlementTestCase
from apps.manufacturing import tests_piecework as piecework

from . import tests_browser_people as people_screens
from .tests_browser import BrowserMixin

D = datetime.date
SEP = piecework.SEP


class KiransRoles:
    def kiran(self):
        """HR and payroll, as the demo plant's kiran: HR Admin and Payroll Officer both."""
        user = self.login_for("Payroll Officer")
        user.groups.add(Group.objects.get(name="HR Admin"))
        return user


class TheAdvancesListNamesThePersonAndTheKindTests(KiransRoles, BrowserMixin, OutputsTestCase, StaticLiveServerTestCase):
    """hr5: the Advances and loans list read employee "9" and kind "advance"."""

    def test_kiran_reads_the_person_by_number_and_name_and_the_kind_in_words(self):
        person = self.employee("W1")
        person.party.name = "Rohit Bhosale"
        person.party.save()
        payment = self.money(person.party, "12000", counterpart=self.advances, day=D(2026, 5, 20))
        SalaryAdvance.objects.create(employee=person, payment=payment, component=self.recovery,
                                     amount=Decimal("12000"), instalment=Decimal("2000"), recover_from=D(2026, 6, 1))
        page = self.sign_in(self.kiran(), "/app/payroll/advances")
        row = page.locator("tbody tr").first
        expect(row).to_contain_text("W1 · Rohit Bhosale")
        expect(row).to_contain_text("Salary advance")
        expect(row).to_contain_text("12,000.00")
        self.assertEqual(self.problems, [])


def _without_inherited_tests(cls, base):
    """`cls` keeps `base`'s fixture and runs only its own tests: the base's run on their own account."""
    for name in dir(base):
        if name.startswith("test") and name not in vars(cls):
            setattr(cls, name, None)
    return cls


class _ALeaverWhoOwesBack(piecework.ATakeBackOutsideAFinalRunTests):
    """
    The weaver of O213 leaves on 20 September having woven nothing since the roll voided: the final run's slip owes
    400.00 back (tests_review_core_pay: a leaver who wove nothing owes all of it). A second person, paid by a run of
    their own, has a slip besides, so a list that ignored ?search could hand back theirs.
    """

    def leave(self):
        from apps.core.models import Company
        from apps.hr.payroll import ComponentBasis, ComponentKind, PayComponent, PayRun

        self.receivable = Account.objects.create(code="1390", name="Owed by former employees",
                                                 account_type=AccountType.ASSET)
        self.per_metre.recoverable_account = self.receivable
        self.per_metre.save()
        self.loss = Account.objects.create(code="6900", name="Bad debts", account_type=AccountType.EXPENSE)
        Company.objects.update(bad_debt_account=self.loss)
        self.other = self.employee("EMP-0301", "Sunita Pawar")
        salary = PayComponent.objects.create(code="SAL", name="Salary", kind=ComponentKind.EARNING,
                                             basis=ComponentBasis.FIXED, expense_account=Account.objects.get(code="6000"))
        self.rate(salary, "10000", SEP(1), employee=self.other)
        first = PayRun.objects.create(period_start=SEP(1), period_end=SEP(15), pay_date=SEP(15))
        first.calculate(employees=[self.other])
        first.post()
        self.weaver.terminate(on_date=SEP(20))
        self.final = self.pay(SEP(16), SEP(30))
        self.slip = self.final.payslips.get(employee=self.weaver)
        self.assertEqual(self.slip.recoverable, Decimal("400.00"))


_without_inherited_tests(_ALeaverWhoOwesBack, piecework.ATakeBackOutsideAFinalRunTests)


class TheFinalSlipIsFoundByWhoseItIsTests(_ALeaverWhoOwesBack):
    """The payslips list ignored ?search, so Owed back's Final slip offered the oldest run's first slips whatever was typed."""

    def test_the_list_finds_slips_by_number_name_and_run_and_narrows_to_what_is_owed_back(self):
        from apps.hr.payroll import Payslip

        from django.core.management import call_command

        self.leave()
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("controller-picks")
        user.groups.add(Group.objects.get(name="Controller"))
        client = APIClient()
        client.force_authenticate(user)

        def ids(query):
            answer = client.get("/api/hr/payslips/", query)
            self.assertEqual(answer.status_code, 200, answer.content)
            return sorted(row["id"] for row in answer.json())

        weavers = sorted(Payslip.objects.filter(employee=self.weaver).values_list("pk", flat=True))
        self.assertEqual(Payslip.objects.count(), 3)
        self.assertEqual(ids({"search": "EMP-0300"}), weavers)
        self.assertEqual(ids({"search": "weaver"}), weavers)
        self.assertEqual(ids({"search": self.final.number}), [self.slip.pk])
        # What Owed back's Final slip asks: the slip still owed on, and no other.
        self.assertEqual(ids({"owed_back": "true"}), [self.slip.pk])
        written = client.post("/api/hr/shortfall-settlements/", {
            "payslip": self.slip.pk, "kind": "write_off", "amount": "400.00", "reason": "Left the state",
            "date": "2026-10-10"}, format="json")
        self.assertEqual(written.status_code, 201, written.content)
        self.assertEqual(ids({"owed_back": "true"}), [])
        # Voided, it is owed again and offered again.
        voided = client.post(f"/api/hr/shortfall-settlements/{written.json()['id']}/void/", {"on_date": "2026-10-10"},
                             format="json")
        self.assertEqual(voided.status_code, 200, voided.content)
        self.assertEqual(ids({"owed_back": "true"}), [self.slip.pk])


class OwedBackPicksTheLeaversFinalSlipTests(KiransRoles, BrowserMixin, _ALeaverWhoOwesBack, StaticLiveServerTestCase):
    def test_the_controller_finds_the_final_slip_by_name_and_writes_its_shortfall_off(self):
        from apps.hr.shortfalls import ShortfallSettlement

        self.leave()
        page = self.sign_in(self.login_for("Controller"), "/app/payroll/owed-back/new")
        page.get_by_role("combobox", name="Final slip").fill("Weaver")
        option = page.get_by_role("option", name=f"EMP-0300 · Weaver · {self.final.number}")
        expect(option).to_be_visible()
        # Only the slip still owed on: the weaver's first slip and the other person's are not offered.
        expect(page.get_by_role("listbox").get_by_role("option")).to_have_count(1)
        option.click()
        page.get_by_label("Settled by").select_option("write_off")
        page.get_by_label("Amount", exact=True).fill("400.00")
        page.get_by_label("Written off on").fill("2026-10-10")
        page.get_by_label("Why written off").fill("Left the state")
        page.get_by_role("button", name="Create").click()
        page.wait_for_url(re.compile(r"/payroll/owed-back/\d+$"))
        written = ShortfallSettlement.objects.get()
        self.assertEqual((written.payslip_id, written.amount), (self.slip.pk, Decimal("400.00")))
        expect(page.get_by_text(f"EMP-0300 · Weaver · {self.final.number}")).to_be_visible()
        self.assertEqual(self.problems, [])


class _AndPaymentsAroundIt(_ALeaverWhoOwesBack):
    """
    review2 of hr0: what stands around the weaver's 400.00 owed into 1390 (calc_w1g-hr/review2_payment_pickers.py).
    Only the first can pay it back: posted, from the weaver, into 1390, applied to nothing.
    """

    def payments(self):
        from apps.accounting.models import Payment, PaymentDirection

        self.leave()
        bank = Account.objects.create(code="1010", name="Bank", account_type=AccountType.ASSET, holds_money=True)
        net_pay = Account.objects.get(code="2300")

        def money(party, direction, counterpart, post=True):
            payment = Payment.objects.create(party=party, direction=direction, payment_date=SEP(30),
                                             amount=Decimal("400.00"), bank_account=bank, counterpart_account=counterpart)
            if post:
                payment.post()
            return Payment.objects.get(pk=payment.pk)

        receipt, out = PaymentDirection.RECEIPT, PaymentDirection.DISBURSEMENT
        self.right = money(self.weaver.party, receipt, self.receivable)
        money(self.weaver.party, receipt, self.receivable, post=False)  # a draft
        money(self.other.party, receipt, self.receivable)  # from somebody else
        money(self.weaver.party, receipt, net_pay)  # into net pay payable, not what they owe
        money(self.weaver.party, out, self.receivable)  # paid out to them


_without_inherited_tests(_AndPaymentsAroundIt, piecework.ATakeBackOutsideAFinalRunTests)


class OwedBackIsOfferedWhatPaysItBackTests(_AndPaymentsAroundIt):
    def test_the_list_offers_the_one_receipt_that_can_pay_the_slip_back_and_nothing_once_it_has(self):
        from django.core.management import call_command

        from apps.hr.payroll import Payslip

        self.payments()
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("controller-paid-back")
        user.groups.add(Group.objects.get(name="Controller"))
        client = APIClient()
        client.force_authenticate(user)

        def offered(slip):
            answer = client.get("/api/hr/payments/", {"direction": "receipt", "unapplied": "true", "owed_back_on": slip})
            self.assertEqual(answer.status_code, 200, answer.content)
            return [row["id"] for row in answer.json()]

        self.assertEqual(offered(self.slip.pk), [self.right.pk])
        # A slip that owes nothing back, and none chosen yet: nothing.
        self.assertEqual(offered(Payslip.objects.get(employee=self.other).pk), [])
        self.assertEqual(offered(""), [])
        made = client.post("/api/hr/shortfall-settlements/", {"payslip": self.slip.pk, "kind": "receipt",
                                                              "amount": "400.00", "payment": self.right.pk}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.json()["owed_back"], "0.00")
        self.assertEqual(offered(self.slip.pk), [])


class OwedBackPaidBackFromTheScreenTests(KiransRoles, BrowserMixin, _AndPaymentsAroundIt, StaticLiveServerTestCase):
    def test_the_controller_is_offered_the_weavers_receipt_alone_and_settles_with_it(self):
        from apps.hr.shortfalls import ShortfallSettlement

        self.payments()
        page = self.sign_in(self.login_for("Controller"), "/app/payroll/owed-back/new")
        page.get_by_role("combobox", name="Final slip").fill("Weaver")
        page.get_by_role("option", name=f"EMP-0300 · Weaver · {self.final.number}").click()
        page.get_by_label("Settled by").select_option("receipt")
        page.get_by_label("Amount", exact=True).fill("400.00")
        page.get_by_role("combobox", name="Paid back by").click()
        option = page.get_by_role("option", name=re.compile(re.escape(f"{self.right.number} · 400.00")))
        expect(option).to_be_visible()
        expect(page.get_by_role("listbox").get_by_role("option")).to_have_count(1)
        expect(option).to_have_text(f"{self.right.number} · 400.00 · 30 Sep 2026 · Weaver")
        option.click()
        page.get_by_role("button", name="Create").click()
        page.wait_for_url(re.compile(r"/payroll/owed-back/\d+$"))
        paid_back = ShortfallSettlement.objects.get()
        self.assertEqual((paid_back.payment_id, paid_back.amount), (self.right.pk, Decimal("400.00")))
        expect(page.locator(".pill", has_text="Still owed 0.00")).to_be_visible()
        self.assertEqual(self.problems, [])


class AnAdvanceIsOfferedWhatGivesItTests(KiransRoles, BrowserMixin, OutputsTestCase, StaticLiveServerTestCase):
    """review2 of hr0: an advance's Paid by offered every payment; now what is paid out to the person, against the
    account its component recovers into, standing and applied to nothing."""

    def test_the_controller_picks_the_person_and_the_component_and_is_offered_the_one_payment(self):
        from apps.accounting.models import PaymentDirection

        person = self.employee("W1")
        other = self.employee("W2")
        right = self.money(person.party, "12000", counterpart=self.advances, day=D(2026, 5, 20))
        self.money(other.party, "12000", counterpart=self.advances, day=D(2026, 5, 20))  # to somebody else
        self.money(person.party, "12000", day=D(2026, 5, 20))  # against net pay payable
        self.money(person.party, "12000", counterpart=self.advances, direction=PaymentDirection.RECEIPT,
                   day=D(2026, 5, 20))
        self.money(person.party, "12000", counterpart=self.advances, day=D(2026, 5, 20), post=False)  # a draft
        page = self.sign_in(self.login_for("Controller"), "/app/payroll/advances/new")
        page.get_by_role("combobox", name="Employee").fill("W1")
        page.get_by_role("option", name=re.compile(r"^W1 · ")).click()
        page.get_by_role("combobox", name="Recovered by").fill(self.recovery.code)
        page.get_by_role("option", name=re.compile(rf"^{self.recovery.code} · ")).click()
        page.get_by_role("combobox", name="Paid by").click()
        option = page.get_by_role("option", name=re.compile(re.escape(f"{right.number} · 12,000.00")))
        expect(option).to_be_visible()
        expect(page.get_by_role("listbox").get_by_role("option")).to_have_count(1)
        expect(option).to_contain_text(f"{right.number} · 12,000.00 · 20 May 2026 · ")
        option.click()
        page.get_by_label("Amount", exact=True).fill("12000")
        page.get_by_label("Instalment").fill("2000")
        page.get_by_label("Recover from").fill("2026-06-01")
        page.get_by_role("button", name="Create", exact=True).click()
        page.wait_for_url(re.compile(r"/payroll/advances/\d+$"))
        self.assertEqual(SalaryAdvance.objects.get().payment_id, right.pk)
        self.assertEqual(self.problems, [])


class ABankFileIsOfferedWhatPaysItAndWhatCameBackTests(people_screens.PayrollScreensInTheBrowserTests):
    """
    review2 of hr0: the bank file's Paid by and Received back by offered every payment in the company. June's file
    of 23,825.50 (12,000.00 + 8,450.50 + 3,375.00) is paid by money out against net pay payable, applied to nothing;
    E2's transfer of 8,450.50 comes back by a receipt against net pay payable from someone on the file.
    """

    def test_the_controller_is_offered_the_one_payment_and_the_one_receipt(self):
        from apps.accounting.models import Payment
        from apps.hr.bank_file import SalaryTransferFile

        staff = [self.staff(code, amount) for code, amount in (("E1", "12000"), ("E2", "8450.50"), ("E3", "3375"))]
        made = SalaryTransferFile.prepare(self.june())
        self.assertEqual(made.total, Decimal("23825.50"))
        outsider = self.staff("X9", "1000", banked=False)
        bulk = self.money(staff[0].party, "23825.50")
        self.money(staff[0].party, "23825.50", counterpart=self.wages)  # against wages, not net pay payable
        self.money(staff[0].party, "23825.50", direction="receipt")  # money in
        self.money(staff[0].party, "12000")  # E1's own pay, not the file's total
        Payment.objects.create(party=staff[0].party, direction="disbursement", payment_date=D(2026, 6, 30),
                               amount=Decimal("23825.50"), currency=self.currency, bank_account=self.bank,
                               counterpart_account=self.net_pay)  # a draft
        page = self.sign_in(self.person("Controller"), f"/app/payroll/salary-files/{made.pk}")
        page.get_by_role("button", name="Mark paid", exact=True).click()
        form = page.get_by_role("form", name="Mark paid")
        form.get_by_role("combobox", name="Paid by").click()
        option = page.get_by_role("option", name=re.compile(re.escape(f"{bulk.number} · 23,825.50")))
        expect(option).to_be_visible()
        expect(page.get_by_role("listbox").get_by_role("option")).to_have_count(1)
        option.click()
        form.get_by_role("button", name="Mark paid", exact=True).click()
        self.toast(page, "Marked paid")

        receipt = self.money(staff[1].party, "8450.50", direction="receipt")
        self.money(outsider.party, "8450.50", direction="receipt")  # from nobody on the file
        self.money(staff[1].party, "8450.50", direction="receipt", counterpart=self.wages)  # into wages
        self.money(staff[1].party, "8000", direction="receipt")  # not the transfer's amount
        page.get_by_role("button", name="Return a transfer", exact=True).click()
        form = page.get_by_role("form", name="Return a transfer")
        form.get_by_label("Transfer").select_option(str(made.rows.get(payslip__employee=staff[1]).pk))
        form.get_by_role("combobox", name="Received back by").click()
        option = page.get_by_role("option", name=re.compile(re.escape(f"{receipt.number} · 8,450.50")))
        expect(option).to_be_visible()
        expect(page.get_by_role("listbox").get_by_role("option")).to_have_count(1)
        option.click()
        form.get_by_role("button", name="Return a transfer", exact=True).click()
        self.toast(page, "Returned")
        made.refresh_from_db()
        self.assertEqual(made.rows.get(payslip__employee=staff[1]).returned_by_id, receipt.pk)
        self.assertEqual(self.problems, [])


_without_inherited_tests(ABankFileIsOfferedWhatPaysItAndWhatCameBackTests, people_screens.PayrollScreensInTheBrowserTests)


class ALeaverSettledFromTheScreensTests(KiransRoles, BrowserMixin, SettlementTestCase, StaticLiveServerTestCase):
    """
    hr0 and hr12. K resigns with 25 of 30 days' notice and leaves on 30 November 2026 (tests_settlement): leave
    8.73 days, notice short 5 days, gratuity for 7 years, 3,702.74 of a 5,000.00 advance taken back, net 60,576.92.
    Figures: calc_w1g-hr/screens.py.
    """

    person = SettlementTestCase.person  # payroll's: an employee; people to sign in as come from login_for

    def worksheet(self, person):
        return (f"/app/payroll/settlement-worksheet?employee={person.pk}&reason=resignation&notice_required_days=30"
                f"&notice_given_on=2026-11-06&notice_by=employee")

    def test_kiran_reads_the_worksheet_in_the_apps_own_words(self):
        person = self.k()
        page = self.sign_in(self.kiran(), self.worksheet(person))
        expect(page.locator(".report p").first).to_have_text(
            "Left 30 Nov 2026; due by 02 Dec 2026. Leave 8.73 days; notice served 25 days, short 5 days; "
            "gratuity for 7 years.")
        row = page.locator("tbody tr", has_text="Salary advance of 5,000.00 from 01 Dec 2026, recovered")
        expect(row).to_contain_text("3,702.74")
        expect(page.locator("tbody tr", has_text="Net to pay")).to_contain_text("60,576.92")
        # Notice is always sent: "All" beside "None" both sent nothing, which the server read as no notice.
        expect(page.get_by_label("Notice, days").locator("option", has_text="All")).to_have_count(0)
        self.assertEqual(self.problems, [])

    def test_the_controller_posts_pays_from_money_paid_and_pay_offers_that_payment_alone(self):
        from apps.accounting.models import Payment
        from apps.hr.settlement import FullAndFinalSettlement

        person = self.k()
        # What else stands in K's name: the advance's payment (against staff advances), a draft, and a receipt.
        self.money(person, "60576.92", account=self.net_pay, day=D(2026, 12, 2), post=False)
        page = self.sign_in(self.login_for("Controller"), "/app/payroll/final-settlements/new")
        page.get_by_role("combobox", name="Employee").fill("K")
        page.get_by_role("option", name=re.compile(r"^K · K")).click()
        page.get_by_label("Why they left").select_option("resignation")
        page.get_by_label("Notice required, days").fill("30")
        page.get_by_label("Notice given on").fill("2026-11-06")
        page.get_by_label("Notice given by").select_option("employee")
        page.get_by_label("Posted on").fill("2026-12-01")
        page.get_by_role("button", name="Create").click()
        page.wait_for_url(re.compile(r"/payroll/final-settlements/\d+$"))
        settlement = FullAndFinalSettlement.objects.get(employee=person)
        self.assertEqual(settlement.net, Decimal("60576.92"))
        expect(page.get_by_label("Due by")).to_have_text("02 Dec 2026")
        expect(page.locator("tbody tr", has_text="Salary advance of 5,000.00 from 01 Dec 2026")).to_contain_text(
            "3,702.74")

        # Money paid, opened to K against net pay payable for the net.
        page.get_by_role("link", name="Make the payment").click()
        page.wait_for_url(re.compile(r"/purchasing/payments/new\?"))
        expect(page.get_by_role("combobox", name="Employee")).to_have_value("K")
        expect(page.get_by_role("combobox", name="Settles")).to_have_value(re.compile(r"^2300"))
        expect(page.get_by_label("Amount", exact=True)).to_have_value(re.compile(r"^60,?576\.92$"))
        page.get_by_role("combobox", name="From").fill("1010")
        page.get_by_role("option", name=re.compile(r"^1010")).click()
        page.get_by_role("button", name="Record and post").click()
        page.wait_for_url(re.compile(r"/purchasing/payments/\d+$"))
        expect(page.locator(".pill", has_text="Posted")).to_be_visible()
        paid = Payment.objects.get(party=person.party, amount=Decimal("60576.92"), posted=True)
        self.assertEqual((paid.counterpart_account_id, paid.direction), (self.net_pay.pk, "disbursement"))

        # Pay offers that payment and nothing else of K's or anyone's.
        page.goto(f"{self.live_server_url}/app/payroll/final-settlements/{settlement.pk}")
        page.get_by_role("button", name="Pay", exact=True).click()
        picker = page.get_by_role("combobox", name="Paid by")
        picker.click()
        expect(page.get_by_role("listbox").get_by_role("option")).to_have_count(1)
        page.get_by_role("option", name=re.compile(re.escape(f"{paid.number} · 60,576.92"))).click()
        page.locator("form.action-form").get_by_role("button", name="Pay", exact=True).click()
        expect(page.locator(".pill", has_text=f"Paid by {paid.number}")).to_be_visible()
        settlement.refresh_from_db()
        self.assertEqual(settlement.payment_id, paid.pk)
        # Asked once the page says it is paid; counted by its text, folded or shown (NoAbsenceIsAskedOfWhatIsShown).
        expect(page.locator("a", has_text="Make the payment")).to_have_count(0)
        self.assertEqual(self.problems, [])


class TheRegistersAndCompOffsAsKiranReadsThemTests(KiransRoles, BrowserMixin, RegistersTestCase, StaticLiveServerTestCase):
    """
    hr11 and hr13, November 2026 (tests_registers): W1 present on the 2nd with 2 h of overtime, absent on the 3rd,
    half a day on the 4th, on leave on the 5th, and in on Saturday the 7th with 1 h. Present 2.5, absent 1.5,
    leave 1; 3 hours of overtime at 125 paid 375.00.
    """

    def test_each_register_ends_in_its_totals_with_dates_and_hours_as_elsewhere(self):
        from apps.hr.attendance import AttendanceStatus
        from apps.hr.models import LeavePolicy

        policy = LeavePolicy.objects.create(code="EL", name="Earned", leave_type="vacation", annual_days=Decimal("12"))
        self.mark(D(2026, 11, 2), overtime="2")
        self.mark(D(2026, 11, 3), status=AttendanceStatus.ABSENT)
        self.mark(D(2026, 11, 4), status=AttendanceStatus.HALF_DAY)
        self.leave(policy, D(2026, 11, 5), D(2026, 11, 5))
        self.mark(D(2026, 11, 7), overtime="1")
        run = self.pay_run(D(2026, 11, 1), D(2026, 11, 30), pay_date=D(2026, 11, 30))
        run.calculate(employees=[self.worker])
        run.post()
        page = self.sign_in(self.kiran(), "/app/payroll/labour-registers?kind=overtime&month=2026-11")
        rows = page.locator("tbody tr")
        expect(rows).to_have_count(2)
        expect(rows.nth(0)).to_contain_text("02 Nov 2026")
        expect(rows.nth(0)).to_contain_text("2.00")
        expect(rows.nth(1)).to_contain_text("07 Nov 2026")
        expect(page.locator("tfoot tr")).to_have_text(re.compile(r"Total\s*3\.00\s*0\.00"))
        expect(page.locator(".report p", has_text="Overtime paid")).to_have_text(
            "Overtime paid by the month's posted runs: W1 375.00.")
        page.goto(f"{self.live_server_url}/app/payroll/labour-registers?kind=muster&month=2026-11")
        expect(page.locator("tfoot tr")).to_have_text(re.compile(r"Total\s*2\.5\s*1\s*1\.5"))
        page.goto(f"{self.live_server_url}/app/payroll/labour-registers?kind=wages&month=2026-11")
        expect(page.locator("tfoot tr")).to_contain_text("OT 375.00")
        expect(page.locator("tbody tr", has_text="W1")).to_contain_text("Not paid")
        self.assertEqual(self.problems, [])

    def test_a_comp_off_reads_its_days_and_its_last_day_in_words(self):
        from apps.hr.compoff import CompOffGrant, EarnedBy

        self.mark(D(2026, 11, 4), overtime="6")
        grant = CompOffGrant.objects.create(employee=self.worker, worked_on=D(2026, 11, 4), earned_by=EarnedBy.OVERTIME,
                                            hours=Decimal("4"))
        page = self.sign_in(self.kiran(), "/app/payroll/comp-offs")
        row = page.locator("tbody tr").first
        expect(row).to_contain_text("04 Nov 2026")
        expect(row).to_contain_text("Overtime, 4")
        page.goto(f"{self.live_server_url}/app/payroll/comp-offs/{grant.pk}")
        # Half a day, to be taken by the end of the second month after: "0.50 Day(S)" and an ISO day before (hr13).
        expect(page.locator(".pill")).to_have_text("0.5 days, take by 31 Jan 2027")
        self.assertEqual(self.problems, [])


class AnAccidentAndItsForm18Tests(KiransRoles, BrowserMixin, PeopleTestCase, StaticLiveServerTestCase):
    """hr13: Form 18 printed its days as the server keeps them and the ESI number off the bank details (always "-"),
    and taking a return to work off said "Entered"."""

    person = PeopleTestCase.person  # people's: an employee with a login

    def test_kiran_reads_form_18_in_the_apps_forms_and_takes_a_return_off(self):
        import datetime as dt

        from apps.hr.models import Employee
        from apps.hr.people_records import Accident

        Employee.objects.filter(pk=self.riley.pk).update(esi_number="3110045672")
        accident = Accident.objects.create(
            employee=self.riley, occurred_on=D(2026, 11, 10), occurred_time=dt.time(10, 0), place="Weaving, loom 14",
            cause="Hand caught in the shuttle guard", injury="Crushed finger", stopped_work_on=D(2026, 11, 10),
            stopped_work_time=dt.time(10, 5))
        accident.report(D(2026, 11, 11), "Inspector of Factories, Silvassa")
        Accident.objects.get(pk=accident.pk).returned(D(2026, 11, 14))
        page = self.sign_in(self.kiran(), f"/app/payroll/accidents/{accident.pk}")
        expect(page.locator(".pill")).to_have_text("Reported 11 Nov 2026")
        form = page.locator("section.report", has_text="Form 18")
        for label, said in (("Date of the accident", "10 Nov 2026"), ("Day work stopped", "10 Nov 2026"),
                            ("Reported on", "11 Nov 2026"), ("ESI insurance number", "3110045672"),
                            ("Hour of the accident", "10:00")):
            expect(form.locator("div", has=page.locator("dt", has_text=label)).locator("dd")).to_have_text(said)
        # 12 hours from 10:00 on the 10th, in the plant's time and the app's form.
        expect(form.locator("div", has=page.locator("dt", has_text="Report due by")).locator("dd")).to_contain_text(
            "10 Nov 2026")
        page.get_by_role("button", name="Returned to work").click()
        page.locator("form.action-form").get_by_label("Returned on").fill("")
        page.locator("form.action-form").get_by_role("button", name="Returned to work").click()
        self.toast(page, "Return to work taken off")
        self.assertIsNone(Accident.objects.get(pk=accident.pk).returned_on)
        self.assertEqual(self.problems, [])


class AHalfPunchReadsAsPunchedTests(KiransRoles, BrowserMixin, AttendanceTestCase, StaticLiveServerTestCase):
    def test_a_half_punch_reads_its_day_and_time_as_punched(self):
        # hr13 and hr14: the half punch's own screen was headed "... 2026-10-23" and its time read "05:52:00".
        import datetime as dt

        from apps.hr.punches import HalfPunch, keep_half_punch

        keep_half_punch(self.worker, D(2026, 10, 23), dt.time(5, 52), None)
        punch = HalfPunch.objects.get()
        page = self.sign_in(self.kiran(), "/app/payroll/half-punches")
        row = page.locator("tbody tr").first
        expect(row).to_contain_text("23 Oct 2026")
        expect(row).to_contain_text("05:52")
        expect(row).not_to_contain_text("05:52:00")
        page.goto(f"{self.live_server_url}/app/payroll/half-punches/{punch.pk}")
        expect(page.get_by_role("heading", level=1)).to_contain_text("· 23 Oct 2026")
        expect(page.get_by_label("Punched in")).to_have_text("05:52")
        self.assertEqual(self.problems, [])

    def test_an_attendance_day_reads_its_day_and_times_as_punched(self):
        # The attendance list showed times to the second as the server keeps them, and a day's own screen was
        # headed with the ISO day: the half punch's shape, on the register itself.
        import datetime as dt

        from apps.hr.attendance import AttendanceStatus

        day = self.mark(22, AttendanceStatus.PRESENT, time_in=dt.time(8, 0), time_out=dt.time(16, 30))
        page = self.sign_in(self.kiran(), "/app/payroll/attendance")
        row = page.locator("tbody tr", has_text="22 Oct 2026")
        expect(row).to_contain_text("08:00")
        expect(row).to_contain_text("16:30")
        expect(row).not_to_contain_text("08:00:00")
        page.goto(f"{self.live_server_url}/app/payroll/attendance/{day.pk}")
        expect(page.get_by_role("heading", level=1)).to_contain_text("· 22 Oct 2026")
        self.assertEqual(self.problems, [])


class TheRunSaysWhatItDidNotPayTests(BrowserMixin, AttendanceTestCase, StaticLiveServerTestCase):
    def test_whoever_posts_the_run_reads_the_overtime_it_paid_nothing_for(self):
        # hr4: said only in the toast after "Work it out", so the Controller posting the run never read it.
        from apps.hr.payroll import EmployeeCompensation

        EmployeeCompensation.objects.filter(employee=self.worker, component=self.overtime).delete()
        self.mark(20, overtime_hours=Decimal("2"))
        run = self.october()
        run.calculate()
        page = self.sign_in(self.login_for("Controller"), f"/app/payroll/runs/{run.pk}")
        note = page.get_by_role("note", name="Not paid or taken")
        expect(note).to_contain_text("W1 W1: overtime on the register (20-10-2026 2 h) is paid nothing on their payslip.")
        expect(page.get_by_role("button", name="Post", exact=True)).to_be_visible()
        self.assertEqual(self.problems, [])


class ARevisionNamesItsComponentTests(KiransRoles, BrowserMixin, ArrearsTestCase, StaticLiveServerTestCase):
    def test_a_revision_whose_rate_has_ended_still_names_its_component(self):
        # Review of hr10: the form's list offers components with an open rate only, and labelled saved revisions
        # from it, so one whose new rate had ended read "#1".
        revision = self.revise()
        rate = revision.new_rate
        rate.effective_to = D(2026, 12, 31)
        rate.save()
        page = self.sign_in(self.kiran(), f"/app/payroll/pay-revisions/{revision.pk}")
        expect(page.get_by_label("Component")).to_have_text("SAL · Salary")
        expect(page.get_by_role("heading", level=1)).to_contain_text("from 01 Mar 2026")
        self.assertEqual(self.problems, [])
