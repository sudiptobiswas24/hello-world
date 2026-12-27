"""
Wave 3's fixes to manufacturing and stores, driven in the browser as the people who do the work.

- O822: the process engineer records a print design naming the customer's artwork in sales; its approval is read
  off the version the customer was last sent (v1, approved by R. Kulkarni on 01 Jun 2026). The supervisor reads
  designs and is offered no New. Its artwork picker offers the artwork of the bag it prints, not another's (O951).
- O818, O819: two runs released on one weaving bank with no loom named, so no station can tell whose a photo is. The
  supervisor takes both of the first run's checks on its page, naming EMP-0142, voids one ("The wrong roll") and
  takes it again; the run's checks then read taken. The process engineer is offered no way to take one.
- O812: the quality manager opens the roll woven at 10:42 and reads the doffs on its loom: D-1 on the warp from
  09:00 (30 kg) and D-2 on the weft from 09:05 (20 kg).
"""

import re
import tempfile

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.web.tests_browser import BrowserMixin

from .photo_checks import PhotoCheck, checks_untaken
from .routing import RoutingOperation
from .tests_cylinders import CylinderTestCase, approved_artwork
from .tests_photo_checks import FIRST, SELVEDGE, png_bytes
from .tests_station import StationTestCase
from .tests_tape_loads import TapeLoadTestCase
from .tests_tooling import ToolingTestCase
from .tooling import PrintDesign


def panel(page, title):
    return page.locator("section.related").filter(has=page.get_by_role("heading", name=title, exact=True))


class APrintDesignNamesTheCustomersArtworkTests(BrowserMixin, ToolingTestCase, StaticLiveServerTestCase):
    def test_the_engineer_names_the_artwork_and_reads_its_approval(self):
        artwork, _ = approved_artwork(self.customer, self.tape, "Ultratech 25 kg")
        page = self.sign_in(self.person("Process Engineer"), "/app/making/designs/new")
        page.get_by_label("Code").fill("UCL-25")
        page.get_by_label("Name", exact=True).fill("Ultratech 25 kg, 2 colour")
        page.get_by_role("combobox", name="Customer", exact=True).fill("Ultratech")
        page.get_by_role("option", name=re.compile("^C-UCL")).click()
        page.get_by_label("Colours").fill("2")
        page.get_by_role("combobox", name="Customer's artwork").fill("Ultratech")
        page.get_by_role("option", name=re.compile("^Ultratech 25 kg")).click()
        page.get_by_role("button", name="Create").click()
        expect(page.get_by_role("heading", name="UCL-25 · Ultratech 25 kg, 2 colour")).to_be_visible()
        expect(page.get_by_label("Approved", exact=True)).to_have_text("Yes, v1")
        expect(page.get_by_label("Approved on", exact=True)).to_have_text("01 Jun 2026")
        expect(page.get_by_label("Approved by", exact=True)).to_have_text("R. Kulkarni")
        design = PrintDesign.objects.get(code="UCL-25")
        self.assertEqual((design.artwork, design.is_approved()), (artwork, True))
        self.assertEqual(self.problems, [])

    def test_the_supervisor_reads_designs_and_is_offered_no_new(self):
        page = self.sign_in(self.person("Production Supervisor"), "/app/making/designs")
        expect(page.locator("tbody tr").filter(has_text="UCL-50")).to_contain_text("Ultratech 50 kg, 2 colour")
        expect(self.links(page, "New")).to_have_count(0)
        expect(page.get_by_role("button", name="New")).to_have_count(0)
        self.assertEqual(self.problems, [])


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="erp-photo-office-browser-"))
class ThePickerOffersTheArtworkOfTheBagItPrintsTests(BrowserMixin, CylinderTestCase, StaticLiveServerTestCase):
    def test_the_engineer_is_offered_only_the_artwork_of_the_bag_it_prints(self):
        # O951: D-ULT prints the laminated sack; Ultratech's 25 kg sack has its own artwork, which the server refuses
        # beside the field (review of O822). The picker offered both; it asks for the laminated sack's only.
        small = self.lam_bag.__class__.objects.create(sku="SACK-25", name="Ultratech 25 kg", uom=self.lam_bag.uom)
        approved_artwork(self.customer, small, "Ultratech 25 kg")
        page = self.sign_in(self.person("Process Engineer"), f"/app/making/designs/{self.design.pk}")
        expect(page.get_by_role("heading", name="D-ULT · Ultratech 50 kg")).to_be_visible()
        page.get_by_role("combobox", name="Customer's artwork").fill("Ultratech")
        expect(page.get_by_role("option")).to_have_text([re.compile("^Ultratech 50 kg")])
        self.assertEqual(self.problems, [])


