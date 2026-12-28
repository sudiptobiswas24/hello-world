"""
O637, the station: a doff withdrawn by a supervisor comes off the shelf with its inspection. The station records
had no save() of their own; saved with no withdrawal, a doff stood again while its lot held nothing. Core's
correction_stands refuses it, for every station record with a void.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError

from .station_tape import TapeDoff, void_doff
from .tests_station_tape import TapeTestCase


class AWithdrawnDoffStaysWithdrawnTests(TapeTestCase):
    def test_its_withdrawal_is_not_undone_and_its_lot_stays_off_the_shelf(self):
        doff = self.doff()
        void_doff(doff, self.tx, self.supervisor, self.operator, "Wrong line")
        withdrawn = TapeDoff.objects.get(pk=doff.pk).voided_at
        for update_fields in (None, ["voided_at"]):
            with self.subTest(update_fields=update_fields):
                standing = TapeDoff.objects.get(pk=doff.pk)
                standing.voided_at = None
                with self.assertRaisesMessage(ValidationError, "a correction stands"):
                    standing.save(update_fields=update_fields)
        self.assertEqual(TapeDoff.objects.get(pk=doff.pk).voided_at, withdrawn)
        self.assertEqual(doff.lot.on_hand_at(self.plant), Decimal("0"))
