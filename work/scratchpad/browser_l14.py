"""
w3-gst: the GST figures and rates the law sets from a day (L14), kept and confirmed by the Controller and read by
the GST Officer, who cannot confirm them.
"""

import datetime
import re

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.gst.figures import FigureKind, figure_on
from apps.gst.rates import GstRate
from apps.gst.tests_einvoice import EInvoiceTestCase

from .tests_browser import BrowserMixin


class DatedGstRatesInTheBrowserTests(BrowserMixin, EInvoiceTestCase, StaticLiveServerTestCase):
    def test_the_controller_keeps_and_confirms_a_rate_and_the_officer_reads_it(self):
        figure_on(FigureKind.INTEREST, datetime.date(2026, 9, 10))  # the carried figures, as the migration leaves them
        controller = self.sign_in(self.login_for("Controller"), "/app/settings/gst-figures")
        expect(controller.locator("tbody tr", has_text="Interest on tax paid late")).to_contain_text("18")

        controller.goto(f"{self.live_server_url}/app/settings/gst-rates/new")
        controller.get_by_label("HSN").fill("6305")
        controller.get_by_label("Goods").fill("Sacks and bags for packing goods")
        controller.get_by_label("Applies from").fill("2027-04-01")
        controller.get_by_label("Rate %").fill("5")
        controller.get_by_label("Authority").fill("Notification 1/2017-CT(R), as amended")
        controller.get_by_role("button", name="Create", exact=True).click()
        controller.wait_for_url(re.compile(r"/settings/gst-rates/\d+$"))
        expect(controller.locator("main")).to_contain_text("To confirm")
        rate = GstRate.objects.get(hsn="6305")
        self.assertIsNone(rate.confirmed_on)

        officer = self.sign_in(self.login_for("GST Officer"), f"/app/settings/gst-rates/{rate.pk}", page=self.new_page())
        expect(officer.locator("main")).to_contain_text("To confirm")
        expect(officer.get_by_role("button", name="Confirm")).to_have_count(0)

        controller.get_by_role("button", name="Confirm").click()
        expect(controller.get_by_role("button", name="Confirm")).to_have_count(0)
        rate.refresh_from_db()
        self.assertIsNotNone(rate.confirmed_on)
        # Nothing was registered at it: it is deleted, which restores what stood before.
        with self.answering(controller, ""):
            controller.get_by_role("button", name="Delete").click()
            controller.wait_for_url(f"{self.live_server_url}/app/settings/gst-rates")
        self.assertFalse(GstRate.objects.filter(pk=rate.pk).exists())
        self.assertEqual(self.problems, [])
