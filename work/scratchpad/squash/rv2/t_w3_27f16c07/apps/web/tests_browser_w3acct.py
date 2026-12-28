"""
Vendor bank files and balance confirmations in the browser, as the people who do them (the figures by hand are in
apps/accounting/tests_vendor_bank_file.py and tests_balance_confirmations.py, from calc_w3-acct):

- the AP Manager writes Kosi's 2,36,000.00 and Ganga's 59,000.00 into a NEFT file of 2,95,000.00, reads the CSV,
  marks it sent on 7 Oct (both payments post), and returns Kosi's transfer on 9 Oct with 250.00 charged: its payment
  voided, its bill owed again. A file not sent is deleted, its payment a draft again. A purchasing clerk is offered
  none of it.
- the bookkeeper runs vendor confirmations as at 30 Sep: Kosi's letter tells 1,11,100.00; Kosi replies 1,34,700.00
  after a bill of 27 Sep was posted late, and the difference is 23,600.00 against the letter, not the books; their
  item is cleared, un-cleared, and the reply withdrawn. A sales rep is offered none of it.
"""

import re
from decimal import Decimal
from unittest import mock

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core import mail
from django.test import Client
from django.utils import timezone

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.accounting.bank_file import VendorTransfer, VendorTransferFile
from apps.accounting.confirmations import BalanceConfirmation, ReplyItem, ReplyStatus
from apps.accounting.models import Payment
from apps.accounting.tests_balance_confirmations import D, ConfirmationTestCase
from apps.accounting.tests_vendor_bank_file import OCT7, OCT9, VendorBankFileTestCase
from apps.purchasing.models import Bill

from .tests_browser import BrowserMixin


def panel(page, title):
    return page.locator("section.related").filter(has=page.get_by_role("heading", name=title, exact=True))


class ThePlantsDay:
    """
    Today at the plant, for the server's threads as for the test: moved on as the story goes (self.today). Set after
    the fixture is built, which receives its stock on the real day.
    """

    def setUp(self):
        super().setUp()
        real = timezone.localdate
        patcher = mock.patch("django.utils.timezone.localdate",
                             side_effect=lambda value=None, timezone=None: (
                                 self.today if value is None else real(value, timezone)))
        patcher.start()
        self.addCleanup(patcher.stop)


