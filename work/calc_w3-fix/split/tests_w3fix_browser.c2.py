"""
Wave 3's fixes to manufacturing and stores, driven in the browser as the people who do the work.

- O822: the process engineer records a print design naming the customer's artwork in sales; its approval is read
  off the version the customer was last sent (v1, approved by R. Kulkarni on 01 Jun 2026). The supervisor reads
  designs and is offered no New.
"""

import re

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.web.tests_browser import BrowserMixin

from .tests_cylinders import approved_artwork
from .tests_tooling import ToolingTestCase
from .tooling import PrintDesign


def panel(page, title):
    return page.locator("section.related").filter(has=page.get_by_role("heading", name=title, exact=True))


class APrintDesignNamesTheCustomersArtworkTests(BrowserMixin, ToolingTestCase, StaticLiveServerTestCase):
    def test_the_engineer_names_the_artwork_and_reads_its_approval(self):
        artwork, _ = approved_artwork(self.customer, self.tape, "Ultratech 25 kg")
        page = self.sign_in(self.person("Process Engineer"), "/app/making/designs/new")
        page.get_by_label("Code").fill("UCL-25")
        page.get_by_label("Name", exact=True).fill("Ultratech 25 kg, 2 colour")
        page.get_by_role("combobox", name="Customer", exact=True).fill("Ultratech")
        page.get_by_role("option", name=re.compile("^C-UCL")).click()
        page.get_by_label("Colours").fill("2")
        page.get_by_role("combobox", name="Customer's artwork").fill("Ultratech")
        page.get_by_role("option", name=re.compile("^Ultratech 25 kg")).click()
        page.get_by_role("button", name="Create").click()
        expect(page.get_by_role("heading", name="UCL-25 · Ultratech 25 kg, 2 colour")).to_be_visible()
        expect(page.get_by_label("Approved", exact=True)).to_have_text("Yes, v1")
        expect(page.get_by_label("Approved on", exact=True)).to_have_text("01 Jun 2026")
        expect(page.get_by_label("Approved by", exact=True)).to_have_text("R. Kulkarni")
        design = PrintDesign.objects.get(code="UCL-25")
        self.assertEqual((design.artwork, design.is_approved()), (artwork, True))
        self.assertEqual(self.problems, [])

    def test_the_supervisor_reads_designs_and_is_offered_no_new(self):
        page = self.sign_in(self.person("Production Supervisor"), "/app/making/designs")
        expect(page.locator("tbody tr").filter(has_text="UCL-50")).to_contain_text("Ultratech 50 kg, 2 colour")
        expect(self.links(page, "New")).to_have_count(0)
        expect(page.get_by_role("button", name="New")).to_have_count(0)
        self.assertEqual(self.problems, [])
