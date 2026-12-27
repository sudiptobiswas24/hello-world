"""
Wave 2, purchasing (w2-pur), in a browser by the people who do the work: accounts charging a transporter's
freight bill for the deliveries it carried (O723), stores receiving within the tolerance agreed and one truck
weighed for two orders (O733), and the buyer reading a vendor's scorecard down to the records behind it (O725).
Every figure the screen shows is read back from the database.
"""

import datetime
import re
from decimal import Decimal

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.accounting.models import Account, AccountType, ChargeType
from apps.core.models import Company, Party, PartyRole, PartyRoleAssignment
from apps.purchasing.models import Bill, BillLine

from .tests_browser import BrowserTestCase


def panel(page, title):
    return page.locator("section.related").filter(has=page.get_by_role("heading", name=title, exact=True))


class FreightBillInTheBrowserTests(BrowserTestCase):
    """O723: a freight bill's deliveries change while it is a draft; posted, the screen offers neither way."""

    def setUp(self):
        super().setUp()
        self.payable = Account.objects.create(code="2000", name="Payables", account_type=AccountType.LIABILITY)
        company = Company.get()
        company.default_payable_account = self.payable
        company.save()
        self.carrier = Party.objects.create(code="T-1", name="Deccan Roadways")
        PartyRoleAssignment.objects.create(party=self.carrier, role=PartyRole.VENDOR)
        self.delivery = self.ship(self.make_order("10", "100"), "10")
        self.delivery.record_transport(self.carrier, "LR-5521", datetime.date(2026, 3, 3), "MH12AB1234")
        freight = ChargeType.objects.create(code="FRT-OUT", name="Freight outward", expense_account=self.cogs)
        self.bill = Bill.objects.create(vendor=self.carrier, bill_date=datetime.date(2026, 3, 31),
                                        payable_account=self.payable, reference="DR/311")
        BillLine.objects.create(bill=self.bill, charge=freight, description="Freight, March",
                                quantity=Decimal("1"), unit_price=Decimal("4500"), expense_account=self.cogs)

    def test_carried_on_the_draft_taken_off_and_fixed_once_posted(self):
        accounts = self.sign_in(self.person("AP Manager"), f"/app/purchasing/bills/{self.bill.pk}")
        carried = panel(accounts, "Deliveries carried")
        carried.get_by_role("button", name="Add a delivery").click()
        form = accounts.get_by_role("form", name="Add a delivery")
        form.get_by_role("combobox", name="Delivery").fill(self.delivery.number)
        accounts.get_by_role("option", name=re.compile(re.escape(self.delivery.number))).click()
        form.get_by_role("button", name="Add a delivery").click()
        expect(carried.locator("tbody")).to_contain_text("LR-5521")
        self.assertEqual(list(self.bill.carried.values_list("delivery", flat=True)), [self.delivery.pk])

        # The reverse, on the draft: taken off, listed as unbilled again, then charged once more.
        carried.get_by_role("button", name="Remove the line").click()
        expect(carried.locator("tbody")).not_to_contain_text("LR-5521")
        self.assertEqual(self.bill.carried.count(), 0)
        carried.get_by_role("button", name="Add a delivery").click()
        form = accounts.get_by_role("form", name="Add a delivery")
        form.get_by_role("combobox", name="Delivery").fill(self.delivery.number)
        accounts.get_by_role("option", name=re.compile(re.escape(self.delivery.number))).click()
        form.get_by_role("button", name="Add a delivery").click()
        expect(carried.locator("tbody")).to_contain_text("LR-5521")

        accounts.get_by_role("button", name="Post", exact=True).click()
        self.toast(accounts, "posted")
        expect(accounts.locator(".pill", has_text="Unpaid").first).to_be_visible()
        self.bill.refresh_from_db()
        self.assertTrue(self.bill.posted)
        # Posted, what it charges for stands: neither the add nor the remove is offered.
        expect(carried.locator("tbody")).to_contain_text("LR-5521")
        expect(carried.get_by_role("button", name="Remove the line")).to_have_count(0)
        expect(carried.get_by_role("button", name="Add a delivery")).to_have_count(0)
        self.assertEqual(list(self.bill.carried.values_list("delivery", flat=True)), [self.delivery.pk])
        self.assertEqual(self.problems, [])

    def test_carried_in_error_taken_back_and_charged_on_the_bill_that_owes_it(self):
        """
        Review of w2-pur, finding 7: the March bill (4,500.00) charged a delivery in error and is posted. Debited
        whole on the screen, its note takes the delivery back; April's bill then carries it.
        """
        from apps.purchasing.freight import carry, unbilled_freight

        carry(self.bill, self.delivery)
        self.bill.post()
        self.bill.refresh_from_db()
        april = Bill.objects.create(vendor=self.carrier, bill_date=datetime.date(2026, 4, 30),
                                    payable_account=self.payable, reference="DR/430")
        BillLine.objects.create(bill=april, charge=self.bill.lines.get().charge, description="Freight, April",
                                quantity=Decimal("1"), unit_price=Decimal("4500"), expense_account=self.cogs)
        accounts = self.sign_in(self.person("AP Manager"), f"/app/purchasing/bills/{self.bill.pk}")
        expect(panel(accounts, "Deliveries carried").locator("tbody")).to_contain_text("LR-5521")
        with self.answering(accounts, "") as asked:
            accounts.get_by_role("button", name="Debit note").click()
            taken_back = panel(accounts, "Deliveries taken back")
            expect(taken_back.locator("tbody")).to_contain_text("LR-5521")
        self.assertIn(f"It takes back {self.delivery.number}", asked[0])
        note = Bill.objects.get(debits=self.bill)
        self.assertEqual((note.posted, note.total()), (True, Decimal("4500.00")))
        self.assertEqual([row["number"] for row in unbilled_freight(self.carrier)], [self.delivery.number])
        # Posted, the note stands: nothing on it is offered to change.
        expect(taken_back.get_by_role("button", name="Remove the line")).to_have_count(0)

        accounts.goto(f"{self.live_server_url}/app/purchasing/bills/{april.pk}")
        carried = panel(accounts, "Deliveries carried")
        carried.get_by_role("button", name="Add a delivery").click()
        form = accounts.get_by_role("form", name="Add a delivery")
        form.get_by_role("combobox", name="Delivery").fill("LR-55")
        accounts.get_by_role("option", name=re.compile(re.escape(self.delivery.number))).click()
        form.get_by_role("button", name="Add a delivery").click()
        expect(carried.locator("tbody")).to_contain_text("LR-5521")
        self.assertEqual(list(april.carried.values_list("delivery", flat=True)), [self.delivery.pk])
        self.assertEqual(unbilled_freight(self.carrier), [])

        # March still says what it charged for, and the note that took it back.
        accounts.goto(f"{self.live_server_url}/app/purchasing/bills/{self.bill.pk}")
        expect(panel(accounts, "Deliveries carried").locator("tbody")).to_contain_text(note.number)
        self.assertEqual(self.problems, [])

    def test_part_of_it_debited_on_the_screen_with_one_delivery_taken_back(self):
        """
        O831: the March bill (4,500.00) charged two deliveries and is posted; one was charged in error, and half the
        amount is owed back. Debit part drafts a note of all that is left; its line is cut to 0.5 (2,250.00), it
        takes back LR-5522 alone, and posted, LR-5522 is unbilled again while LR-5521 stays charged.
        """
        from apps.purchasing.freight import carry, unbilled_freight

        second = self.ship(self.make_order("5", "100"), "5")
        second.record_transport(self.carrier, "LR-5522", datetime.date(2026, 3, 4), "MH12AB1234")
        carry(self.bill, self.delivery)
        carry(self.bill, second)
        self.bill.post()
        accounts = self.sign_in(self.person("AP Manager"), f"/app/purchasing/bills/{self.bill.pk}")
        expect(panel(accounts, "Deliveries carried").locator("tbody")).to_contain_text("LR-5522")
        accounts.get_by_role("button", name="Debit part").click()
        self.toast(accounts, "Debit note drafted")
        note = Bill.objects.get(debits=self.bill)
        accounts.wait_for_url(re.compile(rf"/purchasing/bills/{note.pk}$"))
        self.assertFalse(note.posted)
        quantity = accounts.locator(".lines tbody tr", has_text="Freight").get_by_label("Quantity")
        quantity.fill("0.5")
        with accounts.expect_response(lambda reply: "/api/purchasing/bill-lines/" in reply.url
                                      and reply.request.method == "PATCH" and reply.ok):
            quantity.press("Enter")
        taken_back = panel(accounts, "Deliveries taken back")
        taken_back.get_by_role("button", name="Take back a delivery").click()
        form = accounts.get_by_role("form", name="Take back a delivery")
        form.get_by_label("Delivery").select_option(label=f"{second.number} · LR-5522")
        form.get_by_role("button", name="Take back a delivery").click()
        expect(taken_back.locator("tbody")).to_contain_text("LR-5522")
        accounts.get_by_role("button", name="Post", exact=True).click()
        self.toast(accounts, "posted")
        note.refresh_from_db()
        self.assertEqual((note.posted, note.total()), (True, Decimal("2250.00")))
        self.assertEqual([row["number"] for row in unbilled_freight(self.carrier)], [second.number])
        expect(accounts.locator(".totals")).to_contain_text("2,250.00")
        self.assertEqual(self.problems, [])

    def test_the_purchase_manager_reads_it_and_charges_nothing(self):
        from apps.purchasing.freight import carry

        carry(self.bill, self.delivery)
        manager = self.sign_in(self.person("Purchase Manager"), f"/app/purchasing/bills/{self.bill.pk}")
        # Present first: the bill's line, read on the screen, before any absence is counted.
        expect(manager.locator(".lines tbody tr", has_text="Freight")).to_have_count(1)
        expect(manager.get_by_role("button", name="Add a delivery")).to_have_count(0)
        expect(manager.get_by_role("button", name="Remove the line")).to_have_count(0)


