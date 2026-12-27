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

    def test_a_contract_in_no_currency_clashes_with_one_in_any(self):
        """
        O852: RC-ACME-MAR names no currency (as Tender.make_rate_contract makes one), so it is offered to an order in
        any currency, and one in USD over part of March carrying Widget would price a USD order beside it: refused,
        whichever is saved second. Contracts in two currencies never price one order, and stand together.
        """
        from apps.core.models import Currency

        usd = PriceList.objects.create(code="RC-ACME-USD", name="Acme, USD", customer=self.customer,
                                       currency=self.usd, valid_from=MARCH_20, valid_to=datetime.date(2026, 4, 15))
        with self.assertRaisesMessage(ValidationError, "WDG-1 - Widget is agreed with C-1 - Acme on RC-ACME-MAR from "
                                                       "01 Mar 2026 to 31 Mar 2026; one agreed price"):
            PriceListItem.objects.create(price_list=usd, item=self.item, unit_price=Decimal("9.40"))
        usd.valid_from = APRIL_1
        usd.save()
        PriceListItem.objects.create(price_list=usd, item=self.item, unit_price=Decimal("9.40"))
        eur = Currency.objects.create(code="EUR", name="Euro")
        other = PriceList.objects.create(code="RC-ACME-EUR", name="Acme, EUR", customer=self.customer, currency=eur,
                                         valid_from=APRIL_1, valid_to=datetime.date(2026, 4, 30))
        PriceListItem.objects.create(price_list=other, item=self.item, unit_price=Decimal("8.70"))
        other.currency = None  # now offered to a USD order too, beside RC-ACME-USD
        with self.assertRaisesMessage(ValidationError, "on RC-ACME-USD from 01 Apr 2026 to 15 Apr 2026; one agreed"):
            other.save()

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


class ADraftGivenAnotherDayAsksItsContractAgainTests(RateContractTestCase):
    """
    calc_w2-sal/fix_rc.py, A: a draft order given another day, customer or currency asks each line's contract
    again. RC-ACME-APR agrees Widget at 9.40 for April.
    """

    def setUp(self):
        super().setUp()
        self.april = PriceList.objects.create(code="RC-ACME-APR", name="Acme, April", customer=self.customer,
                                              valid_from=APRIL_1, valid_to=datetime.date(2026, 4, 30))
        PriceListItem.objects.create(price_list=self.april, item=self.item, unit_price=Decimal("9.40"))

    def moved(self, line, day=None, customer=None):
        order = SalesOrder.objects.get(pk=line.order_id)
        order.order_date = day or order.order_date
        order.customer = customer or order.customer
        order.save()
        line.refresh_from_db()
        return (line.unit_price, line.rate_contract and line.rate_contract.code, line.contract_price,
                line.net_amount())

    def test_priced_on_its_contract_it_follows_the_contract_standing_on_the_new_day(self):
        line = self.line(MARCH_1)
        self.assertEqual(self.moved(line, APRIL_1), (Decimal("9.40"), "RC-ACME-APR", Decimal("9.40"),
                                                      Decimal("940.00")))
        self.assertEqual(self.moved(line, MARCH_20), (Decimal("9.50"), "RC-ACME-MAR", Decimal("9.50"),
                                                       Decimal("950.00")))

    def test_with_no_contract_on_the_new_day_the_list_price_and_the_contract_can_be_saved_again(self):
        line = self.line(MARCH_1)
        self.assertEqual(self.moved(line, datetime.date(2026, 5, 1)), (Decimal("10.00"), None, None,
                                                                        Decimal("1000.00")))
        self.contract.refresh_from_db()
        self.contract.name = "Acme, March 2026"
        self.contract.save()  # no order outside its window stands on it now

    def test_a_price_typed_stays_with_what_stands_agreed_beside_it(self):
        line = self.line(MARCH_20, price="9.00")
        self.assertEqual(self.moved(line, APRIL_1), (Decimal("9.00"), "RC-ACME-APR", Decimal("9.40"),
                                                      Decimal("900.00")))
        self.assertEqual(self.moved(line, datetime.date(2026, 5, 1)), (Decimal("9.00"), None, None,
                                                                        Decimal("900.00")))

    def test_a_break_on_the_old_contract_is_priced_on_the_new_one(self):
        line = self.line(MARCH_1, quantity="600")
        self.assertEqual(self.moved(line, APRIL_1), (Decimal("9.40"), "RC-ACME-APR", Decimal("9.40"),
                                                      Decimal("5640.00")))

    def test_given_to_another_customer_it_is_priced_as_theirs(self):
        bharat = Party.objects.create(code="C-2", name="Bharat")
        PartyRoleAssignment.objects.create(party=bharat, role=PartyRole.CUSTOMER)
        line = self.line(MARCH_1)
        self.assertEqual(self.moved(line, customer=bharat), (Decimal("10.00"), None, None, Decimal("1000.00")))

    def test_refused_where_nothing_else_prices_the_line(self):
        from apps.inventory.models import Item

        plain = Item.objects.create(sku="PLN-1", name="Plain", uom=self.uom)
        PriceListItem.objects.create(price_list=self.contract, item=plain, unit_price=Decimal("5.00"))
        order = SalesOrder.objects.create(customer=self.customer, order_date=MARCH_1, currency=self.usd)
        line = SalesOrderLine.objects.create(order=order, item=plain, uom=self.uom, quantity=Decimal("10"),
                                             revenue_account=self.revenue)
        self.assertEqual(line.unit_price, Decimal("5.00"))
        order.order_date = datetime.date(2026, 5, 1)
        with self.assertRaisesMessage(ValidationError, "PLN-1 - Plain was priced on RC-ACME-MAR, which does not "
                                                       "stand for C-1 - Acme on 01 May 2026, and nothing else "
                                                       "prices it: give the line a price first."):
            order.save()
        self.assertEqual(SalesOrder.objects.get(pk=order.pk).order_date, MARCH_1)

    def test_confirmed_its_lines_stand_and_its_day_stays_inside_the_contract(self):
        line = self.line(MARCH_1)
        order = line.order
        order.confirm()
        order.refresh_from_db()
        order.order_date = MARCH_20
        order.save()  # inside the window: the line stands as priced
        line.refresh_from_db()
        self.assertEqual((line.unit_price, line.rate_contract), (Decimal("9.50"), self.contract))
        order.order_date = APRIL_1
        with self.assertRaisesMessage(ValidationError, "lines were priced on RC-ACME-MAR, agreed from 01 Mar 2026 "
                                                       "to 31 Mar 2026: its day stays inside that."):
            order.save()


