"""
O733: purchasing 0105 adds each order line's receiving tolerance at the meaning it had before, nothing either way, so
no order already placed accepts more than it said; a tolerance agreed from here is written down on the lines placed
after it. A receipt posted before the truck's net was split keeps reading the whole net, one receipt a weighing as it
was.
"""

from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, tag

from apps.e2e.tests_races import fixture

BEFORE, AFTER = ("purchasing", "0104_requisition_line_from_indent"), ("purchasing", "0105_receiving_tolerance")


@tag("migration")
class LinesPlacedBeforeTheToleranceTests(TransactionTestCase):
    # Not serialized_rollback, as the other migration tests: the schema is put back to the latest instead.

    def setUp(self):
        from .tests_receiving_tolerance import ToleranceCase

        self.made = fixture(self, ToleranceCase)

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_an_order_placed_before_takes_nothing_either_way_and_a_posted_receipt_its_whole_net(self):
        from .models import GoodsReceipt, PurchaseOrderLine

        line = self.made.order("10000")
        weighed = self.made.receipt(line, "9940", self.made.weighing())
        self.assertEqual(line.receiving_tolerance_percent, Decimal("0.50"))

        MigrationExecutor(connection).migrate([BEFORE])
        MigrationExecutor(connection).migrate([AFTER])
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

        line = PurchaseOrderLine.objects.get(pk=line.pk)
        self.assertEqual((line.receiving_tolerance_percent, line.most_receivable()), (Decimal("0.00"), Decimal("10000")))
        weighed = GoodsReceipt.objects.get(pk=weighed.pk)
        self.assertIsNone(weighed.weighed_net_kg)
        self.assertEqual(weighed.share_of_the_weighing(), Decimal("9940.000"))
