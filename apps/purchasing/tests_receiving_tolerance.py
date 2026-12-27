"""
O733: a receiving tolerance, a per cent either way, per item, overridden per vendor and per order line, and one
truck's weighing split over several orders' receipts by the weight each invoice says. Numbers worked in
/home/user/work/calc_w2-pur/scenarios.py (T1-T7, H1-H6, W0-W8). Refusals first.
"""

from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounting.models import ChargeType
from apps.inventory.models import Item, ItemUnit
from apps.core.models import Party, PartyRole, PartyRoleAssignment, UnitOfMeasure

from .models import (
    BillPolicy, GoodsReceipt,
    GoodsReceiptLine, PurchaseOrder, PurchaseOrderLine, ReceivingTolerance, weight_in_kg,
)
from .tests_weight_claims import DAY, WeighedReceiptTestCase

D = Decimal


class ToleranceCase(WeighedReceiptTestCase):
    def setUp(self):
        super().setUp()
        self.half = ReceivingTolerance.objects.create(item=self.polymer, percent=D("0.50"), note="polymer by weight")

    def draft(self, line, quantity, weighing=None, documented=None):
        receipt = GoodsReceipt.objects.create(purchase_order=line.order, receipt_date=DAY, weighing=weighing,
                                              documented_weight_kg=D(documented) if documented else None)
        GoodsReceiptLine.objects.create(receipt=receipt, order_line=line, warehouse=self.warehouse,
                                        quantity_received=D(quantity))
        return receipt

    def received(self, line, quantity):
        receipt = self.draft(line, quantity)
        receipt.post()
        return receipt

    def as_(self, role, name=None):
        user = User.objects.create_user(name or "api-" + role.replace(" ", "-").lower())
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client


class ReceivingToleranceRefusals(ToleranceCase, TestCase):
    def test_beyond_the_tolerance_is_refused_in_words(self):  # T1
        line = self.order()
        receipt = self.draft(line, "10060")
        with self.assertRaisesMessage(ValidationError, "Receiving 10060 of PP-RAFFIA - Polypropylene raffia would "
                                      "exceed the ordered quantity (10000, and 0.5% over it accepted: at most 10050; "
                                      "0 already received)."):
            receipt.post()
        self.assertFalse(GoodsReceipt.objects.get(pk=receipt.pk).posted)

    def test_receipts_add_up_against_it(self):  # T2
        line = self.order()
        self.received(line, "6000")
        self.received(line, "4050")
        with self.assertRaisesMessage(ValidationError, "at most 10050; 10050 already received"):
            self.received(line, "1")
        self.assertEqual(line.quantity_received(), D("10050"))

    def test_an_item_without_one_is_received_to_its_quantity(self):  # T3
        film = Item.objects.create(sku="FILM", name="Film", uom=self.kg)
        line = self.order("100", "40", item=film)
        self.assertEqual((line.receiving_tolerance_percent, line.most_receivable()), (D("0"), D("100")))
        with self.assertRaisesMessage(ValidationError, "exceed the ordered quantity (100; 0 already received)."):
            self.received(line, "101")

    def test_an_edit_of_the_quantity_below_what_came_is_refused(self):  # T4
        line = self.order()
        self.received(line, "10040")
        line.refresh_from_db()
        line.quantity = D("9990")
        with self.assertRaisesMessage(ValidationError, "10040 of this line has already been received or billed; the "
                                                       "quantity, with its 0.5% tolerance, cannot drop below that."):
            line.save()
        line.quantity = D("9991")
        line.save()
        self.assertEqual(PurchaseOrderLine.objects.get(pk=line.pk).most_receivable(), D("10040.9550"))

    def test_the_tolerance_cut_below_what_came_is_refused(self):  # T5
        line = self.order()
        self.received(line, "10040")
        line.refresh_from_db()
        line.receiving_tolerance_percent = D("0.3")
        with self.assertRaisesMessage(ValidationError, "with its 0.3% tolerance, cannot drop below that"):
            line.save()

    def test_billed_up_to_what_came_and_no_further(self):  # T6
        line = self.order()
        with self.assertRaisesMessage(ValidationError, "would exceed the ordered quantity (10000; 0 already billed)"):
            self.bill(line, "10040")
        self.received(line, "10040")
        with self.assertRaisesMessage(ValidationError, "would exceed the ordered quantity (10040; 0 already billed)"):
            self.bill(line, "10041")
        self.bill(line, "10040")
        self.assertEqual(line.quantity_billed(), D("10040"))

    def test_a_charge_takes_none(self):  # T7
        freight = ChargeType.objects.create(code="FRT", name="Freight", expense_account=self.cogs)
        line = self.order()
        charge = PurchaseOrderLine(order=line.order, charge=freight, quantity=D("1"), unit_price=D("500"),
                                   receiving_tolerance_percent=D("1"))
        with self.assertRaisesMessage(ValidationError, "is received to its quantity exactly: a charge is not received"):
            charge.save()

    def test_out_of_range_is_refused(self):
        with self.assertRaisesMessage(ValidationError, "from nothing to less than a hundred per cent"):
            ReceivingTolerance.objects.create(item=self.polymer, vendor=self.vendor, percent=D("100"))
        line = self.order()
        line.receiving_tolerance_percent = D("-1")
        with self.assertRaisesMessage(ValidationError, "from nothing to less than a hundred per cent"):
            line.save()

    def test_the_store_may_not_set_one(self):
        store = self.as_("Warehouse Staff")
        response = store.post("/api/purchasing/receiving-tolerances/",
                              {"item": self.polymer.pk, "vendor": self.vendor.pk, "percent": "1"}, format="json")
        self.assertEqual(response.status_code, 403, response.content)


