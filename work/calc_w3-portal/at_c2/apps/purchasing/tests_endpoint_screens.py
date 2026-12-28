"""
What the screens for purchasing endpoints that had none read, and who may read or do it (w2-pur part 2): payables read
with the bills' permission, the match report and the suggested vendors naming each line, consignment rows carrying the
ids a draw names, and the draw itself taking the company's payables account as every bill does.
"""

import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.models import Company
from apps.inventory.models import MovementType, StockMovement, Warehouse

from .models import Bill, GoodsReceipt, GoodsReceiptLine, PurchaseRequisition, PurchaseRequisitionLine, VendorPrice
from .tests_lifecycle import PurchasingLifecycleTestCase

REPORTS = "/api/purchasing/purchasing-reports/"


class ScreensTestCase(PurchasingLifecycleTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        Company.objects.update(default_payable_account=self.payable)

    def client_as(self, role):
        user = get_user_model().objects.create_user(role.replace(" ", "_").lower())
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client


class PayablesAreReadAsBillsAreTests(ScreensTestCase):
    def test_the_warehouse_reads_orders_and_not_what_is_owed(self):
        store, clerk = self.client_as("Warehouse Staff"), self.client_as("Purchasing Clerk")
        for path in (f"{REPORTS}payment-run/?due_by=2026-03-15", f"{REPORTS}vendor-balance/?vendor={self.vendor.pk}",
                     f"{REPORTS}billed-not-held/"):
            self.assertEqual(store.get(path).status_code, 403, path)
            self.assertEqual(clerk.get(path).status_code, 200, path)
        self.assertEqual(store.get(f"{REPORTS}reorder/").status_code, 200)


class LinesNamedTests(ScreensTestCase):
    def test_the_match_report_names_each_line(self):
        order = self.make_order("10", "5")
        receipt = GoodsReceipt.objects.create(purchase_order=order, receipt_date=datetime.date(2026, 1, 5))
        GoodsReceiptLine.objects.create(receipt=receipt, order_line=order.lines.get(), warehouse=self.warehouse,
                                        quantity_received=Decimal("10"))
        receipt.post()
        bill = order.create_bill(self.payable, bill_date=datetime.date(2026, 1, 6))
        (row,) = self.client_as("AP Manager").get(f"/api/purchasing/bills/{bill.pk}/match_report/").json()
        self.assertEqual((row["label"], row["quantity_ordered"], row["quantity_received"], row["quantity_billed"]),
                         (bill.lines.get().description or "WDG-1 - Widget", "10.0000", "10.0000", "10.0000"))

    def test_the_suggested_vendors_name_each_item(self):
        from apps.core.models import Party, PartyRole, PartyRoleAssignment

        asker = Party.objects.create(code="E-1", name="Dana")
        PartyRoleAssignment.objects.create(party=asker, role=PartyRole.EMPLOYEE)
        VendorPrice.objects.create(vendor=self.vendor, item=self.item, currency=self.usd, unit_price=Decimal("4"),
                                   is_preferred=True)
        requisition = PurchaseRequisition.objects.create(requested_by=asker, request_date=timezone.localdate())
        PurchaseRequisitionLine.objects.create(requisition=requisition, item=self.item, uom=self.uom,
                                               quantity=Decimal("3"))
        clerk = self.client_as("Purchasing Clerk")
        path = f"/api/purchasing/requisitions/{requisition.pk}/suggested_vendors/"
        # A draft names who and what is left, and cannot be ordered yet.
        self.assertEqual([(row["item_label"], row["vendor_name"], row["left"], row["orderable"])
                          for row in clerk.get(path).json()],
                         [(str(self.item), "Supplier", "3.0000", False)])
        requisition.submit()
        requisition.approve(by=get_user_model().objects.create_user("decider"))
        self.assertEqual([row["orderable"] for row in clerk.get(path).json()], [True])
        requisition.create_order(self.vendor)
        self.assertEqual([(row["left"], row["orderable"]) for row in clerk.get(path).json()], [("0.0000", False)])


class DrawConsignmentTests(ScreensTestCase):
    """500 on the vendor's bay; 200 drawn at the agreed 4 each: a bill of 800.00 on the company's payables account."""

    def setUp(self):
        super().setUp()
        self.bay = Warehouse.objects.create(code="CONS", name="Vendor's bay", consignment_vendor=self.vendor)
        StockMovement.objects.create(item=self.item, warehouse=self.bay, movement_type=MovementType.RECEIPT,
                                     uom=self.uom, quantity=Decimal("500"), unit_cost=Decimal("0"), value=Decimal("0"),
                                     occurred_at=timezone.now())
        VendorPrice.objects.create(vendor=self.vendor, item=self.item, currency=self.usd, unit_price=Decimal("4"),
                                   is_preferred=True)
        self.ap = self.client_as("AP Manager")

    def test_the_rows_carry_what_a_draw_names_and_the_draw_takes_the_companys_payables(self):
        (row,) = self.ap.get(f"{REPORTS}consignment/").json()
        self.assertEqual((row["item_id"], row["warehouse_id"], row["vendor_id"], row["quantity"]),
                         (self.item.pk, self.bay.pk, self.vendor.pk, "500.0000"))
        made = self.ap.post(f"{REPORTS}draw-consignment/", {
            "item": row["item_id"], "from_warehouse": row["warehouse_id"], "to_warehouse": self.warehouse.pk,
            "quantity": "200"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        bill = Bill.objects.get(pk=made.json()["bill_id"])
        self.assertEqual((bill.number, bill.posted, bill.payable_account, bill.total()),
                         (made.json()["bill"], True, self.payable, Decimal("800.00")))
        self.assertEqual(bill.purchase_order_id, made.json()["order_id"])
        self.assertEqual((Decimal(self.item.on_hand_at(self.bay)), Decimal(self.item.on_hand_at(self.warehouse))),
                         (Decimal("300"), Decimal("200")))

    def test_refused_in_words_beside_what_is_missing_or_wrong(self):
        missing = self.ap.post(f"{REPORTS}draw-consignment/", {"item": self.item.pk, "from_warehouse": self.bay.pk,
                                                               "quantity": "200"}, format="json")
        self.assertEqual((missing.status_code, list(missing.json())), (400, ["to_warehouse"]))
        nonsense = self.ap.post(f"{REPORTS}draw-consignment/", {
            "item": self.item.pk, "from_warehouse": self.bay.pk, "to_warehouse": self.warehouse.pk,
            "quantity": "lots"}, format="json")
        self.assertEqual((nonsense.status_code, list(nonsense.json())), (400, ["quantity"]))
        too_much = self.ap.post(f"{REPORTS}draw-consignment/", {
            "item": self.item.pk, "from_warehouse": self.bay.pk, "to_warehouse": self.warehouse.pk,
            "quantity": "501"}, format="json")
        self.assertEqual(too_much.status_code, 400)
        self.assertIn("on consignment", str(too_much.json()))
        self.assertFalse(Bill.objects.exists())

    def test_the_clerk_reads_it_and_cannot_draw(self):
        clerk = self.client_as("Purchasing Clerk")
        self.assertEqual(clerk.get(f"{REPORTS}consignment/").status_code, 200)
        self.assertEqual(clerk.post(f"{REPORTS}draw-consignment/", {
            "item": self.item.pk, "from_warehouse": self.bay.pk, "to_warehouse": self.warehouse.pk,
            "quantity": "1"}, format="json").status_code, 403)
