"""
The GSP adapter (gst.gsp, gst.portal), against the fake portal. Figures from calc_w3-gst/scenarios.py:

  S2, 100 kg at 150 to a Maharashtra buyer: 15,000.00, CGST and SGST 1,350.00 each, 17,700.00; registered at
  10 Sep 2026 12:00, cancelled within 24 hours: a credit note of 17,700.00 on the invoice's own date.
  The worst case: the first generation times out after the portal accepted it. The next try asks by the
  document, finds that IRN and keeps it: three calls at most, one IRN.
  S1's e-way bill, generated 10 Sep 11:30 for 300 km: two days, valid to 12 Sep 23:59:59 (Rule 138(10)).
  Extended within 8 hours either side of that: 9 hours before is refused, at 20:00 on the 12th for 150 km more,
  valid to 13 Sep 23:59:59.

Refusals first; then the forward path, the reverse (cancelling) and the retries.
"""

import datetime
import json
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core import serializers
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.sales.models import Invoice

from . import gsp
from .einvoice import EInvoice, prepare
from .ewaybill import EwayBill
from .ewaybill import prepare as prepare_eway
from .gsp import FAKE_PORTAL, NicJsonProvider, PortalTimeout
from .portal import Outcome, PortalExchange, cancel_eway_bill, cancel_einvoice, extend_eway_bill, generate_eway_bill
from .portal import register_einvoice, update_vehicle
from .tests import D
from .tests_einvoice import IRN, EInvoiceTestCase, signed_qr

IST = gsp.IST


def local(*parts):
    """A moment at the plant (settings.TIME_ZONE): the Rule's day ends at the plant's midnight, UTC or Kolkata."""
    return timezone.make_aware(datetime.datetime(*parts))


NOON = local(2026, 9, 10, 12, 0)


def at(moment):
    """The clock at `moment`, for the code and the fake portal alike."""
    return mock.patch("django.utils.timezone.now", return_value=moment)


@override_settings(GSP={"provider": "fake"})
class GspTestCase(EInvoiceTestCase):
    def setUp(self):
        super().setUp()
        FAKE_PORTAL.reset()
        self.addCleanup(FAKE_PORTAL.reset)

    def s2(self):
        return self.invoice(self.mh, [(self.sack, "100", "150", "0", self.pair)])

    def outcomes(self, record):
        return [(row.operation, row.outcome) for row in record.exchanges.order_by("sent_at", "pk")]


