"""
O638: a figure taken at the station, a contractor's tape count or a loom's waste, is not edited and not deleted,
as VoidedMeasurement always said: it is voided with a supervisor's PIN and taken again. Nothing kept that: a
count's kg took any save and a delete, and the morning's tape balance read whatever was left.
"""
from decimal import Decimal

from django.core.exceptions import ValidationError

from .station import LoomWaste, TapeCount
from .tests_orders import TODAY
from .tests_station_report import ReportTestCase


class AStationFigureStandsAsTakenTests(ReportTestCase):
    def test_a_count_is_not_edited_or_deleted_but_voided_once_and_counted_again(self):
        taken = TapeCount.objects.get(shift_date=TODAY)
        taken.kg = Decimal("300")
        with self.assertRaisesMessage(ValidationError, "is kept as it was made, and this would change its kg: a "
                                                       "wrong one is voided with a supervisor's PIN and taken again"):
            taken.save()
        with self.assertRaisesMessage(ValidationError, "is kept as it was made: not deleted, but voided with a "
                                                       "supervisor's PIN"):
            TapeCount.objects.get(shift_date=TODAY).delete()
        self.assertEqual(TapeCount.objects.get(shift_date=TODAY).kg, Decimal("395.000"))
        TapeCount.objects.get(shift_date=TODAY).void(self.supervisor, self.operator, self.station)
        voided = TapeCount.objects.get(shift_date=TODAY)
        voided.voided_by = self.operator
        with self.assertRaisesMessage(ValidationError, "voided by is recorded, and a correction stands"):
            voided.save(update_fields=["voided_by", "updated_at"])
        self.count(TODAY, "400")
        self.assertEqual(TapeCount.objects.get(shift_date=TODAY, voided_at__isnull=True).kg, Decimal("400.000"))

    def test_a_waste_weighed_is_not_edited_or_deleted(self):
        weighed = LoomWaste.objects.get(shift_date=TODAY)
        weighed.kg = Decimal("1")
        with self.assertRaisesMessage(ValidationError, "is kept as it was made, and this would change its kg"):
            weighed.save()
        with self.assertRaisesMessage(ValidationError, "is kept as it was made: not deleted"):
            LoomWaste.objects.get(shift_date=TODAY).delete()
        self.assertEqual(LoomWaste.objects.get(shift_date=TODAY).kg, Decimal("10.000"))
