"""
O736, the run analytics, continued: electricity drawn with nothing booked, and job work still out.

- Idle electricity (tests_energy's two September days): loom L-17's meter read 130 kWh across the night of the 1st
  with nothing booked, 1,105.00 at 8.50 a unit. The fitter reads it; the reading read off the wrong meter is voided
  and the night is no longer idle. The planner, who keeps no meters, is offered no such screen.
- Job work still out (tests_jobwork): 300 of fabric sent for coating on 1 June 2025 is due back by 1 June 2026, so on
  the 2nd it is overdue; when the 300 comes back it is out no longer. The stores manager reads it; the planner cannot.
- The standard against the shelf (tests_costing): virgin polymer standing at 80 in a version while the shelf holds it
  at 100 has drifted 20.00, 25%. The controller, who keeps the standards, reads it; the floor supervisor does not.
- Why tape costs what it does in that version once rolled up (virgin 100, regrind 60, filler 30, colour 200):
  91.71134 a kilo, virgin 0.773196 kg of it at 100, 77.319588, 84.31% of the whole; nothing beneath the bought
  polymer.
- Fabric in metres (tests_rolls): two rolls of 1,000 m on the shelf, 2,000 m; 52.2 kg of the first cut, 1,500 m.
  The supervisor reads it; the planner, who reads no rolls, is refused.
"""

import datetime

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.web.tests_browser import BrowserMixin

from .tests_costing import CostingTestCase
from .tests_energy import EnergyTestCase
from .tests_rolls import RollTestCase
from .tests_jobwork import JobWorkTestCase


def cells(row):
    return [text.strip() for text in row.locator("td").all_inner_texts()]


class IdleElectricityInTheBrowserTests(BrowserMixin, EnergyTestCase, StaticLiveServerTestCase):
    def test_the_fitter_reads_the_idle_night_and_a_wrong_reading_voided_takes_it_off(self):
        self.the_two_days()
        page = self.sign_in(self.person("Maintenance"), "/app/plant/idle-energy?start=2026-09-01&end=2026-09-30")
        row = page.locator("tbody tr").filter(has_text="EM-L17")
        expect(row).to_have_count(1)
        shown = cells(row)
        self.assertEqual((shown[0], shown[2:]), ("EM-L17", ["01 Sep 2026", "N", "130", "1,105.00"]))
        self.middle.void("Read off the wrong meter")
        page.reload()
        expect(page.get_by_text("Every unit in these days went to a run.")).to_be_visible()
        self.assertEqual(self.problems, [])

    def test_the_planner_keeps_no_meters(self):
        self.the_two_days()
        page = self.sign_in(self.person("Production Planner"), "/app/plant/idle-energy?start=2026-09-01&end=2026-09-30")
        expect(page.get_by_role("heading", name="Not allowed")).to_be_visible()
        expect(page.get_by_text("EM-L17")).to_have_count(0)


class JobWorkStillOutInTheBrowserTests(BrowserMixin, JobWorkTestCase, StaticLiveServerTestCase):
    def test_the_stores_manager_reads_what_is_overdue_and_it_goes_when_it_comes_back(self):
        challan = self.challan("300", day=datetime.date(2025, 6, 1))
        page = self.sign_in(self.person("Stores Manager"), "/app/production/still-out?as_of=2026-06-02")
        row = page.locator("tbody tr").filter(has_text=challan.number)
        expect(row).to_have_count(1)
        self.assertEqual(cells(row)[2:], ["Laminator", "Woven fabric for coating", "300", "01 Jun 2026"])
        expect(row.locator(".pill-warn")).to_have_text("01 Jun 2026")
        self.back(self.lamination, "300", "600")
        page.reload()
        expect(page.get_by_text("Nothing is out with a job worker on that day.")).to_be_visible()
        self.assertEqual(self.problems, [])

    def test_the_planner_does_not_read_the_challans(self):
        challan = self.challan("300", day=datetime.date(2025, 6, 1))
        page = self.sign_in(self.person("Production Planner"), "/app/production/still-out?as_of=2026-06-02")
        expect(page.get_by_role("heading", name="Not allowed")).to_be_visible()
        expect(page.get_by_text(challan.number)).to_have_count(0)


