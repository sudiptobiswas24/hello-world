"""
O848 in the browser: the GST Officer opens the input credit ledger, sees the credit on a free sample's goods due to
be taken back under s.17(5)(h) (72.00 a head on 800.00 of widgets, calc_w3-gst/part3_o848.py), books the review, and
finds the reversal on the delivery and the customer in the credit reversals. Forty widgets come back: the review
gives 14.40 a head back. A Sales Rep is offered neither screen.
"""

from decimal import Decimal

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.gst.reversals import CreditReversal
from apps.gst.tests_samples_credit import FreeSampleCreditTestCase

from .tests_browser import BrowserMixin


class FreeSampleCreditInTheBrowserTests(BrowserMixin, FreeSampleCreditTestCase, StaticLiveServerTestCase):
    def test_the_officer_takes_a_free_samples_credit_back_and_gives_back_what_came_back(self):
        delivery = self.shipped_free()
        page = self.sign_in(self.login_for("GST Officer"), "/app/accounts/itc-ledger")
        review = page.locator(".panel", has_text="Credit review")
        row = review.get_by_role("row").filter(has_text=delivery.number)
        expect(row).to_contain_text("17(5)(h) free sample")
        expect(row).to_contain_text("72.00")
        review.get_by_role("button", name="Book the review").click()
        self.toast(page, "Booked 1 reversal(s) and reclaim(s)")
        expect(review).to_contain_text("Nothing to take back or give back today.")
        taken = CreditReversal.objects.get()
        self.assertEqual((taken.delivery, taken.kind, taken.cgst, taken.sgst),
                         (delivery, "s17_5h", Decimal("72.00"), Decimal("72.00")))

        page.goto(f"{self.live_server_url}/app/accounts/credit-reversals")
        listed = page.get_by_role("row").filter(has_text=delivery.number)
        expect(listed).to_contain_text("Acme")
        expect(listed).to_contain_text("Section 17(5)(h): credit on goods given as free samples taken back")
        expect(listed).to_contain_text("72.00")

        # The reverse: forty come back, and the review gives their share back.
        delivery.create_return(quantities={delivery.lines.get(): Decimal("40")})
        page.goto(f"{self.live_server_url}/app/accounts/itc-ledger")
        back = page.locator(".panel", has_text="Credit review").get_by_role("row").filter(has_text=delivery.number)
        expect(back).to_contain_text("17(5)(h) sample came back")
        expect(back).to_contain_text("14.40")
        page.get_by_role("button", name="Book the review").click()
        self.toast(page, "Booked 1 reversal(s) and reclaim(s)")
        expect(page.locator(".panel", has_text="Credit review")).to_contain_text("Nothing to take back or give back")
        self.assertEqual(CreditReversal.objects.get(kind="s17_5h_reclaim").cgst, Decimal("14.40"))
        self.assertEqual(self.problems, [])

    def test_a_sales_rep_is_offered_neither_screen(self):
        # The GST Officer is offered both (shown or folded into a closed menu), so the count below asks a real link.
        officer = self.sign_in(self.login_for("GST Officer"), "/app/")
        expect(self.links(officer, "Input credit ledger")).to_have_count(1)
        expect(self.links(officer, "Credit reversals")).to_have_count(1)
        page = self.sign_in(self.login_for("Sales Rep"), "/app/", page=self.new_page())
        expect(page.get_by_role("navigation").first).to_be_visible()
        expect(self.links(page, "Input credit ledger")).to_have_count(0)
        expect(self.links(page, "Credit reversals")).to_have_count(0)
