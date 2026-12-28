"""
Opening stock is on its shelves on the day it is dated, as its entry is (O694). The stock-take a cut-over imports is
always brought in after the day it stands for; stamped with the clock, it was on the books as at the opening day and
not on the shelf, and the opening day's stock-to-ledger check read a difference that was not there.

Figures (calc_g121/o694.py): books opened 1 October 2026; the stock-take, 40 kg at 4.25 in A-01 and 5 kg at 5.10 in
A-02 (195.50), brought in on 3 October. 10 kg found at 4.00 on 2 October (40.00); 4 kg of it written off the same day
(16.00). Brought in on the 1st, voided on the 2nd and brought in again corrected on the 3rd: 40 at 4.25 and 6 at 5.10
(200.60). Refusals first.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from apps.accounting.models import Account, AccountType, BooksOpening
from apps.core.models import to_date
from apps.imports.importer import run
from apps.imports.tests_exit import ExitTestCase, GO_LIVE

from .adjustments import AdjustmentReason, StockAdjustment, StockAdjustmentLine
from .models import Item, StockMovement
from .reports import reconcile_to_ledger, stock_valuation

ROWS = ("sku,warehouse,quantity,unit_cost,lot,bin\n"
        "RES-2,WH1,40,4.25,,A-01\n"
        "RES-2,WH1,5,5.10,,A-02\n")
SECOND = GO_LIVE + datetime.timedelta(days=1)
THIRD = GO_LIVE + datetime.timedelta(days=2)


class OpeningStockTestCase(ExitTestCase):
    def setUp(self):
        super().setUp()
        self.item = Item.objects.create(sku="RES-2", name="Resin, loose", uom=self.kg)
        differences = Account.objects.create(code="5900", name="Stock differences", account_type=AccountType.EXPENSE)
        self.found = AdjustmentReason.objects.create(code="FOUND", name="Found / lost", account=differences)
        with self.on(GO_LIVE):
            BooksOpening.objects.create(opened_on=GO_LIVE, opening_account=self.accounts["3900"])

    def as_at(self, day):
        """(shelf, inventory account, difference) as the plant's own reports read them at the close of `day`."""
        account = Account.objects.get(code="1200")
        row = next(row for row in reconcile_to_ledger(as_of=day)["rows"] if row["account"] == account)
        return stock_valuation(as_of=day)["total_value"], row["ledger_balance"], row["difference"]

    def hand(self, day, quantity, cost=None):
        """A hand adjustment of RES-2 in A-01, dated and posted on `day`."""
        with self.on(day):
            adjustment = StockAdjustment.objects.create(adjustment_date=day, warehouse=self.warehouse,
                                                        reason=self.found)
            StockAdjustmentLine.objects.create(adjustment=adjustment, item=self.item, uom=self.kg, bin=self.bins[0],
                                               quantity=Decimal(quantity),
                                               unit_cost=None if cost is None else Decimal(cost))
            adjustment.post()
        return adjustment

    def bring_in(self, day, rows=ROWS):
        with self.on(day):
            return run("opening_stock", rows, commit=True, reason="OPENING")


class RefusedWhileSomethingHasLeftTheShelf(OpeningStockTestCase):
    def test_a_write_off_since_the_opening_day_refuses_it_in_words(self):
        self.hand(SECOND, "10", "4.00")
        self.hand(SECOND, "-4")
        report = self.bring_in(THIRD)
        self.assertFalse(report.committed)
        said = " ".join(error[2] for error in report.errors)
        self.assertIn("stands at the start of 01-10-2026", said)
        self.assertIn("on 02-10-2026 has taken stock off that shelf or changed its value since", said)
        self.assertFalse(StockAdjustment.objects.filter(reason__code="OPENING").exists())
        self.assertEqual(self.as_at(THIRD), (Decimal("24.00"), Decimal("24.00"), Decimal("0.00")))

    def test_a_line_that_takes_stock_off_is_not_opening_stock(self):
        self.hand(SECOND, "10", "4.00")
        with self.on(THIRD):
            adjustment = StockAdjustment.objects.create(adjustment_date=GO_LIVE, warehouse=self.warehouse,
                                                        reason=AdjustmentReason.objects.get(code="OPENING"))
            StockAdjustmentLine.objects.create(adjustment=adjustment, item=self.item, uom=self.kg, bin=self.bins[0],
                                               quantity=Decimal("-5"))
            with self.assertRaises(ValidationError) as refusal:
                adjustment.post(opening_stock=True)
        self.assertIn("Opening stock brings stock in; the line of -5", refusal.exception.messages[0])
        self.assertFalse(StockAdjustment.objects.filter(pk=adjustment.pk, posted=True).exists())


