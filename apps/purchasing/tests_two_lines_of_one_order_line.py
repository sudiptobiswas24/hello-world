"""
A goods receipt with two lines of one order line (O646), the mirror of a
delivery's: each line was held alone against what had been received before
it, so two lines of 6 typed in on an order of 10 received 12. A bill adds
its lines up per order line; a receipt now does too.

The numbers are worked apart from the code in calc_g76/calc_o643_o646.py.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from .models import GoodsReceipt, GoodsReceiptLine
from .tests_lifecycle import PurchasingLifecycleTestCase


class AReceiptTakesNoMoreOfAnOrderLineOnTwoLinesTests(PurchasingLifecycleTestCase):
    def two_lines(self, quantity):
        bought = self.make_order("10", "5")
        line = bought.lines.get()
        receipt = GoodsReceipt.objects.create(purchase_order=bought, receipt_date=datetime.date(2026, 1, 5))
        for _ in range(2):
            GoodsReceiptLine.objects.create(receipt=receipt, order_line=line, warehouse=self.warehouse,
                                            quantity_received=Decimal(quantity))
        return line, receipt

    def test_two_lines_together_past_the_order_are_refused(self):
        line, receipt = self.two_lines("6")
        with self.assertRaisesMessage(ValidationError, "Receiving 12.0000 of"):
            receipt.post()
        self.assertEqual((line.quantity_received(), self.item.on_hand_at(self.warehouse)),
                         (Decimal("0"), Decimal("0")))

    def test_two_lines_within_the_order_are_received(self):
        line, receipt = self.two_lines("5")
        receipt.post()
        self.assertEqual((line.quantity_received(), self.item.on_hand_at(self.warehouse)),
                         (Decimal("10"), Decimal("10")))
