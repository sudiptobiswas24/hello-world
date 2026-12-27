"""
Wave 2, purchasing part 2 (w2-pur): the screens for purchasing endpoints that had an API and no screen, each driven by
the person whose work it is, and each refused to one whose work it is not: a bill against its order, re-taking a
draft's taxes, the payment run, a vendor's balance, billed and not held, the written objection to goods received,
who to buy a requisition from, sending a subcontractor its components, and drawing consignment stock.
"""

import re
from decimal import Decimal

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from django.utils import timezone

from apps.core.models import Party, PartyRole, PartyRoleAssignment

from .tests_browser_receiving import ReceivingCase


def panel(page, title):
    """A record screen's panel, found by its heading: RecordPanel draws a section with no name of its own."""
    return page.locator("section.related", has=page.get_by_role("heading", name=title, exact=True))


class PayablesScreensInTheBrowserTests(ReceivingCase):
    """
    The AP Manager reads a bill against its order, what is due by today, what the vendor is owed and what was billed
    and sent back unbilled, then debits the bill and reads each come to nothing. 1,000 kg ordered and received at 95,
    billed in full (95,000.00); 100 kg sent back with no debit note: 100 kg, 9,500.00 billed and not held.
    """

    def setUp(self):
        super().setUp()
        from apps.purchasing.models import GoodsReceipt, GoodsReceiptLine

        today = timezone.localdate()
        self.order_ = self.order("1000")
        receipt = GoodsReceipt.objects.create(purchase_order=self.order_, receipt_date=today)
        line = GoodsReceiptLine.objects.create(receipt=receipt, order_line=self.order_.lines.get(),
                                               warehouse=self.warehouse, quantity_received=Decimal("1000"))
        receipt.post()
        self.bill = self.order_.create_bill(self.payable, bill_date=today, reference="RIL/2231")
        self.bill.post()
        receipt.create_return({line: Decimal("100")}, debit_bills=False, on_date=today)

    def test_against_the_order_due_owed_and_billed_not_held_then_debited(self):
        page = self.sign_in(self.person("AP Manager"), f"/app/purchasing/bills/{self.bill.pk}")
        matched = panel(page, "Against the order").locator("tbody tr", has_text="1,000")
        cells = matched.locator("td")
        expect(cells.nth(1)).to_have_text("1,000")  # ordered
        expect(cells.nth(2)).to_have_text("900")  # received, net of the 100 sent back
        expect(cells.nth(3)).to_have_text("1,000")  # billed
        expect(cells.nth(4)).to_have_text("95.00")
        expect(cells.nth(5)).to_have_text("95.00")
        expect(cells.nth(6)).to_have_text("0.00")
        expect(cells.nth(7)).to_have_text("100")  # billed, not held

        page.goto(self.url("/purchasing/billed-not-held"))
        row = page.locator("tbody tr", has_text=self.order_.number)
        expect(row.locator("td").nth(3)).to_have_text("100")
        expect(row.locator("td").nth(4)).to_have_text("9,500.00")

        page.goto(self.url("/purchasing/payment-run"))
        due = page.locator("tbody tr", has_text=self.bill.number)
        expect(due).to_contain_text("Polymer Supplier")
        expect(due).to_contain_text("RIL/2231")
        expect(due.locator("td").nth(5)).to_have_text("95,000.00")

        page.goto(self.url(f"/purchasing/vendors/{self.supplier.pk}"))
        expect(page.get_by_role("region", name="Balance")).to_contain_text("We owe them 95,000.00")

        # The reverse: the bill debited in full, nothing is due, owed or billed and not held.
        page.goto(self.url(f"/purchasing/bills/{self.bill.pk}"))
        with self.answering(page, ""):
            page.get_by_role("button", name="Debit note").click()
            page.wait_for_url(re.compile(r"/purchasing/bills/(?!%d$)\d+$" % self.bill.pk))
        page.goto(self.url(f"/purchasing/vendors/{self.supplier.pk}"))
        expect(page.get_by_role("region", name="Balance")).to_contain_text("We owe them 0.00")
        page.goto(self.url("/purchasing/billed-not-held"))
        expect(page.get_by_text("Nothing billed is missing from the shelf: every return has its debit note.")).to_be_visible()
        page.goto(self.url("/purchasing/payment-run"))
        expect(page.get_by_text("Nothing is due to any vendor by that day.")).to_be_visible()
        self.assertEqual(self.problems, [])

    def test_the_warehouse_is_offered_no_payables(self):
        store = self.sign_in(self.person("Warehouse Staff"), "/app/")
        expect(self.links(store, "Payment run")).to_have_count(0)
        expect(self.links(store, "Billed, not held")).to_have_count(0)
        expect(self.links(store, "Draw consignment stock")).to_have_count(0)


