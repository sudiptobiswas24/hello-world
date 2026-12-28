"""
Form 26AS in the browser (calc_w3-gst/part3_26as_v2.py): the AR Manager names Ultra Cement's TAN in the register; the
Controller keeps the year's 26AS, which matches Ultra's two credited lines (2,500.00 of 6,500.00 credited, 7,000.00
in the books and not in it), matches Godavari's line 13 by hand (6,500.00 matched, 3,000.00 left), and undoes that
match saying why (back to 2,500.00, the reason listed). The AR Manager reads the same figures and is offered neither
keeping, matching nor undoing.
"""

import re
from decimal import Decimal

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.gst.form26as import DeductorTan, Form26ASMatch
from apps.gst.tests_form26as import Form26asTestCase, first_file

from .tests_browser import BrowserMixin

SCREEN = "/app/accounts/form-26as?year=2026-27"


class Form26asInTheBrowserTests(BrowserMixin, Form26asTestCase, StaticLiveServerTestCase):
    def tile(self, page, name):
        return page.locator(f"[data-total={name}]")

    def section(self, page, heading):
        return page.locator("section.statement-section").filter(has=page.get_by_role("heading", name=heading, exact=True))

    def test_kept_matched_by_hand_and_undone_by_the_controller(self):
        # The AR Manager keeps the TAN register.
        ar = self.sign_in(self.login_for("AR Manager"), "/app/accounts/deductor-tans/new")
        ar.get_by_label("TAN").fill("MUMU12345E")
        ar.get_by_role("combobox", name="Customer").fill("Ultra")
        ar.get_by_role("option", name=re.compile("Ultra Cement")).click()
        ar.get_by_label("Deductor as Form 26AS names it").fill("ULTRA CEMENT LIMITED")
        ar.get_by_role("button", name="Create", exact=True).click()
        ar.wait_for_url(re.compile(r"/accounts/deductor-tans/\d+$"))
        self.assertEqual(DeductorTan.objects.get().customer, self.ultra)

        page = self.sign_in(self.login_for("Controller"), SCREEN, page=self.new_page())
        expect(page.locator("main")).to_contain_text("No Form 26AS of 2026-27 is kept")
        page.get_by_label("The file").set_input_files({"name": "AAACN1234F-2027.txt", "mimeType": "text/plain",
                                                       "buffer": first_file().encode()})
        page.get_by_role("button", name="Keep this 26AS").click()
        self.toast(page, "Form 26AS made on 20 Nov 2026 kept: 2 matched")
        expect(page.locator("main")).to_contain_text("Form 26AS 2026-27 made on 20 Nov 2026")
        expect(self.tile(page, "credited")).to_have_text("6,500.00")
        expect(self.tile(page, "matched")).to_have_text("2,500.00")
        expect(self.tile(page, "not_in_26as")).to_have_text("7,000.00")
        expect(self.tile(page, "not_in_books")).to_have_text("4,000.00")
        expect(self.tile(page, "not_credited")).to_have_text("1,000.00")
        unmatched = self.section(page, "In Form 26AS, not matched")
        expect(unmatched.get_by_role("row").filter(has_text="HYDG01234B")).to_contain_text("is no customer's yet")

        # Line 13 matched by hand to Godavari's 4,000.00: the TAN is learnt.
        line13 = unmatched.get_by_role("row").filter(has_text="HYDG01234B")
        line13.get_by_label("Deduction for line 13").select_option(str(self.t4.pk))
        line13.get_by_role("button", name="Match").click()
        self.toast(page, "Line 13 matched")
        expect(self.tile(page, "matched")).to_have_text("6,500.00")
        expect(self.tile(page, "not_in_26as")).to_have_text("3,000.00")
        self.assertEqual(DeductorTan.objects.get(tan="HYDG01234B").customer, self.godavari)
        self.assertIsNotNone(self.fresh(self.t4).confirmed_on)

        # The reverse: undone, saying why.
        matched = self.section(page, "Matched")
        row = matched.get_by_role("row").filter(has_text="HYDG01234B")
        expect(row).to_contain_text("by hand")
        row.get_by_role("button", name="Undo").click()
        row.get_by_label("Why line 13's match is undone").fill("Line 13 is another invoice's")
        row.get_by_role("button", name="Undo the match").click()
        self.toast(page, "Line 13's match undone")
        expect(self.tile(page, "matched")).to_have_text("2,500.00")
        undone = self.section(page, "Matches undone")
        expect(undone.locator("tbody")).to_contain_text("Line 13 is another invoice's")
        self.assertIsNone(self.fresh(self.t4).confirmed_on)
        self.assertEqual(Form26ASMatch.objects.filter(undone_on__isnull=True).count(), 2)

        # The AR Manager reads the same figures, and is offered none of it.
        ar.goto(f"{self.live_server_url}{SCREEN}")
        expect(self.tile(ar, "matched")).to_have_text("2,500.00")
        expect(ar.locator("main")).to_contain_text("ULTRA CEMENT LIMITED")
        expect(ar.get_by_role("button", name="Keep this 26AS")).to_have_count(0)
        expect(ar.get_by_role("button", name="Undo")).to_have_count(0)
        expect(ar.get_by_role("button", name="Match again")).to_have_count(0)
        expect(ar.get_by_label("Deduction for line 13")).to_have_count(0)
        self.assertEqual(Form26ASMatch.objects.filter(by_hand=True).get().entry.deducted, Decimal("4000.00"))
        self.assertEqual(self.problems, [])
