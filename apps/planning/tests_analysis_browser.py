"""
O736, the run analytics in planning: the forecast against the orders that came in for it, and what a master schedule
week asks of each section.

- Forecast against orders (tests_forecast): 4,000 kg of fabric expected from 11 June, 3,000 sold for the 21st: 1,000
  not yet ordered and 75% accurate, as planned on 1 June.
- A master schedule week (tests_mps): 5,000 kg of fabric on a loom doing 60 kg an hour after an hour's setup needs
  5,060 minutes; a whole week ahead of a 24-hour loom has 10,080 free.
The planner reads both; the stores manager, who plans nothing, is offered neither.
"""

import datetime

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.utils import timezone

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.web.tests_browser import BrowserMixin

from .tests_forecast import ForecastTestCase
from .tests_mps import ScheduleTestCase


def cells(row):
    return [text.strip() for text in row.locator("td").all_inner_texts()]


def a_whole_week_ahead():
    """A Monday at least a week off whose week ends in the same month: no span across a month or year end."""
    day = timezone.localdate() + datetime.timedelta(days=7)
    day += datetime.timedelta(days=(7 - day.weekday()) % 7)
    while (day + datetime.timedelta(days=6)).month != day.month:
        day += datetime.timedelta(days=7)
    return day


class ForecastAgainstOrdersInTheBrowserTests(BrowserMixin, ForecastTestCase, StaticLiveServerTestCase):
    def test_the_planner_reads_how_near_the_forecast_was(self):
        self.forecast("4000")
        self.sell(self.fabric, "3000", self.day(20))
        page = self.sign_in(self.person("Production Planner"),
                            f"/app/production/forecast-coverage?item={self.fabric.pk}&warehouse={self.plant.pk}"
                            "&on=2026-06-01")
        row = page.locator("tbody tr:not(.skeleton)")
        expect(row).to_have_count(1)
        self.assertEqual(cells(row)[2:], ["4,000", "3,000", "1,000", "0", "75%"])
        self.assertEqual(self.problems, [])

    def test_the_stores_manager_plans_nothing(self):
        self.forecast("4000")
        page = self.sign_in(self.person("Stores Manager"),
                            f"/app/production/forecast-coverage?item={self.fabric.pk}&warehouse={self.plant.pk}"
                            "&on=2026-06-01")
        expect(page.get_by_role("heading", name="Not allowed")).to_be_visible()
        expect(page.locator("tbody tr:not(.skeleton)")).to_have_count(0)


class AWeeksRoughCutInTheBrowserTests(BrowserMixin, ScheduleTestCase, StaticLiveServerTestCase):
    def test_the_planner_reads_what_the_week_asks_of_the_loom(self):
        entry = self.entry(week=a_whole_week_ahead())
        page = self.sign_in(self.person("Production Planner"), f"/app/production/master-schedule/{entry.pk}")
        panel = page.locator("section.related").filter(
            has=page.get_by_role("heading", name="What the week asks of each section", exact=True))
        row = panel.locator("tbody tr").filter(has_text="LOOM-1")
        expect(row).to_have_count(1)
        self.assertEqual(cells(row), ["LOOM-1", "5,060", "10,080"])
        self.assertEqual(self.problems, [])
