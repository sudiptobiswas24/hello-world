"""
w3-gst: the e-invoice and the e-way bill through the GSP (the fake portal), and the GST figures and rates the law
sets from a day (L14), each driven as the person who does the work.

  S2: 100 kg at 150 to a Maharashtra buyer, 15,000.00 with CGST and SGST of 1,350.00 each, 17,700.00. The GST
  Officer registers it; the portal refuses first (code 2172), said in words and kept below; registered next. Within
  24 hours the officer cancels the IRN on the portal (the AR Manager may not), and the AR Manager, who posts
  invoices, posts the full credit note of 17,700.00 that follows it (the officer may not): two people, as by hand.
  S1's e-way bill for 300 km, generated through the GSP, given another vehicle and cancelled.
"""

import datetime
import re
from decimal import Decimal

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.test import override_settings

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.gst.einvoice import EInvoice, prepare
from apps.gst.ewaybill import EwayBill
from apps.gst.ewaybill import prepare as prepare_eway
from apps.gst.figures import FigureKind, figure_on
from apps.gst.gsp import FAKE_PORTAL
from apps.gst.rates import GstRate
from apps.gst.tests_einvoice import EInvoiceTestCase

from .tests_browser import BrowserMixin


def refusals(problems):
    """The browser logs a refusal's 400 once; anything else it logged is a fault."""
    return [problem for problem in problems if "status of 400" in problem], \
        [problem for problem in problems if "status of 400" not in problem]


@override_settings(GSP={"provider": "fake"})
class ThroughTheGspInTheBrowserTests(BrowserMixin, EInvoiceTestCase, StaticLiveServerTestCase):
    # The e-invoice fixtures' invoice (s1() makes one), not BrowserMixin's of the same name, which comes first.
    invoice = EInvoiceTestCase.invoice

    def setUp(self):
        super().setUp()
        FAKE_PORTAL.reset()
        self.addCleanup(FAKE_PORTAL.reset)

    def test_registered_refused_then_accepted_cancelled_by_the_officer_and_credited_by_whoever_posts_invoices(self):
        invoice = self.invoice(self.mh, [(self.sack, "100", "150", "0", self.pair)])
        record = prepare(invoice)
        FAKE_PORTAL.will("generate_irn", ("refuse", [("2172", "Buyer GSTIN is not valid")]))
        path = f"/app/accounts/e-invoices/{record.pk}"
        officer = self.sign_in(self.login_for("GST Officer"), path)
        expect(officer.locator("main")).to_contain_text(invoice.number)
        expect(officer.locator("main")).to_contain_text("Not yet")
        officer.get_by_role("button", name="Register through the GSP").click()
        self.toast(officer, "Buyer GSTIN is not valid (code 2172)")
        # The refusal is kept on the record, and its panel shows it without a reload (O884).
        panel = officer.locator("section.related", has_text="What went to the portal")
        expect(panel.locator("tbody tr")).to_have_count(1)
        expect(panel.locator("tbody tr")).to_contain_text("Refused by the portal")
        expect(panel.locator("tbody tr")).to_contain_text("2172 Buyer GSTIN is not valid")
        officer.get_by_role("button", name="Register through the GSP").click()
        self.toast(officer, "Registered on the portal")
        record = EInvoice.objects.get(pk=record.pk)
        expect(officer.locator("main")).to_contain_text(record.irn)
        expect(officer.locator("main")).to_contain_text("Through the GSP")
        expect(panel.locator("tbody tr")).to_have_count(2)
        # Done through the GSP: the hand path is not offered.
        expect(officer.get_by_role("button", name="Record the portal's answer")).to_have_count(0)

        # The AR Manager, who posts invoices, is not offered the portal's cancellation: it is the officer's.
        receivables = self.sign_in(self.login_for("AR Manager"), path, page=self.new_page())
        expect(receivables.locator("main")).to_contain_text(record.irn)
        expect(receivables.get_by_role("button", name="Cancel the IRN through the GSP")).to_have_count(0)

        officer.get_by_role("button", name="Cancel the IRN through the GSP").click()
        form = officer.get_by_role("form", name="Cancel the IRN through the GSP")
        form.get_by_label("Why").select_option("2")
        form.get_by_label("Remarks").fill("Wrong rate")
        form.get_by_role("button", name="Cancel the IRN through the GSP").click()
        self.toast(officer, "Cancelled on the portal")
        expect(officer.locator("main")).to_contain_text("Cancelled on the portal")
        # The credit note is not the officer's to post.
        expect(officer.get_by_role("button", name="Post the credit note for the cancelled IRN")).to_have_count(0)
        self.assertIsNone(EInvoice.objects.get(pk=record.pk).cancellation_note)

        receivables.reload()
        receivables.get_by_role("button", name="Post the credit note for the cancelled IRN").click()
        self.toast(receivables, "Cancelled; the credit note is posted")
        expect(receivables.get_by_role("button", name="Post the credit note for the cancelled IRN")).to_have_count(0)
        expect(receivables.locator("main")).to_contain_text("Cancelled")
        record = EInvoice.objects.get(pk=record.pk)
        self.assertEqual((record.cancellation_note.total(), record.cancellation_note.invoice_date),
                         (Decimal("17700.00"), invoice.invoice_date))
        self.assertEqual(len(FAKE_PORTAL.made("cancel_irn")), 1)
        logged, faults = refusals(self.problems)
        self.assertEqual((len(logged), faults), (1, []), self.problems)

    def test_an_eway_bill_generated_given_another_vehicle_and_cancelled(self):
        bill = prepare_eway(self.s1(), vehicle_number="KA25AB1234", distance_km=300)
        path = f"/app/accounts/eway-bills/{bill.pk}"
        officer = self.sign_in(self.login_for("GST Officer"), path)
        expect(officer.locator("main")).to_contain_text("Not yet")
        officer.get_by_role("button", name="Generate through the GSP").click()
        self.toast(officer, "Generated on the portal")
        expect(officer.locator("main")).to_contain_text("181000000001")
        expect(officer.get_by_role("button", name="Record the number")).to_have_count(0)

        officer.get_by_role("button", name="Change the vehicle").click()
        form = officer.get_by_role("form", name="Change the vehicle")
        form.get_by_label("The vehicle now").fill("KA25CD5678")
        form.get_by_label("Why").select_option("1")
        form.get_by_label("Where the goods are now").fill("Belagavi")
        form.get_by_label("Its state code").fill("29")
        form.get_by_role("button", name="Change the vehicle").click()
        self.toast(officer, "The portal has the new vehicle")
        road = officer.locator("section.related", has_text="On the road")
        expect(road.locator("tbody tr")).to_have_count(1)
        expect(road.locator("tbody tr")).to_contain_text("Breakdown")
        expect(road.locator("tbody tr")).to_contain_text("KA25CD5678")
        self.assertEqual(EwayBill.objects.get(pk=bill.pk).vehicle_now(), "KA25CD5678")

        officer.get_by_role("button", name="Cancel through the GSP").click()
        form = officer.get_by_role("form", name="Cancel through the GSP")
        form.get_by_label("Why").select_option("3")
        form.get_by_label("Remarks").fill("Wrong vehicle")
        form.get_by_role("button", name="Cancel through the GSP").click()
        self.toast(officer, "Cancelled on the portal")
        expect(officer.get_by_role("button", name="Change the vehicle")).to_have_count(0)
        bill = EwayBill.objects.get(pk=bill.pk)
        self.assertEqual((bill.cancel_reason, bill.exchanges.count()), ("3", 3))
        self.assertEqual(self.problems, [])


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