class RefusalTests(GspTestCase):
    def test_no_gsp_set_up_leaves_the_hand_path(self):
        record = prepare(self.s2())
        with override_settings(GSP={}), mock.patch.dict("os.environ", {"ERP_GSP_PROVIDER": ""}):
            with self.assertRaisesMessage(ValidationError, "No GSP is set up, so nothing is sent from here"):
                register_einvoice(record)
        self.assertFalse(PortalExchange.objects.exists())

    def test_the_fake_portal_never_runs_in_production(self):
        record = prepare(self.s2())
        with override_settings(PRODUCTION=True):
            with self.assertRaisesMessage(ValidationError, "never runs in production"):
                register_einvoice(record)

    def test_a_refusal_is_kept_with_its_codes_and_said_in_words(self):
        record = prepare(self.s2())
        FAKE_PORTAL.will("generate_irn", ("refuse", [("2172", "Buyer GSTIN is not valid")]))
        with at(NOON), self.assertRaisesMessage(
                ValidationError, "The portal refused to register it: Buyer GSTIN is not valid (code 2172)."):
            register_einvoice(record)
        (exchange,) = record.exchanges.all()
        self.assertEqual((exchange.outcome, exchange.codes, exchange.request["DocDtls"]["No"]),
                         (Outcome.REFUSED, [{"code": "2172", "message": "Buyer GSTIN is not valid"}],
                          record.invoice.number))
        self.assertIn("Correct what it names and register again", exchange.words)
        self.assertEqual(EInvoice.objects.get(pk=record.pk).irn, "")
        # Refused, not unanswered: the payload may be corrected, and the next try generates.
        prepare(Invoice.objects.get(pk=record.invoice_id))
        with at(NOON):
            done = register_einvoice(record)
        self.assertEqual(len(done.irn), 64)
        self.assertEqual(self.outcomes(done), [("generate_irn", "refused"), ("generate_irn", "accepted")])

    def test_done_by_hand_it_is_not_sent_through_the_gsp(self):
        record = self.registered(self.s2())
        with self.assertRaisesMessage(ValidationError, "is already registered as"):
            register_einvoice(record)
        with self.assertRaisesMessage(ValidationError, "was done by hand on the portal, so it is not cancelled "
                                                       "through the GSP"):
            cancel_einvoice(record, "2", "Wrong rate")
        self.assertEqual(FAKE_PORTAL.calls, [])

    def test_sent_through_the_gsp_it_is_not_recorded_by_hand(self):
        record = prepare(self.s2())
        FAKE_PORTAL.will("generate_irn", "timeout")
        with at(NOON), self.assertRaisesMessage(ValidationError, "did not answer in time"):
            register_einvoice(record)
        record = EInvoice.objects.get(pk=record.pk)
        with self.assertRaisesMessage(ValidationError, "went to the portal through the GSP, so it is not recorded "
                                                       "by hand"):
            record.record(IRN, "112610000000001", NOON, signed_qr(Irn=IRN))
        with self.assertRaisesMessage(ValidationError, "is not built again until the portal is asked"):
            prepare(record.invoice)
        with self.assertRaisesMessage(ValidationError, "kept with what the portal answered"):
            record.delete()

    def test_one_in_flight_refuses_the_next_click(self):
        record = prepare(self.s2())
        with at(NOON):
            PortalExchange.objects.create(einvoice=record, operation="generate_irn", provider="fake",
                                          request={}, outcome=Outcome.SENT, sent_at=NOON)
            with self.assertRaisesMessage(ValidationError, "is not answered yet"):
                register_einvoice(record)
        self.assertEqual(FAKE_PORTAL.calls, [])

    def test_cancelling_past_the_portals_24_hours_is_refused_before_anything_is_sent(self):
        with at(NOON):
            record = register_einvoice(prepare(self.s2()))
        with at(NOON + datetime.timedelta(hours=24, minutes=1)), self.assertRaisesMessage(
                ValidationError, "more than 24 hours ago; the portal no longer cancels it. Correct the invoice with "
                                 "a credit note instead."):
            cancel_einvoice(record, "2", "Wrong rate")
        self.assertEqual(FAKE_PORTAL.made("cancel_irn"), [])
        self.assertIsNone(EInvoice.objects.get(pk=record.pk).cancelled_at)


