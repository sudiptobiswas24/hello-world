"""
The equipment register in the browser (L11): the fitters' office enters L-17 with its maker's serial, vendor and a
warranty ending in 19 days, attaches its warranty card, finds it under Warranties ending, and retires the old
extruder. The supervisor reads the register and can change nothing.
"""

import datetime
import re

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.utils import timezone

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.core.attachments import attachments_of
from apps.web.tests_browser import BrowserMixin

from .equipment import Equipment
from .tests_equipment import RegisterTestCase


class TheRegisterInTheBrowserTests(BrowserMixin, RegisterTestCase, StaticLiveServerTestCase):
    def test_maintenance_enters_a_loom_attaches_its_card_and_retires_the_old_extruder(self):
        today = timezone.localdate()
        old = Equipment.objects.create(code="EQ-EXT-OLD", name="Old tape line", maker="JP",
                                       warranty_until=datetime.date(2024, 3, 31))
        page = self.sign_in(self.person("Maintenance"), "/app/plant/equipment/new")
        page.get_by_label("Tag").fill("EQ-L17")
        page.get_by_label("What it is").fill("Circular loom")
        page.get_by_label("Machine").select_option(label="L-17 · ")
        page.get_by_label("Maker").fill("Lohia")
        page.get_by_label("Serial number").fill("LS-4417")
        page.get_by_role("combobox", name="Bought from").fill("Lohia")
        page.get_by_role("option", name=re.compile("^V-LOHIA")).click()
        page.get_by_label("Bought on").fill(str(today - datetime.timedelta(days=400)))
        page.get_by_label("Warranty to").fill(str(today + datetime.timedelta(days=19)))
        page.get_by_label("Warranty covers").fill("Parts and labour")
        page.get_by_role("button", name="Create").click()
        expect(page.get_by_role("heading", name="EQ-L17 · Circular loom")).to_be_visible()
        expect(page.get_by_text("Warranty ending", exact=True)).to_be_visible()
        expect(page.get_by_label("Warranty today")).to_have_text(
            f"Under warranty with Lohia Corp until {(today + datetime.timedelta(days=19)):%d %b %Y}.")
        loom = Equipment.objects.get(code="EQ-L17")
        self.assertEqual((loom.machine, loom.vendor, loom.serial_number), (self.l17, self.vendor, "LS-4417"))

        papers = page.get_by_role("region", name="Attachments")
        papers.locator("input[type=file]").set_input_files({
            "name": "warranty-card.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.4 card"})
        expect(papers.get_by_role("link", name="warranty-card.pdf")).to_be_visible()
        self.assertEqual([row.name for row in attachments_of(Equipment, loom.pk)], ["warranty-card.pdf"])

        page.goto(f"{self.live_server_url}/app/plant/warranties")
        row = page.locator("tbody tr").filter(has_text="EQ-L17")
        expect(row).to_contain_text("Lohia Corp")
        expect(row).to_contain_text("19")
        expect(page.locator("tbody tr").filter(has_text="EQ-EXT-OLD")).to_have_count(0)

        page.goto(f"{self.live_server_url}/app/plant/equipment/{old.pk}")
        expect(page.get_by_role("heading", name="EQ-EXT-OLD · Old tape line")).to_be_visible()
        page.get_by_label("In use").uncheck()
        page.get_by_role("button", name="Save").click()
        expect(page.get_by_text("Retired", exact=True)).to_be_visible()
        old.refresh_from_db()
        self.assertFalse(old.is_active)
        self.assertEqual(self.problems, [])

    def test_the_supervisor_reads_the_register_and_changes_nothing(self):
        Equipment.objects.create(code="EQ-L17", name="Circular loom", machine=self.l17, maker="Lohia",
                                 serial_number="LS-4417", vendor=self.vendor)
        page = self.sign_in(self.person("Production Supervisor"), "/app/plant/equipment")
        row = page.locator("tbody tr").filter(has_text="EQ-L17")
        expect(row).to_contain_text("LS-4417")
        expect(row).to_contain_text("Lohia Corp")
        expect(self.links(page, "New")).to_have_count(0)
        row.click()
        expect(page.get_by_role("heading", name="EQ-L17 · Circular loom")).to_be_visible()
        expect(page.get_by_role("button", name="Save")).to_have_count(0)
        expect(page.get_by_role("button", name="Delete")).to_have_count(0)
        self.assertEqual(self.problems, [])
