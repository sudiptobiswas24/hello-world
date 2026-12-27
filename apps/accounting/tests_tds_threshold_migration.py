"""
L14: the migration that dates the TDS thresholds. Every rate row takes its section's thresholds as they stood
when it ran, because until then every bill was worked at the section's figures whatever its day.
194C (30,000 a bill, 1,00,000 a year) with rows from 1 Apr 2000 and 1 Apr 2026 takes 30,000 and 1,00,000 on
both; 194Q (no single threshold, 50,00,000 a year) takes None and 50,00,000.
"""

import datetime
from decimal import Decimal

from django.test import TransactionTestCase, tag


@tag("migration")
class ThresholdsCarriedOntoEveryRateRowTests(TransactionTestCase):
    before = [("accounting", "0053_balance_confirmations")]
    after = [("accounting", "0054_tds_thresholds_dated")]

    def test_each_row_takes_its_sections_thresholds(self):
        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        apps = executor.loader.project_state(self.before).apps
        section = apps.get_model("accounting", "TdsSection")
        rate = apps.get_model("accounting", "TdsRate")
        contract = section.objects.create(code="194C", name="Contractors", mode="whole",
                                          single_threshold=Decimal("30000"), annual_threshold=Decimal("100000"))
        goods = section.objects.create(code="194Q", name="Goods", mode="excess", single_threshold=None,
                                       annual_threshold=Decimal("5000000"))
        for day in (datetime.date(2000, 4, 1), datetime.date(2026, 4, 1)):
            rate.objects.create(section=contract, applies_from=day, rate_percent=Decimal("2"),
                                no_pan_rate_percent=Decimal("20"))
        rate.objects.create(section=goods, applies_from=datetime.date(2021, 7, 1), rate_percent=Decimal("0.1"),
                            no_pan_rate_percent=Decimal("5"))

        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        apps = executor.loader.project_state(self.after).apps
        rows = apps.get_model("accounting", "TdsRate").objects.order_by("section__code", "applies_from")
        self.assertEqual([(row.section.code, row.applies_from, row.single_threshold, row.annual_threshold)
                          for row in rows],
                         [("194C", datetime.date(2000, 4, 1), Decimal("30000.00"), Decimal("100000.00")),
                          ("194C", datetime.date(2026, 4, 1), Decimal("30000.00"), Decimal("100000.00")),
                          ("194Q", datetime.date(2021, 7, 1), None, Decimal("5000000.00"))])
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
