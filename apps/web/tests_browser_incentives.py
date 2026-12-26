"""
Export incentives and licences in the browser, as the people who do the work (L37; calc_w3-trade/l37_scenarios.py).

The export is tests_browser_exports' EUR 1,370.00 of 10 September 2026. Its shipping bill, 1234567 of 14 September
at INNSA1, states FOB EUR 1,370.00 at the customs rate 82.90: 1,13,573.00 in the books' money, the calc's figure.
RoDTEP at 1.40% books 1,590 (1,590.02 to the rupee); drawback at 1.50% capped at 1.40 each books 1,400 on 1,000
sacks. Customs pay 1,350.00 of the drawback, the 50.00 short is written off, and the receipt is reversed. A scrip
credits the 1,590; 1,000.00 of its face is sold for 980.00 (20.00 lost) and the sale reversed. Accounts payable keep
an Advance Authorisation of 1 September 2026 whose obligation (1,13,573.00 and 1,000) one export meets: it is listed
46 days before its end on 1 March 2028, redeemed by its certificate and reopened.
"""

import datetime
import re
from decimal import Decimal

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.accounting.models import Account, AccountType
from apps.purchasing.licences import RULES, BillScripPayment, Licence, LicenceExport, ObligationRule
from apps.purchasing.models import Bill
from apps.sales.exports import ShippingBill
from apps.sales.incentives import (
    ExportIncentive, IncentiveClearing, IncentiveRate, IncentiveScrip, ScripLine, ScripUse,
)
from apps.sales.models import SalesSettings

from .tests_browser_exports import ExportBrowserCase

APRIL = datetime.date(2026, 4, 1)
SB_DAY = datetime.date(2026, 9, 14)


class IncentiveBrowserCase(ExportBrowserCase):
    def setUp(self):
        super().setUp()

        def account(code, name, kind):
            return Account.objects.create(code=code, name=name, account_type=kind)

        self.rodtep_due = account("1330", "RoDTEP receivable", AccountType.ASSET)
        self.drawback_due = account("1331", "Drawback receivable", AccountType.ASSET)
        self.scrips = account("1335", "RoDTEP scrips", AccountType.ASSET)
        self.income = account("4950", "Export incentives", AccountType.INCOME)
        self.scrip_loss = account("5950", "Loss on scrips", AccountType.EXPENSE)
        SalesSettings.objects.update(rodtep_receivable_account=self.rodtep_due,
                                     drawback_receivable_account=self.drawback_due,
                                     export_incentive_income_account=self.income, rodtep_scrip_account=self.scrips,
                                     scrip_loss_account=self.scrip_loss)
        IncentiveRate.objects.create(scheme="rodtep", tariff_code="63053300", valid_from=APRIL,
                                     rate_percent=Decimal("1.40"), citation="Test figure")
        IncentiveRate.objects.create(scheme="drawback", tariff_code="63053300", valid_from=APRIL,
                                     rate_percent=Decimal("1.50"), cap_per_unit=Decimal("1.40"), cap_unit="each",
                                     citation="Test figure")

    def shipping_bill(self, filed_under=""):
        return ShippingBill.objects.create(invoice=self.export, sb_number="1234567", sb_date=SB_DAY,
                                           port_code="INNSA1", fob=Decimal("1370.00"),
                                           customs_rate=Decimal("82.90"), filed_under=filed_under)


