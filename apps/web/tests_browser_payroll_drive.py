"""
Payroll screens as the people who use them, from the browser drive of
December 2026: a slip opened from its run, line by line, and the lists
whose New button was missing.
"""

import datetime
import re

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.hr.tests_arrears import ArrearsTestCase
from apps.hr.tests_attendance import AttendanceTestCase

from .tests_browser import BrowserMixin


class APayslipOpenedFromItsRunTests(BrowserMixin, ArrearsTestCase, StaticLiveServerTestCase):
    """
    hr2: the run listed one plain row a person, and HR had no payslip
    screen, so a back-dated rise's arrears could be checked only through
    the API before the run was posted. Figures from calc_w1f-hr/hr2_payslip.py:
    4,400 revised to 5,500 from 1 March, March to May paid; June owes 1,100 a month.
    """

    def test_the_payroll_officer_opens_a_slip_from_the_run_and_reads_its_arrears(self):
        self.revise()
        june = self.june()
        slip = june.payslips.get(employee=self.person)
        page = self.sign_in(self.login_for("Payroll Officer"), f"/app/payroll/runs/{june.pk}")
        page.get_by_role("link", name=re.compile(r"R1\s+R1")).click()
        page.wait_for_url(re.compile(rf"/payroll/payslips/{slip.pk}$"))
        earnings = page.get_by_role("table", name="Earnings")
        expect(earnings.locator("tbody tr")).to_have_count(4)
        for month in ("Mar", "Apr", "May"):
            expect(earnings.locator("tr", has_text=f"Salary, arrears {month} 2026")).to_contain_text("1,100.00")
        expect(earnings.locator("tr", has_text=re.compile(r"^Salary\s*SAL"))).to_contain_text("5,500.00")
        expect(page.locator(".totals")).to_contain_text("8,800.00")
        pdf = page.get_by_role("link", name="PDF")
        expect(pdf).to_have_attribute("href", f"/api/hr/payslips/{slip.pk}/pdf/")
        response = page.request.get(f"{self.live_server_url}/api/hr/payslips/{slip.pk}/pdf/")
        self.assertEqual((response.status, response.headers["content-type"]), (200, "application/pdf"))
        # Back to the run it is on.
        page.get_by_role("link", name=june.number or june.name).first.click()
        page.wait_for_url(re.compile(rf"/payroll/runs/{june.pk}$"))
        self.assertEqual(self.problems, [])


class TheNewButtonOnTheLeaveAndRevisionListsTests(BrowserMixin, ArrearsTestCase, StaticLiveServerTestCase):
    """hr3: four lists whose registry entries declare a create permission drew no New button."""

    def test_each_list_offers_new_to_whoever_may_make_one_and_to_nobody_else(self):
        hr = self.sign_in(self.login_for("HR Admin"), "/app/payroll/leave-policies")
        for path, heading in (("leave-policies", "Leave policies"), ("leave-entitlements", "Leave allowances"),
                              ("leave-year-closes", "Leave year ends")):
            hr.goto(f"{self.live_server_url}/app/payroll/{path}")
            expect(hr.get_by_role("heading", name=heading)).to_be_visible()
            hr.get_by_role("link", name="New", exact=True).click()
            hr.wait_for_url(re.compile(rf"/payroll/{path}/new$"))
        payroll = self.new_page()
        self.sign_in(self.login_for("Payroll Officer"), "/app/payroll/pay-revisions", page=payroll)
        expect(payroll.get_by_role("heading", name="Pay revisions")).to_be_visible()
        payroll.get_by_role("link", name="New", exact=True).click()
        payroll.wait_for_url(re.compile(r"/payroll/pay-revisions/new$"))
        # The Payroll Officer reads leave policies and makes none: no New there.
        payroll.goto(f"{self.live_server_url}/app/payroll/leave-policies")
        expect(payroll.get_by_role("heading", name="Leave policies")).to_be_visible()
        expect(self.links(payroll, "New")).to_have_count(0)
        self.assertEqual(self.problems, [])


class OvertimeNothingPaysIsSaidWhereTheRunIsMadeTests(BrowserMixin, AttendanceTestCase, StaticLiveServerTestCase):
    """hr4: 2 hours of overtime on the register, no overtime row on the person's pay: the run paid nothing, silently."""

    def test_work_it_out_names_the_overtime_nothing_pays(self):
        from decimal import Decimal

        from apps.hr.attendance import AttendanceStatus
        from apps.hr.payroll import EmployeeCompensation

        EmployeeCompensation.objects.filter(employee=self.worker, component=self.overtime).delete()
        self.mark(20, AttendanceStatus.PRESENT, overtime_hours=Decimal("2"))
        run = self.october()
        page = self.sign_in(self.login_for("Payroll Officer"), f"/app/payroll/runs/{run.pk}")
        page.get_by_role("button", name="Work it out").click()
        self.toast(page, "W1 W1: overtime on the register (20-10-2026 2 h) is paid by nothing on their pay.")
        self.assertEqual(self.problems, [])
