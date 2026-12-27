"""
w3-gst part 2 in the browser: GSTR-9 and 9C for 2025-26 read, and GSTR-9 recorded as filed, by the GST Officer; the
statutory calendar read by the AP Manager, who sees TDS for October unpaid, pays it, and sees it unpaid again when
the challan is voided; a Purchasing Clerk opens neither. Figures from calc_w3-gst/gstr9.py and part2.py:

  4N 1,10,000.00 / 9,900.00; table 11 (the next year's note) 5,000.00; 9C 5A 1,12,500.00 (a 2,500 journal to
  revenue), 5P = 5Q 1,05,000.00, 5R 0.00.
"""

import datetime
import re
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.gst.annual import AnnualReturnFiled
from apps.gst.tests_annual import AnnualCase, FY
from apps.purchasing.tests_tds_charges import ChargesCase

from .tests_browser import BrowserMixin
from .tests_browser_excel import downloaded

D = datetime.date
# The day the calendar is read on, as apps/gst/tests_duedates.py reads it: October's TDS deposit was due on 7 November.
READ_ON = D(2026, 11, 12)


class AnnualReturnInTheBrowserTests(BrowserMixin, AnnualCase, StaticLiveServerTestCase):
    def test_the_gst_officer_reads_9_and_9c_and_records_9_filed(self):
        self.year()
        self.file_the_months()
        page = self.sign_in(self.login_for("GST Officer"), "/app/accounts/gstr9?year=2025-26")
        row = page.locator("tbody tr", has_text="Supplies and advances on which tax is to be paid")
        expect(row).to_contain_text("1,10,000.00")
        expect(row).to_contain_text("9,900.00")
        reduced = page.locator("tbody tr", has_text="reduced through credit notes after the year")
        expect(reduced).to_contain_text("5,000.00")
        expect(reduced).to_contain_text("Next year's")
        expect(page.get_by_role("link", name="GSTR-9 JSON")).to_have_attribute(
            "href", "/api/gst/annual/return/json/?year=2025-26")
        name, book = downloaded(self, page)
        self.assertEqual(name, "gstr-9-annual-return.xlsx")
        self.assertIn(Decimal("110000.00"), self.money_cells(book))


        page.goto(f"{self.live_server_url}/app/accounts/gstr9c?year=2025-26")
        expect(page.locator("tbody tr", has_text="Turnover (revenue from operations)")).to_contain_text("1,12,500.00")
        expect(page.locator("tbody tr", has_text="Revenue booked without an invoice")).to_contain_text("-2,500.00")
        expect(page.locator("tbody tr", has_text="Unreconciled turnover")).to_contain_text("0.00")
        name, book = downloaded(self, page)
        self.assertEqual(name, "gstr-9c-reconciliation.xlsx")
        self.assertIn(Decimal("112500.00"), self.money_cells(book))

        page.goto(f"{self.live_server_url}/app/accounts/annual-returns/new")
        page.get_by_label("Return").select_option(label="GSTR-9, the annual return")
        page.get_by_label("Year from").fill("2025-04-01")
        page.get_by_label("Filed on").fill("2026-11-25")
        page.get_by_label("ARN").fill("AA2711250000001")
        page.get_by_role("button", name="Create", exact=True).click()
        page.wait_for_url(re.compile(r"/accounts/annual-returns/\d+$"))
        expect(page.locator("main")).to_contain_text("Figures kept")
        filed = AnnualReturnFiled.objects.get()
        self.assertEqual((filed.year_start, filed.arn), (FY, "AA2711250000001"))
        self.assertEqual(filed.figures["4"]["N"]["taxable"], {"$decimal": "110000.00"})
        expect(page.get_by_role("button", name="Delete")).to_have_count(0)

        # As filed now: the return reads its kept figures and says so.
        page.goto(f"{self.live_server_url}/app/accounts/gstr9?year=2025-26")
        expect(page.locator("main")).to_contain_text("Filed on 25 Nov 2026, ARN AA2711250000001")
        self.assertEqual(self.problems, [])

    @staticmethod
    def money_cells(book):
        sheet = next(rows for name, rows in book.items() if name != "About")
        return {value for row in sheet for value, form in row if form == "#,##0.00"}

    def test_a_clerk_is_not_offered_it(self):
        # The clerk reads the chart of accounts and nothing else in Accounts, so the module shows that screen alone,
        # with no menu: any of these offered would draw Accounts' menus, and the link with them.
        page = self.sign_in(self.login_for("Purchasing Clerk"), "/app/accounts/chart")
        expect(page.get_by_role("heading", name="Chart of accounts")).to_be_visible()
        for screen in ("GSTR-9 annual return", "GSTR-9C reconciliation", "Annual returns filed", "Statutory calendar"):
            expect(self.links(page, screen)).to_have_count(0)


class CalendarInTheBrowserTests(BrowserMixin, ChargesCase, StaticLiveServerTestCase):
    def test_the_ap_manager_sees_what_is_unpaid_pays_it_and_sees_a_void(self):
        # The calendar answers as on the plant's day (CalendarView asks timezone.localdate() and takes no day), and
        # October's deposit reads "Late" only after 7 November: unpinned, the day the test ran decided it (O895). The
        # live server answers in this process, so the view reads the day given here.
        read_on = mock.patch("apps.gst.annual_api.timezone", SimpleNamespace(localdate=lambda: READ_ON))
        read_on.start()
        self.addCleanup(read_on.stop)
        deduction = self.deducted("1000", D(2026, 10, 15))
        page = self.sign_in(self.login_for("AP Manager"), "/app/accounts/statutory-calendar?start=2026-11-01&end=2026-11-30")
        tds = page.locator("tbody tr", has_text="TDS deposit")
        expect(tds).to_contain_text("Late")
        expect(tds).to_contain_text("1,000.00")
        expect(page.locator("tbody tr", has_text="GSTR-1")).to_contain_text("Not filed")

        challan = self.pay(deduction, D(2026, 11, 12))
        page.reload()
        expect(page.locator("tbody tr", has_text="TDS deposit")).to_contain_text("All 1 deduction(s) from bills paid over")
        challan.void(on_date=D(2026, 11, 12))
        page.reload()
        expect(page.locator("tbody tr", has_text="TDS deposit")).to_contain_text("Late")
        page.locator("tbody tr", has_text="TDS deposit").get_by_role("link", name="Open").click()
        page.wait_for_url(re.compile(r"/accounts/tds-challans$"))
        self.assertEqual(self.problems, [])
