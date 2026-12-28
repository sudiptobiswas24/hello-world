"""
A delivery with two lines of one order line (O646).

Posting held each line alone against what had posted before it, never the
two together, so two lines of 6 typed in on an order of 10 shipped 12. An
invoice adds its lines up per order line; a delivery now does too. The
goods receipt's mirror is purchasing's tests_two_lines_of_one_order_line.

The numbers are worked apart from the code in calc_g76/calc_o643_o646.py.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from .models import Delivery, DeliveryLine
from .tests_base import SalesTestCase


class ADeliveryShipsNoMoreOfAnOrderLineOnTwoLinesTests(SalesTestCase):
    def two_lines(self, quantity):
        sold = self.make_order("10", "100")
        line = sold.lines.get()
        delivery = Delivery.objects.create(sales_order=sold, delivery_date=datetime.date(2026, 3, 3))
        for _ in range(2):
            DeliveryLine.objects.create(delivery=delivery, order_line=line, warehouse=self.warehouse,
                                        quantity_shipped=Decimal(quantity))
        return line, delivery

    def test_two_lines_together_past_the_order_are_refused(self):
        line, delivery = self.two_lines("6")
        with self.assertRaisesMessage(ValidationError, "Shipping 12.0000 of"):
            delivery.post()
        self.assertEqual((line.quantity_shipped(), self.item.on_hand_at(self.warehouse)),
                         (Decimal("0"), Decimal("500")))

    def test_two_lines_within_the_order_ship(self):
        line, delivery = self.two_lines("5")
        delivery.post()
        self.assertEqual((line.quantity_shipped(), self.item.on_hand_at(self.warehouse)),
                         (Decimal("10"), Decimal("490")))
