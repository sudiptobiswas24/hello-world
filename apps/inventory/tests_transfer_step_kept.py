"""
O639, found by the mechanical half of shared rule D: a hop of a transfer, the movements out and in it made, kept
nothing it recorded. Saved with another quantity it read that beside the two movements that moved the first, and
a cancellation reversed what the hop said rather than what moved. Core's kept_as_made keeps it; a hop is
reversed by a hop back the other way, which names it.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError

from .transfers import StockTransferStep
from .tests_transfers import TransferTestCase


class AHopIsKeptAsMovedTests(TransferTestCase):
    def test_its_quantity_stands_and_the_transfer_is_still_cancelled(self):
        self.stock("100", "5")
        move = self.transfer("30")
        move.post()
        step = StockTransferStep.objects.get(line__transfer=move)
        for update_fields in (None, ["quantity", "updated_at"]):
            with self.subTest(update_fields=update_fields):
                edited = StockTransferStep.objects.get(pk=step.pk)
                edited.quantity = Decimal("1")
                with self.assertRaisesMessage(ValidationError, "is kept as it was made, and this would change its "
                                                               "quantity"):
                    edited.save(update_fields=update_fields)
        with self.assertRaisesMessage(ValidationError, "is kept as it was made: not deleted"):
            StockTransferStep.objects.get(pk=step.pk).delete()
        self.assertEqual(StockTransferStep.objects.get(pk=step.pk).quantity, step.quantity)
        move.cancel()
        self.assertEqual((self.item.on_hand_at(self.north), self.item.on_hand_at(self.south)),
                         (Decimal("100"), Decimal("0")))
