"""
The way back (export_for_exit): the opening position as at a day, in the import's own files, read from the
ledgers, footed to them, and taken in again by the import's own code into a company with nothing in it.
Numbers worked by hand in calc_g120/round_trip.py. Refusals first.
"""

import datetime
import os
import tempfile
from decimal import Decimal
from io import StringIO

from django.core.management import CommandError, call_command
from django.db import transaction
from django.test import TestCase

from apps.accounting.models import Account, AccountType, BooksOpening, Payment, PaymentDirection, round_money
from apps.core.models import Company, Currency, Party, PartyRole, PartyRoleAssignment, PaymentTerms, UnitOfMeasure
from apps.inventory.adjustments import AdjustmentReason
from apps.inventory.bins import StorageBin
from apps.inventory.models import Item, Warehouse

from .importer import run

GO_LIVE = datetime.date(2026, 10, 1)
DAY = datetime.date(2026, 11, 30)


class RolledBack(Exception):
    """Raised to take the plant back out once its files are written: what is left is the empty company."""


class ExitTestCase(TestCase):
    """The empty company: a chart, a warehouse with its bins, terms and the opening-stock reason. Nothing else."""

    def setUp(self):
        inr = Currency.objects.create(code="INR", name="Rupee", is_base=True)
        self.kg = UnitOfMeasure.objects.create(code="kg", name="Kilogramme")
        accounts = {code: Account.objects.create(code=code, name=name, account_type=kind, holds_money=code == "1010")
                    for code, name, kind in (
                        ("1010", "Bank", AccountType.ASSET), ("1100", "Receivables", AccountType.ASSET),
                        ("1200", "Inventory", AccountType.ASSET), ("2000", "Payables", AccountType.LIABILITY),
                        ("2150", "GRNI", AccountType.LIABILITY), ("3000", "Capital", AccountType.EQUITY),
                        ("3900", "Opening balances", AccountType.EQUITY), ("4000", "Sales", AccountType.INCOME),
                        ("5000", "Cost of sales", AccountType.EXPENSE), ("6000", "Freight", AccountType.EXPENSE))}
        self.accounts = accounts
        Company.objects.create(
            name="Plant", base_currency=inr, default_receivable_account=accounts["1100"],
            default_payable_account=accounts["2000"], default_inventory_account=accounts["1200"],
            default_cogs_account=accounts["5000"], grni_account=accounts["2150"])
        self.inr = inr
        self.terms = PaymentTerms.objects.create(code="N30", name="Net 30", net_days=30)
        self.warehouse = Warehouse.objects.create(code="WH1", name="Main")
        aisle = StorageBin.objects.create(warehouse=self.warehouse, code="A", is_pickable=False)
        self.bins = [StorageBin.objects.create(warehouse=self.warehouse, code=code, parent=aisle)
                     for code in ("A-01", "A-02")]
        AdjustmentReason.objects.create(code="OPENING", name="Opening stock", account=accounts["3900"])

    def kept(self, kind, text, **options):
        report = run(kind, text, commit=True, **options)
        self.assertTrue(report.committed, (kind, report.errors))
        return report

    @staticmethod
    def on(day):
        """The clock at noon in Kolkata on `day`: a document posted that day moves its shelf that day too."""
        from unittest import mock

        moment = datetime.datetime.combine(day, datetime.time(6, 30), tzinfo=datetime.timezone.utc)
        return mock.patch("django.utils.timezone.now", return_value=moment)

    def plant(self, applied_on=datetime.date(2026, 11, 20), bins=("A-01", "A-02"), more_stock="", extruder=False):
        """
        The plant that went live on 1 October and traded to the day (calc_g120/round_trip.py). `bins` are the
        resin's two rows' places; `more_stock`, opening-stock rows of the other items, put against capital too;
        `extruder`, the register's one machine, brought in with what the old system took (calc_imp/o696.py).
        """
        from apps.purchasing.models import Bill, BillLine
        from apps.sales.models import Invoice, InvoiceLine, InvoicePayment, SalesOrder, SalesOrderLine

        self.customer = Party.objects.create(code="C-1", name="Shree Sacks", default_currency=self.inr,
                                             payment_terms=self.terms)
        PartyRoleAssignment.objects.create(party=self.customer, role=PartyRole.CUSTOMER)
        vendor = Party.objects.create(code="V-1", name="Granule House", default_currency=self.inr,
                                      payment_terms=self.terms)
        PartyRoleAssignment.objects.create(party=vendor, role=PartyRole.VENDOR)
        item = Item.objects.create(sku="RES-1", name="Resin", uom=self.kg, tracking="lot")
        more = Decimal("0")
        for row in more_stock.splitlines():
            sku, _warehouse, quantity, cost = row.split(",")[:4]
            Item.objects.get_or_create(sku=sku, defaults={"name": sku, "uom": self.kg})
            more += round_money(Decimal(quantity) * Decimal(cost))
        if extruder:
            more += Decimal("60000.00")  # its cost, 1,20,000, less the 60,000 depreciated before go-live
        with self.on(GO_LIVE):
            BooksOpening.objects.create(opened_on=GO_LIVE, opening_account=self.accounts["3900"])
            self.kept("opening_stock", "sku,warehouse,quantity,unit_cost,lot,bin,expires_on,manufactured_on\n"
                                       f"RES-1,WH1,40,4.25,L-2,{bins[0]},2027-06-30,2026-09-01\n"
                                       f"RES-1,WH1,5,5.10,L-2,{bins[1]},2027-06-30,2026-09-01\n"
                                       + "".join(f"{row}\n" for row in more_stock.splitlines()), reason="OPENING")
            if extruder:
                self.kept("fixed_assets", "name,category,vendor,acquisition_date,in_service_date,cost,salvage_value,"
                                          "life_months,depreciated_to_date\n"
                                          "Extruder,PM,V-1,2024-04-01,2024-04-01,120000,0,60,60000\n")
            self.kept("opening_balances", "account,debit,credit\n1010,50000,\n"
                                          f"3900,{Decimal('195.50') + more},\n3000,,{Decimal('50195.50') + more}\n")
        with self.on(datetime.date(2026, 11, 5)):
            invoice = Invoice.objects.create(customer=self.customer, invoice_date=datetime.date(2026, 11, 5),
                                             receivable_account=self.accounts["1100"], currency=self.inr,
                                             payment_terms=self.terms)
            InvoiceLine.objects.create(invoice=invoice, description="Resin, 10 kg", quantity=Decimal("10"),
                                       unit_price=Decimal("118.00"), revenue_account=self.accounts["4000"])
            invoice.post()
        with self.on(datetime.date(2026, 11, 10)):
            bill = Bill.objects.create(vendor=vendor, bill_date=datetime.date(2026, 11, 10), reference="GH-77",
                                       payable_account=self.accounts["2000"], currency=self.inr,
                                       payment_terms=self.terms)
            BillLine.objects.create(bill=bill, description="Freight, November", quantity=Decimal("1"),
                                    unit_price=Decimal("2360.00"), expense_account=self.accounts["6000"])
            bill.post(apply_prepayments=False)
        payments = []
        for on, amount in ((datetime.date(2026, 11, 20), "500.00"), (datetime.date(2026, 12, 5), "100.00")):
            with self.on(on):
                payment = Payment.objects.create(
                    party=self.customer, direction=PaymentDirection.RECEIPT, payment_date=on, amount=Decimal(amount),
                    currency=self.inr, bank_account=self.accounts["1010"], counterpart_account=self.accounts["1100"])
                payment.post()
                payments.append(payment)
        for payment, applied in zip(payments, (applied_on, datetime.date(2026, 12, 5))):
            with self.on(applied):
                InvoicePayment.objects.create(invoice=invoice, payment=payment, amount=payment.amount, date=applied)
        with self.on(datetime.date(2026, 11, 25)):
            order = SalesOrder.objects.create(customer=self.customer, order_date=datetime.date(2026, 11, 25),
                                              currency=self.inr, payment_terms=self.terms)
            line = SalesOrderLine(order=order, item=item, uom=self.kg, quantity=Decimal("30"),
                                  unit_price=Decimal("9.50"), delivery_date=datetime.date(2026, 12, 10),
                                  warehouse=self.warehouse, revenue_account=self.accounts["4000"])
            line.given_taxes = []
            line.save()
            order.confirm()
        if extruder:
            from apps.assets.models import FixedAsset

            with self.on(DAY):
                FixedAsset.objects.get().depreciate(through=DAY)
        self.invoice, self.bill, self.order = invoice, bill, order

    def position(self):
        """The figures the round trip compares, read as the plant's own reports read them, as at the day."""
        from apps.accounting.reports import trial_balance
        from apps.inventory.reports import stock_valuation
        from apps.inventory.tracking import Lot
        from apps.purchasing.models import Bill
        from apps.sales.models import Invoice

        tb = trial_balance(as_of=DAY)
        item = Item.objects.get(sku="RES-1")
        lot = Lot.objects.get(item=item, code="L-2")
        return {
            "balances": {row["account"].code: row["balance"] for row in tb["rows"] if row["balance"]},
            "totals": (tb["closing_debit"], tb["closing_credit"]),
            "invoices": sorted((doc.customer.code, doc.invoice_date, doc.amount_due())
                               for doc in Invoice.objects.filter(posted=True) if doc.invoice_date <= DAY
                               and doc.amount_due()),
            "bills": sorted((doc.vendor.code, doc.bill_date, doc.amount_due())
                            for doc in Bill.objects.filter(posted=True)),
            "stock": stock_valuation(as_of=DAY)["total_value"],
            # Each item on each shelf, to the paisa (O695).
            "shelves": {(each.sku, shelf.code): round_money(each.valuation_at(shelf, as_of=DAY)[1])
                        for each in Item.objects.order_by("sku") for shelf in Warehouse.objects.order_by("code")
                        if each.valuation_at(shelf, as_of=DAY)[0]},
            "bins": [place.on_hand(item) for place in self.bins],
            "lot": (lot.expires_on, lot.manufactured_on),
        }

    def export(self, folder, **plant):
        """The plant built, its figures read and its files written, then all of it taken back out."""
        said, refused = StringIO(), None
        try:
            with transaction.atomic():
                self.plant(**plant)
                self.source = self.position()
                self.source["invoices"] = [("C-1", datetime.date(2026, 11, 5), Decimal("680.00"))]  # as at the day
                try:
                    call_command("export_for_exit", folder, "--as-of", DAY.isoformat(), stdout=said)
                except CommandError as error:
                    refused = error
                raise RolledBack
        except RolledBack:
            pass
        if refused is not None:
            raise refused
        return said.getvalue()


