"""
Broker commission (w2-sal, part 2; calc_w2-sal/part2_scenarios.py, BROKER COMMISSION).

Accrued as an invoice posts, on the goods' value only; taken back by a credit note in proportion, the parts adding
to the whole; billed by the broker with tax deducted under 194H once the year passes 20,000, earlier untaxed bills
caught up; a bill voided, never edited, and not once paid or while a later bill counted it.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.accounting.models import (Account, AccountType, ChargeType, PartyTaxProfile, Payment, PaymentDirection,
                                    TdsRate, TdsSection)
from apps.core.models import Party, PartyRole, PartyRoleAssignment

from .brokers import BrokerBasis, BrokerBill, BrokerCommission, BrokerScheme, brokers_owed
from .models import SalesOrder, SalesOrderLine, SalesSettings
from .tests_base import SalesTestCase

MARCH = datetime.date(2026, 3, 2)
APRIL = datetime.date(2026, 4, 10)


class BrokerTestCase(SalesTestCase):
    def setUp(self):
        super().setUp()
        self.brokerage = Account.objects.create(code="5600", name="Brokerage", account_type=AccountType.EXPENSE)
        self.accrued = Account.objects.create(code="2600", name="Brokerage accrued", account_type=AccountType.LIABILITY)
        self.payable = Account.objects.create(code="2610", name="Brokers payable", account_type=AccountType.LIABILITY)
        self.tds_payable = Account.objects.create(code="2620", name="TDS payable", account_type=AccountType.LIABILITY)
        SalesSettings.objects.update_or_create(pk=SalesSettings.get().pk, defaults={
            "brokerage_expense_account": self.brokerage, "brokerage_accrued_account": self.accrued,
            "broker_payable_account": self.payable})
        self.section = TdsSection.objects.create(code="194H", name="Commission or brokerage", mode="whole",
                                                 annual_threshold=Decimal("20000"), payable_account=self.tds_payable)
        TdsRate.objects.create(section=self.section, applies_from=datetime.date(2025, 4, 1), rate_percent=Decimal("2"),
                               no_pan_rate_percent=Decimal("20"), confirmed_on=datetime.date(2025, 4, 1))
        TdsRate.objects.create(section=self.section, applies_from=datetime.date(2026, 4, 1), rate_percent=Decimal("2"),
                               no_pan_rate_percent=Decimal("20"), confirmed_on=datetime.date(2026, 4, 1))
        self.broker = self.party("B-1", "Shah Brokers", pan="AAAPS1234K")

    def party(self, code, name, pan="", vendor=True):
        party = Party.objects.create(code=code, name=name, default_currency=self.usd)
        if vendor:
            PartyRoleAssignment.objects.create(party=party, role=PartyRole.VENDOR)
        PartyTaxProfile.objects.create(party=party, pan=pan)
        return party

    def order(self, quantity="1000", price="10", broker=None, basis=BrokerBasis.PERCENT, rate="2", day=MARCH,
              **extra):
        order = SalesOrder.objects.create(customer=self.customer, order_date=day, currency=self.usd,
                                          broker=broker or self.broker, broker_basis=basis,
                                          broker_rate=Decimal(rate), **extra)
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal(quantity),
                                      unit_price=Decimal(price), revenue_account=self.revenue)
        order.confirm()
        return order

    def invoiced(self, order, day=MARCH):
        invoice = order.create_invoice(self.ar, invoice_date=day)
        invoice.post()
        return invoice


class TheOrdersBrokerTests(BrokerTestCase):
    def test_a_broker_is_a_party_paid_as_a_vendor(self):
        stranger = self.party("X-1", "Not a vendor", vendor=False)
        with self.assertRaisesMessage(ValidationError, "does not have the Vendor role"):
            self.order(broker=stranger)

    def test_a_broker_carries_a_rate_and_a_rate_carries_a_broker(self):
        with self.assertRaisesMessage(ValidationError, "Give the broker's commission"):
            SalesOrder.objects.create(customer=self.customer, order_date=MARCH, broker=self.broker)
        with self.assertRaisesMessage(ValidationError, "Name the broker"):
            SalesOrder.objects.create(customer=self.customer, order_date=MARCH, broker_rate=Decimal("2"),
                                      broker_basis=BrokerBasis.PERCENT)

    def test_a_scheme_writes_its_terms_onto_the_order_and_a_later_change_moves_nothing(self):
        scheme = BrokerScheme.objects.create(code="SACK15", name="15 paise a sack", basis=BrokerBasis.PER_UNIT,
                                             rate=Decimal("0.15"))
        order = SalesOrder.objects.create(customer=self.customer, order_date=MARCH, broker=self.broker,
                                          broker_scheme=scheme)
        self.assertEqual((order.broker_basis, order.broker_rate), ("per_unit", Decimal("0.15")))
        scheme.rate = Decimal("0.20")
        scheme.save()
        order.refresh_from_db()
        self.assertEqual(order.broker_rate, Decimal("0.1500"))

    def test_the_terms_are_fixed_once_invoiced(self):
        order = self.order()
        self.invoiced(order)
        order.broker_rate = Decimal("3")
        with self.assertRaisesMessage(ValidationError, "commission accrued on the broker's terms as they stood"):
            order.save()


class AccruedAndTakenBackTests(BrokerTestCase):
    def test_two_percent_of_the_goods_freight_earning_none(self):
        freight = ChargeType.objects.create(code="FRT", name="Freight", revenue_account=self.revenue)
        order = SalesOrder.objects.create(customer=self.customer, order_date=MARCH, currency=self.usd,
                                          broker=self.broker, broker_basis="percent", broker_rate=Decimal("2"))
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("1000"),
                                      unit_price=Decimal("10"), revenue_account=self.revenue)
        SalesOrderLine.objects.create(order=order, charge=freight, quantity=Decimal("1"), unit_price=Decimal("1200"))
        order.confirm()
        invoice = self.invoiced(order)
        row = invoice.broker_commission
        self.assertEqual((row.value, row.amount, row.expense_account, row.accrued_account),
                         (Decimal("10000.00"), Decimal("200.00"), self.brokerage, self.accrued))
        self.assertEqual((self.balance(self.brokerage), self.balance(self.accrued)),
                         (Decimal("200.00"), Decimal("-200.00")))

    def test_a_credit_note_takes_back_its_share_and_the_thirds_add_to_the_whole(self):
        order = self.order(quantity="3", price="1111.11", rate="1.5")
        invoice = self.invoiced(order)
        self.assertEqual((invoice.broker_commission.value, invoice.broker_commission.amount),
                         (Decimal("3333.33"), Decimal("50.00")))
        line = invoice.lines.get()
        taken = []
        for _ in range(3):
            note = invoice.create_credit_note(quantities={line: Decimal("1")}, on_date=MARCH)
            taken.append(note.broker_commission.amount)
        self.assertEqual(taken, [Decimal("-16.67"), Decimal("-16.66"), Decimal("-16.67")])
        self.assertEqual(self.balance(self.accrued), Decimal("0.00"))

    def test_per_unit_fifteen_paise_a_sack_and_three_hundred_back(self):
        invoice = self.invoiced(self.order(basis=BrokerBasis.PER_UNIT, rate="0.15"))
        self.assertEqual(invoice.broker_commission.amount, Decimal("150.00"))
        note = invoice.create_credit_note(quantities={invoice.lines.get(): Decimal("300")}, on_date=MARCH)
        self.assertEqual(note.broker_commission.amount, Decimal("-45.00"))

    def test_a_commission_accrued_is_not_deleted(self):
        invoice = self.invoiced(self.order())
        with self.assertRaisesMessage(ValidationError, "a credit note takes it back"):
            invoice.broker_commission.delete()


class TheBrokersBillTests(BrokerTestCase):
    def accrue(self, value, day=APRIL):
        """An invoice accruing 2% of `value`: the commission is value / 50."""
        return self.invoiced(self.order(quantity="1", price=value, day=day), day=day)

    def test_nothing_accrued_is_nothing_to_bill(self):
        with self.assertRaisesMessage(ValidationError, "is owed nothing in commission"):
            BrokerBill.bill(self.broker, APRIL)

    def test_tax_deducted_once_the_year_passes_20000_and_the_first_bill_caught_up(self):
        self.accrue("600000")  # 12,000 commission
        first = BrokerBill.bill(self.broker, APRIL, reference="SB/1")
        self.assertEqual((first.amount, first.tds_amount, first.net()), (Decimal("12000.00"), Decimal("0"),
                                                                         Decimal("12000.00")))
        self.accrue("500000")  # 10,000
        second = BrokerBill.bill(self.broker, APRIL, reference="SB/2")
        self.assertEqual((second.tds_base, second.tds_amount, second.net()),
                         (Decimal("22000.00"), Decimal("440"), Decimal("9560.00")))
        first.refresh_from_db()
        self.assertEqual(first.caught_up_by, second)
        self.accrue("250000")  # 5,000
        third = BrokerBill.bill(self.broker, APRIL)
        self.assertEqual((third.tds_base, third.tds_amount), (Decimal("5000.00"), Decimal("100")))
        self.assertEqual((self.balance(self.accrued), self.balance(self.payable), self.balance(self.tds_payable)),
                         (Decimal("0.00"), Decimal("-26460.00"), Decimal("-540.00")))

    def test_without_a_pan_twenty_percent(self):
        PartyTaxProfile.objects.filter(party=self.broker).update(pan="")
        self.accrue("600000")
        BrokerBill.bill(self.broker, APRIL)
        self.accrue("500000")
        second = BrokerBill.bill(self.broker, APRIL)
        self.assertEqual((second.tds_amount, second.net()), (Decimal("4400"), Decimal("5600.00")))

    def test_a_rate_the_accountant_has_not_confirmed_deducts_nothing_and_is_refused(self):
        TdsRate.objects.filter(applies_from=datetime.date(2026, 4, 1)).update(confirmed_on=None)
        self.accrue("600000")
        with self.assertRaisesMessage(ValidationError, "confirm"):
            BrokerBill.bill(self.broker, APRIL)

    def test_a_note_after_billing_is_netted_by_the_next_bill(self):
        invoice = self.accrue("10000")  # 200
        BrokerBill.bill(self.broker, APRIL)
        invoice.create_credit_note(quantities={invoice.lines.get(): Decimal("0.3")}, on_date=APRIL)  # 60 back
        self.accrue("25000")  # 500
        bill = BrokerBill.bill(self.broker, APRIL)
        self.assertEqual(bill.amount, Decimal("440.00"))

    def test_void_frees_the_accruals_and_uncovers_what_it_caught_up_later_first(self):
        self.accrue("600000")
        first = BrokerBill.bill(self.broker, APRIL)
        self.accrue("500000")
        second = BrokerBill.bill(self.broker, APRIL)
        with self.assertRaisesMessage(ValidationError, f"{second.number} came after {first.number}"):
            first.void("Wrong broker")
        with self.assertRaisesMessage(ValidationError, f"{second.number} is not voided on 2026-04-09: it was billed"):
            second.void("Billed twice by the broker", on_date=datetime.date(2026, 4, 9))
        second.void("Billed twice by the broker", on_date=APRIL)
        with self.assertRaisesMessage(ValidationError, "was voided on 10 Apr 2026"):
            second.void("Again")
        first.refresh_from_db()
        self.assertEqual((second.voided_on, first.caught_up_by), (APRIL, None))
        self.assertEqual(BrokerCommission.objects.filter(broker_bill__isnull=True).count(), 1)
        self.assertEqual(self.balance(self.tds_payable), Decimal("0.00"))
        again = BrokerBill.bill(self.broker, APRIL)
        self.assertEqual((again.amount, again.tds_amount), (Decimal("10000.00"), Decimal("440")))

    def test_a_paid_bill_is_not_voided(self):
        self.accrue("100000")  # 2,000
        bill = BrokerBill.bill(self.broker, APRIL)
        Payment.objects.create(party=self.broker, direction=PaymentDirection.DISBURSEMENT, payment_date=APRIL,
                               amount=Decimal("2000"), currency=self.usd, bank_account=self.bank,
                               counterpart_account=self.payable).post()
        with self.assertRaisesMessage(ValidationError, "has been paid"):
            bill.void("Wrong")
        with self.assertRaisesMessage(ValidationError, "void it instead"):
            bill.delete()

    def test_what_each_broker_is_owed(self):
        self.accrue("600000")
        BrokerBill.bill(self.broker, APRIL)
        self.accrue("50000")
        [row] = brokers_owed(APRIL)
        self.assertEqual((row["accrued"], row["billed"], row["tds"], row["to_bill"]),
                         (Decimal("13000.00"), Decimal("12000.00"), Decimal("0"), Decimal("1000.00")))


def person(role, name):
    user = User.objects.create_user(name)
    user.groups.add(Group.objects.get(name=role))
    return User.objects.get(pk=user.pk)


class BrokersOverTheApiTests(BrokerTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def test_accounts_bill_the_broker_and_a_rep_may_not(self):
        self.invoiced(self.order(quantity="1", price="600000", day=APRIL), day=APRIL)
        rep = APIClient()
        rep.force_authenticate(person("Sales Rep", "rita"))
        self.assertEqual(rep.post("/api/sales/broker-bills/bill/", {"broker": self.broker.pk, "bill_date": "2026-04-10"},
                                  format="json").status_code, 403)
        accounts = APIClient()
        accounts.force_authenticate(person("AP Manager", "anil"))
        answer = accounts.post("/api/sales/broker-bills/bill/", {"broker": self.broker.pk, "bill_date": "2026-04-10",
                                                                  "reference": "SB/1"}, format="json")
        self.assertEqual(answer.status_code, 201, answer.content)
        self.assertEqual((answer.json()["amount"], answer.json()["tds_amount"], answer.json()["net"]),
                         ("12000.00", "0.00", "12000.00"))
        voided = accounts.post(f"/api/sales/broker-bills/{answer.json()['id']}/void/", {"reason": "Wrong month"},
                               format="json")
        self.assertEqual((voided.status_code, voided.json()["void_reason"]), (200, "Wrong month"))
        manager = APIClient()
        manager.force_authenticate(person("Sales Manager", "meena"))
        made = manager.post("/api/sales/broker-schemes/", {"code": "P2", "name": "Two percent", "basis": "percent",
                                                          "rate": "2"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(manager.get("/api/sales/broker-commissions/owed/").json()[0]["to_bill"], "12000.00")
