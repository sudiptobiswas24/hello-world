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
from apps.hr.tests_pay_outputs import OutputsTestCase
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
