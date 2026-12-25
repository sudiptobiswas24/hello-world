"""
Payroll screens as kiran (HR Admin and Payroll Officer) and the Controller read them, from the second round of the
December 2026 drive: what the lists and reports print, and a leaver paid from the screens end to end.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group
from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.hr.advances import SalaryAdvance
from apps.hr.tests_pay_outputs import OutputsTestCase

from .tests_browser import BrowserMixin

D = datetime.date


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
