"""
What the second round left on the GST and trading screens, each driven as the person who does it: a sale dated in a
filed month refused as the draft it is (gst1), a recorded filing headed and listed by its return's name (gst4), an
opening credit cleared on a saved ledger record taken as nil (gst6), a draft invoice deleted from its screen (gst8),
and a reverse-charge warning whose amounts read as every other figure on the screen (gst0).
"""

import datetime

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.accounting.gst import GstReturnFiled
from apps.accounting.models import Account, AccountType, Tax, TaxScope
from apps.core.models import PartyRole
from apps.gst.models import GstLedgers
from apps.gst.tests import D, gstin
from apps.gst.tests_itc import LedgerTestCase
from apps.gst.tests_reversals import CreditLedgerTestCase
from apps.sales.models import Invoice

from .tests_browser import BrowserMixin


class InvoicesInTheBrowserTests(BrowserMixin, LedgerTestCase, StaticLiveServerTestCase):
    def buyer(self):
        return self.party("BUY", gstin=gstin("27AAACB1234K1Z"), gst_registration="regular")

    def draft(self, customer, day):
        invoice = Invoice.objects.create(customer=customer, invoice_date=day, receivable_account=self.ar,
                                         currency=self.inr)
        line = invoice.lines.create(item=self.sack, quantity=D("1"), unit_price=D("1000"),
                                    revenue_account=self.revenue)
        line.taxes.set(self.pair)
        return invoice

    def test_a_draft_invoice_is_deleted_and_a_posted_one_offers_no_delete(self):
        # gst8: the bill screen offered Delete draft, the invoice screen nothing, though Invoice.delete allows a draft.
        buyer = self.buyer()
        draft = self.draft(buyer, datetime.date(2026, 11, 5))
        posted = self.sell(buyer, "2000", day=datetime.date(2026, 11, 6))
        page = self.sign_in(self.person("AR Manager"), f"/app/sales/invoices/{posted.pk}")
        expect(page.locator("main")).to_contain_text(posted.number)  # the posted invoice is drawn: then ask what is absent
        expect(page.get_by_role("button", name="Delete draft")).to_have_count(0)
        page.goto(f"{self.live_server_url}/app/sales/invoices/{draft.pk}")
        with self.answering(page, "") as asked:
            page.get_by_role("button", name="Delete draft").click()
            self.toast(page, "Draft deleted")
        self.assertIn("Delete this draft invoice? It was never posted", asked[0])
        page.wait_for_url(f"{self.live_server_url}/app/sales/invoices")
        self.assertFalse(Invoice.objects.filter(pk=draft.pk).exists())
        self.assertTrue(Invoice.objects.filter(pk=posted.pk).exists())
        self.assertEqual(self.problems, [])

    def test_a_sale_dated_in_a_filed_month_is_refused_as_the_draft_it_is(self):
        # gst1: the refusal named INV-2026-00001, a number the draft never got.
        GstReturnFiled.objects.create(return_name="gstr1", period="2026-09", filed_on=datetime.date(2026, 10, 11))
        draft = self.draft(self.buyer(), datetime.date(2026, 9, 25))
        page = self.sign_in(self.person("AR Manager"), f"/app/sales/invoices/{draft.pk}")
        page.get_by_role("button", name="Post", exact=True).click()
        self.toast(page, f"INV-draft-{draft.pk} BUY")
        expect(page.locator("body")).not_to_contain_text("INV-2026")
        self.assertEqual(Invoice.objects.get(pk=draft.pk).number, "")
        refused = [problem for problem in self.problems if "status of 400" in problem]
        self.assertEqual(len(refused), 1, self.problems)  # the refusal's own 400, logged once by the browser
        self.assertEqual([problem for problem in self.problems if problem not in refused], [])


class GstSettingsInTheBrowserTests(BrowserMixin, CreditLedgerTestCase, StaticLiveServerTestCase):
    def test_a_filing_is_headed_and_listed_by_its_returns_name(self):
        # gst4: the heading read 'GSTR3B 2026-10' and the list's Return column 'gstr3b'.
        filing = GstReturnFiled.objects.create(return_name="gstr3b", period="2026-10",
                                               filed_on=datetime.date(2026, 11, 20), arn="AA2711260000001")
        page = self.sign_in(self.person("GST Officer"), "/app/settings/gst-returns-filed")
        row = page.locator("tbody tr", has_text="2026-10")
        expect(row).to_contain_text("GSTR-3B")
        expect(row).not_to_contain_text("gstr3b")
        page.goto(f"{self.live_server_url}/app/settings/gst-returns-filed/{filing.pk}")
        expect(page.get_by_role("heading", name="GSTR-3B 2026-10")).to_be_visible()
        expect(page.locator("main")).not_to_contain_text("GSTR3B")
        self.assertEqual(self.problems, [])

    def test_an_opening_credit_cleared_on_a_saved_record_is_nil(self):
        # gst6: clearing 'Opening cess credit' on a saved record was refused, 'This cannot be left empty.'
        GstLedgers.objects.filter(pk=self.ledgers.pk).update(opening_cess=D("250.00"))
        page = self.sign_in(self.person("Controller"), f"/app/accounts/gst-ledger-accounts/{self.ledgers.pk}")
        box = page.get_by_label("Opening cess credit")
        expect(box).to_have_value("250.00")
        box.fill("")
        page.get_by_role("button", name="Save").click()
        self.toast(page, "Saved")
        self.assertEqual(GstLedgers.objects.get(pk=self.ledgers.pk).opening_cess, D("0"))
        expect(page.locator("main")).not_to_contain_text("cannot be left empty")
        self.assertEqual(self.problems, [])


