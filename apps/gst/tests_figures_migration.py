"""
L14: the migration that carries the GST figures the code held as constants into dated rows, each from the day
its source sets, confirmed: interest 18% from 1 Jul 2017 (s.50(1)); the GSTR-3B late fee ceilings of 5,000
until Notification 19/2021-CT, then 1,000 / 2,500 / 5,000 and 250 for a nil return from 1 Jul 2021.
"""

import datetime
from decimal import Decimal

from django.test import TransactionTestCase, tag


@tag("migration")
class FiguresCarriedAsDatedRowsTests(TransactionTestCase):
    before = [("gst", "0018_credit_reversal_blocked_reverse_charge")]
    after = [("gst", "0019_dated_figures_and_rates")]

    def test_todays_figures_from_their_days(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        apps = executor.loader.project_state(self.after).apps
        figures = apps.get_model("gst", "GstFigure").objects
        self.assertEqual(
            list(figures.filter(kind__in=("interest_percent", "late_fee_ceiling_1_5", "nil_late_fee_ceiling"))
                 .order_by("kind", "applies_from").values_list("kind", "applies_from", "value")),
            [("interest_percent", datetime.date(2017, 7, 1), Decimal("18.0000")),
             ("late_fee_ceiling_1_5", datetime.date(2017, 7, 1), Decimal("5000.0000")),
             ("late_fee_ceiling_1_5", datetime.date(2021, 7, 1), Decimal("1000.0000")),
             ("nil_late_fee_ceiling", datetime.date(2017, 7, 1), Decimal("5000.0000")),
             ("nil_late_fee_ceiling", datetime.date(2021, 7, 1), Decimal("250.0000"))])
        self.assertFalse(figures.filter(confirmed_on__isnull=True).exists())
        self.assertIn("s.50(1)", figures.get(kind="interest_percent").authority)
        self.assertFalse(apps.get_model("gst", "GstRate").objects.exists())
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