class NeverTwoIrnsTests(GspTestCase):
    def test_the_worst_case_accepted_and_the_answer_lost(self):
        record = prepare(self.s2())
        FAKE_PORTAL.will("generate_irn", "accept_then_timeout")
        with at(NOON), self.assertRaisesMessage(ValidationError, "It may have acted all the same"):
            register_einvoice(record)
        self.assertEqual(EInvoice.objects.get(pk=record.pk).irn, "")
        (held,) = FAKE_PORTAL.irns.values()
        with at(NOON + datetime.timedelta(minutes=2)):
            done = register_einvoice(record)
        self.assertEqual((done.irn, done.ack_number), (held["irn"], held["ack_number"]))
        self.assertEqual(len(FAKE_PORTAL.irns), 1)
        self.assertEqual(len(FAKE_PORTAL.made("generate_irn")), 1)
        self.assertEqual(self.outcomes(done), [("generate_irn", "timed_out"), ("irn_by_document", "found")])
        self.assertEqual(done.irn, gsp.irn_of(self.settings.gstin, datetime.date(2026, 9, 10), "INV",
                                              done.invoice.number))

    def test_timed_out_before_the_portal_had_it(self):
        record = prepare(self.s2())
        FAKE_PORTAL.will("generate_irn", "timeout")
        with at(NOON), self.assertRaises(ValidationError):
            register_einvoice(record)
        with at(NOON + datetime.timedelta(minutes=2)):
            done = register_einvoice(record)
        self.assertEqual(self.outcomes(done), [("generate_irn", "timed_out"), ("irn_by_document", "not_found"),
                                               ("generate_irn", "accepted")])
        self.assertEqual(len(FAKE_PORTAL.irns), 1)

    def test_the_question_times_out_too_and_is_asked_again(self):
        record = prepare(self.s2())
        FAKE_PORTAL.will("generate_irn", "accept_then_timeout")
        FAKE_PORTAL.will("irn_by_document", "timeout")
        for minutes in (0, 2):
            with at(NOON + datetime.timedelta(minutes=minutes)), self.assertRaises(ValidationError):
                register_einvoice(record)
        with at(NOON + datetime.timedelta(minutes=4)):
            done = register_einvoice(record)
        self.assertEqual([operation for operation, _ in self.outcomes(done)],
                         ["generate_irn", "irn_by_document", "irn_by_document"])
        self.assertEqual(len(FAKE_PORTAL.made("generate_irn")), 1)

    def test_a_send_that_never_came_back_is_asked_about_not_resent(self):
        record = prepare(self.s2())
        with at(NOON):
            PortalExchange.objects.create(einvoice=record, operation="generate_irn", provider="fake",
                                          request={}, outcome=Outcome.SENT, sent_at=NOON)
        with at(NOON + datetime.timedelta(minutes=6)):
            done = register_einvoice(record)
        self.assertEqual(self.outcomes(done), [("generate_irn", "lost"), ("irn_by_document", "not_found"),
                                               ("generate_irn", "accepted")])

    def test_held_already_on_the_portal_the_duplicate_is_asked_for(self):
        record = prepare(self.s2())
        with at(NOON):
            gsp.FakeProvider().generate_irn(record.payload)  # registered on the portal some other way
            FAKE_PORTAL.calls.clear()
            done = register_einvoice(record)
        self.assertEqual(self.outcomes(done), [("generate_irn", "refused"), ("irn_by_document", "found")])
        self.assertEqual(len(FAKE_PORTAL.irns), 1)

    def test_an_answer_that_is_another_documents_is_not_kept(self):
        record = prepare(self.s2())
        with at(NOON):
            other = dict(record.payload, ValDtls=dict(record.payload["ValDtls"], TotInvVal=1.0))
            gsp.FakeProvider().generate_irn(other)
            FAKE_PORTAL.calls.clear()
            with self.assertRaisesMessage(ValidationError, "it is not kept here: The signed QR code says the invoice "
                                                           "is worth 1.0, not 17700.0."):
                register_einvoice(record)
        self.assertEqual(EInvoice.objects.get(pk=record.pk).irn, "")
        self.assertEqual(self.outcomes(record), [("generate_irn", "refused"), ("irn_by_document", "not_kept")])
        self.assertEqual(len(FAKE_PORTAL.irns), 1)


class CancelledThroughTheGspTests(GspTestCase):
    def test_within_24_hours_the_books_follow_by_a_full_credit_note(self):
        invoice = self.s2()
        with at(NOON):
            record = register_einvoice(prepare(invoice))
        with at(NOON + datetime.timedelta(hours=23)):
            done = cancel_einvoice(record, "2", "Wrong rate")
        self.assertEqual(done.cancelled_at, NOON + datetime.timedelta(hours=23))
        note = done.cancellation_note
        self.assertEqual((note.total(), note.invoice_date), (D("17700.00"), invoice.invoice_date))
        self.assertEqual(done.cancel_payload, {"Irn": done.irn, "CnlRsn": "2", "CnlRem": "Wrong rate"})
        self.assertEqual(self.outcomes(done), [("generate_irn", "accepted"), ("cancel_irn", "accepted")])
        with self.assertRaisesMessage(ValidationError, "IRN was cancelled on"):
            cancel_einvoice(done, "2", "Again")

    def test_a_cancellation_whose_answer_was_lost_is_asked_about_and_followed(self):
        with at(NOON):
            record = register_einvoice(prepare(self.s2()))
        FAKE_PORTAL.will("cancel_irn", "accept_then_timeout")
        with at(NOON + datetime.timedelta(hours=1)), self.assertRaises(ValidationError):
            cancel_einvoice(record, "2", "Wrong rate")
        self.assertIsNone(EInvoice.objects.get(pk=record.pk).cancelled_at)
        with at(NOON + datetime.timedelta(hours=1, minutes=2)):
            done = cancel_einvoice(record, "2", "Wrong rate")
        self.assertIsNotNone(done.cancellation_note)
        self.assertEqual(len(FAKE_PORTAL.made("cancel_irn")), 1)
        self.assertEqual(self.outcomes(done)[1:], [("cancel_irn", "timed_out"), ("irn_status", "found")])

    def test_the_books_that_could_not_follow_follow_without_asking_the_portal_again(self):
        with at(NOON):
            record = register_einvoice(prepare(self.s2()))
        with at(NOON + datetime.timedelta(hours=1)):
            with mock.patch.object(EInvoice, "record_cancellation", side_effect=ValidationError("Something settles it.")):
                with self.assertRaisesMessage(ValidationError, "and the books have not followed yet: Something "
                                                               "settles it."):
                    cancel_einvoice(record, "2", "Wrong rate")
            done = cancel_einvoice(record, "2", "Wrong rate")
        self.assertIsNotNone(done.cancellation_note)
        self.assertEqual(len(FAKE_PORTAL.made("cancel_irn")), 1)