class BelowNilInTheBrowserTests(BrowserMixin, CreditLedgerTestCase, StaticLiveServerTestCase):
    def test_6_1_carries_what_3_1_is_below_nil_and_the_question_is_said(self):
        # 6.1 showed tax payable of -9,000.00 beside a set-off that cleared nil and carried it. Figures from
        # /home/user/work/calc_w1g-gst/below_nil_61.py (November: the 1,00,000 intra-state sale comes back in full).
        from apps.gst.setoff import GstSetOff
        from apps.gst.tests_reversals import on

        customer = self.party("CINTRA", gstin=gstin("27AABCC1234F1Z"), gst_registration="regular")
        with on(datetime.date(2026, 10, 5)):
            invoice = self.sell(customer, "100000", day=datetime.date(2026, 10, 5))
        with on(datetime.date(2026, 11, 20)):
            GstSetOff.make("2026-10", datetime.date(2026, 11, 20), bank_account=self.bank, cpin="26112000012345")
            self.file("2026-10")
        with on(datetime.date(2026, 11, 10)):
            invoice.create_credit_note(on_date=datetime.date(2026, 11, 10))
        page = self.sign_in(self.person("GST Officer"), "/app/accounts/gst?period=2026-11")
        six = page.get_by_role("table", name="6.1 Payment of tax")
        carried = six.locator("tr", has_text="Output below nil, carried to the months after")
        expect(carried).to_contain_text("-9,000.00")
        expect(six.locator("tr", has_text="Tax payable")).not_to_contain_text("-9,000.00")
        expect(page.locator(".note.warn")).to_contain_text(
            "Below nil: 3.1(a) taxable value -1,00,000.00, CGST -9,000.00, SGST -9,000.00.")
        expect(page.locator(".note.warn")).to_contain_text("is for the tax adviser to say before this return is filed")
        self.assertEqual(self.problems, [])


class ReverseChargeWarningInTheBrowserTests(BrowserMixin, LedgerTestCase, StaticLiveServerTestCase):
    def test_the_warning_writes_its_amounts_as_the_screen_does(self):
        # gst0: 'Reverse charge IGST: 18000.00 owed for the period, 0 paid in cash' beside a held warning in lakhs.
        # Figures from /home/user/work/calc_w1g-gst/gst0_rcm_warning.py: 5% of 3,60,000.
        from apps.purchasing.models import Bill, BillLine

        rcm = Account.objects.create(code="2290", name="GST payable on reverse charge",
                                     account_type=AccountType.LIABILITY)
        itc = Account.objects.create(code="1390", name="GST input on reverse charge", account_type=AccountType.ASSET)
        waiting = Account.objects.create(code="1391", name="Reverse-charge credit waiting",
                                         account_type=AccountType.ASSET)
        gta = Tax.objects.create(code="IGST5RC", name="IGST 5% reverse charge", rate=D("5"), gst_head="igst",
                                 scope=TaxScope.PURCHASE, paid_account=itc, reverse_charge=True,
                                 reverse_charge_account=rcm, reverse_charge_waiting_account=waiting)
        trucker = self.party("TRUCKER", role=PartyRole.VENDOR, gst_state="27", gst_registration="unregistered")
        bill = Bill.objects.create(vendor=trucker, bill_date=datetime.date(2026, 9, 15), payable_account=self.ap,
                                   reference="LR/1")
        line = BillLine.objects.create(bill=bill, charge=self.freight, quantity=D("1"), unit_price=D("360000"),
                                       expense_account=self.expense)
        line.taxes.set([gta])
        bill.post()
        page = self.sign_in(self.person("GST Officer"), "/app/accounts/gst?period=2026-09")
        warning = page.locator(".note.warn")
        expect(warning).to_contain_text("Reverse charge IGST: 18,000.00 owed for the period, 0.00 paid in cash")
        expect(warning).not_to_contain_text("18000.00")
        self.assertEqual(self.problems, [])
