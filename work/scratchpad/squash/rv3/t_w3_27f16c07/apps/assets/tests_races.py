"""
Two people at once on the assets module, on PostgreSQL (apps.e2e.tests_races's race(): SQLite serialises writers by
accident and proves nothing). Figures from calc_w3-acct/review_fix.py.
"""

import datetime
import unittest
from decimal import Decimal

from django.db import connection
from django.test import tag

from apps.e2e.tests_races import RaceCase, race

from .schedule_ii import EXTRA_SHIFT, ShiftWorking
from .tests_schedule_ii import ScheduleIIFixture

D = datetime.date


@tag("race")
@unittest.skipUnless(connection.vendor == "postgresql", "races need PostgreSQL")
class ShiftRecordRaceTests(RaceCase):
    def setUp(self):
        from apps.accounting.models import Account, AccountType
        from apps.core.models import Party, PartyRole, PartyRoleAssignment

        from .management.commands.load_schedule_ii import load
        from .models import DepreciationMethod
        from .schedule_ii import CategoryLife, UsefulLifeClass
        from .tests import AssetTestCase, the_plants_day

        self.enterContext(the_plants_day(D(2027, 4, 15)))
        AssetTestCase.setUp(self)
        self.payable = Account.objects.create(code="2000", name="AP", account_type=AccountType.LIABILITY)
        self.expense = Account.objects.create(code="5000", name="Purchases", account_type=AccountType.EXPENSE)
        self.vendor = Party.objects.create(code="V-1", name="Supplier", default_currency=self.usd)
        PartyRoleAssignment.objects.create(party=self.vendor, role=PartyRole.VENDOR)
        load()
        self.category.method = DepreciationMethod.SCHEDULE_II_SLM
        self.category.life_class = UsefulLifeClass.objects.get(code="PM-GEN")
        self.category.save()
        CategoryLife.objects.create(category=self.category, applies_from=D(2012, 4, 1), life_months=180)

    bought, capitalised, in_service = ScheduleIIFixture.bought, ScheduleIIFixture.capitalised, ScheduleIIFixture.in_service

    def test_the_same_days_keyed_twice_at_once_are_kept_once(self):
        """The overlap is asked under the machine's lock: asked before it, both clerks' spans were kept."""
        asset = self.in_service("120000", D(2026, 4, 15), "6000")

        def key():
            ShiftWorking.objects.create(asset_id=asset.pk, from_date=D(2027, 1, 1), to_date=D(2027, 1, 31), shifts=2)

        self.once(race(ShiftWorking, key, key))
        self.assertEqual(ShiftWorking.objects.filter(asset=asset).count(), 1)
        asset.refresh_from_db()
        asset.depreciate(through=D(2027, 1, 31))
        # 1,14,000 x 15.5 / (31 x 180), charged once.
        self.assertEqual(list(asset.depreciation_entries.filter(kind=EXTRA_SHIFT).values_list("amount", flat=True)),
                         [Decimal("316.67")])