class ThroughTheApiTests(GspTestCase):
    def client_as(self, role):
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user(role.lower().replace(" ", "-"))
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_the_gst_officer_registers_and_the_refusal_comes_back_in_words(self):
        record = prepare(self.s2())
        url = f"/api/gst/e-invoices/{record.pk}/"
        self.assertEqual(self.client_as("AR Manager").post(url + "register/", {}, format="json").status_code, 403)
        officer = self.client_as("GST Officer")
        FAKE_PORTAL.will("generate_irn", ("refuse", [("2163", "The document date should not be future date")]))
        with at(NOON):
            refused = officer.post(url + "register/", {}, format="json")
            self.assertEqual(refused.status_code, 400)
            self.assertIn("The document date should not be future date (code 2163)", json.dumps(refused.json()))
            shown = officer.get(url).json()
            self.assertEqual((shown["way"], shown["exchanges"][0]["outcome"], shown["exchanges"][0]["codes"][0]["code"]),
                             ("portal", "refused", "2163"))
            done = officer.post(url + "register/", {}, format="json")
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual(len(done.json()["irn"]), 64)
        # By hand after the GSP: refused in words.
        hand = officer.post(url + "record/", {"irn": IRN, "ack_number": "1", "ack_date": NOON.isoformat(),
                                              "signed_qr": "x"}, format="json")
        self.assertEqual(hand.status_code, 400)

    def test_the_officer_cancels_the_irn_and_whoever_posts_invoices_posts_the_credit_note(self):
        """
        Review of w3-gst: as by hand, two people. The AR Manager, who may post invoices but not change e-invoices,
        may not cancel an IRN at the portal; the GST Officer, who may not post, cancels it and the books wait for the
        AR Manager's credit note.
        """
        invoice = self.s2()
        with at(NOON):
            record = register_einvoice(prepare(invoice))
        url = f"/api/gst/e-invoices/{record.pk}/"
        receivables, officer = self.client_as("AR Manager"), self.client_as("GST Officer")
        with at(NOON + datetime.timedelta(hours=2)):
            self.assertEqual(receivables.post(url + "cancel-on-portal/", {"reason": "2", "remarks": "Wrong rate"},
                                              format="json").status_code, 403)
            self.assertEqual(FAKE_PORTAL.made("cancel_irn"), [])
            # Nothing to follow before the portal has cancelled it.
            early = receivables.post(url + "follow-cancellation/", {}, format="json")
            self.assertEqual(early.status_code, 400, early.content)
            self.assertIn("The portal has not cancelled", str(early.content))
            cancelled = officer.post(url + "cancel-on-portal/", {"reason": "2", "remarks": "Wrong rate"},
                                     format="json")
        self.assertEqual(cancelled.status_code, 200, cancelled.content)
        self.assertEqual((cancelled.json()["cancelled_at"], cancelled.json()["cancellation_note"],
                          cancelled.json()["awaiting_books"]), (None, None, True))
        self.assertEqual(len(FAKE_PORTAL.made("cancel_irn")), 1)
        self.assertFalse(Invoice.objects.filter(credits=invoice).exists())
        with at(NOON + datetime.timedelta(hours=3)):
            # The officer cancels again: the portal is not asked again, and the books are still not the officer's.
            again = officer.post(url + "cancel-on-portal/", {"reason": "2", "remarks": "Wrong rate"}, format="json")
            self.assertEqual(again.status_code, 400, again.content)
            self.assertIn("once whoever posts invoices posts the credit note", str(again.content))
            self.assertEqual(officer.post(url + "follow-cancellation/", {}, format="json").status_code, 403)
            done = receivables.post(url + "follow-cancellation/", {}, format="json")
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual((done.json()["cancelled_at"] is not None, done.json()["awaiting_books"]), (True, False))
        note = Invoice.objects.get(pk=done.json()["cancellation_note"])
        self.assertEqual((note.credits_id, note.total(), note.invoice_date),
                         (invoice.pk, D("17700.00"), invoice.invoice_date))
        self.assertEqual(len(FAKE_PORTAL.made("cancel_irn")), 1)
        with at(NOON + datetime.timedelta(hours=3)):
            self.assertEqual(receivables.post(url + "follow-cancellation/", {}, format="json").status_code, 400)

    def test_the_eway_bill_is_the_gst_officers_to_generate_and_cancel(self):
        bill = prepare_eway(self.s1(), vehicle_number="KA25AB1234", distance_km=300)
        url = f"/api/gst/eway-bills/{bill.pk}/"
        receivables = self.client_as("AR Manager")
        self.assertEqual(receivables.post(url + "generate/", {}, format="json").status_code, 403)
        officer = self.client_as("GST Officer")
        with at(EwayBillThroughTheGspTests.GENERATED):
            self.assertEqual(officer.post(url + "generate/", {"vehicle_number": "X"}, format="json").status_code, 400)
            done = officer.post(url + "generate/", {}, format="json")
            self.assertEqual((done.status_code, done.json()["number"], done.json()["way"]), (200, "181000000001",
                                                                                              "portal"))
            self.assertEqual(receivables.post(url + "cancel-on-portal/", {"reason": "3"}, format="json").status_code,
                             403)
            cancelled = officer.post(url + "cancel-on-portal/", {"reason": "3", "remarks": "Wrong vehicle"},
                                     format="json")
        self.assertEqual((cancelled.status_code, cancelled.json()["cancel_reason"]), (200, "3"), cancelled.content)