class ReceiptObjectionInTheBrowserTests(ReceivingCase):
    """The AP Manager records the company's written objection to goods received today, its removal, and withdraws it."""

    def setUp(self):
        super().setUp()
        from apps.purchasing.models import GoodsReceipt, GoodsReceiptLine

        order = self.order("1000")
        self.receipt = GoodsReceipt.objects.create(purchase_order=order, receipt_date=timezone.localdate())
        GoodsReceiptLine.objects.create(receipt=self.receipt, order_line=order.lines.get(), warehouse=self.warehouse,
                                        quantity_received=Decimal("1000"))
        self.receipt.post()

    def test_objected_removed_and_withdrawn(self):
        today = timezone.localdate()
        page = self.sign_in(self.person("AP Manager"), f"/app/purchasing/goods-in/{self.receipt.pk}")
        page.get_by_role("button", name="Object to the goods").click()
        asked = page.get_by_role("dialog", name="Object to the goods")
        asked.get_by_label("What it said").fill("Letter PUR/14: 40 bags torn")
        asked.get_by_role("button", name="Record the objection").click()
        self.toast(page, "Objection recorded")
        expect(page.get_by_label("Objection")).to_contain_text("Letter PUR/14: 40 bags torn; not yet removed")
        self.receipt.refresh_from_db()
        self.assertEqual((self.receipt.objected_on, self.receipt.objection), (today, "Letter PUR/14: 40 bags torn"))

        page.get_by_role("button", name="Objection removed").click()
        page.get_by_role("dialog", name="The objection removed").get_by_role("button", name="Record it removed").click()
        self.toast(page, "Objection removed")
        expect(page.get_by_label("Objection")).to_contain_text("; removed")
        expect(page.get_by_role("button", name="Objection removed")).to_have_count(0)
        self.receipt.refresh_from_db()
        self.assertEqual(self.receipt.objection_removed_on, today)

        with self.answering(page, ""):
            page.get_by_role("button", name="Withdraw the objection").click()
            self.toast(page, "Objection withdrawn")
        expect(page.get_by_role("button", name="Object to the goods")).to_be_visible()
        self.receipt.refresh_from_db()
        self.assertEqual((self.receipt.objected_on, self.receipt.objection, self.receipt.objection_removed_on),
                         (None, "", None))
        self.assertEqual(self.problems, [])

    def test_the_purchase_manager_reads_it_and_makes_none(self):
        manager = self.sign_in(self.person("Purchase Manager"), f"/app/purchasing/goods-in/{self.receipt.pk}")
        expect(manager.get_by_role("link", name="PDF")).to_be_visible()
        expect(manager.get_by_role("button", name="Object to the goods")).to_have_count(0)
        self.assertEqual(self.problems, [])


