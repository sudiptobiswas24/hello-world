"""
What driving the GST screens found (drive gst0 to gst8), each driven again as the person who does it:
a bill dated in a filed month posted late from its screen, a draft deleted, a later bill's line found by the
blocked-credit picker, every table 4 row of GSTR-3B and the credit held, a month whose 4(C) is below nil set off,
and the set-off's challan in the cash ledger and in 6.1. Since review: a month whose output tax is below nil under
a head worked, its excess carried.
"""

import datetime

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.utils import timezone

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.gst.reversals import review
from apps.gst.setoff import GstSetOff
from apps.gst.tests import D
from apps.gst.tests_itc import LedgerTestCase
from apps.gst.tests_reversals import CreditLedgerTestCase, on

from .tests_browser import BrowserMixin


class BillsInTheBrowserTests(BrowserMixin, LedgerTestCase, StaticLiveServerTestCase):
    def draft(self, day, price, reference):
        from apps.purchasing.models import Bill, BillLine

        bill = Bill.objects.create(vendor=self.vendor, bill_date=day, payable_account=self.ap, reference=reference)
        line = BillLine.objects.create(bill=bill, item=self.sack, quantity=D("1"), unit_price=D(price),
                                       expense_account=self.expense)
        line.taxes.set(self.pair)
        return bill

    def test_a_bill_dated_in_a_filed_month_is_posted_late_from_its_screen(self):
        # Drive gst1: Post sent {} and the refusal named a late post no screen could send.
        from apps.purchasing.models import Bill

        bill = self.draft(datetime.date(2026, 10, 28), "5760", "SPAR/2610/031")
        self.file("2026-10")
        now = f"{timezone.localdate():%Y-%m}"
        page = self.sign_in(self.person("AP Manager"), f"/app/purchasing/bills/{bill.pk}")
        expect(page.locator("main")).to_contain_text(f"Its month's GSTR-3B is filed: posted late, it is reported in {now}.")
        with self.answering(page, "") as asked:
            page.get_by_role("button", name=f"Post late, into {now}").click()
            self.toast(page, f"posted, reported in {now}")
        self.assertIn(f"reported, and its credit claimed, in GSTR-3B {now}", asked[0])
        self.assertEqual(Bill.objects.get(pk=bill.pk).reported_in, now)
        expect(page.locator("main")).to_contain_text(f"Posted late: reported in GSTR-3B {now}.")
        self.assertEqual(self.problems, [])

    def test_a_draft_made_by_mistake_is_deleted_and_a_posted_bill_offers_no_delete(self):
        # Drive gst8: the bill screen had no Delete, so a draft stayed in the list holding its supplier's number.
        from apps.purchasing.models import Bill

        bill = self.draft(datetime.date(2026, 11, 5), "1000", "MISTAKE/1")
        posted = self.bill_on(self.vendor, "2000", datetime.date(2026, 11, 6))
        page = self.sign_in(self.person("Purchasing Clerk"), f"/app/purchasing/bills/{posted.pk}")
        expect(page.locator("main")).to_contain_text(posted.number)  # the posted bill is drawn: then ask what is absent
        expect(page.get_by_role("button", name="Delete draft")).to_have_count(0)
        page.goto(f"{self.live_server_url}/app/purchasing/bills/{bill.pk}")
        with self.answering(page, "") as asked:
            page.get_by_role("button", name="Delete draft").click()
            self.toast(page, "Draft deleted")
        self.assertIn("It was never posted", asked[0])
        page.wait_for_url(f"{self.live_server_url}/app/purchasing/bills")
        self.assertFalse(Bill.objects.filter(pk=bill.pk).exists())
        self.assertEqual(self.problems, [])

    def test_the_blocked_credit_picker_finds_a_later_bill_s_line_by_its_number(self):
        # Drive gst2: whatever was typed, the picker listed the same first eight lines.
        bills = [self.bill_on(self.vendor, str(1000 + n), datetime.date(2026, 11, 1 + n)) for n in range(10)]
        page = self.sign_in(self.person("GST Officer"), "/app/accounts/blocked-credits/new")
        page.get_by_label("Bill line").fill(bills[-1].number)
        options = page.get_by_role("listbox").get_by_role("option")  # the clause <select> has options too
        expect(options).to_have_count(1)
        expect(options.first).to_contain_text(f"{bills[-1].number} · {self.vendor.name}")
        self.assertEqual(self.problems, [])


