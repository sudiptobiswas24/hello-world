"""
L27 in the browser (calc_w2-mfg/l27_bom_from_run.py): the process engineer opens the closed run, proposes a recipe
from it, reads the draft version's virgin at 75.66 kg per 100 kg beside the 75 in use, and rejects it (the reverse:
the version in use stands). The supervisor, who closes runs, is not offered the proposal.
"""

from decimal import Decimal

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.web.tests_browser import BrowserMixin

from .changes import BomChangeOrder
from .tests_bom_from_run import ProposedFromARunTestCase
from .tests_orders import TODAY


class ProposedInTheBrowserTests(BrowserMixin, ProposedFromARunTestCase, StaticLiveServerTestCase):
    def test_the_engineer_proposes_reads_and_rejects(self):
        run = self.used_and_made()
        run.close(TODAY)
        page = self.sign_in(self.person("Process Engineer"), f"/app/production/work-orders/{run.pk}")
        expect(page.get_by_role("heading", name=run.number)).to_be_visible()
        page.get_by_role("button", name="Propose a recipe").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_label("First day made to it").fill("2026-06-15")
        dialog.get_by_label("Why").fill("Virgin running heavy on line 2")
        dialog.get_by_role("button", name="Propose").click()
        self.toast(page, "A change order is drafted")
        expect(page.get_by_label("Why")).to_have_value("Virgin running heavy on line 2")
        change = BomChangeOrder.objects.get()
        self.assertEqual(change.draft.components.get(item=self.virgin).quantity, Decimal("75.660000"))
        page.get_by_role("link", name="The new version").click()
        expect(page.locator("tbody tr").filter(has_text=self.virgin.sku)).to_contain_text("75.66")
        page.go_back()
        page.get_by_role("button", name="Reject").click()
        form = page.get_by_role("form", name="Reject")
        form.get_by_label("Why").fill("Line 2's scale was out; re-weigh first")
        form.get_by_role("button", name="Reject").click()
        self.toast(page, "Rejected")
        self.assertEqual(BomChangeOrder.objects.get().status, "rejected")
        self.assertEqual(self.bom.components.get(item=self.virgin).quantity, Decimal("75.000000"))
        self.assertEqual(self.problems, [])

        floor = self.new_page()
        self.sign_in(self.person("Production Supervisor"), f"/app/production/work-orders/{run.pk}", page=floor)
        expect(floor.get_by_role("button", name="Reopen")).to_be_visible()
        expect(floor.get_by_role("button", name="Propose a recipe")).to_have_count(0)