class BillTaxesRetakenInTheBrowserTests(ReceivingCase):
    """
    O446 on the screen: a draft took the vendor's concessional 5% for polymer; the vendor's position was cleared before
    posting, so posting is refused until the taxes are taken again, at the item's own 18%: 10 kg at 100, 1,180.00.
    """

    def setUp(self):
        super().setUp()
        from apps.accounting.models import (
            Account, AccountType, FiscalPosition, FiscalPositionTaxMapping, PartyTaxProfile, Tax,
        )
        from apps.purchasing.models import Bill, BillLine

        def tax(code, rate, account_code):
            account = Account.objects.create(code=account_code, name=f"Input {code}", account_type=AccountType.ASSET)
            return Tax.objects.create(code=code, name=code, rate=Decimal(rate), collected_account=account,
                                      paid_account=account)

        full, concession = tax("GST18", "18", "1321"), tax("GST5", "5", "1322")
        position = FiscalPosition.objects.create(code="CONC", name="Concessional")
        FiscalPositionTaxMapping.objects.create(fiscal_position=position, source_tax=full, target_tax=concession)
        self.profile = PartyTaxProfile.objects.create(party=self.supplier, fiscal_position=position)
        self.polymer.purchase_taxes.set([full])
        expense = Account.objects.create(code="5110", name="Polymer bought", account_type=AccountType.EXPENSE)
        self.bill = Bill.objects.create(vendor=self.supplier, bill_date=timezone.localdate(),
                                        payable_account=self.payable, reference="RIL/77")
        line = BillLine.objects.create(bill=self.bill, item=self.polymer, quantity=Decimal("10"),
                                       unit_price=Decimal("100"), expense_account=expense)
        line.taxes.set(line.default_taxes())
        self.assertEqual([t.code for t in line.taxes.all()], ["GST5"])
        self.profile.fiscal_position = None
        self.profile.save()

    def test_refused_at_posting_retaken_then_posted(self):
        page = self.sign_in(self.person("AP Manager"), f"/app/purchasing/bills/{self.bill.pk}")
        page.get_by_role("button", name="Post", exact=True).click()
        expect(page.locator(".toast", has_text="re-take the taxes").first).to_be_visible()
        self.assertFalse(self.bill.__class__.objects.get(pk=self.bill.pk).posted)

        page.get_by_role("button", name="Re-take taxes").click()
        self.toast(page, "Taxes taken again under the vendor's position now")
        expect(page.locator(".totals")).to_contain_text("1,180.00")
        self.assertEqual([t.code for t in self.bill.lines.get().taxes.all()], ["GST18"])
        page.get_by_role("button", name="Post", exact=True).click()
        expect(page.locator(".pill", has_text=re.compile("posted|unpaid|due", re.I))).to_be_visible()
        self.bill.refresh_from_db()
        self.assertEqual((self.bill.posted, self.bill.total()), (True, Decimal("1180.00")))
        # The refusal asked for, and nothing else.
        self.assertEqual(self.problems, ["Failed to load resource: the server responded with a status of 400 (Bad Request)"])

    def test_the_purchase_manager_is_not_offered_it(self):
        manager = self.sign_in(self.person("Purchase Manager"), f"/app/purchasing/bills/{self.bill.pk}")
        expect(manager.get_by_role("heading", name=re.compile("bill", re.I)).first).to_be_visible()
        expect(manager.locator(".totals")).to_contain_text("1,050.00")
        expect(manager.get_by_role("button", name="Re-take taxes")).to_have_count(0)
        self.assertEqual(self.problems, [])


