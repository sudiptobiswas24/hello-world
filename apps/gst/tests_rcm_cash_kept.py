"""
O635, the GST side: the cash challan (PMT-06) takes the one guard every challan takes
(accounting.challans.PaidChallan). Its fields were kept before; its void could be undone by a save, standing the
challan up again while its reversal and the credit it took back stood in the books. Its void is kept by core's
correction_stands, which keeps every model's (O637).
"""

import datetime
from decimal import Decimal as D

from django.core.exceptions import ValidationError

from apps.accounting.models import JournalEntry

from .reverse_charge import GstCashPayment
from .tests_rcm_cash import ReverseChargeCashTestCase


class ACashChallansVoidIsNotUndoneTests(ReverseChargeCashTestCase):
    def test_its_void_is_written_once_and_never_undone_or_moved(self):
        self.freight_bill()
        voided = self.pay()
        voided.void(on_date=datetime.date(2026, 10, 20))
        reversal = GstCashPayment.objects.get(pk=voided.pk).voided_entry_id
        for value in (None, JournalEntry.objects.create(date=datetime.date(2026, 10, 20))):
            with self.subTest(voided_entry=value):
                payment = GstCashPayment.objects.get(pk=voided.pk)
                payment.voided_entry = value
                with self.assertRaisesMessage(ValidationError, "CPIN 12345678901234's voided entry is recorded, "
                                                               "and a correction stands"):
                    payment.save()
        self.assertEqual(GstCashPayment.objects.get(pk=voided.pk).voided_entry_id, reversal)
        # Owed again: the tax back in its reverse-charge account, the bank and the cash ledger as before the challan.
        self.assertEqual((self.ledger("2291"), self.ledger("1010"), self.ledger("1395")),
                         (D("500.00"), D("0.00"), D("0.00")))
        self.assertFalse(GstCashPayment.objects.filter(voided_entry__isnull=True).exists())
