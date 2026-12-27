"""
The rest of the old system brought in at go-live: a tape, a fabric and
a bag specification in turn, each with its bill of materials built; the
order book, confirmed; a loom two years into a five-year life with
48,000 of its 120,000 already depreciated, which this system does not
depreciate again; a salary structure; a price list and a vendor's price.
"""

import datetime
from decimal import Decimal

from apps.accounting.models import Account, AccountType
from apps.assets.models import AssetCategory, FixedAsset
from apps.assets.tests import the_plants_day
from apps.core.models import Party, PartyRole, PartyRoleAssignment, UnitOfMeasure, UnitOfMeasureCategory
from apps.hr.models import Employee
from apps.hr.payroll import ComponentBasis, ComponentKind, EmployeeCompensation, PayComponent
from apps.inventory.models import Item
from apps.manufacturing.woven import BagSpecification, FabricSpecification, TapeSpecification
from apps.purchasing.models import PurchaseOrder, VendorPrice
from apps.sales.models import PriceList, PriceListItem, SalesOrder

from .importer import run, template
from .tests import ImportTestCase


class SpecificationsTests(ImportTestCase):
    def setUp(self):
        super().setUp()
        self.kg = UnitOfMeasure.objects.create(code="kg", name="Kilogramme", category=UnitOfMeasureCategory.WEIGHT)
        self.pcs = UnitOfMeasure.objects.create(code="pcs", name="Pieces", category=UnitOfMeasureCategory.COUNT)
        for sku, name, uom in (("GRAN", "PP granule", self.kg), ("FILL", "Filler", self.kg), ("TAPE-1", "Tape", self.kg),
                               ("FAB-1", "Fabric", self.kg), ("THREAD", "Thread", self.kg), ("BAG-1", "Sack 60 x 100", self.pcs)):
            Item.objects.create(sku=sku, name=name, uom=uom)

    TAPE = ("code,name,tape_item,denier,tape_width_mm,virgin_granule,filler_item,filler_percent\n"
            "T-1,Tape 1000 D,TAPE-1,1000,2.5,GRAN,FILL,8\n")
    FABRIC = ("code,fabric_item,warp_tape,ends_per_inch,picks_per_inch,lay_flat_width_cm,target_gsm,weave,shrink_percent\n"
              "F-1,FAB-1,T-1,10,10,60,87,tubular,0\n")
    BAG = ("code,bag_item,fabric,bag_width_cm,bag_length_cm,bottom_hem_cm,top_hem_cm,thread_item,thread_grams_per_bag,"
           "target_grams,weight_tolerance_percent,conversion_waste_percent\n"
           "B-1,BAG-1,F-1,60,100,3,2,THREAD,1.2,110,3,2.5\n")

    def test_the_template_is_the_models_own_fields(self):
        self.assertTrue(template("bag_specs").startswith("code,name,bag_item,fabric,bag_width_cm,bag_length_cm,"))
        self.assertNotIn("bom", template("fabric_specs"))

    def test_tape_then_fabric_then_bag_each_with_its_recipe(self):
        for kind, text in (("tape_specs", self.TAPE), ("fabric_specs", self.FABRIC), ("bag_specs", self.BAG)):
            report = run(kind, text, commit=True)
            self.assertTrue(report.committed, (kind, report.errors))
        tape = TapeSpecification.objects.get(code="T-1")
        self.assertEqual((tape.denier, tape.filler_percent, tape.bom.is_computed), (Decimal("1000"), Decimal("8.000"), True))
        self.assertEqual(sorted(tape.bom.components.values_list("item__sku", flat=True)), ["FILL", "GRAN"])
        fabric = FabricSpecification.objects.get(code="F-1")
        self.assertEqual((fabric.warp_tape, fabric.weave, fabric.bom.item.sku), (tape, "tubular", "FAB-1"))
        bag = BagSpecification.objects.get(code="B-1")
        self.assertEqual((bag.fabric, bag.bom.item.sku, bag.inspection_plan is not None), (fabric, "BAG-1", True))
        self.assertEqual(sorted(bag.bom.components.values_list("item__sku", flat=True)), ["FAB-1", "THREAD"])

    def test_a_dry_run_builds_nothing_and_every_problem_is_named(self):
        self.assertEqual(run("tape_specs", self.TAPE).committed, False)
        self.assertFalse(TapeSpecification.objects.exists())
        Item.objects.create(sku="TAPE-PCS", name="Tape counted", uom=self.pcs)
        bad = self.TAPE + ("T-2,No granule,TAPE-1,1000,2.5,NOPE,,\n"
                           "T-3,Counted tape,TAPE-PCS,1000,2.5,GRAN,,\n"
                           "T-1,Twice,TAPE-1,1000,2.5,GRAN,,\n"
                           ",No code,TAPE-1,1000,2.5,GRAN,,\n"
                           "T-4,Bad number,TAPE-1,thick,2.5,GRAN,,\n")
        report = run("tape_specs", bad, commit=True)
        self.assertEqual([(row, column) for row, column, _ in report.errors],
                         [(3, "virgin_granule"), (4, ""), (5, "code"), (6, "code"), (7, "denier")])
        self.assertIn("measured in", report.errors[1][2])
        self.assertFalse(report.committed)
        self.assertFalse(TapeSpecification.objects.exists())
        missing = run("fabric_specs", self.FABRIC, commit=True)
        self.assertEqual([(row, column) for row, column, _ in missing.errors], [(2, "warp_tape")])


