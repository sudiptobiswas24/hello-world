"""Finding 9, confirmed and not committed: the residual a bill or go-live row leaves empty (outside w3-acct's files)."""

import datetime
from decimal import Decimal

from .tests_schedule_ii import ScheduleIIFixture

D = datetime.date


class TheCategorysResidualReachesTheBillTests(ScheduleIIFixture):
    def test_f9_a_machine_capitalised_from_its_bill_with_no_residual_typed_takes_five_per_cent(self):
        line = self.bought("120000", D(2026, 4, 1))
        [asset] = line.capitalise_as_asset(self.category)
        self.assertEqual(asset.salvage_value, Decimal("6000.00"))

    def test_f9_over_the_api_too(self):
        line = self.bought("120000", D(2026, 4, 1))
        made = self.as_role("Controller").post(f"/api/purchasing/bills/{line.bill_id}/capitalise/",
                                               {"line": line.pk, "category": self.category.pk}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.json()[0]["salvage_value"], "6000.00")
