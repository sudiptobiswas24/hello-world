"""
The demo's wave 2 manufacturing (apps/web/demo_mfg.py), with the figures it should come to
(/home/user/work/calc_w2-mfg/c_analysis.py):

- LOOM-05's five rolls yesterday, on the day shift, are 437.30 kg net against that shift's 520 kg target: 84.10%.
- STITCH-1's 1,000 sacks against 16,000 a shift: 6.25%.
- The looms' rise from next week has not come into force, so the planner may still take it back.
- CYL-ATTA-2's life counts from its re-engraving twenty days ago; CYL-ATTA-1's, whose re-engraving was voided, from
  when it was bought.
"""

import datetime
from decimal import Decimal
from io import StringIO

from django.test import TestCase
from django.utils import timezone

from apps.web.tests_load_demo import load

from .targets import ProductionTarget, daily_against_target
from .tooling import Tool


class TheDemoShowsTargetsAndAReEngravingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        load(password="Trial-2026", stdout=StringIO(), stderr=StringIO())

    def test_yesterday_against_the_target(self):
        rows = {(row["machine"], row["shift"]): row
                for row in daily_against_target(timezone.localdate() - datetime.timedelta(days=1))}
        loom = rows[("LOOM-05", "A")]
        self.assertEqual((loom["made"], loom["target"], loom["attainment_percent"], loom["operators"]),
                         (Decimal("437.30"), Decimal("520"), Decimal("84.10"), "Lakshmi Rao"))
        self.assertEqual(loom["stage"], "Weaving")
        stitch = rows[("STITCH-1", "A")]
        self.assertEqual((stitch["made"], stitch["target"], stitch["attainment_percent"]),
                         (Decimal("1000"), Decimal("16000"), Decimal("6.25")))

    def test_the_rise_to_come_is_still_the_planners_to_take_back(self):
        coming = ProductionTarget.objects.get(work_centre__code="LOOM", valid_from__gt=timezone.localdate())
        self.assertEqual(coming.quantity, Decimal("500"))

    def test_a_cylinders_life_from_its_re_engraving_and_not_from_a_voided_one(self):
        today = timezone.localdate()
        second, first = Tool.objects.get(code="CYL-ATTA-2"), Tool.objects.get(code="CYL-ATTA-1")
        self.assertEqual(second.life_since(), today - datetime.timedelta(days=20))
        self.assertIsNone(first.life_since())  # never re-engraved: counted from the first engraving
        self.assertEqual(first.renewals.get().voided_reason,
                         "Entered against colour 1; the engraver's note is for colour 2")

    def test_the_floor_register_faults_and_photo_checks(self):
        """L11: LOOM-05 ending its warranty in 19 days, the tape line out of it, two faults, the weaving step's checks."""
        from .equipment import Equipment
        from .maintenance_requests import MaintenanceRequest
        from .routing import RoutingOperation, photo_checks_in

        today = timezone.localdate()
        self.assertEqual(Equipment.objects.get(code="EQ-LOOM-05").warranty_on(today), ("ending", 19))
        self.assertEqual(Equipment.objects.get(code="EQ-EXT-1").warranty_on(today)[0], "out")
        states = {row.machine.code: (row.state().value, row.raised_by.party.name, row.machine_stopped)
                  for row in MaintenanceRequest.objects.all()}
        self.assertEqual(states, {"LOOM-03": ("open", "Lakshmi Rao", False),
                                  "STITCH-1": ("in_hand", "Ganesh More", True)})
        weave = RoutingOperation.objects.get(routing__code="R-FAB", sequence=10)
        self.assertEqual(photo_checks_in(weave.photo_checks), ["First metre against the standard", "Selvedge, both edges"])
