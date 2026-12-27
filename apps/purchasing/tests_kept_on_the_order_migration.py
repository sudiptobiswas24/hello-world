"""
Purchasing 0112 (O825) gives orders made before it the fact they now keep: a confirmed order the rate the table
gives its day (1 in the base currency). A draft keeps no rate. Not run in the builder's lane (a
migration test takes minutes); the gate's migration lane runs it.
"""

import datetime
from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase, tag

from apps.e2e.tests_races import fixture

BEFORE, AFTER = ("purchasing", "0111_obligation_rules_loaded"), ("purchasing", "0112_purchase_order_keeps_its_rate")


@tag("migration")
class WhatAnOrderKeepsComesThroughTests(TransactionTestCase):
    def setUp(self):
        from .tests_consignment import ConsignmentTestCase

        self.made = fixture(self, ConsignmentTestCase)

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
        super().tearDown()

    def test_a_confirmed_order_takes_its_days_rate(self):
        from apps.core.models import Currency, ExchangeRate

        from .models import PurchaseOrder, PurchaseOrderLine, draw_consignment

        made = self.made
        ordinary, _receipt = made.deliver("1000")
        drawn, _bill = draw_consignment(made.item, made.store, made.warehouse, Decimal("500"), made.payable,
                                        unit_price=Decimal("80.00"), on_date=datetime.date(2026, 2, 2))
        eur = Currency.objects.create(code="EUR", name="Euro")
        ExchangeRate.objects.create(currency=eur, rate=Decimal("90.00"), valid_from=datetime.date(2026, 3, 1))
        ExchangeRate.objects.create(currency=eur, rate=Decimal("91.50"), valid_from=datetime.date(2026, 3, 10))
        foreign = PurchaseOrder.objects.create(vendor=made.vendor, order_date=datetime.date(2026, 3, 5), currency=eur)
        PurchaseOrderLine.objects.create(order=foreign, item=made.item, uom=made.uom, quantity=Decimal("10"),
                                         unit_price=Decimal("2"))
        foreign.confirm()
        draft = PurchaseOrder.objects.create(vendor=made.vendor, order_date=datetime.date(2026, 3, 5), currency=eur)

        executor = MigrationExecutor(connection)
        executor.migrate([BEFORE])
        MigrationExecutor(connection).migrate([AFTER])
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

        kept = dict(PurchaseOrder.objects.values_list("pk", "exchange_rate"))
        self.assertEqual((kept[ordinary.pk], kept[drawn.pk], kept[foreign.pk], kept[draft.pk]),
                         (Decimal("1"), Decimal("1"), Decimal("90.00"), None))
