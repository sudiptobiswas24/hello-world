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
