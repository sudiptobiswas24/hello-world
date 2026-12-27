"""
Export papers in the browser, as the people who do the work (L20; calc_w3-trade/l20_scenarios.py, part B).

An export to a buyer in Europe on payment of IGST: EUR 1,370.00 and IGST 246.60 on 10 September 2026, booked at
EUR 1 = USD 1.20 (the sales fixture keeps its books in dollars). The receivables desk records the shipping bill,
1234567 of 14 September at INNSA1, so the FEMA period wants the money home by 14 June 2027; the bank's EUR 1,370
of 15 October, at 1.25, is realised against it with its eBRC and books 68.50 gained; withdrawn, the gain goes and
the buyer owes 1,370.00 again. The GST officer claims the 295.92 of IGST back on a refund claim and lodges it;
accounts book the refund into the bank and reverse it; the officer voids the claim. A rep records nothing.
"""

import datetime
import re
from decimal import Decimal

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.accounting.gst import GstSettings
from apps.accounting.models import (
    Account, AccountType, FiscalPosition, FiscalPositionTaxMapping, JournalLine, PartyTaxProfile, Payment,
    PaymentDirection, Tax,
)
from apps.core.models import Company, Currency, ExchangeRate, Party, PartyRole, PartyRoleAssignment
from apps.sales.exports import (
    FEMA_NINE_MONTHS, IgstRefundClaim, IgstRefundClaimLine, RealisationPeriod, ShippingBill,
)
from apps.sales.models import Invoice, InvoiceLine, SalesSettings
from apps.sales.tests_base import a_port

from .tests_browser import BrowserTestCase

INVOICED = datetime.date(2026, 9, 10)
REALISED = datetime.date(2026, 10, 15)


class ExportBrowserCase(BrowserTestCase):
    """The export of 10 September, posted with its IGST moved to the refund receivable; shared with L37's tests."""

    def setUp(self):
        super().setUp()
        from apps.gst.tests import gstin

        def account(code, name, kind, **more):
            return Account.objects.create(code=code, name=name, account_type=kind, **more)

        self.gain = account("4900", "Exchange gain", AccountType.INCOME)
        self.refund = account("1320", "IGST refund receivable", AccountType.ASSET)
        Company.objects.update(fx_gain_account=self.gain,
                               fx_loss_account=account("5900", "Exchange loss", AccountType.EXPENSE))
        self.eur = Currency.objects.create(code="EUR", name="Euro")
        ExchangeRate.objects.create(currency=self.eur, rate=Decimal("1.20"), valid_from=datetime.date(2026, 1, 1))
        ExchangeRate.objects.create(currency=self.eur, rate=Decimal("1.25"), valid_from=datetime.date(2026, 10, 1))

        def tax(code, rate, head, out):
            payable = account(out, code, AccountType.LIABILITY)
            return Tax.objects.create(code=code, name=code, rate=Decimal(rate), gst_head=head,
                                      collected_account=payable, paid_account=payable)

        cgst, sgst, self.igst = tax("CGST9", "9", "cgst", "2201"), tax("SGST9", "9", "sgst", "2202"), \
            tax("IGST18", "18", "igst", "2203")
        self.pair = [cgst, sgst]
        inter = FiscalPosition.objects.create(code="INTER", name="Inter-state")
        FiscalPositionTaxMapping.objects.create(fiscal_position=inter, source_tax=cgst, target_tax=self.igst)
        FiscalPositionTaxMapping.objects.create(fiscal_position=inter, source_tax=sgst, target_tax=None)
        GstSettings.objects.create(gstin=gstin("27AABCD1234E1Z"), interstate_position=inter)
        self.item.hsn_code = "63053300"
        self.item.save()
        settings = SalesSettings.get()
        settings.export_igst_refund_account = self.refund
        settings.save()
        # Loaded by sales 0002_squashed_2026_special; the fast test settings build the tables without running it.
        RealisationPeriod.objects.get_or_create(shipped_from=FEMA_NINE_MONTHS["shipped_from"],
                                                defaults=FEMA_NINE_MONTHS)

        self.abroad = Party.objects.create(code="EU-1", name="Hamburg Sacks GmbH", default_currency=self.eur)
        PartyRoleAssignment.objects.create(party=self.abroad, role=PartyRole.CUSTOMER)
        PartyTaxProfile.objects.create(party=self.abroad, gst_registration="overseas")
        self.export = Invoice.objects.create(customer=self.abroad, invoice_date=INVOICED, receivable_account=self.ar,
                                             currency=self.eur, port_address=a_port())
        line = InvoiceLine.objects.create(invoice=self.export, item=self.item, quantity=Decimal("1000"),
                                          unit_price=Decimal("1.37"), revenue_account=self.revenue)
        line.taxes.set(self.pair)
        self.export.post()

    def ledger(self, account):
        lines = JournalLine.objects.filter(account=account, entry__posted=True)
        return sum((row.debit - row.credit for row in lines), Decimal("0"))

    def receipt(self):
        payment = Payment.objects.create(party=self.abroad, direction=PaymentDirection.RECEIPT, payment_date=REALISED,
                                         amount=Decimal("1370"), currency=self.eur, bank_account=self.bank,
                                         counterpart_account=self.ar)
        payment.post()
        return payment


