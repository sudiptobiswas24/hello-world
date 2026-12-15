"""
A stock document dated back counts on its shelf on the day it is dated, as its entry does (O700). The shelf moved at
the clock and the books on the document's day, and the as-at reports read the clock's: every document of the 31st
posted on the 1st parted the stock-to-ledger check as at the 31st. Each movement now keeps the day its entry is
dated (StockMovement.booked_on); the as-at reports count it on that day and the replay still walks by the moment,
the order each withdrawal was priced in, so nothing posted is priced again. A day still to come is refused (O701).

Figures (calc_g123/o700.py), refusals first:
  A day still to come: an adjustment dated tomorrow, refused in words, nothing posted.
  Written off back: 10 kg found at 4.00 on 1 October (40.00); 4 kg written off dated the 2nd, posted on the 3rd, at
    the average 4.00 (16.00). As at the 1st 40.00 a side, the 2nd and 3rd 24.00 a side. Without: 40.00 against 24.00.
  Month end: the same 40.00; a receipt of 10 kg at 5.00 (50.00) and a delivery of 6 kg at the average then, 4.50
    (27.00), both dated 31 October and posted on 1 November. As at the 30th 40.00 a side, the 31st 63.00 a side,
    14 kg on hand. Without: 40.00 on the shelf against 63.00 in the books as at the 31st.
  Voided back: the stock-take of 1 October (40 at 4.25, 5 at 5.10: 195.50) voided on the 2nd dated the 1st: 0.00 a
    side as at the 1st. Without: 195.50 on the shelf against nothing in the books.
"""

import datetime
from decimal import Decimal
from pathlib import Path

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase
from django.utils import timezone

from apps.accounting.models import JournalEntry
from apps.core.models import Party, PartyRole, PartyRoleAssignment
from apps.imports.tests_exit import GO_LIVE

from . import models as inventory_models
from .adjustments import AdjustmentReason, StockAdjustment, StockAdjustmentLine
from .models import StockMovement
from .tests_opening_stock_on_its_day import ROWS, SECOND, OpeningStockTestCase

OCT_30, OCT_31, NOV_1 = datetime.date(2026, 10, 30), datetime.date(2026, 10, 31), datetime.date(2026, 11, 1)


class BookedDayTestCase(OpeningStockTestCase):
    def found_on_the_first(self):
        """10 kg found at 4.00 in A-01, dated and posted on 1 October: 40.00."""
        self.hand(GO_LIVE, "10", "4.00")
        self.assertEqual(self.as_at(GO_LIVE), (Decimal("40.00"), Decimal("40.00"), Decimal("0.00")))

    def dated(self, day, posted_on, quantity, cost=None):
        """A hand adjustment of RES-2 in A-01, dated `day` and posted on `posted_on`."""
        with self.on(posted_on):
            adjustment = StockAdjustment.objects.create(adjustment_date=day, warehouse=self.warehouse,
                                                        reason=self.found)
            StockAdjustmentLine.objects.create(adjustment=adjustment, item=self.item, uom=self.kg, bin=self.bins[0],
                                               quantity=Decimal(quantity),
                                               unit_cost=None if cost is None else Decimal(cost))
            adjustment.post()
        return adjustment


class ADayStillToComeIsRefused(BookedDayTestCase):
    def test_an_adjustment_dated_tomorrow_posts_nothing(self):
        self.found_on_the_first()
        entries, movements = JournalEntry.objects.count(), StockMovement.objects.count()
        with self.assertRaises(ValidationError) as caught:
            self.dated(SECOND, GO_LIVE, "-4")
        self.assertIn("is not dated 02-10-2026: stock moves on a day that has come", str(caught.exception))
        self.assertEqual((JournalEntry.objects.count(), StockMovement.objects.count()), (entries, movements))
        self.assertFalse(StockAdjustment.objects.filter(adjustment_date=SECOND, posted=True).exists())