class VendorFilesInTheBrowserTests(BrowserMixin, ThePlantsDay, VendorBankFileTestCase, StaticLiveServerTestCase):
    today = OCT7

    def test_the_ap_manager_writes_sends_and_returns_a_transfer(self):
        kosi, ganga = self.draft(self.kosi, "236000"), self.draft(self.ganga, "59000")
        page = self.sign_in(self.person("AP Manager"), "/app/accounts/vendor-files/new")
        page.get_by_role("combobox", name="Paid from").fill("1010")
        page.get_by_role("option", name=re.compile("1010")).click()
        page.get_by_label("Value date").fill("2026-10-07")
        page.get_by_role("checkbox", name=re.compile("V-KOSI")).check()
        page.get_by_role("checkbox", name=re.compile("V-GANGA")).check()
        page.get_by_role("button", name="Create", exact=True).click()
        page.wait_for_url(re.compile(r"/accounts/vendor-files/\d+$"))
        made = VendorTransferFile.objects.get()
        expect(page.get_by_role("heading", name=f"Bank file {made.number}")).to_be_visible()
        expect(page.get_by_label("Total", exact=True)).to_have_text("2,95,000.00")
        rows = panel(page, "Transfers").locator("tbody tr")
        expect(rows).to_have_count(2)
        expect(rows.filter(has_text="V-KOSI")).to_contain_text("50100012345678")
        expect(rows.filter(has_text="V-KOSI")).to_contain_text("2,36,000.00")
        # The file the bank is given, as the screen links it.
        link = page.get_by_role("link", name="CSV for the bank")
        csv = page.request.get(f"{self.live_server_url}{link.get_attribute('href')}")
        self.assertIn("Kosi Polymers,50100012345678,HDFC0000123,236000.00", csv.text())
        self.assertIn("Total,,,,,,295000.00,,2 transfers", csv.text())

        page.get_by_role("button", name="Mark sent", exact=True).click()
        expect(page.locator("h1 + .pill")).to_have_text("Sent")
        expect(page.get_by_role("button", name="Mark sent", exact=True)).to_have_count(0)
        self.assertEqual([Payment.objects.get(pk=p.pk).posted for p in (kosi, ganga)], [True, True])
        self.assertEqual(self.balance(self.bank), Decimal("-295000.00"))
        # Applied to its bill by whoever pays, after it posted.
        from apps.purchasing.models import BillPayment

        BillPayment.objects.create(bill=self.kosi_bill, payment=Payment.objects.get(pk=kosi.pk),
                                   amount=Decimal("236000"), date=OCT7)

        self.today = OCT9
        page.reload()
        expect(page.get_by_role("heading", name=f"Bank file {made.number}")).to_be_visible()
        page.get_by_role("button", name="Return a transfer", exact=True).click()
        form = page.get_by_role("form", name="Return a transfer")
        form.get_by_label("Transfer", exact=True).select_option(str(made.rows.get(payment=kosi).pk))
        form.get_by_label("Returned on").fill("2026-10-09")
        form.get_by_label("Bank charges").fill("250")
        form.get_by_role("combobox", name="Charges to").fill("5600")
        page.get_by_role("option", name=re.compile("5600")).click()
        form.get_by_label("Reason the bank gave").fill("Account closed")
        form.get_by_role("button", name="Return a transfer").click()
        returned = panel(page, "Transfers").locator("tbody tr", has_text="V-KOSI")
        expect(returned).to_contain_text("Returned 09 Oct 2026")
        expect(page.get_by_label("Sent back", exact=True)).to_have_text("2,36,000.00")
        kosi = Payment.objects.get(pk=kosi.pk)
        self.assertEqual((kosi.is_voided(), kosi.bounced_on, kosi.bounce_charges), (True, OCT9, Decimal("250.00")))
        self.assertEqual(self.balance(self.bank), Decimal("-59250.00"))
        self.assertEqual(Bill.objects.get(pk=self.kosi_bill.pk).amount_due(), Decimal("236000.00"))
        self.assertEqual(self.problems, [])

    def test_a_file_not_sent_is_deleted_and_its_payment_is_a_draft_again(self):
        payment = self.draft(self.kosi, "236000")
        made = self.write([payment])
        page = self.sign_in(self.person("AP Manager"), f"/app/accounts/vendor-files/{made.pk}")
        expect(page.get_by_role("heading", name=f"Bank file {made.number}")).to_be_visible()
        with self.answering(page, "") as asked:
            page.get_by_role("button", name="Delete", exact=True).click()
            page.wait_for_url(re.compile(r"/accounts/vendor-files$"))
        self.assertEqual(asked, ["Delete this for good?"])
        self.assertFalse(VendorTransfer.objects.exists())
        payment = Payment.objects.get(pk=payment.pk)
        self.assertEqual((payment.posted, payment.is_voided()), (False, False))
        self.assertEqual(self.problems, [])

    def test_a_purchasing_clerk_is_offered_none_of_it(self):
        clerk = self.person("Purchasing Clerk")
        page = self.sign_in(clerk, "/app/")
        expect(page.get_by_role("link", name="Bills").first).to_be_visible()
        expect(self.links(page, "Vendor bank files")).to_have_count(0)
        client = Client()
        client.force_login(clerk)
        self.assertEqual(client.get("/api/accounting/vendor-transfer-files/").status_code, 403)
        self.assertEqual(self.problems, [])


