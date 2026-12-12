"""
A salary transfer the bank sends back is returned on or after the day it was paid (O658).

The June run owes E1 12,000.00, E2 8,450.50 and E3 3,375.00, 23,825.50 in all, paid by the bank file on
5 July. E2's 8,450.50 came back by a receipt of 1 July, and return_transfer took it: net pay payable read
32,276.00 owed on 1 to 3 July. The statement's match refuses the same of a payment the bank took back.
Worked in calc_g81/calc_g81.py.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.accounting.models import JournalLine, PaymentDirection

from . import tests_pay_outputs as outputs
from .bank_file import SalaryTransfer, SalaryTransferFile

D = datetime.date


class AReturnedTransferIsDatedAsACorrectionTests(outputs.OutputsTestCase):
    def setUp(self):
        super().setUp()
        self.people = [self.employee(code) for code in ("E1", "E2", "E3")]
        for person, amount in zip(self.people, ("12000", "8450.50", "3375")):
            self.pay(person, self.salary, amount)
            self.banked(person)
        self.made = SalaryTransferFile.prepare(self.june())
        self.made.mark_paid(self.money(self.people[0].party, "23825.50", day=D(2026, 7, 5)))
        self.row = self.made.rows.get(payslip__employee=self.people[1])

    def receipt(self, day):
        return self.money(self.people[1].party, "8450.50", direction=PaymentDirection.RECEIPT, day=day)

    def owed_at(self, day):
        return sum((line.credit - line.debit for line in JournalLine.objects.filter(
            account=self.net_pay, entry__posted=True, entry__date__lte=day)), Decimal("0"))

    def refused(self, day, why):
        with self.assertRaisesMessage(ValidationError, f"{self.people[1]}'s transfer on {self.made} is not returned "
                                                       f"on {day}: {why}."):
            self.row.return_transfer(self.receipt(day))
        self.assertFalse(SalaryTransfer.objects.get(pk=self.row.pk).is_returned())

    def test_not_before_it_was_paid(self):
        self.refused(D(2026, 7, 1), "it was paid on 2026-07-05")

    def test_nor_on_a_day_to_come(self):
        self.refused(timezone.localdate() + datetime.timedelta(days=3), "that day has not come")

    def test_on_the_day_it_was_paid(self):
        self.row.return_transfer(self.receipt(D(2026, 7, 5)))
        self.assertEqual(self.owed_at(D(2026, 7, 3)), Decimal("23825.50"))
        self.assertEqual(self.owed_at(D(2026, 7, 5)), Decimal("8450.50"))

    def test_after_it(self):
        self.row.return_transfer(self.receipt(D(2026, 7, 10)))
        self.assertEqual(self.owed_at(D(2026, 7, 5)), Decimal("0.00"))
        self.assertEqual(self.owed_at(D(2026, 7, 10)), Decimal("8450.50"))

    def test_over_the_api_as_the_controller(self):
        client = self.as_role("Controller")
        receipt = self.receipt(D(2026, 7, 1))
        response = client.post(f"/api/hr/salary-files/{self.made.pk}/return_transfer/",
                               {"row": self.row.pk, "receipt": receipt.pk}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("is not returned on 2026-07-01: it was paid on 2026-07-05.", response.content.decode())
        # The receipt keyed on the wrong day is money booked to net pay payable all the same: voided, it is not.
        receipt.void(on_date=D(2026, 7, 1))
        receipt = self.receipt(D(2026, 7, 5))
        response = client.post(f"/api/hr/salary-files/{self.made.pk}/return_transfer/",
                               {"row": self.row.pk, "receipt": receipt.pk}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.owed_at(D(2026, 7, 5)), Decimal("8450.50"))