class ExitRefusalsTests(ExitTestCase):
    def test_money_on_account_at_the_day_is_in_no_file_and_the_export_refuses(self):
        # The 500.00 received on 20 November was applied only on 5 December: on the 30th the receivable held
        # 680.00 and the invoice was due in full, 1,180.00. No file carries money on account.
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(CommandError) as refused:
                self.export(folder, applied_on=datetime.date(2026, 12, 5))
            said = str(refused.exception)
            self.assertIn("Receivables due: the ledger holds 680.00 as at 30-11-2026, the files come to 1180.00, "
                          "500.00 apart.", said)
            self.assertIn("money on account or a credit note", said)
            self.assertEqual(os.listdir(folder), ["totals.txt"])

    def test_a_directory_with_files_in_it_and_a_day_to_come_are_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            open(os.path.join(folder, "old.csv"), "w").close()
            with self.assertRaises(CommandError) as refused:
                call_command("export_for_exit", folder, "--as-of", "2026-11-30", stdout=StringIO())
            self.assertIn("is not an empty directory", str(refused.exception))
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(CommandError) as refused:
                call_command("export_for_exit", folder, "--as-of", "2999-01-01", stdout=StringIO())
            self.assertIn("has not closed yet", str(refused.exception))

    def test_the_export_refuses_any_write(self):
        from apps.imports.management.commands.export_for_exit import refuse_writes

        with self.assertRaises(CommandError):
            refuse_writes(lambda *args: None, 'INSERT INTO "x" VALUES (1)', (), False, {})
        self.assertIsNone(refuse_writes(lambda *args: None, "SELECT 1", (), False, {}))

    def test_an_open_invoice_at_another_rate_than_its_day_posts_at_is_refused(self):
        BooksOpening.objects.create(opened_on=GO_LIVE, opening_account=self.accounts["3900"])
        customer = Party.objects.create(code="C-9", name="Nine", default_currency=self.inr)
        PartyRoleAssignment.objects.create(party=customer, role=PartyRole.CUSTOMER)
        report = run("open_invoices", "customer,reference,date,amount,exchange_rate\nC-9,OLD/1,2026-09-01,100,83.25\n",
                     commit=True)
        self.assertEqual([(row, column) for row, column, _ in report.errors], [(2, "exchange_rate")])
        self.assertIn("the old books held it at 83.25; it posts at 1", report.errors[0][2])