class OrderBookTests(ImportTestCase):
    def setUp(self):
        super().setUp()
        self.vendor = Party.objects.create(code="V-1", name="Granule House", default_currency=self.usd)
        PartyRoleAssignment.objects.create(party=self.vendor, role=PartyRole.VENDOR)
        self.second = Item.objects.create(sku="SKU-2", name="Second item", uom=self.uom)

    def test_open_sales_orders_come_in_confirmed_one_per_reference(self):
        text = ("customer,reference,date,sku,quantity,unit_price,delivery_date,warehouse\n"
                f"C-1,OLD-SO-9,2026-09-20,{self.item.sku},1000,12.50,2026-10-15,WH1\n"
                "C-1,OLD-SO-9,2026-09-20,SKU-2,250,8,2026-10-20,WH1\n"
                f"C-1,OLD-SO-10,2026-09-25,{self.item.sku},100,12.50,,\n")
        self.assertEqual((run("open_sales_orders", text).committed, SalesOrder.objects.count()), (False, 0))
        report = run("open_sales_orders", text, commit=True)
        self.assertTrue(report.committed, report.errors)
        nine = SalesOrder.objects.get(old_number="OLD-SO-9")
        self.assertEqual((nine.status, nine.lines.count(), nine.number.startswith("SO-")), ("confirmed", 2, True))
        self.assertEqual([(line.item.sku, line.quantity, line.unit_price, line.delivery_date) for line in nine.lines.order_by("pk")],
                         [(self.item.sku, Decimal("1000.0000"), Decimal("12.5000"), datetime.date(2026, 10, 15)),
                          ("SKU-2", Decimal("250.0000"), Decimal("8.0000"), datetime.date(2026, 10, 20))])
        self.assertEqual(SalesOrder.objects.get(old_number="OLD-SO-10").status, "confirmed")
        # The old order's number is not the customer's PO (O713): with no customer_po column there is none.
        self.assertEqual(set(SalesOrder.objects.values_list("reference", flat=True)), {""})
        again = run("open_sales_orders", text, commit=True)
        self.assertEqual([(row, column) for row, column, _ in again.errors], [(2, "reference"), (3, "reference"), (4, "reference")])

    def test_the_old_orders_number_is_not_printed_as_the_customers_po(self):
        """
        O713: an open order's reference column is the old system's number for it, and the import put it in the
        order's reference, which is the customer's own PO: every invoice raised against it then printed "OLD-SO-40"
        as their order, which their accounts match invoices against. It is kept as the order's old_number now; the
        customer's PO and its date come from their own columns, and either side finds the order by the old number.
        """
        from apps.sales.documents import their_order

        text = ("customer,reference,date,sku,quantity,unit_price,customer_po,customer_po_date\n"
                f"C-1,OLD-SO-40,2026-09-20,{self.item.sku},10,5,SS/PO/551,2026-09-18\n")
        report = run("open_sales_orders", text, commit=True)
        self.assertTrue(report.committed, report.errors)
        order = SalesOrder.objects.get()
        self.assertEqual((order.old_number, order.reference, order.customer_po_date),
                         ("OLD-SO-40", "SS/PO/551", datetime.date(2026, 9, 18)))
        self.assertEqual(their_order(order), "SS/PO/551 of 18 Sep 2026")
        purchase = run("open_purchase_orders", "vendor,reference,date,sku,quantity,unit_price,vendor_reference\n"
                       f"V-1,PO/OLD/42,2026-09-18,{self.item.sku},5,91.25,GH/Q/7\n", commit=True)
        self.assertTrue(purchase.committed, purchase.errors)
        self.assertEqual(PurchaseOrder.objects.values_list("old_number", "reference").get(), ("PO/OLD/42", "GH/Q/7"))
        # Brought in twice by the old number, whatever the customer's PO says: refused beside the reference column.
        again = run("open_sales_orders", text.replace("SS/PO/551", "SS/PO/552"), commit=True)
        self.assertEqual([(row, column) for row, column, _ in again.errors], [(2, "reference")])

    def test_the_old_number_is_shown_and_found_and_not_written_over_the_api(self):
        # O713, as the people who take the order book over meet it: a Sales Manager and a Purchase Manager find each
        # order by the number they knew it by, read it on the order, and cannot change it.
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        for kind, text in (("open_sales_orders", "customer,reference,date,sku,quantity,unit_price,customer_po\n"
                                                 f"C-1,OLD-SO-41,2026-09-20,{self.item.sku},10,5,SS/PO/9\n"),
                           ("open_purchase_orders", "vendor,reference,date,sku,quantity,unit_price\n"
                                                    f"V-1,PO/OLD/43,2026-09-18,{self.item.sku},5,91.25\n")):
            self.assertTrue(run(kind, text, commit=True).committed)
        for role, url, old, model in (
                ("Sales Manager", "/api/sales/sales-orders/", "OLD-SO-41", SalesOrder),
                ("Purchase Manager", "/api/purchasing/purchase-orders/", "PO/OLD/43", PurchaseOrder)):
            with self.subTest(role):
                person = User.objects.create_user(role.replace(" ", "_"))
                person.groups.add(Group.objects.get(name=role))
                client = APIClient()
                client.force_authenticate(person)
                found = client.get(url, {"search": old})
                self.assertEqual(found.status_code, 200, found.content)
                rows = found.json()
                rows = rows["results"] if isinstance(rows, dict) else rows
                self.assertEqual([row["old_number"] for row in rows], [old])
                order = model.objects.get(old_number=old)
                client.patch(f"{url}{order.pk}/", {"old_number": "CHANGED"}, format="json")
                order.refresh_from_db()
                self.assertEqual(order.old_number, old)

    def test_one_bad_line_keeps_no_order(self):
        text = ("customer,reference,date,sku,quantity,unit_price\n"
                f"C-1,OLD-SO-11,2026-09-20,{self.item.sku},10,5\n"
                "C-1,OLD-SO-11,2026-09-20,NO-SUCH,10,5\n"
                "C-9,OLD-SO-12,2026-09-20,SKU-2,0,5\n")
        report = run("open_sales_orders", text, commit=True)
        self.assertEqual([(row, column) for row, column, _ in report.errors], [(3, "sku"), (4, "customer")])
        self.assertEqual(SalesOrder.objects.count(), 0)

    def test_the_taxes_column_blank_takes_the_items_and_none_says_none(self):
        # O462: since O459 a line made in code takes its item's taxes; the cutover's blank must mean that,
        # and "none" must still be able to say a line bears none on purpose.
        from apps.accounting.models import Tax

        payable = Account.objects.create(code="2100", name="GST payable", account_type=AccountType.LIABILITY)
        gst = Tax.objects.create(code="GST18", name="GST 18%", rate=Decimal("18"),
                                 collected_account=payable, paid_account=payable)
        Tax.objects.create(code="GST5", name="GST 5%", rate=Decimal("5"),
                                   collected_account=payable, paid_account=payable)
        self.item.sales_taxes.set([gst])
        text = ("customer,reference,date,sku,quantity,unit_price,taxes\n"
                f"C-1,OLD-SO-20,2026-09-20,{self.item.sku},10,5,\n"
                f"C-1,OLD-SO-21,2026-09-20,{self.item.sku},10,5,none\n"
                f"C-1,OLD-SO-22,2026-09-20,{self.item.sku},10,5,GST5\n")
        report = run("open_sales_orders", text, commit=True)
        self.assertTrue(report.committed, report.errors)
        taken = {order.old_number: [tax.code for tax in order.lines.get().taxes.all()]
                 for order in SalesOrder.objects.filter(old_number__startswith="OLD-SO-2")}
        self.assertEqual(taken, {"OLD-SO-20": ["GST18"], "OLD-SO-21": [], "OLD-SO-22": ["GST5"]})

    def test_a_taxes_cell_may_name_a_tax_group(self):
        """O467: the loading run's order book named GST5, the group setup_indian_books seeds, and was refused."""
        from apps.accounting.models import Tax, TaxGroup

        payable = Account.objects.create(code="2100", name="GST payable", account_type=AccountType.LIABILITY)
        group = TaxGroup.objects.create(code="GST5", name="GST 5%")
        for code in ("CGST2.5", "SGST2.5"):
            Tax.objects.create(code=code, name=code, rate=Decimal("2.5"), group=group,
                               collected_account=payable, paid_account=payable)
        report = run("open_sales_orders", "customer,reference,date,sku,quantity,unit_price,taxes\n"
                     f"C-1,OLD-SO-30,2026-09-20,{self.item.sku},10,5,GST5\n", commit=True)
        self.assertTrue(report.committed, report.errors)
        line = SalesOrder.objects.get(old_number="OLD-SO-30").lines.get()
        self.assertEqual(sorted(line.taxes.values_list("code", flat=True)), ["CGST2.5", "SGST2.5"])

    def test_open_purchase_orders_mirror_it(self):
        text = ("vendor,reference,date,sku,quantity,unit_price,expected_date,warehouse\n"
                f"V-1,PO/OLD/41,2026-09-18,{self.item.sku},5000,91.25,2026-10-05,WH1\n")
        report = run("open_purchase_orders", text, commit=True)
        self.assertTrue(report.committed, report.errors)
        order = PurchaseOrder.objects.get(old_number="PO/OLD/41")
        line = order.lines.get()
        self.assertEqual((order.status, order.vendor, line.quantity, line.expected_date, line.warehouse),
                         ("confirmed", self.vendor, Decimal("5000.0000"), datetime.date(2026, 10, 5), self.warehouse))


