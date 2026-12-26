"""
Step instructions and photo checks in the browser (L11; calc_w2-mfg/l11_floor.py). The process engineer writes step
10 Weave's instructions and its two photo checks; the run released after copies them. EMP-0142 at LX-1 scans L-17,
reads the instructions and takes the first photo on the tablet. The supervisor reads the run's checks, opens the
photo, voids it ("Blurred"), and the run shows both due again. The engineer reads the photo and may not void it; a
sales rep is offered none of it.
"""

import tempfile

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.web.tests_browser import BrowserMixin

from .photo_checks import PhotoCheck
from .routing import RoutingOperation
from .tests_photo_checks import FIRST, SELVEDGE, png_bytes
from .tests_station import StationTestCase

SAID = "Check the warp tension before the first metre."


@override_settings(MEDIA_ROOT=tempfile.mkdtemp(prefix="erp-photo-checks-browser-"))
class PhotoChecksInTheBrowserTests(BrowserMixin, StationTestCase, StaticLiveServerTestCase):
    def open_station(self):
        pin = self.operator.issue_pin()
        page = self.sign_in(self.person("Station"), f"/station/{self.station.code}/", page=self.new_page())
        page.wait_for_selector("#keys button")
        for digit in pin:
            page.click(f"#keys button:text-is('{digit}')")
        page.wait_for_selector("#weigh.on")
        return page

    def test_written_by_the_engineer_taken_at_the_station_voided_by_the_supervisor(self):
        step = RoutingOperation.objects.get(routing__code="R-WEAVE", sequence=10)
        engineer = self.sign_in(self.person("Process Engineer"), "/app/making/routings")
        engineer.locator("tbody tr").filter(has_text="R-WEAVE").click()
        steps = engineer.locator("section.related").filter(has=engineer.get_by_role("heading", name="Steps", exact=True))
        steps.get_by_role("link", name="10").click()
        expect(engineer.get_by_role("heading", name="10 Weave")).to_be_visible()
        engineer.get_by_label("Instructions").fill(SAID)
        engineer.get_by_label("Photo checks").fill(f"{FIRST}\n{SELVEDGE}")
        engineer.get_by_role("button", name="Save").click()
        self.toast(engineer, "Saved")
        step.refresh_from_db()
        self.assertEqual((step.instructions, step.photo_checks), (SAID, f"{FIRST}\n{SELVEDGE}"))
        # The planner releases the next run, which copies the step as it now stands.
        self.run.cancel()
        self.run = self.released_run()

        station = self.open_station()
        station.fill("#loom", "L-17")
        station.press("#loom", "Enter")
        card = station.locator("#steps")
        expect(card.locator(".instructions")).to_have_text(SAID)
        first = card.locator(".photo-check").filter(has_text=FIRST)
        first.locator("input[type=file]").set_input_files(
            {"name": "first-metre.png", "mimeType": "image/png", "buffer": png_bytes()})
        expect(station.locator("#flash")).to_have_text("Photo kept")
        expect(first.locator(".pill")).to_contain_text("Taken by EMP-0142")
        expect(card.locator(".photo-check").filter(has_text=SELVEDGE).locator("label.btn-photo")).to_have_text("Take photo")
        photo = PhotoCheck.objects.get()
        self.assertEqual((photo.check_name, photo.taken_by, photo.machine), (FIRST, self.operator, self.l17))

        office = self.new_page()
        self.sign_in(self.person("Production Supervisor"), f"/app/production/work-orders/{self.run.pk}", page=office)
        checks = office.locator("section.related").filter(
            has=office.get_by_role("heading", name="Photo checks", exact=True))
        expect(checks.locator("tbody tr").filter(has_text=SELVEDGE)).to_contain_text("Due")
        taken = checks.locator("tbody tr").filter(has_text=FIRST)
        expect(taken).to_contain_text("Taken")
        expect(taken).to_contain_text("EMP-0142 · Operator")
        taken.get_by_role("link", name="10 Weave").click()
        expect(office.get_by_role("heading", name=f"{self.run.number} · {FIRST}")).to_be_visible()
        image = office.get_by_role("img", name=f"{FIRST} on {self.run.number}")
        expect(image).to_be_visible()
        office.wait_for_function("() => { const i = document.querySelector('figure img'); return i && i.complete && i.naturalWidth === 1; }")
        office.get_by_role("button", name="Void").click()
        form = office.get_by_role("form", name="Void")
        form.get_by_label("Why").fill("Blurred")
        form.get_by_role("button", name="Void").click()
        self.toast(office, "Voided: take it again at the station or on the run")
        expect(office.get_by_label("Why void")).to_have_text("Blurred")
        office.get_by_role("link", name=self.run.number).click()
        expect(checks.locator("tbody tr").filter(has_text=FIRST)).to_contain_text("Due")
        self.assertEqual(PhotoCheck.objects.get().void_reason, "Blurred")
        self.assertEqual(self.problems, [])

    def test_the_engineer_reads_a_photo_and_may_not_void_it_the_rep_is_offered_none(self):
        step = RoutingOperation.objects.get(routing__code="R-WEAVE", sequence=10)
        step.photo_checks = FIRST
        step.save()
        self.run.cancel()
        self.run = self.released_run()
        from django.core.files.uploadedfile import SimpleUploadedFile

        from .photo_checks import take_photo
        photo = take_photo(self.run.operations.get(), FIRST, SimpleUploadedFile("first.png", png_bytes()),
                           self.operator, station=self.station, machine=self.l17)
        page = self.sign_in(self.person("Process Engineer"), f"/app/production/photo-checks/{photo.pk}")
        expect(page.get_by_role("img", name=f"{FIRST} on {self.run.number}")).to_be_visible()
        expect(page.get_by_text("Standing", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="Void")).to_have_count(0)
        self.assertEqual(self.problems, [])

        rep = self.new_page()
        self.sign_in(self.person("Sales Rep"), "/app/sales", page=rep)
        expect(rep.get_by_role("navigation", name="Modules")).to_be_visible()
        expect(self.links(rep, "Photo checks")).to_have_count(0)