class ExportsInTheBrowserTests(ExportBrowserCase):
    def test_receivables_record_the_shipping_bill_realise_the_money_and_withdraw_it(self):
        # The IGST left the buyer's account as the invoice posted: they owe the price, the refund holds the tax.
        self.assertEqual(self.ledger(self.refund), Decimal("295.92"))
        receipt = self.receipt()
        accounts = self.sign_in(self.person("AR Manager"), f"/app/sales/exports/{self.export.pk}")
        expect(accounts.get_by_label("Still owed", exact=True)).to_have_text("1,370.00")
        expect(accounts.get_by_label("IGST on it", exact=True)).to_have_text("246.60")
        expect(accounts.get_by_label("Realise by", exact=True)).to_have_text("10 Jun 2027")
        expect(accounts.get_by_role("link", name="Packing list")).to_be_visible()

        accounts.get_by_role("button", name="Record the shipping bill").click()
        form = accounts.get_by_role("form", name="Record the shipping bill")
        form.get_by_label("Shipping bill number").fill("1234567")
        form.get_by_label("Date", exact=True).fill("2026-09-14")
        form.get_by_label("Port code").fill("innsa1")
        form.get_by_role("button", name="Record the shipping bill").click()
        self.toast(accounts, "Added")
        # The period now runs from the shipping bill: nine months from 14 September.
        expect(accounts.get_by_label("Realise by", exact=True)).to_have_text("14 Jun 2027")
        expect(accounts.get_by_label("Shipping bill", exact=True)).to_have_text("1234567 of 14.09.2026 at INNSA1")
        self.assertEqual(ShippingBill.objects.get(invoice=self.export).port_code, "INNSA1")

        accounts.get_by_role("button", name="Realise", exact=True).click()
        form = accounts.get_by_role("form", name="Realise")
        form.get_by_role("combobox", name="Receipt").fill(receipt.number)
        accounts.get_by_role("option", name=re.compile(re.escape(receipt.number))).click()
        form.get_by_label("Amount realised").fill("1370.00")
        form.get_by_label("Applied on").fill(REALISED.isoformat())
        form.get_by_label("eBRC number").fill("ebrc260001")
        form.get_by_label("eBRC date").fill("2026-10-20")
        form.get_by_role("button", name="Realise", exact=True).click()
        self.toast(accounts, "Added")
        realised = accounts.locator("section.related", has_text="Realised").locator("tbody tr").first
        expect(realised).to_contain_text("EBRC260001")
        expect(realised).to_contain_text("68.50")
        expect(accounts.get_by_label("Still owed", exact=True)).to_have_text("0.00")
        self.assertEqual(-self.ledger(self.gain), Decimal("68.50"))

        # Withdrawn: the money it applied goes with it, and the gain is reversed.
        realised.get_by_role("button", name="Remove the line").click()
        self.toast(accounts, "Removed")
        expect(accounts.get_by_label("Still owed", exact=True)).to_have_text("1,370.00")
        self.assertEqual(self.ledger(self.gain), Decimal("0"))

        rep = self.sign_in(self.person("Sales Rep"), f"/app/sales/exports/{self.export.pk}", page=self.new_page())
        expect(rep.get_by_label("Still owed", exact=True)).to_have_text("1,370.00")
        expect(rep.get_by_role("button", name="Record the shipping bill")).to_have_count(0)
        expect(rep.get_by_role("heading", name="Realised")).to_have_count(0)
        self.assertEqual(self.problems, [])

    def test_the_overdue_list_names_the_export_past_its_period(self):
        ShippingBill.objects.create(invoice=self.export, sb_number="1234567", sb_date=datetime.date(2026, 9, 14),
                                    port_code="INNSA1")
        accounts = self.sign_in(self.person("AR Manager"), "/app/sales/export-proceeds")
        row = accounts.locator("tbody tr", has_text=self.export.number)
        days_over = row.locator("td").nth(9)
        # Each choice is kept in the address, and one made before the last has been drawn is lost; so each step
        # waits for what only its own choice draws before the next is made.
        accounts.get_by_label("As on").fill("2027-06-15")
        expect(days_over).to_have_text("1")
        # The label wraps its select, so the select's name runs on into the option chosen ("Show Every export").
        show = accounts.get_by_role("combobox", name=re.compile(r"^Show"))
        show.select_option(label="Past the FEMA period")
        expect(show).to_have_value("overdue")
        expect(row).to_contain_text("1,370.00")
        expect(row).to_contain_text("14 Jun 2027")
        # On the day itself it is not yet overdue: the list says so in words, then holds no row for it.
        accounts.get_by_label("As on").fill("2027-06-14")
        expect(accounts.get_by_text("No export is owed on these terms.")).to_be_visible()
        expect(accounts.locator("tbody tr", has_text=self.export.number)).to_have_count(0)
        rep = self.sign_in(self.person("Sales Rep"), "/app/", page=self.new_page())
        expect(self.links(rep, "Export proceeds")).to_have_count(0)
        self.assertEqual(self.problems, [])

    def test_a_debit_notes_igst_stays_on_the_buyer_and_no_claim_is_offered(self):
        """
        Review B: a debit note of EUR 100.00 on the export, IGST 18.00: no shipping bill covers a note, so its IGST
        stays on the buyer (owed 118.00, 18.00 of it IGST) and the receivables desk, who may claim IGST back, is
        offered no claim the server would refuse.
        """
        note = Invoice.objects.get(pk=self.export.debit(Decimal("100"), "Price rise agreed after shipment").pk)
        accounts = self.sign_in(self.person("AR Manager"), f"/app/sales/exports/{note.pk}")
        expect(accounts.get_by_label("IGST still on the buyer", exact=True)).to_have_text("18.00")
        expect(accounts.get_by_label("Still owed", exact=True)).to_have_text("118.00")
        expect(accounts.get_by_role("button", name="Claim IGST back", exact=True)).to_have_count(0)
        self.assertEqual(self.ledger(self.refund), Decimal("295.92"))
        self.assertEqual(self.problems, [])

    def test_the_gst_officer_claims_the_refund_and_accounts_book_it(self):
        ShippingBill.objects.create(invoice=self.export, sb_number="1234567", sb_date=datetime.date(2026, 9, 14),
                                    port_code="INNSA1")
        officer = self.sign_in(self.person("GST Officer"), "/app/sales/igst-refunds/new")
        officer.get_by_label("Claim date").fill("2026-09-30")
        officer.get_by_role("button", name="Create", exact=True).click()
        officer.wait_for_url(re.compile(r"/sales/igst-refunds/\d+$"))
        claim = IgstRefundClaim.objects.get()
        officer.get_by_role("button", name="Add a shipping bill").click()
        form = officer.get_by_role("form", name="Add a shipping bill")
        form.get_by_role("combobox", name="Shipping bill").fill("1234567")
        officer.get_by_role("option", name=re.compile("1234567")).click()
        form.get_by_role("button", name="Add a shipping bill").click()
        self.toast(officer, "Added")
        expect(officer.get_by_label("IGST claimed", exact=True)).to_have_text("295.92")

        # Accounts read the draft and are offered no Lodge: the claim is the officer's to make.
        accounts = self.sign_in(self.person("AR Manager"), f"/app/sales/igst-refunds/{claim.pk}", page=self.new_page())
        expect(accounts.get_by_label("IGST claimed", exact=True)).to_have_text("295.92")
        expect(accounts.get_by_role("button", name="Lodge", exact=True)).to_have_count(0)

        # Lodge asks nothing: it posts on the click.
        officer.get_by_role("button", name="Lodge", exact=True).click()
        self.toast(officer, "lodged")
        claim.refresh_from_db()
        self.assertTrue(claim.number.startswith("IRC-"))
        expect(officer.get_by_role("heading", name=claim.number)).to_be_visible()

        accounts.reload()
        expect(accounts.get_by_role("heading", name=claim.number)).to_be_visible()
        accounts.get_by_role("button", name="Refund received").click()
        form = accounts.get_by_role("form", name="Refund received")
        form.get_by_label("On shipping bill").select_option(label="1234567 · INNSA1 · 295.92 to come")
        form.get_by_label("Amount").fill("295.92")
        form.get_by_label("Into").select_option(label="1010 · Bank")
        form.get_by_label("Received on").fill("2026-11-05")
        form.get_by_label("Scroll or bank reference").fill("SCROLL-11")
        form.get_by_role("button", name="Refund received").click()
        self.toast(accounts, "Added")
        expect(accounts.get_by_label("Still to come", exact=True)).to_have_text("0.00")
        self.assertEqual((self.ledger(self.refund), self.ledger(self.bank)), (Decimal("0.00"), Decimal("295.92")))

        with self.answering(accounts, ""):
            accounts.locator("section.related", has_text="Refunds received").get_by_role(
                "button", name="Reverse", exact=True).click()
            self.toast(accounts, "Refund reversed")
        expect(accounts.get_by_label("Still to come", exact=True)).to_have_text("295.92")
        self.assertEqual(self.ledger(self.refund), Decimal("295.92"))

        officer.reload()
        expect(officer.get_by_label("Still to come", exact=True)).to_have_text("295.92")
        officer.get_by_role("button", name="Void", exact=True).click()
        form = officer.get_by_role("form", name="Void")
        form.get_by_label("Why").fill("Wrong port on the claim")
        form.get_by_role("button", name="Void", exact=True).click()
        self.toast(officer, "Claim voided")
        claim.refresh_from_db()
        self.assertEqual(claim.status, "void")
        self.assertFalse(IgstRefundClaimLine.objects.exclude(claim__status="void").exists())

        rep = self.sign_in(self.person("Sales Rep"), "/app/", page=self.new_page())
        expect(self.links(rep, "IGST refund claims")).to_have_count(0)
        self.assertEqual(self.problems, [])

    def test_accounts_write_off_what_customs_reject_and_reverse_it(self):
        """
        Review C: 295.92 claimed, customs pay 200.00 and reject 95.92. The receivables desk writes the 95.92 off to
        the loss account from the claim: nothing left to come, the refund receivable at 0.00 and the loss at 95.92.
        Reversed, the 95.92 is to come again. The GST officer reads the claim and is offered no write-off.
        """
        from apps.sales.exports import receive

        bill = ShippingBill.objects.create(invoice=self.export, sb_number="1234567",
                                           sb_date=datetime.date(2026, 9, 14), port_code="INNSA1")
        claim = IgstRefundClaim.objects.create(claim_date=datetime.date(2026, 9, 30))
        line = IgstRefundClaimLine.objects.create(claim=claim, shipping_bill=bill)
        claim.lodge()
        receive(line, Decimal("200.00"), self.bank, on_date=datetime.date(2026, 11, 5))
        loss = Account.objects.create(code="5910", name="IGST refunds rejected", account_type=AccountType.EXPENSE)

        accounts = self.sign_in(self.person("AR Manager"), f"/app/sales/igst-refunds/{claim.pk}")
        expect(accounts.get_by_label("Still to come", exact=True)).to_have_text("95.92")
        accounts.get_by_role("button", name="Write off", exact=True).click()
        form = accounts.get_by_role("form", name="Write off")
        form.get_by_label("On shipping bill").select_option(label="1234567 · INNSA1 · 95.92 to come")
        form.get_by_label("Charged to").select_option(label="5910 · IGST refunds rejected")
        form.get_by_label("Written off on").fill("2026-11-06")
        form.get_by_label("Why customs did not refund it").fill("Customs rejected the rest")
        form.get_by_role("button", name="Write off", exact=True).click()
        self.toast(accounts, "Written off")
        expect(accounts.get_by_label("Still to come", exact=True)).to_have_text("0.00")
        expect(accounts.get_by_label("Written off", exact=True)).to_have_text("95.92")
        expect(accounts.locator("section.related tr", has_text="Written off: Customs rejected the rest")).to_have_count(1)
        self.assertEqual((self.ledger(self.refund), self.ledger(loss)), (Decimal("0.00"), Decimal("95.92")))
        expect(accounts.get_by_role("button", name="Write off", exact=True)).to_have_count(0)

        with self.answering(accounts, ""):
            accounts.locator("section.related tr", has_text="Written off: Customs rejected the rest").get_by_role(
                "button", name="Reverse", exact=True).click()
            self.toast(accounts, "Write-off reversed")
        expect(accounts.get_by_label("Still to come", exact=True)).to_have_text("95.92")
        self.assertEqual((self.ledger(self.refund), self.ledger(loss)), (Decimal("95.92"), Decimal("0.00")))

        officer = self.sign_in(self.person("GST Officer"), f"/app/sales/igst-refunds/{claim.pk}", page=self.new_page())
        expect(officer.get_by_label("Still to come", exact=True)).to_have_text("95.92")
        expect(officer.get_by_role("button", name="Write off", exact=True)).to_have_count(0)
        self.assertEqual(self.problems, [])
