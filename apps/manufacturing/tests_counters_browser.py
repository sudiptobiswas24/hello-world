"""
L25 in the browser (calc_w2-mfg/l25_counters.py): L-17's counter bridge posted 1,000,000 and then 1,050,000 picks,
which the run on the loom counts as 127 m and 13.333 kg. The Production Supervisor reads the machine counters and the
run's counted output, records the counter replaced and reset to nought, and voids the reset entered on the wrong
loom. The Process Engineer reads and records nothing.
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

from .counters import CounterReading, latest, post_reading
from .tests_station import StationTestCase


class MachineCountersInTheBrowserTests(BrowserMixin, StationTestCase, StaticLiveServerTestCase):
    def setUp(self):
        super().setUp()
        post_reading("L-17", "picks", "1000000")
        self.counted = post_reading("L-17", "picks", "1050000")

    def test_the_supervisor_reads_the_counters_resets_one_and_voids_the_reset(self):
        page = self.sign_in(self.person("Production Supervisor"), "/app/plant/machine-counters")
        row = page.locator("tbody tr").filter(has_text="L-17")
        expect(row).to_contain_text("10,50,000")  # grouped the Indian way, as every figure on the screens
        expect(row).to_contain_text("50,000")
        expect(row).to_contain_text(self.run.number)

        page.goto(f"{self.live_server_url}/app/production/work-orders/{self.run.pk}")
        counted = page.locator("section.related").filter(
            has=page.get_by_role("heading", name="Counted at the machines", exact=True))
        # The row, not the skeleton the table draws while it asks: wait for what only the reading shows.
        expect(counted.locator("tbody tr")).to_have_count(1)
        expect(counted.locator("tbody tr")).to_contain_text("50,000 picks")
        self.assertEqual([cell.strip() for cell in counted.locator("tbody tr td").all_inner_texts()][1:],
                         ["L-17", "50,000 picks", "127", "13.333"])
        against = page.locator("section.related").filter(
            has=page.get_by_role("heading", name="Counted against booked", exact=True))
        expect(against.locator("tbody tr")).to_contain_text("13.333")  # the row, not the skeleton
        self.assertEqual([cell.strip() for cell in against.locator("tbody tr td").all_inner_texts()],
                         ["1", "127", "13.333", "0 kg", "13.333"])

        page.goto(f"{self.live_server_url}/app/plant/counter-readings/new")
        page.get_by_label("Machine").select_option(label="L-17 · ")
        page.get_by_label("Counter").select_option(label="Loom picks")
        page.get_by_label("Reads now").fill("0")
        page.get_by_label("Why it starts again").fill("Counter replaced after the sensor failed")
        page.get_by_role("button", name="Create").click()
        expect(page.get_by_role("heading", name="L-17 reset to 0")).to_be_visible()
        reset = latest(self.l17, "picks")
        self.assertEqual((reset.is_reset, reset.reason), (True, "Counter replaced after the sensor failed"))
        self.assertEqual(post_reading("L-17", "picks", "30000").moved, 30000)

        # The reset was the other loom's: the reading after it goes first, then the reset.
        page.get_by_role("button", name="Void", exact=True).click()
        form = page.get_by_role("form", name="Void")
        form.get_by_label("Why").fill("Entered on the wrong loom")
        form.get_by_role("button", name="Void").click()
        expect(page.get_by_text(re.compile("came after it and counts from it"))).to_be_visible()
        self.assertEqual(len(self.problems), 1)
        self.problems.clear()  # the refusal is the point here
        latest(self.l17, "picks").void("Posted after a reset on the wrong loom")
        page.reload()
        page.get_by_role("button", name="Void", exact=True).click()
        form = page.get_by_role("form", name="Void")
        form.get_by_label("Why").fill("Entered on the wrong loom")
        form.get_by_role("button", name="Void").click()
        self.toast(page, "Voided")
        expect(page.get_by_label("Why voided")).to_have_text("Entered on the wrong loom")
        self.assertEqual(latest(self.l17, "picks").pk, self.counted.pk)
        self.assertEqual(self.problems, [])

    def test_a_reading_held_through_an_outage_shows_when_the_counter_showed_it(self):
        # Found driving the demo plant: the screens showed only when a reading arrived. A bridge out of touch from
        # 06:10 posts its held readings together at 09:40, and each read "09:40", though which run a reading counts
        # for is decided by when the counter showed it (O813). Fixed here as the bridge would have sent them.
        shown = datetime.datetime(2026, 6, 1, 6, 10, tzinfo=datetime.timezone.utc)
        arrived = shown + datetime.timedelta(hours=3, minutes=30)
        CounterReading.objects.filter(pk=self.counted.previous_id).update(
            taken_at=shown - datetime.timedelta(hours=1), read_at=arrived)
        CounterReading.objects.filter(pk=self.counted.pk).update(taken_at=shown, read_at=arrived)

        def plant(moment):
            return timezone.localtime(moment).strftime("%d %b %Y, %H:%M")

        page = self.sign_in(self.person("Production Supervisor"), "/app/plant/machine-counters")
        row = page.locator("tbody tr").filter(has_text="L-17")
        expect(row).to_contain_text(plant(shown))
        expect(row).not_to_contain_text(plant(arrived))
        page.goto(f"{self.live_server_url}/app/plant/counter-readings")
        expect(page.locator("tbody tr").filter(has_text="10,50,000")).to_contain_text(plant(shown))
        page.goto(f"{self.live_server_url}/app/plant/counter-readings/{self.counted.pk}")
        expect(page.get_by_label("Counter showed")).to_have_text(plant(shown))
        expect(page.get_by_label("Received")).to_have_text(plant(arrived))
        self.assertEqual(self.problems, [])

    def test_the_engineer_reads_the_counters_and_records_nothing(self):
        page = self.sign_in(self.person("Process Engineer"), "/app/plant/counter-readings")
        expect(page.locator("tbody tr").filter(has_text="10,50,000")).to_have_count(1)
        expect(self.links(page, "New")).to_have_count(0)
        page.goto(f"{self.live_server_url}/app/plant/counter-readings/{self.counted.pk}")
        expect(page.get_by_role("heading", name="L-17 read 10,50,000")).to_be_visible()
        expect(page.get_by_label("Kilogrammes")).to_have_text("13.333")
        expect(page.get_by_role("button", name="Void")).to_have_count(0)
        self.assertEqual(CounterReading.objects.filter(voided_at__isnull=False).count(), 0)
        self.assertEqual(self.problems, [])