class ExitRoundTripTests(ExitTestCase):
    def test_the_export_comes_back_in_figure_for_figure(self):
        with tempfile.TemporaryDirectory() as folder:
            said = self.export(folder)
            self.assertIn("The files foot to the ledger.", said)
            files = {name: open(os.path.join(folder, name), encoding="utf-8").read() for name in os.listdir(folder)}

            # The plant, as at the close of 30 November (calc_g120/round_trip.py).
            self.assertEqual(self.source["balances"], {
                "1010": Decimal("50500.00"), "1100": Decimal("680.00"), "1200": Decimal("195.50"),
                "2000": Decimal("-2360.00"), "3000": Decimal("-50195.50"), "4000": Decimal("-1180.00"),
                "6000": Decimal("2360.00")})
            self.assertEqual(self.source["totals"], (Decimal("53735.50"), Decimal("53735.50")))
            # The files, in the import's own columns.
            self.assertEqual(files["open_invoices.csv"].splitlines()[1:],
                             [f"C-1,{self.invoice.number},2026-11-05,680.00,N30,INR,1"])
            self.assertEqual(files["open_bills.csv"].splitlines()[1:],
                             [f"V-1,{self.bill.number},2026-11-10,2360.00,N30,INR,1"])
            self.assertEqual(files["opening_stock.csv"].splitlines(), [
                "sku,warehouse,quantity,unit_cost,lot,bin,expires_on,manufactured_on",
                "RES-1,WH1,40,4.3445,L-2,A-01,2027-06-30,2026-09-01",
                "RES-1,WH1,5,4.344,L-2,A-02,2027-06-30,2026-09-01"])
            self.assertEqual(files["opening_balances.csv"].splitlines()[1:], [
                "1010,50500.00,,Bank", "3000,,50195.50,Capital",
                "3900,,1484.50,\"Opening balances, with what the open documents, the stock and the register put on "
                "it\"",
                "4000,,1180.00,Sales", "6000,2360.00,,Freight"])
            self.assertEqual(files["open_sales_orders.csv"].splitlines()[1:],
                             [f"C-1,{self.order.number},2026-11-25,INR,N30,RES-1,,30,kg,9.5,2026-12-10,WH1,none"])
            self.assertNotIn("pan", files["parties.csv"].splitlines()[0].split(","))
            self.assertIn("Receivables due", files["totals.txt"])

            # Nothing of the plant is left: the company is empty but for its chart and its shelves.
            from apps.sales.models import Invoice

            self.assertFalse(Party.objects.exists() or Item.objects.exists() or Invoice.objects.exists())

            # Taken in again by the import's own code, on the day the books open (opening stock stands on its
            # shelves on the day it is dated whenever it is brought in: O694).
            with self.on(DAY):
                BooksOpening.objects.create(opened_on=DAY, opening_account=self.accounts["3900"])
                for kind in ("parties", "items", "opening_stock", "open_invoices", "open_bills", "opening_balances",
                             "open_sales_orders", "open_purchase_orders"):
                    self.kept(kind, files[f"{kind}.csv"], reason="OPENING", memo="Back from the exit export")

        back = self.position()
        self.assertEqual(back["balances"], self.source["balances"])
        self.assertEqual(back["totals"], self.source["totals"])
        self.assertEqual(back["invoices"], self.source["invoices"])
        self.assertEqual(back["bills"], self.source["bills"])
        self.assertEqual((back["stock"], back["bins"], back["lot"]),
                         (Decimal("195.50"), [Decimal("40"), Decimal("5")],
                          (datetime.date(2027, 6, 30), datetime.date(2026, 9, 1))))
        self.assertEqual((self.source["stock"], self.source["bins"]), (back["stock"], back["bins"]))
        self.assertEqual(back["shelves"], self.source["shelves"])
        from apps.sales.models import SalesOrder

        order = SalesOrder.objects.get()
        self.assertEqual((order.status, order.customer.code, [line.quantity_open() for line in order.lines.all()]),
                         ("confirmed", "C-1", [Decimal("30")]))