class ReceivingCase(BrowserTestCase):
    """Polymer bought by the kilogramme from one vendor, a weighbridge to weigh the truck, and the vendor's orders."""

    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import Permission, User

        from apps.core.models import UnitOfMeasure
        from apps.inventory.models import Item
        from apps.quality.calibration import Instrument

        self.payable = Account.objects.create(code="2000", name="Payables", account_type=AccountType.LIABILITY)
        company = Company.get()
        company.default_payable_account = self.payable
        company.save()
        self.kg = UnitOfMeasure.objects.create(code="kg", name="Kilogram", category="weight")
        self.polymer = Item.objects.create(sku="PP-RAFFIA", name="Polypropylene raffia", uom=self.kg)
        self.supplier = Party.objects.create(code="RIL", name="Polymer Supplier")
        PartyRoleAssignment.objects.create(party=self.supplier, role=PartyRole.VENDOR)
        Instrument.objects.create(code="WB-1", name="Weighbridge", interval_days=365, is_weighbridge=True)
        self.typist = User.objects.create_user("typist")
        self.typist.user_permissions.add(Permission.objects.get(codename="type_weight"))

    def url(self, path):
        return f"{self.live_server_url}/app{path}"

    def order(self, quantity, confirm=True):
        from apps.purchasing.models import BillPolicy, PurchaseOrder, PurchaseOrderLine

        order = PurchaseOrder.objects.create(vendor=self.supplier, order_date=datetime.date(2026, 3, 2),
                                             bill_policy=BillPolicy.ORDERED)
        PurchaseOrderLine.objects.create(order=order, item=self.polymer, uom=self.kg, quantity=Decimal(quantity),
                                         unit_price=Decimal("95"), warehouse=self.warehouse)
        if confirm:
            order.confirm()
        return order

    def weighing(self, gross="25860", tare="15920"):
        from apps.inventory.gate import GateVisit

        visit = GateVisit.objects.create(vehicle_number="MH12AB1234", driver_name="Ramesh", purpose="inward_order")
        weighing = visit.start_weighing("WB-1")
        weighing.record("gross", "typed", gross, reason="power", by=self.typist)
        weighing.record("tare", "typed", tare, reason="power", by=self.typist)
        return weighing