class WhoToBuyFromInTheBrowserTests(ReceivingCase):
    """
    The clerk orders an approved requisition from whom its lines could be bought from: polymer at the supplier's agreed
    price, the masterbatch with no agreed price at all.
    """

    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import User

        from apps.inventory.models import Item
        from apps.purchasing.models import PurchaseRequisition, PurchaseRequisitionLine, VendorPrice

        asker = Party.objects.create(code="E-ASK", name="Ravi Stores")
        PartyRoleAssignment.objects.create(party=asker, role=PartyRole.EMPLOYEE)
        masterbatch = Item.objects.create(sku="MB-UV", name="UV masterbatch", uom=self.kg)
        VendorPrice.objects.create(vendor=self.supplier, item=self.polymer, unit_price=Decimal("95"), is_preferred=True)
        self.requisition = PurchaseRequisition.objects.create(requested_by=asker, request_date=timezone.localdate())
        PurchaseRequisitionLine.objects.create(requisition=self.requisition, item=self.polymer, uom=self.kg,
                                               quantity=Decimal("500"), warehouse=self.warehouse)
        PurchaseRequisitionLine.objects.create(requisition=self.requisition, item=masterbatch, uom=self.kg,
                                               quantity=Decimal("25"), warehouse=self.warehouse)
        self.requisition.submit()
        self.requisition.approve(by=User.objects.create_user("decider"))

    def test_the_clerk_orders_each_line_from_whom_it_can_be_bought_and_cancels_the_order(self):
        from apps.purchasing.models import OrderStatus, PurchaseOrder, RequisitionStatus

        clerk = self.sign_in(self.person("Purchasing Clerk"), f"/app/purchasing/requisitions/{self.requisition.pk}")
        who = panel(clerk, "Who to buy from")
        polymer = who.locator("tbody tr", has_text="PP-RAFFIA")
        expect(polymer).to_contain_text("Polymer Supplier")
        expect(polymer.locator("td").nth(2)).to_have_text("500")
        masterbatch = who.locator("tbody tr", has_text="MB-UV")
        expect(masterbatch).to_contain_text("No agreed price: ask for quotes")
        expect(masterbatch.get_by_role("button", name="Order from them")).to_have_count(0)

        # The refusal: all of it from the polymer supplier, who has agreed no price for the masterbatch.
        clerk.get_by_role("button", name="Order it").click()
        form = clerk.get_by_role("form", name="Order it")
        form.get_by_role("combobox", name="From").fill("Polymer")
        clerk.get_by_role("option", name=re.compile("Polymer Supplier")).click()
        form.get_by_role("button", name="Order it").click()
        expect(clerk.locator(".toast", has_text="No agreed price for MB-UV").first).to_be_visible()
        self.assertFalse(PurchaseOrder.objects.exists())
        form.get_by_role("button", name="Not now").click()

        # The polymer line alone, from its supplier at the agreed 95.
        polymer.get_by_role("button", name="Order from them").click()
        self.toast(clerk, "Ordered")
        on_order = panel(clerk, "On order").locator("tbody tr", has_text="PP-RAFFIA")
        expect(on_order.locator("td").nth(1)).to_have_text("500")
        expect(on_order.locator("td").nth(2)).to_have_text("95.00")
        expect(polymer.locator("td").nth(2)).to_have_text("0")
        expect(polymer.get_by_role("button", name="Order from them")).to_have_count(0)
        order = PurchaseOrder.objects.get()
        self.assertEqual((order.vendor, [(line.quantity, line.unit_price) for line in order.lines.all()]),
                         (self.supplier, [(Decimal("500.0000"), Decimal("95.00"))]))
        self.requisition.refresh_from_db()
        self.assertEqual(self.requisition.status, RequisitionStatus.APPROVED)  # ordered only once every line is

        # The reverse: the order cancelled from its page, the line is back to be ordered.
        on_order.get_by_role("link").click()
        clerk.wait_for_url(re.compile(r"/purchasing/orders/%d$" % order.pk))
        with self.answering(clerk, ""):
            clerk.get_by_role("button", name="Cancel order").click()
            self.toast(clerk, "Order cancelled")
        order.refresh_from_db()
        self.assertEqual(order.status, OrderStatus.CANCELLED)
        clerk.goto(self.url(f"/purchasing/requisitions/{self.requisition.pk}"))
        expect(panel(clerk, "Who to buy from").locator("tbody tr", has_text="PP-RAFFIA").locator("td").nth(2)
               ).to_have_text("500")
        expect(panel(clerk, "Who to buy from").get_by_role("button", name="Order from them")).to_be_visible()
        # The refusal asked for, and nothing else.
        self.assertEqual(self.problems, ["Failed to load resource: the server responded with a status of 400 (Bad Request)"])

    def test_the_purchase_manager_decides_and_does_not_choose_the_vendor(self):
        manager = self.sign_in(self.person("Purchase Manager"), f"/app/purchasing/requisitions/{self.requisition.pk}")
        expect(panel(manager, "What is asked for").locator("tbody tr", has_text="PP-RAFFIA")).to_be_visible()
        expect(panel(manager, "Who to buy from")).to_have_count(0)
        self.assertEqual(self.problems, [])


