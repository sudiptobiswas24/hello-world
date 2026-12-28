"""
L14's carry of the GST figures the code held as constants into dated rows, each from the day its source sets,
confirmed: gst 0019 until the squash of 2026, gst 0003_squashed_2026_special since (O879). Run through that migration
back and forth (squash review SQ1): back past it, no row; forward, the thirteen rows of statutory/gst_figures.csv as
it stood (interest 18% from 1 Jul 2017, s.50(1); the GSTR-3B late fee ceilings of 5,000 until Notification
19/2021-CT, then 1,000 / 2,500 / 5,000 and 250 for a nil return from 1 Jul 2021; the e-invoice's 30 days for 100
crore from 1 Nov 2023, then 10 crore from 1 Apr 2025); back again, none; forward again, the same thirteen.
"""

import datetime
from decimal import Decimal

from django.test import tag

from apps.core.tests_squash_guard import ThroughTheSquashCase

D = datetime.date


@tag("migration")
class FiguresCarriedAsDatedRowsTests(ThroughTheSquashCase):
    def test_carried_from_their_days_and_taken_back(self):
        def figures(apps):
            rows = apps.get_model("gst", "GstFigure").objects.order_by("kind", "applies_from")
            return [(kind, since, value, confirmed is not None) for kind, since, value, confirmed
                    in rows.values_list("kind", "applies_from", "value", "confirmed_on")]

        before, carried, again, restored = self.through(("gst", "0002_squashed_2026_links"), figures)
        self.assertEqual((before, again, restored), ([], [], carried))
        self.assertEqual(carried, [
            ("einvoice_report_days", D(2023, 11, 1), Decimal("30.0000"), True),
            ("einvoice_report_turnover", D(2023, 11, 1), Decimal("1000000000.0000"), True),
            ("einvoice_report_turnover", D(2025, 4, 1), Decimal("100000000.0000"), True),
            ("interest_percent", D(2017, 7, 1), Decimal("18.0000"), True),
            ("late_fee_ceiling_1_5", D(2017, 7, 1), Decimal("5000.0000"), True),
            ("late_fee_ceiling_1_5", D(2021, 7, 1), Decimal("1000.0000"), True),
            ("late_fee_ceiling_5", D(2017, 7, 1), Decimal("5000.0000"), True),
            ("late_fee_ceiling_5", D(2021, 7, 1), Decimal("2500.0000"), True),
            ("late_fee_ceiling_above", D(2017, 7, 1), Decimal("5000.0000"), True),
            ("late_fee_per_day", D(2017, 7, 1), Decimal("25.0000"), True),
            ("nil_late_fee_ceiling", D(2017, 7, 1), Decimal("5000.0000"), True),
            ("nil_late_fee_ceiling", D(2021, 7, 1), Decimal("250.0000"), True),
            ("nil_late_fee_per_day", D(2017, 7, 1), Decimal("10.0000"), True),
        ])