class WrittenOffBack(BookedDayTestCase):
    def test_the_write_off_counts_on_the_day_it_is_dated(self):
        self.found_on_the_first()
        adjustment = self.dated(SECOND, SECOND + datetime.timedelta(days=1), "-4")
        self.assertEqual(adjustment.journal_entry.date, SECOND)
        self.assertEqual(self.as_at(GO_LIVE), (Decimal("40.00"), Decimal("40.00"), Decimal("0.00")))
        self.assertEqual(self.as_at(SECOND), (Decimal("24.00"), Decimal("24.00"), Decimal("0.00")))
        self.assertEqual(self.as_at(SECOND + datetime.timedelta(days=1)),
                         (Decimal("24.00"), Decimal("24.00"), Decimal("0.00")))
        # The shelf moved when it was posted; only the day it counts on is the document's.
        movement = adjustment.lines.get().movement
        self.assertEqual((movement.booked_on, timezone.localtime(movement.occurred_at).date(), movement.value),
                         (SECOND, SECOND + datetime.timedelta(days=1), Decimal("-16.00")))

    def test_the_exit_files_carry_the_quantity_of_the_day_the_value_is_of(self):
        # Q3: the files put each bin's quantity beside its share of the value; read on the clock's day, the 10 kg
        # of the 1st carried the 24.00 of the 2nd, at 2.40 a kilo.
        from apps.imports.exit import figures

        self.found_on_the_first()
        self.dated(SECOND, SECOND + datetime.timedelta(days=1), "-4")
        rows = figures(SECOND, self.accounts["3900"]).rows["opening_stock"]
        self.assertEqual([(row["sku"], row["bin"], row["quantity"], row["unit_cost"], row["_value"]) for row in rows],
                         [("RES-2", "A-01", Decimal("6"), Decimal("4"), Decimal("24.00"))])


class AcrossTheMonthEnd(BookedDayTestCase):
    def setUp(self):
        super().setUp()
        from apps.purchasing.models import GoodsReceipt, GoodsReceiptLine, PurchaseOrder, PurchaseOrderLine
        from apps.sales.models import SalesOrder, SalesOrderLine

        self.found_on_the_first()
        vendor = Party.objects.create(code="V-1", name="Granule House", default_currency=self.inr,
                                      payment_terms=self.terms)
        PartyRoleAssignment.objects.create(party=vendor, role=PartyRole.VENDOR)
        customer = Party.objects.create(code="C-1", name="Shree Sacks", default_currency=self.inr,
                                        payment_terms=self.terms)
        PartyRoleAssignment.objects.create(party=customer, role=PartyRole.CUSTOMER)
        with self.on(OCT_30):
            purchase = PurchaseOrder.objects.create(vendor=vendor, order_date=OCT_30, currency=self.inr,
                                                    payment_terms=self.terms)
            bought = PurchaseOrderLine(order=purchase, item=self.item, uom=self.kg, quantity=Decimal("10"),
                                       unit_price=Decimal("5.00"), warehouse=self.warehouse)
            bought.given_taxes = []
            bought.save()
            purchase.confirm()
            sale = SalesOrder.objects.create(customer=customer, order_date=OCT_30, currency=self.inr,
                                             payment_terms=self.terms)
            sold = SalesOrderLine(order=sale, item=self.item, uom=self.kg, quantity=Decimal("6"),
                                  unit_price=Decimal("9.50"), delivery_date=OCT_31, warehouse=self.warehouse,
                                  revenue_account=self.accounts["4000"])
            sold.given_taxes = []
            sold.save()
            sale.confirm()
        with self.on(NOV_1):
            self.receipt = GoodsReceipt.objects.create(purchase_order=purchase, receipt_date=OCT_31)
            GoodsReceiptLine.objects.create(receipt=self.receipt, order_line=bought, warehouse=self.warehouse,
                                            bin=self.bins[1], quantity_received=Decimal("10"))
            self.receipt.post()
            self.delivery = sale.create_delivery(delivery_date=OCT_31, warehouse=self.warehouse)
            self.delivery.post()

    def test_a_receipt_and_a_delivery_of_the_31st_posted_on_the_1st_count_on_the_31st(self):
        self.assertEqual((self.receipt.journal_entry.date, self.delivery.journal_entry.date), (OCT_31, OCT_31))
        self.assertEqual(self.delivery.lines.get().unit_cost * 6, Decimal("27.00"))
        self.assertEqual(self.as_at(OCT_30), (Decimal("40.00"), Decimal("40.00"), Decimal("0.00")))
        self.assertEqual(self.as_at(OCT_31), (Decimal("63.00"), Decimal("63.00"), Decimal("0.00")))
        self.assertEqual(self.as_at(NOV_1), (Decimal("63.00"), Decimal("63.00"), Decimal("0.00")))
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("14"))


