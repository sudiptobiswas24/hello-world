"""
L29 in the browser, on tests_bis's six lots (calc_w2-mfg/l29_bis.py).

- The Quality Inspector marks lot L1 with 20,000 bags under CM/L-7600012345: the marking shows MASS passed on L1 and
  BL passed on L1, 0 bags before. Lot L5, never weighed, is refused in the inspector's words. The inspector cannot
  void.
- The Quality Manager voids the marking, saying why, and its bags may be marked again; reads the tests due on
  15 June (MASS failed, with lots L4 and L5 waiting; BL due with 50,000 bags of 50,000 made since L1) and the
  inspection records for June (20,000 marked and voided, so 0 bags; six tests).
- The Production Supervisor reads the register and marks nothing.
"""

import datetime
import re

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.web.tests_browser import BrowserMixin

from .bis import BisLicence, BisTest, IsiMarking
from .tests_bis import BisTestCase


class IsiMarkingInTheBrowserTests(BrowserMixin, BisTestCase, StaticLiveServerTestCase):
    def setUp(self):
        super().setUp()
        self.make_six()

    def panel(self, page, title):
        return page.locator("section.related").filter(has=page.get_by_role("heading", name=title, exact=True))

    def fill_marking(self, page, lot, bags):
        page.get_by_label("Licence").select_option(label="CM/L-7600012345 · IS 14968:2015")
        page.get_by_role("combobox", name="Lot").fill(lot)
        page.get_by_role("option", name=re.compile(rf"^{lot} ")).click()
        page.get_by_label("Marked on").fill("2026-06-10")
        page.get_by_label("Bags marked").fill(str(bags))

    def test_the_inspector_marks_a_tested_lot_and_is_refused_an_untested_one(self):
        page = self.sign_in(self.person("Quality Inspector"), "/app/quality/isi-markings/new")
        self.fill_marking(page, "L5", 5000)
        page.get_by_role("button", name="Create").click()
        expect(page.get_by_text("MASS has not been tested on lot L5.")).to_be_visible()
        self.assertFalse(IsiMarking.objects.exists())
        self.assertEqual(len(self.problems), 1)
        self.problems.clear()  # the refusal is the point here

        # The same form, put right: the lot that was weighed.
        page.get_by_role("combobox", name="Lot").fill("L1")
        page.get_by_role("option", name=re.compile(r"^L1 ")).click()
        page.get_by_label("Bags marked").fill("20000")
        page.get_by_role("button", name="Create").click()
        expect(page.get_by_role("heading", name="L1 · 20000 bags marked 10 Jun 2026")).to_be_visible()
        tested = self.panel(page, "Tested before marking")
        expect(tested.locator("tbody tr")).to_have_count(3)
        self.assertEqual([cell.strip() for cell in tested.locator("tbody tr").filter(has_text="MASS").locator("td").all_inner_texts()],
                         ["MASS · Mass of the bag", "Passed", "L1", self.lots["L1"].inspections.get().number,
                          "02 Jun 2026", "Yes"])
        expect(tested.locator("tbody tr").filter(has_text="BL · Breaking load")).to_contain_text("Passed")
        expect(page.get_by_role("button", name="Void")).to_have_count(0)
        marking = IsiMarking.objects.get()
        self.assertEqual((marking.bags, marking.lot.code, marking.marked_on), (20000, "L1", datetime.date(2026, 6, 10)))
        self.assertEqual(self.problems, [])

    def test_the_manager_voids_a_marking_and_reads_what_is_due_and_the_records(self):
        marking = self.mark("L1", 20000)
        page = self.sign_in(self.person("Quality Manager"), f"/app/quality/isi-markings/{marking.pk}")
        page.get_by_role("button", name="Void", exact=True).click()
        form = page.get_by_role("form", name="Void")
        form.get_by_label("Why").fill("Stencilled with last year's licence number")
        form.get_by_role("button", name="Void").click()
        self.toast(page, "Voided")
        expect(page.get_by_label("Why voided")).to_have_text("Stencilled with last year's licence number")
        marking.refresh_from_db()
        self.assertIsNotNone(marking.voided_at)

        page.goto(f"{self.live_server_url}/app/quality/bis-due?on=2026-06-15")
        mass = page.locator("tbody tr").filter(has_text="MASS · Mass of the bag")
        expect(mass).to_contain_text("Lots L4, L5")
        expect(mass).to_contain_text("Failed")
        load = page.locator("tbody tr").filter(has_text="BL · Breaking load")
        expect(load).to_contain_text("50,000 bags of 50,000")
        expect(load).to_contain_text("02 Jun 2026")
        expect(load).to_contain_text("Due")
        uv = page.locator("tbody tr").filter(has_text="UV · UV resistance")
        expect(uv).to_contain_text("31 Aug 2026")
        expect(uv).to_contain_text("In hand")

        page.goto(f"{self.live_server_url}/app/quality/bis-records?licence={self.licence.pk}"
                  "&start=2026-06-01&end=2026-06-30")
        summary = page.get_by_role("region", name="Summary")
        expect(summary).to_contain_text("CM/L-7600012345 · IS 14968:2015: 0 bags marked")
        expect(summary.get_by_role("table", name="Tests in the window").locator("tbody tr")).to_have_count(6)
        row = page.locator("table").last.locator("tbody tr").filter(has_text="L1")
        expect(row).to_contain_text("Voided: Stencilled with last year's licence number")
        expect(summary.get_by_role("link", name="Excel")).to_have_attribute(
            "href", re.compile(rf"/api/quality/bis-licences/{self.licence.pk}/records/\?start=2026-06-01&end=2026-06-30"
                               "&download=xlsx"))
        self.assertEqual(self.problems, [])

    def test_the_supervisor_reads_the_register_and_marks_nothing(self):
        self.mark("L1", 20000)
        page = self.sign_in(self.person("Production Supervisor"), "/app/quality/isi-markings")
        expect(page.locator("tbody tr").filter(has_text="L1")).to_contain_text("20,000")
        expect(self.links(page, "New")).to_have_count(0)
        page.locator("tbody tr").filter(has_text="L1").get_by_role("link").first.click()
        expect(page.get_by_role("heading", name="L1 · 20000 bags marked 10 Jun 2026")).to_be_visible()
        expect(page.get_by_role("button", name="Void")).to_have_count(0)
        self.assertEqual(self.problems, [])


