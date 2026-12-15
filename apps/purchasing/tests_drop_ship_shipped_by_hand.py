"""
A delivery typed in by hand for goods a vendor is bringing on a drop-ship (O643).

create_delivery drafted only what the vendor was not bringing ("coming
from the vendor on a drop-ship"), and posting asked nothing of it: a
delivery typed in shipped the lot from the shelf, and the vendor's receipt
could then never post, the goods sent twice. Posting now asks what is
still awaited, under the order's lock, as a drop-ship line takes it.

The numbers are worked apart from the code in calc_g76/calc_o643_o646.py.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.inventory.models import MovementType, StockMovement
from apps.sales.models import Delivery, DeliveryLine

from .models import PurchaseOrder
from .tests_drop_ship import DropShipTestCase


class TheShelfDoesNotShipWhatTheVendorIsBringingTests(DropShipTestCase):
    def setUp(self):
        super().setUp()
        StockMovement.objects.create(
            item=self.item, warehouse=self.warehouse, movement_type=MovementType.RECEIPT,
            uom=self.uom, quantity=Decimal("10"), unit_cost=Decimal("5"),
            occurred_at=datetime.datetime(2026, 1, 1, 9, tzinfo=datetime.timezone.utc))

    def by_hand(self, sale, quantity):
        delivery = Delivery.objects.create(sales_order=sale, delivery_date=datetime.date(2026, 1, 8))
        DeliveryLine.objects.create(delivery=delivery, order_line=self.sales_line, warehouse=self.warehouse,
                                    quantity_shipped=Decimal(quantity))
        return delivery

    def figures(self):
        return self.sales_line.quantity_shipped(), self.item.on_hand_at(self.warehouse)

    def test_what_the_vendor_brings_is_not_shipped_from_the_shelf_and_its_receipt_still_posts(self):
        sale = self.sales_order("10")
        drop = PurchaseOrder.create_for_drop_ship(sale, self.vendor)
        drop.confirm()
        with self.assertRaisesMessage(ValidationError, f"10 of {self.sales_line.label()} is coming from the vendor "
                                                       "on a drop-ship; 0 is left to ship from here and this "
                                                       "delivery ships 10."):
            self.by_hand(sale, "10").post()
        self.assertEqual(self.figures(), (Decimal("0"), Decimal("10")))
        self.receive(drop, "10")
        self.assertEqual(self.figures(), (Decimal("10"), Decimal("10")))

    def test_the_shelf_ships_what_the_vendor_is_not_bringing(self):
        sale = self.sales_order("10")
        drop = PurchaseOrder.create_for_drop_ship(sale, self.vendor)
        line = drop.lines.get()
        line.quantity = Decimal("6")
        line.save()
        drop.confirm()
        with self.assertRaisesMessage(ValidationError, "6 of"):
            self.by_hand(sale, "5").post()
        self.by_hand(sale, "4").post()
        self.assertEqual(self.figures(), (Decimal("4"), Decimal("6")))
        self.receive(drop, "6")
        self.assertEqual(self.figures(), (Decimal("10"), Decimal("6")))

    def test_received_in_part_the_rest_is_still_the_vendors(self):
        sale = self.sales_order("10")
        drop = PurchaseOrder.create_for_drop_ship(sale, self.vendor)
        drop.confirm()
        self.receive(drop, "3")
        with self.assertRaisesMessage(ValidationError, "7 of"):
            self.by_hand(sale, "1").post()
        self.assertEqual(self.figures(), (Decimal("3"), Decimal("10")))

    def test_refused_over_the_api_as_warehouse_staff(self):
        sale = self.sales_order("10")
        PurchaseOrder.create_for_drop_ship(sale, self.vendor).confirm()
        delivery = self.by_hand(sale, "10")
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("warehouse_staff")
        user.groups.add(Group.objects.get(name="Warehouse Staff"))
        client = APIClient()
        client.force_authenticate(user)
        posted = client.post(f"/api/sales/deliveries/{delivery.pk}/post_delivery/", {}, format="json")
        self.assertEqual(posted.status_code, 400, posted.content)
        self.assertIn("is coming from the vendor on a drop-ship", posted.content.decode())
        delivery.refresh_from_db()
        self.assertEqual((delivery.posted, *self.figures()), (False, Decimal("0"), Decimal("10")))
