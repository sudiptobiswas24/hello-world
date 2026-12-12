"""
O639, the mechanical half of shared rule D (core.models.kept_as_made): a model that records a correction and
keeps nothing it recorded (no save() of its own, and no WRITTEN_AFTER naming what its methods write after it is
made) is reported, so a new one is asked about when it is added, not found by the next probe; and a name in
WRITTEN_AFTER or WRITTEN_AGAIN that frees nothing is reported too. The rule itself is proven where each record is
made: tests_station_records_kept.py, tests_station_figures_kept.py, tests_restatement_made_kept.py,
tests_tds_booked_kept.py, tests_price_variation_billed_kept.py, the challans' tests, and for the four this check
found when it was written, assets' tests_kept_as_made.py, tests_transfer_step_kept.py and tests_landed_kept.py.
"""
from unittest import mock

from django.apps import apps
from django.test import SimpleTestCase

from .management.commands.audit_invariants import OUR_APPS, Command


def reported():
    return sorted(detail.split(" ")[0] for _, detail in Command().corrections_kept_by_nothing(list(OUR_APPS)))


class EveryRecordWithACorrectionKeepsWhatItRecordedTests(SimpleTestCase):
    def test_none_is_kept_by_nothing(self):
        self.assertEqual(reported(), [])

    def test_a_record_that_names_nothing_written_after_is_reported(self):
        load = apps.get_model("manufacturing", "TapeLoad")
        with mock.patch.object(load, "WRITTEN_AFTER", None):
            self.assertEqual(reported(), ["manufacturing.TapeLoad"])

    def test_a_name_that_frees_nothing_is_reported(self):
        tds = apps.get_model("sales", "CustomerTds")
        with mock.patch.object(tds, "WRITTEN_AFTER", (*tds.WRITTEN_AFTER, "certificat")), \
                mock.patch.object(tds, "WRITTEN_AGAIN", {**tds.WRITTEN_AGAIN, "amount": "not written after at all"}):
            self.assertEqual(reported(), ["sales.CustomerTds.WRITTEN_AFTER", "sales.CustomerTds.WRITTEN_AGAIN"])