class AssetRegisterTests(ImportTestCase):
    def setUp(self):
        super().setUp()
        acc = lambda c, n, t: Account.objects.create(code=c, name=n, account_type=t)  # noqa: E731
        self.category = AssetCategory.objects.create(
            code="PLANT", name="Plant and machinery", asset_account=acc("1500", "Plant", AccountType.ASSET),
            accumulated_account=acc("1590", "Accumulated depreciation", AccountType.ASSET),
            expense_account=acc("6100", "Depreciation", AccountType.EXPENSE),
            disposal_account=acc("6200", "Disposal", AccountType.EXPENSE), default_life_months=60)
        # The books opened on 30 September 2026, the go-live the register is brought in at.
        from apps.accounting.models import BooksOpening

        opening = Account.objects.get_or_create(code="3900", defaults={
            "name": "Opening balances", "account_type": AccountType.EQUITY})[0]
        BooksOpening.objects.create(opened_on=datetime.date(2026, 9, 30), opening_account=opening)

    LOOM = ("name,category,acquisition_date,in_service_date,cost,salvage_value,life_months,depreciated_to_date\n"
            "Loom 7,PLANT,2024-10-01,2024-10-01,120000,0,60,48000\n")

    @the_plants_day(datetime.date(2026, 11, 5))
    def test_what_was_depreciated_is_carried_and_not_charged_again(self):
        report = run("fixed_assets", self.LOOM, commit=True, date=datetime.date(2026, 9, 30))
        self.assertTrue(report.committed, report.errors)
        loom = FixedAsset.objects.get(name="Loom 7")
        self.assertEqual((loom.status, loom.depreciated_before, loom.opening_depreciation, loom.accumulated(),
                          loom.remaining_to_depreciate(), loom.depreciation_entries.count()),
                         ("in_service", datetime.date(2026, 9, 30), Decimal("48000.00"), Decimal("48000.00"),
                          Decimal("72000.00"), 0))
        # Before the go-live date, as this system reads it, nothing had been charged here.
        self.assertEqual(loom.accumulated(as_of=datetime.date(2026, 9, 29)), Decimal("0"))
        # October is this system's first month: one charge of 2,000, and none for the 24 months before.
        made = loom.depreciate(through=datetime.date(2026, 10, 31))
        self.assertEqual([(entry.period_end, entry.amount) for entry in made], [(datetime.date(2026, 10, 31), Decimal("2000.00"))])
        self.assertEqual(loom.periods_due(datetime.date(2026, 12, 31)), [datetime.date(2026, 11, 30), datetime.date(2026, 12, 31)])

    @the_plants_day(datetime.date(2026, 11, 5))
    def test_go_live_names_a_category_or_asset_on_an_account_it_cannot_stand_on(self):
        """O707: set before the rule (O703), a category's or an asset's wrong account was never asked again."""
        from apps.imports.management.commands.go_live_check import FAIL, checks

        def named():
            return [detail for level, what, detail in checks() if level == FAIL and what == "Fixed assets on the wrong account"]

        report = run("fixed_assets", self.LOOM, commit=True, date=datetime.date(2026, 9, 30))
        self.assertTrue(report.committed, report.errors)
        self.assertEqual(named(), [])
        # As a category saved before the rule could stand: the update goes round save(), as old rows did.
        AssetCategory.objects.filter(pk=self.category.pk).update(accumulated_account=self.category.expense_account)
        self.assertEqual(named(), ["1: Category PLANT: 6100 is an expense account; what was depreciated of it stands on "
                                   "an asset account. Each depreciates onto an account that cannot hold it, and its row "
                                   "would be refused on the way back in. Correct the category (Accounts, Asset "
                                   "categories) before anything goes into service on it; an asset already in service on "
                                   "such an account is for the accountant, since what it posted stands there."])
        loom = FixedAsset.objects.get(name="Loom 7")
        FixedAsset.objects.filter(pk=loom.pk).update(accumulated_account=self.category.expense_account)
        detail = named()[0]
        self.assertTrue(detail.startswith(f"2: Category PLANT: 6100 is an expense account; what was depreciated of it "
                                          f"stands on an asset account. Asset {loom.number}: 6100 is an expense "
                                          "account;"), detail)

    @the_plants_day(datetime.date(2026, 11, 5))
    def test_a_register_row_with_no_residual_takes_its_categorys(self):
        # O902: a blank residual was read as 0, so under Schedule II 1,20,000 stood on no residual and 6,000.00 more
        # was depreciated than the schedule allows. Blank takes the category's 5%; 0 typed stays 0.
        from apps.assets.management.commands.load_schedule_ii import load
        from apps.assets.models import DepreciationMethod
        from apps.assets.schedule_ii import CategoryLife, UsefulLifeClass

        load()
        self.category.method = DepreciationMethod.SCHEDULE_II_SLM
        self.category.life_class = UsefulLifeClass.objects.get(code="PM-GEN")
        self.category.save()
        CategoryLife.objects.create(category=self.category, applies_from=datetime.date(2012, 4, 1), life_months=180)
        register = ("name,category,acquisition_date,in_service_date,cost,salvage_value,depreciated_to_date\n"
                    "Loom 7,PLANT,2024-10-01,2024-10-01,120000,,0\n"
                    "Loom 8,PLANT,2024-10-01,2024-10-01,120000,0,0\n")
        report = run("fixed_assets", register, commit=True, date=datetime.date(2026, 9, 30))
        self.assertTrue(report.committed, report.errors)
        self.assertEqual(dict(FixedAsset.objects.values_list("name", "salvage_value")),
                         {"Loom 7": Decimal("6000.00"), "Loom 8": Decimal("0.00")})

    def test_assets_already_in_the_opening_balances_are_not_brought_in_again(self):
        """O466: balances first, while no category named their accounts, then the register: twice the plant."""
        from apps.accounting.models import JournalEntry, OPENING_BALANCES_REFERENCE

        acc = lambda c, n, t: Account.objects.create(code=c, name=n, account_type=t)  # noqa: E731
        looms, worn = acc("1600", "Looms", AccountType.ASSET), acc("1690", "Looms depreciated", AccountType.ASSET)
        report = run("opening_balances", "account,debit,credit\n1600,120000,\n1690,,48000\n3900,,72000\n",
                     commit=True)
        self.assertTrue(report.committed, report.errors)
        AssetCategory.objects.create(code="LOOMS", name="Looms", asset_account=looms, accumulated_account=worn,
                                     expense_account=self.category.expense_account,
                                     disposal_account=self.category.disposal_account, default_life_months=60)
        register = self.LOOM.replace("PLANT", "LOOMS")
        report = run("fixed_assets", register, commit=True)
        self.assertEqual([(row, column) for row, column, _ in report.errors], [(2, "")])
        self.assertIn("already carry 1600 (+120000.00), 1690 (-48000.00)", report.errors[0][2])
        self.assertEqual((FixedAsset.objects.count(), self.balance(looms)), (0, Decimal("120000.00")))
        # What it says to do: reverse the balances, then the register brings the looms in once.
        JournalEntry.objects.get(reference=OPENING_BALANCES_REFERENCE, posted=True).reverse_by_hand()
        report = run("fixed_assets", register, commit=True)
        self.assertTrue(report.committed, report.errors)
        self.assertEqual((self.balance(looms), self.balance(worn)), (Decimal("120000.00"), Decimal("-48000.00")))

    def test_refusals(self):
        from apps.accounting.models import BooksOpening

        opened = BooksOpening.get()
        BooksOpening.objects.all().delete()
        # The books not opened yet: the register has no day to stand at.
        self.assertEqual([(row, column) for row, column, _ in run("fixed_assets", self.LOOM, commit=True).errors], [(2, "--date")])
        BooksOpening.objects.create(opened_on=opened.opened_on, opening_account=opened.opening_account)
        # A --date that is not the day the books opened is refused, not followed.
        self.assertEqual([(row, column) for row, column, _ in run(
            "fixed_assets", self.LOOM, commit=True, date=datetime.date(2026, 10, 1)).errors], [(2, "--date")])
        bad = ("name,category,acquisition_date,in_service_date,cost,salvage_value,life_months,depreciated_to_date\n"
               "Loom 8,PLANT,2024-10-01,,120000,0,60,130000\n"
               "Loom 9,PLANT,2026-10-05,,120000,0,60,0\n"
               "Loom 10,NOPE,2024-10-01,,120000,0,60,0\n")
        report = run("fixed_assets", bad, commit=True, date=datetime.date(2026, 9, 30))
        self.assertEqual([(row, column) for row, column, _ in report.errors],
                         [(2, "depreciated_to_date"), (3, "in_service_date"), (4, "category")])
        self.assertEqual(FixedAsset.objects.count(), 0)

    OWN = "name,category,acquisition_date,in_service_date,cost,salvage_value,life_months,depreciated_to_date," \
          "method,asset_account,accumulated_account,tax_block\n"

    def test_what_an_asset_stands_on_that_cannot_be_right_is_refused_beside_its_column(self):
        # O703 (calc_o703/scenario.py): a method the plant has not got, an account that does not exist or that
        # an asset's side cannot stand on (assets.models.account_refusal, the category's own rule), a block that
        # does not exist. Each row's one bad cell, said beside it.
        Account.objects.create(code="1020", name="Cash box", account_type=AccountType.ASSET, holds_money=True)
        bad = self.OWN + "".join(f"Loom {n},PLANT,2024-10-01,,120000,0,60,48000,{cells}\n" for n, cells in (
            (11, "written_down,,,"), (12, ",1999,,"), (13, ",6100,,"), (14, ",,1020,"), (15, ",,,P99")))
        report = run("fixed_assets", bad, commit=True, date=datetime.date(2026, 9, 30))
        self.assertEqual(report.errors, [
            (2, "method", "'written_down' is not one of straight_line, none, schedule_ii_slm, schedule_ii_wdv."),
            (3, "asset_account", "no account '1999'."),
            (4, "asset_account", "6100 is an expense account; what an asset cost stands on an asset account."),
            (5, "accumulated_account", "1020 holds money (a bank, cash or card); what was depreciated of it does "
                                       "not stand on one."),
            (6, "tax_block", "no tax block 'P99'."),
        ])
        self.assertEqual(FixedAsset.objects.count(), 0)

    @the_plants_day(datetime.date(2026, 11, 5))
    def test_an_asset_keeps_what_it_stood_on_and_a_blank_or_missing_column_takes_its_categorys(self):
        from apps.assets.models import TaxBlock

        old_block, new_block = (TaxBlock.objects.create(code=code, name=code) for code in ("P15", "P40"))
        acc = lambda c, n: Account.objects.create(code=c, name=n, account_type=AccountType.ASSET)  # noqa: E731
        plant, worn = self.category.asset_account, self.category.accumulated_account
        AssetCategory.objects.filter(pk=self.category.pk).update(
            method="none", asset_account=acc("1505", "Plant (new)"), accumulated_account=acc("1595", "Worn (new)"),
            tax_block=new_block)
        own = self.OWN + ("Loom 16,PLANT,2024-10-01,2024-10-01,120000,0,60,48000,straight_line,1500,1590,P15\n"
                          "Loom 17,PLANT,2024-10-01,2024-10-01,120000,0,60,48000,,,,\n")
        self.assertTrue(run("fixed_assets", own, commit=True).committed)
        self.assertTrue(run("fixed_assets", self.LOOM, commit=True).committed)  # the nine columns, as before O703
        stood = {loom.name: (loom.method, loom.asset_account.code, loom.accumulated_account.code,
                             loom.tax_block.code, loom.monthly_charge())
                 for loom in FixedAsset.objects.select_related("asset_account", "accumulated_account", "tax_block")}
        self.assertEqual(stood, {"Loom 16": ("straight_line", "1500", "1590", "P15", Decimal("2000.00")),
                                 "Loom 17": ("none", "1505", "1595", "P40", Decimal("0")),
                                 "Loom 7": ("none", "1505", "1595", "P40", Decimal("0"))})
        self.assertEqual((self.balance(plant), self.balance(worn)), (Decimal("120000.00"), Decimal("-48000.00")))