class IncentivesInTheBrowserTests(IncentiveBrowserCase):
    def test_receivables_book_rodtep_and_drawback_on_the_shipping_bill_and_clear_the_drawback(self):
        accounts = self.sign_in(self.person("AR Manager"), f"/app/sales/exports/{self.export.pk}")
        accounts.get_by_role("button", name="Record the shipping bill").click()
        form = accounts.get_by_role("form", name="Record the shipping bill")
        form.get_by_label("Shipping bill number").fill("1234567")
        form.get_by_label("Date", exact=True).fill(SB_DAY.isoformat())
        form.get_by_label("Port code").fill("innsa1")
        form.get_by_label("FOB", exact=True).fill("1370.00")
        form.get_by_label("Customs exchange rate").fill("82.90")
        form.get_by_role("button", name="Record the shipping bill").click()
        self.toast(accounts, "Added")
        bill_row = accounts.locator("section.related", has_text="Shipping bill").locator("tbody tr").first
        expect(bill_row).to_contain_text("1,13,573.00")

        incentives = accounts.locator("section.related", has_text="Export incentives")
        accounts.get_by_role("button", name="Book an incentive").click()
        form = accounts.get_by_role("form", name="Book an incentive")
        form.get_by_label("Booked on").fill(SB_DAY.isoformat())
        form.get_by_role("button", name="Book an incentive").click()
        self.toast(accounts, "Added")
        expect(incentives.locator("tbody tr", has_text="RoDTEP")).to_contain_text("1,590.00")

        accounts.get_by_role("button", name="Book an incentive").click()
        form = accounts.get_by_role("form", name="Book an incentive")
        form.get_by_label("Scheme").select_option(label="Duty drawback")
        form.get_by_label("Quantity shipped").fill("1000")
        form.get_by_label("Booked on").fill(SB_DAY.isoformat())
        form.get_by_role("button", name="Book an incentive").click()
        self.toast(accounts, "Added")
        expect(incentives.locator("tbody tr", has_text="Duty drawback")).to_contain_text("1,400.00")
        self.assertEqual((self.ledger(self.rodtep_due), self.ledger(self.drawback_due), -self.ledger(self.income)),
                         (Decimal("1590.00"), Decimal("1400.00"), Decimal("2990.00")))

        drawback = ExportIncentive.objects.get(scheme="drawback")
        accounts.goto(f"{self.live_server_url}/app/sales/export-incentives/{drawback.pk}")
        expect(accounts.get_by_label("Outstanding", exact=True)).to_have_text("1,400.00")
        accounts.get_by_role("button", name="Receive drawback").click()
        form = accounts.get_by_role("form", name="Receive drawback")
        form.get_by_label("Amount").fill("1350.00")
        form.get_by_label("Into").select_option(label="1010 · Bank")
        form.get_by_label("Received on").fill("2026-09-30")
        form.get_by_label("Scroll or bank reference").fill("DBK-4471")
        form.get_by_role("button", name="Receive drawback").click()
        self.toast(accounts, "Drawback received")
        expect(accounts.get_by_label("Outstanding", exact=True)).to_have_text("50.00")

        accounts.get_by_role("button", name="Write off").click()
        form = accounts.get_by_role("form", name="Write off")
        form.get_by_label("Why").fill("Customs sanctioned 1,350")
        form.get_by_label("Written off on").fill("2026-10-01")
        form.get_by_role("button", name="Write off").click()
        self.toast(accounts, "Written off")
        expect(accounts.get_by_label("Outstanding", exact=True)).to_have_text("0.00")
        expect(accounts.get_by_text("Cleared", exact=True)).to_be_visible()
        self.assertEqual((self.ledger(self.drawback_due), self.ledger(self.bank)), (Decimal("0.00"), Decimal("1350.00")))

        received = accounts.locator("section.related", has_text="Received and written off").locator(
            "tbody tr", has_text="DBK-4471")
        with self.answering(accounts, ""):
            received.get_by_role("button", name="Reverse", exact=True).click()
            self.toast(accounts, "Reversed")
        expect(accounts.get_by_label("Outstanding", exact=True)).to_have_text("1,350.00")
        self.assertEqual(IncentiveClearing.objects.filter(reversed_entry__isnull=True).count(), 1)
        self.assertEqual(self.ledger(self.bank), Decimal("0.00"))

        # Booked wrong: the RoDTEP, which nothing cleared, is voided and booked again from the export (calc H3). The
        # GST officer reads it and may not void it.
        rodtep = ExportIncentive.objects.get(scheme="rodtep")
        officer = self.sign_in(self.person("GST Officer"), f"/app/sales/export-incentives/{rodtep.pk}",
                               page=self.new_page())
        expect(officer.get_by_label("Outstanding", exact=True)).to_have_text("1,590.00")
        expect(officer.get_by_role("button", name="Void", exact=True)).to_have_count(0)
        accounts.goto(f"{self.live_server_url}/app/sales/export-incentives/{rodtep.pk}")
        expect(accounts.get_by_label("Outstanding", exact=True)).to_have_text("1,590.00")
        accounts.get_by_role("button", name="Void", exact=True).click()
        form = accounts.get_by_role("form", name="Void")
        form.get_by_label("Why").fill("Booked on the wrong tariff line")
        form.get_by_label("Voided on").fill("2026-09-20")
        form.get_by_role("button", name="Void", exact=True).click()
        self.toast(accounts, "Incentive voided")
        expect(accounts.get_by_label("Voided because", exact=True)).to_have_text(
            "Booked on the wrong tariff line (2026-09-20)")
        expect(accounts.get_by_label("Outstanding", exact=True)).to_have_text("0.00")
        self.assertEqual((self.ledger(self.rodtep_due), -self.ledger(self.income)), (Decimal("0.00"), Decimal("1350.00")))
        accounts.goto(f"{self.live_server_url}/app/sales/exports/{self.export.pk}")
        rows = incentives.locator("tbody tr", has_text="RoDTEP")
        expect(rows.filter(has_text="Void")).to_have_count(1)
        accounts.get_by_role("button", name="Book an incentive").click()
        form = accounts.get_by_role("form", name="Book an incentive")
        form.get_by_label("Booked on").fill(SB_DAY.isoformat())
        form.get_by_role("button", name="Book an incentive").click()
        self.toast(accounts, "Added")
        expect(rows).to_have_count(2)
        expect(rows.filter(has_text="Outstanding")).to_contain_text("1,590.00")
        self.assertEqual((self.ledger(self.rodtep_due), -self.ledger(self.income)), (Decimal("1590.00"), Decimal("2940.00")))

        rep = self.sign_in(self.person("Sales Rep"), f"/app/sales/exports/{self.export.pk}", page=self.new_page())
        expect(rep.get_by_label("Still owed", exact=True)).to_be_visible()
        expect(rep.get_by_role("heading", name="Export incentives")).to_have_count(0)
        expect(self.links(rep, "Export incentives")).to_have_count(0)
        self.assertEqual(self.problems, [])

    def test_receivables_credit_a_scrip_sell_part_of_it_and_reverse_the_sale(self):
        rodtep = ExportIncentive.objects.create(shipping_bill=self.shipping_bill(), scheme="rodtep",
                                                booked_on=SB_DAY)
        self.assertEqual(rodtep.amount, Decimal("1590.00"))
        accounts = self.sign_in(self.person("AR Manager"), "/app/sales/rodtep-scrips/new")
        accounts.get_by_label("Scrip number").fill("rd2026000123")
        accounts.get_by_label("Made on").fill("2026-09-20")
        accounts.get_by_label("Expires on").fill("2027-09-19")
        accounts.get_by_role("button", name="Create", exact=True).click()
        accounts.wait_for_url(re.compile(r"/sales/rodtep-scrips/\d+$"))
        expect(accounts.get_by_role("heading", name="Scrip RD2026000123")).to_be_visible()

        accounts.get_by_role("button", name="Add a shipping bill").click()
        form = accounts.get_by_role("form", name="Add a shipping bill")
        form.get_by_role("combobox", name="RoDTEP on").fill("1234567")
        accounts.get_by_role("option", name=re.compile("1234567")).click()
        form.get_by_role("button", name="Add a shipping bill").click()
        self.toast(accounts, "Added")
        expect(accounts.get_by_label("Face", exact=True)).to_have_text("1,590.00")

        accounts.get_by_role("button", name="Credit", exact=True).click()
        self.toast(accounts, "Scrip credited")
        expect(accounts.get_by_label("Left on it", exact=True)).to_have_text("1,590.00")
        self.assertEqual((self.ledger(self.scrips), self.ledger(self.rodtep_due)), (Decimal("1590.00"), Decimal("0.00")))

        accounts.get_by_role("button", name="Sell", exact=True).click()
        form = accounts.get_by_role("form", name="Sell")
        form.get_by_label("Face sold").fill("1000.00")
        form.get_by_label("Price received").fill("980.00")
        form.get_by_label("Into").select_option(label="1010 · Bank")
        form.get_by_label("Sold on").fill("2026-09-22")
        form.get_by_role("button", name="Sell", exact=True).click()
        self.toast(accounts, "Added")
        expect(accounts.get_by_label("Left on it", exact=True)).to_have_text("590.00")
        sale = accounts.locator("section.related", has_text="Sold and used").locator("tbody tr").first
        expect(sale).to_contain_text("20.00")
        self.assertEqual((self.ledger(self.bank), self.ledger(self.scrip_loss)), (Decimal("980.00"), Decimal("20.00")))

        with self.answering(accounts, ""):
            sale.get_by_role("button", name="Reverse", exact=True).click()
            self.toast(accounts, "Reversed")
        expect(accounts.get_by_label("Left on it", exact=True)).to_have_text("1,590.00")
        self.assertTrue(ScripUse.objects.get().reversed_entry_id)

        # The GST officer reads the scrip and what it holds; selling it is the receivables desk's.
        officer = self.sign_in(self.person("GST Officer"), f"/app/sales/rodtep-scrips/{IncentiveScrip.objects.get().pk}",
                               page=self.new_page())
        expect(officer.get_by_label("Left on it", exact=True)).to_have_text("1,590.00")
        expect(officer.get_by_role("button", name="Sell", exact=True)).to_have_count(0)
        expect(officer.get_by_role("button", name="Void", exact=True)).to_have_count(0)

        accounts.get_by_role("button", name="Void", exact=True).click()
        form = accounts.get_by_role("form", name="Void")
        form.get_by_label("Why").fill("Typed against the wrong bill")
        form.get_by_label("Voided on").fill("2026-09-25")
        form.get_by_role("button", name="Void", exact=True).click()
        self.toast(accounts, "Scrip voided")
        self.assertEqual(IncentiveScrip.objects.get().status, "void")
        self.assertEqual(ExportIncentive.objects.get().outstanding(), Decimal("1590.00"))
        self.assertEqual(self.problems, [])

    def test_the_controller_keeps_the_rates_and_rules_as_dated_data(self):
        controller = self.sign_in(self.person("Controller"), "/app/sales/incentive-rates/new")
        controller.get_by_label("Scheme").select_option(label="Duty drawback")
        controller.get_by_label("Tariff line").fill("5407.20.00")
        controller.get_by_label("Applies from").fill("2026-10-01")
        controller.get_by_label("% of FOB").fill("1.100")
        controller.get_by_label("Source").fill("Notification 77/2023-Customs (N.T.), test figure")
        controller.get_by_role("button", name="Create", exact=True).click()
        controller.wait_for_url(re.compile(r"/sales/incentive-rates/\d+$"))
        expect(controller.get_by_role("heading", name="Duty drawback 54072000 from 2026-10-01")).to_be_visible()
        self.assertTrue(IncentiveRate.objects.filter(tariff_code="54072000").exists())

        for rule in RULES:
            ObligationRule.objects.get_or_create(kind=rule["kind"], valid_from=rule["valid_from"], defaults=rule)
        controller.goto(f"{self.live_server_url}/app/purchasing/obligation-rules/new")
        controller.get_by_label("Licences issued from").fill("2027-04-01")
        controller.get_by_label("Months to export").fill("24")
        controller.get_by_label("Source").fill("Foreign Trade Policy amendment, test figure")
        controller.get_by_role("button", name="Create", exact=True).click()
        controller.wait_for_url(re.compile(r"/purchasing/obligation-rules/\d+$"))
        with self.answering(controller, ""):
            controller.get_by_role("button", name="Delete", exact=True).click()
        controller.wait_for_url(re.compile(r"/purchasing/obligation-rules$"))
        self.assertFalse(ObligationRule.objects.filter(valid_from=datetime.date(2027, 4, 1)).exists())

        accounts = self.sign_in(self.person("AR Manager"), "/app/", page=self.new_page())
        expect(self.links(accounts, "Export incentives")).to_have_count(1)
        expect(self.links(accounts, "Export obligation rules")).to_have_count(0)
        self.assertEqual(self.problems, [])


