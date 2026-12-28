"""
Cancel is offered only where the order would take it (O681).

The order screens offered Cancel order on every order not yet cancelled. On an order shipped and invoiced in full
it asked "It cannot be undone?" and the server then refused: shipped or invoiced orders are corrected by a return
or a credit note, received or billed purchase orders by a return or a debit note. The record now says why it
refuses (not_cancellable, from the order's own refused_cancelling, which cancel() asks too), and the screen offers
no Cancel while that stands.
"""

import datetime
from decimal import Decimal

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.accounting.models import Account, AccountType
from apps.core.models import Company, Party, PartyRole, PartyRoleAssignment
from apps.purchasing.models import GoodsReceipt, GoodsReceiptLine, PurchaseOrder, PurchaseOrderLine

from .tests_browser import BrowserTestCase

SHIPPED = ("This order has been shipped or invoiced and cannot be cancelled. "
           "Return the goods or issue a credit note instead.")
RECEIVED = "Goods have been received against this order and it cannot be cancelled. Return them instead."


class CancelOfferedOnlyWhereItCanBeTests(BrowserTestCase):
    def record(self, page, path):
        """The record as the screen reads it, asked over the same session."""
        response = page.request.get(f"{self.live_server_url}/api/{path}")
        self.assertEqual(response.status, 200, response.text())
        return response.json()

    def test_a_rep_is_offered_no_cancel_on_a_shipped_order_and_is_on_one_not_yet_shipped(self):
        shipped = self.make_order(quantity="10", price="100")
        self.ship(shipped, "4")
        waiting = self.make_order(quantity="10", price="100")

        rep = self.sign_in(self.person("Sales Rep"), f"/app/sales/orders/{waiting.pk}")
        expect(rep.get_by_role("heading", name=waiting.number)).to_be_visible()
        expect(rep.get_by_role("button", name="Cancel order")).to_be_visible()
        self.assertEqual(self.record(rep, f"sales/sales-orders/{waiting.pk}/")["not_cancellable"], "")

        rep.goto(f"{self.live_server_url}/app/sales/orders/{shipped.pk}")
        # Wait for the shipped order itself before counting what is absent: the waiting one was drawn first.
        expect(rep.get_by_role("heading", name=shipped.number)).to_be_visible()
        expect(rep.get_by_role("button", name="Cancel order")).to_have_count(0)
        self.assertEqual(self.record(rep, f"sales/sales-orders/{shipped.pk}/")["not_cancellable"], SHIPPED)
        # The list asks nobody's refusals: it would ask every row.
        listed = {row["id"]: row for row in self.record(rep, "sales/sales-orders/")}
        self.assertEqual(listed[shipped.pk]["not_cancellable"], "")
        self.assertEqual(self.problems, [])


class PurchaseCancelOfferedOnlyWhereItCanBeTests(BrowserTestCase):
    def setUp(self):
        super().setUp()
        self.payable = Account.objects.create(code="2000", name="Payables", account_type=AccountType.LIABILITY)
        company = Company.get()
        company.default_payable_account = self.payable
        company.save()
        self.vendor = Party.objects.create(code="V-1", name="Granule House")
        PartyRoleAssignment.objects.create(party=self.vendor, role=PartyRole.VENDOR)

    def purchase_order(self):
        order = PurchaseOrder.objects.create(vendor=self.vendor, order_date=datetime.date(2026, 1, 1))
        PurchaseOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("10"),
                                         unit_price=Decimal("5"))
        order.confirm()
        return order

    def test_a_buyer_is_offered_no_cancel_on_an_order_received_and_is_on_one_still_awaited(self):
        received = self.purchase_order()
        receipt = GoodsReceipt.objects.create(purchase_order=received, receipt_date=datetime.date(2026, 1, 5))
        GoodsReceiptLine.objects.create(receipt=receipt, order_line=received.lines.get(), warehouse=self.warehouse,
                                        quantity_received=Decimal("4"))
        receipt.post()
        awaited = self.purchase_order()

        buyer = self.sign_in(self.person("Purchasing Clerk"), f"/app/purchasing/orders/{awaited.pk}")
        expect(buyer.get_by_role("heading", name=awaited.number)).to_be_visible()
        expect(buyer.get_by_role("button", name="Cancel order")).to_be_visible()

        buyer.goto(f"{self.live_server_url}/app/purchasing/orders/{received.pk}")
        expect(buyer.get_by_role("heading", name=received.number)).to_be_visible()
        expect(buyer.get_by_role("button", name="Cancel order")).to_have_count(0)
        response = buyer.request.get(f"{self.live_server_url}/api/purchasing/purchase-orders/{received.pk}/")
        self.assertEqual(response.json()["not_cancellable"], RECEIVED)
        self.assertEqual(self.problems, [])