class AContractIsWrittenAsItsCustomerIsTests(RateContractTestCase):
    """
    calc_w2-sal/fix_rc.py, B: a price list, and a price on one, is written only by a login that may write the
    customer it names. No role the rep scope limits keeps price lists today, so the rep is given the
    permissions here: the rule is the scope's, not the role's.
    """

    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import Permission

        call_command("setup_roles", verbosity=0)
        self.rep_user = User.objects.create_user("rep")
        self.rep_user.groups.add(Group.objects.get(name="Sales Rep"))
        carries_every_customer(self.rep_user)  # Acme, and no customer made after
        self.rep_user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label="sales", codename__in=[f"{verb}_{model}" for verb in ("add", "change", "delete")
                                                         for model in ("pricelist", "pricelistitem")]))
        self.rep = APIClient()
        self.rep.force_authenticate(self.rep_user)
        manager = User.objects.create_user("manager")
        manager.groups.add(Group.objects.get(name="Sales Manager"))
        self.manager = APIClient()
        self.manager.force_authenticate(manager)
        self.bharat = Party.objects.create(code="C-2", name="Bharat")
        PartyRoleAssignment.objects.create(party=self.bharat, role=PartyRole.CUSTOMER)
        self.theirs = PriceList.objects.create(code="RC-BHARAT", name="Bharat, March", customer=self.bharat,
                                               valid_from=MARCH_1, valid_to=MARCH_31)
        self.their_price = PriceListItem.objects.create(price_list=self.theirs, item=self.item,
                                                        unit_price=Decimal("9.10"))
        self.everyones = PriceList.objects.create(code="LIST-ALL", name="Anyone")
        PriceListItem.objects.create(price_list=self.everyones, item=self.item, unit_price=Decimal("9.90"))

    def body(self, customer, code):
        return {"code": code, "name": code, "customer": customer.pk, "valid_from": "2026-04-01",
                "valid_to": "2026-04-30"}

    def test_refused_for_a_customer_out_of_sight_and_for_the_plants_own_lists(self):
        made = self.rep.post("/api/sales/price-lists/", self.body(self.bharat, "RC-B2"), format="json")
        self.assertEqual((made.status_code, made.json()), (400, {"customer": ["Not one of the parties you can see."]}))
        renamed = self.rep.patch(f"/api/sales/price-lists/{self.everyones.pk}/", {"name": "Mine"}, format="json")
        self.assertEqual(renamed.status_code, 400, renamed.content)
        self.assertIn("A record that names no party is the plant's own", renamed.json()["customer"][0])
        moved = self.rep.patch(f"/api/sales/price-lists/{self.contract.pk}/", {"customer": self.bharat.pk},
                               format="json")
        self.assertEqual((moved.status_code, moved.json()), (400, {"customer": ["Not one of the parties you can see."]}))
        priced = self.rep.post("/api/sales/price-list-items/", {"price_list": self.theirs.pk, "item": self.item.pk,
                                                                "min_quantity": "100", "unit_price": "8.00"},
                               format="json")
        self.assertEqual((priced.status_code, priced.json()),
                         (400, {"price_list": ["Not one of the parties you can see."]}))
        self.assertEqual(self.rep.delete(f"/api/sales/price-list-items/{self.their_price.pk}/").status_code, 404)
        self.assertEqual(PriceList.objects.get(pk=self.contract.pk).customer, self.customer)
        self.assertEqual(PriceList.objects.get(pk=self.everyones.pk).name, "Anyone")
        self.assertEqual(self.theirs.entries.count(), 1)

    def test_its_own_customers_contract_by_the_rep_and_anyones_by_the_manager(self):
        mine = self.rep.post("/api/sales/price-lists/", self.body(self.customer, "RC-ACME-APR"), format="json")
        self.assertEqual(mine.status_code, 201, mine.content)
        theirs = self.manager.post("/api/sales/price-lists/", self.body(self.bharat, "RC-BHARAT-APR"),
                                   format="json")
        self.assertEqual(theirs.status_code, 201, theirs.content)

    def test_the_rep_reads_the_prices_of_lists_in_its_sight_alone(self):
        rows = self.rep.get("/api/sales/price-list-items/").json()
        rows = rows["results"] if isinstance(rows, dict) else rows
        self.assertEqual(sorted((PriceList.objects.get(pk=row["price_list"]).code, row["unit_price"]) for row in rows),
                         [("LIST-ALL", "9.90"), ("RC-ACME-MAR", "9.20"), ("RC-ACME-MAR", "9.50")])