class Gstr3bInTheBrowserTests(BrowserMixin, CreditLedgerTestCase, StaticLiveServerTestCase):
    def test_every_table_4_row_and_the_credit_held_are_on_the_screen(self):
        # Drive gst0: 4(A)(1), 4(B), 4(C), 4(D) and the held list were missing, and the warning cited "itc_held".
        held = self.bill_on(self.vendor, "10000", datetime.date(2026, 9, 10))  # in no GSTR-2B: held
        page = self.sign_in(self.person("GST Officer"), "/app/accounts/gst?period=2026-09")
        four = page.get_by_role("table", name="GSTR-3B table 4, eligible ITC")
        for row in ("4(A)(1) Import of goods", "4(A)(5) All other ITC", "4(B)(1) Reversed", "4(B)(2) Reversed",
                    "4(C) Net ITC available", "4(D)(1) Reclaimed", "4(D)(2) Ineligible"):
            expect(four).to_contain_text(row)
        expect(four.locator("tr", has_text="4(A)(2)")).to_contain_text("Not compiled here: import of services")
        listed = page.get_by_role("table", name="Credit held, not claimed this month")
        expect(listed).to_contain_text(held.number)
        expect(listed).to_contain_text("Not in any GSTR-2B to 2026-09.")
        expect(listed).to_contain_text("900.00")
        warning = page.locator(".note.warn")
        expect(warning).to_contain_text("carry 1,800.00 of input credit not claimed this month")
        expect(warning).not_to_contain_text("itc_held")
        self.assertEqual(self.problems, [])

    def test_a_month_whose_4c_is_below_nil_is_set_off_and_its_challan_is_in_the_cash_ledger(self):
        # Drive gst3 and gst5: the working refused for good; the cash ledger and 6.1 read reverse-charge challans only.
        self.claimed_bill()  # May's credit, 900 + 900, claimed in May's filed return
        with on(datetime.date(2026, 11, 15)):
            review()  # Rule 37: taken back in November, nothing claimed there
        payer = self.person("AP Manager")
        page = self.sign_in(payer, "/app/accounts/gst-set-off-working?month=2026-11-01&date=2026-12-20")
        expect(page.locator("main")).to_contain_text("4(C) below nil, payable")
        cgst = page.locator("tbody tr", has_text="CGST").first
        expect(cgst).to_contain_text("-900.00")
        expect(cgst).to_contain_text("900.00")
        expect(page.locator("main")).not_to_contain_text("Refused")
        with on(datetime.date(2026, 12, 20)):
            GstSetOff.make("2026-11", datetime.date(2026, 12, 20), bank_account=self.bank, cpin="26122000012345")
        officer = self.person("GST Officer")
        page = self.sign_in(officer, "/app/accounts/gst-cash-ledger", page=self.new_page())
        expect(page.locator("tbody tr", has_text="CGST").first).to_contain_text("900.00")
        page.goto(f"{self.live_server_url}/app/accounts/gst?period=2026-11")
        paid = page.get_by_role("table", name="6.1 Paid by the set-off")
        expect(paid).to_contain_text("challan CPIN 26122000012345")
        expect(paid.locator("tr", has_text="Tax paid in cash")).to_contain_text("900.00")
        six = page.get_by_role("table", name="6.1 Payment of tax")
        expect(six.locator("tr", has_text="4(C) below nil")).to_contain_text("900.00")
        self.assertEqual(self.problems, [])

    def test_a_month_whose_output_tax_is_below_nil_is_worked_and_carries_the_excess(self):
        # Review of gst4: the working refused such a month for good ("take it to the tax adviser"), so it could
        # be neither set off nor, after gst4, recorded filed, nor could any month after it.
        customer = self.party("CINTRA", gstin=self.cintra_gstin(), gst_registration="regular")
        with on(datetime.date(2026, 10, 5)):
            invoice = self.sell(customer, "100000", day=datetime.date(2026, 10, 5))
        with on(datetime.date(2026, 11, 20)):
            GstSetOff.make("2026-10", datetime.date(2026, 11, 20), bank_account=self.bank, cpin="26112000012345")
            self.file("2026-10")
        with on(datetime.date(2026, 11, 10)):
            invoice.create_credit_note(on_date=datetime.date(2026, 11, 10))  # the goods come back, in full
        page = self.sign_in(self.person("AP Manager"), "/app/accounts/gst-set-off-working?month=2026-11-01&date=2026-12-20")
        expect(page.locator("main")).to_contain_text("Output below nil, carried")
        cgst = page.locator("tbody tr", has_text="CGST").first
        expect(cgst).to_contain_text("-9,000.00")
        expect(page.locator("main")).not_to_contain_text("tax adviser")
        self.assertEqual(self.problems, [])

    @staticmethod
    def cintra_gstin():
        from apps.gst.tests import gstin

        return gstin("27AABCC1234F1Z")