class ExitStockAtEightPlacesTests(ExitTestCase):
    def test_stock_whose_cost_runs_past_four_places_comes_back_at_what_it_is_worth(self):
        # O695 (calc_imp/o695.py): the resin's two receipts in one bin leave as one row, 45 kg worth 195.50 at
        # 4.34444444; caps, 3 worth 10.00 at 3.33333333; tape, 1,000 kg worth 3,333.33 at 3.33333. The line kept
        # four places, so the import refused the first two and the third came back 3,333.30.
        with tempfile.TemporaryDirectory() as folder:
            said = self.export(folder, bins=("A-01", "A-01"),
                               more_stock="CAP-1,WH1,1,3.00,,,,\nCAP-1,WH1,2,3.50,,,,\nTAPE-1,WH1,1000,3.33333,,A-02,,")
            self.assertIn("The files foot to the ledger.", said)
            files = {name: open(os.path.join(folder, name), encoding="utf-8").read() for name in os.listdir(folder)}
            self.assertEqual(files["opening_stock.csv"].splitlines()[1:], [
                "CAP-1,WH1,3,3.33333333,,,,",
                "RES-1,WH1,45,4.34444444,L-2,A-01,2027-06-30,2026-09-01", "TAPE-1,WH1,1000,3.33333,,A-02,,"])
            self.assertNotIn("past the", files["totals.txt"])
            with self.on(DAY):
                BooksOpening.objects.create(opened_on=DAY, opening_account=self.accounts["3900"])
                for kind in ("parties", "items", "opening_stock", "open_invoices", "open_bills", "opening_balances",
                             "open_sales_orders", "open_purchase_orders"):
                    self.kept(kind, files[f"{kind}.csv"], reason="OPENING", memo="Back from the exit export")
        back = self.position()
        self.assertEqual(self.source["shelves"], {("CAP-1", "WH1"): Decimal("10.00"),
                                                  ("RES-1", "WH1"): Decimal("195.50"),
                                                  ("TAPE-1", "WH1"): Decimal("3333.33")})
        self.assertEqual(back["shelves"], self.source["shelves"])
        self.assertEqual((back["stock"], back["balances"]["1200"]), (Decimal("3538.83"), Decimal("3538.83")))
        self.assertEqual(back["balances"], self.source["balances"])


