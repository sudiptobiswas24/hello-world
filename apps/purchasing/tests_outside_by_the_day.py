"""
A vendor's work booked back by a goods receipt is asked by the day it came (O659), on the step's challans.

The coating step of a 1,000 kg run goes out on a challan of 1 June. A receipt of the coated tape dated 22 May
was taken, since it was no more than the challan sent; it is refused now, through the screen's Post as the
warehouse posts it, and the same receipt dated 1 June is taken.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.models import Party
from apps.manufacturing.jobwork import JobWorkChallan, JobWorkLine

from . import tests_outside as outside
from .models import GoodsReceipt, GoodsReceiptLine

D = datetime.date


class WorkBookedBackByAReceiptIsAskedByTheDayTests(outside.OutsidePurchaseTestCase):
    def setUp(self):
        super().setUp()
        challan = JobWorkChallan.objects.create(job_worker=Party.objects.create(code="LAM", name="Laminator"),
                                                challan_date=D(2026, 6, 1))
        JobWorkLine.objects.create(challan=challan, operation=self.step, description="Tape for coating",
                                   hsn_code="63053300", quantity=Decimal("1000"), value=Decimal("95000"),
                                   tax_rate=Decimal("5"))
        challan.post()
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("warehouse")
        user.groups.add(Group.objects.get(name="Warehouse Staff"))
        self.client = APIClient()
        self.client.force_authenticate(user)

    def receipt(self, day):
        order, _line = self.purchase()
        order.confirm()
        receipt = GoodsReceipt.objects.create(purchase_order=order, receipt_date=day)
        GoodsReceiptLine.objects.create(receipt=receipt, order_line=order.lines.get(), warehouse=self.plant,
                                        quantity_received=Decimal("1000"))
        return self.client.post(f"/api/purchasing/goods-receipts/{receipt.pk}/post_receipt/", {}, format="json")

    def test_before_the_challan_went_out(self):
        response = self.receipt(D(2026, 5, 22))
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn(f"{self.step} had 0 out on challans on 2026-05-22, and with 1000 back on 2026-05-22 would "
                      "have had 1000 back by then.", response.content.decode())
        self.assertEqual(self.step.quantity_back(), Decimal("0"))

    def test_on_the_day_it_went_out(self):
        response = self.receipt(D(2026, 6, 1))
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.step.quantity_back(), Decimal("1000"))
