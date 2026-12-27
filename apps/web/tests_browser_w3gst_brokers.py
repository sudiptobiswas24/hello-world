"""
O833 in the browser: the AP Manager pays June's 194H over by challan, and it pays the 440.00 deducted on a broker's
bill (calc_w3-gst/part3_o833.py); the Controller reads the April-June TDS return listing the broker's bill with the
challan; the challan voided, the return reads "Not paid over" again.

Review of w3-gst (F2, calc_w3-gst/review_fix.py): June's 194H paid over on 8 July, a day past its due date, owes
s.201(1A) interest on the broker's 440.00: one month at 1.5% on 400 = 6.00. The AP Manager books it from what is owed
and reverses it; the Controller reads it and is not offered to book it.
"""

import datetime
import re
from decimal import Decimal

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.accounting.models import Account, AccountType
from apps.purchasing.models import TdsChallan
from apps.purchasing.tds import BrokerBillDeposit, TdsCharge
from apps.purchasing.tests_tds_brokers import BrokerTdsTestCase

from .tests_browser import BrowserMixin


class BrokerTdsInTheBrowserTests(BrowserMixin, BrokerTdsTestCase, StaticLiveServerTestCase):
    def test_the_june_challan_pays_the_brokers_tax_and_the_return_says_so(self):
        bill = self.broker_bill()
        page = self.sign_in(self.login_for("AP Manager"), "/app/accounts/tds-challans/new")
        page.get_by_label("Section").select_option(label="194H · Commission or brokerage")
        page.get_by_label("Deducted in").fill("2026-06-01")
        page.get_by_label("Paid on").fill("2026-07-05")
        page.get_by_role("combobox", name="From").fill("1010")
        page.get_by_role("option", name=re.compile("1010")).click()
        page.get_by_label("Challan number").fill("00001")
        page.get_by_label("BSR code").fill("0510001")
        page.get_by_label("Amount", exact=True).fill("440.00")
        page.get_by_role("button", name="Create", exact=True).click()
        page.wait_for_url(re.compile(r"/accounts/tds-challans/\d+$"))
        expect(page.locator("main")).to_contain_text("440.00")
        challan = TdsChallan.objects.get()
        self.assertEqual((challan.amount, BrokerBillDeposit.objects.get().broker_bill_id), (Decimal("440.00"), bill.pk))

        controller = self.sign_in(self.login_for("Controller"),
                                  "/app/accounts/tds-return?from=2026-04-01&to=2026-06-30", page=self.new_page())
        row = controller.get_by_role("row").filter(has_text=bill.number)
        expect(row).to_contain_text("194H")
        expect(row).to_contain_text("Shah Brokers")
        expect(row).to_contain_text("22,000.00")
        expect(row).to_contain_text("440.00")
        expect(row).to_contain_text("0510001/00001")

        # The reverse: the AP Manager voids the challan, and the broker's tax reads as not paid over.
        page.get_by_role("button", name="Void").click()
        expect(page.locator("main")).to_contain_text("Voided")
        self.assertIsNotNone(TdsChallan.objects.get().voided_entry_id)
        controller.reload()
        expect(controller.get_by_role("row").filter(has_text=bill.number)).to_contain_text("Not paid over")
        self.assertEqual(self.problems, [])

    def test_interest_on_the_brokers_tax_paid_over_late_is_booked_and_reversed(self):
        bill = self.broker_bill()
        Account.objects.create(code="6810", name="Interest on TDS", account_type=AccountType.EXPENSE)
        TdsChallan.pay(self.section, datetime.date(2026, 6, 1), datetime.date(2026, 7, 8), self.bank, "00001",
                       "0510001")
        path = "/app/accounts/tds-charges-owed?as_of=2026-07-10"
        controller = self.sign_in(self.login_for("Controller"), path)
        row = controller.locator("tbody tr", has_text=bill.number)
        expect(row).to_contain_text("Shah Brokers")
        expect(row).to_contain_text("6.00")
        # Every anchor named Book in the row, shown or not, once the row's figures are drawn (O883).
        expect(self.links(row, "Book")).to_have_count(0)

        page = self.sign_in(self.login_for("AP Manager"), path, page=self.new_page())
        row = page.locator("tbody tr", has_text=bill.number)
        expect(row).to_contain_text("6.00")
        row.get_by_role("link", name="Book").click()
        page.wait_for_url(re.compile(r"/accounts/tds-charges/new\?"))
        expect(page.get_by_role("combobox", name="Broker's bill")).to_be_visible()
        expect(page.get_by_role("combobox", name="Deduction")).to_have_count(0)
        page.get_by_role("combobox", name="Expense account").fill("6810")
        page.get_by_role("option", name=re.compile("6810")).click()
        page.get_by_label("Booked on").fill("2026-07-10")
        page.get_by_role("button", name="Create", exact=True).click()
        page.wait_for_url(re.compile(r"/accounts/tds-charges/\d+$"))
        expect(page.locator("main")).to_contain_text("Booked")
        expect(page.locator("main")).to_contain_text(f"{bill.number}, Shah Brokers")
        charge = TdsCharge.objects.get()
        self.assertEqual((charge.amount, charge.kind, charge.broker_bill_id, charge.deduction_id, charge.months),
                         (Decimal("6.00"), "late_deposit", bill.pk, None, 1))
        expect(page.locator("main")).to_contain_text("6.00")

        # The reverse: taken back while no challan has paid it, and owed to book again.
        page.get_by_role("button", name="Reverse").click()
        expect(page.get_by_role("button", name="Reverse")).to_have_count(0)
        expect(page.locator("main")).to_contain_text("Reversed")
        self.assertIsNotNone(TdsCharge.objects.get().reversed_on)
        page.goto(f"{self.live_server_url}{path}")
        expect(page.locator("tbody tr", has_text=bill.number).get_by_role("link", name="Book")).to_be_visible()
        self.assertEqual(self.problems, [])