class EwayBillThroughTheGspTests(GspTestCase):
    GENERATED = local(2026, 9, 10, 11, 30)

    def generated(self):
        bill = prepare_eway(self.s1(), vehicle_number="KA25AB1234", distance_km=300)
        with at(self.GENERATED):
            return generate_eway_bill(bill)

    def test_generated_valid_a_day_for_each_200_km_or_part(self):
        bill = self.generated()
        self.assertEqual((bill.number, bill.generated_at, bill.valid_until),
                         ("181000000001", self.GENERATED, local(2026, 9, 12, 23, 59, 59)))
        self.assertEqual(self.outcomes(bill), [("generate_ewb", "accepted")])

    def test_a_lost_answer_is_asked_for_by_the_document(self):
        bill = prepare_eway(self.s1(), vehicle_number="KA25AB1234", distance_km=300)
        FAKE_PORTAL.will("generate_eway_bill", "accept_then_timeout")
        with at(self.GENERATED), self.assertRaises(ValidationError):
            generate_eway_bill(bill)
        with at(self.GENERATED + datetime.timedelta(minutes=1)):
            done = generate_eway_bill(bill)
        self.assertEqual(len(FAKE_PORTAL.eway_bills), 1)
        self.assertEqual(self.outcomes(done), [("generate_ewb", "timed_out"), ("ewb_by_document", "found")])

    def test_cancelled_within_24_hours_and_refused_after(self):
        bill = self.generated()
        with at(self.GENERATED + datetime.timedelta(hours=24, minutes=1)), self.assertRaisesMessage(
                ValidationError, "generated more than 24 hours ago"):
            cancel_eway_bill(bill, "3", "Wrong vehicle")
        with at(self.GENERATED + datetime.timedelta(hours=2)):
            done = cancel_eway_bill(bill, "3", "Wrong vehicle")
        self.assertEqual((done.cancelled_at, done.cancel_reason), (self.GENERATED + datetime.timedelta(hours=2), "3"))
        self.assertEqual(len(FAKE_PORTAL.made("cancel_eway_bill")), 1)

    def test_extended_only_near_its_expiry(self):
        bill = self.generated()
        where = {"reason": "5", "remarks": "Axle broke", "remaining_km": "150", "from_place": "Kolhapur",
                 "from_state": "27", "from_pincode": "416001"}
        with at(local(2026, 9, 12, 15, 0)), self.assertRaisesMessage(
                ValidationError, "the portal extends it from 12 Sep 15:59 to 13 Sep 07:59"):
            extend_eway_bill(bill, **where)
        with at(local(2026, 9, 12, 20, 0)):
            done = extend_eway_bill(bill, **where)
        self.assertEqual(done.valid_until_now(), local(2026, 9, 13, 23, 59, 59))
        self.assertEqual(done.valid_until, local(2026, 9, 12, 23, 59, 59))
        (update,) = done.updates.all()
        self.assertEqual((update.kind, update.remaining_km, update.from_pincode, update.exchange.outcome),
                         ("extension", 150, "416001", "accepted"))

    def test_a_new_vehicle_and_the_gate_reads_it(self):
        bill = self.generated()
        with at(local(2026, 9, 11, 9, 0)):
            with self.assertRaisesMessage(ValidationError, "It moves on KA25AB1234 already"):
                update_vehicle(bill, vehicle_number="KA25AB1234", reason="1", from_place="Belagavi",
                               from_state="29")
            done = update_vehicle(bill, vehicle_number="KA25CD5678", reason="1", from_place="Belagavi",
                                  from_state="29")
        self.assertEqual((done.vehicle_number, done.vehicle_now()), ("KA25AB1234", "KA25CD5678"))
        self.assertEqual(FAKE_PORTAL.made("update_vehicle")[0]["vehicleNo"], "KA25CD5678")

    def test_by_hand_and_through_the_gsp_do_not_mix(self):
        bill = self.generated()
        with self.assertRaisesMessage(ValidationError, "so it is not cancelled by hand"):
            EwayBill.objects.get(pk=bill.pk).cancel("3", "Wrong vehicle")
        hand = prepare_eway(self.s2(), vehicle_number="MH15CD4321")
        EwayBill.objects.get(pk=hand.pk).record("181000000099", self.GENERATED + datetime.timedelta(hours=1))
        with self.assertRaisesMessage(ValidationError, "was done by hand on the portal, so it is not changed through "
                                                       "the GSP"):
            update_vehicle(EwayBill.objects.get(pk=hand.pk), vehicle_number="MH15EF1111", reason="1",
                           from_place="Pune", from_state="27")


