"""
A list and a report downloaded as Excel from their own screens, by the people who read them: the AR Manager's
posted invoices, the Stores Manager's stock value. The workbook holds what the screen shows, figures as numbers,
days as Excel's dates, and the narrowing on its About sheet.

Excel's day numbers, worked in /home/user/work/calc_w2-plat/excel_scenarios.py: 2026-03-01 is 46082, 2026-04-01
46113, 2026-05-01 46143. The posted invoices total 1,525.50 (1,250.50 + 200 + 75); 100 widgets at 5.00 are 500.00.
"""

import datetime
from decimal import Decimal

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.core.models import Party, PartyRole, PartyRoleAssignment
from apps.inventory.tests_adjustments import AdjustmentTestCase

from .tests_browser import BrowserMixin, BrowserTestCase
from .tests_export import read_workbook


def downloaded(test, page, within=None, button="Excel"):
    """The workbook the button saves, read; `within` the part of the page whose button it is."""
    with page.expect_download() as downloading:
        (within or page).get_by_role("button", name=button, exact=True).click()
    download = downloading.value
    test.assertTrue(download.suggested_filename.endswith(".xlsx"), download.suggested_filename)
    with open(download.path(), "rb") as handle:
        return download.suggested_filename, read_workbook(handle.read())


class ListToExcelInTheBrowserTests(BrowserTestCase):
    def test_the_posted_invoices_download_as_the_list_shows_them(self):
        bolt = Party.objects.create(code="C-2", name="Bolt Traders", default_currency=self.usd)
        PartyRoleAssignment.objects.create(party=bolt, role=PartyRole.CUSTOMER)
        self.invoice(self.customer, datetime.date(2026, 3, 1), "1250.50")
        self.invoice(bolt, datetime.date(2026, 4, 1), "200")
        self.invoice(self.customer, datetime.date(2026, 5, 1), "75")
        self.invoice(bolt, datetime.date(2026, 5, 2), "80", post=False)
        page = self.sign_in(self.person("AR Manager"), "/app/sales/invoices")
        page.get_by_role("button", name="Posted", exact=True).click()
        expect(page.locator(".pager .count")).to_have_text("1–3 of 3")
        name, book = downloaded(self, page)
        self.assertEqual(name, "invoices.xlsx")
        self.toast(page, "Downloaded invoices.xlsx")
        header, *rows = book["Invoices"]
        labels = [value for value, _ in header]
        self.assertEqual(labels[:6], ["Number", "Customer", "Date", "Due", "Total", "Due now"])
        self.assertEqual(len(rows), 3)
        date, total = labels.index("Date"), labels.index("Total")
        self.assertEqual(sorted(row[date] for row in rows), [(Decimal("46082"), "dd-mm-yyyy"),
                                                             (Decimal("46113"), "dd-mm-yyyy"),
                                                             (Decimal("46143"), "dd-mm-yyyy")])
        self.assertEqual(sorted(row[total][0] for row in rows), [Decimal("75.00"), Decimal("200.00"), Decimal("1250.50")])
        self.assertEqual({row[total][1] for row in rows}, {"#,##0.00"})
        self.assertEqual(sum(row[total][0] for row in rows), Decimal("1525.50"))
        # What the screen draws in its own words goes as those words: a posted invoice's number, its state.
        self.assertTrue(all(row[0][1] == "text" and row[0][0] != "Draft" for row in rows), rows)
        self.assertEqual({row[labels.index("State")][0] for row in rows}, {"Unpaid"})
        about = {row[0][0]: row[1][0] for row in book["About"] if len(row) > 1}
        self.assertEqual((about["Narrowed by"], about["Rows"]), ("Posted", Decimal("3")))
        self.assertEqual(self.problems, [])


class ReportToExcelInTheBrowserTests(BrowserMixin, AdjustmentTestCase, StaticLiveServerTestCase):
    def test_the_stock_value_downloads_with_its_total(self):
        self.stock("100", "5")
        page = self.sign_in(self.person("Stores Manager"), "/app/stores/value")
        expect(page.locator("tbody")).to_contain_text("Widget")
        name, book = downloaded(self, page)
        self.assertEqual(name, "stock-value.xlsx")
        header, row, foot = book["Stock value"]
        self.assertEqual([value for value, _ in header], ["Item", "Name", "Warehouse", "Quantity", "Cost each", "Value"])
        self.assertEqual((row[1][0], row[3][0], row[4][0], row[5]), ("Widget", Decimal("100"), Decimal("5"),
                                                                     (Decimal("500.00"), "#,##0.00")))
        self.assertEqual((foot[0][0], foot[5]), ("Total", (Decimal("500.00"), "#,##0.00")))
        about = {line[0][0]: line[1][0] for line in book["About"] if len(line) > 1}
        self.assertTrue(about["Narrowed by"].startswith("As at: "), about)
        self.assertEqual(self.problems, [])
