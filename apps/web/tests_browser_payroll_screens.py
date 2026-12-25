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
from apps.hr.tests_settlement import SettlementTestCase
from apps.manufacturing import tests_piecework as piecework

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
