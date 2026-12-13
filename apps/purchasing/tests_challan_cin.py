"""
O633: a challan is known by its CIN, the branch's BSR code, the day it was paid and its serial. One payment is
recorded as one challan: entered again, it would pay over a second time what the bank paid once.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.accounting.models import Account, AccountType, JournalEntry
from apps.sales.tcs import TcsChallan, TcsSection

from .models import TdsChallan, TdsDeduction
from .tests_tds import TdsTestCase

JUNE, JULY = datetime.date(2026, 6, 1), datetime.date(2026, 7, 1)
JUL7, AUG7 = datetime.date(2026, 7, 7), datetime.date(2026, 8, 7)


class OneChallanIsRecordedOnceTests(TdsTestCase):
    def setUp(self):
        super().setUp()
        self.loom = self.contractor(pan="AAACL1234F")
        self.bill("35000", vendor=self.loom).deduct_tds()  # 10 June: 700 at 2%

    def pay(self, serial="00001", bsr="0510002", day=JUL7, month=JUNE):
        return TdsChallan.pay(self.contract, month, day, self.bank, serial, bsr)

    def test_a_challan_entered_again_pays_nothing_over(self):
        first = self.pay()
        self.assertEqual(first.amount, Decimal("700.00"))
        # A bill of 25 June posted after the challan deducts 800; the same challan typed in again would pay it over.
        self.bill("40000", day=datetime.date(2026, 6, 25), vendor=self.loom).deduct_tds()
        with self.assertRaisesMessage(ValidationError, "Challan 0510002/00001 of 07 Jul 2026 is recorded already, "
                                                       "paying TDS under 194C over: 700.00."):
            self.pay()
        self.assertEqual(self.balance(self.bank), Decimal("-700.00"))
        # The 800 waits for the challan that paid it.
        self.assertEqual(self.pay("00002").amount, Decimal("800.00"))
        self.assertEqual(self.balance(self.bank), Decimal("-1500.00"))

    def test_a_challan_voided_frees_its_cin_for_the_payment_recorded_again(self):
        self.pay().void()
        self.assertEqual(self.pay().amount, Decimal("700.00"))
        self.assertEqual(self.balance(self.bank), Decimal("-700.00"))

    def test_the_same_serial_at_another_branch_or_on_another_day_is_another_challan(self):
        self.pay()
        self.bill("40000", day=datetime.date(2026, 6, 25), vendor=self.loom).deduct_tds()
        self.assertEqual(self.pay(bsr="0510308").amount, Decimal("800.00"))
        self.bill("45000", day=datetime.date(2026, 7, 10), vendor=self.loom).deduct_tds()
        self.assertEqual(self.pay(day=AUG7, month=JULY).amount, Decimal("900.00"))

    def test_a_bsr_code_and_a_serial_are_held_to_their_digits(self):
        for bsr, serial, field in (("510002", "00001", "bsr_code"), ("05100O2", "00001", "bsr_code"),
                                   ("0510002", "1", "challan_number"), ("0510002", "000001", "challan_number")):
            with self.subTest(bsr=bsr, serial=serial):
                with self.assertRaises(ValidationError) as refused:
                    self.pay(serial, bsr)
                self.assertEqual(list(refused.exception.message_dict), [field])
        self.assertFalse(TdsChallan.objects.exists())

    def test_a_tcs_challan_holds_its_cin_against_a_tds_one(self):
        # Both are challan 281: one CIN is one payment of one of them.
        payable = Account.objects.create(code="2290", name="TCS payable", account_type=AccountType.LIABILITY)
        scrap = TcsSection.objects.create(code="206C(1)", name="Scrap", form_code="6CE", payable_account=payable)
        TcsChallan.objects.create(section=scrap, month=JUNE, date=JUL7, bank_account=self.bank, challan_number="00001",
                                  bsr_code="0510002", amount=Decimal("1062.00"),
                                  journal_entry=JournalEntry.objects.create(date=JUL7))
        with self.assertRaisesMessage(ValidationError, "is recorded already, paying TCS under 206C(1) over: 1062.00."):
            self.pay()
        self.assertFalse(TdsChallan.objects.exists())


class ThroughTheApiTests(TdsTestCase):
    def test_accounts_is_told_beside_the_challan_number(self):
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("ap")
        user.groups.add(Group.objects.get(name="AP Manager"))
        client = APIClient()
        client.force_authenticate(user)
        self.bill("35000", vendor=self.contractor(pan="AAACL1234F")).deduct_tds()
        challan = {"section": self.contract.pk, "month": "2026-06-01", "date": "2026-07-07",
                   "bank_account": self.bank.pk, "challan_number": "00001", "bsr_code": "0510002", "amount": "700.00"}
        paid = client.post("/api/purchasing/tds-challans/pay/", challan, format="json")
        self.assertEqual((paid.status_code, paid.json()["amount"]), (201, "700.00"), paid.content)
        again = client.post("/api/purchasing/tds-challans/pay/", challan, format="json")
        self.assertEqual(again.status_code, 400)
        self.assertIn("recorded already", again.json()["challan_number"][0])
        short = client.post("/api/purchasing/tds-challans/pay/", {**challan, "bsr_code": "510002"}, format="json")
        self.assertEqual(short.status_code, 400)
        self.assertIn("seven digits", short.json()["bsr_code"][0])


class APaidChallanKeepsWhatItWasPaidWithTests(TdsTestCase):
    """
    O635: every field a challan was paid with stays as it was paid, and its void is written once, never undone or
    moved. The one guard the TDS, TCS and GST cash challans take (accounting.challans.PaidChallan); the void
    kept by core's correction_stands, as every model's is (O637).
    """

    def setUp(self):
        super().setUp()
        self.bill("35000", vendor=self.contractor(pan="AAACL1234F")).deduct_tds()  # 10 June: 700 at 2%
        self.challan = TdsChallan.pay(self.contract, JUNE, JUL7, self.bank, "00001", "0510002")

    def test_each_field_it_was_paid_with_stays_as_paid(self):
        other_bank = Account.objects.create(code="1020", name="Other bank", account_type=AccountType.ASSET,
                                            holds_money=True)
        for field, value in (("challan_number", "00002"), ("bsr_code", "0510308"), ("tan", "MUMA99999Z"),
                             ("form", "Challan ITNS 280"), ("section_code", "194J"), ("section", self.goods),
                             ("journal_entry", JournalEntry.objects.create(date=JUL7)), ("month", JULY),
                             ("date", AUG7), ("bank_account", other_bank), ("amount", Decimal("800.00"))):
            with self.subTest(field=field):
                challan = TdsChallan.objects.get(pk=self.challan.pk)
                setattr(challan, field, value)
                with self.assertRaisesMessage(ValidationError, "0510002/00001 194C is kept as it was made, and this "
                                                               "would change its"):
                    challan.save()
        stored = TdsChallan.objects.get(pk=self.challan.pk)
        self.assertEqual((stored.challan_number, stored.bsr_code, stored.amount, stored.journal_entry_id),
                         ("00001", "0510002", Decimal("700.00"), self.challan.journal_entry_id))
        # Saved as it stands, read again or as it was made, it is not refused: nothing it was paid with moved.
        stored.save()
        self.challan.save()

    def test_its_void_is_written_once_and_never_undone_or_moved(self):
        self.challan.void()
        reversal = TdsChallan.objects.get(pk=self.challan.pk).voided_entry_id
        for value in (None, JournalEntry.objects.create(date=JUL7)):
            with self.subTest(voided_entry=value):
                challan = TdsChallan.objects.get(pk=self.challan.pk)
                challan.voided_entry = value
                with self.assertRaisesMessage(ValidationError, "0510002/00001 194C's voided entry is recorded, "
                                                               "and a correction stands: it is not undone or moved"):
                    challan.save()
        self.assertEqual(TdsChallan.objects.get(pk=self.challan.pk).voided_entry_id, reversal)
        # Owed again and waiting: the bank paid nothing, so the deduction reads as unpaid and waits for a challan.
        self.assertEqual((self.balance(self.bank), self.balance(self.tds_payable)),
                         (Decimal("0.00"), Decimal("-700.00")))
        self.assertFalse(TdsDeduction.objects.get().is_paid_over())
        self.assertEqual(TdsChallan.pay(self.contract, JUNE, JUL7, self.bank, "00001", "0510002").amount,
                         Decimal("700.00"))


class WhatTheBankPaidTests(TdsTestCase):
    """
    O634: a challan records what the bank paid, as its counterfoil shows it, not what waits when it is typed in.
    June's 700 (a bill of 10 June, booked on 5 July) was paid at the bank on 7 July; a bill of 25 June posted on 8
    July deducts 800 more. Typed in on the 9th as all that waited, the challan paid 1,500 over in the books where
    the bank paid 700, and the quarter's return claimed the 800 under a CIN that never paid it.
    """

    def setUp(self):
        super().setUp()
        self.loom = self.contractor(pan="AAACL1234F")
        self.june = self.booked(self.bill("35000", vendor=self.loom), datetime.datetime(2026, 7, 5, 11))  # 700

    def booked(self, bill, moment):
        bill.deduct_tds()
        TdsDeduction.objects.filter(bill=bill).update(created_at=timezone.make_aware(moment))
        return bill

    def pay(self, amount, serial="00001"):
        return TdsChallan.pay(self.contract, JUNE, JUL7, self.bank, serial, "0510002", amount=Decimal(amount))

    def late_bill(self):
        return self.booked(self.bill("40000", day=datetime.date(2026, 6, 25), vendor=self.loom),
                           datetime.datetime(2026, 7, 8, 11))  # 800, after the bank paid

    def test_the_counterfoil_that_is_all_that_waits_pays_it_all(self):
        self.assertEqual(self.pay("700.00").amount, Decimal("700.00"))

    def test_a_bill_booked_after_the_bank_paid_waits_for_the_next_challan(self):
        late = self.late_bill()
        self.assertEqual(self.pay("700.00").amount, Decimal("700.00"))
        self.assertEqual(self.balance(self.bank), Decimal("-700.00"))
        waiting = TdsDeduction.objects.get(bill=late)
        self.assertEqual((waiting.amount, waiting.challan), (Decimal("800.00"), None))

    def test_a_counterfoil_that_is_neither_is_refused_naming_the_rows(self):
        self.late_bill()
        with self.assertRaises(ValidationError) as refused:
            self.pay("650.00")
        said = " ".join(refused.exception.messages)
        self.assertIn("The counterfoil says 650 was paid; what is deducted under 194C in June 2026 comes to 1500, and "
                      "what was booked by 07 Jul 2026 to 700:", said)
        self.assertIn("194C 800.00 on BILL-2026-00002 V-C - Loom Fitters, booked 08 Jul 2026", said)
        self.assertEqual((TdsChallan.objects.count(), self.balance(self.bank)), (0, Decimal("0")))

    def test_the_screen_asks_what_the_counterfoil_says(self):
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("ap")
        user.groups.add(Group.objects.get(name="AP Manager"))
        client = APIClient()
        client.force_authenticate(user)
        challan = {"section": self.contract.pk, "month": "2026-06-01", "date": "2026-07-07",
                   "bank_account": self.bank.pk, "challan_number": "00001", "bsr_code": "0510002"}
        unsaid = client.post("/api/purchasing/tds-challans/pay/", challan, format="json")
        self.assertEqual(unsaid.status_code, 400)
        self.assertIn("amount", unsaid.json())
        paid = client.post("/api/purchasing/tds-challans/pay/", {**challan, "amount": "700.00"}, format="json")
        self.assertEqual((paid.status_code, paid.json()["amount"]), (201, "700.00"), paid.content)
