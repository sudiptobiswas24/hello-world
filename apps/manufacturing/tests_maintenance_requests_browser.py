"""
Faults reported, in the browser (L11; calc_w2-mfg/l11_floor.py). EMP-0142 signs in at LX-1 with a PIN and reports
L-17's warp let-off squealing, the machine stopped; opened again, the dialog says it is already reported. The
fitters' office takes it up as a job, cancels the job (the reverse: it is open again), declines it and undoes the
decline. The supervisor withdraws a report raised on the wrong loom. The process engineer is offered none of it.
"""

import re

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.utils import timezone

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.web.tests_browser import BrowserMixin

from .maintenance import MaintenanceJob
from .maintenance_requests import MaintenanceRequest, RequestState, raise_request
from .tests_station import StationTestCase

SQUEAL = "Warp let-off squealing"


class FaultsReportedInTheBrowserTests(BrowserMixin, StationTestCase, StaticLiveServerTestCase):
    def open_station(self):
        pin = self.operator.issue_pin()
        page = self.sign_in(self.person("Station"), f"/station/{self.station.code}/")
        page.wait_for_selector("#keys button")
        for digit in pin:
            page.click(f"#keys button:text-is('{digit}')")
        page.wait_for_selector("#weigh.on")
        return page

    def test_an_operator_reports_a_fault_and_the_fitters_take_it_up_cancel_and_decline(self):
        page = self.open_station()
        page.click("#btn-fault")
        page.select_option("#f-machine", "L-17")
        page.fill("#f-fault", SQUEAL)
        page.check("#f-stopped")
        page.click("#f-save")
        expect(page.locator("#flash")).to_have_text("Sent to maintenance")
        row = MaintenanceRequest.objects.get()
        self.assertEqual((row.machine, row.raised_by, row.station, row.machine_stopped, row.fault),
                         (self.l17, self.operator, self.station, True, SQUEAL))
        page.click("#btn-fault")
        page.select_option("#f-machine", "L-17")
        expect(page.locator("#f-standing")).to_have_text(f"Already reported on L-17: {SQUEAL} (not yet taken up)")
        page.select_option("#f-machine", "L-20")
        expect(page.locator("#f-standing")).to_have_text("")

        office = self.new_page()
        self.sign_in(self.person("Maintenance"), "/app/plant/faults", page=office)
        listed = office.locator("tbody tr").filter(has_text=SQUEAL)
        expect(listed).to_contain_text("EMP-0142 · Operator")
        expect(listed).to_contain_text("Stopped")
        listed.click()
        expect(office.get_by_role("heading", name=f"L-17 · {SQUEAL}")).to_be_visible()
        office.get_by_role("button", name="Take up").click()
        form = office.get_by_role("form", name="Take up")
        form.get_by_label("Due on").fill(str(timezone.localdate()))
        form.get_by_label("Planned minutes").fill("60")
        form.get_by_role("button", name="Take up").click()
        self.toast(office, "A job is on the board for it")
        expect(office.get_by_text("In hand", exact=True)).to_be_visible()
        job = MaintenanceJob.objects.get()
        self.assertEqual((job.fault, job.machine, job.planned_minutes), (SQUEAL, self.l17, 60))

        # The reverse: the job cancelled, the report is open again for the office to decide.
        office.goto(f"{self.live_server_url}/app/plant/jobs/{job.pk}")
        reported = office.locator("section.related").filter(
            has=office.get_by_role("heading", name="Reported by the floor", exact=True))
        expect(reported.locator("tbody tr")).to_contain_text(SQUEAL)
        office.get_by_role("button", name="Cancel").click()
        cancel = office.get_by_role("form", name="Cancel")
        cancel.get_by_label("Why").fill("Fitter found nothing wrong yet")
        cancel.get_by_role("button", name="Cancel").click()
        self.toast(office, "Cancelled")
        self.assertEqual(MaintenanceRequest.objects.get().state(), RequestState.OPEN)

        office.goto(f"{self.live_server_url}/app/plant/faults/{row.pk}")
        expect(office.get_by_text("Open", exact=True)).to_be_visible()
        office.get_by_role("button", name="Decline").click()
        decline = office.get_by_role("form", name="Decline")
        decline.get_by_label("Why").fill("Same as the request at 09:10")
        decline.get_by_role("button", name="Decline").click()
        self.toast(office, "Declined")
        expect(office.get_by_label("Why declined")).to_have_text("Same as the request at 09:10")
        office.get_by_role("button", name="Undo the decline").click()  # nothing to ask: done at the press
        self.toast(office, "Open again")
        self.assertEqual(MaintenanceRequest.objects.get().state(), RequestState.OPEN)
        self.assertEqual(self.problems, [])

    def test_the_supervisor_withdraws_one_and_the_engineer_is_offered_none(self):
        row = raise_request(self.l20, self.operator, "Weft breaking every few metres", station=self.station)
        page = self.sign_in(self.person("Production Supervisor"), f"/app/plant/faults/{row.pk}")
        expect(page.get_by_role("heading", name="L-20 · Weft breaking every few metres")).to_be_visible()
        page.get_by_role("button", name="Withdraw").click()
        form = page.get_by_role("form", name="Withdraw")
        form.get_by_label("Why").fill("Raised on the wrong loom")
        form.get_by_role("button", name="Withdraw").click()
        self.toast(page, "Withdrawn")
        expect(page.get_by_label("Why withdrawn")).to_have_text("Raised on the wrong loom")
        expect(page.get_by_role("button", name="Take up")).to_have_count(0)
        self.assertEqual(MaintenanceRequest.objects.get().state(), RequestState.WITHDRAWN)
        self.assertEqual(self.problems, [])

        engineer = self.new_page()
        self.sign_in(self.person("Process Engineer"), "/app/plant", page=engineer)
        expect(engineer.get_by_role("navigation", name="Modules")).to_be_visible()
        expect(self.links(engineer, "Faults reported")).to_have_count(0)
        self.assertEqual([problem for problem in self.problems if re.search("maintenance-requests", problem)], [])
