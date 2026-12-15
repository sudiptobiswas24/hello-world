"""
The buyer's own references on what we send them (g104).

A large buyer's accounts office matches a tax invoice to its purchase order
before it pays: by their PO number and date, their line and material code,
and the code they know us by. Missing, the invoice waits in their query
queue. Each is kept on the invoice as issued, so a reprint after the order
or the customer is edited says what the original said.
"""

import datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.gst.tests_tax_invoice import printed_text

from .documents import render_delivery_pdf, render_invoice_pdf, render_order_pdf, tax_invoice
from .models import CustomerProfile, Delivery, DeliveryLine, InvoicePolicy, SalesOrder, SalesOrderLine, Invoice
from .tests_base import SalesTestCase


def text(render, *args):
    return " ".join(" ".join(printed_text(render, *args)).split())


class BuyerReferencesTestCase(SalesTestCase):
    def setUp(self):
        super().setUp()
        self.profile = CustomerProfile.objects.create(party=self.customer, our_vendor_code="V-20417")

    def make_order(self, reference="PO-881", po_date=datetime.date(2026, 2, 27), line="10", material="MAT-5501"):
        order = SalesOrder.objects.create(
            customer=self.customer, order_date=datetime.date(2026, 3, 1), currency=self.usd,
            invoice_policy=InvoicePolicy.DELIVERED, reference=reference, customer_po_date=po_date,
        )
        SalesOrderLine.objects.create(
            order=order, item=self.item, uom=self.uom, quantity=Decimal("10"), unit_price=Decimal("100"),
            revenue_account=self.revenue, customer_line=line, customer_material=material,
        )
        order.confirm()
        return order

    def billed(self, **kwargs):
        order = self.make_order(**kwargs)
        self.ship(order, "10")
        return self.bill(order, on=datetime.date(2026, 3, 3))


class TheInvoiceCarriesThem(BuyerReferencesTestCase):
    def test_the_invoice_names_their_po_dated_our_code_and_each_line_as_theirs(self):
        invoice = self.billed()
        printed = tax_invoice(invoice)
        self.assertEqual(printed["buyer"], {"order": "PO-881 of 27 Feb 2026", "reference": "PO-881",
                                            "vendor_code": "V-20417"})
        self.assertEqual(printed["lines"][0]["theirs"], ["Your line 10", "material MAT-5501"])
        page = text(render_invoice_pdf, invoice)
        for said in ("Your order PO-881 of 27 Feb 2026", "Our vendor code V-20417", "Your line 10, material MAT-5501"):
            self.assertIn(said, page)
        # The invoice's reference took the same PO number: it is printed once, with its date.
        self.assertEqual(page.count("PO-881"), 1, page)

    def test_a_reprint_says_what_was_issued_after_the_order_and_the_customer_are_edited(self):
        invoice = self.billed()
        before = tax_invoice(invoice)
        SalesOrder.objects.filter(pk=invoice.sales_order_id).update(reference="PO-999",
                                                                     customer_po_date=datetime.date(2026, 3, 2))
        SalesOrderLine.objects.filter(order_id=invoice.sales_order_id).update(customer_line="20",
                                                                             customer_material="MAT-0000")
        CustomerProfile.objects.filter(pk=self.profile.pk).update(our_vendor_code="V-NEW")
        invoice = Invoice.objects.get(pk=invoice.pk)
        after = tax_invoice(invoice)
        self.assertEqual(after["buyer"], before["buyer"])
        self.assertEqual(after["lines"][0]["theirs"], before["lines"][0]["theirs"])
        page = text(render_invoice_pdf, invoice)
        self.assertIn("PO-881 of 27 Feb 2026", page)
        for new in ("PO-999", "MAT-0000", "V-NEW"):
            self.assertNotIn(new, page)

    def test_a_po_without_a_date_is_named_alone(self):
        invoice = self.billed(po_date=None)
        self.assertEqual(tax_invoice(invoice)["buyer"]["order"], "PO-881")
        self.assertEqual(text(render_invoice_pdf, invoice).count("PO-881"), 1)

    def test_nothing_given_prints_nothing_and_leaves_the_line_as_it_was(self):
        CustomerProfile.objects.filter(pk=self.profile.pk).update(our_vendor_code="")
        invoice = self.billed(reference="", po_date=None, line="", material="")
        printed = tax_invoice(invoice)
        self.assertEqual(printed["buyer"], {})
        self.assertEqual(printed["lines"][0]["theirs"], [])
        page = text(render_invoice_pdf, invoice)
        for absent in ("Your order", "Our vendor code", "Your line", "material"):
            self.assertNotIn(absent, page)

    def test_a_customer_without_a_sales_profile_has_no_code(self):
        self.profile.delete()
        invoice = self.billed()
        self.assertEqual(tax_invoice(invoice)["buyer"], {"order": "PO-881 of 27 Feb 2026", "reference": "PO-881"})

    def test_an_invoice_issued_before_they_were_kept_prints_none(self):
        invoice = self.billed()
        issued = dict(invoice.issued_as)
        issued.pop("buyer")
        issued["lines"] = {key: {k: v for k, v in kept.items() if k != "theirs"}
                           for key, kept in issued["lines"].items()}
        Invoice.objects.filter(pk=invoice.pk).update(issued_as=issued)
        invoice = Invoice.objects.get(pk=invoice.pk)
        printed = tax_invoice(invoice)
        self.assertEqual(printed["buyer"], {})
        self.assertEqual(printed["lines"][0]["theirs"], [])
        # It prints its reference, as it always did, and none of what it never carried.
        page = text(render_invoice_pdf, invoice)
        self.assertIn("Reference PO-881", page)
        for absent in ("Your order", "Our vendor code", "Your line"):
            self.assertNotIn(absent, page)