class StandardAgainstTheShelfInTheBrowserTests(BrowserMixin, CostingTestCase, StaticLiveServerTestCase):
    def test_the_controller_reads_where_the_standard_has_drifted(self):
        version = self.version(prices={self.virgin: "80"})
        page = self.sign_in(self.person("Controller"), f"/app/making/cost-versions/{version.pk}")
        panel = page.locator("section.related").filter(
            has=page.get_by_role("heading", name="Standard against the shelf", exact=True))
        row = panel.locator("tbody tr").filter(has_text="PP-RAFFIA")
        expect(row).to_have_count(1)
        self.assertEqual(cells(row), ["PP-RAFFIA", "80.00", "100.00", "20.00", "25%"])
        self.assertEqual(self.problems, [])

    def test_the_controller_reads_why_tape_costs_what_it_does(self):
        version = self.version()
        version.roll_up([self.tape])
        page = self.sign_in(self.person("Controller"),
                            f"/app/making/why-it-costs?version={version.pk}&item={self.tape.pk}")
        virgin = page.locator("tbody tr").filter(has_text="PP-RAFFIA")
        expect(virgin).to_have_count(1)
        self.assertEqual(cells(virgin), ["PP-RAFFIA", "0.773196", "100.00", "77.319588", "84.31%"])
        expect(page.get_by_role("note")).to_contain_text("TAPE-1000: 91.71134 a unit (material 93.195876, conversion 0.00, less 1.484536 of by-product)")
        page.goto(f"{self.live_server_url}/app/making/why-it-costs?version={version.pk}&item={self.virgin.pk}")
        expect(page.get_by_role("note")).to_contain_text("PP-RAFFIA is bought")
        self.assertEqual(self.problems, [])

    def test_the_floor_does_not_read_the_standards(self):
        version = self.version(prices={self.virgin: "80"})
        page = self.sign_in(self.person("Production Supervisor"), f"/app/making/cost-versions/{version.pk}")
        expect(page.get_by_role("heading", name="Not allowed")).to_be_visible()
        expect(page.get_by_text("Standard against the shelf")).to_have_count(0)


class FabricInMetresInTheBrowserTests(BrowserMixin, RollTestCase, StaticLiveServerTestCase):
    def test_the_supervisor_reads_the_metres_and_a_cut_takes_them_off(self):
        first = self.roll(code="R-1", weight="104.400", stock="104.400")
        self.roll(code="R-2", weight="110.000", stock="110.000")
        path = f"/app/production/fabric-metres?item={self.fabric.pk}&warehouse={self.plant.pk}"
        page = self.sign_in(self.person("Production Supervisor"), path)
        expect(page.get_by_role("note")).to_have_text("2,000 m on the shelf")
        self.assertEqual(cells(page.locator("tbody tr").filter(has_text="R-1")), ["R-1", "104.4", "1,000"])
        self.stock(self.fabric, "-52.200", "95", lot=first.lot)
        page.reload()
        expect(page.get_by_role("note")).to_have_text("1,500 m on the shelf")
        self.assertEqual(cells(page.locator("tbody tr").filter(has_text="R-1")), ["R-1", "52.2", "500"])
        self.assertEqual(self.problems, [])

    def test_the_planner_reads_no_rolls(self):
        self.roll(code="R-1", weight="104.400", stock="104.400")
        page = self.sign_in(self.person("Production Planner"),
                            f"/app/production/fabric-metres?item={self.fabric.pk}&warehouse={self.plant.pk}")
        expect(page.get_by_role("heading", name="Not allowed")).to_be_visible()
        expect(page.locator("tbody tr:not(.skeleton)")).to_have_count(0)