class VoidedBack(BookedDayTestCase):
    def test_the_stock_take_voided_on_the_second_dated_the_first_is_gone_as_at_the_first(self):
        self.assertEqual(self.bring_in(GO_LIVE, ROWS).errors, [])
        self.assertEqual(self.as_at(GO_LIVE), (Decimal("195.50"), Decimal("195.50"), Decimal("0.00")))
        with self.on(SECOND):
            StockAdjustment.objects.get(reason__code="OPENING").void(on_date=GO_LIVE, memo="wrong count")
        self.assertEqual(self.as_at(GO_LIVE), (Decimal("0.00"), Decimal("0.00"), Decimal("0.00")))
        self.assertEqual(self.as_at(SECOND), (Decimal("0.00"), Decimal("0.00"), Decimal("0.00")))


# Each spelling runs as if from an application module: the rule is at what StockMovement.save is given.
APP_SOURCE = str(Path(inventory_models.__file__).with_name("example.py"))


class AWriterSaysTheDay(BookedDayTestCase):
    def written_by_the_application(self, **said):
        fields = {"item": self.item, "warehouse": self.warehouse, "movement_type": "receipt", "uom": self.kg,
                  "bin": self.bins[0], "quantity": Decimal("1"), "value": Decimal("4.00"),
                  "occurred_at": timezone.now(), **said}
        names = {"StockMovement": StockMovement, "fields": fields}
        exec(compile("StockMovement.objects.create(**fields)", APP_SOURCE, "exec"), names)

    def test_one_written_without_its_day_is_refused(self):
        with self.assertRaises(ValidationError) as caught:
            self.written_by_the_application()
        self.assertIn("without the day its document booked it", str(caught.exception))
        self.assertIn("inventory/example.py", str(caught.exception))
        self.assertEqual(StockMovement.objects.count(), 0)

    def test_one_that_says_it_counts_on_that_day(self):
        with self.on(SECOND):
            self.written_by_the_application(booked_on=GO_LIVE)
        self.assertEqual(StockMovement.objects.get().booked_on, GO_LIVE)

    def test_none_counts_after_the_day_it_moved(self):
        # The moment is two days back and the day said is yesterday's: a fold ending at that moment would hold it
        # while a report as at that moment's day left it out.
        with self.on(SECOND + datetime.timedelta(days=1)), self.assertRaises(ValidationError):
            self.written_by_the_application(booked_on=SECOND, occurred_at=timezone.make_aware(
                datetime.datetime.combine(GO_LIVE, datetime.time(12))))
        self.assertEqual(StockMovement.objects.count(), 0)


class TheAuditNamesAWriterWithoutItsDay(SimpleTestCase):
    def audit(self, body):
        from apps.core.management.commands.audit_invariants import Command

        text = ("class Write(AuditModel):\n"
                "    def post(self):\n"
                "        StockMovement.objects.create(item=item, uom=item.uom, value=v, " + body + ")\n")
        return Command().movements_without_their_day(
            ["inventory"], {"inventory": {Path("apps/inventory/example.py"): text}})

    def test_one_written_without_its_day_is_reported(self):
        found = self.audit("quantity=q, occurred_at=now")
        self.assertEqual([shape for shape, _ in found], ["movement without its day"])
        self.assertIn("inventory/example.py:3 writes a stock movement without booked_on=", found[0][1])

    def test_one_that_says_it_is_not(self):
        self.assertEqual(self.audit("quantity=q, occurred_at=now, booked_on=day"), [])

    def test_the_application_writes_every_movement_with_its_day(self):
        from apps.core.management.commands.audit_invariants import OUR_APPS, Command, app_sources

        self.assertEqual(Command().movements_without_their_day(list(OUR_APPS), app_sources()), [])
