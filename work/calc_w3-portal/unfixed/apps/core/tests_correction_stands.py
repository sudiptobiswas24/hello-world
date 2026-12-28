"""
O637, the mechanical half of shared rule C (core.models.correction_stands): a field named as a correction (a day,
a moment, or what made it) that the rule does not keep is reported, so a new one is asked about when it is added,
not found by the next audit; and an exemption a model declares that exempts nothing is reported too. The rule
itself is proven where each correction is made: tests_*_kept.py in sales, gst, accounting, purchasing, inventory
and manufacturing, and the challans' tests.
"""
from unittest import mock

from django.apps import apps
from django.test import SimpleTestCase

from . import models as core_models
from .management.commands.audit_invariants import OUR_APPS, Command


def reported():
    return sorted(detail.split(" ")[0] for _, detail in Command().corrections_outside_the_rule(list(OUR_APPS)))


class EveryCorrectionIsKeptByTheRuleTests(SimpleTestCase):
    def test_every_field_named_as_a_correction_is_kept(self):
        self.assertEqual(reported(), [])

    def test_a_correction_left_out_of_the_rule_is_reported(self):
        with mock.patch.object(core_models, "CORRECTIONS", core_models.CORRECTIONS - {"cancelled_on"}):
            self.assertEqual(reported(), ["gst.PaymentVoucher.cancelled_on", "gst.SelfInvoice.cancelled_on"])

    def test_an_exemption_that_exempts_nothing_is_reported(self):
        claim = apps.get_model("hr", "ExpenseClaim")
        stale = {**claim.CORRECTIONS_TAKEN_BACK, "paid_on": "not a correction at all"}
        with mock.patch.object(claim, "CORRECTIONS_TAKEN_BACK", stale):
            self.assertEqual(reported(), ["hr.ExpenseClaim.CORRECTIONS_TAKEN_BACK"])
