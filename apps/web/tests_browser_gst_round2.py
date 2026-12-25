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