class ReceivingToleranceHappy(ToleranceCase, TestCase):
    def test_within_it_received_and_billed_and_the_accrual_clears(self):  # H1
        line = self.order()
        receipt = self.received(line, "10040")
        self.assertEqual(self.balance(self.grni), D("-953800.00"))
        self.assertEqual(self.balance(self.stock), D("953800.00"))
        self.assertEqual(receipt.journal_entry.lines.get(account=self.stock).debit, D("953800.00"))
        self.bill(line, "10040")
        self.assertEqual(self.balance(self.grni), D("0"))
        self.assertEqual(line.quantity_unbilled(), D("0"))

    def test_the_vendors_overrides_the_items_and_the_line_both(self):  # H2, H3
        ReceivingTolerance.objects.create(item=self.polymer, vendor=self.vendor, percent=D("1"))
        line = self.order()
        self.assertEqual((line.receiving_tolerance_percent, line.most_receivable()), (D("1"), D("10100.0000")))
        typed = PurchaseOrderLine.objects.create(order=line.order, item=self.polymer, uom=self.kg,
                                                 quantity=D("10000"), unit_price=D("95"),
                                                 receiving_tolerance_percent=D("2"))
        self.assertEqual(typed.most_receivable(), D("10200.0000"))

    def test_written_down_on_the_line_as_a_term_of_the_order(self):
        line = self.order()
        self.half.percent = D("3")
        self.half.save()
        self.half.delete()
        line = PurchaseOrderLine.objects.get(pk=line.pk)
        self.assertEqual((line.receiving_tolerance_percent, line.most_receivable()), (D("0.50"), D("10050.0000")))

    def test_sixteen_tonnes_at_half_a_per_cent(self):  # H4
        tonne = UnitOfMeasure.objects.create(code="MT", name="Tonne", category="weight")
        ItemUnit.objects.create(item=self.polymer, uom=tonne, factor=D("1000"))
        line = self.order("16", "95000", uom=tonne)
        self.assertEqual(line.most_receivable(), D("16.0800"))
        self.received(line, "16.08")
        with self.assertRaisesMessage(ValidationError, "at most 16.08; 16.08 already received"):
            self.received(line, "0.001")

    def test_short_within_it_the_line_is_met(self):  # H5
        line = self.order()
        self.received(line, "9940")
        line = PurchaseOrderLine.objects.get(pk=line.pk)
        self.assertEqual((line.quantity_open(), line.is_fully_received()), (D("60"), False))
        self.received(line, "20")
        line = PurchaseOrderLine.objects.get(pk=line.pk)
        self.assertEqual((line.quantity_open(), line.is_fully_received()), (D("0"), True))
        with self.assertRaisesMessage(ValidationError, "already received in full"):
            line.close_short("vendor short")

    def test_the_overrun_sent_back(self):  # H6, the reverse
        line = self.order()
        receipt = self.received(line, "10040")
        back = receipt.create_return(quantities={receipt.lines.get(): D("40")}, debit_bills=False)
        self.assertTrue(back.posted)
        self.assertEqual(line.quantity_received(), D("10000"))
        self.assertEqual(self.balance(self.stock), D("950000.00"))
        with self.assertRaisesMessage(ValidationError, "10000"):
            receipt.create_return(quantities={receipt.lines.get(): D("10001")}, debit_bills=False)
        # Sent back, the room comes back: the 40 can come again, and no more than that.
        self.received(line, "40")
        with self.assertRaisesMessage(ValidationError, "at most 10050"):
            self.received(line, "11")

    def test_over_the_api_as_the_purchase_manager_and_the_clerk(self):
        manager = self.as_("Purchase Manager")
        made = manager.post("/api/purchasing/receiving-tolerances/",
                            {"item": self.polymer.pk, "vendor": self.vendor.pk, "percent": "1.00",
                             "note": "contract 2026"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual((made.json()["percent"], made.json()["vendor_name"]), ("1.00", "Polymer Supplier"))
        twice = manager.post("/api/purchasing/receiving-tolerances/",
                             {"item": self.polymer.pk, "vendor": self.vendor.pk, "percent": "2"}, format="json")
        self.assertEqual(twice.status_code, 400, twice.content)
        clerk = self.as_("Purchasing Clerk")
        order = clerk.post("/api/purchasing/purchase-orders/", {"vendor": self.vendor.pk, "order_date": str(DAY)},
                           format="json")
        self.assertEqual(order.status_code, 201, order.content)
        taken = clerk.post("/api/purchasing/purchase-order-lines/", {
            "order": order.json()["id"], "item": self.polymer.pk, "uom": self.kg.pk, "quantity": "10000",
            "unit_price": "95"}, format="json")
        self.assertEqual(taken.status_code, 201, taken.content)
        self.assertEqual((taken.json()["receiving_tolerance_percent"], taken.json()["most_receivable"]),
                         ("1.00", "10100.0000"))
        typed = clerk.patch(f"/api/purchasing/purchase-order-lines/{taken.json()['id']}/",
                            {"receiving_tolerance_percent": "0.25"}, format="json")
        self.assertEqual(typed.status_code, 200, typed.content)
        self.assertEqual(typed.json()["most_receivable"], "10025.0000")
        gone = manager.delete(f"/api/purchasing/receiving-tolerances/{made.json()['id']}/")
        self.assertEqual(gone.status_code, 204, gone.content)
        self.assertEqual(PurchaseOrderLine.objects.get(pk=taken.json()["id"]).receiving_tolerance_percent, D("0.25"))


class OneTruckSeveralOrders(ToleranceCase, TestCase):
    """W0-W8: the weighbridge's net of 9,940 kg split over two orders' receipts of 6,000 and 4,000 kg invoiced."""

    def two_on_one_truck(self, gross="25860", a="5964", b="3976"):
        weighing = self.weighing(gross=gross)
        first, second = self.order("6000"), self.order("4000")
        return weighing, self.draft(first, a, weighing, "6000"), self.draft(second, b, weighing, "4000")

    # refusals
    def test_more_than_its_share_is_refused(self):  # W4
        _, first, _ = self.two_on_one_truck(a="6000")
        with self.assertRaisesMessage(ValidationError, "weighed 5964 kg net for this receipt, its share of the "
                                                       "truck's 9940 kg; 6000 kg cannot be received on it"):
            first.post()

    def test_a_receipt_on_the_truck_saying_no_weight_is_refused(self):
        weighing, first, second = self.two_on_one_truck()
        second.documented_weight_kg = None
        second.save()
        with self.assertRaisesMessage(ValidationError, "came on the same truck and says no invoice or challan weight"):
            first.post()

    def test_once_one_posted_none_joins_leaves_or_changes(self):  # W6
        weighing, first, second = self.two_on_one_truck()
        first.post()
        third = GoodsReceipt(purchase_order=self.order("100").order, receipt_date=DAY, weighing=weighing,
                             documented_weight_kg=D("100"))
        with self.assertRaisesMessage(ValidationError, "net was split over its receipts when"):
            third.save()
        second.documented_weight_kg = D("4100")
        with self.assertRaisesMessage(ValidationError, f"{first.number} kept its share of {weighing.number} counting "
                                                       "this receipt's 4000 kg: post this receipt as it stands"):
            second.save()
        second.refresh_from_db()
        second.weighing = None
        with self.assertRaisesMessage(ValidationError, "kept its share"):
            second.save()
        second.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "kept its share"):
            second.delete()
        self.assertTrue(GoodsReceipt.objects.filter(pk=second.pk).exists())

    # happy
    def test_the_net_split_by_invoice_weight_and_kept_as_each_posts(self):  # W1
        weighing, first, second = self.two_on_one_truck()
        compared = first.weight_comparison()
        self.assertEqual((compared["net_kg"], compared["truck_net_kg"], compared["shared_with"]),
                         (D("5964.000"), D("9940.000"), [str(second)]))
        first.post()
        second.post()
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual((first.weighed_net_kg, second.weighed_net_kg), (D("5964.000"), D("3976.000")))
        a, b = first.weight_comparison(), second.weight_comparison()
        self.assertEqual((a["shortage"], a["allowance"], a["beyond_tolerance"]), (D("36.000"), D("30.00000"), True))
        self.assertEqual((b["shortage"], b["allowance"], b["beyond_tolerance"]), (D("24.000"), D("20.00000"), True))

    def test_to_the_gramme_summing_to_the_net(self):  # W2
        _, first, second = self.two_on_one_truck(gross="25861", a="5964.6", b="3976.4")
        first.post()
        second.post()
        self.assertEqual([GoodsReceipt.objects.get(pk=r.pk).weighed_net_kg for r in (first, second)],
                         [D("5964.600"), D("3976.400")])

    def test_a_truck_alone_keeps_its_whole_net(self):
        receipt = self.receipt(self.order(), "9940", self.weighing())
        self.assertEqual(GoodsReceipt.objects.get(pk=receipt.pk).weighed_net_kg, D("9940.000"))

    def test_a_claim_on_its_share_and_a_return_of_one_leaves_the_other(self):  # W5, W7
        weighing, first, second = self.two_on_one_truck()
        first.post()
        second.post()
        claim = self.raise_claim(first, against="supplier")
        self.assertEqual((D(claim["quantity"]), D(claim["value"])), (D("36"), D("3420.00")))
        # The reverse of one of the set: the other's share stands as it was kept.
        second = GoodsReceipt.objects.get(pk=second.pk)
        second.create_return(debit_bills=False)
        first = GoodsReceipt.objects.get(pk=first.pk)
        self.assertEqual((first.weighed_net_kg, first.weight_comparison()["net_kg"]), (D("5964.000"), D("5964.000")))
        self.raise_claim(GoodsReceipt.objects.get(pk=second.pk), status=400, against="supplier")

    def test_landed_by_weight_on_its_share(self):  # W8
        _, first, second = self.two_on_one_truck()
        first.post()
        self.assertEqual(weight_in_kg(first.lines.get()), D("5964.000"))

    def test_over_the_api_as_the_store(self):
        store = self.as_("Warehouse Staff")
        weighing = self.weighing()
        lines = [self.order("6000"), self.order("4000")]
        made = []
        for line, quantity, documented in zip(lines, ("5964", "3976"), ("6000", "4000")):
            receipt = store.post("/api/purchasing/goods-receipts/", {
                "purchase_order": line.order_id, "receipt_date": str(DAY), "weighing": weighing.pk,
                "documented_weight_kg": documented}, format="json")
            self.assertEqual(receipt.status_code, 201, receipt.content)
            added = store.post("/api/purchasing/goods-receipt-lines/", {
                "receipt": receipt.json()["id"], "order_line": line.pk, "warehouse": self.warehouse.pk,
                "quantity_received": quantity}, format="json")
            self.assertEqual(added.status_code, 201, added.content)
            made.append(receipt.json()["id"])
        posted = store.post(f"/api/purchasing/goods-receipts/{made[0]}/post_receipt/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content)
        self.assertEqual((posted.json()["weighed_net_kg"], posted.json()["weight"]["truck_net_kg"]),
                         ("5964.000", "9940.000"))
        late = store.patch(f"/api/purchasing/goods-receipts/{made[1]}/", {"documented_weight_kg": "4100"},
                           format="json")
        self.assertEqual(late.status_code, 400, late.content)
        self.assertIn("kept its share", str(late.json()))


class MetShortWithinToleranceTests(ToleranceCase, TestCase):
    """
    Review of w2-pur, finding 2 (calc_w2-pur/review_scenarios.py, F2). 10,000 kg at 0.5%: least accepted 9,950.
    9,960 received meets the line, short of it: the 40 are no more awaited than once closed short, so they are not
    billed either. Billed for 10,000, GRNI was left at 9,960 x 95 = 946,200.00 credit against 950,000.00 debit:
    3,800.00 for goods nothing awaits.
    """

    def test_ordered_a_line_met_short_bills_only_what_came(self):
        from .models import BillPolicy

        line = self.order()
        self.assertEqual(line.order.bill_policy, BillPolicy.ORDERED)
        self.received(line, "9960")
        line = PurchaseOrderLine.objects.get(pk=line.pk)
        self.assertEqual((line.quantity_open(), line.is_fully_received(), line.bill_limit()),
                         (D("0"), True, D("9960")))
        with self.assertRaisesMessage(ValidationError, "would exceed the received quantity of a line met within its "
                                                       "tolerance (9960; 0 already billed)"):
            self.bill(line, "10000")
        self.bill(line, "9960")
        line = PurchaseOrderLine.objects.get(pk=line.pk)
        self.assertEqual((line.quantity_unbilled(), line.is_fully_billed(), self.balance(self.grni)),
                         (D("0"), True, D("0")))

    def test_received_policy_a_line_met_short_and_billed_reads_billed_in_full(self):
        from .models import BillPolicy, PurchaseOrder

        line = self.order()
        PurchaseOrder.objects.filter(pk=line.order_id).update(bill_policy=BillPolicy.RECEIVED)
        line = PurchaseOrderLine.objects.get(pk=line.pk)
        self.received(line, "9960")
        self.bill(line, "9960")
        order = PurchaseOrder.objects.get(pk=line.order_id)
        self.assertEqual((order.receipt_status(), order.bill_status()), ("full", "full"))
        self.assertEqual(PurchaseOrderLine.objects.get(pk=line.pk).quantity_unbilled(), D("0"))

    def test_short_of_the_tolerance_the_rest_is_still_billed_as_ordered(self):
        """9,940 is under 9,950: not met, still awaited, and billed as ordered (10,000) under the ordered policy."""
        line = self.order()
        self.received(line, "9940")
        line = PurchaseOrderLine.objects.get(pk=line.pk)
        self.assertEqual((line.quantity_open(), line.bill_limit()), (D("60"), D("10000")))
        self.bill(line, "10000")
        self.assertEqual(PurchaseOrderLine.objects.get(pk=line.pk).quantity_billed(), D("10000"))

    def test_billed_whole_before_the_goods_came_the_bill_stands_and_asks_for_the_debit_note(self):
        """
        Ordered policy, billed 10,000 before anything came (limit 10,000 then); 9,960 then meets the line. The bill
        is posted and stands; the 40 billed and not held (40 x 95 = 3,800.00) is the debit note billed_not_held asks.
        """
        from .models import billed_not_held

        line = self.order()
        self.bill(line, "10000")
        self.received(line, "9960")
        line = PurchaseOrderLine.objects.get(pk=line.pk)
        self.assertEqual((line.bill_limit(), line.quantity_unbilled(), line.quantity_open()),
                         (D("9960"), D("-40"), D("0")))
        [row] = billed_not_held(vendor=self.vendor)
        self.assertEqual((row["quantity"], row["value"]), (D("40"), D("3800.00")))


class ToleranceWeighedByThePolicyTests(ToleranceCase, TestCase):
    """
    Review of w2-pur, finding 1 (calc_w2-pur/review_scenarios.py, F1). Policy: orders up to 960,000. A line of
    10,000 kg x 95 = 950,000 at the item's 0.5% may come to 10,050 x 95 = 954,750: confirmed without approval. The
    policy weighs the most a line may be received and billed for, so a tolerance raised on a confirmed order is
    weighed as a quantity raised is: 50% may come to 15,000 x 95 = 1,425,000 (refused), 1.1% to 960,450 (refused),
    1% to 959,500 (kept). A draft typed at 90% may come to 19,000 x 95 = 1,805,000 and is confirmed only once approved.
    """

    def setUp(self):
        super().setUp()
        from .models import PurchaseApprovalPolicy

        PurchaseApprovalPolicy.objects.create(code="P", name="Policy", max_order_value=D("960000"))
        self.clerk = self.as_("Purchasing Clerk")

    def patch(self, line, **body):
        return self.clerk.patch(f"/api/purchasing/purchase-order-lines/{line.pk}/", body, format="json")

    def test_a_confirmed_orders_tolerance_is_raised_only_within_the_policy(self):
        line = self.order()
        self.assertEqual((line.order.status, line.receiving_tolerance_percent), ("confirmed", D("0.50")))
        more = self.patch(line, quantity="15000")
        self.assertEqual(more.status_code, 400, more.content)
        wider = self.patch(line, receiving_tolerance_percent="50")
        self.assertEqual(wider.status_code, 400, wider.content)
        self.assertIn("The order may come to 1425000.00 with its receiving tolerance, above the 960000.00 limit.",
                      str(wider.content))
        self.assertEqual(self.patch(line, receiving_tolerance_percent="1.1").status_code, 400)
        line = PurchaseOrderLine.objects.get(pk=line.pk)
        self.assertEqual((line.receiving_tolerance_percent, line.most_receivable()), (D("0.50"), D("10050.0000")))
        kept = self.patch(line, receiving_tolerance_percent="1")
        self.assertEqual(kept.status_code, 200, kept.content)
        self.assertEqual(kept.json()["most_receivable"], "10100.0000")

    def test_a_draft_typed_wide_is_confirmed_only_once_approved(self):
        from .models import PurchaseOrder

        order = self.clerk.post("/api/purchasing/purchase-orders/", {
            "vendor": self.vendor.pk, "order_date": str(DAY), "bill_policy": "ordered"}, format="json").json()
        line = self.clerk.post("/api/purchasing/purchase-order-lines/", {
            "order": order["id"], "item": self.polymer.pk, "uom": self.kg.pk, "quantity": "10000",
            "unit_price": "95", "receiving_tolerance_percent": "90"}, format="json")
        self.assertEqual((line.status_code, line.json()["most_receivable"]), (201, "19000.0000"))
        confirm = f"/api/purchasing/purchase-orders/{order['id']}/confirm/"
        refused = self.clerk.post(confirm, {}, format="json")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("1805000.00", str(refused.content))
        self.assertEqual(PurchaseOrder.objects.get(pk=order["id"]).status, "draft")
        # Typed back to the item's half per cent, it may come to 954,750: confirmed without approval.
        self.assertEqual(self.clerk.patch(f"/api/purchasing/purchase-order-lines/{line.json()['id']}/",
                                          {"receiving_tolerance_percent": "0.5"}, format="json").status_code, 200)
        self.assertEqual(self.clerk.post(confirm, {}, format="json").status_code, 200)

    def test_the_approval_covers_what_it_was_shown(self):
        """Approved at 90% (1,805,000), the confirmed order keeps it; raised to 95% (1,852,500) it goes past it."""
        from .models import PurchaseOrder

        order = PurchaseOrder.objects.create(vendor=self.vendor, order_date=DAY)
        line = PurchaseOrderLine.objects.create(order=order, item=self.polymer, uom=self.kg, quantity=D("10000"),
                                                unit_price=D("95"), receiving_tolerance_percent=D("90"))
        self.assertIn("The order may come to 1805000.00 with its receiving tolerance, above the 960000.00 limit.",
                      order.approval_reasons())
        order.approve(by=User.objects.create_superuser("boss"))
        order.confirm()
        self.assertEqual(self.patch(line, receiving_tolerance_percent="80").status_code, 200)
        self.assertEqual(self.patch(line, receiving_tolerance_percent="95").status_code, 400)


class VendorChangedOnADraftTests(ToleranceCase, TestCase):
    """
    O826 (probe VendorChangedOnADraft): the vendor agreed 2% for the polymer, the item's own row is 0.50%. A draft to
    them takes 2%: 10,000 kg receivable to 10,200. Moved to another vendor with no row of its own, the line takes the
    item's 0.50%: receivable to 10,050. A tolerance typed on the line (3%) is not the old vendor's term and stays.
    """

    def setUp(self):
        super().setUp()
        self.other = Party.objects.create(code="OTH", name="Other Supplier")
        PartyRoleAssignment.objects.create(party=self.other, role=PartyRole.VENDOR)
        ReceivingTolerance.objects.create(item=self.polymer, vendor=self.vendor, percent=D("2"))
        self.draft_order = PurchaseOrder.objects.create(vendor=self.vendor, order_date=DAY,
                                                        bill_policy=BillPolicy.ORDERED)

    def line(self, **typed):
        return PurchaseOrderLine.objects.create(order=self.draft_order, item=self.polymer, uom=self.kg,
                                                quantity=D("10000"), unit_price=D("95"), **typed)

    def test_the_new_vendors_tolerance_replaces_the_old_vendors(self):
        line = self.line()
        self.assertEqual((line.receiving_tolerance_percent, line.most_receivable()), (D("2"), D("10200")))
        self.draft_order.vendor = self.other
        self.draft_order.save()
        line = PurchaseOrderLine.objects.get(pk=line.pk)
        self.assertEqual((line.receiving_tolerance_percent, line.most_receivable()), (D("0.50"), D("10050")))
        # and back: the first vendor's 2% again
        self.draft_order.vendor = self.vendor
        self.draft_order.save()
        self.assertEqual(PurchaseOrderLine.objects.get(pk=line.pk).receiving_tolerance_percent, D("2"))

    def test_a_tolerance_typed_on_the_line_stays(self):
        line = self.line(receiving_tolerance_percent=D("3"))
        self.draft_order.vendor = self.other
        self.draft_order.save()
        self.assertEqual(PurchaseOrderLine.objects.get(pk=line.pk).receiving_tolerance_percent, D("3"))

    def test_over_the_api_as_the_purchasing_clerk(self):
        line = self.line()
        manager = self.as_("Purchasing Clerk")
        reply = manager.patch(f"/api/purchasing/purchase-orders/{self.draft_order.pk}/", {"vendor": self.other.pk},
                              format="json")
        self.assertEqual(reply.status_code, 200, reply.content)
        read = manager.get(f"/api/purchasing/purchase-order-lines/{line.pk}/").json()
        self.assertEqual((read["receiving_tolerance_percent"], read["most_receivable"]), ("0.50", "10050.0000"))


class OneOfTheTruckOnACancelledOrderTests(ToleranceCase, TestCase):
    """
    O827 (probe OneOfTheTruckOnACancelledOrder): one truck, two drafts, A (order 1, 6,000 invoiced) and B (order 2,
    4,000 invoiced). Once A posts (5,964 kept), order 2's cancel is refused while B waits on the truck: cancelled,
    B could neither post, leave the truck nor be deleted. The way out is the one the truck's rule names: B posts as
    it stands (3,976 received), is returned, and order 2 is then cancelled. Before anything on the truck posts, B
    is deleted first instead.
    """

    def setUp(self):
        super().setUp()
        self.weighed = self.weighing()
        self.first, self.second = self.order("6000"), self.order("4000")
        self.a = self.draft(self.first, "5964", self.weighed, "6000")
        self.b = self.draft(self.second, "3976", self.weighed, "4000")

    def test_once_the_other_posted_the_cancel_is_refused_until_b_is_posted_and_returned(self):
        self.a.post()
        order2 = PurchaseOrder.objects.get(pk=self.second.order_id)
        self.assertIn(f"whose net was split counting it when {self.a.number} posted: post it as it stands",
                      order2.refused_cancelling())
        with self.assertRaisesMessage(ValidationError, "post it as it stands and return what did not come"):
            order2.cancel()
        self.assertEqual(PurchaseOrder.objects.get(pk=order2.pk).status, "confirmed")
        clerk = self.as_("Purchasing Clerk")
        reply = clerk.post(f"/api/purchasing/purchase-orders/{order2.pk}/cancel/", {}, format="json")
        self.assertEqual(reply.status_code, 400, reply.content)
        self.assertIn("post it as it stands", str(reply.json()))
        # the way out
        GoodsReceipt.objects.get(pk=self.b.pk).post()
        self.assertEqual(self.second.quantity_received(), D("3976"))
        GoodsReceipt.objects.get(pk=self.b.pk).create_return()
        self.assertEqual(self.second.quantity_received(), D("0"))
        PurchaseOrder.objects.get(pk=order2.pk).cancel()
        self.assertEqual(PurchaseOrder.objects.get(pk=order2.pk).status, "cancelled")
        self.assertEqual(GoodsReceipt.objects.get(pk=self.a.pk).weighed_net_kg, D("5964"))

    def test_before_anything_posted_b_is_deleted_first(self):
        order2 = PurchaseOrder.objects.get(pk=self.second.order_id)
        with self.assertRaisesMessage(ValidationError, f"shares {self.weighed.number} with"):
            order2.cancel()
        GoodsReceipt.objects.get(pk=self.b.pk).delete()
        PurchaseOrder.objects.get(pk=order2.pk).cancel()
        self.assertEqual(PurchaseOrder.objects.get(pk=order2.pk).status, "cancelled")
        self.assertEqual(GoodsReceipt.objects.get(pk=self.a.pk).share_of_the_weighing(), D("9940"))