class TheOtherPapersCarryThem(BuyerReferencesTestCase):
    def test_the_challan_names_their_po_and_each_line_as_theirs(self):
        order = self.make_order()
        delivery = self.ship(order, "10")
        page = text(render_delivery_pdf, delivery)
        self.assertIn("Your order PO-881 of 27 Feb 2026", page)
        self.assertIn("Your line 10, material MAT-5501", page)
        self.assertEqual(page.count("PO-881"), 1, page)

    def test_a_challan_line_without_their_words_is_its_name_alone(self):
        order = self.make_order(line="", material="")
        delivery = Delivery.objects.create(sales_order=order, delivery_date=datetime.date(2026, 3, 3))
        DeliveryLine.objects.create(delivery=delivery, order_line=order.lines.get(), warehouse=self.warehouse,
                                    quantity_shipped=Decimal("10"))
        page = text(render_delivery_pdf, delivery)
        self.assertNotIn("Your line", page)
        self.assertNotIn("material", page)

    def test_the_acknowledgement_names_their_po_dated(self):
        self.assertIn("Your order PO-881 of 27 Feb 2026", text(render_order_pdf, self.make_order()))


class SetOverTheApi(BuyerReferencesTestCase):
    def setUp(self):
        super().setUp()
        self.client = APIClient()
        self.client.force_authenticate(get_user_model().objects.create_superuser("boss", "b@example.com", "pw"))

    def test_the_po_date_line_and_material_and_our_code_are_settable(self):
        made = self.client.post("/api/sales/sales-orders/", {
            "customer": self.customer.pk, "order_date": "2026-03-01", "currency": self.usd.pk,
            "reference": "PO-5", "customer_po_date": "2026-02-20",
        }, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.data["customer_po_date"], "2026-02-20")
        line = self.client.post("/api/sales/sales-order-lines/", {
            "order": made.data["id"], "item": self.item.pk, "uom": self.uom.pk, "quantity": "2", "unit_price": "5",
            "customer_line": "30", "customer_material": "MAT-77",
        }, format="json")
        self.assertEqual(line.status_code, 201, line.content)
        self.assertEqual((line.data["customer_line"], line.data["customer_material"]), ("30", "MAT-77"))
        cleared = self.client.patch(f"/api/sales/sales-orders/{made.data['id']}/", {"customer_po_date": None},
                                    format="json")
        self.assertEqual(cleared.status_code, 200, cleared.content)
        self.assertIsNone(cleared.data["customer_po_date"])
        code = self.client.patch(f"/api/sales/customer-profiles/{self.profile.pk}/", {"our_vendor_code": "V-9"},
                                 format="json")
        self.assertEqual(code.status_code, 200, code.content)
        self.profile.refresh_from_db()
        self.assertEqual(self.profile.our_vendor_code, "V-9")
