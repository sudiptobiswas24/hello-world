"""
What a customer may be told by WhatsApp that is worked out rather than stored (apps/portal/told.py), and the fourth
template the plant sends: dispatched, with its e-way bill, once the e-way bill's number is recorded. Scenario H10 in
calc_w3-portal/whatsapp_scenarios.py.
"""

import datetime

from django.contrib.contenttypes.models import ContentType
from django.test import override_settings
from django.utils import timezone

from apps.core import rules
from apps.core.models import Contact
from apps.core.rules import Rule, RuleRun
from apps.core.whatsapp import Fake, How, WhatsAppMessage, WhatsAppOptIn, WhatsAppTemplate, fill
from apps.gst.ewaybill import EwayBill
from apps.gst.ewaybill import prepare as prepare_eway
from apps.gst.tests_einvoice import EInvoiceTestCase


@override_settings(WHATSAPP_PROVIDER="fake")
class DispatchedTests(EInvoiceTestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        rules.forget_watched(known=set())

    def setUp(self):
        super().setUp()
        Fake.reset()
        buyer = Contact.objects.create(party=self.ka, first_name="Ravi", last_name="Kulkarni", mobile="99001 12345")
        WhatsAppOptIn.objects.create(contact=buyer, mobile=buyer.mobile, given_on=datetime.date(2026, 9, 1),
                                     how=How.CALL, evidence="Call of 1 September, noted in the CRM")
        template = WhatsAppTemplate.objects.create(
            name="dispatched", purpose="Dispatched",
            body="Your goods on invoice {{1}} have left under e-way bill {{2}}, vehicle {{3}}.")
        self.rule = Rule.objects.create(
            name="Dispatched on WhatsApp", model=ContentType.objects.get_for_model(EwayBill), event="changed",
            field="number", action="whatsapp", whatsapp_template=template, whatsapp_to="invoice__customer",
            whatsapp_params=["invoice__number", "number", "vehicle_number"])

    def test_h10_dispatched_goes_once_the_eway_bills_number_is_recorded_not_before(self):
        invoice = self.s1()
        with self.captureOnCommitCallbacks(execute=True):
            bill = prepare_eway(invoice, vehicle_number="ka 25-ab 1234", distance_km=560)
        # Prepared, it has no number yet: nothing has left, nothing is said.
        self.assertEqual((WhatsAppMessage.objects.count(), Fake.outbox), (0, []))
        with self.captureOnCommitCallbacks(execute=True):
            EwayBill.objects.get(pk=bill.pk).record("123456789012", timezone.now())
        message = WhatsAppMessage.objects.get()
        self.assertEqual((message.parameters, message.to_number, message.status),
                         ([invoice.number, "123456789012", "KA25AB1234"], "919900112345", "accepted"))
        self.assertEqual(message.said, f"Your goods on invoice {invoice.number} have left under e-way bill "
                                       "123456789012, vehicle KA25AB1234.")
        self.assertEqual(RuleRun.objects.get(rule=self.rule).done, True)

    def test_the_figures_an_invoice_offers_are_worked_out_from_it_as_it_stands(self):
        invoice = self.s1()
        # calc H10: 1,22,500.00 + IGST 22,050.00 + freight 3,540.00 = 1,48,090.00, none of it paid.
        self.assertEqual([fill(invoice, key) for key in ("total", "amount_due", "eway_bill")],
                         ["1,48,090.00", "1,48,090.00", "-"])
        bill = prepare_eway(invoice, vehicle_number="KA25AB1234", distance_km=560)
        self.assertEqual(fill(invoice, "eway_bill"), "-")  # prepared, never generated
        EwayBill.objects.get(pk=bill.pk).record("123456789012", timezone.now())
        self.assertEqual(fill(invoice, "eway_bill"), "123456789012")