class ReceivingToleranceInTheBrowserTests(ReceivingCase):
    """O733: purchasing agrees the tolerance, the buyer's order takes it, the store receives within it, and back."""

    def test_agreed_ordered_received_within_it_refused_beyond_and_sent_back(self):
        from apps.purchasing.models import GoodsReceipt, PurchaseOrder, ReceivingTolerance

        # The Purchase Manager agrees half a per cent either way for polymer.
        manager = self.sign_in(self.person("Purchase Manager"), "/app/purchasing/receiving-tolerances/new")
        manager.get_by_role("combobox", name="Item").fill("PP-RAFFIA")
        manager.get_by_role("option", name=re.compile("PP-RAFFIA")).click()
        manager.get_by_label("Tolerance %").fill("0.50")
        manager.get_by_label("Agreed").fill("polymer by weight")
        manager.get_by_role("button", name="Create", exact=True).click()
        manager.wait_for_url(re.compile(r"/purchasing/receiving-tolerances/\d+$"))
        tolerance = ReceivingTolerance.objects.get()
        self.assertEqual((tolerance.item, tolerance.vendor, tolerance.percent), (self.polymer, None, Decimal("0.50")))

        # The buyer's draft order takes it on its line, typed over and back, then confirmed.
        order = self.order("10000", confirm=False)
        buyer = self.new_page()
        self.sign_in(self.person("Purchasing Clerk"), f"/app/purchasing/orders/{order.pk}", page=buyer)
        tolerances = buyer.get_by_role("region", name="Receiving tolerance")
        expect(tolerances.locator("tbody tr")).to_contain_text("10,050")
        tolerances.get_by_label("Line 1 tolerance").fill("1")
        tolerances.get_by_label("Line 1 tolerance").press("Enter")
        expect(tolerances.locator("tbody tr")).to_contain_text("10,100")
        self.assertEqual(order.lines.get().receiving_tolerance_percent, Decimal("1.00"))
        tolerances.get_by_label("Line 1 tolerance").fill("0.5")
        tolerances.get_by_label("Line 1 tolerance").press("Enter")
        expect(tolerances.locator("tbody tr")).to_contain_text("10,050")
        buyer.get_by_role("button", name="Confirm", exact=True).click()
        expect(buyer.locator(".pill", has_text="confirmed")).to_be_visible()
        # Confirmed, the tolerance is a term of the order: shown, not typed over.
        expect(tolerances.get_by_label("Line 1 tolerance")).to_have_count(0)
        expect(tolerances.locator("tbody tr")).to_contain_text("0.50%")

        # The store receives: beyond it refused in words, within it posted.
        store = self.new_page()
        self.sign_in(self.person("Warehouse Staff"), f"/app/purchasing/orders/{order.pk}", page=store)
        store.get_by_role("button", name="Receive", exact=True).click()
        store.wait_for_url(re.compile(r"/purchasing/goods-in/\d+$"))
        receipt = GoodsReceipt.objects.get(pk=int(store.url.rsplit("/", 1)[1]))
        quantity = store.get_by_label("Quantity of PP-RAFFIA - Polypropylene raffia")
        quantity.fill("10060")
        quantity.press("Enter")
        expect(quantity).to_have_value(re.compile("10,?060"))
        store.get_by_role("button", name="Post receipt").click()
        expect(store.locator(".toast-bad", has_text="0.5% over it accepted: at most 10050")).to_be_visible()
        self.assertFalse(GoodsReceipt.objects.get(pk=receipt.pk).posted)
        quantity.fill("10040")
        quantity.press("Enter")
        expect(quantity).to_have_value(re.compile("10,?040"))
        store.get_by_role("button", name="Post receipt").click()
        expect(store.locator(".pill", has_text="Received")).to_be_visible()
        line = PurchaseOrder.objects.get(pk=order.pk).lines.get()
        self.assertEqual((line.quantity_received(), line.quantity_unbilled()), (Decimal("10040"), Decimal("10040")))
        self.assertEqual(self.balance(self.grni), Decimal("-953800.00"))

        # The reverse: the 40 over sent back.
        store.get_by_role("button", name="Send goods back").click()
        store.get_by_label("Quantity of PP-RAFFIA - Polypropylene raffia going back").fill("40")
        store.get_by_role("button", name="Post the return").click()
        store.wait_for_url(re.compile(rf"/purchasing/goods-in/(?!{receipt.pk}$)\d+$"))
        expect(store.locator(".pill").first).to_be_visible()
        self.assertEqual(line.quantity_received(), Decimal("10000"))
        self.assertEqual(self.balance(self.grni), Decimal("-950000.00"))

        # The tolerance taken off its screen: the order keeps the term it was given.
        with self.answering(manager, ""):
            manager.get_by_role("button", name="Delete").click()
            manager.wait_for_url(re.compile(r"/purchasing/receiving-tolerances$"))
        self.assertFalse(ReceivingTolerance.objects.exists())
        self.assertEqual(line.__class__.objects.get(pk=line.pk).most_receivable(), Decimal("10050.0000"))

        # The store reads the order's limit; it does not agree tolerances.
        expect(self.links(store, "Receiving tolerances")).to_have_count(0)
        # The one refusal asked for, and nothing else.
        self.assertEqual(self.problems, ["Failed to load resource: the server responded with a status of 400 (Bad Request)"])

    def test_one_truck_two_orders_split_by_invoice_weight(self):
        from apps.purchasing.models import GoodsReceipt

        weighing = self.weighing()
        first, second = self.order("6000"), self.order("4000")
        store = self.sign_in(self.person("Warehouse Staff"), "/app/purchasing/goods-in")
        made = []
        for order, invoiced, quantity in ((first, "6000", "5964"), (second, "4000", "3976")):
            store.goto(self.url(f"/purchasing/orders/{order.pk}"))
            store.get_by_role("button", name="Receive", exact=True).click()
            store.wait_for_url(re.compile(r"/purchasing/goods-in/\d+$"))
            receipt = GoodsReceipt.objects.get(pk=int(store.url.rsplit("/", 1)[1]))
            store.get_by_label("Weighbridge slip").select_option(value=str(weighing.pk))
            expect(store.get_by_label("Weighbridge slip")).to_have_value(str(weighing.pk))
            store.get_by_label("Invoice weight (kg)").fill(invoiced)
            store.get_by_label("Invoice weight (kg)").press("Enter")
            # Committed, the box shows what is stored until the save is read back: wait for it, or the quantity's
            # save overlapped this one on a loaded machine and the line still read 4000 fifteen seconds later.
            expect(store.get_by_label("Invoice weight (kg)")).to_have_value(
                re.compile(invoiced[0] + ",?" + invoiced[1:]))
            box = store.get_by_label("Quantity of PP-RAFFIA - Polypropylene raffia")
            box.fill(quantity)
            box.press("Enter")
            expect(box).to_have_value(re.compile(quantity[0] + ",?" + quantity[1:]))
            made.append(receipt)
        a, b = (GoodsReceipt.objects.get(pk=row.pk) for row in made)
        self.assertEqual((a.weighing_id, b.weighing_id, b.documented_weight_kg), (weighing.pk, weighing.pk,
                                                                                   Decimal("4000.000")))
        store.goto(self.url(f"/purchasing/goods-in/{a.pk}"))
        weighed = store.get_by_label("Weighed")
        expect(weighed).to_contain_text("5,964")
        expect(weighed).to_contain_text("its share of the truck's 9,940 kg")
        # 36 kg short of its 6,000 kg challan, against 30 allowed at the item's 0.5% (scenarios.py W5).
        expect(weighed).to_contain_text("short 36, beyond the tolerance: a claim")
        store.get_by_role("button", name="Post receipt").click()
        expect(store.locator(".pill", has_text="Received")).to_be_visible()
        store.goto(self.url(f"/purchasing/goods-in/{b.pk}"))
        expect(store.get_by_label("Weighed")).to_contain_text("3,976")
        store.get_by_role("button", name="Post receipt").click()
        expect(store.locator(".pill", has_text="Received")).to_be_visible()
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual((a.weighed_net_kg, b.weighed_net_kg), (Decimal("5964.000"), Decimal("3976.000")))

        # The reverse, one of the set sent back in full: the other's share stands as it was kept.
        store.get_by_role("button", name="Send goods back").click()
        store.get_by_label("Quantity of PP-RAFFIA - Polypropylene raffia going back").fill("3976")
        store.get_by_role("button", name="Post the return").click()
        store.wait_for_url(re.compile(rf"/purchasing/goods-in/(?!{b.pk}$)\d+$"))
        self.assertEqual(second.lines.get().quantity_received(), Decimal("0"))
        store.goto(self.url(f"/purchasing/goods-in/{a.pk}"))
        expect(store.get_by_label("Weighed")).to_contain_text("5,964")
        self.assertEqual(GoodsReceipt.objects.get(pk=a.pk).weight_comparison()["net_kg"], Decimal("5964.000"))
        self.assertEqual(self.problems, [])

    def test_a_truck_heavier_than_its_invoice_reads_over_it(self):
        from apps.purchasing.models import GoodsReceipt, ReceivingTolerance

        # The demo's lorry with one order: 26,050 in, 16,020 out, 10,030 kg net against a challan of 10,000, received
        # within the half per cent agreed (at most 10,050). The screen read "short -30" (scenarios.py W9).
        ReceivingTolerance.objects.create(item=self.polymer, percent=Decimal("0.50"))
        weighing = self.weighing(gross="26050", tare="16020")
        order = self.order("10000")
        store = self.sign_in(self.person("Warehouse Staff"), f"/app/purchasing/orders/{order.pk}")
        store.get_by_role("button", name="Receive", exact=True).click()
        store.wait_for_url(re.compile(r"/purchasing/goods-in/\d+$"))
        receipt = int(store.url.rsplit("/", 1)[1])
        store.get_by_label("Weighbridge slip").select_option(value=str(weighing.pk))
        expect(store.get_by_label("Weighbridge slip")).to_have_value(str(weighing.pk))
        store.get_by_label("Invoice weight (kg)").fill("10000")
        store.get_by_label("Invoice weight (kg)").press("Enter")
        expect(store.get_by_label("Invoice weight (kg)")).to_have_value(re.compile("10,?000"))
        box = store.get_by_label("Quantity of PP-RAFFIA - Polypropylene raffia")
        box.fill("10030")
        box.press("Enter")
        expect(box).to_have_value(re.compile("10,?030"))
        store.get_by_role("button", name="Post receipt").click()
        expect(store.locator(".pill", has_text="Received")).to_be_visible()
        weighed = store.get_by_label("Weighed")
        expect(weighed).to_contain_text("over the invoice by 30")
        expect(weighed).not_to_contain_text("short")
        posted = GoodsReceipt.objects.get(pk=receipt)
        self.assertEqual((posted.weighed_net_kg, posted.weight_comparison()["shortage"]),
                         (Decimal("10030.000"), Decimal("-30.000")))
        self.assertEqual(self.problems, [])


