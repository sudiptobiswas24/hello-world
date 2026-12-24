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
        self.toast(page, "W1 W1: overtime on the register (20-10-2026 2 h) is paid nothing on their payslip.")
        self.assertEqual(self.problems, [])

    def test_overtime_a_row_pays_nothing_for_is_said_and_the_wage_is_marked_on_screen(self):
        # Review of hr4: an overtime row at the ordinary rate is in force and nothing of the person's is marked as
        # ordinary wages, so it paid the 2 hours nothing and the run said nothing. The run says it now, and the
        # Payroll Officer marks the salary as ordinary wages on its screen: 13,500 over 27 days is 500 a day, and
        # 2 hours of a day of 8 at twice is 250.00.
        from decimal import Decimal

        from apps.hr.attendance import AttendanceStatus
        from apps.hr.payroll import ComponentBasis, ComponentKind, EmployeeCompensation, PayComponent

        EmployeeCompensation.objects.filter(employee=self.worker, component=self.overtime).delete()
        doubled = PayComponent.objects.create(code="OTX", name="Overtime at twice", kind=ComponentKind.EARNING,
                                              basis=ComponentBasis.OVERTIME_ORDINARY, expense_account=self.wages,
                                              sequence=16)
        self.pay(self.worker, doubled, "1")
        self.mark(20, AttendanceStatus.PRESENT, overtime_hours=Decimal("2"))
        run = self.october()
        page = self.sign_in(self.login_for("Payroll Officer"), f"/app/payroll/runs/{run.pk}")
        page.get_by_role("button", name="Work it out").click()
        self.toast(page, "W1 W1: overtime on the register (20-10-2026 2 h) is paid nothing on their payslip.")
        page.goto(f"{self.live_server_url}/app/payroll/pay-components/{self.salary.pk}")
        page.get_by_label("Ordinary wages").check()
        page.get_by_role("button", name="Save", exact=True).click()
        self.toast(page, "Saved")
        self.salary.refresh_from_db()
        self.assertTrue(self.salary.is_ordinary_wages)
        page.goto(f"{self.live_server_url}/app/payroll/runs/{run.pk}")
        page.get_by_role("button", name="Work it out").click()
        self.toast(page, "Worked out")
        expect(page.locator(".toast", has_text="is paid nothing")).to_have_count(0)
        line = run.payslips.get().lines.get(component=doubled)
        self.assertEqual((line.amount, line.quantity), (Decimal("250.00"), Decimal("2.0000")))
        self.assertEqual(self.problems, [])
