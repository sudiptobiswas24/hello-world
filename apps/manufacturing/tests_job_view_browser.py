"""
The job view in the browser (calc_w2-mfg/wip_jobs.py): the planner reads Deccan Cement's open order, the stage its
run reached, what came off each step, the late finish and the line nothing is making (late too, its promised day
gone), and follows the run to its page. A sales rep is not offered the screen.
"""

import datetime

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.utils import timezone

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.web.tests_browser import BrowserMixin

from .tests_job_view import JobViewTestCase


class OpenJobsInTheBrowserTests(BrowserMixin, JobViewTestCase, StaticLiveServerTestCase):
    def test_the_planner_reads_each_order_and_follows_its_run(self):
        a = self.run_for(self.first, "2500")
        self.counted(a, 10, "1800")
        self.counted(a, 20, "1200")
        wind = a.operations.get(sequence=20)
        wind.planned_finish = timezone.make_aware(datetime.datetime(2026, 9, 22, 15, 0))
        wind.save(update_fields=["planned_finish"])

        page = self.sign_in(self.person("Production Planner"), "/app/production/open-jobs")
        on_a = page.locator("tbody tr").filter(has_text=a.number)
        expect(on_a).to_contain_text("SO-0001")
        expect(on_a).to_contain_text("Deccan Cement")
        expect(on_a).to_contain_text("20 Wind")
        expect(on_a).to_contain_text("10 Extrude 1,800 · 20 Wind 1,200")
        expect(on_a).to_contain_text("22 Sep 2026 · late")
        expect(on_a).to_contain_text("2,500")
        nothing = page.locator("tbody tr").filter(has_text="Nothing on a run")
        expect(nothing).to_contain_text("1,000")
        # Promised 25 Sep 2026 and still owed, with nothing making it: late, though no finish is expected.
        expect(nothing.locator(".pill-warn")).to_have_text("Late")
        on_a.get_by_role("link", name=a.number).click()
        expect(page.get_by_role("heading", name=a.number)).to_be_visible()
        self.assertEqual(self.problems, [])

        rep = self.new_page()
        self.sign_in(self.person("Sales Rep"), "/app/sales", page=rep)
        expect(rep.get_by_role("navigation", name="Modules")).to_be_visible()
        expect(self.links(rep, "Open orders in production")).to_have_count(0)
