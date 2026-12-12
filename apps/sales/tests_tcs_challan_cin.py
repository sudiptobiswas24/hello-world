"""O633, the TCS side: one challan, known by its CIN, is recorded once, whether as a TCS or a TDS challan."""

import datetime
from decimal import Decimal as D

from django.core.exceptions import ValidationError

from apps.accounting.challans import CHALLAN_MODELS
from apps.accounting.models import Account, AccountType, JournalEntry, TdsSection

from .tcs import TcsChallan
from .tests_tcs import TcsTestCase

SEPTEMBER, OCT5 = datetime.date(2026, 9, 1), datetime.date(2026, 10, 5)


class OneChallanIsRecordedOnceTests(TcsTestCase):
    def pay(self, serial):
        return TcsChallan.pay(self.section, SEPTEMBER, OCT5, self.bank, serial, "0510308")

    def test_a_challan_entered_again_pays_nothing_over(self):
        self.t1()  # 10 September: 1,062 collected
        self.assertEqual(self.pay("00123").amount, D("1062.00"))
        self.t1()  # another, posted after the challan
        with self.assertRaisesMessage(ValidationError, "Challan 0510308/00123 of 05 Oct 2026 is recorded already, "
                                                       "paying TCS under 206C(1) over: 1062.00."):
            self.pay("00123")
        self.assertEqual(self.ledger("2290"), D("1062.00"))
        self.assertEqual(self.pay("00124").amount, D("1062.00"))
        self.assertEqual(self.ledger("2290"), D("0"))

    def test_a_tds_challan_holds_its_cin_against_a_tcs_one(self):
        # The TDS challan is the purchasing side's, which sales does not import: it is the model registered for TDS.
        (tds_challan,) = [model for model, tax in CHALLAN_MODELS if tax == "TDS"]
        payable = Account.objects.create(code="2250", name="TDS payable", account_type=AccountType.LIABILITY)
        contract = TdsSection.objects.create(code="194C", name="Contractors", mode="whole",
                                             single_threshold=D("30000"), annual_threshold=D("100000"),
                                             payable_account=payable)
        tds_challan.objects.create(section=contract, month=SEPTEMBER, date=OCT5, bank_account=self.bank,
                                   challan_number="00123", bsr_code="0510308", amount=D("700.00"),
                                   journal_entry=JournalEntry.objects.create(date=OCT5))
        self.t1()
        with self.assertRaisesMessage(ValidationError, "is recorded already, paying TDS under 194C over: 700.00."):
            self.pay("00123")
        self.assertFalse(TcsChallan.objects.exists())


class APaidChallanKeepsWhatItWasPaidWithTests(TcsTestCase):
    """O635, the TCS side: the challan takes the one guard the TDS and GST cash challans take."""

    def test_its_cin_stays_and_its_void_is_not_undone(self):
        self.t1()  # 10 September: 1,062 collected
        challan = TcsChallan.pay(self.section, SEPTEMBER, OCT5, self.bank, "00123", "0510308")
        challan.challan_number = "00124"
        with self.assertRaisesMessage(ValidationError, "0510308/00123 206C(1) is kept as it was made, and this "
                                                       "would change its challan number: a wrong one is voided"):
            challan.save()
        TcsChallan.objects.get(pk=challan.pk).void()
        challan = TcsChallan.objects.get(pk=challan.pk)
        challan.voided_entry = None
        with self.assertRaisesMessage(ValidationError, "0510308/00123 206C(1)'s voided entry is recorded, and a "
                                                       "correction stands"):
            challan.save()
        self.assertEqual(self.ledger("2290"), D("1062.00"))
        self.assertFalse(TcsChallan.objects.filter(voided_entry__isnull=True).exists())