class PayAndPricesTests(ImportTestCase):
    def setUp(self):
        super().setUp()
        person = Party.objects.create(code="EMP-1", name="Asha")
        PartyRoleAssignment.objects.create(party=person, role=PartyRole.EMPLOYEE)
        self.asha = Employee.objects.create(party=person, employee_number="EMP-1", hire_date=datetime.date(2020, 1, 1))
        wages = Account.objects.create(code="6000", name="Wages", account_type=AccountType.EXPENSE)
        PayComponent.objects.create(code="BASIC", name="Basic", kind=ComponentKind.EARNING, basis=ComponentBasis.FIXED,
                                    expense_account=wages, sequence=10)
        self.vendor = Party.objects.create(code="V-1", name="Granule House", default_currency=self.usd)
        PartyRoleAssignment.objects.create(party=self.vendor, role=PartyRole.VENDOR)

    def test_compensation(self):
        text = ("employee_number,component,amount,effective_from,effective_to,note\n"
                "EMP-1,BASIC,18000,2026-04-01,,From the April revision\n"
                "EMP-1,BASIC,18000,2026-04-01,,Twice\n"
                "EMP-2,BASIC,1,2026-04-01,,\n")
        report = run("compensation", text, commit=True)
        self.assertEqual([(row, column) for row, column, _ in report.errors], [(3, "component"), (4, "employee_number")])
        report = run("compensation", text.splitlines()[0] + "\n" + text.splitlines()[1] + "\n", commit=True)
        self.assertTrue(report.committed, report.errors)
        pay = EmployeeCompensation.objects.get(employee=self.asha)
        self.assertEqual((pay.component.code, pay.amount, pay.effective_from, pay.note),
                         ("BASIC", Decimal("18000.00"), datetime.date(2026, 4, 1), "From the April revision"))

    def test_price_lists_and_vendor_prices(self):
        text = ("price_list,price_list_name,currency,sku,min_quantity,unit_price\n"
                f"CEMENT,Cement buyers,USD,{self.item.sku},1,11.50\n"
                f"CEMENT,,,{self.item.sku},10000,11.00\n")
        report = run("price_lists", text, commit=True)
        self.assertTrue(report.committed, report.errors)
        cement = PriceList.objects.get(code="CEMENT")
        self.assertEqual((cement.name, cement.currency, PriceListItem.objects.filter(price_list=cement).count()),
                         ("Cement buyers", self.usd, 2))
        self.assertEqual([(row, column) for row, column, _ in run("price_lists", text, commit=True).errors], [(2, "sku"), (3, "sku")])
        vendors = ("vendor,sku,unit_price,currency,min_quantity,vendor_item_code,lead_time_days,valid_from,is_preferred\n"
                   f"V-1,{self.item.sku},91.25,,1000,PP-H110MA,7,2026-04-01,yes\n")
        report = run("vendor_prices", vendors, commit=True)
        self.assertTrue(report.committed, report.errors)
        price = VendorPrice.objects.get()
        self.assertEqual((price.vendor, price.unit_price, price.currency, price.min_quantity, price.vendor_item_code,
                          price.lead_time_days, price.valid_from, price.is_preferred),
                         (self.vendor, Decimal("91.25"), self.usd, Decimal("1000.0000"), "PP-H110MA", 7,
                          datetime.date(2026, 4, 1), True))
        # Review of O280, item 7: the same file again makes no second agreement.
        again = run("vendor_prices", vendors, commit=True)
        self.assertEqual(([(row, column) for row, column, _ in again.errors], VendorPrice.objects.count()),
                         ([(2, "sku")], 1))
