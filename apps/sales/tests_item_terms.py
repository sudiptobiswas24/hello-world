"""
L22: how an item bills and ships, per item (calc_w2-sal/l22.py).

Acme's order bills what was ordered (its own policy). Sacks bill what was delivered and printing plates have no
terms: 1,000 sacks at 10.00 and one set of plates at 5,000.00; 400 sacks ship, and the first invoice is 4,000.00
of sacks and 5,000.00 of plates, 9,000.00. A second invoice before more ships has nothing to bill and says the
sacks bill on delivery; the other 600 ship and bill 6,000.00. A printed job ships complete: 400 of 1,000 is
refused, 985 of 1,000 at 2% under is met (least accepted 980.00), and 970 is refused.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.inventory.models import Item, MovementType, StockMovement
from django.utils import timezone

from .models import (
    CustomerProfile, Delivery, DeliveryLine, InvoiceLine, InvoicePolicy, ItemSalesTerms, SalesOrder, SalesOrderLine,
    ShippingPolicy,
)
from .tests_base import SalesTestCase, carries_every_customer


class ItemTermsTestCase(SalesTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.sacks = self.item
        self.plates = Item.objects.create(sku="PLATE-1", name="Printing plates", uom=self.uom,
                                          sale_price=Decimal("5000"),
                                          track_inventory=False)
        ItemSalesTerms.objects.create(item=self.sacks, invoice_policy=InvoicePolicy.DELIVERED)
        StockMovement.objects.create(item=self.sacks, warehouse=self.warehouse, movement_type=MovementType.RECEIPT,
                                     uom=self.uom, quantity=Decimal("1500"), unit_cost=Decimal("4"),
                                     occurred_at=timezone.now())

    def client_for(self, role):
        user = User.objects.create_user(role.replace(" ", "_").lower())
        user.groups.add(Group.objects.get(name=role))
        if role == "Sales Rep":
            carries_every_customer(user)
        client = APIClient()
        client.force_authenticate(user)
        return client

    def order(self, *lines, policy=InvoicePolicy.ORDERED, confirm=True):
        order = SalesOrder.objects.create(customer=self.customer, order_date=datetime.date(2026, 3, 1),
                                          currency=self.usd, invoice_policy=policy)
        for item, quantity, price in lines:
            SalesOrderLine.objects.create(order=order, item=item, uom=self.uom, quantity=Decimal(quantity),
                                          unit_price=Decimal(price), revenue_account=self.revenue)
        if confirm:
            order.confirm()
        return order

    def deliver(self, order, *quantities, post=True):
        delivery = Delivery.objects.create(sales_order=order, delivery_date=datetime.date(2026, 3, 3))
        line = order.lines.get(item=self.sacks)
        for quantity in quantities:
            DeliveryLine.objects.create(delivery=delivery, order_line=line, warehouse=self.warehouse,
                                        quantity_shipped=Decimal(quantity))
        if post:
            delivery.post()
        return delivery


class BilledAsTheItemSaysTests(ItemTermsTestCase):
    def test_sacks_bill_what_shipped_and_plates_what_was_ordered(self):
        order = self.order((self.sacks, "1000", "10"), (self.plates, "1", "5000"))
        sacks, plates = order.lines.get(item=self.sacks), order.lines.get(item=self.plates)
        self.assertEqual((sacks.invoice_policy, plates.invoice_policy), (InvoicePolicy.DELIVERED, ""))
        self.assertEqual((sacks.billing_policy(), plates.billing_policy()), ("delivered", "ordered"))
        self.deliver(order, "400")
        first = order.create_invoice(self.ar, invoice_date=datetime.date(2026, 3, 4))
        self.assertEqual(sorted((line.item.sku, line.quantity) for line in first.lines.all()),
                         [("PLATE-1", Decimal("1")), ("WDG-1", Decimal("400"))])
        self.assertEqual(first.subtotal(), Decimal("9000.00"))
        first.post()
        with self.assertRaisesMessage(ValidationError, "WDG-1 - Widget bill on delivery, so ship the goods first."):
            order.create_invoice(self.ar)
        self.deliver(order, "600")
        second = order.create_invoice(self.ar, invoice_date=datetime.date(2026, 3, 5))
        self.assertEqual(second.subtotal(), Decimal("6000.00"))

    def test_an_invoice_typed_past_what_shipped_is_refused_as_it_posts(self):
        order = self.order((self.sacks, "1000", "10"))
        self.deliver(order, "400")
        invoice = order.create_invoice(self.ar, invoice_date=datetime.date(2026, 3, 4))
        line = invoice.lines.get()
        InvoiceLine.objects.filter(pk=line.pk).update(quantity=Decimal("500"))
        with self.assertRaisesMessage(ValidationError, "WDG-1 - Widget on SO-2026-00001 bills on delivery: 400 has "
                                                       "shipped and 0 is already invoiced, so 500 cannot"):
            invoice.post()

    def test_an_order_that_bills_on_delivery_bills_plates_up_front_when_their_terms_say_so(self):
        ItemSalesTerms.objects.create(item=self.plates, invoice_policy=InvoicePolicy.ORDERED)
        order = self.order((self.sacks, "1000", "10"), (self.plates, "2", "750"), policy=InvoicePolicy.DELIVERED)
        invoice = order.create_invoice(self.ar, invoice_date=datetime.date(2026, 3, 2))
        self.assertEqual([(line.item.sku, line.quantity) for line in invoice.lines.all()], [("PLATE-1", Decimal("2"))])
        self.assertEqual(invoice.subtotal(), Decimal("1500.00"))

    def test_the_line_says_its_own_and_the_items_terms_reach_no_line_already_written(self):
        order = self.order((self.sacks, "10", "10"), confirm=False)
        own = SalesOrderLine.objects.create(order=order, item=self.sacks, uom=self.uom, quantity=Decimal("5"),
                                            unit_price=Decimal("10"), revenue_account=self.revenue,
                                            invoice_policy=InvoicePolicy.ORDERED)
        self.assertEqual(own.invoice_policy, "ordered")
        ItemSalesTerms.objects.filter(item=self.sacks).update(invoice_policy=InvoicePolicy.ORDERED)
        self.assertEqual(order.lines.exclude(pk=own.pk).get().invoice_policy, "delivered")

    def test_what_a_line_bills_on_stands_once_it_has_billed(self):
        order = self.order((self.plates, "2", "750"))
        line = order.lines.get()
        line.invoice_policy = InvoicePolicy.DELIVERED
        line.save()  # nothing billed yet: the customer and the plant agreed it otherwise
        line.invoice_policy = InvoicePolicy.ORDERED
        line.save()
        self.bill(order, on=datetime.date(2026, 3, 2))
        line.refresh_from_db()
        line.invoice_policy = InvoicePolicy.DELIVERED
        with self.assertRaisesMessage(ValidationError, "has invoiced 2; what it bills on cannot change now"):
            line.save()


class ShippedAsTheItemSaysTests(ItemTermsTestCase):
    def setUp(self):
        super().setUp()
        ItemSalesTerms.objects.filter(item=self.sacks).update(shipping_policy=ShippingPolicy.COMPLETE)

    def test_part_of_a_ship_complete_line_is_refused_and_all_of_it_ships(self):
        order = self.order((self.sacks, "1000", "10"))
        self.assertEqual(order.lines.get().shipping_policy, "complete")
        partial = self.deliver(order, "400", post=False)
        with self.assertRaisesMessage(ValidationError, "WDG-1 - Widget ships complete: 1000 is owed and this "
                                                       "delivery ships 400"):
            partial.post()
        partial.delete()
        self.deliver(order, "500", "500")
        self.assertEqual(order.lines.get().quantity_shipped(), Decimal("1000"))

    def test_met_within_its_tolerance_is_complete(self):
        CustomerProfile.objects.update_or_create(party=self.customer, defaults={"under_delivery_percent": Decimal("2")})
        order = self.order((self.sacks, "1000", "10"))
        short = self.deliver(order, "970", post=False)
        with self.assertRaisesMessage(ValidationError, "ships complete"):
            short.post()
        short.delete()
        self.deliver(order, "985")
        self.assertEqual(order.lines.get().quantity_open(), Decimal("0"))

    def test_in_parts_after_all_and_never_complete_once_part_has_gone(self):
        order = self.order((self.sacks, "1000", "10"))
        line = order.lines.get()
        line.shipping_policy = ShippingPolicy.PARTS
        line.save()
        self.deliver(order, "400")
        line.refresh_from_db()
        line.shipping_policy = ShippingPolicy.COMPLETE
        with self.assertRaisesMessage(ValidationError, "has shipped 400; it cannot ship complete now"):
            line.save()


class TermsOverTheApiTests(ItemTermsTestCase):
    def test_kept_by_the_sales_manager_read_by_the_rep_and_set_on_a_line(self):
        manager, rep = self.client_for("Sales Manager"), self.client_for("Sales Rep")
        made = manager.post("/api/sales/item-sales-terms/", {"item": self.plates.pk, "invoice_policy": "ordered",
                                                             "shipping_policy": "complete"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual((made.json()["invoice_policy_label"], made.json()["shipping_policy_label"]),
                         ("Bill what was ordered", "Ship complete, in one delivery"))
        self.assertEqual(rep.get("/api/sales/item-sales-terms/").status_code, 200)
        self.assertEqual(rep.post("/api/sales/item-sales-terms/", {"item": self.sacks.pk}, format="json").status_code,
                         403)
        order = self.order(confirm=False)
        line = rep.post("/api/sales/sales-order-lines/", {"order": order.pk, "item": self.plates.pk, "uom": self.uom.pk,
                                                          "quantity": "2", "unit_price": "750",
                                                          "revenue_account": self.revenue.pk}, format="json")
        self.assertEqual(line.status_code, 201, line.content)
        self.assertEqual((line.json()["invoice_policy"], line.json()["shipping_policy"], line.json()["billing_policy"]),
                         ("ordered", "complete", "ordered"))
        changed = rep.patch(f"/api/sales/sales-order-lines/{line.json()['id']}/", {"shipping_policy": "parts"},
                            format="json")
        self.assertEqual((changed.status_code, changed.json()["shipping_policy"]), (200, "parts"))
