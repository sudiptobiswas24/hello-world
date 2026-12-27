"""
Schedule II depreciation (assets.schedule_ii): every figure here is worked by hand in
/home/user/work/calc_w3-acct/schedule_ii.py (S1 to S9), and the refusals are its R1 to R16.

The story runs in the financial year 2026-27; each test is told on 15 April 2027, after its months have ended.
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TransactionTestCase, tag

from apps.accounting.models import Account, AccountType

from .models import AssetCategory, AssetStatus, DepreciationMethod, FixedAsset, register_against_ledger
from .notes import fixed_asset_schedule
from .schedule_ii import EXTRA_SHIFT, NORMAL, CategoryLife, ShiftWorking, UsefulLifeClass, wdv_rate
from .tests import CapitalisationFixture, the_plants_day

D = datetime.date
TOLD_ON = D(2027, 4, 15)


class ScheduleIIFixture(CapitalisationFixture):
    """
    PLANT follows Schedule II straight line, Part C IV(i)(a) (15 years, extra shift), at 180 months from April
    2012; ELEC is electrical installations, NESD.
    """

    def setUp(self):
        self.enterContext(the_plants_day(TOLD_ON))
        super().setUp()
        from apps.assets.management.commands.load_schedule_ii import load

        load()
        self.bank = Account.objects.create(code="1200", name="Bank", account_type=AccountType.ASSET,
                                           holds_money=True)
        self.category.method = DepreciationMethod.SCHEDULE_II_SLM
        self.category.life_class = UsefulLifeClass.objects.get(code="PM-GEN")
        self.category.save()
        CategoryLife.objects.create(category=self.category, applies_from=D(2012, 4, 1), life_months=180)

    def bought(self, price, on, name="Machine", category=None):
        from apps.purchasing.models import Bill, BillLine

        bill = Bill.objects.create(vendor=self.vendor, bill_date=on, payable_account=self.payable,
                                   currency=self.usd)
        line = BillLine.objects.create(bill=bill, description=name, quantity=Decimal("1"),
                                       unit_price=Decimal(price), expense_account=self.expense)
        bill.post()
        return line

    def capitalised(self, price, on, salvage, name="Machine", category=None, life=None):
        line = self.bought(price, on, name)
        return line.capitalise_as_asset(category or self.category, name=name, salvage_value=Decimal(salvage),
                                        life_months=life)[0]

    def in_service(self, price, on, salvage, name="Machine", category=None):
        asset = self.capitalised(price, on, salvage, name=name, category=category)
        asset.place_in_service(on_date=on)
        asset.refresh_from_db()
        return asset

    @staticmethod
    def charged(asset, kind=NORMAL):
        return [(entry.period_end, entry.amount) for entry in asset.depreciation_entries.filter(
            reversal__isnull=True, kind=kind).order_by("period_end")]


class StraightLineTests(ScheduleIIFixture):
    def test_s1_a_mid_month_addition_takes_its_days_and_every_month_after_its_twelfth(self):
        asset = self.in_service("120000", D(2026, 4, 15), "6000")

        self.assertEqual(asset.life_months, 180)
        asset.depreciate(through=D(2027, 3, 31))

        # 114,000 over 180 months from 15 April: April 16/30 of a month, then each month the total to date less
        # what the months before took.
        self.assertEqual(self.charged(asset), [
            (D(2026, 4, 30), Decimal("337.78")), (D(2026, 5, 31), Decimal("633.33")),
            (D(2026, 6, 30), Decimal("633.33")), (D(2026, 7, 31), Decimal("633.34")),
            (D(2026, 8, 31), Decimal("633.33")), (D(2026, 9, 30), Decimal("633.33")),
            (D(2026, 10, 31), Decimal("633.34")), (D(2026, 11, 30), Decimal("633.33")),
            (D(2026, 12, 31), Decimal("633.33")), (D(2027, 1, 31), Decimal("633.34")),
            (D(2027, 2, 28), Decimal("633.33")), (D(2027, 3, 31), Decimal("633.33")),
        ])
        self.assertEqual(asset.accumulated(), Decimal("7304.44"))
        self.assertEqual(asset.monthly_charge(), Decimal("633.33"))
        self.assertEqual(self.charged(asset, EXTRA_SHIFT), [])

    def test_s2_a_disposal_in_the_year_is_charged_to_the_day_before_and_taken_back_with_it(self):
        asset = self.in_service("60000", D(2026, 2, 1), "3000", name="A1")
        asset.depreciate(through=D(2026, 12, 31))
        self.assertEqual(asset.accumulated(D(2026, 3, 31)), Decimal("633.33"))
        self.assertEqual(asset.accumulated(), Decimal("3483.33"))  # 633.33 + 2,850.00

        asset.dispose(on_date=D(2027, 1, 20), proceeds=Decimal("50000"), paid_into=self.bank)

        # In service to 19 January: 19/31 of a month, 194.09; accumulated 3,677.42, book value 56,322.58.
        part = asset.depreciation_entries.get(to_disposal=True)
        self.assertEqual((part.period_end, part.amount), (D(2027, 1, 19), Decimal("194.09")))
        self.assertEqual(asset.accumulated(), Decimal("3677.42"))
        self.assertEqual(self.balance(self.disposal), Decimal("6322.58"))
        self.assertEqual(self.balance(self.plant), Decimal("0"))
        self.assertEqual(self.balance(self.accumulated), Decimal("0"))

        # The reverse: reinstated, the part month goes with the sale, and January is charged whole again.
        asset.reinstate()
        asset.refresh_from_db()
        self.assertEqual(asset.accumulated(), Decimal("3483.33"))
        asset.depreciate(through=D(2027, 1, 31))
        self.assertEqual(self.charged(asset)[-1], (D(2027, 1, 31), Decimal("316.67")))
        self.assertEqual(self.balance(self.disposal), Decimal("0"))

    def test_s5_a_change_of_life_moves_only_the_months_not_yet_charged(self):
        asset = self.in_service("120000", D(2026, 4, 15), "6000")
        asset.depreciate(through=D(2026, 12, 31))
        self.assertEqual(asset.accumulated(), Decimal("5404.44"))

        CategoryLife.objects.create(category=self.category, applies_from=D(2027, 1, 1), life_months=120,
                                    justification="Running three shifts since the new order: the dies wear out.")
        asset.depreciate(through=D(2027, 3, 31))

        # 1,08,595.56 left over 120 less 8 16/30 months served (111 7/15): 974.24, 974.24, 974.25.
        self.assertEqual(self.charged(asset)[-3:], [
            (D(2027, 1, 31), Decimal("974.24")), (D(2027, 2, 28), Decimal("974.24")),
            (D(2027, 3, 31), Decimal("974.25"))])
        self.assertEqual(asset.accumulated(), Decimal("8327.17"))
        # What was charged before stands as charged.
        self.assertEqual(self.charged(asset)[:9][-1], (D(2026, 12, 31), Decimal("633.33")))

    def test_s7_the_residual_left_empty_is_five_percent_of_cost(self):
        for cost, residual in (("120000", "6000.00"), ("33333.33", "1666.67")):
            asset = FixedAsset.objects.create(name="Typed", category=self.category, acquisition_date=D(2026, 1, 1),
                                              cost=Decimal(cost))
            self.assertEqual(asset.salvage_value, Decimal(residual))
            self.assertEqual(asset.life_months, 180)

    def test_a_machine_capitalised_from_its_bill_with_no_residual_typed_takes_five_percent(self):
        # O902 (acct review finding 9): the bill's way in passed 0 for "none typed", so 1,20,000 stood on no residual
        # and 6,000.00 more was depreciated than Schedule II allows. One typed, 0 included, is kept.
        line = self.bought("120000", D(2026, 4, 15))
        self.assertEqual(line.capitalise_as_asset(self.category, name="Machine")[0].salvage_value, Decimal("6000.00"))
        typed = self.bought("120000", D(2026, 4, 15), name="Typed nothing")
        self.assertEqual(typed.capitalise_as_asset(self.category, salvage_value="0")[0].salvage_value, Decimal("0"))

    def test_a_category_off_schedule_ii_keeps_its_old_defaults(self):
        self.category.method = DepreciationMethod.STRAIGHT_LINE
        self.category.save()
        asset = FixedAsset.objects.create(name="Typed", category=self.category, acquisition_date=D(2026, 1, 1),
                                          cost=Decimal("12000"))
        self.assertEqual((asset.salvage_value, asset.life_months), (Decimal("0"), 12))


class ExtraShiftTests(ScheduleIIFixture):
    def test_s3_a_shift_span_crossing_a_month_end_charges_each_month_its_own_days(self):
        asset = self.in_service("120000", D(2026, 4, 15), "6000")
        asset.depreciate(through=D(2026, 12, 31))
        ShiftWorking.objects.create(asset=asset, from_date=D(2027, 1, 21), to_date=D(2027, 2, 20), shifts=2)
        ShiftWorking.objects.create(asset=asset, from_date=D(2027, 3, 1), to_date=D(2027, 3, 10), shifts=3)

        asset.depreciate(through=D(2027, 3, 31))

        # 114,000 x (days / 2 for double, days for triple) / (days in the month x 180).
        self.assertEqual(self.charged(asset, EXTRA_SHIFT), [
            (D(2027, 1, 31), Decimal("112.37")), (D(2027, 2, 28), Decimal("226.19")),
            (D(2027, 3, 31), Decimal("204.30"))])
        self.assertEqual(self.charged(asset)[-1], (D(2027, 3, 31), Decimal("633.33")))
        self.assertEqual(asset.accumulated(), Decimal("7847.30"))
        self.assertEqual(self.balance(self.depreciation), Decimal("7847.30"))

    def test_s3b_extra_shift_never_takes_a_part_past_its_residual(self):
        loom = self.capitalised("56000", D(2026, 4, 1), "2800", name="Loom")
        frames = loom.split_off("Heald frames", "6000", 12)
        self.assertEqual(frames.salvage_value, Decimal("300.00"))
        loom.place_in_service(on_date=D(2026, 4, 1))
        frames.refresh_from_db()
        ShiftWorking.objects.create(asset=loom, from_date=D(2026, 4, 1), to_date=D(2026, 7, 31), shifts=3)
        ShiftWorking.objects.create(asset=loom, from_date=D(2026, 8, 1), to_date=D(2026, 12, 31), shifts=2)

        frames.depreciate(through=D(2026, 12, 31))

        self.assertEqual(self.charged(frames), [
            (D(2026, month, end), Decimal("475.00"))
            for month, end in ((4, 30), (5, 31), (6, 30), (7, 31), (8, 31), (9, 30), (10, 31))])
        self.assertEqual(self.charged(frames, EXTRA_SHIFT), [
            (D(2026, 4, 30), Decimal("475.00")), (D(2026, 5, 31), Decimal("475.00")),
            (D(2026, 6, 30), Decimal("475.00")), (D(2026, 7, 31), Decimal("475.00")),
            (D(2026, 8, 31), Decimal("237.50")), (D(2026, 9, 30), Decimal("237.50"))])
        self.assertEqual(frames.accumulated(), Decimal("5700.00"))
        # Nothing left, nothing owed: listed, it read as a month-end run never done.
        self.assertEqual(frames.periods_due(D(2027, 3, 31)), [])
        self.assertEqual(frames.monthly_charge(), Decimal("0"))

    def test_s9_brought_in_at_go_live_the_last_months_are_capped_at_what_is_left(self):
        asset = FixedAsset.objects.create(name="Old loom", category=self.category, acquisition_date=D(2012, 4, 1),
                                          in_service_date=D(2012, 4, 1), cost=Decimal("10000"),
                                          salvage_value=Decimal("500"))
        asset.place_in_service(on_date=D(2012, 4, 1))
        asset.refresh_from_db()
        # April 2012 to December 2025, 165 months of 180, in the opening balance.
        self.assertEqual(asset.opening_depreciation, Decimal("8708.33"))
        asset.depreciate(through=D(2026, 12, 31))
        self.assertEqual(asset.accumulated(), Decimal("9341.67"))  # 8,708.33 + 633.34
        ShiftWorking.objects.create(asset=asset, from_date=D(2027, 1, 1), to_date=D(2027, 2, 28), shifts=3)

        asset.depreciate(through=D(2027, 3, 31))

        self.assertEqual(self.charged(asset)[-2:], [(D(2027, 1, 31), Decimal("52.77")),
                                                    (D(2027, 2, 28), Decimal("52.78"))])
        self.assertEqual(self.charged(asset, EXTRA_SHIFT), [(D(2027, 1, 31), Decimal("52.78"))])
        self.assertEqual(asset.remaining_to_depreciate(), Decimal("0"))
        self.assertEqual(asset.periods_due(D(2027, 3, 31)), [])

    def test_r1_no_extra_shift_where_part_c_marks_the_class_nesd(self):
        electrical = AssetCategory.objects.create(
            code="ELEC", name="Electrical installations", asset_account=self.plant,
            accumulated_account=self.accumulated, expense_account=self.depreciation,
            disposal_account=self.disposal, default_life_months=120, method=DepreciationMethod.SCHEDULE_II_SLM,
            life_class=UsefulLifeClass.objects.get(code="ELEC"))
        CategoryLife.objects.create(category=electrical, applies_from=D(2014, 4, 1))
        panel = self.in_service("50000", D(2026, 4, 1), "2500", name="Panel", category=electrical)
        self.assertEqual(panel.life_months, 120)
        with self.assertRaisesMessage(ValidationError, "earns no extra shift depreciation"):
            ShiftWorking.objects.create(asset=panel, from_date=D(2026, 4, 1), to_date=D(2026, 4, 30), shifts=2)

    def test_r2_the_shift_record_is_the_machines_not_a_parts(self):
        line = self.capitalised("100000", D(2026, 4, 1), "5000", name="Extrusion line")
        screw = line.split_off("Screw and barrel", "20000", 60)
        line.place_in_service(on_date=D(2026, 4, 1))
        screw.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "the shift record is the machine's"):
            ShiftWorking.objects.create(asset=screw, from_date=D(2026, 4, 1), to_date=D(2026, 4, 30), shifts=2)

    def test_r3_r15_a_charged_month_takes_no_shift_record_and_keeps_the_one_it_was_charged_with(self):
        asset = self.in_service("120000", D(2026, 4, 15), "6000")
        span = ShiftWorking.objects.create(asset=asset, from_date=D(2026, 5, 1), to_date=D(2026, 5, 10), shifts=2)
        asset.depreciate(through=D(2026, 5, 31))
        with self.assertRaisesMessage(ValidationError, "charged through 31 May 2026"):
            ShiftWorking.objects.create(asset=asset, from_date=D(2026, 5, 20), to_date=D(2026, 5, 25), shifts=3)
        span.to_date = D(2026, 5, 12)
        with self.assertRaisesMessage(ValidationError, "charged through 31 May 2026"):
            span.save()
        with self.assertRaisesMessage(ValidationError, "charged through 31 May 2026"):
            span.delete()
        # A month not yet charged takes it, and gives it up again.
        later = ShiftWorking.objects.create(asset=asset, from_date=D(2026, 6, 1), to_date=D(2026, 6, 5), shifts=2)
        later.delete()

    def test_r4_r5_overlaps_days_before_service_and_days_to_come_are_refused(self):
        asset = self.in_service("120000", D(2026, 4, 15), "6000")
        ShiftWorking.objects.create(asset=asset, from_date=D(2026, 5, 1), to_date=D(2026, 5, 10), shifts=2)
        with self.assertRaisesMessage(ValidationError, "already covers some of these days"):
            ShiftWorking.objects.create(asset=asset, from_date=D(2026, 5, 10), to_date=D(2026, 5, 12), shifts=3)
        with self.assertRaisesMessage(ValidationError, "went into service on 15 Apr 2026"):
            ShiftWorking.objects.create(asset=asset, from_date=D(2026, 4, 14), to_date=D(2026, 4, 20), shifts=2)
        with self.assertRaises(ValidationError):
            ShiftWorking.objects.create(asset=asset, from_date=D(2027, 4, 10), to_date=D(2027, 4, 20), shifts=2)


class CategoryLifeTests(ScheduleIIFixture):
    def test_r6_r16_a_life_is_never_dated_into_or_removed_from_a_charged_month(self):
        asset = self.in_service("120000", D(2026, 4, 15), "6000")
        asset.depreciate(through=D(2026, 12, 31))
        with self.assertRaisesMessage(ValidationError, "charged through 31 Dec 2026"):
            CategoryLife.objects.create(category=self.category, applies_from=D(2026, 12, 1), life_months=120,
                                        justification="Worn")
        with self.assertRaisesMessage(ValidationError, "charged through 31 Dec 2026"):
            CategoryLife.objects.get(applies_from=D(2012, 4, 1)).delete()
        # The edit path: a row dated after the last charge moves and goes freely; once charged at, it is fixed.
        row = CategoryLife.objects.create(category=self.category, applies_from=D(2027, 2, 1), life_months=120,
                                          justification="Worn")
        row.applies_from = D(2027, 3, 1)
        row.save()
        asset.depreciate(through=D(2027, 3, 31))
        row.life_months = 100
        with self.assertRaisesMessage(ValidationError, "charged through 31 Mar 2027"):
            row.save()

    def test_r7_r8_a_life_starts_on_the_first_and_departs_from_part_c_only_with_a_reason(self):
        with self.assertRaisesMessage(ValidationError, "first of a month"):
            CategoryLife.objects.create(category=self.category, applies_from=D(2027, 5, 15), life_months=180)
        with self.assertRaisesMessage(ValidationError, "justification"):
            CategoryLife.objects.create(category=self.category, applies_from=D(2027, 5, 1), life_months=120)
        # Left empty, it is Part C's: 15 years.
        self.assertEqual(CategoryLife.objects.create(category=self.category,
                                                     applies_from=D(2027, 5, 1)).life_months, 180)

    def test_r9_a_residual_above_five_percent_needs_the_categorys_justification(self):
        asset = self.capitalised("120000", D(2026, 4, 15), "6000.01")
        with self.assertRaisesMessage(ValidationError, "above 5% of its cost (6000.00)"):
            asset.place_in_service(on_date=D(2026, 4, 15))
        with self.assertRaisesMessage(ValidationError, "justification"):
            self.category.residual_percent = Decimal("10")
            self.category.save()
        self.category.residual_justification = "Sold as scrap by weight: steel holds ten per cent."
        self.category.save()
        asset.place_in_service(on_date=D(2026, 4, 15))

    def test_r10_written_down_value_needs_a_residual(self):
        self.category.method = DepreciationMethod.SCHEDULE_II_WDV
        self.category.save()
        asset = self.capitalised("100000", D(2026, 10, 10), "0")
        with self.assertRaisesMessage(ValidationError, "runs down to a residual"):
            asset.place_in_service(on_date=D(2026, 10, 10))

    def test_a_category_with_no_life_on_the_day_is_refused(self):
        bare = AssetCategory.objects.create(
            code="NEW", name="New", asset_account=self.plant, accumulated_account=self.accumulated,
            expense_account=self.depreciation, disposal_account=self.disposal, default_life_months=60,
            method=DepreciationMethod.SCHEDULE_II_SLM)
        asset = self.capitalised("1000", D(2026, 4, 1), "50", category=bare)
        with self.assertRaisesMessage(ValidationError, "has no useful life from 01 Apr 2026"):
            asset.place_in_service(on_date=D(2026, 4, 1))


class WrittenDownValueTests(ScheduleIIFixture):
    def test_s6_written_down_value_at_the_rate_that_reaches_the_residual(self):
        self.assertEqual(wdv_rate("5000", "100000", 180), Decimal("0.1810"))
        self.category.method = DepreciationMethod.SCHEDULE_II_WDV
        self.category.save()
        asset = self.in_service("100000", D(2026, 10, 10), "5000")

        asset.depreciate(through=D(2027, 3, 31))

        # 18,100 a year: October 22/31 of a month, then the year's total to date less the months before.
        self.assertEqual(self.charged(asset), [
            (D(2026, 10, 31), Decimal("1070.43")), (D(2026, 11, 30), Decimal("1508.33")),
            (D(2026, 12, 31), Decimal("1508.34")), (D(2027, 1, 31), Decimal("1508.33")),
            (D(2027, 2, 28), Decimal("1508.33")), (D(2027, 3, 31), Decimal("1508.34"))])
        self.assertEqual(asset.net_book_value(), Decimal("91387.90"))

    def test_s6_the_next_year_runs_on_the_written_down_value(self):
        self.category.method = DepreciationMethod.SCHEDULE_II_WDV
        self.category.save()
        asset = self.in_service("100000", D(2026, 10, 10), "5000")
        with the_plants_day(D(2027, 5, 15)):
            asset.depreciate(through=D(2027, 4, 30))
        # 91,387.90 x 18.10% / 12.
        self.assertEqual(self.charged(asset)[-1], (D(2027, 4, 30), Decimal("1378.43")))


class ComponentTests(ScheduleIIFixture):
    def extrusion_line(self):
        line = self.capitalised("100000", D(2026, 4, 1), "5000", name="Extrusion line")
        screw = line.split_off("Screw and barrel", "20000", 60)
        line.place_in_service(on_date=D(2026, 4, 1))
        line.refresh_from_db()
        screw.refresh_from_db()
        return line, screw

    def test_s4_a_part_replaced_goes_off_at_its_book_value_and_the_new_one_runs_its_own_life(self):
        line, screw = self.extrusion_line()
        self.assertEqual((line.cost, line.salvage_value), (Decimal("80000.00"), Decimal("4000.00")))
        self.assertEqual((screw.cost, screw.salvage_value, screw.status), (Decimal("20000.00"), Decimal("1000.00"),
                                                                          AssetStatus.IN_SERVICE))
        # Its bill's line has capitalised the whole of it still: nothing back in the purchases account.
        self.assertEqual(line.bill_line.amount_in_its_account(), Decimal("0"))
        line.depreciate(through=D(2026, 10, 31))
        screw.depreciate(through=D(2026, 10, 31))

        spare = self.capitalised("24000", D(2026, 11, 16), "1200", name="Screw and barrel, new", life=60)
        spare.parent, spare.replaced_part = line, screw
        spare.save()
        spare.place_in_service(on_date=D(2026, 11, 16))

        screw.refresh_from_db()
        self.assertEqual((screw.status, screw.disposed_on, screw.retired_by), (AssetStatus.DISPOSED, D(2026, 11, 16),
                                                                               spare))
        # The old part to 15 November: 316.67 a month, then half of November, 2,375.00 in all; 17,625.00 written off.
        self.assertEqual(self.charged(screw)[-2:], [(D(2026, 10, 31), Decimal("316.67")),
                                                    (D(2026, 11, 15), Decimal("158.33"))])
        self.assertEqual(screw.accumulated(), Decimal("2375.00"))
        self.assertEqual(self.balance(self.disposal), Decimal("17625.00"))

        line.depreciate(through=D(2027, 3, 31))
        spare.depreciate(through=D(2027, 3, 31))
        self.assertEqual(self.charged(spare), [
            (D(2026, 11, 30), Decimal("190.00")), (D(2026, 12, 31), Decimal("380.00")),
            (D(2027, 1, 31), Decimal("380.00")), (D(2027, 2, 28), Decimal("380.00")),
            (D(2027, 3, 31), Decimal("380.00"))])
        self.assertEqual(line.accumulated(), Decimal("5066.67"))
        self.assertTrue(all(row["difference"] == 0 for row in register_against_ledger(D(2027, 3, 31))))

    def test_r12_a_replaced_part_comes_back_only_once_its_replacement_is_gone(self):
        line, screw = self.extrusion_line()
        spare = self.capitalised("24000", D(2026, 11, 16), "1200", name="Screw and barrel, new", life=60)
        spare.parent, spare.replaced_part = line, screw
        spare.save()
        line.depreciate(through=D(2026, 10, 31))
        screw.depreciate(through=D(2026, 10, 31))
        spare.place_in_service(on_date=D(2026, 11, 16))
        screw.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "dispose of"):
            screw.reinstate()

    def test_r13_a_replacement_replaces_a_part_of_its_own_machine(self):
        line, screw = self.extrusion_line()
        other = self.capitalised("30000", D(2026, 4, 1), "1500", name="Other machine")
        stray = self.capitalised("2000", D(2026, 5, 1), "100", name="Stray part", life=24)
        stray.parent, stray.replaced_part = other, screw
        with self.assertRaisesMessage(ValidationError, "nothing of it to replace"):
            stray.save()

    def test_r11_r14_a_part_goes_into_service_with_its_machine_and_costs_less_than_it(self):
        line = self.capitalised("100000", D(2026, 4, 1), "5000", name="Extrusion line")
        with self.assertRaisesMessage(ValidationError, "and less than the"):
            line.split_off("Everything", "100000", 60)
        screw = line.split_off("Screw and barrel", "20000", 60)
        with self.assertRaisesMessage(ValidationError, "goes into service with it"):
            screw.place_in_service(on_date=D(2026, 4, 1))

    def test_a_part_split_off_rejoins_its_draft_machine(self):
        line = self.capitalised("100000", D(2026, 4, 1), "5000", name="Extrusion line")
        screw = line.split_off("Screw and barrel", "20000", 60)
        screw.rejoin()
        line.refresh_from_db()
        self.assertEqual((line.cost, line.salvage_value), (Decimal("100000.00"), Decimal("5000.00")))
        self.assertFalse(FixedAsset.objects.filter(pk=screw.pk).exists())

    def test_a_part_split_off_one_unit_is_not_counted_as_another(self):
        # O903: two extruders on one line, 60,000.00 each. The part split off the first counted as a unit of its own,
        # so with the second undone the line read as capitalised in full and the second could not come back.
        from apps.purchasing.models import Bill, BillLine

        bill = Bill.objects.create(vendor=self.vendor, bill_date=D(2026, 4, 1), payable_account=self.payable,
                                   currency=self.usd)
        line = BillLine.objects.create(bill=bill, description="Extruder", quantity=Decimal("2"),
                                       unit_price=Decimal("60000"), expense_account=self.expense)
        bill.post()
        first, second = line.capitalise_as_asset(self.category, name="Extruder", salvage_value="3000")
        first.split_off("Screw and barrel", "20000", 60)
        second.uncapitalise()
        again = line.capitalise_as_asset(self.category, name="Extruder", salvage_value="3000")
        # What is left in the line's account: 1,20,000 less the first (40,000) and its part (20,000).
        self.assertEqual([asset.cost for asset in again], [Decimal("60000.00")])
        # Both units stand now, the part with the first: nothing is left to capitalise.
        with self.assertRaisesMessage(ValidationError, "already been capitalised"):
            line.capitalise_as_asset(self.category, name="Extruder")

    def test_undoing_the_capitalisation_takes_its_parts_with_it(self):
        line = self.capitalised("100000", D(2026, 4, 1), "5000", name="Extrusion line")
        screw = line.split_off("Screw and barrel", "20000", 60)
        with self.assertRaisesMessage(ValidationError, "stands on its capitalisation"):
            screw.uncapitalise()
        line.uncapitalise()
        screw.refresh_from_db()
        self.assertEqual(screw.status, AssetStatus.CANCELLED)
        self.assertEqual(self.balance(self.plant), Decimal("0"))
        self.assertEqual(line.bill_line.amount_in_its_account(), Decimal("100000.00"))

    def test_a_machine_sold_takes_its_parts_and_brings_them_back_reinstated(self):
        line, screw = self.extrusion_line()
        line.depreciate(through=D(2026, 10, 31))
        screw.depreciate(through=D(2026, 10, 31))
        line.dispose(on_date=D(2026, 11, 1), proceeds=Decimal("90000"), paid_into=self.bank)
        screw.refresh_from_db()
        self.assertEqual((screw.status, screw.retired_by), (AssetStatus.DISPOSED, line))
        self.assertEqual(self.balance(self.plant), Decimal("0"))
        with self.assertRaisesMessage(ValidationError, "reinstate"):
            screw.reinstate()
        line.reinstate()
        screw.refresh_from_db()
        self.assertEqual((screw.status, screw.retired_by), (AssetStatus.IN_SERVICE, None))
        self.assertEqual(self.balance(self.plant), Decimal("100000.00"))


class FixedAssetScheduleTests(ScheduleIIFixture):
    def test_s8_the_schedule_for_the_year_foots_both_blocks(self):
        a1 = self.in_service("60000", D(2026, 2, 1), "3000", name="A1")
        a1.depreciate(through=D(2026, 12, 31))
        a1.dispose(on_date=D(2027, 1, 20), proceeds=Decimal("50000"), paid_into=self.bank)
        s1 = self.in_service("120000", D(2026, 4, 15), "6000", name="S1")
        s1.depreciate(through=D(2027, 3, 31))

        schedule = fixed_asset_schedule(D(2026, 4, 1), D(2027, 3, 31))

        [row] = schedule["rows"]
        self.assertEqual({name: row[name] for name in (
            "gross_opening", "additions", "disposals", "gross_adjustments", "gross_closing",
            "depreciation_opening", "depreciation_for_period", "depreciation_on_disposals",
            "depreciation_adjustments", "depreciation_closing", "net_opening", "net_closing")}, {
            "gross_opening": Decimal("60000.00"), "additions": Decimal("120000.00"),
            "disposals": Decimal("60000.00"), "gross_adjustments": Decimal("0"),
            "gross_closing": Decimal("120000.00"),
            "depreciation_opening": Decimal("633.33"), "depreciation_for_period": Decimal("10348.53"),
            "depreciation_on_disposals": Decimal("3677.42"), "depreciation_adjustments": Decimal("0"),
            "depreciation_closing": Decimal("7304.44"),
            "net_opening": Decimal("59366.67"), "net_closing": Decimal("112695.56"),
        })
        self.assertEqual((row["method"], row["life_months"], row["part_c_life_years"], row["residual_percent"]),
                         ("Straight line, Schedule II", 180, 15, Decimal("5.00")))
        self.assertEqual(schedule["totals"]["net_closing"], Decimal("112695.56"))

    def test_a_capitalisation_undone_in_the_year_is_an_adjustment(self):
        line = self.capitalised("12000", D(2026, 3, 1), "600", name="Crated")
        line.uncapitalise(on_date=D(2026, 6, 1))
        [row] = fixed_asset_schedule(D(2026, 4, 1), D(2027, 3, 31))["rows"]
        self.assertEqual((row["gross_opening"], row["gross_adjustments"], row["gross_closing"]),
                         (Decimal("12000.00"), Decimal("-12000.00"), Decimal("0")))


class ScheduleIIApiTests(ScheduleIIFixture):
    """Through the API as the people who do it (apps/core/tests_roles.py's roles), and as one who may not."""

    def test_the_controller_dates_a_life_and_the_bookkeeper_may_not(self):
        controller, bookkeeper = self.as_role("Controller"), self.as_role("Bookkeeper")
        body = {"category": self.category.pk, "applies_from": "2027-05-01", "life_months": 120,
                "justification": "Three shifts since May: the dies wear out."}

        self.assertEqual(bookkeeper.post("/api/assets/category-lives/", body, format="json").status_code, 403)
        made = controller.post("/api/assets/category-lives/", body, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual((made.json()["life_months"], made.json()["statutory_months"]), (120, 180))
        refused = controller.post("/api/assets/category-lives/", {**body, "applies_from": "2027-06-01",
                                                                  "justification": ""}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("justification", refused.json())
        self.assertEqual(bookkeeper.get("/api/assets/category-lives/").status_code, 200)
        self.assertEqual(controller.delete(f"/api/assets/category-lives/{made.json()['id']}/").status_code, 204)

    def test_the_controller_capitalises_a_bill_line_on_its_categorys_residual(self):
        # O902 over the API: nothing typed takes the category's 5%, 6,000.00 of 1,20,000; 0 typed is a residual (the
        # money reader refused it, "It must be above nothing"); one below nothing is refused beside the field.
        controller = self.as_role("Controller")
        line = self.bought("120000", D(2026, 4, 15))
        made = controller.post(f"/api/purchasing/bills/{line.bill_id}/capitalise/",
                               {"line": line.pk, "category": self.category.pk}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.json()[0]["salvage_value"], "6000.00")
        line = self.bought("120000", D(2026, 4, 15), name="Typed nothing")
        refused = controller.post(f"/api/purchasing/bills/{line.bill_id}/capitalise/",
                                  {"line": line.pk, "category": self.category.pk, "salvage_value": "-1"},
                                  format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("salvage_value", refused.json())
        made = controller.post(f"/api/purchasing/bills/{line.bill_id}/capitalise/",
                               {"line": line.pk, "category": self.category.pk, "salvage_value": "0"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.json()[0]["salvage_value"], "0.00")

    def test_the_controller_splits_a_part_off_a_draft_and_rejoins_it(self):
        line = self.capitalised("100000", D(2026, 4, 1), "5000", name="Extrusion line")
        controller = self.as_role("Controller")
        body = {"name": "Screw and barrel", "cost": "20000", "life_months": 60}

        self.assertEqual(self.as_role("Bookkeeper").post(f"/api/assets/assets/{line.pk}/split-off/", body,
                                                         format="json").status_code, 403)
        made = controller.post(f"/api/assets/assets/{line.pk}/split-off/", body, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual((made.json()["parent"], made.json()["cost"], made.json()["salvage_value"]),
                         (line.pk, "20000.00", "1000.00"))
        self.assertEqual(controller.get(f"/api/assets/assets/{line.pk}/").json()["cost"], "80000.00")
        back = controller.post(f"/api/assets/assets/{made.json()['id']}/rejoin/", {}, format="json")
        self.assertEqual(back.status_code, 200, back.content)
        self.assertEqual(back.json()["cost"], "100000.00")

    def test_the_bookkeeper_keys_in_the_shift_record_and_takes_it_back(self):
        asset = self.in_service("120000", D(2026, 4, 15), "6000")
        bookkeeper = self.as_role("Bookkeeper")
        body = {"asset": asset.pk, "from_date": "2027-01-21", "to_date": "2027-02-20", "shifts": 2}

        self.assertEqual(self.as_role("Sales Rep").post("/api/assets/shift-workings/", body,
                                                        format="json").status_code, 403)
        made = bookkeeper.post("/api/assets/shift-workings/", body, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual(made.json()["days"], 31)
        self.assertEqual(bookkeeper.delete(f"/api/assets/shift-workings/{made.json()['id']}/").status_code, 204)
        asset.depreciate(through=D(2027, 1, 31))
        refused = bookkeeper.post("/api/assets/shift-workings/", body, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("charged through 31 Jan 2027", str(refused.json()))

    def test_the_schedule_reads_as_the_notes_print_it(self):
        a1 = self.in_service("60000", D(2026, 2, 1), "3000", name="A1")
        a1.depreciate(through=D(2026, 12, 31))
        a1.dispose(on_date=D(2027, 1, 20), proceeds=Decimal("50000"), paid_into=self.bank)
        self.in_service("120000", D(2026, 4, 15), "6000", name="S1").depreciate(through=D(2027, 3, 31))
        url = "/api/assets/assets/schedule/?start=2026-04-01&end=2027-03-31"

        self.assertEqual(self.as_role("Sales Rep").get(url).status_code, 403)
        answer = self.as_role("Bookkeeper").get(url)
        self.assertEqual(answer.status_code, 200, answer.content)
        [row] = answer.json()["rows"]
        self.assertEqual((row["gross_opening"], row["additions"], row["disposals"], row["gross_closing"]),
                         ("60000.00", "120000.00", "60000.00", "120000.00"))
        self.assertEqual((row["depreciation_opening"], row["depreciation_for_period"],
                          row["depreciation_on_disposals"], row["depreciation_closing"]),
                         ("633.33", "10348.53", "3677.42", "7304.44"))
        self.assertEqual((row["net_opening"], row["net_closing"]), ("59366.67", "112695.56"))
        self.assertEqual(self.as_role("Controller").get(
            "/api/assets/assets/schedule/?start=2026-04-01").status_code, 400)


class AfterReview(ScheduleIIFixture):
    """What the w3-acct review found (calc_w3-acct/review_fix.py: R1 to R6, F1 to F8), each as the fact it protects."""

    def extrusion_line(self):
        line = self.capitalised("100000", D(2026, 4, 1), "5000", name="Extrusion line")
        screw = line.split_off("Screw and barrel", "20000", 60)
        line.place_in_service(on_date=D(2026, 4, 1))
        line.refresh_from_db()
        screw.refresh_from_db()
        return line, screw

    def replacement(self, line, old, on=D(2026, 11, 16), price="24000", name="Screw and barrel, new"):
        spare = self.capitalised(price, on, str(Decimal(price) / 20), name=name, life=60)
        spare.parent, spare.replaced_part = line, old
        spare.save()
        spare.place_in_service(on_date=on)
        spare.refresh_from_db()
        return spare


class ASplitPartStaysOnItsMachineTests(AfterReview):
    def test_r1_its_machine_is_not_cleared_nor_changed_and_it_is_not_uncapitalised_alone(self):
        line = self.capitalised("100000", D(2026, 4, 1), "5000", name="Extrusion line")
        other = self.capitalised("30000", D(2026, 4, 1), "1500", name="Other machine")
        screw = line.split_off("Screw and barrel", "20000", 60)
        controller = self.as_role("Controller")
        for parent in (None, other.pk):
            moved = controller.patch(f"/api/assets/assets/{screw.pk}/", {"parent": parent}, format="json")
            self.assertEqual(moved.status_code, 400, moved.content)
            self.assertIn("stays a part of", str(moved.json()))
        self.assertEqual(FixedAsset.objects.get(pk=screw.pk).parent_id, line.pk)
        # What else is on it is still corrected on the draft.
        self.assertEqual(controller.patch(f"/api/assets/assets/{screw.pk}/", {"name": "Screw"},
                                          format="json").status_code, 200)
        # Written around save(), the link gone: the entry it shares with the machine is still not undone under it.
        FixedAsset.objects.filter(pk=screw.pk).update(parent=None)
        with self.assertRaisesMessage(ValidationError, "stands on the capitalisation of FA-draft"):
            FixedAsset.objects.get(pk=screw.pk).uncapitalise(on_date=D(2026, 4, 10))
        self.assertEqual(self.balance(self.plant), Decimal("130000.00"))
        self.assertTrue(all(row["difference"] == 0 for row in register_against_ledger(D(2026, 4, 30))))

    def test_a_part_bought_on_a_bill_of_its_own_is_still_linked_and_unlinked(self):
        line = self.capitalised("100000", D(2026, 4, 1), "5000", name="Extrusion line")
        spare = self.capitalised("24000", D(2026, 4, 1), "1200", name="Spare screw", life=60)
        controller = self.as_role("Controller")
        self.assertEqual(controller.patch(f"/api/assets/assets/{spare.pk}/", {"parent": line.pk},
                                          format="json").status_code, 200)
        unlinked = controller.patch(f"/api/assets/assets/{spare.pk}/", {"parent": None}, format="json")
        self.assertEqual(unlinked.status_code, 200, unlinked.content)
        self.assertFalse(unlinked.json()["split_off"])
        FixedAsset.objects.get(pk=spare.pk).uncapitalise(on_date=D(2026, 4, 10))
        self.assertEqual(self.balance(self.plant), Decimal("100000.00"))


class AReinstatedPartTests(AfterReview):
    def test_r3_a_replacement_is_not_reinstated_while_the_part_it_replaced_stands_again(self):
        line, screw = self.extrusion_line()
        spare = self.replacement(line, screw)
        spare.dispose(on_date=D(2026, 12, 1))
        screw.refresh_from_db()
        screw.reinstate()  # its replacement is gone: allowed
        spare.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "FA-2026-00002 Screw and barrel, which it replaced, is in "
                                                       "service"):
            spare.reinstate()
        # The machine and one screw: 80,000 + 20,000 on the asset account, not 1,24,000.
        self.assertEqual(self.balance(self.plant), Decimal("100000.00"))
        # The other way round: the old screw goes again, and the new one comes back in its place.
        screw.refresh_from_db()
        screw.dispose(on_date=D(2026, 12, 2))
        FixedAsset.objects.get(pk=spare.pk).reinstate()
        self.assertEqual(self.balance(self.plant), Decimal("104000.00"))

    def test_r3_down_a_chain_of_replacements_one_part_fills_the_place(self):
        line, screw = self.extrusion_line()
        second = self.replacement(line, screw)
        third = self.replacement(line, second, on=D(2027, 2, 1), price="26000", name="Screw and barrel, third")
        screw.refresh_from_db()
        # Its own replacement is gone, but the part that took that one's place is in service.
        with self.assertRaisesMessage(ValidationError, "FA-2027-00001 Screw and barrel, third, in the same "
                                                       "place on the machine, is in service"):
            screw.reinstate()
        self.assertEqual(self.balance(self.plant), Decimal("106000.00"))
        self.assertEqual(third.status, AssetStatus.IN_SERVICE)

    def test_r4_a_part_scrapped_alone_is_not_reinstated_onto_a_machine_sold_since(self):
        line, screw = self.extrusion_line()
        line.depreciate(through=D(2026, 10, 31))
        screw.depreciate(through=D(2026, 10, 31))
        self.assertEqual(screw.accumulated(), Decimal("2216.67"))
        screw.dispose(on_date=D(2026, 11, 1))
        line.refresh_from_db()
        line.dispose(on_date=D(2026, 12, 1), proceeds=Decimal("50000"), paid_into=self.bank)
        screw.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "is a component of FA-2026-00001 Extrusion line, which is "
                                                       "disposed of"):
            screw.reinstate()
        self.assertEqual((self.balance(self.plant), self.balance(self.accumulated)), (Decimal("0"), Decimal("0")))
        # The reverse: the machine back, the part comes back onto it.
        line.reinstate()
        FixedAsset.objects.get(pk=screw.pk).reinstate()
        self.assertEqual(self.balance(self.plant), Decimal("100000.00"))

    def test_r4_a_replaced_part_is_not_reinstated_once_its_machine_took_the_new_one_with_it(self):
        line, screw = self.extrusion_line()
        spare = self.replacement(line, screw)
        line.refresh_from_db()
        line.dispose(on_date=D(2027, 1, 1), proceeds=Decimal("60000"), paid_into=self.bank)
        spare.refresh_from_db()
        self.assertEqual((spare.status, spare.retired_by_id), (AssetStatus.DISPOSED, line.pk))
        screw.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "which is disposed of"):
            screw.reinstate()
        # The machine reinstated brings back the part it took, and the old one still waits on it.
        line.refresh_from_db()
        line.reinstate()
        screw.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "which replaced it, is in service"):
            screw.reinstate()
        self.assertEqual(self.balance(self.plant), Decimal("104000.00"))


class AShiftRecordAfterAPartWentTests(AfterReview):
    def test_f7_the_machines_month_takes_its_shift_record_after_a_part_was_replaced_in_it(self):
        line, screw = self.extrusion_line()
        line.depreciate(through=D(2026, 10, 31))
        screw.depreciate(through=D(2026, 10, 31))
        spare = self.replacement(line, screw)
        span = ShiftWorking.objects.create(asset=line, from_date=D(2026, 11, 1), to_date=D(2026, 11, 30), shifts=2)
        line.depreciate(through=D(2026, 11, 30))
        spare.depreciate(through=D(2026, 11, 30))
        # 76,000 x 15 / (30 x 180); the new screw 22,800 x 7.5 / (30 x 60) for 16 to 30 November.
        self.assertEqual(self.charged(line, EXTRA_SHIFT), [(D(2026, 11, 30), Decimal("211.11"))])
        self.assertEqual(self.charged(spare), [(D(2026, 11, 30), Decimal("190.00"))])
        self.assertEqual(self.charged(spare, EXTRA_SHIFT), [(D(2026, 11, 30), Decimal("95.00"))])
        # The old screw was charged to 15 November before the record was keyed: it stands as charged.
        screw.refresh_from_db()
        self.assertEqual((screw.accumulated(), self.charged(screw, EXTRA_SHIFT)), (Decimal("2375.00"), []))
        # Once the machine's November is charged the record is fixed, as before.
        with self.assertRaisesMessage(ValidationError, "charged through 30 Nov 2026"):
            span.delete()

    def test_f7_a_part_scrapped_alone_mid_month_does_not_hold_up_the_machines_record_nor_its_removal(self):
        line, screw = self.extrusion_line()
        line.depreciate(through=D(2026, 10, 31))
        screw.depreciate(through=D(2026, 10, 31))
        screw.dispose(on_date=D(2026, 11, 16))
        span = ShiftWorking.objects.create(asset=line, from_date=D(2026, 11, 1), to_date=D(2026, 11, 30), shifts=2)
        span.delete()  # its reverse, while the machine's November is not charged
        ShiftWorking.objects.create(asset=line, from_date=D(2026, 11, 1), to_date=D(2026, 11, 30), shifts=2)
        line.depreciate(through=D(2026, 11, 30))
        self.assertEqual(self.charged(line, EXTRA_SHIFT), [(D(2026, 11, 30), Decimal("211.11"))])


class ALifeStaysWhereItWasChargedTests(AfterReview):
    def test_r5_a_life_charged_at_is_not_moved_to_another_category(self):
        row = CategoryLife.objects.create(category=self.category, applies_from=D(2026, 6, 1), life_months=120,
                                          justification="Worn dies.")
        asset = self.in_service("120000", D(2026, 4, 15), "6000")
        asset.depreciate(through=D(2026, 12, 31))
        other = AssetCategory.objects.create(
            code="OTHER", name="Other", asset_account=self.plant, accumulated_account=self.accumulated,
            expense_account=self.depreciation, disposal_account=self.disposal, default_life_months=60,
            method=DepreciationMethod.SCHEDULE_II_SLM)
        controller = self.as_role("Controller")
        moved = controller.patch(f"/api/assets/category-lives/{row.pk}/", {"category": other.pk}, format="json")
        self.assertEqual(moved.status_code, 400, moved.content)
        self.assertIn("charged through 31 Dec 2026", str(moved.json()))
        asset = FixedAsset.objects.get(pk=asset.pk)
        asset.depreciate(through=D(2027, 1, 31))
        # 1,13,028.89 from June over 118 7/15 months: December and January alike.
        self.assertEqual(self.charged(asset)[-2:], [(D(2026, 12, 31), Decimal("954.10")),
                                                    (D(2027, 1, 31), Decimal("954.10"))])
        # A row nothing was charged at moves freely, either way.
        later = CategoryLife.objects.create(category=self.category, applies_from=D(2027, 5, 1), life_months=120,
                                            justification="Worn dies.")
        self.assertEqual(controller.patch(f"/api/assets/category-lives/{later.pk}/", {"category": other.pk},
                                          format="json").status_code, 200)


class TheNotesPrintThePolicyKeptTests(AfterReview):
    def test_f8_a_category_changed_for_assets_to_come_does_not_rewrite_a_past_year(self):
        s1 = self.in_service("120000", D(2026, 4, 15), "6000", name="S1")
        s1.depreciate(through=D(2027, 3, 31))
        self.category.method = DepreciationMethod.SCHEDULE_II_WDV
        self.category.residual_percent = Decimal("10")
        self.category.residual_justification = "Scrap by weight."
        self.category.life_class = UsefulLifeClass.objects.get(code="PM-CPP")  # 25 years, for assets to come
        self.category.save()
        [row] = fixed_asset_schedule(D(2026, 4, 1), D(2027, 3, 31))["rows"]
        self.assertEqual((row["method"], row["residual_percent"], row["residual_justification"], row["part_c"],
                          row["part_c_life_years"]),
                         ("Straight line, Schedule II", Decimal("5.00"), "",
                          str(UsefulLifeClass.objects.get(code="PM-GEN")), 15))

    def test_f8_the_justification_printed_is_the_one_its_residual_went_into_service_under(self):
        self.category.residual_percent = Decimal("10")
        self.category.residual_justification = "Steel holds ten per cent as scrap."
        self.category.save()
        asset = self.in_service("120000", D(2026, 4, 15), "12000", name="S1")
        self.assertEqual(asset.residual_justification, "Steel holds ten per cent as scrap.")
        self.category.residual_justification = "Sold by weight to the foundry."
        self.category.save()
        [row] = fixed_asset_schedule(D(2026, 4, 1), D(2027, 3, 31))["rows"]
        self.assertEqual((row["residual_percent"], row["residual_justification"]),
                         (Decimal("10.00"), "Steel holds ten per cent as scrap."))

    def test_f8_a_residual_within_five_per_cent_keeps_no_justification_and_the_api_does_not_set_one(self):
        self.category.residual_percent = Decimal("10")
        self.category.residual_justification = "Steel holds ten per cent as scrap."
        self.category.save()
        asset = self.in_service("120000", D(2026, 4, 15), "6000", name="S1")
        self.assertEqual(asset.residual_justification, "")
        changed = self.as_role("Controller").patch(f"/api/assets/assets/{asset.pk}/",
                                                   {"residual_justification": "Typed."}, format="json")
        self.assertEqual(changed.status_code, 200, changed.content)
        self.assertEqual(changed.json()["residual_justification"], "")
        self.assertEqual(FixedAsset.objects.get(pk=asset.pk).residual_justification, "")


# Slow: it unwinds the later migrations and replays them.
@tag("migration")
class TheJustificationKeptOnUpgradeMigrationTests(TransactionTestCase):
    """
    Upgraded, an asset already in service with a residual above 5% of its cost keeps its category's justification,
    which is what the notes printed for it until now; one within 5%, a draft and a cancelled asset keep none.
    """

    before = [("assets", "0010_schedule_ii_depreciation")]
    after = [("assets", "0011_residual_justification_kept")]

    def test_each_asset_above_five_per_cent_keeps_the_justification_printed_for_it(self):
        from django.db.migrations.executor import MigrationExecutor

        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        apps = executor.loader.project_state(self.before).apps
        now = executor.loader.project_state(executor.loader.graph.leaf_nodes()).apps
        account = now.get_model("accounting", "Account")
        plant, accumulated, expense = (account.objects.create(code=code, name=code, account_type=kind) for code, kind in (
            ("1500", "asset"), ("1590", "asset"), ("6100", "expense")))
        category = apps.get_model("assets", "AssetCategory").objects.create(
            code="PLANT", name="Plant", asset_account_id=plant.pk, accumulated_account_id=accumulated.pk,
            expense_account_id=expense.pk, method="schedule_ii_slm", residual_percent=Decimal("10"),
            residual_justification="Scrap by weight.")
        asset = apps.get_model("assets", "FixedAsset")

        def made(name, status, salvage, method="schedule_ii_slm"):
            asset.objects.create(name=name, category=category, status=status, cost=Decimal("120000"),
                                 salvage_value=Decimal(salvage), acquisition_date=datetime.date(2026, 4, 1),
                                 life_months=180, method=method if status != "draft" else "")

        made("Above, in service", "in_service", "12000")
        made("Above, disposed", "disposed", "6000.01")
        made("At five per cent", "in_service", "6000")
        made("Straight line", "in_service", "12000", method="straight_line")
        made("A draft", "draft", "12000")
        made("Cancelled", "cancelled", "12000")

        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        asset = executor.loader.project_state(self.after).apps.get_model("assets", "FixedAsset")
        self.assertEqual(sorted(asset.objects.values_list("name", "residual_justification")), [
            ("A draft", ""), ("Above, disposed", "Scrap by weight."), ("Above, in service", "Scrap by weight."),
            ("At five per cent", ""), ("Cancelled", ""), ("Straight line", "")])
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
