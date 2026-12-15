"""
Buying, in a browser, by the people who do it here: the buyer orders,
the store takes the goods in and names the batch on the bags, accounts
bill it and pay. Each step is read back from the database and the
ledger, not just the screen. Then the refusals a screen must show.
"""

import datetime
import re
from decimal import Decimal

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.accounting.models import Account, AccountType, Payment
from apps.core.models import Company, Party, PartyRole, PartyRoleAssignment
from apps.inventory.models import Item
from apps.inventory.tracking import Lot
from apps.purchasing.models import (
    Bill,
    GoodsReceipt,
    PurchaseApprovalPolicy,
    PurchaseOrder,
    PurchaseOrderLine,
)

from .tests_browser import BrowserTestCase


class PurchasingInTheBrowserTests(BrowserTestCase):
    def setUp(self):
        super().setUp()
        self.payable = Account.objects.create(code="2000", name="Payables", account_type=AccountType.LIABILITY)
        company = Company.get()
        company.default_payable_account = self.payable
        company.default_bank_account = self.bank
        company.save()
        self.vendor = Party.objects.create(code="V-1", name="Granule House", default_currency=self.usd)
        PartyRoleAssignment.objects.create(party=self.vendor, role=PartyRole.VENDOR)

    def url(self, path):
        return f"{self.live_server_url}/app{path}"

    def kept_by_batch(self):
        """An item kept by batch from the day it is made: the widget has stock, and tracking is fixed once stock has
        moved (L5)."""
        return Item.objects.create(sku="PP-GRAN", name="PP granule", uom=self.uom, tracking="lot")

    def raise_order(self, page, quantity, price=None, sku="WDG-1"):
        page.goto(self.url("/purchasing/orders/new"))
        page.get_by_role("combobox", name="Vendor").fill("Granule")
        page.get_by_role("option", name=re.compile("Granule House")).click()
        page.get_by_role("button", name="Create", exact=True).click()
        page.wait_for_url(re.compile(r"/purchasing/orders/\d+$"))
        page.get_by_role("combobox", name="Item to add").fill(sku)
        page.get_by_role("option", name=re.compile(sku)).click()
        page.get_by_label("Quantity to add").fill(quantity)
        if price:
            page.get_by_label("Unit price to add").fill(price)
        page.get_by_role("button", name="Add line").click()
        return PurchaseOrder.objects.get(pk=int(page.url.rsplit("/", 1)[1]))

    def test_a_debit_note_with_gst_on_a_bill_the_old_system_booked(self):
        from decimal import Decimal

        from apps.accounting.models import Tax
        from apps.purchasing.models import BillLine

        gst = Tax.objects.create(code="GST18", name="GST 18%", rate=Decimal("18"),
                                 collected_account=Account.objects.create(
                                     code="2291", name="GST out", account_type=AccountType.LIABILITY),
                                 paid_account=Account.objects.create(
                                     code="1391", name="GST in", account_type=AccountType.ASSET))
        expense = Account.objects.create(code="5191", name="Granules", account_type=AccountType.EXPENSE)
        old = Bill.objects.create(vendor=self.vendor, bill_date="2026-09-10", reference="V/9",
                                  payable_account=self.payable, currency=self.usd, is_opening_balance=True)
        BillLine.objects.create(bill=old, description="Opening balance: V/9", quantity=Decimal("1"),
                                unit_price=Decimal("590"), expense_account=expense)
        old.post()
        ap = self.sign_in(self.person("AP Manager"), f"/app/purchasing/bills/{old.pk}")
        ap.get_by_role("button", name="Debit note with GST").click()
        form = ap.get_by_role("form", name="Debit note with GST")
        form.get_by_label("Line 1 what").fill("Short weight on V/9")
        form.get_by_label("Line 1 price").fill("50")
        form.get_by_label("Line 1 tax").select_option(label=gst.name)
        form.get_by_label("Line 1 account").select_option(label="5191 · Granules")
        form.get_by_role("button", name="Post it").click()
        expect(ap.locator(".toast", has_text="posted").first).to_be_visible()
        note = Bill.objects.get(debits=old)
        self.assertEqual((note.total(), note.corrects_old_supply), (Decimal("59.00"), True))
        old.refresh_from_db()
        self.assertEqual(old.amount_due(), Decimal("531.00"))
        self.assertEqual(self.problems, [])

    def test_an_order_from_first_line_to_the_vendor_paid(self):
        granule = self.kept_by_batch()

        # The buyer orders at the price agreed on the phone. They may not
        # take goods in.
        buyer = self.sign_in(self.person("Purchasing Clerk"), "/app/purchasing/orders")
        order = self.raise_order(buyer, "100", price="4", sku="PP-GRAN")
        expect(buyer.locator(".lines tbody tr", has_text="PP granule")).to_have_count(1)
        buyer.get_by_role("button", name="Confirm", exact=True).click()
        expect(buyer.locator(".pill", has_text="confirmed")).to_be_visible()
        order.refresh_from_db()
        line = order.lines.get()
        self.assertEqual((order.status, line.quantity, line.unit_price), ("confirmed", Decimal("100"), Decimal("4")))
        expect(buyer.get_by_role("button", name="Receive", exact=True)).to_have_count(0)

        # The store takes it in, names the batch, and posts.
        store = self.new_page()
        self.sign_in(self.person("Warehouse Staff"), f"/app/purchasing/orders/{order.pk}", page=store)
        store.get_by_role("button", name="Receive", exact=True).click()
        store.wait_for_url(re.compile(r"/purchasing/goods-in/\d+$"))
        receipt = GoodsReceipt.objects.get(pk=int(store.url.rsplit("/", 1)[1]))
        expect(store.get_by_role("note")).to_contain_text("Name the batch")
        batch = store.get_by_label("Batch of PP-GRAN - PP granule")
        batch.fill("PP-2611-A")
        batch.press("Enter")
        expect(store.get_by_role("note")).to_have_count(0)
        store.get_by_role("button", name="Post receipt").click()
        expect(store.locator(".pill", has_text="Received")).to_be_visible()
        receipt.refresh_from_db()
        self.assertTrue(receipt.posted)
        lot = Lot.objects.get(item=granule, code="PP-2611-A")
        self.assertEqual(lot.on_hand_at(self.warehouse), Decimal("100"))
        self.assertEqual(self.balance(self.grni), Decimal("-400.00"))

        # Accounts bill it from the order, and pay it.
        accounts = self.new_page()
        self.sign_in(self.person("AP Manager"), f"/app/purchasing/orders/{order.pk}", page=accounts)
        accounts.get_by_role("button", name="Bill", exact=True).click()
        accounts.wait_for_url(re.compile(r"/purchasing/bills/\d+$"))
        bill = Bill.objects.get(pk=int(accounts.url.rsplit("/", 1)[1]))
        accounts.get_by_role("button", name="Post", exact=True).click()
        expect(accounts.locator(".toast", has_text="posted").first).to_be_visible()
        bill.refresh_from_db()
        self.assertTrue(bill.posted)
        self.assertEqual(bill.amount_due(), Decimal("400.00"))
        self.assertEqual(self.balance(self.grni), Decimal("0.00"))
        self.assertEqual(self.balance(self.payable), Decimal("-400.00"))

        accounts.get_by_role("link", name="Pay", exact=True).click()
        accounts.get_by_label("Amount").fill("400")
        accounts.get_by_label("Reference").fill("NEFT 7781")
        accounts.get_by_role("button", name="Record and post").click()
        accounts.wait_for_url(re.compile(r"/purchasing/payments/\d+\?bill="))
        payment = Payment.objects.get(reference="NEFT 7781")
        self.assertEqual((payment.posted, payment.direction, payment.party), (True, "disbursement", self.vendor))
        row = accounts.locator("tr.highlight")
        expect(row).to_contain_text(bill.number)
        row.get_by_role("button", name="Apply").click()
        expect(accounts.get_by_text("All applied")).to_be_visible()
        bill.refresh_from_db()
        self.assertEqual(bill.amount_due(), Decimal("0.00"))
        self.assertEqual(self.balance(self.payable), Decimal("0.00"))
        self.assertEqual(self.balance(self.bank), Decimal("-400.00"))
        self.assertEqual(self.problems, [])

    def test_a_line_with_no_agreed_price_is_refused_in_words(self):
        buyer = self.sign_in(self.person("Purchasing Clerk"), "/app/purchasing/orders")
        order = self.raise_order(buyer, "10")
        expect(buyer.locator(".toast-bad", has_text="No agreed price")).to_be_visible()
        self.assertEqual(order.lines.count(), 0)

    def test_an_order_over_the_limit_waits_for_a_signature(self):
        PurchaseApprovalPolicy.objects.create(code="STD", name="Standard", max_order_value=Decimal("100"))
        buyer = self.sign_in(self.person("Purchasing Clerk"), "/app/purchasing/orders")
        order = self.raise_order(buyer, "100", price="4")
        expect(buyer.get_by_role("note")).to_contain_text("above the 100")
        expect(buyer.get_by_role("button", name="Approve", exact=True)).to_have_count(0)
        buyer.get_by_role("button", name="Confirm", exact=True).click()
        expect(buyer.locator(".toast-bad", has_text="needs approval")).to_be_visible()
        order.refresh_from_db()
        self.assertEqual(order.status, "draft")

        # Signed by the Purchase Manager, who pays nothing (g98: the AP Manager pays, so approves nothing).
        approver = self.new_page()
        self.sign_in(self.person("Purchase Manager"), f"/app/purchasing/orders/{order.pk}", page=approver)
        approver.get_by_role("button", name="Approve", exact=True).click()
        expect(approver.get_by_role("note")).to_have_count(0)
        order.refresh_from_db()
        self.assertIsNotNone(order.approved_at)

        buyer.reload()
        buyer.get_by_role("button", name="Confirm", exact=True).click()
        expect(buyer.locator(".pill", has_text="confirmed")).to_be_visible()

    def test_a_tracked_receipt_without_its_batch_is_refused_and_stays_a_draft(self):
        granule = self.kept_by_batch()
        order = PurchaseOrder.objects.create(vendor=self.vendor, order_date="2026-03-01")
        order.lines.create(item=granule, uom=self.uom, quantity=Decimal("5"), unit_price=Decimal("4"))
        order.confirm()
        receipt = order.create_receipt(warehouse=self.warehouse)
        store = self.sign_in(self.person("Warehouse Staff"), f"/app/purchasing/goods-in/{receipt.pk}")
        store.get_by_role("button", name="Post receipt").click()
        expect(store.locator(".toast-bad", has_text="must say which")).to_be_visible()
        expect(store.locator(".pill", has_text="Draft")).to_be_visible()
        receipt.refresh_from_db()
        self.assertFalse(receipt.posted)

    def test_stock_on_hand_reads_the_ledger(self):
        page = self.sign_in(self.person("Stores Manager"), "/app/stores/on-hand")
        row = page.locator("tbody tr", has_text="WDG-1")
        expect(row).to_contain_text("500")
        expect(row).to_contain_text("2,000.00")  # 500 at 4
        page.get_by_label("Find an item").fill("nothing like it")
        expect(page.get_by_text("No item held matches that.")).to_be_visible()

    def test_the_store_reads_quantities_on_hand_not_their_worth(self):
        # O331: Warehouse Staff see what is on the shelf, not what it is worth.
        page = self.sign_in(self.person("Warehouse Staff"), "/app/stores/on-hand")
        row = page.locator("tbody tr", has_text="WDG-1")
        expect(row).to_contain_text("500")
        expect(row).not_to_contain_text("2,000.00")
        expect(page.get_by_role("columnheader", name="Worth")).to_have_count(0)

    def test_every_role_opens_what_it_reads_without_being_refused(self):
        from django.contrib.auth.models import Permission

        order = PurchaseOrder.objects.create(vendor=self.vendor, order_date="2026-03-01")
        order.lines.create(item=self.item, uom=self.uom, quantity=Decimal("5"), unit_price=Decimal("4"))
        order.confirm()
        receipt = order.create_receipt(warehouse=self.warehouse)
        receipt.post()
        bill = order.create_bill(self.payable)
        bill.post()
        screens = [
            ("purchasing.view_purchaseorder", f"/purchasing/orders/{order.pk}", order.number),
            ("purchasing.view_goodsreceipt", f"/purchasing/goods-in/{receipt.pk}", receipt.number),
            ("purchasing.view_bill", f"/purchasing/bills/{bill.pk}", bill.number),
            ("core.view_party", f"/purchasing/vendors/{self.vendor.pk}", self.vendor.name),
            ("inventory.view_stockmovement", "/stores/on-hand", "Stock on hand"),
            ("purchasing.view_purchaseorder", "/purchasing/aging", "Payables by age"),
        ]
        for role in ["Purchasing Clerk", "Warehouse Staff", "AP Manager", "Sales Rep"]:
            with self.subTest(role=role):
                person = self.person(role)
                held = {f"{app}.{code}" for app, code in Permission.objects.filter(
                    group__user=person).values_list("content_type__app_label", "codename")}
                page = self.new_page()
                self.sign_in(person, "/app/", page=page)
                for permission, path, heading in screens:
                    if permission not in held:
                        continue
                    page.goto(self.url(path))
                    expect(page.locator("main").first).to_contain_text(heading)
                    page.wait_for_load_state("networkidle")
                self.assertEqual(self.problems, [], role)

    def test_a_short_delivery_is_closed_short_and_reopened_by_the_buyer(self):
        from apps.purchasing.models import GoodsReceiptLine, PurchaseOrderLine

        order = PurchaseOrder.objects.create(vendor=self.vendor, order_date=datetime.date(2026, 3, 1),
                                             currency=self.usd)
        line = PurchaseOrderLine.objects.create(order=order, item=self.item, uom=self.uom,
                                                quantity=Decimal("10"), unit_price=Decimal("4"))
        order.confirm()
        receipt = GoodsReceipt.objects.create(purchase_order=order, receipt_date=datetime.date(2026, 3, 2))
        GoodsReceiptLine.objects.create(receipt=receipt, order_line=line, warehouse=self.warehouse,
                                        quantity_received=Decimal("7"))
        receipt.post()

        buyer = self.sign_in(self.person("Purchasing Clerk"), f"/app/purchasing/orders/{order.pk}")
        row = buyer.locator(".lines tbody tr", has_text="Widget")
        row.get_by_role("button", name=re.compile(r"^Close .*Widget short$")).click()
        close = row.get_by_role("button", name="Close", exact=True)
        expect(close).to_be_disabled()  # no reason, no close
        row.get_by_label(re.compile(r"^Why the rest of .*Widget will not come$")).fill("Vendor out of stock till March")
        close.click()
        expect(row.get_by_text("Closed short")).to_be_visible()
        line.refresh_from_db()
        self.assertEqual((line.closed_short_reason, line.quantity_open()),
                         ("Vendor out of stock till March", Decimal("0")))

        row.get_by_role("button", name="Reopen").click()
        expect(row.get_by_role("button", name=re.compile(r"^Close .*Widget short$"))).to_be_visible()
        line.refresh_from_db()
        self.assertEqual(line.quantity_open(), Decimal("3"))

        store = self.new_page()
        self.sign_in(self.person("Warehouse Staff"), f"/app/purchasing/orders/{order.pk}", page=store)
        expect(store.locator(".lines tbody tr", has_text="Widget")).to_be_visible()
        expect(store.get_by_role("button", name=re.compile("short$"))).to_have_count(0)
        self.assertEqual(self.problems, [])

    def test_a_purchase_order_scanned_at_the_gate_opens_a_draft_receipt(self):
        order = PurchaseOrder.objects.create(vendor=self.vendor, order_date=datetime.date(2026, 1, 1))
        PurchaseOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("10"),
                                         unit_price=Decimal("5"))
        order.confirm()
        gate = self.sign_in(self.person("Warehouse Staff"), "/app/purchasing/receive-by-scan")
        box = gate.get_by_label("Purchase order")
        box.fill("PO-NOWHERE")
        box.press("Enter")
        expect(gate.get_by_role("alert")).to_contain_text("No purchase order is numbered PO-NOWHERE.")
        box.fill(order.number)
        box.press("Enter")
        gate.wait_for_url(re.compile(r"/purchasing/goods-in/\d+$"))
        receipt = GoodsReceipt.objects.get(purchase_order=order)
        self.assertEqual((receipt.posted, receipt.lines.count()), (False, 1))
        self.assertEqual(self.problems, [])

    def test_a_scan_before_the_warehouses_have_come_waits_for_them(self):
        """
        A hand scanner types the moment the screen opens. The receipt goes to the warehouse "Arrives at" shows,
        and until the list has come it shows none: the scan was sent naming none, refused for an order line
        that names none either, and no receipt opened. A gate lane under load met it (g51, PostgreSQL). Here
        the list is held until the order has been looked up, the worst case.
        """
        order = PurchaseOrder.objects.create(vendor=self.vendor, order_date=datetime.date(2026, 1, 1))
        PurchaseOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("10"),
                                         unit_price=Decimal("5"))
        order.confirm()
        held = []
        self.page.route(re.compile(r"/api/inventory/warehouses/"), lambda route: held.append(route))
        gate = self.sign_in(self.person("Warehouse Staff"), "/app/purchasing/receive-by-scan")
        box = gate.get_by_label("Purchase order")
        with gate.expect_response(re.compile(r"/api/purchasing/purchase-orders/\?")):
            box.fill(order.number)
            box.press("Enter")
        self.assertEqual(len(held), 1)
        held[0].continue_()
        gate.wait_for_url(re.compile(r"/purchasing/goods-in/\d+$"))
        receipt = GoodsReceipt.objects.get(purchase_order=order)
        self.assertEqual([line.warehouse for line in receipt.lines.all()], [self.warehouse])
        self.assertEqual(self.problems, [])

    def test_the_gate_receives_into_the_receiving_warehouse_not_the_first_listed(self):
        """
        Receive by scan sent the first warehouse in its list, by code, for a line naming none (O608's mirror): a
        quarantine bay coded before the main store took every receipt scanned at the gate, its goods then held
        from use. It takes the warehouse a line naming none is planned in: the one marked to receive by default,
        else the only one receiving to stock. The quarantine bay is still offered: a receipt may belong there.
        """
        from apps.inventory.models import Warehouse

        bay = Warehouse.objects.create(code="AAA-Q", name="Awaiting tests", is_quarantine=True)
        order = PurchaseOrder.objects.create(vendor=self.vendor, order_date=datetime.date(2026, 1, 1))
        PurchaseOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("10"),
                                         unit_price=Decimal("5"))
        order.confirm()
        gate = self.sign_in(self.person("Warehouse Staff"), "/app/purchasing/receive-by-scan")
        arrives = gate.get_by_label("Arrives at")
        expect(arrives.locator("option")).to_have_text([bay.name, self.warehouse.name])
        expect(arrives).to_have_value(str(self.warehouse.pk))
        box = gate.get_by_label("Purchase order")
        box.fill(order.number)
        box.press("Enter")
        gate.wait_for_url(re.compile(r"/purchasing/goods-in/\d+$"))
        receipt = GoodsReceipt.objects.get(purchase_order=order)
        self.assertEqual([line.warehouse for line in receipt.lines.all()], [self.warehouse])
        self.assertEqual(self.problems, [])

    def test_receive_on_the_order_offers_quarantine_where_a_receipt_may_go(self):
        """
        O612: the order page's Receive offered only the company's own stock, its docstring saying the server refuses
        quarantine. Posting takes it, and goods made from batches quality holds must land there. With two stores and
        a quarantine bay, a line naming none asks, and the bay is among what it offers.
        """
        from apps.inventory.models import Warehouse

        bay = Warehouse.objects.create(code="Q", name="Awaiting tests", is_quarantine=True)
        Warehouse.objects.create(code="WH2", name="Second store")
        order = PurchaseOrder.objects.create(vendor=self.vendor, order_date=datetime.date(2026, 1, 1))
        PurchaseOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("10"),
                                         unit_price=Decimal("5"))
        order.confirm()
        store = self.sign_in(self.person("Warehouse Staff"), f"/app/purchasing/orders/{order.pk}")
        store.get_by_role("button", name="Receive", exact=True).click()
        chooser = store.get_by_label("Arrives at")
        expect(chooser.locator("option", has_text="Q · Awaiting tests")).to_have_count(1)
        chooser.select_option(label="Q · Awaiting tests")
        store.get_by_role("button", name="Draft receipt").click()
        store.wait_for_url(re.compile(r"/purchasing/goods-in/\d+$"))
        receipt = GoodsReceipt.objects.get(purchase_order=order)
        self.assertEqual([line.warehouse for line in receipt.lines.all()], [bay])
        self.assertEqual(self.problems, [])

    def test_a_vendor_made_in_one_form_and_blocked_by_accounts_not_the_buyer(self):
        """
        The buyer adds a vendor with the bank they are paid into and what we
        buy on, and orders from them on those terms. Blocking a vendor is not
        the buyer's: on the vendor's page it is shown and not offered. The AP
        Manager blocks them there, saying why, and the buyer's order is then
        refused with that reason.
        """
        from apps.core.models import PartyBankAccount
        from apps.purchasing.models import VendorProfile

        buyer = self.sign_in(self.person("Purchasing Clerk"), "/app/purchasing/vendors/new")
        expect(buyer.get_by_role("region", name="Terms: standing")).to_have_count(0)
        buyer.get_by_label("Code", exact=True).fill("V-BOPP")
        buyer.get_by_label("Name", exact=True).fill("Gujarat BOPP Films")
        address = buyer.get_by_role("region", name="Address")
        address.get_by_label("Line 1").fill("GIDC Plot 4")
        address.get_by_label("City").fill("Vapi")
        bank = buyer.get_by_role("region", name="Where they are paid")
        bank.get_by_label("In the name of").fill("Gujarat BOPP Films")
        bank.get_by_label("Bank", exact=True).fill("SBI")
        bank.get_by_label("Account number").fill("30012345678")
        bank.get_by_label("IFSC").fill("SBIN0001234")
        buyer.get_by_label("Usual lead time, days").fill("14")
        buyer.get_by_label("Freight").select_option(label="Ex works: we collect")
        buyer.get_by_role("button", name="Add vendor").click()
        buyer.wait_for_url(re.compile(r"/purchasing/vendors/\d+$"))
        made = Party.objects.get(code="V-BOPP")
        self.assertEqual(PartyBankAccount.objects.get(party=made).ifsc, "SBIN0001234")
        terms = VendorProfile.objects.get(party=made)
        self.assertEqual((terms.lead_time_days, terms.freight_terms, terms.standing), (14, "ex_works", "approved"))
        page_terms = buyer.get_by_role("region", name="Purchase terms")
        expect(page_terms.get_by_label("Usual lead time, days")).to_have_value("14")
        expect(page_terms.get_by_role("combobox", name="Standing")).to_have_count(0)

        # The order to them takes their terms, and the buyer may still change them while it is a draft.
        buyer.goto(self.url("/purchasing/orders/new"))
        buyer.get_by_role("combobox", name="Vendor").fill("Gujarat")
        buyer.get_by_role("option", name=re.compile("Gujarat BOPP Films")).click()
        buyer.get_by_role("button", name="Create", exact=True).click()
        buyer.wait_for_url(re.compile(r"/purchasing/orders/\d+$"))
        expect(buyer.get_by_role("region", name="Terms").get_by_label("Freight")).to_have_value("ex_works")
        buyer.get_by_role("combobox", name="Item to add").fill("WDG")
        buyer.get_by_role("option", name=re.compile("WDG-1")).click()
        buyer.get_by_label("Quantity to add").fill("10")
        buyer.get_by_label("Unit price to add").fill("4")
        buyer.get_by_role("button", name="Add line").click()
        expect(buyer.locator(".lines tbody tr", has_text="Widget")).to_have_count(1)
        order = PurchaseOrder.objects.get(pk=int(buyer.url.rsplit("/", 1)[1]))

        # Accounts block them on their page, and must say why.
        ap = self.new_page()
        self.sign_in(self.person("AP Manager"), f"/app/purchasing/vendors/{made.pk}", page=ap)
        region = ap.get_by_role("region", name="Purchase terms")
        region.get_by_role("combobox", name="Standing").select_option(label="Blocked: no new order")
        region.get_by_role("button", name="Save terms").click()
        expect(region.locator(".field-error")).to_contain_text("Say why they are on trial or blocked.")
        region.get_by_label("Why", exact=True).fill("Short-weight film twice")
        region.get_by_role("button", name="Save terms").click()
        expect(region.get_by_role("button", name="Save terms")).to_have_count(0)
        terms.refresh_from_db()
        self.assertEqual((terms.standing, terms.standing_reason), ("blocked", "Short-weight film twice"))

        buyer.reload()
        buyer.get_by_role("button", name="Confirm", exact=True).click()
        expect(buyer.get_by_text(re.compile("is blocked \\(Short-weight film twice\\)")).first).to_be_visible()
        order.refresh_from_db()
        self.assertEqual(order.status, "draft")
        # The two refusals asked for, a block without a reason and the order to a blocked
        # vendor, are each a 400 the browser logs; anything else is a problem.
        refused = [problem for problem in self.problems if "status of 400" in problem]
        self.assertEqual((len(refused), [problem for problem in self.problems if problem not in refused]), (2, []))
