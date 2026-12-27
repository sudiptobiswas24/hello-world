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
        # Each quantity at its own places, not in the money style (O839): 600 kg reads 600, not 600.00.
        self.assertIn("<v>600</v>", sheet)
        self.assertNotIn("<v>600.00</v>", sheet)
        self.assertNotIn("<v>200</v>", sheet)  # not yet due: the workbook took the screen's "Overdue only"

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


class ReorderInTheBrowserTests(ReceivingCase):
    """
    The AP Manager sets a reorder rule that asks as them, raises its requisition from the reorder screen, calls it
    off, and the night drafts it again; nothing is asked for twice. 15 kg on the shelf, minimum 20, target 100: 85.
    """

    def setUp(self):
        super().setUp()
        from apps.inventory.models import MovementType, StockMovement

        self.asha = Party.objects.create(code="E-ASHA", name="Asha Stores")
        PartyRoleAssignment.objects.create(party=self.asha, role=PartyRole.EMPLOYEE)
        StockMovement.objects.create(item=self.polymer, warehouse=self.warehouse, movement_type=MovementType.RECEIPT,
                                     uom=self.kg, quantity=Decimal("15"), unit_cost=Decimal("95"),
                                     occurred_at=timezone.now())

    def short_row(self, page):
        return page.get_by_role("table", name="Under its reorder point").locator("tbody tr", has_text="PP-RAFFIA")

    def test_a_rule_asks_as_its_maker_raised_by_hand_called_off_and_drafted_by_the_night(self):
        from django.core.management import call_command

        from apps.hr.models import Employee
        from apps.purchasing.models import PurchaseRequisition, ReorderRule, RequisitionStatus

        ap = self.person("AP Manager")
        Employee.objects.create(party=self.asha, employee_number="E-ASHA", hire_date=datetime.date(2020, 1, 1),
                                user=ap)
        page = self.sign_in(ap, "/app/purchasing/reorder-rules/new")
        page.get_by_role("combobox", name="Item").fill("PP-RAFFIA")
        page.get_by_role("option", name=re.compile("PP-RAFFIA")).click()
        page.get_by_label("Warehouse").select_option(label="Main")
        page.get_by_label("Minimum", exact=True).fill("20")
        page.get_by_label("Target", exact=True).fill("100")
        page.get_by_role("button", name="Create", exact=True).click()
        page.wait_for_url(re.compile(r"/purchasing/reorder-rules/\d+$"))
        rule = ReorderRule.objects.get()
        self.assertEqual(rule.requested_by, self.asha)  # left blank: the employee whose login made it

        page.goto(self.url("/purchasing/reorder"))
        row = self.short_row(page)
        cells = row.locator("td")
        expect(cells.nth(2)).to_have_text("15")  # on hand
        expect(cells.nth(4)).to_have_text("0")  # asked for
        expect(cells.nth(6)).to_have_text("15")  # projected
        expect(cells.nth(7)).to_have_text("20")  # minimum
        expect(cells.nth(8)).to_have_text("85")  # to order
        expect(cells.nth(10)).to_have_text("Asha Stores")

        page.get_by_role("button", name="Raise a requisition").click()
        self.toast(page, "Requisition drafted")
        page.wait_for_url(re.compile(r"/purchasing/requisitions/\d+$"))
        raised = PurchaseRequisition.objects.get()
        line = raised.lines.get()
        self.assertEqual((raised.requested_by, line.quantity, line.reorder_rule), (self.asha, Decimal("85"), rule))

        # Asked for, it is no longer short, and the screen says who asked for it so nobody asks again.
        page.goto(self.url("/purchasing/reorder"))
        expect(page.get_by_text("Nothing is under its reorder point, net of what is on order and asked for.")).to_be_visible()
        asked = page.get_by_role("region", name="Asked for by the rules").locator("tbody tr", has_text="PP-RAFFIA")
        expect(asked.locator("td").nth(6)).to_have_text("85")
        expect(asked.locator("td").nth(7)).to_have_text("85")
        expect(asked).to_contain_text("Asha Stores")
        expect(page.get_by_role("button", name="Raise a requisition")).to_have_count(0)

        # The reverse: called off, it asks for nothing, and the 85 is short again.
        asked.get_by_role("link", name="Draft").click()
        page.wait_for_url(re.compile(rf"/purchasing/requisitions/{raised.pk}$"))
        page.get_by_role("button", name="Cancel", exact=True).click()
        expect(page.locator(".pill", has_text="cancelled")).to_be_visible()
        raised.refresh_from_db()
        self.assertEqual(raised.status, RequisitionStatus.CANCELLED)
        page.goto(self.url("/purchasing/reorder"))
        expect(self.short_row(page).locator("td").nth(8)).to_have_text("85")
        expect(page.get_by_text("The rules have asked for nothing that is still waiting.")).to_be_visible()

        # The night drafts it from the rule's asker; the same night run again drafts nothing more.
        call_command("reorder_nightly", stdout=io.StringIO())
        call_command("reorder_nightly", stdout=io.StringIO())
        night = PurchaseRequisition.objects.exclude(pk=raised.pk).get()
        self.assertEqual((night.status, night.requested_by, night.lines.get().quantity),
                         (RequisitionStatus.DRAFT, self.asha, Decimal("85")))
        page.reload()
        expect(page.get_by_role("region", name="Asked for by the rules").locator("tbody tr", has_text="PP-RAFFIA")
               .locator("td").nth(7)).to_have_text("85")
        expect(page.get_by_text("Nothing is under its reorder point, net of what is on order and asked for.")).to_be_visible()
        self.assertEqual(self.problems, [])

    def test_the_purchase_manager_reads_it_and_is_not_offered_the_raise(self):
        from apps.purchasing.models import ReorderRule

        ReorderRule.objects.create(item=self.polymer, warehouse=self.warehouse, minimum=Decimal("20"),
                                   target=Decimal("100"), requested_by=self.asha)
        manager = self.sign_in(self.person("Purchase Manager"), "/app/purchasing/reorder")
        expect(self.short_row(manager).locator("td").nth(8)).to_have_text("85")
        expect(manager.get_by_role("button", name="Raise a requisition")).to_have_count(0)
        # Reads no rules, so the item is not a way into one (a 403 there would fail the test below).
        expect(self.short_row(manager).locator("a")).to_have_count(0)
        self.assertEqual(self.problems, [])

