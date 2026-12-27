"""
O736 in the browser, on the day worked in tests_targets (Monday 1 June 2026):

- The production planner sets the night shift's target on E-1 from a day not yet come and, set by mistake, takes
  it back; the floor supervisor reads the targets and can set none.
- The supervisor reads the day against target: E-1's day shift made 112 kg of its 120 (93.33%) and spoiled 6.67%
  where its specification allows 3.00%, so it stands out (+3.67); the night shift spoiled nothing and made 46.67%.
- Wastage by stage: extrusion put 176 kg through and lost 8 (4.55% against 3.00%), 2.720 kg over its 5.280
  allowed, with the rupees beside it; the quality inspector reads the same kilogrammes and no rupees.
"""

import datetime
import re

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.utils import timezone

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.web.tests_browser import BrowserMixin

from .orders import ProductionEntry
from .targets import ProductionTarget
from .tests_targets import TargetTestCase


class TargetsInTheBrowserTests(BrowserMixin, TargetTestCase, StaticLiveServerTestCase):
    def cells(self, row):
        return [text.strip() for text in row.locator("td").all_inner_texts()]

    def test_the_planner_sets_a_target_and_takes_it_back(self):
        ahead = timezone.localdate() + datetime.timedelta(days=3)
        page = self.sign_in(self.person("Production Planner"), "/app/plant/targets/new")
        page.get_by_label("Section", exact=True).select_option(value=str(self.extruder.pk))
        page.get_by_label("Machine", exact=True).select_option(value=str(self.e1.pk))
        page.get_by_label("Shift", exact=True).select_option(value=str(self.night.pk))
        page.get_by_label("A shift", exact=True).fill("110")
        page.get_by_label("Unit", exact=True).select_option(value=str(self.kg.pk))
        page.get_by_label("From", exact=True).fill(ahead.isoformat())
        page.get_by_label("Note", exact=True).fill("Night crew one short")
        page.get_by_role("button", name="Create").click()
        expect(page.get_by_role("heading", name=re.compile(r"^E-1 · N shift · from "))).to_be_visible()
        target = ProductionTarget.objects.get(shift=self.night)
        self.assertEqual((target.machine, target.quantity, target.valid_from, target.note),
                         (self.e1, 110, ahead, "Night crew one short"))

        with self.answering(page, ""):
            page.get_by_role("button", name="Delete").click()
            page.wait_for_url(re.compile(r"/plant/targets$"))
        self.toast(page, "Deleted")
        expect(page.get_by_role("link", name="New", exact=True)).to_be_visible()
        self.assertFalse(ProductionTarget.objects.filter(pk=target.pk).exists())
        # The one in force stands, and offers no delete.
        page.goto(f"{self.live_server_url}/app/plant/targets/{self.ext_target.pk}")
        expect(page.get_by_role("heading", name=re.compile(r"^EXT · from 01 May 2026"))).to_be_visible()
        expect(page.get_by_role("button", name="Delete")).to_have_count(0)
        self.assertEqual(self.problems, [])

    def test_the_floor_reads_the_targets_and_sets_none(self):
        page = self.sign_in(self.person("Production Supervisor"), "/app/plant/targets")
        expect(page.locator("tbody tr").first).to_be_visible()
        expect(page.locator("tbody tr")).to_have_count(4)
        expect(self.links(page, "New")).to_have_count(0)
        self.assertEqual(self.problems, [])

    def test_the_supervisor_reads_the_day_against_target_and_norm(self):
        self.the_day()
        page = self.sign_in(self.person("Production Supervisor"), "/app/plant/against-target?day=2026-06-01")
        rows = page.locator("tbody tr")
        expect(rows.first).to_contain_text("EXT · E-1")
        expect(rows).to_have_count(6)
        self.assertEqual(self.cells(rows.nth(0)),
                         ["EXT · E-1", "D", "Operator", "112 kg", "120 kg", "93.33%", "8", "6.67%", "3%", "+3.67", "", ""])
        expect(rows.nth(0).locator(".pill-warn")).to_have_text("+3.67")
        self.assertEqual(self.cells(rows.nth(1)),
                         ["EXT · E-1", "N", "Night operator", "56 kg", "120 kg", "46.67%", "0", "0%", "3%", "-3", "", ""])
        # 104.4 kg against 100: to the gramme, as the target is kept (read to the kilo, "104 kg" was 104.4% of 100).
        self.assertEqual(self.cells(rows.nth(2))[:6], ["WEAVE · L-17", "D", "Operator", "104.4 kg", "100 kg", "104.4%"])
        self.assertEqual(self.cells(rows.nth(3))[:6], ["WEAVE · L-17", "N", "Not recorded", "0 kg", "90 kg", "0%"])
        self.assertEqual(self.problems, [])

    def test_wastage_by_stage_in_kilogrammes_and_rupees(self):
        from apps.inventory.costing import to_paisa

        self.the_day()
        scrap = ProductionEntry.objects.get(quantity_scrapped=8)
        lost = to_paisa(scrap.unit_cost * 8)
        page = self.sign_in(self.person("Production Supervisor"), "/app/plant/wastage?start=2026-06-01&end=2026-06-01")
        tape = page.locator("tbody tr").filter(has_text="Tape extrusion")
        expect(tape).to_have_count(1)
        shown = self.cells(tape)
        self.assertEqual(shown[:7], ["Tape extrusion · EXT", "176", "8", "4.55%", "3%", "5.28", "2.72"])
        self.assertEqual(shown[7].replace(",", ""), f"{lost:.2f}")
        self.assertEqual(self.problems, [])

        page = self.sign_in(self.person("Quality Inspector"), "/app/plant/wastage?start=2026-06-01&end=2026-06-01",
                            page=self.new_page())
        tape = page.locator("tbody tr").filter(has_text="Tape extrusion")
        expect(tape).to_have_count(1)
        self.assertEqual(self.cells(tape), ["Tape extrusion · EXT", "176", "8", "4.55%", "3%", "5.28", "2.72"])
        expect(page.get_by_role("columnheader", name="Lost (₹)")).to_have_count(0)
        self.assertEqual(self.problems, [])
