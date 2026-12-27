"""
O833 in the browser: the AP Manager pays June's 194H over by challan, and it pays the 440.00 deducted on a broker's
bill (calc_w3-gst/part3_o833.py); the Controller reads the April-June TDS return listing the broker's bill with the
challan; the challan voided, the return reads "Not paid over" again.
"""

import re
from decimal import Decimal

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.purchasing.models import TdsChallan
from apps.purchasing.tds import BrokerBillDeposit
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
