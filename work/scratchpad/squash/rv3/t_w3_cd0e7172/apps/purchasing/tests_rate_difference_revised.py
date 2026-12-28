"""
Found by probing the rate-difference note's reverse paths on cd1d04be, numbers worked in
/home/user/work/calc_g74/calc_o641.py: the fixture's three lots of 6,000, 7,000 and 5,000 kg at 98.50 a kg
(1,773,000.00), the circular revised from 100.0000 to 102.5000 and noted (45,000.00, a bill of 53,100.00).

O640: a debit note on a bill another document owns was refused by create_debit_note alone. One typed in by hand
(the bill admin offers `debits`) posted: on the rate-difference note's supplementary bill the payable fell 53,100.00,
purchase price variance kept -45,000.00 for good and the shelf the rise; on a bill of entry's duty bill the duty
payable went to nothing and the duty account to -361,222.00 while the stock kept the duty and the entry stood.

O641: a receipt line was varied once. When the maker revised the same day again, the next note found nothing ("it is
varied already") and the supplementary bill could not be debited, so no path booked the supplier's note: a fall to
101.0000, 27,000.00 and its tax, never reached the payable.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError

from .models import Bill, BillLine
from .rate_contracts import NoteStatus
from . import tests_imports
from .tests_imports import ImportPlantTestCase
from .tests_rate_contracts import OCT, RateContractTestCase

D = Decimal


def by_hand(bill, on_date):
    """A debit note typed in, as the bill admin lets one be: every line of `bill` given back, never through
    create_debit_note."""
    note = Bill.objects.create(vendor=bill.vendor, bill_date=on_date, reference=bill.reference, currency=bill.currency,
                               payable_account=bill.payable_account, debits=bill, supplier_note_number="CN/0007")
    for line in bill.lines.all():
        BillLine.objects.create(bill=note, order_line=line.order_line, debits_line=line, item=line.item,
                                charge=line.charge, description=line.description, quantity=line.quantity,
                                unit_price=line.unit_price, discount_percent=line.discount_percent,
                                expense_account=line.expense_account, given_taxes=line.taxes.all())
    return note


class ASupplementaryBillIsNotDebitedByHandTests(RateContractTestCase):
    def test_refused_as_it_posts_over_the_api_and_nothing_moves(self):
        self.three_lots()
        self.revise("102.5000")
        note = self.note()
        note.bill.post()
        before = (self.balance(self.payable), self.balance(self.ppv), self.balance(self.stock))
        typed = by_hand(note.bill, OCT(25))
        posted = self.client_as("AP Manager").post(f"/api/purchasing/bills/{typed.pk}/post_bill/", {},
                                                   format="json")
        self.assertEqual(posted.status_code, 400, posted.content)
        self.assertIn("supplementary bill: a fall in the circular is a new rate-difference note",
                      posted.content.decode())
        typed.refresh_from_db()
        self.assertFalse(typed.posted)
        self.assertEqual((self.balance(self.payable), self.balance(self.ppv), self.balance(self.stock)), before)
        self.assertEqual(self.balance(self.stock), D("1818000.00"))


class ADutyBillIsNotDebitedByHandTests(ImportPlantTestCase):
    entry = tests_imports.BillOfEntryTests.entry  # read through the module: imported, its tests would run here

    def test_refused_as_it_posts_and_its_entry_still_voids_it(self):
        self.import_order()
        entry = self.entry()
        entry.post()
        before = (self.balance(self.duty_payable), self.balance(self.duty), self.balance(self.stock))
        typed = by_hand(entry.duty_bill, entry.be_date)
        with self.assertRaisesMessage(ValidationError, "is the duty of"):
            typed.post()
        typed.refresh_from_db()
        self.assertFalse(typed.posted)
        self.assertEqual((self.balance(self.duty_payable), self.balance(self.duty), self.balance(self.stock)), before)
        typed.delete()  # the draft, which would hold the bill's lines as waiting to be debited
        entry.void(on_date=entry.be_date, reason="Wrong port")
        entry.refresh_from_db()
        self.assertTrue(entry.void_note.posted)
        self.assertEqual((self.balance(self.duty_payable), self.balance(self.duty)), (D("0"), D("0")))


class ACircularRevisedAgainIsTheNextNoteTests(RateContractTestCase):
    def noted(self):
        line, lots, bill = self.three_lots()
        self.revise("102.5000")
        first = self.note()
        first.bill.post()
        return bill

    def again(self, value):
        self.revise(value, day=23)
        return self.note(reference="HPT/RD/0036", day=24)

    def lines(self, note):
        return [(row.index_was, row.index_now, row.per_kg, row.amount) for row in note.lines.order_by("pk")]

    def test_the_same_revision_noted_twice_finds_nothing(self):
        self.noted()
        with self.assertRaisesMessage(ValidationError, "is left to vary"):
            self.note(reference="HPT/RD/0036", day=24)

    def test_a_fall_after_the_rise_is_a_debit_note_and_the_goods_give_the_rise_back(self):
        bill = self.noted()
        stock, ppv, payable = self.balance(self.stock), self.balance(self.ppv), self.balance(self.payable)
        second = self.again("101.0000")
        self.assertEqual(self.lines(second), [
            (D("102.5000"), D("101.0000"), D("-1.500000"), D("-9000.00")),
            (D("102.5000"), D("101.0000"), D("-1.500000"), D("-10500.00")),
            (D("102.5000"), D("101.0000"), D("-1.500000"), D("-7500.00")),
        ])
        self.assertIsNone(second.bill)
        debit = second.debit_note
        self.assertEqual((debit.debits, debit.subtotal(), debit.total()), (bill, D("27000.00"), D("31860.00")))
        debit.post()
        second.refresh_from_db()
        self.assertEqual(second.status, NoteStatus.LANDED)
        self.assertEqual(self.balance(self.stock) - stock, D("-27000.00"))
        self.assertEqual(self.balance(self.ppv) - ppv, D("0"))
        self.assertEqual(self.balance(self.payable) - payable, D("31860.00"))
        self.assertEqual(self.balance(self.stock), self.grade_a.stock_value_at(self.warehouse))

    def test_a_second_rise_is_the_next_supplementary_bill(self):
        self.noted()
        stock = self.balance(self.stock)
        second = self.again("104.0000")
        self.assertEqual([row[3] for row in self.lines(second)], [D("9000.00"), D("10500.00"), D("7500.00")])
        self.assertEqual((second.bill.subtotal(), second.bill.total()), (D("27000.00"), D("31860.00")))
        second.bill.post()
        self.assertEqual(self.balance(self.stock) - stock, D("27000.00"))

    def test_back_to_the_order_s_own_circular_gives_back_all_of_it(self):
        self.noted()
        second = self.again("100.0000")
        self.assertEqual([row[3] for row in self.lines(second)], [D("-15000.00"), D("-17500.00"), D("-12500.00")])
        self.assertEqual(second.debit_note.total(), D("53100.00"))
        second.debit_note.post()
        self.assertEqual(self.balance(self.stock), D("1773000.00"))
        self.assertEqual(self.balance(self.ppv), D("0"))

    def test_a_lot_received_since_rises_while_the_others_fall(self):
        line = self.contract_order(kg="20000")
        for kg, day in (("6000", 5), ("7000", 10), ("5000", 15)):
            self.lot(line, kg, day)
        line.order.create_bill(self.payable, bill_date=OCT(16), reference="HPT/26-27/0412").post()
        self.revise("102.5000")
        self.note().bill.post()
        self.lot(line, "2000", 22)
        stock = self.balance(self.stock)
        second = self.again("101.0000")
        self.assertEqual([row[3] for row in self.lines(second)],
                         [D("-9000.00"), D("-10500.00"), D("-7500.00"), D("2000.00")])
        self.assertEqual((second.debit_note.subtotal(), second.debit_note.total()), (D("27000.00"), D("31860.00")))
        self.assertEqual((second.bill.subtotal(), second.bill.total()), (D("2000.00"), D("2360.00")))
        second.debit_note.post()
        second.bill.post()
        second.refresh_from_db()
        self.assertEqual(second.status, NoteStatus.LANDED)
        self.assertEqual(self.balance(self.stock) - stock, D("-25000.00"))
        self.assertEqual(self.balance(self.ppv), D("0"))
