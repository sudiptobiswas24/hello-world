"""
The job view of a run whose output comes off its loom as rolls weighed at the station: the plant's normal booking,
with no step count typed anywhere (review of the job view; probe calc_review_w2-mfg/probe_jobs.py).
"""

from decimal import Decimal

from .job_view import run_progress
from .tests_station import StationTestCase


class ARollWeighedAtTheLoomTests(StationTestCase):
    def test_a_roll_weighed_off_the_only_step_is_what_came_off_it(self):
        self.weigh()
        self.run.refresh_from_db()
        progress = run_progress(self.run)
        self.assertEqual((progress["made"], progress["stage"]), (Decimal("104.4000"), "10 Weave"))
        self.assertEqual([(stage["name"], stage["completed"]) for stage in progress["stages"]],
                         [("Weave", Decimal("104.4000"))])