class LicencesInTheBrowserTests(IncentiveBrowserCase):
    def setUp(self):
        super().setUp()
        for rule in RULES:
            ObligationRule.objects.get_or_create(kind=rule["kind"], valid_from=rule["valid_from"], defaults=rule)
        self.bill = self.shipping_bill(filed_under="advance")

    def test_payables_keep_the_licence_discharge_it_redeem_it_and_reopen_it(self):
        payables = self.sign_in(self.person("AP Manager"), "/app/purchasing/licences/new")
        payables.get_by_label("Licence number").fill("0310123456")
        payables.get_by_label("Issued on").fill("2026-09-01")
        payables.get_by_label("Port of registration").fill("incCU1")
        payables.get_by_label("Product to export").fill("PP woven sacks")
        payables.get_by_label("Export obligation, FOB in rupees").fill("113573.00")
        payables.get_by_label("Export obligation, quantity").fill("1000")
        payables.get_by_label("Exported in").select_option(label="each")
        payables.get_by_role("button", name="Create", exact=True).click()
        payables.wait_for_url(re.compile(r"/purchasing/licences/\d+$"))
        licence = Licence.objects.get()
        expect(payables.get_by_label("Export by", exact=True)).to_have_value("2028-03-01")
        expect(payables.get_by_label("Still to export", exact=True)).to_have_text("1,13,573.00")
        expect(payables.get_by_role("button", name="Redeem", exact=True)).to_have_count(0)

        buyer = self.sign_in(self.person("Purchase Manager"), "/app/purchasing/export-obligations", page=self.new_page())
        buyer.get_by_label("As on").fill("2028-01-15")
        listed = buyer.locator("tbody tr", has_text="0310123456")
        expect(listed).to_contain_text("46")
        expect(listed).to_contain_text("1,13,573.00")
        buyer.get_by_label("As on").fill("2027-12-01")
        expect(buyer.get_by_text("No licence's obligation ends within these days.")).to_be_visible()

        payables.get_by_role("button", name="Add an export").click()
        form = payables.get_by_role("form", name="Add an export")
        form.get_by_role("combobox", name="Shipping bill").fill("1234567")
        payables.get_by_role("option", name=re.compile("1234567")).click()
        form.get_by_label("Quantity").fill("1000")
        form.get_by_role("button", name="Add an export").click()
        self.toast(payables, "Added")
        expect(payables.get_by_label("Still to export", exact=True)).to_have_text("0.00")
        self.assertEqual(LicenceExport.objects.get().fob_inr, Decimal("113573.00"))

        payables.get_by_role("button", name="Redeem", exact=True).click()
        form = payables.get_by_role("form", name="Redeem")
        form.get_by_label("EODC number").fill("EODC/KOL/2026/0042")
        form.get_by_label("Redeemed on").fill("2026-12-01")
        form.get_by_role("button", name="Redeem", exact=True).click()
        self.toast(payables, "Licence redeemed")
        expect(payables.get_by_label("Discharge certificate", exact=True)).to_have_text(
            "EODC/KOL/2026/0042 of 2026-12-01")
        expect(payables.get_by_role("button", name="Add an export")).to_have_count(0)

        payables.get_by_role("button", name="Reopen", exact=True).click()
        form = payables.get_by_role("form", name="Reopen")
        form.get_by_label("Why").fill("Certificate withdrawn by DGFT")
        form.get_by_role("button", name="Reopen", exact=True).click()
        self.toast(payables, "Licence reopened")
        expect(payables.get_by_role("button", name="Add an export")).to_be_visible()
        licence.refresh_from_db()
        self.assertEqual((licence.status, licence.reopened_because), ("open", "Certificate withdrawn by DGFT"))

        exports = payables.locator("section.related", has_text="Exports discharging it")
        exports.locator("tbody tr").first.get_by_role("button", name="Remove the line").click()
        self.toast(payables, "Removed")
        expect(payables.get_by_label("Still to export", exact=True)).to_have_text("1,13,573.00")

        # The purchase manager reads the licence and its exports, and changes nothing.
        buyer.goto(f"{self.live_server_url}/app/purchasing/licences/{licence.pk}")
        expect(buyer.get_by_label("Still to export", exact=True)).to_have_text("1,13,573.00")
        expect(buyer.get_by_role("button", name="Add an export")).to_have_count(0)
        expect(buyer.get_by_role("button", name="Reopen", exact=True)).to_have_count(0)
        rep = self.sign_in(self.person("Sales Rep"), "/app/", page=self.new_page())
        expect(self.links(rep, "Export licences")).to_have_count(0)
        expect(self.links(rep, "Export obligations")).to_have_count(0)
        self.assertEqual(self.problems, [])


