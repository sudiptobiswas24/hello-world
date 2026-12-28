"""
A deposit given back by a credit note typed in by hand (O644).

_credit_deposit asked what was left of the deposit and booked the last of
it at the base left; posting asked neither, so a note typed in naming the
deposit (the admin offers `credits`, the API posts the draft) gave back a
deposit drawn down in full, more than the deposit, or the same deposit
twice, and the deposit account went into debit. Now posting asks it of
every note on an advance (settlement.give_back_what_is_held).

The numbers are worked apart from the code in calc_g76/calc_o644.py.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from .models import Invoice, InvoiceLine
from .tests_base import SalesTestCase
from .tests_deposits import FxFixture


def by_hand(deposit, *prices, on_date=None):
    """A credit note on `deposit` as the admin makes one: a line per price, each naming the deposit's line."""
    line = deposit.lines.get()
    note = Invoice.objects.create(customer=deposit.customer, credits=deposit,
                                  invoice_date=on_date or deposit.invoice_date,
                                  receivable_account=deposit.receivable_account, currency=deposit.currency)
    for price in prices:
        made = InvoiceLine.objects.create(invoice=note, credits_line=line, description="Typed in",
                                          quantity=Decimal("1"), unit_price=Decimal(price),
                                          revenue_account=line.revenue_account)
        made.taxes.set(line.taxes.all())
    return note


class ADepositIsGivenBackByHandOnlyAsFarAsItIsLeftTests(SalesTestCase):
    def deposit(self):
        order = self.make_order("10", "100")
        deposit = order.create_down_payment_invoice(self.ar, percent=30)
        deposit.post()
        return order, deposit

    def test_a_deposit_drawn_down_in_full_is_not_given_back_again(self):
        order, deposit = self.deposit()
        self.bill(order)
        note = by_hand(deposit, "300")
        with self.assertRaisesMessage(ValidationError, "Only 0.00 of RV-2026-00001 is left to give back; this "
                                                       "note gives back 300.00."):
            note.post()
        note.refresh_from_db()
        self.assertEqual((note.posted, deposit.deposit_unapplied(), self.balance(self.deposits)),
                         (False, Decimal("0.00"), Decimal("0")))

    def test_no_more_than_the_deposit_is_given_back(self):
        _order, deposit = self.deposit()
        with self.assertRaisesMessage(ValidationError, "Only 300.00 of RV-2026-00001 is left to give back"):
            by_hand(deposit, "500").post()
        self.assertEqual((deposit.deposit_unapplied(), self.balance(self.deposits)),
                         (Decimal("300.00"), Decimal("-300.00")))

    def test_the_same_deposit_is_not_given_back_twice(self):
        _order, deposit = self.deposit()
        by_hand(deposit, "300").post()
        self.assertEqual((deposit.deposit_unapplied(), self.balance(self.deposits)), (Decimal("0.00"), Decimal("0")))
        with self.assertRaisesMessage(ValidationError, "Only 0.00 of RV-2026-00001 is left to give back"):
            by_hand(deposit, "300").post()
        self.assertEqual(self.balance(self.deposits), Decimal("0"))

    def test_a_part_given_back_by_hand_leaves_the_rest_held(self):
        _order, deposit = self.deposit()
        by_hand(deposit, "100").post()
        self.assertEqual((deposit.deposit_unapplied(), self.balance(self.deposits)),
                         (Decimal("200.00"), Decimal("-200.00")))

    def test_a_note_on_a_deposit_is_one_line(self):
        _order, deposit = self.deposit()
        with self.assertRaisesMessage(ValidationError, "by amount, on one line naming its own"):
            by_hand(deposit, "150", "150").post()
        self.assertEqual(self.balance(self.deposits), Decimal("-300.00"))

    def test_refused_over_the_api_as_the_ar_manager(self):
        order, deposit = self.deposit()
        self.bill(order)
        note = by_hand(deposit, "300")
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("ar_manager")
        user.groups.add(Group.objects.get(name="AR Manager"))
        client = APIClient()
        client.force_authenticate(user)
        posted = client.post(f"/api/sales/invoices/{note.pk}/post_invoice/", {}, format="json")
        self.assertEqual(posted.status_code, 400, posted.content)
        self.assertIn("is left to give back", posted.content.decode())
        note.refresh_from_db()
        self.assertEqual((note.posted, self.balance(self.deposits)), (False, Decimal("0")))


class TheLastOfAForeignDepositGivenBackByHandClearsItTests(FxFixture):
    def test_the_second_note_books_the_base_left(self):
        order = self.foreign_order(price="100.01", held="80.111111", billed="83.333333")
        deposit = order.create_down_payment_invoice(
            self.ar, amount=Decimal("100.01"), invoice_date=datetime.date(2026, 3, 1))
        deposit.post()
        first = by_hand(deposit, "50.00")
        first.post()
        self.assertEqual(self.balance(self.deposits), Decimal("-4006.35"))
        last = by_hand(deposit, "50.01")
        last.post()
        self.assertEqual((first.lines.get().held_base, last.lines.get().held_base, deposit.deposit_unapplied(),
                          self.balance(self.deposits)),
                         (None, Decimal("4006.35"), Decimal("0.00"), Decimal("0.00")))
