"""
A customer's rate contract (calc_w2-sal/rate_contracts.py): a price list agreed with Acme alone, RC-ACME-MAR,
Widget at 9.50 for 1 to 31 March 2026 and 9.20 from 500. Widget's list price is 10.00.

An order of 1 March for 100 with no price is priced 9.50 (950.00) and keeps RC-ACME-MAR and 9.50; one of
1 April is 10.00 and keeps nothing; one typed at 9.00 keeps 9.00 and shows 9.50 agreed; 600 take the break,
9.20 (5,520.00). A second contract carrying Widget over part of March is refused; once ordered on, the
contract's Widget price, its deletion and a window cut back past an order are refused.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.models import Party, PartyRole, PartyRoleAssignment

from .models import PriceList, PriceListItem, Quotation, QuotationLine, SalesOrder, SalesOrderLine
from .tests_base import SalesTestCase, carries_every_customer

MARCH_1, MARCH_20, MARCH_31, APRIL_1 = (datetime.date(2026, 3, 1), datetime.date(2026, 3, 20),
                                        datetime.date(2026, 3, 31), datetime.date(2026, 4, 1))


class RateContractTestCase(SalesTestCase):
    def setUp(self):
        super().setUp()
        self.contract = PriceList.objects.create(code="RC-ACME-MAR", name="Acme, March", customer=self.customer,
                                                 valid_from=MARCH_1, valid_to=MARCH_31)
        PriceListItem.objects.create(price_list=self.contract, item=self.item, unit_price=Decimal("9.50"))
        PriceListItem.objects.create(price_list=self.contract, item=self.item, min_quantity=Decimal("500"),
                                     unit_price=Decimal("9.20"))

    def line(self, day, quantity="100", price=None):
        order = SalesOrder.objects.create(customer=self.customer, order_date=day, currency=self.usd)
        return SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal(quantity),
                                             unit_price=None if price is None else Decimal(price),
                                             revenue_account=self.revenue)


class PricedOnTheContractTests(RateContractTestCase):
    def test_an_order_in_the_window_takes_and_keeps_the_agreed_price(self):
        line = self.line(MARCH_1)
        self.assertEqual((line.unit_price, line.rate_contract, line.contract_price, line.net_amount()),
                         (Decimal("9.50"), self.contract, Decimal("9.50"), Decimal("950.00")))

    def test_outside_the_window_the_list_price_and_no_contract(self):
        line = self.line(APRIL_1)
        self.assertEqual((line.unit_price, line.rate_contract, line.contract_price), (Decimal("10.00"), None, None))

    def test_a_price_typed_is_kept_beside_what_was_agreed(self):
        line = self.line(MARCH_20, price="9.00")
        self.assertEqual((line.unit_price, line.contract_price, line.net_amount()),
                         (Decimal("9.00"), Decimal("9.50"), Decimal("900.00")))

    def test_a_break_on_the_contract(self):
        line = self.line(MARCH_1, quantity="600")
        self.assertEqual((line.unit_price, line.net_amount()), (Decimal("9.20"), Decimal("5520.00")))

    def test_before_any_list_of_theirs_or_the_default(self):
        own = PriceList.objects.create(code="ACME-OWN", name="Acme's own")
        PriceListItem.objects.create(price_list=own, item=self.item, unit_price=Decimal("9.80"))
        from .models import CustomerProfile

        CustomerProfile.objects.update_or_create(party=self.customer, defaults={"price_list": own})
        self.assertEqual(self.line(MARCH_1).unit_price, Decimal("9.50"))
        self.assertEqual(self.line(APRIL_1).unit_price, Decimal("9.80"))

    def test_a_quotation_in_the_window_is_offered_at_it_and_its_order_keeps_the_contract(self):
        quotation = Quotation.objects.create(customer=self.customer, quotation_date=MARCH_1, currency=self.usd)
        quoted = QuotationLine.objects.create(quotation=quotation, item=self.item, uom=self.uom,
                                              quantity=Decimal("100"), revenue_account=self.revenue)
        self.assertEqual(quoted.unit_price, Decimal("9.50"))
        order = quotation.accept(order_date=MARCH_20)
        line = order.lines.get()
        self.assertEqual((line.rate_contract, line.contract_price), (self.contract, Decimal("9.50")))

    def test_once_confirmed_what_it_was_priced_under_stands(self):
        line = self.line(MARCH_1)
        line.order.confirm()
        PriceListItem.objects.create(price_list=self.contract, item=self.item, min_quantity=Decimal("90"),
                                     unit_price=Decimal("9.30"))
        line.refresh_from_db()
        line.description = "Printed"
        line.save()
        self.assertEqual((line.unit_price, line.contract_price), (Decimal("9.50"), Decimal("9.50")))


class WhatAContractAgreedStandsTests(RateContractTestCase):
    def test_one_agreed_price_for_an_item_at_a_time(self):
        second = PriceList.objects.create(code="RC-ACME-MID", name="Acme, mid", customer=self.customer,
                                          valid_from=datetime.date(2026, 3, 15), valid_to=datetime.date(2026, 4, 15))
        with self.assertRaisesMessage(ValidationError, "WDG-1 - Widget is agreed with C-1 - Acme on RC-ACME-MAR from "
                                                       "01 Mar 2026 to 31 Mar 2026; one agreed price"):
            PriceListItem.objects.create(price_list=second, item=self.item, unit_price=Decimal("9.40"))
        # From April it may carry Widget; drawn back into March, it is refused.
        second.valid_from = APRIL_1
        second.save()
        PriceListItem.objects.create(price_list=second, item=self.item, unit_price=Decimal("9.40"))
        second.valid_from = MARCH_20
        with self.assertRaisesMessage(ValidationError, "one agreed price for an item at a time"):
            second.save()

    def test_a_contract_is_nobodys_default_runs_between_two_days_and_is_with_a_customer(self):
        with self.assertRaisesMessage(ValidationError, "it is nobody's default"):
            PriceList.objects.create(code="RC-X", name="x", customer=self.customer, is_default=True,
                                     valid_from=MARCH_1, valid_to=MARCH_31)
        with self.assertRaisesMessage(ValidationError, "give both"):
            PriceList.objects.create(code="RC-Y", name="y", customer=self.customer, valid_from=MARCH_1)
        vendor = Party.objects.create(code="V-1", name="Granules")
        PartyRoleAssignment.objects.create(party=vendor, role=PartyRole.VENDOR)
        with self.assertRaises(ValidationError):
            PriceList.objects.create(code="RC-Z", name="z", customer=vendor, valid_from=MARCH_1, valid_to=MARCH_31)

    def test_once_ordered_on_its_price_window_and_customer_stand(self):
        entry = self.contract.entries.get(min_quantity=Decimal("1"))
        entry.unit_price = Decimal("9.60")
        entry.save()  # nothing ordered on it yet: the price is still being agreed
        entry.unit_price = Decimal("9.50")
        entry.save()
        self.line(MARCH_20)
        entry.unit_price = Decimal("9.60")
        with self.assertRaisesMessage(ValidationError,
                                      "has been ordered at 9.50 on RC-ACME-MAR; the agreed price stands"):
            entry.save()
        with self.assertRaisesMessage(ValidationError, "the agreed price stays"):
            PriceListItem.objects.get(pk=entry.pk).delete()
        self.contract.refresh_from_db()
        self.contract.valid_to = datetime.date(2026, 3, 15)
        with self.assertRaisesMessage(ValidationError, "An order of 20 Mar 2026 stands on it."):
            self.contract.save()
        self.contract.valid_to = datetime.date(2026, 4, 30)
        self.contract.save()  # extended: the orders on it are inside it still
        with self.assertRaisesMessage(ValidationError, "has been ordered on; it stays"):
            PriceList.objects.get(pk=self.contract.pk).delete()


class RateContractsOverTheApiTests(RateContractTestCase):
    def client_for(self, role):
        user = User.objects.create_user(role.replace(" ", "_").lower())
        user.groups.add(Group.objects.get(name=role))
        if role == "Sales Rep":
            carries_every_customer(user)
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_kept_by_the_manager_and_shown_on_the_reps_line(self):
        call_command("setup_roles", verbosity=0)
        manager, rep = self.client_for("Sales Manager"), self.client_for("Sales Rep")
        made = manager.post("/api/sales/price-lists/", {"code": "RC-ACME-APR", "name": "Acme, April",
                                                        "customer": self.customer.pk, "valid_from": "2026-04-01",
                                                        "valid_to": "2026-04-30"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.json()["customer_name"], "Acme")
        self.assertEqual(rep.post("/api/sales/price-lists/", {"code": "RC-2", "name": "x"}, format="json").status_code,
                         403)
        mine = rep.get("/api/sales/price-lists/", {"customer": self.customer.pk}).json()
        self.assertEqual(sorted(row["code"] for row in mine["results"] if isinstance(mine, dict))
                         if isinstance(mine, dict) else sorted(row["code"] for row in mine),
                         ["RC-ACME-APR", "RC-ACME-MAR"])
        # A list agreed with nobody is in the rep's sight; another customer's contract is not.
        bharat = Party.objects.create(code="C-2", name="Bharat")
        PartyRoleAssignment.objects.create(party=bharat, role=PartyRole.CUSTOMER)
        PriceList.objects.create(code="RC-BHARAT", name="Bharat, March", customer=bharat, valid_from=MARCH_1,
                                 valid_to=MARCH_31)
        PriceList.objects.create(code="LIST-ALL", name="Anyone")
        def codes(reply):
            rows = reply.json()
            return sorted(row["code"] for row in (rows["results"] if isinstance(rows, dict) else rows))

        self.assertEqual(codes(rep.get("/api/sales/price-lists/")), ["LIST-ALL", "RC-ACME-APR", "RC-ACME-MAR"])
        self.assertEqual(codes(manager.get("/api/sales/price-lists/", {"customer": bharat.pk})), ["RC-BHARAT"])
        order = SalesOrder.objects.create(customer=self.customer, order_date=MARCH_1, currency=self.usd)
        line = rep.post("/api/sales/sales-order-lines/", {"order": order.pk, "item": self.item.pk, "uom": self.uom.pk,
                                                          "quantity": "100", "revenue_account": self.revenue.pk},
                        format="json")
        self.assertEqual(line.status_code, 201, line.content)
        self.assertEqual((line.json()["unit_price"], line.json()["rate_contract_code"], line.json()["contract_price"]),
                         ("9.50", "RC-ACME-MAR", "9.50"))
        refused = rep.patch(f"/api/sales/sales-order-lines/{line.json()['id']}/", {"contract_price": "1.00"},
                            format="json")
        self.assertEqual(SalesOrderLine.objects.get(pk=line.json()["id"]).contract_price, Decimal("9.50"),
                         refused.content)
