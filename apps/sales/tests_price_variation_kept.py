"""
O637, the sales side: a price-variation bill cancelled while its invoice was a draft frees its deliveries. Saved
with its cancellation cleared it stood again, with no invoice behind it (cancel deleted the draft), and its lines
read its deliveries as billed: a bill raised again for the window found nothing to vary, and 264.00 was never
invoiced. Core's correction_stands refuses it.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError

from .price_variation import PriceVariationBill, bill_variation, rows_for
from .tests_price_variation import PriceVariationTestCase, before


class ACancelledVariationBillStaysCancelledTests(PriceVariationTestCase):
    def test_its_cancellation_is_not_undone_and_its_deliveries_stay_free(self):
        bill = self.march()
        bill.cancel()
        cancelled = PriceVariationBill.objects.get(pk=bill.pk).cancelled_at
        for update_fields in (None, ["cancelled_at"]):
            with self.subTest(update_fields=update_fields):
                standing = PriceVariationBill.objects.get(pk=bill.pk)
                standing.cancelled_at = None
                with self.assertRaisesMessage(ValidationError, "a correction stands"):
                    standing.save(update_fields=update_fields)
        self.assertEqual(PriceVariationBill.objects.get(pk=bill.pk).cancelled_at, cancelled)
        self.assertEqual(len(rows_for(self.order, before(30), before(1))), 3)
        again = bill_variation(self.order, before(30), before(1), self.ar)
        self.assertEqual(again.total(), Decimal("264.00"))