class OnItsShelvesOnItsDay(OpeningStockTestCase):
    def test_the_stock_take_brought_in_two_days_late_stands_on_the_opening_day(self):
        """g120's probe: lot L-2 in two bins, imported on 3 October for books opened on the 1st."""
        item = Item.objects.create(sku="RES-1", name="Resin", uom=self.kg, tracking="lot")
        with self.on(THIRD):
            self.kept("opening_stock", "sku,warehouse,quantity,unit_cost,lot,bin,expires_on,manufactured_on\n"
                                       "RES-1,WH1,40,4.25,L-2,A-01,2027-06-30,2026-09-01\n"
                                       "RES-1,WH1,5,5.10,L-2,A-02,2027-06-30,2026-09-01\n", reason="OPENING")
        self.assertEqual(self.as_at(GO_LIVE), (Decimal("195.50"), Decimal("195.50"), Decimal("0.00")))
        self.assertTrue(reconcile_to_ledger(as_of=GO_LIVE)["balanced"])
        self.assertEqual(self.as_at(GO_LIVE - datetime.timedelta(days=1)),
                         (Decimal("0.00"), Decimal("0.00"), Decimal("0.00")))
        adjustment = StockAdjustment.objects.get(reason__code="OPENING")
        self.assertEqual({movement.occurred_at for movement in StockMovement.objects.filter(item=item)},
                         {timezone.make_aware(datetime.datetime.combine(GO_LIVE, datetime.time.min))})
        # Posted is when it was posted; only its shelves stand on the day.
        self.assertEqual(to_date(adjustment.posted_at), THIRD)

    def test_what_arrived_since_stays_after_it(self):
        self.hand(SECOND, "10", "4.00")
        report = self.bring_in(THIRD)
        self.assertEqual((report.committed, report.errors), (True, []))
        self.assertEqual(self.as_at(GO_LIVE), (Decimal("195.50"), Decimal("195.50"), Decimal("0.00")))
        self.assertEqual(self.as_at(SECOND), (Decimal("235.50"), Decimal("235.50"), Decimal("0.00")))
        self.assertEqual(self.item.average_cost_at(self.warehouse), Decimal("4.28181818"))

    def test_voided_and_brought_in_again_corrected(self):
        """The reverse path: the void of what stood there is not something that left the shelf since."""
        self.assertEqual(self.bring_in(GO_LIVE).errors, [])
        with self.on(SECOND):
            StockAdjustment.objects.get(reason__code="OPENING").void(memo="wrong count")
        report = self.bring_in(THIRD, ROWS.replace("RES-2,WH1,5,", "RES-2,WH1,6,"))
        self.assertEqual((report.committed, report.errors), (True, []))
        self.assertEqual(self.as_at(GO_LIVE), (Decimal("396.10"), Decimal("396.10"), Decimal("0.00")))
        self.assertEqual(self.as_at(SECOND), (Decimal("200.60"), Decimal("200.60"), Decimal("0.00")))
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("46"))

    def test_a_day_still_to_come_is_refused(self):
        # Kept on the clock before O701, it had its entry tomorrow and its shelf now; refused now, as every stock
        # document dated on a day still to come is (StockMovement._settle_day).
        tomorrow = THIRD + datetime.timedelta(days=1)
        with self.on(THIRD):
            adjustment = StockAdjustment.objects.create(adjustment_date=tomorrow, warehouse=self.warehouse,
                                                        reason=AdjustmentReason.objects.get(code="OPENING"))
            StockAdjustmentLine.objects.create(adjustment=adjustment, item=self.item, uom=self.kg, bin=self.bins[0],
                                               quantity=Decimal("5"), unit_cost=Decimal("5.10"))
            with self.assertRaises(ValidationError) as caught:
                adjustment.post(opening_stock=True)
        self.assertIn("is not dated 04-10-2026: stock moves on a day that has come", str(caught.exception))
        self.assertFalse(StockMovement.objects.filter(item=self.item).exists())
