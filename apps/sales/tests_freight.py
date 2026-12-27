"""
Freight terms that change money (w2-sal, part 2; calc_w2-sal/part2_scenarios.py, FREIGHT).

Only 'paid' terms bill freight on the invoice; ex works, FOR destination and to pay bill none, each saying why.
Freight billed is part of the supply's value and bears the goods' tax, not the transporter's. Who bears the
transporter's bill follows the terms.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounting.models import Account, AccountType, ChargeType, Tax

from apps.accounting.trade_terms import FreightTerms

from .freight import borne_by_the_plant
from .models import (Delivery, DeliveryLine, Invoice, InvoiceLine, InvoicePolicy, SalesOrder, SalesOrderLine,
                     SalesSettings)
from .tests_base import SalesTestCase

MARCH = datetime.date(2026, 3, 2)


class FreightTestCase(SalesTestCase):
    def setUp(self):
        super().setUp()
        output = Account.objects.create(code="2300", name="Output tax", account_type=AccountType.LIABILITY)
        self.gst5 = Tax.objects.create(code="GST5", name="GST 5%", rate=Decimal("5"), collected_account=output,
                                       paid_account=output)
        self.gst12 = Tax.objects.create(code="GST12", name="GST 12%", rate=Decimal("12"), collected_account=output,
                                        paid_account=output)
        self.gst18 = Tax.objects.create(code="GST18", name="GST 18%", rate=Decimal("18"), collected_account=output,
                                        paid_account=output)
        self.item.sales_taxes.set([self.gst5])
        self.freight_revenue = Account.objects.create(code="4100", name="Freight recovered",
                                                      account_type=AccountType.INCOME)
        self.freight = ChargeType.objects.create(code="FRT", name="Freight", revenue_account=self.freight_revenue)
        # The transporter's service rate, which the freight billed on a sale of goods must not take.
        self.freight.taxes.set([self.gst18])
        settings = SalesSettings.get()
        settings.freight_charge = self.freight
        settings.save()

    def order(self, terms, quantity="1000", price="10", confirm=False):
        order = SalesOrder.objects.create(customer=self.customer, order_date=MARCH, currency=self.usd,
                                          freight_terms=terms)
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal(quantity),
                                      unit_price=Decimal(price), revenue_account=self.revenue)
        if confirm:
            order.confirm()
        return order

    def freight_line(self, document, amount="1200", **extra):
        model = SalesOrderLine if isinstance(document, SalesOrder) else InvoiceLine
        key = "order" if isinstance(document, SalesOrder) else "invoice"
        return model.objects.create(**{key: document}, charge=self.freight, description="Freight to Vapi",
                                    quantity=Decimal("1"), unit_price=Decimal(amount), **extra)


class TermsThatBillNoFreightTests(FreightTestCase):
    def test_a_freight_line_on_a_for_destination_order_is_refused(self):
        order = self.order(FreightTerms.FOR_DESTINATION)
        with self.assertRaisesMessage(ValidationError, "FOR destination: the freight is in the price"):
            self.freight_line(order)

    def test_ex_works_and_to_pay_refuse_it_too_each_saying_why(self):
        with self.assertRaisesMessage(ValidationError, "ex works: the customer collects the goods"):
            self.freight_line(self.order(FreightTerms.EX_WORKS))
        with self.assertRaisesMessage(ValidationError, "to pay: the customer pays the transporter"):
            self.freight_line(self.order(FreightTerms.TO_PAY))

    def test_a_freight_line_typed_on_an_invoice_of_a_for_order_is_refused(self):
        order = self.order(FreightTerms.FOR_DESTINATION, confirm=True)
        invoice = order.create_invoice(self.ar, invoice_date=MARCH)
        self.assertEqual(invoice.freight_terms, FreightTerms.FOR_DESTINATION)
        with self.assertRaisesMessage(ValidationError, "the freight is in the price"):
            self.freight_line(invoice)

    def test_a_draft_cannot_move_to_terms_that_bill_none_while_it_carries_freight(self):
        order = self.order(FreightTerms.PAID)
        self.freight_line(order)
        order.freight_terms = FreightTerms.FOR_DESTINATION
        with self.assertRaisesMessage(ValidationError, "Take the freight line off"):
            order.save()
        order.lines.filter(charge=self.freight).delete()
        order.save()  # the line off first, the terms move
        self.assertEqual(SalesOrder.objects.get(pk=order.pk).freight_terms, FreightTerms.FOR_DESTINATION)

    def test_an_invoice_of_an_order_bills_on_the_orders_terms(self):
        order = self.order(FreightTerms.FOR_DESTINATION, confirm=True)
        invoice = order.create_invoice(self.ar, invoice_date=MARCH)
        invoice.freight_terms = FreightTerms.PAID
        with self.assertRaisesMessage(ValidationError, "was agreed on FOR destination"):
            invoice.save()


class PaidTermsBillTheFreightTests(FreightTestCase):
    def test_the_freight_line_takes_the_goods_tax_and_the_invoice_comes_to_11760(self):
        order = self.order(FreightTerms.PAID)
        line = self.freight_line(order)
        self.assertEqual(list(line.taxes.all()), [self.gst5])  # the goods', not the transporter's 18%
        order.confirm()
        invoice = order.create_invoice(self.ar, invoice_date=MARCH)
        invoice.post()
        self.assertEqual((invoice.freight_terms, invoice.subtotal(), invoice.tax_total(), invoice.total()),
                         ("paid", Decimal("11200.00"), Decimal("560.00"), Decimal("11760.00")))
        self.assertEqual(self.balance(self.freight_revenue), Decimal("-1200.00"))
        self.assertEqual(self.balance(self.revenue), Decimal("-10000.00"))

    def test_a_paid_invoice_without_its_freight_is_refused(self):
        order = self.order(FreightTerms.PAID, confirm=True)
        invoice = order.create_invoice(self.ar, invoice_date=MARCH)
        with self.assertRaisesMessage(ValidationError, "is on 'paid' freight terms: the plant pays the transporter"):
            invoice.post()
        self.freight_line(invoice)  # typed on the invoice for this lorry: taxed as the goods
        invoice.post()
        self.assertEqual(invoice.total(), Decimal("11760.00"))

    def test_freight_taxed_at_the_transporters_rate_is_refused_as_it_posts(self):
        order = self.order(FreightTerms.PAID, confirm=True)
        invoice = order.create_invoice(self.ar, invoice_date=MARCH)
        self.freight_line(invoice, given_taxes=[self.gst18])
        with self.assertRaisesMessage(ValidationError, "bears their tax: GST 5%, as WDG-1 - Widget. The freight "
                                                       "line carries GST 18%."):
            invoice.post()

    def test_goods_at_two_rates_the_freight_bears_the_larger_lines(self):
        order = self.order(FreightTerms.PAID, quantity="600")
        other = SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("400"),
                                              unit_price=Decimal("10"), revenue_account=self.revenue,
                                              given_taxes=[self.gst12])
        line = self.freight_line(order)
        self.assertEqual(list(line.taxes.all()), [self.gst5])
        self.assertEqual((other.tax_total(), line.tax_total()), (Decimal("480.00"), Decimal("60.00")))

    def test_paid_terms_with_no_freight_charge_named_are_refused_saying_where(self):
        SalesSettings.objects.update(freight_charge=None)
        order = self.order(FreightTerms.PAID, confirm=True)
        invoice = order.create_invoice(self.ar, invoice_date=MARCH)
        with self.assertRaisesMessage(ValidationError, "the sales settings name no freight charge"):
            invoice.post()

    def test_a_credit_note_gives_the_freight_back_at_the_tax_it_was_billed(self):
        order = self.order(FreightTerms.PAID)
        self.freight_line(order)
        order.confirm()
        invoice = order.create_invoice(self.ar, invoice_date=MARCH)
        invoice.post()
        freight = invoice.lines.get(charge=self.freight)
        note = invoice.create_credit_note(quantities={freight: Decimal("1")}, on_date=MARCH)
        self.assertEqual((note.freight_terms, note.subtotal(), note.tax_total()),
                         ("paid", Decimal("1200.00"), Decimal("60.00")))
        self.assertEqual(self.balance(self.freight_revenue), Decimal("0.00"))

    def test_terms_never_said_bill_freight_as_before_at_the_goods_tax(self):
        order = self.order("")
        self.freight_line(order)
        order.confirm()
        invoice = order.create_invoice(self.ar, invoice_date=MARCH)
        invoice.post()
        self.assertEqual(invoice.total(), Decimal("11760.00"))


class PaidFreightBilledOnceForTheOrderTests(FreightTestCase):
    """
    Review of w2-sal (probe test_A): paid freight agreed once for the order is billed with the first lorry, and the
    second lorry's invoice bills goods alone. Asked a freight line on every invoice, it could post only by billing
    the customer the freight twice (calc_w2-sal/review_fix.py, A).
    """

    def order_billed_by_the_lorry(self):
        order = SalesOrder.objects.create(customer=self.customer, order_date=MARCH, currency=self.usd,
                                          freight_terms=FreightTerms.PAID, invoice_policy=InvoicePolicy.DELIVERED)
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("400"),
                                      unit_price=Decimal("10"), revenue_account=self.revenue)
        return order

    def test_a_hand_invoice_naming_no_order_still_bills_its_freight(self):
        invoice = Invoice.objects.create(customer=self.customer, invoice_date=MARCH, receivable_account=self.ar,
                                         currency=self.usd, freight_terms=FreightTerms.PAID)
        InvoiceLine.objects.create(invoice=invoice, item=self.item, quantity=Decimal("10"), unit_price=Decimal("10"),
                                   revenue_account=self.revenue)
        with self.assertRaisesMessage(ValidationError, "Add the freight line"):
            invoice.post()

    def test_the_second_lorry_bills_goods_alone_once_the_orders_freight_is_billed(self):
        order = self.order_billed_by_the_lorry()
        self.freight_line(order)
        order.confirm()
        self.ship(order, "200")
        first = order.create_invoice(self.ar, invoice_date=datetime.date(2026, 3, 3))
        first.post()
        self.assertEqual(first.total(), Decimal("3360.00"))  # 2,000 + 1,200 + 5% of 3,200
        self.ship(order, "200")
        second = order.create_invoice(self.ar, invoice_date=datetime.date(2026, 3, 3))
        self.assertFalse(second.lines.filter(charge=self.freight).exists())
        second.post()
        self.assertEqual(second.total(), Decimal("2100.00"))  # 2,000 + 5%
        self.assertEqual(self.balance(self.freight_revenue), Decimal("-1200.00"))  # billed once

    def test_the_orders_first_lorry_with_no_freight_anywhere_is_refused(self):
        order = self.order_billed_by_the_lorry()
        order.confirm()
        self.ship(order, "200")
        first = order.create_invoice(self.ar, invoice_date=datetime.date(2026, 3, 3))
        with self.assertRaisesMessage(ValidationError, "Add the freight line"):
            first.post()

    def test_freight_billed_and_credited_back_in_full_is_asked_again(self):
        order = self.order_billed_by_the_lorry()
        self.freight_line(order)
        order.confirm()
        self.ship(order, "200")
        first = order.create_invoice(self.ar, invoice_date=datetime.date(2026, 3, 3))
        first.post()
        first.create_credit_note(quantities={first.lines.get(charge=self.freight): Decimal("1")},
                                 on_date=datetime.date(2026, 3, 3))
        self.ship(order, "200")
        second = order.create_invoice(self.ar, invoice_date=datetime.date(2026, 3, 3))
        again = second.lines.get(charge=self.freight)  # given back, the order's freight is drafted again
        again.delete()
        with self.assertRaisesMessage(ValidationError, "Add the freight line"):
            second.post()


class WhoBearsTheTransportersBillTests(FreightTestCase):
    def test_the_terms_say_who_pays_the_transporter(self):
        self.assertEqual([borne_by_the_plant(terms) for terms in ("ex_works", "for_destination", "to_pay", "paid", "")],
                         [False, True, False, True, True])

    @override_settings(REST_FRAMEWORK={"DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"]})
    def test_the_delivery_says_so(self):
        from django.contrib.auth import get_user_model

        order = self.order(FreightTerms.TO_PAY, quantity="10", confirm=True)
        delivery = Delivery.objects.create(sales_order=order, delivery_date=MARCH)
        DeliveryLine.objects.create(delivery=delivery, order_line=order.lines.get(), warehouse=self.warehouse,
                                    quantity_shipped=Decimal("10"))
        client = APIClient()
        client.force_authenticate(get_user_model().objects.create_superuser("boss", "b@x.example", "pw"))
        row = client.get(f"/api/sales/deliveries/{delivery.pk}/").json()
        self.assertEqual(row["freight_borne_by"], "The customer: they pay the transporter")


def person(role, name):
    """A login in `role` (setup_roles run first), its permissions read afresh."""
    from django.contrib.auth.models import Group, User

    user = User.objects.create_user(name)
    user.groups.add(Group.objects.get(name=role))
    return User.objects.get(pk=user.pk)


class FreightOverTheApiTests(FreightTestCase):
    def test_a_rep_bills_freight_on_a_paid_invoice_and_cannot_on_a_for_one(self):
        from django.core.management import call_command

        from .tests_base import carries_every_customer

        call_command("setup_roles", verbosity=0)
        rep = carries_every_customer(person("Sales Rep", "rita"))
        client = APIClient()
        client.force_authenticate(rep)
        answer = client.post("/api/sales/invoices/", {
            "customer": self.customer.pk, "invoice_date": "2026-03-02", "freight_terms": "for_destination",
            "receivable_account": self.ar.pk}, format="json")
        self.assertEqual(answer.status_code, 201, answer.content)
        invoice = answer.json()
        self.assertEqual(invoice["freight_terms"], "for_destination")
        refused = client.post("/api/sales/invoice-lines/", {
            "invoice": invoice["id"], "charge": self.freight.pk, "description": "Freight", "quantity": "1",
            "unit_price": "1200"}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("the freight is in the price", str(refused.json()))
        self.assertTrue(client.patch(f"/api/sales/invoices/{invoice['id']}/", {"freight_terms": "paid"},
                                     format="json").status_code == 200)
        allowed = client.post("/api/sales/invoice-lines/", {
            "invoice": invoice["id"], "charge": self.freight.pk, "description": "Freight", "quantity": "1",
            "unit_price": "1200"}, format="json")
        self.assertEqual(allowed.status_code, 201, allowed.content)
        self.assertEqual(Invoice.objects.get(pk=invoice["id"]).freight_terms, "paid")

    def test_the_deliveries_list_takes_no_ever_charged_filter(self):
        """
        O835: ?freight_charge__isnull= meant "ever charged on a freight bill", so a delivery charged in error and taken
        back by a debit note read charged, and =false listed a delivery charged twice once per charge. Nothing used
        it, and it is gone: asked for now, the list refuses it in words instead of answering wrongly, and the rest
        of the list's filters still answer.
        """
        from django.core.management import call_command

        from .tests_base import carries_every_customer

        call_command("setup_roles", verbosity=0)
        rep = carries_every_customer(person("Sales Manager", "sunil"))
        client = APIClient()
        client.force_authenticate(rep)
        for value in ("true", "false"):
            refused = client.get("/api/sales/deliveries/", {"freight_charge__isnull": value})
            self.assertEqual(refused.status_code, 400, refused.content)
            self.assertIn("freight_charge__isnull", str(refused.json()))
        self.assertEqual(client.get("/api/sales/deliveries/", {"posted": "true"}).status_code, 200)
