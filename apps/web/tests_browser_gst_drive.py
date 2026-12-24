"""
What driving the GST screens found (drive gst0 to gst8), each driven again as the person who does it:
every table 4 row of GSTR-3B and the credit held, a month whose 4(C) is below nil set off, and the set-off's
challan in the cash ledger and in 6.1.
"""

import datetime

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.gst.reversals import review
from apps.gst.setoff import GstSetOff
from apps.gst.tests_reversals import CreditLedgerTestCase, on

from .tests_browser import BrowserMixin


class Gstr3bInTheBrowserTests(BrowserMixin, CreditLedgerTestCase, StaticLiveServerTestCase):
    def test_every_table_4_row_and_the_credit_held_are_on_the_screen(self):
        # Drive gst0: 4(A)(1), 4(B), 4(C), 4(D) and the held list were missing, and the warning cited "itc_held".
        held = self.bill_on(self.vendor, "10000", datetime.date(2026, 9, 10))  # in no GSTR-2B: held
        page = self.sign_in(self.person("GST Officer"), "/app/accounts/gst?period=2026-09")
        four = page.get_by_role("table", name="GSTR-3B table 4, eligible ITC")
        for row in ("4(A)(1) Import of goods", "4(A)(5) All other ITC", "4(B)(1) Reversed", "4(B)(2) Reversed",
                    "4(C) Net ITC available", "4(D)(1) Reclaimed", "4(D)(2) Ineligible"):
            expect(four).to_contain_text(row)
        expect(four.locator("tr", has_text="4(A)(2)")).to_contain_text("Not compiled here: import of services")
        listed = page.get_by_role("table", name="Credit held, not claimed this month")
        expect(listed).to_contain_text(held.number)
        expect(listed).to_contain_text("Not in any GSTR-2B to 2026-09.")
        expect(listed).to_contain_text("900.00")
        warning = page.locator(".note.warn")
        expect(warning).to_contain_text("carry 1,800.00 of input credit not claimed this month")
        expect(warning).not_to_contain_text("itc_held")
        self.assertEqual(self.problems, [])

    def test_a_month_whose_4c_is_below_nil_is_set_off_and_its_challan_is_in_the_cash_ledger(self):
        # Drive gst3 and gst5: the working refused for good; the cash ledger and 6.1 read reverse-charge challans only.
        self.claimed_bill()  # May's credit, 900 + 900, claimed in May's filed return
        with on(datetime.date(2026, 11, 15)):
            review()  # Rule 37: taken back in November, nothing claimed there
        payer = self.person("AP Manager")
        page = self.sign_in(payer, "/app/accounts/gst-set-off-working?month=2026-11-01&date=2026-12-20")
        expect(page.locator("main")).to_contain_text("4(C) below nil, payable")
        cgst = page.locator("tbody tr", has_text="CGST").first
        expect(cgst).to_contain_text("-900.00")
        expect(cgst).to_contain_text("900.00")
        expect(page.locator("main")).not_to_contain_text("Refused")
        with on(datetime.date(2026, 12, 20)):
            GstSetOff.make("2026-11", datetime.date(2026, 12, 20), bank_account=self.bank, cpin="26122000012345")
        officer = self.person("GST Officer")
        page = self.sign_in(officer, "/app/accounts/gst-cash-ledger", page=self.new_page())
        expect(page.locator("tbody tr", has_text="CGST").first).to_contain_text("900.00")
        page.goto(f"{self.live_server_url}/app/accounts/gst?period=2026-11")
        paid = page.get_by_role("table", name="6.1 Paid by the set-off")
        expect(paid).to_contain_text("challan CPIN 26122000012345")
        expect(paid.locator("tr", has_text="Tax paid in cash")).to_contain_text("900.00")
        six = page.get_by_role("table", name="6.1 Payment of tax")
        expect(six.locator("tr", has_text="4(C) below nil")).to_contain_text("900.00")
        self.assertEqual(self.problems, [])
