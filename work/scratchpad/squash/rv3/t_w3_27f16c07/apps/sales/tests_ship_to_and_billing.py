"""
The sales desk's basics (the review panel's sales seat, g100).

- A ship-to is one of the customer's own addresses, chosen on the order: a group with several plants was split into
  made-up customers, splitting its limit, its aging and its statement. A draft given to another customer takes that
  customer's addresses, not the first one's sites.
- An order bills as its customer's terms say unless it names its own way: one invoice a lorry, or the whole order up
  front. A customer whose terms name nothing, and an order built in code with its own policy, bill as before.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.models import Address, AddressType, Party, PartyRole, PartyRoleAssignment

from .models import CustomerProfile, InvoicePolicy, SalesOrder
from .tests_base import SalesTestCase

DAY = datetime.date(2026, 3, 1)


class TheShipToIsTheCustomersOwnTests(SalesTestCase):
    def site(self, party, city):
        return Address.objects.create(party=party, address_type=AddressType.SHIPPING, line1=f"Plant road, {city}",
                                      city=city, state="Maharashtra", postal_code="411001", label=f"{city} unit")

    def test_another_partys_address_is_refused_and_a_site_of_theirs_is_taken(self):
        other = Party.objects.create(code="C-2", name="Another buyer")
        PartyRoleAssignment.objects.create(party=other, role=PartyRole.CUSTOMER)
        order = SalesOrder.objects.create(customer=self.customer, order_date=DAY, currency=self.usd)
        order.shipping_address = self.site(other, "Nashik")
        with self.assertRaisesMessage(ValidationError, f"is not one of {self.customer}'s addresses"):
            order.save()
        order.shipping_address = self.site(self.customer, "Satara")
        order.save()
        self.assertEqual(SalesOrder.objects.get(pk=order.pk).shipping_address.city, "Satara")

    def test_a_draft_given_to_another_customer_takes_their_addresses(self):
        other = Party.objects.create(code="C-2", name="Another buyer")
        PartyRoleAssignment.objects.create(party=other, role=PartyRole.CUSTOMER)
        theirs = self.site(other, "Nashik")
        order = SalesOrder.objects.create(customer=self.customer, order_date=DAY, currency=self.usd,
                                          shipping_address=self.site(self.customer, "Satara"))
        order.customer = other
        order.save()
        self.assertEqual(SalesOrder.objects.get(pk=order.pk).shipping_address_id, theirs.pk)

    def test_the_screen_chooses_it_and_reads_it_back_by_name(self):
        call_command("setup_roles", verbosity=0)
        rep = User.objects.create_user("manager")
        rep.groups.add(Group.objects.get(name="AR Manager"))
        client = APIClient()
        client.force_authenticate(rep)
        order = SalesOrder.objects.create(customer=self.customer, order_date=DAY, currency=self.usd)
        satara = self.site(self.customer, "Satara")
        changed = client.patch(f"/api/sales/sales-orders/{order.pk}/", {"shipping_address": satara.pk}, format="json")
        self.assertEqual(changed.status_code, 200, changed.content)
        self.assertEqual(changed.data["shipping_address_label"], f"Satara unit, {satara.one_line()}")


class AnOrderBillsAsItsCustomerSaysTests(SalesTestCase):
    def order(self, **given):
        return SalesOrder.objects.create(customer=self.customer, order_date=DAY, currency=self.usd, **given)

    def test_named_nowhere_it_bills_the_whole_order_as_before(self):
        self.assertEqual(self.order().invoice_policy, InvoicePolicy.ORDERED)

    def test_the_customers_terms_decide_unless_the_order_names_its_own(self):
        CustomerProfile.objects.create(party=self.customer, invoice_policy=InvoicePolicy.DELIVERED)
        self.assertEqual(self.order().invoice_policy, InvoicePolicy.DELIVERED)
        self.assertEqual(self.order(invoice_policy=InvoicePolicy.ORDERED).invoice_policy, InvoicePolicy.ORDERED)

    def test_over_the_api_a_new_order_takes_its_customers_way(self):
        call_command("setup_roles", verbosity=0)
        CustomerProfile.objects.create(party=self.customer, invoice_policy=InvoicePolicy.DELIVERED)
        manager = User.objects.create_user("manager")
        manager.groups.add(Group.objects.get(name="AR Manager"))
        client = APIClient()
        client.force_authenticate(manager)
        made = client.post("/api/sales/sales-orders/", {
            "customer": self.customer.pk, "order_date": "2026-03-01", "new_lines": [
                {"item": self.item.pk, "uom": self.uom.pk, "quantity": "10", "unit_price": "100",
                 "revenue_account": self.revenue.pk}]}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.data["invoice_policy"], "delivered")
        self.assertEqual(SalesOrder.objects.get(pk=made.data["id"]).lines.get().quantity, Decimal("10"))