class ALicenceAndItsSchemeInTheBrowserTests(BrowserMixin, BisTestCase, StaticLiveServerTestCase):
    """The Quality Manager enters a second licence for BAG-CEM and its scheme; the Inspector reads it only."""

    def test_the_manager_enters_a_licence_and_a_test_and_takes_the_test_off(self):
        page = self.sign_in(self.person("Quality Manager"), "/app/quality/bis-licences/new")
        page.get_by_label("Licence number").fill("CM/L-7600099999")
        page.get_by_label("Standard").fill("IS 16187:2014")
        page.get_by_label("Valid from").fill("2026-07-01")
        page.get_by_label("Valid to").fill("2027-06-30")
        page.get_by_role("group", name="Products").get_by_label("BAG-CEM · Cement sack 50 kg").check()
        page.get_by_role("button", name="Create").click()
        expect(page.get_by_role("heading", name="CM/L-7600099999 · IS 16187:2014")).to_be_visible()
        licence = BisLicence.objects.get(number="CM/L-7600099999")
        self.assertEqual([item.sku for item in licence.items.all()], ["BAG-CEM"])

        scheme = page.locator("section.related").filter(
            has=page.get_by_role("heading", name="Scheme of testing", exact=True))
        scheme.get_by_role("button", name="Add a test").click()
        form = page.get_by_role("form", name="Add a test")
        form.get_by_label("Test").select_option(label="BL · Breaking load")
        form.get_by_label("Clause").fill("9.2")
        form.get_by_label("How often").select_option(label="Every so many bags")
        form.get_by_label("Every (bags or days)").fill("40000")
        form.get_by_role("button", name="Add a test").click()
        row = scheme.locator("tbody tr").filter(has_text="BL · Breaking load")
        expect(row).to_contain_text("Every 40,000 bags")
        expect(row).to_contain_text("9.2")
        test = BisTest.objects.get(licence=licence)
        self.assertEqual((test.frequency, test.every, test.before_marking), ("bags", 40000, True))

        # The reverse: the row comes off the scheme (retired), and the scheme list shows it no more as standing.
        row.get_by_role("link").first.click()
        page.wait_for_url(re.compile(rf"/quality/bis-tests/{test.pk}$"))
        expect(page.get_by_role("heading", name="CM/L-7600099999 · BL")).to_be_visible()
        page.get_by_label("In the scheme").uncheck()
        # The licence's own "Saved" may still be showing: wait for this save's answer, not for a toast.
        with page.expect_response(lambda answer: answer.request.method == "PATCH"
                                  and f"/api/quality/bis-tests/{test.pk}/" in answer.url) as saved:
            page.get_by_role("button", name="Save").click()
        self.assertEqual(saved.value.status, 200)
        test.refresh_from_db()
        self.assertFalse(test.is_active)
        self.assertEqual(self.problems, [])

    def test_the_inspector_reads_the_licence_and_changes_nothing(self):
        page = self.sign_in(self.person("Quality Inspector"), f"/app/quality/bis-licences/{self.licence.pk}")
        expect(page.get_by_role("heading", name="CM/L-7600012345 · IS 14968:2015")).to_be_visible()
        scheme = page.locator("section.related").filter(
            has=page.get_by_role("heading", name="Scheme of testing", exact=True))
        expect(scheme.locator("tbody tr")).to_have_count(3)
        expect(scheme.locator("tbody tr").filter(has_text="UV")).to_contain_text("No, periodic")
        expect(page.get_by_role("button", name="Add a test")).to_have_count(0)
        expect(page.get_by_role("button", name="Save")).to_have_count(0)
        self.assertEqual(self.problems, [])
