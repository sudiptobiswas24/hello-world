"""
The way back (export_for_exit): the opening position as at a day, in the import's own files, read from the
ledgers, footed to them, and taken in again by the import's own code into a company with nothing in it.
Numbers worked by hand in calc_g120/round_trip.py. Refusals first.
"""

import datetime
import io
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

    def plant(self, applied_on=datetime.date(2026, 11, 20), bins=("A-01", "A-02"), more_stock="", extruder=False,
              receipts=False):
        """
        The plant that went live on 1 October and traded to the day (calc_g120/round_trip.py). `bins` are the
        resin's two rows' places; `more_stock`, opening-stock rows of the other items, put against capital too;
        `extruder`, the register's one machine, brought in with what the old system took (calc_imp/o696.py);
        `receipts`, an order of 5 kg of tape at 33.33, 3 received and 1 billed by the day (calc_imp/o696_grni.py).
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
        if receipts:
            self.receive_tape(vendor)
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
                                              currency=self.inr, payment_terms=self.terms, reference="SS/PO/551",
                                              customer_po_date=datetime.date(2026, 11, 22))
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

    def receive_tape(self, vendor):
        from apps.purchasing.models import Bill, BillLine, GoodsReceipt, GoodsReceiptLine, PurchaseOrder, PurchaseOrderLine

        tape = Item.objects.create(sku="TAPE-1", name="Tape", uom=self.kg)
        with self.on(datetime.date(2026, 11, 12)):
            order = PurchaseOrder.objects.create(vendor=vendor, order_date=datetime.date(2026, 11, 12),
                                                 currency=self.inr, reference="GH/Q/12")
            line = PurchaseOrderLine(order=order, item=tape, uom=self.kg, quantity=Decimal("5"),
                                     unit_price=Decimal("33.33"), warehouse=self.warehouse)
            line.given_taxes = []
            line.save()
            order.confirm()
        with self.on(datetime.date(2026, 11, 14)):
            receipt = GoodsReceipt.objects.create(purchase_order=order, receipt_date=datetime.date(2026, 11, 14))
            GoodsReceiptLine.objects.create(receipt=receipt, order_line=line, warehouse=self.warehouse,
                                            quantity_received=Decimal("3"))
            receipt.post()
        with self.on(datetime.date(2026, 11, 20)):
            bill = Bill.objects.create(vendor=vendor, bill_date=datetime.date(2026, 11, 20), reference="GH-80",
                                       payable_account=self.accounts["2000"], currency=self.inr,
                                       payment_terms=self.terms)
            BillLine.objects.create(bill=bill, order_line=line, item=tape, quantity=Decimal("1"),
                                    unit_price=Decimal("33.33"))
            bill.post(apply_prepayments=False)
        self.tape_order, self.tape_receipt, self.tape_bill = order, receipt, bill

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

    def test_an_open_invoice_or_bill_on_a_day_with_no_rate_is_refused_naming_where_the_rate_goes(self):
        # O714: the model's "No exchange rate for USD effective on 2026-09-01." named no column and no screen.
        from apps.purchasing.models import Bill
        from apps.sales.models import Invoice

        BooksOpening.objects.create(opened_on=GO_LIVE, opening_account=self.accounts["3900"])
        Currency.objects.create(code="USD", name="Dollar")
        for code, role, kind in (("C-9", PartyRole.CUSTOMER, "open_invoices"),
                                 ("V-9", PartyRole.VENDOR, "open_bills")):
            party = Party.objects.create(code=code, name=code, default_currency=self.inr)
            PartyRoleAssignment.objects.create(party=party, role=role)
            column = "customer" if kind == "open_invoices" else "vendor"
            report = run(kind, f"{column},reference,date,amount,currency\n{code},OLD/1,2026-09-01,100,USD\n",
                         commit=True)
            with self.subTest(kind):
                self.assertEqual(report.errors, [(2, "exchange_rate", (
                    "the rate table has no rate for USD on or before 01-09-2026. Enter it first (Settings, Exchange "
                    "rates): the row is valued in the base currency at its day's rate, and an exchange_rate in the "
                    "file is only checked against it."))])
        self.assertFalse(Invoice.objects.exists())
        self.assertFalse(Bill.objects.exists())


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
                             [f"C-1,{self.order.number},2026-11-25,INR,N30,RES-1,,30,kg,9.5,2026-12-10,WH1,none,"
                              "SS/PO/551,2026-11-22"])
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
                "depreciated_to_date,method,asset_account,accumulated_account,tax_block",
                "Extruder,PM,V-1,2024-04-01,2024-04-01,120000,0,60,64000,straight_line,1500,1590,"])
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


class ExitAssetKeepsWhatItStandsOnTests(ExitTestCase):
    def test_an_asset_whose_category_moved_comes_back_on_its_own_method_accounts_and_block(self):
        # O703 (calc_o703/scenario.py): a straight-line lathe, 1,20,000 over 60 months from 1 April 2026, whose
        # category went on 1 October to not depreciated (the plant has no written-down-value book method), new
        # accounts and another tax block. The lathe kept its own; the way out wrote the category's columns only,
        # and the way in put it on the category as it stood: 1505 and 1595, charging nothing from January.
        from apps.assets.models import AssetCategory, FixedAsset, TaxBlock

        made = {code: Account.objects.create(code=code, name=name, account_type=kind) for code, name, kind in (
            ("1500", "Plant", AccountType.ASSET), ("1590", "Plant depreciated", AccountType.ASSET),
            ("1505", "Plant (new)", AccountType.ASSET), ("1595", "Plant depreciated (new)", AccountType.ASSET),
            ("6100", "Depreciation", AccountType.EXPENSE))}
        p15, p40 = (TaxBlock.objects.create(code=code, name=code) for code in ("P15", "P40"))
        april, last = datetime.date(2026, 4, 1), datetime.date(2026, 12, 31)
        with tempfile.TemporaryDirectory() as folder:
            said = StringIO()
            try:
                with transaction.atomic():
                    category = AssetCategory.objects.create(
                        code="PM", name="Plant", asset_account=made["1500"], accumulated_account=made["1590"],
                        expense_account=made["6100"], default_life_months=60, tax_block=p15)
                    with self.on(april):
                        BooksOpening.objects.create(opened_on=april, opening_account=self.accounts["3900"])
                        self.kept("fixed_assets", "name,category,acquisition_date,in_service_date,cost,salvage_value,"
                                                  "life_months,depreciated_to_date\n"
                                                  "Lathe,PM,2026-04-01,2026-04-01,120000,0,60,0\n")
                        self.kept("opening_balances", "account,debit,credit\n3900,120000,\n3000,,120000\n")
                    with self.on(datetime.date(2026, 10, 1)):
                        category.method, category.tax_block = "none", p40
                        category.asset_account, category.accumulated_account = made["1505"], made["1595"]
                        category.save()
                    with self.on(datetime.date(2027, 1, 4)):
                        lathe = FixedAsset.objects.get()
                        self.assertEqual(len(lathe.depreciate(through=last)), 9)
                        self.source = self.position_on(last)
                        call_command("export_for_exit", folder, "--as-of", last.isoformat(), stdout=said)
                    raise RolledBack
            except RolledBack:
                pass
            self.assertIn("The files foot to the ledger.", said.getvalue())
            files = {name: open(os.path.join(folder, name), encoding="utf-8").read() for name in os.listdir(folder)}
            self.assertEqual(files["fixed_assets.csv"].splitlines(), [
                "name,category,vendor,acquisition_date,in_service_date,cost,salvage_value,life_months,"
                "depreciated_to_date,method,asset_account,accumulated_account,tax_block",
                "Lathe,PM,,2026-04-01,2026-04-01,120000,0,60,18000,straight_line,1500,1590,P15"])
            self.assertEqual(self.source, {"balances": {"1500": Decimal("120000.00"), "1590": Decimal("-18000.00"),
                                                        "3000": Decimal("-120000.00"), "6100": Decimal("18000.00")},
                                           "totals": (Decimal("138000.00"), Decimal("138000.00"))})
            # A fresh company whose category stands as it does now: not depreciated, 1505 and 1595, P40.
            AssetCategory.objects.create(code="PM", name="Plant", asset_account=made["1505"],
                                         accumulated_account=made["1595"], expense_account=made["6100"],
                                         default_life_months=60, method="none", tax_block=p40)
            self.assertFalse(FixedAsset.objects.exists())
            with self.on(datetime.date(2027, 1, 4)):
                BooksOpening.objects.create(opened_on=last, opening_account=self.accounts["3900"])
                for kind in ("opening_balances", "fixed_assets"):
                    self.kept(kind, files[f"{kind}.csv"], memo="Back from the exit export")
        self.assertEqual(self.position_on(last), self.source)
        lathe = FixedAsset.objects.select_related("asset_account", "accumulated_account", "tax_block").get()
        self.assertEqual((lathe.method, lathe.asset_account.code, lathe.accumulated_account.code, lathe.tax_block.code,
                          lathe.accumulated(), lathe.monthly_charge()),
                         ("straight_line", "1500", "1590", "P15", Decimal("18000.00"), Decimal("2000.00")))
        # January 2027 is charged on the straight line it stood on, to its own accumulated account.
        with self.on(datetime.date(2027, 2, 1)):
            made_in_january = lathe.depreciate(through=datetime.date(2027, 1, 31))
        self.assertEqual([(entry.period_end, entry.amount) for entry in made_in_january],
                         [(datetime.date(2027, 1, 31), Decimal("2000.00"))])
        self.assertEqual(self.position_on(datetime.date(2027, 1, 31))["balances"]["1590"], Decimal("-20000.00"))

    @staticmethod
    def position_on(day):
        from apps.accounting.reports import trial_balance

        tb = trial_balance(as_of=day)
        return {"balances": {row["account"].code: row["balance"] for row in tb["rows"] if row["balance"]},
                "totals": (tb["closing_debit"], tb["closing_credit"])}


RECEIPTS = ("vendor,reference,date,currency,sku,description,quantity,uom,unit_price,expected_date,warehouse,taxes,"
            "received,received_on,receipt,exchange_rate\n"
            "V-1,PO/OLD/7,2026-09-10,INR,TAPE-1,,5,kg,33.33,2026-10-20,WH1,none,3,2026-09-28,GRN/OLD/12,1\n")


class OpenReceiptsTests(ExitTestCase):
    """
    O696, goods received not billed (calc_imp/o696_grni.py): PO/OLD/7 for 5 kg of tape at 33.33, 3 received on
    28 September and not billed when the books opened on 1 October. The 3 kg come in as opening stock (99.99); the
    open_receipts row brings the order in with its 5 kg open and the 3 received, on GRNI at 99.99, moving no stock.
    """

    def setUp(self):
        super().setUp()
        self.ppv = Account.objects.create(code="5100", name="Price variance", account_type=AccountType.EXPENSE)
        company = Company.get()
        company.purchase_price_variance_account = self.ppv
        company.purchase_price_tolerance_percent = Decimal("5")  # the vendor's 34.00 is within it
        # In one currency the paisa the bills' parts round to is exchange (GoodsReceipt._clear_what_was_billed_ahead).
        company.fx_loss_account = company.fx_gain_account = Account.objects.create(
            code="6900", name="Exchange", account_type=AccountType.EXPENSE)
        company.save()
        self.vendor = Party.objects.create(code="V-1", name="Granule House", default_currency=self.inr,
                                           payment_terms=self.terms)
        PartyRoleAssignment.objects.create(party=self.vendor, role=PartyRole.VENDOR)
        self.tape = Item.objects.create(sku="TAPE-1", name="Tape", uom=self.kg)
        with self.on(GO_LIVE):
            BooksOpening.objects.create(opened_on=GO_LIVE, opening_account=self.accounts["3900"])
            self.kept("opening_stock", "sku,warehouse,quantity,unit_cost\nTAPE-1,WH1,3,33.33\n", reason="OPENING")
            self.report = run("open_receipts", RECEIPTS, commit=True)

    def balance(self, code):
        from apps.accounting.reports import trial_balance

        return next((row["balance"] for row in trial_balance(as_of=DAY)["rows"] if row["account"].code == code),
                    Decimal("0"))

    def bill(self, day, quantity, price):
        from apps.purchasing.models import Bill, BillLine, PurchaseOrderLine

        with self.on(day):
            bill = Bill.objects.create(vendor=self.vendor, bill_date=day, reference=f"GH/{day:%d}",
                                       payable_account=self.accounts["2000"], currency=self.inr,
                                       payment_terms=self.terms)
            BillLine.objects.create(bill=bill, order_line=PurchaseOrderLine.objects.get(), item=self.tape,
                                    quantity=Decimal(quantity), unit_price=Decimal(price))
            bill.post(apply_prepayments=False)
        return bill

    def test_the_bills_clear_what_the_opening_receipt_put_on_grni_to_the_paisa(self):
        from apps.inventory.models import StockMovement
        from apps.purchasing.models import GoodsReceipt, PurchaseOrder

        self.assertTrue(self.report.committed, self.report.errors)
        order = PurchaseOrder.objects.get(old_number="PO/OLD/7")
        receipt = GoodsReceipt.objects.get()
        line = order.lines.get()
        self.assertEqual((order.status, line.quantity, line.quantity_received(), receipt.is_opening_balance,
                          receipt.posted, receipt.reference, receipt.receipt_date),
                         ("confirmed", Decimal("5"), Decimal("3"), True, True, "GRN/OLD/12", datetime.date(2026, 9, 28)))
        # On GRNI at 99.99 against the opening account, which the opening stock's 99.99 leaves at nothing; the
        # shelf holds the opening stock alone.
        self.assertEqual((self.balance("2150"), self.balance("3900"), self.tape.stock_value_at(self.warehouse),
                          StockMovement.objects.filter(item=self.tape).count()),
                         (Decimal("-99.99"), Decimal("0"), Decimal("99.99"), 1))
        # 1.5 kg at 33.33 clears 50.00 (49.995); the other 1.5 at 34.00 clears what is left, 49.99, total first, so
        # GRNI ends at nothing: 1.00 is price, and the paisa the halves rounded to is exchange in one currency.
        self.bill(datetime.date(2026, 10, 5), "1.5", "33.33")
        self.assertEqual((self.balance("2150"), self.balance("5100"), self.balance("6900")),
                         (Decimal("-49.99"), Decimal("0"), Decimal("0")))
        second = self.bill(datetime.date(2026, 10, 6), "1.5", "34.00")
        self.assertEqual((self.balance("2150"), self.balance("5100"), self.balance("6900"), self.balance("2000")),
                         (Decimal("0.00"), Decimal("1.00"), Decimal("0.01"), Decimal("-101.00")))
        # The bill's own way back, a debit note in full, puts its 49.99 on GRNI again and takes the rest back.
        with self.on(datetime.date(2026, 10, 7)):
            second.create_debit_note(on_date=datetime.date(2026, 10, 7))
        self.assertEqual((self.balance("2150"), self.balance("5100"), self.balance("6900"), self.balance("2000")),
                         (Decimal("-49.99"), Decimal("0.00"), Decimal("0.00"), Decimal("-50.00")))
        self.assertEqual(self.tape.stock_value_at(self.warehouse), Decimal("99.99"))

    def test_the_same_file_twice_is_refused_and_nothing_moves(self):
        self.assertTrue(self.report.committed, self.report.errors)
        with self.on(GO_LIVE):
            again = run("open_receipts", RECEIPTS, commit=True)
        self.assertEqual([(row, column) for row, column, _ in again.errors], [(2, "reference")])
        self.assertEqual((self.balance("2150"), self.tape.stock_value_at(self.warehouse)),
                         (Decimal("-99.99"), Decimal("99.99")))

    def test_goods_received_after_the_books_opened_are_refused(self):
        with self.on(GO_LIVE):
            late = run("open_receipts", RECEIPTS.replace("PO/OLD/7", "PO/OLD/8").replace("2026-09-28", "2026-10-02"),
                       commit=True)
        self.assertEqual([(row, column) for row, column, _ in late.errors], [(2, "received_on")])
        self.assertIn("goods received since are received in the new books", str(late.errors))

    def test_an_order_or_its_goods_on_a_day_with_no_rate_are_refused_naming_where_the_rate_goes(self):
        # O714, the orders' half. The order is weighed at its own day's rate when it is confirmed; the goods post at
        # theirs, and may have come before the order was raised (the 12th here, ordered on the 20th, rate from the
        # 15th): asked with the rows, so nothing is confirmed or posted.
        from apps.core.models import ExchangeRate
        from apps.purchasing.models import GoodsReceipt, PurchaseOrder

        usd = Currency.objects.create(code="USD", name="Dollar")
        in_dollars = RECEIPTS.replace("PO/OLD/7", "PO/OLD/8").replace(",INR,", ",USD,").replace(",GRN/OLD/12,1\n",
                                                                                                ",GRN/OLD/12,\n")
        with self.on(GO_LIVE):
            report = run("open_receipts", in_dollars, commit=True)
        self.assertEqual(report.errors, [(2, "currency", (
            "the rate table has no rate for USD on or before 10-09-2026. Enter it first (Settings, Exchange rates): "
            "the row is valued in the base currency at its day's rate."))])
        ExchangeRate.objects.create(currency=usd, valid_from=datetime.date(2026, 9, 15), rate=Decimal("83.50"))
        with self.on(GO_LIVE):
            report = run("open_receipts", in_dollars.replace("2026-09-10", "2026-09-20")
                         .replace("2026-09-28", "2026-09-12"), commit=True)
        self.assertEqual(report.errors, [(2, "exchange_rate", (
            "the rate table has no rate for USD on or before 12-09-2026. Enter it first (Settings, Exchange rates): "
            "the row is valued in the base currency at its day's rate, and an exchange_rate in the file is only "
            "checked against it."))])
        self.assertEqual((PurchaseOrder.objects.count(), GoodsReceipt.objects.count(), self.balance("2150")),
                         (1, 1, Decimal("-99.99")))

    def test_sent_back_before_any_bill_the_shelf_and_grni_go_back_to_nothing(self):
        from apps.purchasing.models import GoodsReceipt

        with self.on(datetime.date(2026, 10, 3)):
            GoodsReceipt.objects.get().create_return(on_date=datetime.date(2026, 10, 3))
        self.assertEqual((self.balance("2150"), self.balance("5100"), self.tape.stock_value_at(self.warehouse),
                          self.tape.on_hand_at(self.warehouse)), (Decimal("0.00"), Decimal("0"), Decimal("0.00"), 0))

    def test_the_controller_brings_them_in_from_the_plant_and_not_from_outside_it(self):
        # The rule every import kind answers to (core.import_records, PLANT_ONLY_RIGHTS, g118): not a second one.
        from django.contrib.auth.models import Group, User
        from django.test import override_settings
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        controller = User.objects.create_user("controller")
        controller.groups.add(Group.objects.get(name="Controller"))
        text = RECEIPTS.replace("PO/OLD/7", "PO/OLD/9").replace("GRN/OLD/12", "GRN/OLD/14")
        with override_settings(PLANT_NETWORKS=["10.20.0.0/16"]):
            answers = {}
            for where, address in (("outside", "203.0.113.7"), ("plant", "10.20.0.14")):
                api = APIClient(REMOTE_ADDR=address)
                api.force_authenticate(controller)
                answers[where] = api.post("/api/imports/records/run/",
                                          {"kind": "open_receipts", "text": text, "commit": True}, format="json")
        self.assertEqual(answers["outside"].status_code, 403, answers["outside"].content)
        self.assertEqual((answers["plant"].status_code, answers["plant"].json()["committed"]), (200, True),
                         answers["plant"].content)
        self.assertEqual(self.balance("2150"), Decimal("-199.98"))


class ExitOpenReceiptsTests(ExitTestCase):
    def test_what_came_in_as_the_opening_position_goes_back_under_the_old_numbers(self):
        """
        O712: an open invoice, bill or opening receipt keeps the old system's number as its reference, and the GST
        return reports it under that; exported again it left under this system's own number, which the old system
        never issued. Taken in from the first export and exported again, the files read as the first ones did.
        """
        import csv

        kinds = ("parties", "items", "opening_stock", "open_invoices", "open_bills", "opening_balances",
                 "open_sales_orders", "open_purchase_orders", "open_receipts")
        with tempfile.TemporaryDirectory() as folder:
            self.export(folder, receipts=True)
            first = {name: open(os.path.join(folder, name), encoding="utf-8").read() for name in os.listdir(folder)}

        def renumbered(text, name):
            # As the old system numbered them: this company numbers from 1 again once the plant is rolled back, so
            # its own numbers would coincide with the files' and prove nothing.
            rows = list(csv.DictReader(io.StringIO(text)))
            for row in rows:
                row[name] = f"OLD/{row[name]}"
            out = io.StringIO()
            writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
            return out.getvalue()

        for name, field in (("open_invoices.csv", "reference"), ("open_bills.csv", "reference"),
                            ("open_receipts.csv", "receipt"), ("open_receipts.csv", "reference"),
                            ("open_sales_orders.csv", "reference")):
            first[name] = renumbered(first[name], field)
        with self.on(DAY):
            BooksOpening.objects.create(opened_on=DAY, opening_account=self.accounts["3900"])
            for kind in kinds:
                self.kept(kind, first[f"{kind}.csv"], reason="OPENING", memo="Back from the exit export")
        with tempfile.TemporaryDirectory() as folder:
            said = StringIO()
            call_command("export_for_exit", folder, "--as-of", DAY.isoformat(), stdout=said)
            self.assertIn("The files foot to the ledger.", said.getvalue())
            again = {name: open(os.path.join(folder, name), encoding="utf-8").read() for name in os.listdir(folder)}

        def column(text, name):
            return [row[name] for row in csv.DictReader(io.StringIO(text))]

        self.assertTrue(all(ref.startswith("OLD/") for ref in column(first["open_invoices.csv"], "reference")))
        self.assertEqual(column(again["open_invoices.csv"], "reference"), column(first["open_invoices.csv"], "reference"))
        self.assertEqual(column(again["open_bills.csv"], "reference"), column(first["open_bills.csv"], "reference"))
        self.assertEqual(column(again["open_receipts.csv"], "receipt"), column(first["open_receipts.csv"], "receipt"))
        # O713: an order too, and the buyer's PO and the vendor's reference in their own columns, not in its place.
        for name, field in (("open_sales_orders.csv", "reference"), ("open_sales_orders.csv", "customer_po"),
                            ("open_sales_orders.csv", "customer_po_date"), ("open_receipts.csv", "reference"),
                            ("open_receipts.csv", "vendor_reference")):
            with self.subTest(name=name, field=field):
                self.assertEqual(column(again[name], field), column(first[name], field))
        self.assertEqual([column(first["open_sales_orders.csv"], name)[0]
                          for name in ("customer_po", "customer_po_date")], ["SS/PO/551", "2026-11-22"])
        self.assertTrue(column(first["open_receipts.csv"], "reference")[0].startswith("OLD/PO-"))

    def test_goods_received_not_billed_go_back_with_their_order_and_the_bill_clears_them(self):
        # O696 (calc_imp/o696_grni.py): 5 kg of tape ordered at 33.33, 3 received on 14 November, 1 billed on the
        # 20th: GRNI holds 66.66 at the close of the 30th. It left as a balance the import refuses; now the order
        # leaves in open_receipts.csv with 4 kg open, 2 of them received, and comes back on GRNI at 66.66.
        with tempfile.TemporaryDirectory() as folder:
            said = self.export(folder, receipts=True)
            self.assertIn("The files foot to the ledger.", said)
            files = {name: open(os.path.join(folder, name), encoding="utf-8").read() for name in os.listdir(folder)}
            self.assertEqual(files["open_receipts.csv"].splitlines()[1:], [
                f"V-1,{self.tape_order.number},2026-11-12,INR,TAPE-1,,4,kg,33.33,,WH1,none,2,2026-11-14,"
                f"{self.tape_receipt.number},1,GH/Q/12"])
            self.assertEqual(files["open_purchase_orders.csv"].splitlines()[1:], [])
            self.assertEqual(files["opening_balances.csv"].splitlines()[1:], [
                "1010,50500.00,,Bank", "3000,,50195.50,Capital",
                "3900,,1484.50,\"Opening balances, with what the open documents, the stock and the register put on "
                "it\"", "4000,,1180.00,Sales", "6000,2360.00,,Freight"])
            self.assertIn("Goods received not billed", files["totals.txt"])
            with self.on(DAY):
                BooksOpening.objects.create(opened_on=DAY, opening_account=self.accounts["3900"])
                for kind in ("parties", "items", "opening_stock", "open_invoices", "open_bills", "opening_balances",
                             "open_sales_orders", "open_purchase_orders", "open_receipts"):
                    self.kept(kind, files[f"{kind}.csv"], reason="OPENING", memo="Back from the exit export")
        back = self.position()
        self.assertEqual({code: self.source["balances"][code] for code in ("1200", "2000", "2150")},
                         {"1200": Decimal("295.49"), "2000": Decimal("-2393.33"), "2150": Decimal("-66.66")})
        self.assertEqual(self.source["totals"], (Decimal("53835.49"), Decimal("53835.49")))
        self.assertEqual((back["balances"], back["totals"], back["shelves"]),
                         (self.source["balances"], self.source["totals"], self.source["shelves"]))
        # The bill for the 2 kg clears what came back, to the paisa, and the 2 still to come can come.
        from apps.purchasing.models import Bill, BillLine, PurchaseOrder

        line = PurchaseOrder.objects.get().lines.get()
        self.assertEqual((line.quantity, line.quantity_received(), line.quantity_billable()),
                         (Decimal("4"), Decimal("2"), Decimal("2")))
        with self.on(datetime.date(2026, 12, 2)):
            bill = Bill.objects.create(vendor=line.order.vendor, bill_date=datetime.date(2026, 12, 2), reference="GH-81",
                                       payable_account=self.accounts["2000"], currency=self.inr)
            BillLine.objects.create(bill=bill, order_line=line, item=line.item, quantity=Decimal("2"),
                                    unit_price=Decimal("33.33"))
            bill.post(apply_prepayments=False)
        from apps.accounting.reports import trial_balance

        after = {row["account"].code: row["balance"] for row in trial_balance(as_of=datetime.date(2026, 12, 2))["rows"]}
        self.assertEqual((after.get("2150", Decimal("0")), after["2000"]), (Decimal("0"), Decimal("-2459.99")))