class CredentialsAreNeverKeptTests(GspTestCase):
    SECRET = "pw-7f3c-never-kept"

    def transport(self, answers):
        sent = []

        def send(method, url, headers, body, timeout):
            sent.append((method, url, dict(headers), body))
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        return send, sent

    def provider(self, answers, **more):
        config = {"provider": "nic_json", "base_url": "https://gsp.example.test", "username": "plant-api",
                  "password": self.SECRET, "client_id": "cid-123", "client_secret": "cs-456", "gstin": "27AAAAA0000A1Z5"}
        config.update(more)
        send, sent = self.transport(answers)
        return NicJsonProvider(config, transport=send), sent

    def test_the_credentials_go_in_headers_and_nowhere_else(self):
        record = prepare(self.s2())
        echoed = json.dumps({"Status": 1, "AuthToken": "tok-secret", "Data": {
            "Irn": "b" * 64, "AckNo": 112610000000001, "AckDt": "2026-09-10 12:00:00",
            "SignedQRCode": "x", "Echo": f"password={self.SECRET}"}})
        provider, sent = self.provider([(200, echoed)])
        answer = provider.generate_irn(record.payload)
        method, url, headers, body = sent[0]
        self.assertEqual((method, url), ("POST", "https://gsp.example.test/eicore/v1.03/Invoice"))
        self.assertEqual((headers["password"], headers["client_secret"]), (self.SECRET, "cs-456"))
        self.assertNotIn(self.SECRET, body)
        kept = json.dumps(gsp.kept(answer.raw))
        self.assertNotIn(self.SECRET, kept)
        self.assertNotIn("tok-secret", kept)
        # The portal stamps India's time whatever the plant's settings say.
        self.assertEqual(answer.data["ack_date"], datetime.datetime(2026, 9, 10, 12, 0, tzinfo=IST))

    def test_nothing_in_the_database_holds_them_after_an_exchange(self):
        from django.apps import apps

        record = prepare(self.s2())
        with override_settings(GSP={"provider": "fake", "password": self.SECRET, "client_secret": "cs-456"}), at(NOON):
            register_einvoice(record)
        for model in apps.get_models():
            if model._meta.managed and not model._meta.proxy:
                text = serializers.serialize("json", model._default_manager.all())
                self.assertNotIn(self.SECRET, text, model)

    def test_the_gsps_trouble_is_no_answer_and_its_refusal_has_codes(self):
        record = prepare(self.s2())
        provider, _ = self.provider([TimeoutError("read timed out"), (502, "Bad gateway"), (200, json.dumps(
            {"Status": 0, "ErrorDetails": [{"ErrorCode": "2150", "ErrorMessage": "Duplicate IRN"}]})),
            (200, json.dumps({"Status": 0, "ErrorDetails": [{"ErrorCode": "2283",
                                                             "ErrorMessage": "IRN details are not found"}]}))])
        for _ in range(2):
            with self.assertRaises(PortalTimeout):
                provider.generate_irn(record.payload)
        refused = provider.generate_irn(record.payload)
        self.assertEqual((refused.outcome, refused.has_code(gsp.DUPLICATE_IRN_CODES)), ("refused", True))
        missing = provider.irn_by_document("INV", record.invoice.number, datetime.date(2026, 9, 10))
        self.assertEqual(missing.outcome, "not_found")

    def test_an_address_that_is_not_https_is_refused(self):
        with self.assertRaisesMessage(ValidationError, "must be https://"):
            self.provider([], base_url="http://gsp.example.test")


