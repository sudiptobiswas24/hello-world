"""
Sample orders (samples.py; calc_w2-sal/part2_scenarios.py, SAMPLES AND ARTWORK).

50 of the widget at a cost of 4.00 each, the fixture's stock: 200.00 at cost. Free, never invoiced; billed at
12.00, 600.00 of revenue. Either way the 200.00 is moved from cost of sales to samples as the goods ship; 10 back
take 40.00 back from samples.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.accounting.models import Account, AccountType
from apps.inventory.models import StockMovement

from .models import Delivery, DeliveryLine, SalesOrder, SalesOrderLine, SalesSettings
from .samples import SampleKind
from .tests_base import SalesTestCase, carries_every_customer
from .tests_tenders import person

MARCH = datetime.date(2026, 3, 1)
SHIPPED = datetime.date(2026, 3, 3)


class SampleTestCase(SalesTestCase):
    def setUp(self):
        super().setUp()
        self.samples = Account.objects.create(code="5700", name="Samples", account_type=AccountType.EXPENSE)
        settings = SalesSettings.get()
        settings.samples_account = self.samples
        settings.save()

    def sample_order(self, kind, price="0", quantity="50"):
        order = SalesOrder.objects.create(customer=self.customer, order_date=MARCH, currency=self.usd, sample=kind)
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal(quantity),
                                      unit_price=Decimal(price), revenue_account=self.revenue)
        order.confirm()
        return order


class SampleRefusalTests(SampleTestCase):
    def test_no_samples_account_refuses_the_delivery_and_moves_nothing(self):
        settings = SalesSettings.get()
        settings.samples_account = None
        settings.save()
        order = self.sample_order(SampleKind.FREE)
        moved = StockMovement.objects.count()
        delivery = Delivery.objects.create(sales_order=order, delivery_date=SHIPPED)
        DeliveryLine.objects.create(delivery=delivery, order_line=order.lines.get(), warehouse=self.warehouse,
                                    quantity_shipped=Decimal("50"))
        with self.assertRaisesMessage(ValidationError, "Samples"):
            delivery.post()
        delivery.refresh_from_db()
        self.assertFalse(delivery.posted)
        self.assertEqual(StockMovement.objects.count(), moved)

    def test_a_free_sample_is_never_invoiced(self):
        order = self.sample_order(SampleKind.FREE)
        self.ship(order, "50")
        with self.assertRaisesMessage(ValidationError, "is a free sample: it is not invoiced"):
            order.create_invoice(self.ar, invoice_date=SHIPPED)
        self.assertEqual(order.lines.get().quantity_uninvoiced(), Decimal("0"))

    def test_a_draft_invoice_is_not_posted_once_its_order_is_made_a_free_sample(self):
        order = self.make_order(quantity="50", price="12")
        invoice = order.create_invoice(self.ar, invoice_date=MARCH)
        order.sample = SampleKind.FREE
        order.save()
        with self.assertRaisesMessage(ValidationError, "is a free sample: it is not invoiced"):
            invoice.post()

    def test_the_kind_stands_once_anything_has_shipped(self):
        order = self.sample_order(SampleKind.BILLED, price="12")
        order.sample = SampleKind.FREE
        order.save()  # nothing has gone yet: still its to say
        self.ship(order, "10")
        order.refresh_from_db()
        order.sample = ""
        with self.assertRaisesMessage(ValidationError, "whether it is a sample, and which kind, stands now"):
            order.save()


class SampleCostTests(SampleTestCase):
    def test_a_free_sample_ships_at_cost_to_samples(self):
        order = self.sample_order(SampleKind.FREE)
        inventory = self.balance(self.inventory)
        delivery = self.ship(order, "50")
        self.assertEqual(self.balance(self.inventory), inventory - Decimal("200.00"))
        self.assertEqual(self.balance(self.cogs), Decimal("0.00"))
        self.assertEqual(self.balance(self.samples), Decimal("200.00"))
        delivery.refresh_from_db()
        self.assertEqual(delivery.samples_entry.lines.get(account=self.samples).debit, Decimal("200.00"))

    def test_ten_back_take_their_cost_back_from_samples(self):
        order = self.sample_order(SampleKind.FREE)
        delivery = self.ship(order, "50")
        returned = delivery.create_return(quantities={delivery.lines.get(): Decimal("10")})
        self.assertEqual(self.balance(self.samples), Decimal("160.00"))
        self.assertEqual(self.balance(self.cogs), Decimal("0.00"))
        self.assertEqual(returned.samples_entry.lines.get(account=self.samples).credit, Decimal("40.00"))

    def test_a_billed_sample_is_invoiced_and_its_cost_still_goes_to_samples(self):
        order = self.sample_order(SampleKind.BILLED, price="12")
        self.ship(order, "50")
        self.bill(order, on=SHIPPED)
        self.assertEqual(self.balance(self.revenue), Decimal("-600.00"))
        self.assertEqual(self.balance(self.samples), Decimal("200.00"))
        self.assertEqual(self.balance(self.cogs), Decimal("0.00"))

    def test_an_order_that_is_no_sample_books_nothing_to_samples(self):
        order = self.make_order(quantity="50", price="12")
        delivery = self.ship(order, "50")
        self.assertIsNone(delivery.samples_entry)
        self.assertEqual(self.balance(self.cogs), Decimal("200.00"))
        self.assertEqual(self.balance(self.samples), Decimal("0"))


class SamplesOverTheApiTests(SampleTestCase):
    def test_a_rep_orders_a_free_sample(self):
        call_command("setup_roles", verbosity=0)
        rita = person("Sales Rep", "rita")
        carries_every_customer(rita)
        rep = APIClient()
        rep.force_authenticate(rita)
        made = rep.post("/api/sales/sales-orders/", {"customer": self.customer.pk, "order_date": "2026-03-01",
                                               "currency": self.usd.pk, "sample": "free"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(SalesOrder.objects.get(pk=made.json()["id"]).sample, SampleKind.FREE)
        refused = rep.patch(f"/api/sales/sales-orders/{made.json()['id']}/", {"sample": "given away"}, format="json")
        self.assertEqual(refused.status_code, 400)


class TheChallanSaysTheGoodsGoFreeTests(SampleTestCase):
    """
    O849: a free sample leaves on the delivery challan alone, and the challan says so: free of cost, no
    consideration, no tax invoice, moved under rule 55(1)(c). A billed sample's challan and an ordinary one say
    nothing of it, nor does the challan of free goods coming back.
    """

    def printed(self, delivery):
        from apps.core.documents import printed_text

        from .documents import render_delivery_pdf

        with printed_text() as seen:
            self.assertTrue(render_delivery_pdf(delivery).startswith(b"%PDF-"))
        return "\n".join(seen)

    def test_a_free_samples_challan_says_the_goods_go_free(self):
        delivery = self.ship(self.sample_order(SampleKind.FREE), "50")
        text = self.printed(delivery)
        self.assertIn("Free sample: no consideration", text)
        self.assertIn("Goods sent free of cost as samples, not for sale", text)
        self.assertIn("rule 55(1)(c) of the CGST Rules, 2017", text)
        back = delivery.create_return(quantities={delivery.lines.get(): Decimal("10")})
        self.assertNotIn("free of cost", self.printed(back))
        billed = self.ship(self.sample_order(SampleKind.BILLED, price="12"), "50")
        self.assertNotIn("free of cost", self.printed(billed))
