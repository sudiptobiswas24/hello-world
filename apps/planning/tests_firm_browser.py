"""
A firmed suggestion in the browser. Found driving the demo plant: the plan's State column links a firmed order to the
run it made, by the run's number, and a draft run has none until it is released, so the link was drawn with nothing
in it to click. The planner firms a make and follows its draft run from the plan. (Once released, the run's number
names it, as before.)
"""

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.manufacturing.orders import WorkOrder, WorkOrderStatus
from apps.web.tests_browser import BrowserMixin

from .tests_mrp import PlanningTestCase


class AFirmedRunIsNamedOnThePlanTests(BrowserMixin, PlanningTestCase, StaticLiveServerTestCase):
    def test_the_planner_firms_a_make_and_follows_its_draft_run(self):
        self.sell(self.fabric, "1000", self.day(30))
        run = self.plan()
        page = self.sign_in(self.person("Production Planner"), f"/app/production/plan/{run.pk}")
        # The fabric's own row: the tape's row names it too, in why the tape is wanted.
        row = page.locator("tbody tr").filter(has=page.locator("td strong", has_text="FAB-10X10"))
        row.get_by_role("button", name="Firm").click()
        link = row.get_by_role("link", name="Draft run")
        expect(link).to_be_visible()
        made = WorkOrder.objects.get(item=self.fabric)
        self.assertEqual((made.status, made.number), (WorkOrderStatus.DRAFT, ""))
        link.click()
        expect(page.get_by_role("heading", name="Draft run")).to_be_visible()
        expect(page.locator("main")).to_contain_text("FAB-10X10")
        self.assertEqual(self.problems, [])