class OnTheRoadByHandTests(GspTestCase):
    """The same changes done on the portal by hand and recorded: the fallback, and its refusals."""

    GENERATED = local(2026, 9, 10, 11, 30)
    WHERE = {"from_place": "Kolhapur", "from_state": "27"}

    def recorded(self):
        bill = prepare_eway(self.s1(), vehicle_number="KA25AB1234", distance_km=300)
        with at(self.GENERATED + datetime.timedelta(minutes=5)):
            bill.record("181000000042", self.GENERATED, local(2026, 9, 12, 23, 59, 59))
        return EwayBill.objects.get(pk=bill.pk)

    def test_refusals_before_the_change(self):
        bill = self.recorded()
        moment = local(2026, 9, 11, 9, 0)
        with at(moment + datetime.timedelta(minutes=1)):
            with self.assertRaisesMessage(ValidationError, "Say why the vehicle changes"):
                bill.record_vehicle(moment, vehicle_number="KA25CD5678", reason="7", **self.WHERE)
            with self.assertRaisesMessage(ValidationError, "Say what the other reason is"):
                bill.record_vehicle(moment, vehicle_number="KA25CD5678", reason="3", **self.WHERE)
            with self.assertRaisesMessage(ValidationError, "It has a vehicle, KA25AB1234"):
                bill.record_vehicle(moment, vehicle_number="KA25CD5678", reason="4", **self.WHERE)
            with self.assertRaisesMessage(ValidationError, "Say where the goods are now"):
                bill.record_vehicle(moment, vehicle_number="KA25CD5678", reason="1")
            with self.assertRaisesMessage(ValidationError, "By road, give the vehicle number"):
                bill.record_vehicle(moment, reason="1", **self.WHERE)
            with self.assertRaisesMessage(ValidationError, "nothing changed on it before that"):
                bill.record_vehicle(self.GENERATED - datetime.timedelta(hours=1), vehicle_number="KA25CD5678",
                                    reason="1", **self.WHERE)
        self.assertFalse(bill.updates.exists())

    def test_a_vehicle_changed_by_hand_is_what_the_gate_reads(self):
        from types import SimpleNamespace

        from .ewaybill import _bill_gap

        bill = self.recorded()
        moment = local(2026, 9, 11, 9, 0)
        truck = SimpleNamespace(vehicle_number="KA25CD5678")
        self.assertIn("names vehicle KA25AB1234, not KA25CD5678", _bill_gap(bill, truck, moment, "S1"))
        with at(moment + datetime.timedelta(minutes=1)):
            bill.record_vehicle(moment, vehicle_number="ka 25 cd 5678", reason="1", **self.WHERE)
        bill = EwayBill.objects.get(pk=bill.pk)
        self.assertEqual((bill.vehicle_now(), _bill_gap(bill, truck, moment, "S1")), ("KA25CD5678", ""))
        (update,) = bill.updates.all()
        self.assertEqual((update.reason_label(), update.from_state, update.exchange_id, update.valid_until),
                         ("Breakdown", "27", None, None))
        with self.assertRaisesMessage(ValidationError, "kept as it was made"):
            update.delete()
        # Through the GSP after that: refused, the bill went by hand.
        with self.assertRaisesMessage(ValidationError, "was done by hand on the portal, so it is not changed"):
            extend_eway_bill(bill, reason="5", remarks="Axle", remaining_km="150", from_pincode="416001",
                             **self.WHERE)

    def test_extended_by_hand_within_the_window_and_the_expiry_after_it(self):
        bill = self.recorded()
        early = local(2026, 9, 12, 15, 0)
        with at(early + datetime.timedelta(minutes=1)), self.assertRaisesMessage(
                ValidationError, "8 hours either side, and not at 12 Sep 15:00"):
            bill.record_extension(early, local(2026, 9, 13, 23, 59, 59), reason="5", remarks="Axle",
                                  remaining_km="150", from_pincode="416001", **self.WHERE)
        moment = local(2026, 9, 12, 20, 0)
        with at(moment + datetime.timedelta(minutes=1)):
            with self.assertRaisesMessage(ValidationError, "The PIN where the goods are now is six digits"):
                bill.record_extension(moment, local(2026, 9, 13, 23, 59, 59), reason="5", remarks="Axle",
                                      remaining_km="150", from_pincode="41600", **self.WHERE)
            with self.assertRaisesMessage(ValidationError, "Give the distance still to go, 1 to 4000 km"):
                bill.record_extension(moment, local(2026, 9, 13, 23, 59, 59), reason="5", remarks="Axle",
                                      remaining_km="0", from_pincode="416001", **self.WHERE)
            with self.assertRaisesMessage(ValidationError, "the portal asks for a remark"):
                bill.record_extension(moment, local(2026, 9, 13, 23, 59, 59), reason="5", remarks=" ",
                                      remaining_km="150", from_pincode="416001", **self.WHERE)
            with self.assertRaisesMessage(ValidationError, "no later validity"):
                bill.record_extension(moment, local(2026, 9, 12, 22, 0), reason="5", remarks="Axle",
                                      remaining_km="150", from_pincode="416001", **self.WHERE)
            bill.record_extension(moment, local(2026, 9, 13, 23, 59, 59), reason="5", remarks="Axle",
                                  remaining_km="150", from_pincode="416001", **self.WHERE)
        bill = EwayBill.objects.get(pk=bill.pk)
        self.assertEqual((bill.valid_until, bill.valid_until_now()),
                         (local(2026, 9, 12, 23, 59, 59), local(2026, 9, 13, 23, 59, 59)))
        self.assertEqual(FAKE_PORTAL.calls, [])

    def test_recorded_by_hand_through_the_api(self):
        bill = self.recorded()
        call_command("setup_roles", verbosity=0)
        officer = User.objects.create_user("officer")
        officer.groups.add(Group.objects.get(name="GST Officer"))
        client = APIClient()
        client.force_authenticate(officer)
        url = f"/api/gst/eway-bills/{bill.pk}/record-vehicle/"
        body = {"at": "2026-09-11T09:00", "vehicle_number": "KA25CD5678", "reason": "1", **self.WHERE}
        self.assertEqual(client.post(url, dict(body, colour="red"), format="json").status_code, 400)
        with at(local(2026, 9, 11, 9, 5)):
            done = client.post(url, body, format="json")
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual((done.json()["vehicle_now"], done.json()["updates"][0]["reason_label"], done.json()["way"]),
                         ("KA25CD5678", "Breakdown", "hand"))
