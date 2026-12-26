"""
The ISI register counts a lot's bags by what production put into it, net of voids (review of L29; probe
calc_review_w2-mfg/probe_bis.py). Counted off the shelf's receipts, a voided output still counted, since its take-back
is an issue and not a negative receipt: bags could be marked that the lot no longer held, and the output could be
voided from under a marking, leaving the register reading more marked than made.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.inventory.models import Lot, MovementType, StockMovement, TrackingMode
from apps.quality.bis import BisLicence, IsiMarking, made

from .conversion import void_bags
from .tests_bag_counts import ConversionTestCase
from .tests_orders import TODAY, RunTestCase


class AVoidedOutputIsNotMadeTests(RunTestCase):
    def test_a_lot_made_and_voided_has_made_nothing(self):
        self.tape.tracking = TrackingMode.LOT
        self.tape.save()
        order = self.order("1000")
        order.release(TODAY)
        self.full_issue(order).post()
        lot = Lot.objects.create(item=self.tape, code="T-1")
        entry = self.produce(order, "1000", lot=lot)
        entry.post()
        self.assertEqual(made(lot), Decimal("1000"))
        entry.void(TODAY)
        self.assertEqual(sorted(StockMovement.objects.filter(lot=lot).values_list("movement_type", "quantity")),
                         [(MovementType.ISSUE, Decimal("-1000")), (MovementType.RECEIPT, Decimal("1000"))])
        self.assertEqual(made(lot), Decimal("0"))


class MarkedBagsAndTheirOutputTests(ConversionTestCase):
    def setUp(self):
        super().setUp()
        self.licence = BisLicence.objects.create(number="CM/L-7600012345", standard="IS 14968:2015",
                                                 valid_from=datetime.date(2026, 6, 1),
                                                 valid_to=datetime.date(2027, 5, 31))
        self.licence.set_items([self.bag])
        self.counted = self.count()  # 500 bags into BG-260601-D-C1-01
        self.lot = self.counted.inspection.lot

    def test_an_output_is_not_voided_from_under_its_marking(self):
        marking = IsiMarking.objects.create(licence=self.licence, lot=self.lot, marked_on=TODAY, bags=500)
        with self.assertRaisesMessage(ValidationError, "500 bags of lot BG-260601-D-C1-01 are ISI-marked and "
                                                       f"voiding {self.counted.entry} would leave 0 made in it. "
                                                       "Void the marking first, saying why."):
            void_bags(self.counted, self.supervisor, "Miscounted")
        self.counted.refresh_from_db()
        self.assertTrue(self.counted.is_standing())
        marking.void("Marked against a miscount")
        void_bags(self.counted, self.supervisor, "Miscounted")
        self.assertEqual(made(self.lot), Decimal("0"))

    def test_bags_whose_output_was_voided_are_not_marked(self):
        void_bags(self.counted, self.supervisor, "Miscounted")
        with self.assertRaisesMessage(ValidationError, "Lot BG-260601-D-C1-01 has nothing made in it to mark."):
            IsiMarking.objects.create(licence=self.licence, lot=self.lot, marked_on=TODAY, bags=500)
        self.assertFalse(IsiMarking.objects.exists())