class VendorScorecardInTheBrowserTests(ReceivingCase):
    """O725: the buyer's manager reads each vendor by value, and opens one on the records behind its figures."""

    def setUp(self):
        super().setUp()
        from apps.core.models import UnitOfMeasure
        from apps.inventory.models import ItemUnit
        from apps.purchasing.models import GoodsReceipt, GoodsReceiptLine, PurchaseOrder, PurchaseOrderLine

        tonne = UnitOfMeasure.objects.create(code="MT", name="Tonne", category="weight")
        ItemUnit.objects.create(item=self.polymer, uom=tonne, factor=Decimal("1000"))
        day = datetime.date(2026, 10, 1)
        self.receipts = []
        for quantity, price, unit, came, days in (("16", "95000", tonne, "16", 10), ("16000", "95", self.kg, "8000", 20)):
            order = PurchaseOrder.objects.create(vendor=self.supplier, order_date=day)
            line = PurchaseOrderLine.objects.create(order=order, item=self.polymer, uom=unit, quantity=Decimal(quantity),
                                                    unit_price=Decimal(price), expected_date=day + datetime.timedelta(days=10))
            order.confirm()
            receipt = GoodsReceipt.objects.create(purchase_order=order, receipt_date=day + datetime.timedelta(days=days))
            GoodsReceiptLine.objects.create(receipt=receipt, order_line=line, warehouse=self.warehouse,
                                            quantity_received=Decimal(came))
            receipt.post()
            self.receipts.append(receipt)

    def test_by_value_and_down_to_its_records(self):
        manager = self.sign_in(self.person("Purchase Manager"), "/app/purchasing/vendor-scorecard")
        row = manager.locator("tbody tr", has_text="Polymer Supplier")
        expect(row).to_contain_text("75.00%")
        expect(row).to_contain_text("66.67%")
        expect(row).to_contain_text("30,40,000.00")
        row.get_by_role("link", name="Polymer Supplier").click()
        manager.wait_for_url(re.compile(rf"/purchasing/vendor-scorecard/{self.supplier.pk}"))
        figures = manager.get_by_label("Figures")
        expect(figures).to_contain_text("30,40,000.00 on 2 lines, 1 open")
        expect(figures).to_contain_text("75.00%, 22,80,000.00 received")
        expect(figures).to_contain_text("66.67%; late by 10 days on average")
        late = manager.locator("tbody tr", has_text=self.receipts[1].number)
        expect(late).to_contain_text("7,60,000.00")
        expect(late.locator("td").last).to_have_text("10")
        on_time = manager.locator("tbody tr", has_text=self.receipts[0].number)
        expect(on_time).to_contain_text("15,20,000.00")
        expect(on_time.locator("td").last).to_have_text("0")
        # The manager reads bills and claims: their lists are shown, here with nothing in them.
        expect(manager.get_by_text("Every bill at the price agreed.")).to_be_visible()
        expect(manager.get_by_test_id("prices-withheld")).to_have_count(0)
        # Back to every vendor, the span kept.
        manager.get_by_role("link", name="Every vendor").click()
        expect(manager.locator("tbody tr", has_text="Polymer Supplier")).to_contain_text("75.00%")
        self.assertEqual(self.problems, [])

    def test_the_store_reads_the_figures_not_each_bill_and_claim(self):
        """Review of w2-pur, finding 5: a store reads orders, not what each bill charged nor each weight claim."""
        store = self.sign_in(self.person("Warehouse Staff"), f"/app/purchasing/vendor-scorecard/{self.supplier.pk}")
        expect(store.get_by_label("Figures")).to_contain_text("30,40,000.00 on 2 lines, 1 open")
        expect(store.get_by_test_id("prices-withheld")).to_have_text("Each bill is shown to whoever reads bills.")
        expect(store.get_by_test_id("claims-withheld")).to_have_text("Each claim is shown to whoever reads weight claims.")
        expect(store.locator("tbody tr", has_text=self.receipts[1].number)).to_contain_text("7,60,000.00")
        self.assertEqual(self.problems, [])

    def test_a_sales_rep_is_not_offered_it(self):
        rep = self.sign_in(self.person("Sales Rep"), "/app/")
        expect(self.links(rep, "Vendor scorecard")).to_have_count(0)