class SubcontractComponentsInTheBrowserTests(ReceivingCase):
    """
    The stores send a job worker the polymer a subcontract order needs: 2 kg a bag-lot, 300 lots, 600 kg from the main
    store to the job worker's, counted as ours there; pressed again, nothing more goes.
    """

    def setUp(self):
        super().setUp()
        from apps.inventory.models import Item, MovementType, StockMovement, Warehouse
        from apps.purchasing.models import PurchaseOrder, PurchaseOrderLine, SubcontractComponent

        self.job_worker = Warehouse.objects.create(code="JOB", name="Laxmi Weaving (job work)")
        fabric = Item.objects.create(sku="FAB-WOVEN", name="Woven fabric lot", uom=self.kg)
        StockMovement.objects.create(item=self.polymer, warehouse=self.warehouse, movement_type=MovementType.RECEIPT,
                                     uom=self.kg, quantity=Decimal("1000"), unit_cost=Decimal("95"),
                                     occurred_at=timezone.now())
        self.order_ = PurchaseOrder.objects.create(vendor=self.supplier, order_date=timezone.localdate(),
                                                   subcontract_warehouse=self.job_worker)
        line = PurchaseOrderLine.objects.create(order=self.order_, item=fabric, uom=self.kg, quantity=Decimal("300"),
                                                unit_price=Decimal("12"), warehouse=self.warehouse)
        SubcontractComponent.objects.create(order_line=line, item=self.polymer, quantity_per=Decimal("2"))
        self.order_.confirm()

    def test_the_stores_send_what_the_order_needs_once(self):
        page = self.sign_in(self.person("Stores Manager"), f"/app/purchasing/orders/{self.order_.pk}")
        page.get_by_role("button", name="Send components").click()
        page.get_by_label("Send from").select_option(label="WH1 · Main")
        page.get_by_role("button", name="Send", exact=True).click()
        self.toast(page, "Sent 600 PP-RAFFIA")
        self.assertEqual((Decimal(self.polymer.on_hand_at(self.warehouse)), Decimal(self.polymer.on_hand_at(self.job_worker))),
                         (Decimal("400"), Decimal("600")))

        page.get_by_role("button", name="Send components").click()
        page.get_by_label("Send from").select_option(label="WH1 · Main")
        page.get_by_role("button", name="Send", exact=True).click()
        self.toast(page, f"The components for {self.order_} have already been issued.")
        self.assertEqual(Decimal(self.polymer.on_hand_at(self.job_worker)), Decimal("600"))
        # The second press refused, and nothing else.
        self.assertEqual(self.problems, ["Failed to load resource: the server responded with a status of 400 (Bad Request)"])

    def test_the_clerk_is_not_offered_it(self):
        clerk = self.sign_in(self.person("Purchasing Clerk"), f"/app/purchasing/orders/{self.order_.pk}")
        expect(clerk.get_by_role("link", name="PDF")).to_be_visible()
        expect(clerk.get_by_role("button", name="Send components")).to_have_count(0)
        self.assertEqual(self.problems, [])


