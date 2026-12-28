"""
A prepayment taken back by a debit note typed in by hand (O644), the
mirror of sales' deposits and the same hole: _debit_prepayment asked what
was left and booked the last of it at the base left, and posting asked
neither. Now posting asks it of every note on a prepayment
(settlement.give_back_what_is_held).

The numbers are worked apart from the code in calc_g76/calc_o644.py.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from .models import Bill, BillLine
from .tests_prepayments import PrepaymentFxFixture, PrepaymentTestCase


def by_hand(prepayment, *prices, on_date=None):
    """A debit note on `prepayment` as the admin makes one: a line per price, each naming the prepayment's line."""
    line = prepayment.lines.get()
    note = Bill.objects.create(vendor=prepayment.vendor, debits=prepayment, bill_date=on_date or prepayment.bill_date,
                               payable_account=prepayment.payable_account, currency=prepayment.currency,
                               reference=f"TYPED-{Bill.objects.count()}")
    for price in prices:
        BillLine.objects.create(bill=note, debits_line=line, description="Typed in", quantity=Decimal("1"),
                                unit_price=Decimal(price), expense_account=line.expense_account)
    return note


class APrepaymentIsTakenBackByHandOnlyAsFarAsItIsLeftTests(PrepaymentTestCase):
    def bill_received(self, order):
        bill = order.create_bill(self.payable, bill_date=datetime.date(2026, 1, 10))
        bill.post()
        return bill

    def test_a_prepayment_drawn_down_in_full_is_not_taken_back_again(self):
        order = self.make_order("10", "5")
        prepayment = self.prepay(order)
        self.receive(order, "10")
        self.bill_received(order)
        note = by_hand(prepayment, "15")
        with self.assertRaisesMessage(ValidationError, f"Only 0.00 of {prepayment.number} is left to give back; "
                                                       "this note gives back 15.00."):
            note.post()
        note.refresh_from_db()
        self.assertEqual((note.posted, prepayment.prepayment_unapplied(), self.balance(self.prepaid)),
                         (False, Decimal("0.00"), Decimal("0")))

    def test_no_more_than_the_prepayment_is_taken_back(self):
        prepayment = self.prepay(self.make_order("10", "5"))
        with self.assertRaisesMessage(ValidationError, f"Only 15.00 of {prepayment.number} is left to give back"):
            by_hand(prepayment, "40").post()
        self.assertEqual((prepayment.prepayment_unapplied(), self.balance(self.prepaid)),
                         (Decimal("15.00"), Decimal("15.00")))

    def test_the_same_prepayment_is_not_taken_back_twice(self):
        prepayment = self.prepay(self.make_order("10", "5"))
        by_hand(prepayment, "15").post()
        self.assertEqual((prepayment.prepayment_unapplied(), self.balance(self.prepaid)),
                         (Decimal("0.00"), Decimal("0")))
        with self.assertRaisesMessage(ValidationError, f"Only 0.00 of {prepayment.number} is left to give back"):
            by_hand(prepayment, "15").post()
        self.assertEqual(self.balance(self.prepaid), Decimal("0"))

    def test_a_part_taken_back_by_hand_leaves_the_rest_held(self):
        prepayment = self.prepay(self.make_order("10", "5"))
        by_hand(prepayment, "5").post()
        self.assertEqual((prepayment.prepayment_unapplied(), self.balance(self.prepaid)),
                         (Decimal("10.00"), Decimal("10.00")))

    def test_a_note_on_a_prepayment_is_one_line(self):
        prepayment = self.prepay(self.make_order("10", "5"))
        with self.assertRaisesMessage(ValidationError, "by amount, on one line naming its own"):
            by_hand(prepayment, "7.50", "7.50").post()
        self.assertEqual(self.balance(self.prepaid), Decimal("15.00"))

    def test_refused_over_the_api_as_the_ap_manager(self):
        order = self.make_order("10", "5")
        prepayment = self.prepay(order)
        self.receive(order, "10")
        self.bill_received(order)
        note = by_hand(prepayment, "15")
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("ap_manager")
        user.groups.add(Group.objects.get(name="AP Manager"))
        client = APIClient()
        client.force_authenticate(user)
        posted = client.post(f"/api/purchasing/bills/{note.pk}/post_bill/", {}, format="json")
        self.assertEqual(posted.status_code, 400, posted.content)
        self.assertIn("is left to give back", posted.content.decode())
        note.refresh_from_db()
        self.assertEqual((note.posted, self.balance(self.prepaid)), (False, Decimal("0")))


class TheLastOfAForeignPrepaymentTakenBackByHandClearsItTests(PrepaymentFxFixture):
    def test_the_second_note_books_the_base_left(self):
        order = self.foreign_order(price="100.01", quantity="1", held="80.111111", billed="83.333333")
        prepayment = order.create_prepayment_bill(self.payable, amount=Decimal("100.01"),
                                                  bill_date=datetime.date(2026, 1, 2))
        prepayment.post()
        first = by_hand(prepayment, "50.00")
        first.post()
        self.assertEqual(self.balance(self.prepaid), Decimal("4006.35"))
        last = by_hand(prepayment, "50.01")
        last.post()
        self.assertEqual((first.lines.get().held_base, last.lines.get().held_base,
                          prepayment.prepayment_unapplied(), self.balance(self.prepaid)),
                         (None, Decimal("4006.35"), Decimal("0.00"), Decimal("0.00")))
