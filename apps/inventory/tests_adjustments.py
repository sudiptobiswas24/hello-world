"""
Stock adjustments and physical counts.

Nothing here could record the difference between what the books say is
on the shelf and what is actually on it — the one stock document every
warehouse uses. `MovementType.ADJUSTMENT` existed and only purchasing's
landed cost ever wrote it.

The assertions that matter are the agreement ones: after any adjustment,
and after voiding any adjustment, the inventory account and
`stock_value_at()` must be the same number.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.accounting.models import Account, AccountType, JournalLine
from apps.core.models import (
    Company,
    Currency,
    UnitOfMeasure,
    UnitOfMeasureCategory,
)

from .models import (
    AdjustmentDirection,
    AdjustmentReason,
    Item,
    ItemType,
    MovementType,
    StockAdjustment,
    StockAdjustmentLine,
    StockCount,
    StockCountLine,
    StockMovement,
    Warehouse,
)


class AdjustmentTestCase(TestCase):
    def setUp(self):
        self.usd = Currency.objects.create(code="USD", name="USD", is_base=True)
        self.each = UnitOfMeasure.objects.create(
            code="ea", name="Each", category=UnitOfMeasureCategory.COUNT
        )
        self.case = UnitOfMeasure.objects.create(
            code="case", name="Case of 12", category=UnitOfMeasureCategory.COUNT,
            base_unit=self.each, conversion_factor=Decimal("12"),
        )
        acc = lambda c, n, t: Account.objects.create(code=c, name=n, account_type=t)
        self.inventory = acc("1200", "Inventory", AccountType.ASSET)
        self.other_inventory = acc("1210", "Inventory - spares", AccountType.ASSET)
        self.shrinkage = acc("6200", "Stock shrinkage", AccountType.EXPENSE)
        self.gain = acc("4900", "Stock found", AccountType.INCOME)
        self.cogs = acc("5000", "Cost of sales", AccountType.EXPENSE)
        Company.objects.create(
            name="Test Co", base_currency=self.usd,
            default_inventory_account=self.inventory,
            default_cogs_account=self.cogs,
        )
        self.item = Item.objects.create(sku="W", name="Widget", uom=self.each)
        self.warehouse = Warehouse.objects.create(code="W", name="Main")
        self.shrink = AdjustmentReason.objects.create(
            code="SHRINK", name="Shrinkage", account=self.shrinkage,
            direction=AdjustmentDirection.DECREASE,
        )
        self.found = AdjustmentReason.objects.create(
            code="FOUND", name="Found on shelf", account=self.gain,
            direction=AdjustmentDirection.INCREASE,
        )
        self.recount = AdjustmentReason.objects.create(
            code="COUNT", name="Count variance", account=self.shrinkage,
        )

    def stock(self, quantity="100", cost="5", item=None, warehouse=None):
        return StockMovement.objects.create(
            item=item or self.item, warehouse=warehouse or self.warehouse,
            movement_type=MovementType.RECEIPT, uom=(item or self.item).uom,
            quantity=Decimal(quantity), unit_cost=Decimal(cost),
            occurred_at=timezone.now(),
        )

    def balance(self, account):
        return sum(
            (line.debit - line.credit for line in JournalLine.objects.filter(account=account)),
            Decimal("0"),
        )

    def adjust(self, quantity, reason=None, uom=None, cost=None, item=None, post=True):
        adjustment = StockAdjustment.objects.create(
            adjustment_date=datetime.date(2026, 3, 1),
            warehouse=self.warehouse,
            reason=reason or self.recount,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment, item=item or self.item, uom=uom or (item or self.item).uom,
            quantity=Decimal(quantity),
            unit_cost=Decimal(cost) if cost is not None else None,
        )
        if post:
            adjustment.post()
        return adjustment


class WritingStockDownTests(AdjustmentTestCase):
    def test_it_takes_the_quantity_off_the_shelf(self):
        self.stock("100", "5")
        self.adjust("-4", reason=self.shrink)
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("96"))

    def test_it_charges_the_reason_and_credits_inventory(self):
        self.stock("100", "5")
        self.adjust("-4", reason=self.shrink)
        self.assertEqual(self.balance(self.shrinkage), Decimal("20.00"))
        self.assertEqual(self.balance(self.inventory), Decimal("-20.00"))

    def test_the_ledger_and_the_stock_value_agree(self):
        self.stock("100", "5")
        self.adjust("-4", reason=self.shrink)
        self.assertEqual(
            self.item.stock_value_at(self.warehouse), Decimal("480.00")
        )

    def test_it_values_the_write_off_at_the_weighted_average(self):
        self.stock("100", "5")
        self.stock("100", "7")
        # 1200 over 200 units is 6 apiece, not the 5 or the 7.
        adjustment = self.adjust("-10", reason=self.shrink)
        self.assertEqual(adjustment.lines.get().unit_cost, Decimal("6.0000"))
        self.assertEqual(self.balance(self.shrinkage), Decimal("60.00"))

    def test_it_freezes_the_cost_it_used(self):
        self.stock("100", "5")
        adjustment = self.adjust("-10", reason=self.shrink)
        self.stock("100", "9")
        # The average has moved; what this adjustment did has not.
        self.assertEqual(adjustment.lines.get().unit_cost, Decimal("5.0000"))
        self.assertEqual(adjustment.total_value(), Decimal("-50.00"))

    def test_it_will_not_write_off_more_than_is_there(self):
        self.stock("10", "5")
        with self.assertRaises(ValidationError) as caught:
            self.adjust("-11", reason=self.shrink)
        self.assertIn("on hand", str(caught.exception))

    def test_an_items_stock_reads_at_the_columns_places(self):
        """
        Item.on_hand_at was the raw Sum, which SQLite takes through a float (round 2, as Lot.on_hand_at was in
        inv9): 1.1 + 2.2 read "3.30000000000000" in the write-off's refusal, and a shelf received 0.1 + 0.2 and
        written off 0.3 still held 2.8E-17, more than nothing. Worked in calc_w1g-inv/on_hand_noise.py.
        """
        self.stock("1.1", "5")
        self.stock("2.2", "5")
        self.assertEqual(str(self.item.on_hand_at(self.warehouse)), "3.3000")
        with self.assertRaises(ValidationError) as caught:
            self.adjust("-5", reason=self.shrink)
        self.assertEqual(caught.exception.messages,
                         ["Only 3.3 ea of W - Widget on hand at W - Main; cannot write off 5."])
        emptied = Item.objects.create(sku="E", name="Emptied", uom=self.each)
        self.stock("0.1", "5", item=emptied)
        self.stock("0.2", "5", item=emptied)
        self.adjust("-0.3", reason=self.shrink, item=emptied)
        self.assertEqual(str(emptied.on_hand_at(self.warehouse)), "0.0000")
        self.assertFalse(emptied.on_hand_at(self.warehouse) > 0)

    def test_a_warehouse_that_allows_negative_stock_may_go_below_zero(self):
        backorders = Warehouse.objects.create(
            code="B", name="Backorders", allow_negative_stock=True
        )
        self.stock("10", "5", warehouse=backorders)
        adjustment = StockAdjustment.objects.create(
            adjustment_date=datetime.date(2026, 3, 1),
            warehouse=backorders, reason=self.shrink,
        )
        StockAdjustmentLine.objects.create(
            adjustment=adjustment, item=self.item, uom=self.each, quantity=Decimal("-15")
        )
        adjustment.post()
        self.assertEqual(self.item.on_hand_at(backorders), Decimal("-5"))


class WritingStockUpTests(AdjustmentTestCase):
    def test_it_puts_the_quantity_on_the_shelf(self):
        self.stock("100", "5")
        self.adjust("6", reason=self.found)
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("106"))

    def test_it_debits_inventory_and_credits_the_reason(self):
        self.stock("100", "5")
        self.adjust("6", reason=self.found)
        self.assertEqual(self.balance(self.inventory), Decimal("30.00"))
        self.assertEqual(self.balance(self.gain), Decimal("-30.00"))

    def test_an_explicit_cost_is_used_over_the_average(self):
        self.stock("100", "5")
        self.adjust("10", reason=self.found, cost="8")
        self.assertEqual(self.balance(self.gain), Decimal("-80.00"))
        self.assertEqual(self.item.stock_value_at(self.warehouse), Decimal("580.00"))

    def test_stock_that_has_never_existed_needs_a_cost(self):
        with self.assertRaises(ValidationError) as caught:
            self.adjust("10", reason=self.found)
        self.assertIn("explicit unit cost", str(caught.exception))

    def test_a_line_written_in_cases_lands_in_stocking_units(self):
        self.stock("100", "5")
        self.adjust("2", reason=self.found, uom=self.case, cost="5")
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("124"))
        self.assertEqual(self.balance(self.gain), Decimal("-120.00"))


class ReasonTests(AdjustmentTestCase):
    def test_a_decrease_reason_cannot_create_stock(self):
        self.stock("100", "5")
        with self.assertRaises(ValidationError) as caught:
            self.adjust("5", reason=self.shrink)
        self.assertIn("may not be used to increase", str(caught.exception))

    def test_an_increase_reason_cannot_destroy_stock(self):
        self.stock("100", "5")
        with self.assertRaises(ValidationError) as caught:
            self.adjust("-5", reason=self.found)
        self.assertIn("may not be used to decrease", str(caught.exception))

    def test_a_reason_open_both_ways_does_either(self):
        self.stock("100", "5")
        self.adjust("-5", reason=self.recount)
        self.adjust("3", reason=self.recount)
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("98"))

    def test_each_item_posts_to_its_own_inventory_account(self):
        spare = Item.objects.create(
            sku="S", name="Spare", uom=self.each, inventory_account=self.other_inventory
        )
        self.stock("100", "5")
        self.stock("100", "2", item=spare)
        adjustment = StockAdjustment.objects.create(
            adjustment_date=datetime.date(2026, 3, 1),
            warehouse=self.warehouse, reason=self.shrink,
        )
        for item, quantity in ((self.item, "-2"), (spare, "-5")):
            StockAdjustmentLine.objects.create(
                adjustment=adjustment, item=item, uom=self.each, quantity=Decimal(quantity)
            )
        adjustment.post()
        self.assertEqual(self.balance(self.inventory), Decimal("-10.00"))
        self.assertEqual(self.balance(self.other_inventory), Decimal("-10.00"))
        self.assertEqual(self.balance(self.shrinkage), Decimal("20.00"))


class VoidingTests(AdjustmentTestCase):
    def test_it_puts_the_quantity_back(self):
        self.stock("100", "5")
        adjustment = self.adjust("-4", reason=self.shrink)
        adjustment.void()
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("100"))

    def test_it_reverses_the_ledger_entry(self):
        self.stock("100", "5")
        adjustment = self.adjust("-4", reason=self.shrink)
        adjustment.void()
        self.assertEqual(self.balance(self.shrinkage), Decimal("0.00"))
        self.assertEqual(self.balance(self.inventory), Decimal("0.00"))

    def test_the_stock_value_comes_back_to_where_it_was(self):
        self.stock("100", "5")
        adjustment = self.adjust("-4", reason=self.shrink)
        adjustment.void()
        self.assertEqual(self.item.stock_value_at(self.warehouse), Decimal("500.00"))

    def test_voiding_a_write_up_survives_the_average_moving(self):
        # The write-up put 10 on at 8. By the time it is voided the average
        # is well below that. Undoing it at the average would take less off
        # the shelf than the ledger reversal credits, and the difference
        # would never clear.
        self.stock("100", "5")
        adjustment = self.adjust("10", reason=self.found, cost="8")
        self.assertEqual(self.item.stock_value_at(self.warehouse), Decimal("580.00"))
        adjustment.void()
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("100"))
        self.assertEqual(self.item.stock_value_at(self.warehouse), Decimal("500.00"))
        self.assertEqual(self.balance(self.inventory), Decimal("0.00"))

    def test_the_two_records_of_stock_value_still_agree_after_a_void(self):
        self.stock("100", "5")
        opening = self.balance(self.inventory)
        adjustment = self.adjust("10", reason=self.found, cost="8")
        adjustment.void()
        self.assertEqual(
            self.balance(self.inventory) - opening,
            self.item.stock_value_at(self.warehouse) - Decimal("500.00"),
        )

    def test_it_records_what_undid_it(self):
        self.stock("100", "5")
        adjustment = self.adjust("-4", reason=self.shrink)
        reversal = adjustment.void()
        adjustment.refresh_from_db()
        self.assertEqual(adjustment.voided_entry, reversal)
        self.assertEqual(reversal.reverses, adjustment.journal_entry)
        self.assertTrue(adjustment.is_voided())

    def test_it_cannot_be_voided_twice(self):
        self.stock("100", "5")
        adjustment = self.adjust("-4", reason=self.shrink)
        adjustment.void()
        with self.assertRaises(ValidationError):
            adjustment.void()

    def test_a_draft_cannot_be_voided(self):
        adjustment = self.adjust("-4", reason=self.shrink, post=False)
        with self.assertRaises(ValidationError) as caught:
            adjustment.void()
        self.assertIn("Only a posted adjustment", str(caught.exception))

    def test_voiding_a_write_up_whose_stock_has_since_gone_is_refused(self):
        self.stock("10", "5")
        adjustment = self.adjust("10", reason=self.found, cost="5")
        StockMovement.objects.create(
            item=self.item, warehouse=self.warehouse, movement_type=MovementType.ISSUE,
            uom=self.each, quantity=Decimal("-15"),
            unit_cost=self.item.average_cost_at(self.warehouse),
            occurred_at=timezone.now(),
        )
        with self.assertRaises(ValidationError) as caught:
            adjustment.void()
        self.assertIn("remains", str(caught.exception))


class ImmutabilityTests(AdjustmentTestCase):
    def test_a_posted_adjustment_cannot_be_edited(self):
        self.stock("100", "5")
        adjustment = self.adjust("-4", reason=self.shrink)
        adjustment.memo = "changed"
        with self.assertRaises(ValidationError):
            adjustment.save()

    def test_a_line_on_a_posted_adjustment_cannot_be_edited(self):
        self.stock("100", "5")
        adjustment = self.adjust("-4", reason=self.shrink)
        line = adjustment.lines.get()
        line.quantity = Decimal("-9")
        with self.assertRaises(ValidationError):
            line.save()

    def test_a_line_on_a_posted_adjustment_cannot_be_deleted(self):
        self.stock("100", "5")
        adjustment = self.adjust("-4", reason=self.shrink)
        with self.assertRaises(ValidationError):
            adjustment.lines.get().delete()

    def test_it_cannot_be_posted_twice(self):
        self.stock("100", "5")
        adjustment = self.adjust("-4", reason=self.shrink)
        with self.assertRaises(ValidationError):
            adjustment.post()

    def test_an_empty_adjustment_posts_nothing(self):
        adjustment = StockAdjustment.objects.create(
            adjustment_date=datetime.date(2026, 3, 1),
            warehouse=self.warehouse, reason=self.shrink,
        )
        with self.assertRaises(ValidationError) as caught:
            adjustment.post()
        self.assertIn("no lines", str(caught.exception))

    def test_a_non_stocked_item_has_nothing_to_adjust(self):
        service = Item.objects.create(
            sku="SVC", name="Install", uom=self.each,
            item_type=ItemType.SERVICE, track_inventory=False,
        )
        with self.assertRaises(ValidationError) as caught:
            self.adjust("-1", reason=self.shrink, item=service)
        self.assertIn("not stocked", str(caught.exception))

    def test_it_takes_a_number_when_it_posts(self):
        self.stock("100", "5")
        adjustment = self.adjust("-4", reason=self.shrink)
        self.assertTrue(adjustment.number.startswith("ADJ-"))


class WrittenDownAtWhatTheShelfGaveUpTests(AdjustmentTestCase):
    """
    A thousand at 4 and two thousand at 3: three thousand worth 10,000,
    averaging 3.3333... A thousand written off takes 3,333.33 off the
    shelf. Booked at the four-place rate, 3,333.30 came off the inventory
    account, and voiding put 3,333.30 back on a shelf that had given up
    3,333.33: the account was put straight and the shelf stayed 0.03
    short.
    """

    def setUp(self):
        super().setUp()
        self.stock("1000", "4")
        self.stock("2000", "3")

    def test_a_write_down_credits_inventory_what_the_shelf_gave_up(self):
        self.adjust("-1000", reason=self.shrink)
        self.assertEqual(self.item.stock_value_at(self.warehouse), Decimal("6666.67"))
        self.assertEqual(self.balance(self.inventory), Decimal("-3333.33"))

    def test_voided_the_shelf_is_back_where_it_was(self):
        self.adjust("-1000", reason=self.shrink).void()
        self.assertEqual(self.balance(self.inventory), Decimal("0.00"))
        self.assertEqual(self.item.valuation_at(self.warehouse)[1].quantize(Decimal("0.0001")),
                         Decimal("10000.0000"))

    def test_a_count_a_thousand_short_credits_what_the_shelf_gave_up(self):
        count = StockCount.objects.create(count_date=datetime.date(2026, 3, 1),
                                          warehouse=self.warehouse, reason=self.recount)
        count.add(self.item, "2000")
        count.post()
        self.assertEqual(self.balance(self.inventory), Decimal("-3333.33"))

    def test_the_store_head_posts_and_voids_it_through_the_api(self):
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        head = User.objects.create_user("stores_head")
        head.groups.add(Group.objects.get(name="Stores Manager"))
        client = APIClient()
        client.force_authenticate(head)
        adjustment = self.adjust("-1000", reason=self.shrink, post=False)
        posted = client.post(f"/api/inventory/stock-adjustments/{adjustment.pk}/post/", {}, format="json")
        self.assertEqual(posted.status_code, 200, posted.content[:300])
        # O23: the answer itself, not only a later read, says what it posted.
        self.assertEqual((posted.json()["posted"], posted.json()["total_value"]), (True, "-3333.33"))
        read = client.get(f"/api/inventory/stock-adjustments/{adjustment.pk}/")
        self.assertEqual(read.json()["total_value"], "-3333.33")
        voided = client.post(f"/api/inventory/stock-adjustments/{adjustment.pk}/void/", {}, format="json")
        self.assertEqual(voided.status_code, 200, voided.content[:300])
        self.assertEqual(self.balance(self.inventory), Decimal("0.00"))
        self.assertEqual(self.item.stock_value_at(self.warehouse), Decimal("10000.00"))


class StockCountTests(AdjustmentTestCase):
    def sheet(self, **kwargs):
        return StockCount.objects.create(
            count_date=datetime.date(2026, 3, 1), warehouse=self.warehouse,
            reason=self.recount, **kwargs,
        )

    def test_a_shortfall_writes_the_shelf_down(self):
        self.stock("100", "5")
        count = self.sheet()
        count.add(self.item, "96")
        count.post()
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("96"))
        self.assertEqual(self.balance(self.shrinkage), Decimal("20.00"))

    def test_something_never_stocked_found_by_a_count_is_sent_to_an_adjustment_in_words(self):
        # O268: the sheet carries no cost, and the adjustment's own words pointed at a line nobody can reach.
        count = self.sheet()
        count.add(self.item, "500")
        with self.assertRaisesMessage(ValidationError, "count it in on a stock adjustment, giving its cost each"):
            count.post()
        count.refresh_from_db()
        self.assertFalse(count.posted)
        self.assertFalse(StockAdjustment.objects.filter(count=count).exists())
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("0"))

    def test_a_surplus_writes_the_shelf_up(self):
        self.stock("100", "5")
        count = self.sheet()
        count.add(self.item, "103")
        count.post()
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("103"))
        # The opening stock was seeded straight into the movement ledger,
        # so the inventory account carries the adjustment and nothing else.
        self.assertEqual(self.balance(self.inventory), Decimal("15.00"))
        self.assertEqual(self.balance(self.shrinkage), Decimal("-15.00"))

    def test_it_freezes_what_the_books_said_when_the_line_was_written(self):
        self.stock("100", "5")
        count = self.sheet()
        line = count.add(self.item, "96")
        self.assertEqual(line.system_quantity, Decimal("100"))

    def test_a_count_that_agrees_posts_no_adjustment_and_is_still_a_count(self):
        self.stock("100", "5")
        count = self.sheet()
        count.add(self.item, "100")
        adjustment = count.post()
        self.assertIsNone(adjustment)
        count.refresh_from_db()
        self.assertTrue(count.posted)
        self.assertEqual(self.balance(self.shrinkage), Decimal("0.00"))

    def issue(self, quantity, at):
        return StockMovement.objects.create(
            item=self.item, warehouse=self.warehouse, movement_type=MovementType.ISSUE,
            uom=self.each, quantity=-Decimal(quantity),
            unit_cost=self.item.average_cost_at(self.warehouse), occurred_at=at,
        )

    def test_stock_moving_after_the_walk_posts_what_the_walk_found(self):
        # Until O683 this stopped the posting: a count could not post while anything on it moved. The walk found 96
        # against 100; 20 issued after it leave 76 on the shelf, and the 4 short are 4 short still.
        self.stock("100", "5")
        count = self.sheet()
        line = count.add(self.item, "96")
        self.issue("20", line.counted_at + datetime.timedelta(seconds=1))
        count.post()
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("76"))
        self.assertEqual(self.balance(self.shrinkage), Decimal("20.00"))

    def test_stock_recorded_since_as_moving_before_the_walk_stops_the_posting(self):
        self.stock("100", "5")
        count = self.sheet()
        line = count.add(self.item, "96")
        self.issue("20", line.counted_at - datetime.timedelta(minutes=1))
        with self.assertRaises(ValidationError) as caught:
            count.post()
        self.assertIn("recount", str(caught.exception))

    def test_a_counter_may_count_in_cases(self):
        self.stock("120", "5")
        count = self.sheet()
        count.add(self.item, "9", uom=self.case)
        count.post()
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("108"))
        self.assertEqual(self.balance(self.shrinkage), Decimal("60.00"))

    def test_the_adjustment_it_raised_points_back_at_it(self):
        self.stock("100", "5")
        count = self.sheet()
        count.add(self.item, "96")
        adjustment = count.post()
        self.assertEqual(adjustment.count, count)
        self.assertEqual(count.adjustment(), adjustment)

    def test_voiding_the_adjustment_leaves_the_sheet_standing(self):
        # The sheet is evidence that somebody walked the aisle. Undoing
        # its accounting consequence does not unwalk it.
        self.stock("100", "5")
        count = self.sheet()
        count.add(self.item, "96")
        adjustment = count.post()
        adjustment.void()
        count.refresh_from_db()
        self.assertTrue(count.posted)
        self.assertEqual(self.item.on_hand_at(self.warehouse), Decimal("100"))

    def test_one_line_per_item(self):
        from django.db.utils import IntegrityError

        self.stock("100", "5")
        count = self.sheet()
        count.add(self.item, "96")
        with self.assertRaises(IntegrityError):
            StockCountLine.objects.create(
                count=count, item=self.item, uom=self.each,
                counted_quantity=Decimal("90"), system_quantity=Decimal("100"),
            )

    def test_a_posted_sheet_cannot_be_edited(self):
        self.stock("100", "5")
        count = self.sheet()
        count.add(self.item, "96")
        count.post()
        count.memo = "changed"
        with self.assertRaises(ValidationError):
            count.save()

    def test_a_posted_sheet_takes_no_more_lines(self):
        self.stock("100", "5")
        count = self.sheet()
        count.add(self.item, "96")
        count.post()
        with self.assertRaises(ValidationError):
            count.add(self.item, "90")

    def test_it_cannot_be_posted_twice(self):
        self.stock("100", "5")
        count = self.sheet()
        count.add(self.item, "96")
        count.post()
        with self.assertRaises(ValidationError):
            count.post()

    def test_it_takes_a_number_when_it_posts(self):
        self.stock("100", "5")
        count = self.sheet()
        count.add(self.item, "96")
        count.post()
        count.refresh_from_db()
        self.assertTrue(count.number.startswith("CNT-"))


class AWriteDownAtACostOfItsOwnTests(AdjustmentTestCase):
    """
    O3. A thousand at 4 and two thousand at 3 (10,000): a thousand written off
    takes 3,333.33 off the shelf. Given 5 each, it booked 5,000 against a shelf
    that gave up 3,333.33. It is refused in words; at the shelf's own rate it posts.
    """

    def setUp(self):
        super().setUp()
        self.stock("1000", "4")
        self.stock("2000", "3")

    def test_a_cost_other_than_the_shelfs_is_refused(self):
        with self.assertRaisesMessage(ValidationError, "at what the shelf holds them at, 3333.33"):
            self.adjust("-1000", reason=self.shrink, cost="5")
        self.assertEqual(self.balance(self.inventory), Decimal("0"))

    def test_at_the_shelfs_own_rate_it_books_what_the_shelf_gave_up(self):
        self.adjust("-1000", reason=self.shrink, cost="3.3333")
        self.assertEqual((self.balance(self.inventory), self.item.stock_value_at(self.warehouse)),
                         (Decimal("-3333.33"), Decimal("6666.67")))

    def test_the_shelfs_rate_at_eight_places_is_its_own_too_and_a_figure_past_it_is_not(self):
        # O695: the line keeps eight places, so the rate the shelf gives up 3,333.33 at, 3.33333, is given as it is;
        # a cost that differs at its own places is still another figure, refused as 5 is.
        with self.assertRaisesMessage(ValidationError, "at what the shelf holds them at, 3333.33"):
            self.adjust("-1000", reason=self.shrink, cost="3.33334")
        adjustment = self.adjust("-1000", reason=self.shrink, cost="3.33333")
        self.assertEqual((self.balance(self.inventory), self.item.stock_value_at(self.warehouse),
                          adjustment.lines.get().unit_cost), (Decimal("-3333.33"), Decimal("6666.67"),
                                                              Decimal("3.33333000")))


class APostedStockDocumentIsNotDeletedTests(AdjustmentTestCase):
    """O205: a posted adjustment or count deleted left its movements and entry behind."""

    def test_a_posted_adjustment_cannot_be_deleted(self):
        self.stock("100", "5")
        adjustment = self.adjust("-4", reason=self.shrink)
        with self.assertRaisesMessage(ValidationError, "Cannot delete a posted adjustment"):
            adjustment.delete()
        self.assertTrue(StockAdjustment.objects.filter(pk=adjustment.pk).exists())

    def test_a_posted_count_cannot_be_deleted(self):
        self.stock("100", "5")
        count = StockCount.objects.create(count_date=datetime.date(2026, 3, 1), warehouse=self.warehouse,
                                          reason=self.recount)
        count.add(self.item, "100")
        count.post()
        with self.assertRaisesMessage(ValidationError, "Cannot delete a posted count"):
            count.delete()

    def test_the_store_head_is_refused_over_the_api_and_a_draft_still_goes(self):
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        head = User.objects.create_user("stores_head")
        head.groups.add(Group.objects.get(name="Stores Manager"))
        client = APIClient()
        client.force_authenticate(head)
        self.stock("100", "5")
        posted = self.adjust("-4", reason=self.shrink)
        refused = client.delete(f"/api/inventory/stock-adjustments/{posted.pk}/")
        self.assertEqual(refused.status_code, 400, refused.content[:300])
        draft = self.adjust("-1", reason=self.shrink, post=False)
        self.assertIn(client.delete(f"/api/inventory/stock-adjustments/{draft.pk}/").status_code, (204, 403))


class ALineAnswersToBothAdjustmentsTests(AdjustmentTestCase):
    """
    O124: a line's save() asked only the adjustment it joins, unlocked, so
    a Stores Manager moved the only line off a posted adjustment into a
    draft: the posted one read no lines while its movement and entry
    stood. Now it answers to both (answer_to_its_document), held.
    """

    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        manager = User.objects.create_user("stores")
        manager.groups.add(Group.objects.get(name="Stores Manager"))
        self.api = APIClient()
        self.api.force_authenticate(manager)

    def test_a_line_is_not_moved_off_a_posted_adjustment(self):
        self.stock("100", "5")
        posted = self.adjust("-4", reason=self.shrink)
        draft = self.adjust("-1", reason=self.shrink, post=False)
        line = posted.lines.get()
        moved = self.api.patch(f"/api/inventory/stock-adjustment-lines/{line.pk}/", {"adjustment": draft.pk},
                               format="json")
        self.assertEqual(moved.status_code, 400, moved.content)
        self.assertIn("posted adjustment", str(moved.content))
        self.assertEqual((posted.lines.count(), draft.lines.count()), (1, 1))
        # The draft's own line still changes.
        own = draft.lines.get()
        self.assertEqual(self.api.patch(f"/api/inventory/stock-adjustment-lines/{own.pk}/", {"quantity": "-2"},
                                        format="json").status_code, 200)


class SomethingNeverStockedIsCountedInAtTheCostGivenTests(AdjustmentTestCase):
    """
    500 of something never stocked (the g22 month's floor sweepings), found and counted in at 30.00
    by the Stores Manager over the API. The line's cost was read-only there, so the line came back
    with none, and posting asked for the cost nothing could give it.
    """

    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        manager = User.objects.create_user("stores")
        manager.groups.add(Group.objects.get(name="Stores Manager"))
        self.api = APIClient()
        self.api.force_authenticate(manager)
        self.found_in = StockAdjustment.objects.create(
            adjustment_date=datetime.date(2026, 3, 1), warehouse=self.warehouse, reason=self.found)

    def counted_in(self, **cost):
        made = self.api.post("/api/inventory/stock-adjustment-lines/", {
            "adjustment": self.found_in.pk, "item": self.item.pk, "uom": self.each.pk, "quantity": "500",
            **cost}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        return made.json(), self.api.post(f"/api/inventory/stock-adjustments/{self.found_in.pk}/post/", {},
                                          format="json")

    def test_it_comes_on_the_books_at_the_cost_it_was_given(self):
        line, posted = self.counted_in(unit_cost="30.00")
        self.assertEqual(posted.status_code, 200, posted.content)
        # The cost as the line keeps it, at eight places since O695 (four before): 30 each, 15,000.00.
        self.assertEqual((line["unit_cost"], posted.json()["total_value"]), ("30.00000000", "15000.00"))
        self.assertEqual((self.balance(self.inventory), self.balance(self.gain)),
                         (Decimal("15000.00"), Decimal("-15000.00")))
        self.assertEqual(self.item.stock_value_at(self.warehouse), Decimal("15000.00"))

    def test_with_no_cost_given_posting_asks_for_the_one_the_line_takes(self):
        _line, posted = self.counted_in()
        self.assertEqual(posted.status_code, 400, posted.content)
        self.assertIn("Give the line an explicit unit cost", str(posted.content))
        self.assertEqual(self.balance(self.inventory), Decimal("0"))


class ALineFromTheTransferScreenTests(AdjustmentTestCase):
    """
    The transfer screen's "Add a line" sends the item, quantity and batch, never a unit; the unit
    was required apart, so no line could be added from the screen (the g22 month's check of every
    adder). The Stores Manager, with exactly the screen's body.
    """

    def test_it_is_written_in_the_items_own_unit(self):
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        from .models import StockTransfer

        call_command("setup_roles", verbosity=0)
        manager = User.objects.create_user("stores")
        manager.groups.add(Group.objects.get(name="Stores Manager"))
        client = APIClient()
        client.force_authenticate(manager)
        self.stock("100", "5")
        transfer = StockTransfer.objects.create(
            transfer_date=datetime.date(2026, 3, 1), from_warehouse=self.warehouse,
            to_warehouse=Warehouse.objects.create(code="S", name="Spares"))
        made = client.post("/api/inventory/stock-transfer-lines/", {
            "transfer": transfer.pk, "item": self.item.pk, "quantity": "40", "lot": None}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.json()["uom"], self.each.pk)