class DrawConsignmentInTheBrowserTests(ReceivingCase):
    """
    The AP Manager draws 200 of the 500 kg the supplier keeps on our floor, at its agreed 95: an order, a receipt into
    the main store and a posted bill of 19,000.00, and 300 kg left on consignment. 50 of them, drawn in error, are put
    back (O828): 350 on consignment, 150 ours, a debit note of 4,750.00.
    """

    def setUp(self):
        super().setUp()
        from apps.inventory.models import MovementType, StockMovement, Warehouse
        from apps.purchasing.models import VendorPrice

        self.floor = Warehouse.objects.create(code="CONS", name="Supplier's bay", consignment_vendor=self.supplier)
        StockMovement.objects.create(item=self.polymer, warehouse=self.floor, movement_type=MovementType.RECEIPT,
                                     uom=self.kg, quantity=Decimal("500"), unit_cost=Decimal("0"), value=Decimal("0"),
                                     occurred_at=timezone.now())
        VendorPrice.objects.create(vendor=self.supplier, item=self.polymer, unit_price=Decimal("95"), is_preferred=True)

    def test_drawn_into_ownership_with_its_bill(self):
        from apps.purchasing.models import Bill

        page = self.sign_in(self.person("AP Manager"), "/app/purchasing/draw-consignment")
        held = page.get_by_role("table", name="The vendors' stock on our floor").locator("tbody tr", has_text="PP-RAFFIA")
        expect(held.locator("td").nth(3)).to_have_text("500")
        held.get_by_role("button", name=re.compile("^Draw ")).click()
        form = page.get_by_role("form", name=re.compile("^Draw "))
        form.get_by_label("Quantity").fill("200")
        form.get_by_label("Into").select_option(label="Main")
        form.get_by_role("button", name="Draw and post the bill").click()
        self.toast(page, "and bill")
        page.wait_for_url(re.compile(r"/purchasing/bills/\d+$"))
        bill = Bill.objects.get()
        self.assertEqual((bill.posted, bill.total()), (True, Decimal("19000.00")))
        expect(page.locator(".totals")).to_contain_text("19,000.00")
        self.assertEqual((Decimal(self.polymer.on_hand_at(self.floor)), Decimal(self.polymer.on_hand_at(self.warehouse))),
                         (Decimal("300"), Decimal("200")))
        page.goto(self.url("/purchasing/draw-consignment"))
        expect(page.get_by_role("table", name="The vendors' stock on our floor").locator("tbody tr", has_text="PP-RAFFIA")
               .locator("td").nth(3)).to_have_text("300")

        # O828, the reverse: 50 kg of it drawn in error go back on consignment in the bay, and a debit note takes
        # 50 x 95 = 4,750.00 off the bill.
        drawn = page.get_by_role("table", name="Drawn, and still ours to put back").locator("tbody tr",
                                                                                            has_text=bill.purchase_order.number)
        expect(drawn.locator("td").nth(5)).to_have_text("200")
        drawn.get_by_role("button", name=re.compile("^Put back ")).click()
        form = page.get_by_role("form", name=re.compile("^Put back "))
        form.get_by_label("Quantity to put back").fill("50")
        form.get_by_role("button", name="Put back and debit the bill").click()
        self.toast(page, "debit note")
        expect(drawn.locator("td").nth(5)).to_have_text("150")
        expect(page.get_by_role("table", name="The vendors' stock on our floor").locator("tbody tr", has_text="PP-RAFFIA")
               .locator("td").nth(3)).to_have_text("350")
        note = Bill.objects.get(debits=bill)
        self.assertEqual((note.posted, note.total()), (True, Decimal("4750.00")))
        self.assertEqual((Decimal(self.polymer.on_hand_at(self.floor)), Decimal(self.polymer.on_hand_at(self.warehouse))),
                         (Decimal("350"), Decimal("150")))
        self.assertEqual(self.problems, [])

    def test_the_clerk_is_not_offered_it(self):
        clerk = self.sign_in(self.person("Purchasing Clerk"), "/app/")
        expect(self.links(clerk, "Payment run")).to_have_count(1)  # bills are the clerk's: their payment run too
        expect(self.links(clerk, "Draw consignment stock")).to_have_count(0)


class PrepaymentInTheBrowserTests(ReceivingCase):
    """The clerk drafts the 30% the supplier asks before it ships 1,000 kg at 95: 28,500.00, deleted as a mistake."""

    def setUp(self):
        super().setUp()
        from apps.accounting.models import Account, AccountType
        from apps.core.models import Company

        company = Company.get()
        company.vendor_prepayment_account = Account.objects.create(code="1410", name="Advances to vendors",
                                                                   account_type=AccountType.ASSET)
        company.save()
        self.order_ = self.order("1000")

    def test_the_clerk_drafts_the_prepayment_and_deletes_it(self):
        from apps.purchasing.models import Bill

        clerk = self.sign_in(self.person("Purchasing Clerk"), f"/app/purchasing/orders/{self.order_.pk}")
        # The refusal: more than all of it.
        clerk.get_by_role("button", name="Prepayment").click()
        asked = clerk.get_by_role("dialog", name=f"A prepayment on {self.order_.number}")
        asked.get_by_label("Or a percent of the order").fill("120")
        asked.get_by_role("button", name="Draft the prepayment bill").click()
        self.toast(clerk, "A prepayment percent must be between 0 and 100.")
        self.assertFalse(Bill.objects.exists())

        clerk.get_by_role("button", name="Prepayment").click()
        asked = clerk.get_by_role("dialog", name=f"A prepayment on {self.order_.number}")
        asked.get_by_label("Or a percent of the order").fill("30")
        asked.get_by_role("button", name="Draft the prepayment bill").click()
        self.toast(clerk, "Prepayment bill drafted")
        clerk.wait_for_url(re.compile(r"/purchasing/bills/\d+$"))
        bill = Bill.objects.get()
        self.assertEqual((bill.is_prepayment, bill.posted, bill.purchase_order, bill.total()),
                         (True, False, self.order_, Decimal("28500.00")))
        expect(clerk.locator(".totals")).to_contain_text("28,500.00")

        # The reverse: a draft made in error is deleted.
        with self.answering(clerk, ""):
            clerk.get_by_role("button", name="Delete draft").click()
            clerk.wait_for_url(re.compile(r"/purchasing/bills$"))
        self.assertFalse(Bill.objects.exists())
        # The refusal asked for, and nothing else.
        self.assertEqual(self.problems, ["Failed to load resource: the server responded with a status of 400 (Bad Request)"])

    def test_the_warehouse_is_not_offered_it(self):
        store = self.sign_in(self.person("Warehouse Staff"), f"/app/purchasing/orders/{self.order_.pk}")
        expect(store.get_by_role("link", name="PDF")).to_be_visible()
        expect(store.get_by_role("button", name="Prepayment")).to_have_count(0)
        self.assertEqual(self.problems, [])