class ReceiptRouteInTheBrowserTests(ReceivingCase):
    """
    Review of w2-pur, finding 8: a warehouse could be given a receipt route on the Warehouse screen while only the
    API moved goods along it. WH1 receives through its bay; the store moves part on, puts it back, and moves it all.
    Worked in calc_w2-pur/review_scenarios.py F8: 100 kg in the bay; 40 moved on (60 and 40); put back (100 and 0).
    """

    def setUp(self):
        super().setUp()
        from apps.inventory.models import Warehouse
        from apps.purchasing.models import GoodsReceipt, GoodsReceiptLine

        self.bay = Warehouse.objects.create(code="BAY", name="Receiving bay")
        self.warehouse.receipt_route = "input"
        self.warehouse.input_warehouse = self.bay
        self.warehouse.save()
        order = self.order("100")
        self.receipt = GoodsReceipt.objects.create(purchase_order=order, receipt_date=datetime.date(2026, 3, 3))
        self.line = GoodsReceiptLine.objects.create(receipt=self.receipt, order_line=order.lines.get(),
                                                    warehouse=self.warehouse, quantity_received=Decimal("100"))
        self.receipt.post()

    def test_moved_on_put_back_and_moved_on_whole_by_the_store(self):
        store = self.sign_in(self.person("Warehouse Staff"), f"/app/purchasing/goods-in/{self.receipt.pk}")
        route = store.get_by_role("region", name=re.compile("^On its way in"))
        steps = route.get_by_role("table", name=re.compile("^Steps of"))
        expect(steps.locator("tbody tr", has_text="BAY")).to_contain_text("100")
        expect(steps.locator("tbody tr", has_text="BAY")).to_contain_text("Here now")

        route.get_by_label("Quantity to move to WH1").fill("40")
        route.get_by_role("button", name="Move on to WH1").click()
        self.toast(store, "40 moved from BAY to WH1")
        expect(steps.locator("tbody tr", has_text="BAY")).to_contain_text("60")
        expect(steps.locator("tbody tr", has_text="WH1")).to_contain_text("40")
        self.assertEqual((self.polymer.on_hand_at(self.bay), self.polymer.on_hand_at(self.warehouse)),
                         (Decimal("60"), Decimal("40")))
        moves = route.get_by_role("table", name=re.compile("^Moves of"))
        expect(moves.locator("tbody tr")).to_have_count(1)

        # Moved on by mistake: put back, the transfer it made cancelled.
        moves.get_by_role("button", name="Put back in BAY").click()
        self.toast(store, "40 put back in BAY")
        expect(moves).to_have_count(0)
        expect(steps.locator("tbody tr", has_text="BAY")).to_contain_text("100")
        self.assertEqual((self.polymer.on_hand_at(self.bay), self.polymer.on_hand_at(self.warehouse)),
                         (Decimal("100"), Decimal("0")))

        # All of it, the box left empty.
        route.get_by_role("button", name="Move on to WH1").click()
        self.toast(store, "100 moved from BAY to WH1")
        expect(steps.locator("tbody tr", has_text="WH1")).to_contain_text("Here now")
        expect(route.get_by_role("button", name=re.compile("^Move on"))).to_have_count(0)
        self.assertEqual((self.polymer.on_hand_at(self.bay), self.polymer.on_hand_at(self.warehouse)),
                         (Decimal("0"), Decimal("100")))
        self.assertEqual(self.problems, [])

    def test_the_buyer_reads_where_they_are_and_moves_nothing(self):
        buyer = self.sign_in(self.person("Purchase Manager"), f"/app/purchasing/goods-in/{self.receipt.pk}")
        route = buyer.get_by_role("region", name=re.compile("^On its way in"))
        expect(route.get_by_role("table", name=re.compile("^Steps of")).locator("tbody tr", has_text="BAY")) \
            .to_contain_text("100")
        expect(route.get_by_role("button", name=re.compile("^Move on|^Put back"))).to_have_count(0)
        self.assertEqual(self.problems, [])