class DutyPaidByScripInTheBrowserTests(IncentiveBrowserCase):
    """
    Calc H: 1,000 each at EUR 4.00 imported, cleared on BE 4417823 of 6 October 2026 at the customs rate 1.30 with
    freight EUR 200.00 and insurance EUR 40.00: assessable 5,512.00, basic duty 413, surcharge 41, IGST 1,074, a duty
    bill of 1,528.00. The scrip crediting the export's RoDTEP (1,590.00) pays the 413 of basic duty, and is reversed.
    """

    BE_DAY = datetime.date(2026, 10, 6)

    def setUp(self):
        super().setUp()
        rodtep = ExportIncentive.objects.create(shipping_bill=self.shipping_bill(), scheme="rodtep", booked_on=SB_DAY)
        scrip = IncentiveScrip.objects.create(scrip_number="RD2026000123", scrip_date=datetime.date(2026, 9, 20),
                                              expires_on=datetime.date(2027, 9, 19))
        ScripLine.objects.create(scrip=scrip, incentive=rodtep)
        scrip.credit()
        self.entry = self.bill_of_entry()

    def bill_of_entry(self):
        from apps.accounting.models import PartyTaxProfile
        from apps.core.models import Party, PartyRole, PartyRoleAssignment
        from apps.purchasing.imports import BillOfEntry
        from apps.purchasing.models import GoodsReceipt, GoodsReceiptLine, PurchaseOrder, PurchaseOrderLine

        def account(code, name, kind):
            return Account.objects.create(code=code, name=name, account_type=kind)

        def vendor(code, name, currency):
            party = Party.objects.create(code=code, name=name, default_currency=currency)
            PartyRoleAssignment.objects.create(party=party, role=PartyRole.VENDOR)
            return party

        payable = account("2000", "Sundry creditors", AccountType.LIABILITY)
        self.duty_payable = account("2460", "Customs duty payable", AccountType.LIABILITY)
        supplier = vendor("V-RHEIN", "Rhein Polymers GmbH", self.eur)
        PartyTaxProfile.objects.create(party=supplier, gst_registration="overseas")
        order = PurchaseOrder.objects.create(vendor=supplier, order_date=datetime.date(2026, 9, 20), currency=self.eur)
        line = PurchaseOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("1000"),
                                                unit_price=Decimal("4.00"))
        order.confirm()
        received = datetime.date(2026, 10, 1)
        receipt = GoodsReceipt.objects.create(purchase_order=order, receipt_date=received)
        GoodsReceiptLine.objects.create(receipt=receipt, order_line=line, warehouse=self.warehouse,
                                        quantity_received=Decimal("1000"))
        receipt.post()
        bill = order.create_bill(payable, bill_date=received, reference="RP/2026/77")
        bill.post()
        entry = BillOfEntry.objects.create(
            be_number="4417823", be_date=self.BE_DAY, port_code="INNSA1", currency=self.eur,
            customs_rate=Decimal("1.3000"), freight=Decimal("200.00"), insurance=Decimal("40.00"),
            bcd_rate=Decimal("7.5"), customs_party=vendor("V-CUSTOMS", "Commissioner of Customs, Mumbai", self.usd),
            payable_account=self.duty_payable, duty_account=account("5160", "Customs duty", AccountType.EXPENSE),
            igst_account=account("1313", "IGST input", AccountType.ASSET))
        entry.clear_receipt(receipt, bill)
        entry.post()
        return BillOfEntry.objects.get(pk=entry.pk)

    def owed(self):
        return Bill.objects.get(pk=self.entry.duty_bill_id).amount_due()

    def test_payables_pay_basic_duty_from_the_scrip_and_reverse_it(self):
        totals = self.entry.totals()
        self.assertEqual((totals["assessable_value"], totals["bcd"], totals["sws"], totals["igst"], self.owed()),
                         (Decimal("5512.00"), Decimal("413.00"), Decimal("41.00"), Decimal("1074.00"),
                          Decimal("1528.00")))
        payables = self.sign_in(self.person("AP Manager"), f"/app/purchasing/bills-of-entry/{self.entry.pk}")
        expect(payables.get_by_label("Basic customs duty", exact=True)).to_have_text("413.00")
        payables.get_by_role("button", name="Pay duty with scrip").click()
        form = payables.get_by_role("form", name="Pay duty with scrip")
        form.get_by_label("RoDTEP scrip").select_option(label="RD2026000123 · 1,590.00 left · expires 19 Sep 2027")
        form.get_by_label("Amount").fill("414.00")
        form.get_by_label("Paid on").fill(self.BE_DAY.isoformat())
        form.get_by_role("button", name="Pay duty with scrip").click()
        expect(payables.locator(".toast-bad", has_text="413.00 of it not yet paid by scrip")).to_be_visible()
        self.assertFalse(BillScripPayment.objects.exists())
        form.get_by_label("Amount").fill("413.00")
        form.get_by_role("button", name="Pay duty with scrip").click()
        self.toast(payables, "Duty paid by scrip")
        paid = payables.locator("section.related", has_text="Duty paid by scrip").locator("tbody tr").first
        expect(paid).to_contain_text("RD2026000123")
        expect(paid).to_contain_text("413.00")
        self.assertEqual((self.owed(), IncentiveScrip.objects.get().balance(), self.ledger(self.duty_payable)),
                         (Decimal("1115.00"), Decimal("1177.00"), Decimal("-1115.00")))

        # The GST officer reads the bill of entry and may not spend a scrip on it.
        officer = self.sign_in(self.person("GST Officer"), f"/app/purchasing/bills-of-entry/{self.entry.pk}",
                               page=self.new_page())
        expect(officer.get_by_label("Basic customs duty", exact=True)).to_have_text("413.00")
        expect(officer.get_by_role("button", name="Pay duty with scrip")).to_have_count(0)

        with self.answering(payables, ""):
            paid.get_by_role("button", name="Reverse", exact=True).click()
            self.toast(payables, "Scrip payment reversed")
        expect(paid).to_contain_text("Reversed")
        self.assertEqual((self.owed(), IncentiveScrip.objects.get().balance(), self.ledger(self.duty_payable)),
                         (Decimal("1528.00"), Decimal("1590.00"), Decimal("-1528.00")))
        # The one 400 is the refusal above, answered in words.
        self.assertEqual([problem for problem in self.problems if "status of 400" not in problem], [])
