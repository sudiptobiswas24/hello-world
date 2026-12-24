"""
A period does not close with TDS deducted in it past its deposit day and not deposited (purchasing/tds.py,
tds_deposited). A contractor's bill of 35,000 on 10 June deducts 700 under 194C (the scenario table in tests_tds.py),
due by 7 July; March's is due by 30 April.
"""

import datetime
from unittest import mock

from django.core.exceptions import ValidationError

from apps.accounting.models import AccountingPeriod

from .models import TdsChallan
from .tds import deposit_due
from .tests_tds import DAY, TdsTestCase


class TdsDepositedBeforeTheCloseTests(TdsTestCase):
    def setUp(self):
        super().setUp()
        self.june = AccountingPeriod.objects.create(name="Jun 2026", start_date=datetime.date(2026, 6, 1),
                                                    end_date=datetime.date(2026, 6, 30))

    def test_undeposited_refuses_deposited_closes_and_a_void_puts_it_back(self):
        self.bill("35000", vendor=self.contractor(pan="AAAPL1234C")).deduct_tds()
        with self.assertRaisesMessage(ValidationError, "TDS deducted in it is past its deposit day and not "
                                                       "deposited: 194C 700 due 07 Jul 2026."):
            self.june.close()
        challan = TdsChallan.pay(self.contract, DAY, DAY, self.bank, "00042", "0510308")
        self.june.close()
        self.june.reopen()
        challan.void()
        with self.assertRaisesMessage(ValidationError, "194C 700"):
            self.june.close()

    def test_a_reversed_deduction_owes_nothing(self):
        deduction = self.bill("35000", vendor=self.contractor(pan="AAAPL1234C")).deduct_tds()
        deduction.reverse()
        self.june.close()

    def test_july_is_not_asked_for_junes(self):
        self.bill("35000", vendor=self.contractor(pan="AAAPL1234C")).deduct_tds()
        AccountingPeriod.objects.create(name="Jul 2026", start_date=datetime.date(2026, 7, 1),
                                        end_date=datetime.date(2026, 7, 31)).close()

    def test_not_yet_due_it_does_not_hold_the_close(self):
        self.bill("35000", vendor=self.contractor(pan="AAAPL1234C")).deduct_tds()
        with mock.patch("django.utils.timezone.localdate", return_value=datetime.date(2026, 7, 7)):
            self.june.close()

    def test_the_deposit_days(self):
        self.assertEqual(deposit_due(datetime.date(2026, 6, 10)), datetime.date(2026, 7, 7))
        self.assertEqual(deposit_due(datetime.date(2026, 12, 31)), datetime.date(2027, 1, 7))
        self.assertEqual(deposit_due(datetime.date(2027, 3, 31)), datetime.date(2027, 4, 30))