class BillLineMadeAnAssetInTheBrowserTests(ReceivingCase):
    """The controller makes the lathe on a posted bill (12,000.00 out of purchases) a machine, then undoes it."""

    def setUp(self):
        super().setUp()
        from apps.accounting.models import Account, AccountType
        from apps.assets.models import AssetCategory
        from apps.purchasing.models import Bill, BillLine

        def account(code, name, kind):
            return Account.objects.create(code=code, name=name, account_type=kind)

        self.purchases = account("5120", "Purchases of machines", AccountType.EXPENSE)
        self.plant = account("1520", "Plant and machinery", AccountType.ASSET)
        AssetCategory.objects.create(
            code="PLANT", name="Plant and machinery", asset_account=self.plant,
            accumulated_account=account("1591", "Accumulated depreciation", AccountType.ASSET),
            expense_account=account("6101", "Depreciation", AccountType.EXPENSE),
            disposal_account=account("6901", "Loss on disposal", AccountType.EXPENSE), default_life_months=120)
        self.bill = Bill.objects.create(vendor=self.supplier, bill_date=timezone.localdate(),
                                        payable_account=self.payable, reference="LATHE/1")
        BillLine.objects.create(bill=self.bill, description="Lathe", quantity=Decimal("1"),
                                unit_price=Decimal("12000"), expense_account=self.purchases)
        self.bill.post()

    def balance(self, account):
        from django.db.models import Sum

        from apps.accounting.models import JournalLine

        totals = JournalLine.objects.filter(account=account).aggregate(dr=Sum("debit"), cr=Sum("credit"))
        return (totals["dr"] or Decimal("0")) - (totals["cr"] or Decimal("0"))

    def test_capitalised_then_undone(self):
        from apps.assets.models import AssetStatus, FixedAsset

        page = self.sign_in(self.person("Controller"), f"/app/purchasing/bills/{self.bill.pk}")
        page.get_by_role("button", name="Make it a fixed asset").click()
        form = page.get_by_role("form", name="Make it a fixed asset")
        form.get_by_label("Line").select_option(label="Lathe (1)")
        form.get_by_role("combobox", name="Category").fill("PLANT")
        page.get_by_role("option", name=re.compile("PLANT")).click()
        form.get_by_label("Name").fill("Lathe, 6 ft bed")
        form.get_by_role("button", name="Capitalise").click()
        self.toast(page, "1 fixed asset made")
        page.wait_for_url(re.compile(r"/accounts/assets/\d+$"))
        asset = FixedAsset.objects.get()
        self.assertEqual((asset.name, asset.cost, asset.status), ("Lathe, 6 ft bed", Decimal("12000.00"), AssetStatus.DRAFT))
        self.assertEqual((self.balance(self.plant), self.balance(self.purchases)), (Decimal("12000.00"), Decimal("0")))

        # The reverse, on the asset: the cost goes back where the bill put it.
        page.get_by_role("button", name="Undo the capitalisation").click()
        page.get_by_role("form", name="Undo the capitalisation").get_by_role(
            "button", name="Undo the capitalisation").click()
        self.toast(page, "Uncapitalised")
        asset.refresh_from_db()
        self.assertEqual(asset.status, AssetStatus.CANCELLED)
        self.assertEqual((self.balance(self.plant), self.balance(self.purchases)), (Decimal("0"), Decimal("12000.00")))
        self.assertEqual(self.problems, [])

    def test_accounts_payable_is_not_offered_it(self):
        ap = self.sign_in(self.person("AP Manager"), f"/app/purchasing/bills/{self.bill.pk}")
        expect(ap.get_by_role("button", name="Debit note")).to_be_visible()
        expect(ap.get_by_role("button", name="Make it a fixed asset")).to_have_count(0)
        self.assertEqual(self.problems, [])


