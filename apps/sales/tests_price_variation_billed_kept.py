"""
O639, a price-variation bill as it was raised: its order and its window are what its lines varied and its
invoice billed. It had no guard of its own: saved with another window, it named days its lines never varied, and
the deliveries it did vary read as billed for a window it no longer said. Core's kept_as_made keeps both, and
still lets its cancellation through.
"""
from django.core.exceptions import ValidationError

from .price_variation import PriceVariationBill
from .tests_price_variation import PriceVariationTestCase, before


class AVariationBillIsKeptAsRaisedTests(PriceVariationTestCase):
    def test_its_window_stands_and_it_is_still_cancelled(self):
        bill = self.march()
        for field, value in (("start", before(60)), ("end", before(2))):
            for update_fields in (None, [field, "updated_at"]):
                with self.subTest(field=field, update_fields=update_fields):
                    standing = PriceVariationBill.objects.get(pk=bill.pk)
                    setattr(standing, field, value)
                    with self.assertRaisesMessage(ValidationError, f"is kept as it was made, and this would change "
                                                                   f"its {field}"):
                        standing.save(update_fields=update_fields)
        with self.assertRaisesMessage(ValidationError, "is kept as it was made: not deleted"):
            PriceVariationBill.objects.get(pk=bill.pk).delete()
        kept = PriceVariationBill.objects.get(pk=bill.pk)
        self.assertEqual((kept.start, kept.end), (bill.start, bill.end))
        kept.cancel()
        self.assertIsNotNone(PriceVariationBill.objects.get(pk=bill.pk).cancelled_at)
