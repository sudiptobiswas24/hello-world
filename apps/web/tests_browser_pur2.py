"""
Wave 2, purchasing part 2 (w2-pur), in a browser by the people who do the work: the buyer chasing what vendors still
owe (pending and overdue order lines, with its workbook), the reorder rules drafting a requisition overnight and
never twice for one need, and the purchasing endpoints that had no screen. Every figure the screen shows is read back
from the database.
"""

import datetime
import io
import re
import zipfile
from decimal import Decimal

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from django.utils import timezone

from apps.core.models import Party, PartyRole, PartyRoleAssignment

from .tests_browser_receiving import ReceivingCase


class PendingOrderLinesInTheBrowserTests(ReceivingCase):
    """The clerk gives an order its buyer, then reads that buyer's overdue lines and takes them away as a workbook."""

    def setUp(self):
        super().setUp()
        from apps.purchasing.models import GoodsReceipt, GoodsReceiptLine, PurchaseOrder, PurchaseOrderLine

        today = timezone.localdate()
        self.mohan = Party.objects.create(code="E-MOHAN", name="Mohan Buyer")
        PartyRoleAssignment.objects.create(party=self.mohan, role=PartyRole.EMPLOYEE)
        self.dana = Party.objects.create(code="E-DANA", name="Dana Buyer")
        PartyRoleAssignment.objects.create(party=self.dana, role=PartyRole.EMPLOYEE)
        self.order_ = PurchaseOrder.objects.create(vendor=self.supplier, order_date=today - datetime.timedelta(days=15))
        late = PurchaseOrderLine.objects.create(order=self.order_, item=self.polymer, uom=self.kg,
                                                quantity=Decimal("1000"), unit_price=Decimal("95"),
                                                warehouse=self.warehouse,
                                                expected_date=today - datetime.timedelta(days=10))
        PurchaseOrderLine.objects.create(order=self.order_, item=self.polymer, uom=self.kg, quantity=Decimal("200"),
                                         unit_price=Decimal("95"), warehouse=self.warehouse,
                                         expected_date=today + datetime.timedelta(days=5))
        self.order_.confirm()
        receipt = GoodsReceipt.objects.create(purchase_order=self.order_, receipt_date=today - datetime.timedelta(days=5))
        GoodsReceiptLine.objects.create(receipt=receipt, order_line=late, warehouse=self.warehouse,
                                        quantity_received=Decimal("400"))
        receipt.post()

    def test_the_buyer_given_then_their_overdue_lines_and_the_workbook(self):
        clerk = self.sign_in(self.person("Purchasing Clerk"), f"/app/purchasing/orders/{self.order_.pk}")
        clerk.get_by_role("combobox", name="Buyer").fill("Mohan")
        clerk.get_by_role("option", name=re.compile("Mohan Buyer")).click()
        clerk.get_by_role("button", name="Save").click()
        self.toast(clerk, "Saved")
        self.order_.refresh_from_db()
        self.assertEqual(self.order_.buyer, self.mohan)

        clerk.goto(self.url("/purchasing/pending-lines"))
        late = clerk.locator("tbody tr", has_text="1,000")
        expect(late).to_contain_text("Mohan Buyer")
        expect(late).to_contain_text("400")  # received
        expect(late).to_contain_text("600")  # still to come
        expect(late.locator("td").last).to_have_text("10")
        expect(clerk.locator("tbody tr", has_text="200")).to_contain_text("Polymer Supplier")

        clerk.get_by_label("Show").select_option("true")
        expect(clerk.locator("tbody tr:not(.skeleton)")).to_have_count(1)
        expect(clerk.locator("tbody tr").first).to_contain_text("600")
        with clerk.expect_download() as got:
            clerk.get_by_role("link", name="Excel").click()
        sheet = zipfile.ZipFile(io.BytesIO(open(got.value.path(), "rb").read())).read(
            "xl/worksheets/sheet1.xml").decode()
        self.assertIn(self.order_.number, sheet)
        self.assertIn("Mohan Buyer", sheet)
        self.assertIn("<v>600.00</v>", sheet)
        self.assertNotIn("<v>200.00</v>", sheet)  # not yet due: the workbook took the screen's "Overdue only"

        # The edit: handed to another buyer once confirmed, and the report lists it under them, not Mohan.
        clerk.goto(self.url(f"/purchasing/orders/{self.order_.pk}"))
        buyer = clerk.get_by_role("combobox", name="Buyer")
        expect(buyer).to_have_value("Mohan Buyer")
        buyer.fill("Dana")
        clerk.get_by_role("option", name=re.compile("Dana Buyer")).click()
        clerk.get_by_role("button", name="Save").click()
        self.toast(clerk, "Saved")
        self.order_.refresh_from_db()
        self.assertEqual(self.order_.buyer, self.dana)
        clerk.goto(self.url(f"/purchasing/pending-lines?buyer={self.mohan.pk}"))
        expect(clerk.get_by_text("No vendor owes anything on a confirmed order.")).to_be_visible()
        clerk.goto(self.url(f"/purchasing/pending-lines?buyer={self.dana.pk}"))
        expect(clerk.locator("tbody tr", has_text="1,000")).to_contain_text("Dana Buyer")
        self.assertEqual(self.problems, [])

    def test_payroll_is_not_offered_it(self):
        payroll = self.sign_in(self.person("Payroll Officer"), "/app/")
        expect(self.links(payroll, "Pending order lines")).to_have_count(0)