class SupplierCreditNoteInTheBrowserTests(ReceivingCase):
    """The AP Manager records the supplier's credit note answering a posted debit note, then corrects it, with a reason."""

    def setUp(self):
        super().setUp()
        from apps.accounting.models import Account, AccountType
        from apps.purchasing.models import Bill, BillLine

        bill = Bill.objects.create(vendor=self.supplier, bill_date=timezone.localdate(), payable_account=self.payable,
                                   reference="RIL/551")
        BillLine.objects.create(bill=bill, description="Raffia, short-weight lot", quantity=Decimal("1"),
                                unit_price=Decimal("4750"),
                                expense_account=Account.objects.create(code="5121", name="Purchases of raffia",
                                                                       account_type=AccountType.EXPENSE))
        bill.post()
        self.note = bill.create_debit_note()

    def test_recorded_then_corrected_with_a_reason(self):
        today = timezone.localdate()
        page = self.sign_in(self.person("AP Manager"), f"/app/purchasing/bills/{self.note.pk}")
        expect(page.get_by_label("Supplier's credit note")).to_have_text("Not yet received")
        page.get_by_role("button", name="Supplier's credit note").click()
        asked = page.get_by_role("dialog", name="The supplier's credit note")
        asked.get_by_label("Its number").fill("RIL/CN/88")
        asked.get_by_role("button", name="Record it").click()
        self.toast(page, "Supplier's credit note recorded")
        expect(page.get_by_label("Supplier's credit note")).to_contain_text("RIL/CN/88 of")
        self.note.refresh_from_db()
        self.assertEqual((self.note.supplier_note_number, self.note.supplier_note_date), ("RIL/CN/88", today))

        # The edit path: recorded on a posted note, it is corrected only with a reason.
        page.get_by_role("button", name="Correct the supplier's note").click()
        asked = page.get_by_role("dialog", name="The supplier's credit note")
        asked.get_by_label("Its number").fill("RIL/CN/89")
        asked.get_by_role("button", name="Correct it").click()
        self.toast(page, "a supplier's credit note is recorded once, and corrected only with a reason")
        self.note.refresh_from_db()
        self.assertEqual(self.note.supplier_note_number, "RIL/CN/88")
        page.get_by_role("button", name="Correct the supplier's note").click()
        asked = page.get_by_role("dialog", name="The supplier's credit note")
        asked.get_by_label("Its number").fill("RIL/CN/89")
        asked.get_by_label("Why it is corrected").fill("Typed from the wrong letter")
        asked.get_by_role("button", name="Correct it").click()
        self.toast(page, "Supplier's credit note recorded")
        expect(page.get_by_label("Supplier's credit note")).to_contain_text("RIL/CN/89 of")
        self.note.refresh_from_db()
        self.assertEqual(self.note.supplier_note_number, "RIL/CN/89")
        # The refusal asked for, and nothing else.
        self.assertEqual(self.problems, ["Failed to load resource: the server responded with a status of 400 (Bad Request)"])

    def test_the_clerk_reads_it_and_records_none(self):
        clerk = self.sign_in(self.person("Purchasing Clerk"), f"/app/purchasing/bills/{self.note.pk}")
        expect(clerk.get_by_label("Supplier's credit note")).to_have_text("Not yet received")
        expect(clerk.get_by_role("button", name="Supplier's credit note")).to_have_count(0)
        self.assertEqual(self.problems, [])