class ExitFixedAssetsTests(ExitTestCase):
    def test_the_register_goes_back_as_fixed_assets_and_comes_in_at_cost_and_depreciation_to_the_day(self):
        # O696 (calc_imp/o696.py): the register left in opening_balances.csv as two balances, which this system's
        # balances import refuses, and no file carried the asset. Now it leaves in the fixed_assets kind's columns,
        # the extruder at 1,20,000 with 64,000 taken (60,000 before go-live, October and November here), and comes
        # back on its accounts, depreciating from December.
        from apps.assets.models import AssetCategory, FixedAsset

        made = {code: Account.objects.create(code=code, name=name, account_type=kind) for code, name, kind in (
            ("1500", "Plant and machinery", AccountType.ASSET), ("1590", "Depreciation to date", AccountType.ASSET),
            ("6100", "Depreciation", AccountType.EXPENSE), ("6900", "Disposals", AccountType.EXPENSE))}
        AssetCategory.objects.create(code="PM", name="Plant", asset_account=made["1500"],
                                     accumulated_account=made["1590"], expense_account=made["6100"],
                                     disposal_account=made["6900"], default_life_months=60)
        with tempfile.TemporaryDirectory() as folder:
            said = self.export(folder, extruder=True)
            self.assertIn("The files foot to the ledger.", said)
            files = {name: open(os.path.join(folder, name), encoding="utf-8").read() for name in os.listdir(folder)}
            self.assertEqual(files["fixed_assets.csv"].splitlines(), [
                "name,category,vendor,acquisition_date,in_service_date,cost,salvage_value,life_months,"
                "depreciated_to_date",
                "Extruder,PM,V-1,2024-04-01,2024-04-01,120000,0,60,64000"])
            self.assertEqual(files["opening_balances.csv"].splitlines()[1:], [
                "1010,50500.00,,Bank", "3000,,110195.50,Capital",
                "3900,54515.50,,\"Opening balances, with what the open documents, the stock and the register put on "
                "it\"", "4000,,1180.00,Sales", "6000,2360.00,,Freight", "6100,4000.00,,Depreciation"])
            self.assertIn("Brought in as the fixed-asset register, not as balances: 1500 (fixed_assets.csv), "
                          "1590 (fixed_assets.csv).", files["totals.txt"])
            self.assertFalse(FixedAsset.objects.exists())
            with self.on(DAY):
                BooksOpening.objects.create(opened_on=DAY, opening_account=self.accounts["3900"])
                for kind in ("parties", "items", "opening_stock", "open_invoices", "open_bills", "opening_balances",
                             "fixed_assets", "open_sales_orders", "open_purchase_orders"):
                    self.kept(kind, files[f"{kind}.csv"], reason="OPENING", memo="Back from the exit export")
        back = self.position()
        self.assertEqual({code: self.source["balances"].get(code) for code in ("1500", "1590", "3000", "3900", "6100")},
                         {"1500": Decimal("120000.00"), "1590": Decimal("-64000.00"), "3000": Decimal("-110195.50"),
                          "3900": None, "6100": Decimal("4000.00")})
        self.assertEqual(self.source["totals"], (Decimal("177735.50"), Decimal("177735.50")))
        self.assertEqual((back["balances"], back["totals"]), (self.source["balances"], self.source["totals"]))
        extruder = FixedAsset.objects.get()
        self.assertEqual((extruder.cost, extruder.accumulated(), extruder.depreciated_before, extruder.vendor.code,
                          extruder.monthly_charge(), extruder.periods_due(datetime.date(2026, 12, 31))),
                         (Decimal("120000.00"), Decimal("64000.00"), DAY, "V-1", Decimal("2000.00"),
                          [datetime.date(2026, 12, 31)]))