class APhotoNoStationCanTakeTests(BrowserMixin, StationTestCase, StaticLiveServerTestCase):
    def two_runs_on_one_bank(self):
        step = RoutingOperation.objects.get(routing__code="R-WEAVE", sequence=10)
        step.photo_checks = f"{FIRST}\n{SELVEDGE}"
        step.save()
        self.run.cancel()
        self.run = self.released_run()
        self.other = self.released_run()

    def take(self, page, check):
        office = panel(page, "Take a photo check in the office")
        office.get_by_label("Check", exact=True).select_option(label=f"10 Weave · {check}")
        office.get_by_role("combobox", name="Taken by").fill("EMP-0142")
        page.get_by_role("option", name=re.compile("^EMP-0142")).click()
        office.get_by_label("Photo", exact=True).set_input_files({"name": "check.png", "mimeType": "image/png",
                                                      "buffer": png_bytes()})
        office.get_by_role("button", name="Take").click()
        self.toast(page, "Photo kept on the run")

    def test_the_supervisor_takes_both_checks_voids_one_and_takes_it_again(self):
        self.two_runs_on_one_bank()
        page = self.sign_in(self.person("Production Supervisor"), f"/app/production/work-orders/{self.run.pk}")
        checks = panel(page, "Photo checks")
        expect(checks.locator("tbody tr").filter(has_text=FIRST)).to_contain_text("Due")
        self.take(page, FIRST)
        expect(checks.locator("tbody tr").filter(has_text=FIRST)).to_contain_text("EMP-0142 · Operator")
        self.take(page, SELVEDGE)
        expect(checks.locator("tbody tr").filter(has_text=SELVEDGE)).to_contain_text("EMP-0142 · Operator")
        # Nothing left to take: the office panel goes.
        expect(panel(page, "Take a photo check in the office")).to_have_count(0)
        self.assertEqual(checks_untaken(self.run), [])
        self.assertEqual([check for _, check in checks_untaken(self.other)], [FIRST, SELVEDGE])

        checks.locator("tbody tr").filter(has_text=FIRST).get_by_role("link", name="10 Weave").click()
        expect(page.get_by_role("heading", name=f"{self.run.number} · {FIRST}")).to_be_visible()
        expect(page.get_by_label("On", exact=True)).to_have_text("— · taken in the office")
        page.get_by_role("button", name="Void").click()
        form = page.get_by_role("form", name="Void")
        form.get_by_label("Why").fill("The wrong roll")
        form.get_by_role("button", name="Void").click()
        self.toast(page, "Voided: take it again at the station or on the run")
        expect(page.get_by_label("Why void")).to_have_text("The wrong roll")
        page.get_by_role("link", name=self.run.number).click()
        expect(checks.locator("tbody tr").filter(has_text=FIRST)).to_contain_text("Due")
        self.take(page, FIRST)
        expect(checks.locator("tbody tr").filter(has_text=FIRST)).to_contain_text("EMP-0142 · Operator")
        self.assertEqual(
            sorted((photo.check_name, photo.station_id, photo.voided_at is None) for photo in PhotoCheck.objects.all()),
            [(FIRST, None, False), (FIRST, None, True), (SELVEDGE, None, True)])
        self.assertEqual(self.problems, [])

    def test_the_engineer_is_offered_no_way_to_take_one(self):
        self.two_runs_on_one_bank()
        page = self.sign_in(self.person("Process Engineer"), f"/app/production/work-orders/{self.run.pk}")
        expect(panel(page, "Photo checks").locator("tbody tr").filter(has_text=FIRST)).to_contain_text("Due")
        expect(panel(page, "Take a photo check in the office")).to_have_count(0)
        self.assertEqual(self.problems, [])


class TheTapeOnARollsLoomTests(BrowserMixin, TapeLoadTestCase, StaticLiveServerTestCase):
    def test_the_quality_manager_reads_the_doffs_on_its_loom(self):
        first, _second = self.two_rolls()
        page = self.sign_in(self.person("Quality Manager"), f"/app/stores/batches/{first.lot_id}")
        doffs = panel(page, "Tape on its loom while it was woven")
        rows = doffs.locator("tbody tr")
        expect(rows).to_have_count(2)
        for row, (doff, side, kg, loaded) in zip(
                (rows.nth(0), rows.nth(1)),
                (("D-1", "warp", "30", "01 Jun 2026, 09:00"), ("D-2", "weft", "20", "01 Jun 2026, 09:05"))):
            for text in (doff, side, kg, loaded):
                expect(row).to_contain_text(text)
        self.assertEqual(self.problems, [])