class ConfirmationsInTheBrowserTests(BrowserMixin, ThePlantsDay, ConfirmationTestCase, StaticLiveServerTestCase):
    today = D(2026, 10, 12)

    def test_the_bookkeeper_writes_records_a_reply_that_differs_and_clears_it(self):
        page = self.sign_in(self.person("Bookkeeper"), "/app/accounts/balance-confirmations/new")
        page.get_by_label("As at").fill("2026-09-30")
        page.get_by_label("Of", exact=True).select_option("payable")
        page.get_by_role("button", name="Create", exact=True).click()
        page.wait_for_url(re.compile(r"/accounts/balance-confirmations/\d+$"))
        page.get_by_role("button", name="Write to every party with a balance", exact=True).click()
        letters = panel(page, "Letters").locator("tbody tr")
        expect(letters).to_have_count(2)
        expect(letters.filter(has_text="V-KOSI")).to_contain_text("1,11,100.00")
        expect(letters.filter(has_text="V-GANGA")).to_contain_text("35,400.00")

        letters.filter(has_text="V-KOSI").get_by_role("link").click()
        page.wait_for_url(re.compile(r"/accounts/confirmation-letters/\d+$"))
        letter = BalanceConfirmation.objects.get(party=self.kosi)
        expect(page.get_by_role("heading", name=f"Letter {letter.number} · Kosi Polymers")).to_be_visible()
        expect(page.get_by_label("Balance as told", exact=True)).to_have_text("1,11,100.00")
        told = panel(page, "As the letter told it").locator("tbody tr")
        expect(told).to_have_count(3)
        expect(told.filter(has_text="KP/61")).to_contain_text("68,000.00")
        expect(told.filter(has_text="Paid on account")).to_contain_text("-10,000.00")
        pdf = page.request.get(f"{self.live_server_url}/api/accounting/balance-confirmations/{letter.pk}/pdf/")
        self.assertTrue(pdf.body().startswith(b"%PDF-"))

        page.get_by_role("button", name="Email", exact=True).click()
        page.get_by_role("form", name="Email").get_by_role("button", name="Email").click()
        expect(page.get_by_label("Emailed to", exact=True)).to_have_text("accounts@kosi.example")
        self.assertEqual(mail.outbox[-1].to, ["accounts@kosi.example"])

        # Kosi's bill of 27 Sep, posted after the letter went: the books for the day move, the letter does not.
        self.bill(self.kosi, D(2026, 9, 27), "KP/77", "23600")
        page.reload()
        expect(page.get_by_role("heading", name=f"Letter {letter.number} · Kosi Polymers")).to_be_visible()
        page.get_by_role("button", name="Record reply", exact=True).click()
        form = page.get_by_role("form", name="Record reply")
        form.get_by_label("Replied on").fill("2026-10-10")
        form.get_by_label("Their balance").fill("134700")
        form.get_by_role("button", name="Record reply").click()
        expect(page.locator("h1 + .pill")).to_have_text("Differs")
        expect(page.get_by_label("Difference", exact=True)).to_have_text("23,600.00")
        expect(page.get_by_label("The books for the day now", exact=True)).to_have_text("1,34,700.00")
        expect(page.locator("main")).to_contain_text("The reply is weighed against 1,11,100.00")

        theirs = panel(page, "Their items")
        theirs.get_by_role("button", name="Add their item").click()
        adder = page.get_by_role("form", name="Add their item")
        adder.get_by_label("Their ref.").fill("KP/77")
        adder.get_by_label("Dated").fill("2026-09-27")
        adder.get_by_label("Amount").fill("23600")
        adder.get_by_role("button", name="Add their item").click()
        expect(theirs.locator("tbody tr", has_text="KP/77")).to_contain_text("23,600.00")
        expect(page.get_by_label("Not explained by their items", exact=True)).to_have_text("0.00")

        page.goto(f"{self.live_server_url}/app/accounts/confirmation-differences")
        expect(page.locator("tbody tr", has_text="KP/77")).to_contain_text("23,600.00")

        page.goto(f"{self.live_server_url}/app/accounts/confirmation-letters/{letter.pk}")
        expect(page.get_by_role("heading", name=f"Letter {letter.number} · Kosi Polymers")).to_be_visible()
        page.get_by_role("button", name="Clear an item", exact=True).click()
        form = page.get_by_role("form", name="Clear an item")
        form.get_by_label("Item", exact=True).select_option(str(ReplyItem.objects.get(reference="KP/77").pk))
        # The box starts at the browser's today; the plant's day here is held at 12 Oct.
        form.get_by_label("Cleared on").fill("2026-10-12")
        form.get_by_label("What was done").fill("Posted as their bill of 27 Sep")
        form.get_by_role("button", name="Clear an item").click()
        expect(page.locator(".toast, [role=status]").first).to_contain_text("Cleared")
        expect(theirs.locator("tbody tr", has_text="KP/77")).to_contain_text("Posted as their bill")
        self.assertEqual(ReplyItem.objects.get().cleared_on, D(2026, 10, 12))
        self.assertEqual(BalanceConfirmation.objects.get(pk=letter.pk).balance, Decimal("111100.00"))

        # The reverse of each: un-cleared, then the reply withdrawn; the letter awaits a reply again.
        theirs.locator("tbody tr", has_text="KP/77").get_by_role("button", name="Un-clear").click()
        expect(theirs.locator("tbody tr", has_text="KP/77")).not_to_contain_text("Posted as their bill")
        page.get_by_role("button", name="Withdraw reply", exact=True).click()
        expect(page.locator("h1 + .pill")).to_have_text("Awaiting reply")
        expect(theirs.locator("tbody tr", has_text="KP/77")).to_have_count(0)
        letter = BalanceConfirmation.objects.get(pk=letter.pk)
        self.assertEqual((letter.status, ReplyItem.objects.count()), (ReplyStatus.AWAITING, 0))
        self.assertEqual(self.problems, [])

    def test_a_sales_rep_is_offered_none_of_it(self):
        rep = self.person("Sales Rep")
        page = self.sign_in(rep, "/app/")
        expect(page.get_by_role("link", name="Customers")).to_be_visible()
        for name in ("Balance confirmations", "Confirmation letters", "Differences to clear"):
            expect(self.links(page, name)).to_have_count(0)
        client = Client()
        client.force_login(rep)
        self.assertEqual([client.get(url).status_code for url in (
            "/api/accounting/balance-confirmation-runs/", "/api/accounting/balance-confirmations/")], [403, 403])
        self.assertEqual(self.problems, [])
