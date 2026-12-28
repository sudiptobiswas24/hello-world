"""
WhatsApp as a channel of the notification centre (apps/core/whatsapp.py, w3-portal part 2). Scenarios W1 to W16 and
H1 to H9 in calc_w3-portal/whatsapp_scenarios.py, refusals first: a rule sends a template to the people at a record's
party who agreed, each message kept on its record with its delivery status, moved on by the provider's signed
webhook; a failed one is sent again once, never twice.
"""

import datetime
import hashlib
import hmac
import json

from django.contrib.auth.models import Group, User
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import transaction
from django.test import Client, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core import rules
from apps.core.models import Contact
from apps.core.rules import Rule, RuleRun
from apps.core.whatsapp import (NOT_SET_UP, Fake, How, WhatsAppMessage, WhatsAppOptIn, WhatsAppReceipt,
                                WhatsAppTemplate, normal_number)
from apps.sales.models import DunningLevel, DunningNotice, Invoice, SalesOrder, run_dunning
from apps.sales.tests_base import SalesTestCase

SECRET = "app-secret"
HOOK = "/api/core/whatsapp/webhook/"
BODY = "Dear customer, invoice {{1}} for Rs {{2}} is due on {{3}}."


def kind(model):
    return ContentType.objects.get_for_model(model)


def receipt(provider_id, status, stamp, errors=None):
    entry = {"id": provider_id, "status": status, "timestamp": str(stamp), "recipient_id": "919876543210"}
    if errors:
        entry["errors"] = errors
    return {"object": "whatsapp_business_account", "entry": [{"id": "1", "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp", "statuses": [entry]}}]}]}


def written(provider_id, from_number, text, stamp):
    return {"object": "whatsapp_business_account", "entry": [{"id": "1", "changes": [{"field": "messages", "value": {
        "messaging_product": "whatsapp", "messages": [{"id": provider_id, "from": from_number, "type": "text",
                                                       "timestamp": str(stamp), "text": {"body": text}}]}}]}]}


@override_settings(WHATSAPP_PROVIDER="fake", WHATSAPP_APP_SECRET=SECRET, WHATSAPP_VERIFY_TOKEN="verify-me")
class WhatsAppTestCase(SalesTestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        rules.forget_watched(known=set())

    def setUp(self):
        super().setUp()
        Fake.reset()
        call_command("setup_roles", verbosity=0)
        self.setter = User.objects.create_user("setter")
        self.setter.groups.add(*Group.objects.filter(name__in=["Controller", "Sales Manager", "AR Manager"]))
        self.manager = User.objects.create_user("manager")
        self.manager.groups.add(Group.objects.get(name="Sales Manager"))
        self.rep_login = User.objects.create_user("rep")
        self.rep_login.groups.add(Group.objects.get(name="Sales Rep"))
        self.sanjay = Contact.objects.create(party=self.customer, first_name="Sanjay", last_name="Patil",
                                             mobile="+91 98765 43210", is_primary=True)
        self.meena = Contact.objects.create(party=self.customer, first_name="Meena", mobile="98111 22233")
        self.template = WhatsAppTemplate.objects.create(name="invoice_sent", language="en", purpose="Invoice sent",
                                                        body=BODY)

    def agree(self, contact=None, number="+91 98765 43210", on=datetime.date(2026, 3, 1)):
        return WhatsAppOptIn.objects.create(contact=contact or self.sanjay, mobile=number, given_on=on, how=How.FORM,
                                            evidence="Form in the customer file", created_by=self.manager)

    def rule(self, **values):
        values.setdefault("name", "Invoices sent on WhatsApp")
        values.setdefault("model", kind(Invoice))
        values.setdefault("event", "posted")
        values.setdefault("action", "whatsapp")
        values.setdefault("whatsapp_template", self.template)
        values.setdefault("whatsapp_to", "customer")
        values.setdefault("whatsapp_params", ["number", "total", "due_date"])
        return Rule.objects.create(created_by=self.setter, updated_by=self.setter, **values)

    def post_invoice(self):
        with self.captureOnCommitCallbacks(execute=True):
            return self.bill(self.make_order(), on=datetime.date(2026, 3, 2))

    def hook(self, body, secret=SECRET):
        raw = json.dumps(body).encode()
        signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
        return Client().generic("POST", HOOK, raw, content_type="application/json",
                                HTTP_X_HUB_SIGNATURE_256=signature)

    def api(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client


class RefusedTests(WhatsAppTestCase):
    def test_w1_to_w4_a_rule_that_could_not_send_is_refused_beside_its_box(self):
        cases = [
            ("W1", dict(whatsapp_template=None), "whatsapp_template", "Choose the template to send."),
            ("W2", dict(whatsapp_to="currency"), "whatsapp_to",
             "currency names no party on an invoice: say whose people are written to"),
            ("W3", dict(whatsapp_params=["number", "total"]), "whatsapp_params",
             "invoice_sent fills 3 places; say what fills each, in order (2 given)."),
            ("W4", dict(whatsapp_params=["number", "colour", "due_date"]), "whatsapp_params",
             "colour: not a field of an invoice nor a figure it offers (total, amount_due, eway_bill)."),
        ]
        for name, values, box, words in cases:
            with self.subTest(name), self.assertRaises(ValidationError) as refused:
                self.rule(**values)
            self.assertIn(box, refused.exception.message_dict, name)
            self.assertTrue(any(words in said for said in refused.exception.message_dict[box]),
                            (name, refused.exception.message_dict[box]))

    def test_w5_w6_a_template_not_as_whatsapp_approves_one_is_refused(self):
        for name, values, box in [("W5", dict(body="Invoice {{1}} is due on {{3}}."), "body"),
                                  ("W6", dict(name="Invoice Sent"), "name"),
                                  ("W6b", dict(language="english"), "language")]:
            made = dict(name="reminder", language="en", purpose="Payment reminder", body="Hello {{1}}")
            made.update(values)
            with self.subTest(name), self.assertRaises(ValidationError) as refused:
                WhatsAppTemplate.objects.create(**made)
            self.assertIn(box, refused.exception.message_dict)

    def test_a_template_once_sent_keeps_its_words_and_is_switched_off_not_deleted(self):
        self.agree()
        self.rule()
        self.post_invoice()
        self.template.body = "Changed {{1}} {{2}} {{3}}"
        with self.assertRaisesMessage(ValidationError, "has been sent, and its messages said what it said"):
            self.template.save()
        self.template.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "switch it off rather than delete it"):
            self.template.delete()
        self.template.active, self.template.purpose = False, "Invoice sent (old)"
        self.template.save()  # switched off and renamed: allowed

    def test_w7_an_opt_in_that_cannot_stand_is_refused(self):
        with self.assertRaises(ValidationError) as refused:
            self.agree(number="12345")
        self.assertIn("8 to 15 digits", refused.exception.message_dict["mobile"][0])
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        with self.assertRaisesMessage(ValidationError, "that day has not come"):
            self.agree(on=tomorrow)
        self.agree()
        with self.assertRaises(ValidationError) as refused:
            self.agree(number="98765 00000")
        self.assertEqual(refused.exception.message_dict["contact"], [
            "Sanjay Patil already agreed, on 919876543210 on 01 Mar 2026: withdraw that first."])
        self.meena.is_active = False
        self.meena.save()
        with self.assertRaises(ValidationError) as refused:
            self.agree(contact=self.meena)
        self.assertEqual(refused.exception.message_dict["contact"], ["Meena is no longer a contact of Acme."])

    def test_w8_an_opt_in_is_never_edited_or_deleted(self):
        opt_in = self.agree()
        opt_in.mobile = "919800000000"
        with self.assertRaisesMessage(ValidationError, "withdraw it and record another"):
            opt_in.save()
        opt_in.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "withdraw it instead"):
            opt_in.delete()
        self.assertEqual(WhatsAppOptIn.objects.get().mobile, "919876543210")

    def test_w9_a_withdrawal_before_the_opt_in_or_of_one_withdrawn_is_refused(self):
        opt_in = self.agree(on=datetime.date(2026, 3, 1))
        with self.assertRaisesMessage(ValidationError, "it was given on 2026-03-01"):
            opt_in.withdraw(How.CALL, on=datetime.date(2026, 2, 28), by=self.manager)
        opt_in.withdraw(How.CALL, on=datetime.date(2026, 3, 5), note="Rang to say stop", by=self.manager)
        with self.assertRaisesMessage(ValidationError, "was already withdrawn, on 05 Mar 2026"):
            opt_in.withdraw(How.CALL, by=self.manager)
        # Agreed again: a new opt-in, the old one kept as it was.
        again = self.agree(number="98765 43210", on=datetime.date(2026, 3, 6))
        self.assertEqual((WhatsAppOptIn.objects.count(), again.standing()), (2, True))

    def test_numbers_as_whatsapp_takes_them(self):
        for given, wanted in [("+91 98765 43210", "919876543210"), ("98765-43210", "919876543210"),
                              ("098765 43210", "919876543210"), ("0091 98765 43210", "919876543210"),
                              ("+44 20 7946 0958", "442079460958")]:
            self.assertEqual(normal_number(given), wanted, given)


class SendingTests(WhatsAppTestCase):
    def test_h1_an_invoice_posted_is_sent_to_who_agreed_with_its_figures(self):
        opt_in = self.agree()
        rule = self.rule()
        invoice = self.post_invoice()
        message = WhatsAppMessage.objects.get()
        # calc: 10 x 100.00 = 1,000.00, due 2 March + 30 days = 01 Apr 2026; Meena never agreed.
        self.assertEqual((message.contact, message.opt_in, message.to_number), (self.sanjay, opt_in, "919876543210"))
        self.assertEqual(message.parameters, [invoice.number, "1,000.00", "01 Apr 2026"])
        self.assertEqual(message.said, f"Dear customer, invoice {invoice.number} for Rs 1,000.00 is due on 01 Apr 2026.")
        self.assertEqual((message.status, message.provider, message.provider_id), ("accepted", "fake", "wamid.fake.1"))
        self.assertEqual((message.content_type, message.object_id, message.rule), (kind(Invoice), invoice.pk, rule))
        self.assertEqual(Fake.outbox[0]["payload"], {
            "messaging_product": "whatsapp", "recipient_type": "individual", "to": "919876543210", "type": "template",
            "template": {"name": "invoice_sent", "language": {"code": "en"}, "components": [{"type": "body", "parameters": [
                {"type": "text", "text": invoice.number}, {"type": "text", "text": "1,000.00"},
                {"type": "text", "text": "01 Apr 2026"}]}]}})
        self.assertEqual(list(RuleRun.objects.values_list("done", "words")), [
            (True, "Sent Invoice sent to Acme. Sanjay Patil on 919876543210: accepted by the provider")])

    def test_w10_w11_nobody_agreed_or_their_word_withdrawn_nothing_is_sent(self):
        rule = self.rule()
        self.post_invoice()
        opt_in = self.agree()
        opt_in.withdraw(How.EMAIL, by=self.manager)
        self.post_invoice()
        self.assertEqual((WhatsAppMessage.objects.count(), Fake.outbox), (0, []))
        self.assertEqual(list(RuleRun.objects.filter(rule=rule).order_by("pk").values_list("done", "words")),
                         [(False, "Not sent: nobody at Acme has agreed to WhatsApp messages.")] * 2)

    def test_h6_an_event_rolled_back_writes_to_nobody(self):
        self.agree()
        self.rule()
        order = self.make_order()
        with self.captureOnCommitCallbacks(execute=True):
            try:
                with transaction.atomic():
                    self.bill(order, on=datetime.date(2026, 3, 2))
                    raise RuntimeError("the clerk's screen fell over")
            except RuntimeError:
                pass
        self.assertEqual((WhatsAppMessage.objects.count(), Fake.outbox, RuleRun.objects.count()), (0, [], 0))

    def test_w15_not_set_up_the_message_is_kept_failed_never_as_sent(self):
        self.agree()
        self.rule()
        with override_settings(WHATSAPP_PROVIDER=""):
            self.post_invoice()
        message = WhatsAppMessage.objects.get()
        self.assertEqual((message.status, message.failure, Fake.outbox), ("failed", NOT_SET_UP, []))
        self.assertIsNotNone(message.failed_at)
        # Set up since: sent again, once.
        with self.captureOnCommitCallbacks(execute=True):
            again = message.resend(self.manager)
        again.refresh_from_db()
        self.assertEqual((again.status, again.resend_of, again.made_by), ("accepted", message, self.manager))

    def test_the_providers_refusal_is_kept_on_the_message_and_the_rules_run(self):
        self.agree()
        self.rule()
        Fake.refuse_next.append("Refused by WhatsApp (132001): Template name does not exist in the translation.")
        self.post_invoice()
        message = WhatsAppMessage.objects.get()
        self.assertEqual((message.status, message.failure),
                         ("failed", "Refused by WhatsApp (132001): Template name does not exist in the translation."))
        self.assertEqual(RuleRun.objects.get().done, False)

    def test_n1_n2_a_failure_tells_whoever_may_send_it_again_under_one_key(self):
        from apps.core.notifications import Notification

        self.agree()
        self.rule()
        Fake.refuse_next.append("Refused by WhatsApp (131030): Recipient phone number not in allowed list.")
        self.post_invoice()
        failed = WhatsAppMessage.objects.get()
        told = Notification.objects.filter(key="whatsapp-failed")
        users = set(told.values_list("user__username", flat=True))
        self.assertTrue({"manager", "setter"} <= users, users)
        self.assertNotIn("rep", users)
        mine = told.get(user=self.manager)
        # calc N1: one waiting.
        self.assertEqual((mine.text, mine.link), (
            f"A WhatsApp message failed: Invoice sent to Sanjay Patil ({failed.record}). Failed and not sent again: 1.",
            f"/open/core.whatsappmessage/{failed.pk}"))
        # N2: a second fails by the provider's webhook: the unread one is brought up to date, never doubled.
        self.post_invoice()
        second = WhatsAppMessage.objects.exclude(pk=failed.pk).get()
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.hook(receipt(second.provider_id, "failed", 1775030400,
                                               [{"code": 131026, "title": "Message undeliverable"}])).json(),
                             {"applied": 1})
        self.assertEqual(told.filter(user=self.manager).count(), 1)
        self.assertTrue(told.get(user=self.manager).text.endswith("Failed and not sent again: 2."))
        self.assertEqual(told.get(user=self.manager).link, f"/open/core.whatsappmessage/{second.pk}")
        # N3: one sent again is no longer waiting; the Sales Rep was told nothing throughout.
        with self.captureOnCommitCallbacks(execute=True):
            failed.resend(self.manager)
        from apps.core.whatsapp import waiting_to_be_sent_again

        self.assertEqual(list(waiting_to_be_sent_again()), [second])
        self.assertFalse(Notification.objects.filter(user=self.rep_login).exists())

    def test_order_confirmed_is_sent_with_its_total(self):
        self.agree()
        template = WhatsAppTemplate.objects.create(name="order_confirmed", purpose="Order confirmed",
                                                   body="Order {{1}} confirmed: Rs {{2}}.")
        self.rule(name="Orders confirmed", model=kind(SalesOrder), event="changed", field="status",
                  to_value="confirmed", whatsapp_template=template, whatsapp_params=["number", "total"])
        with self.captureOnCommitCallbacks(execute=True):
            order = self.make_order()
        self.assertEqual(WhatsAppMessage.objects.get().parameters, [order.number, "1,000.00"])

    def test_h9_a_payment_reminder_goes_with_the_notice_the_morning_raises(self):
        self.agree()
        DunningLevel.objects.create(name="First", days_overdue=7)
        template = WhatsAppTemplate.objects.create(name="payment_reminder", purpose="Payment reminder",
                                                   body="Invoice {{1}}: Rs {{2}} is {{3}} days late.")
        self.rule(name="Reminders", model=kind(DunningNotice), event="created", whatsapp_template=template,
                  whatsapp_to="invoice__customer", whatsapp_params=["invoice__number", "amount_due", "days_overdue"])
        invoice = self.bill(self.make_order(), on=datetime.date(2026, 3, 2))
        with self.captureOnCommitCallbacks(execute=True):
            notices, refused = run_dunning(as_of=datetime.date(2026, 4, 15))
        self.assertEqual((len(notices), refused), (1, []))
        # calc: due 1 April, 15 April is 14 days late; 1,000.00 overdue.
        self.assertEqual(WhatsAppMessage.objects.get().parameters, [invoice.number, "1,000.00", "14"])

    def test_a_rule_naming_what_its_maker_may_not_read_is_refused(self):
        clerk = User.objects.create_user("clerk")
        clerk.groups.add(Group.objects.get(name="Controller"))
        template = WhatsAppTemplate.objects.create(name="payment_reminder", purpose="Payment reminder",
                                                   body="Invoice {{1}}.")
        with self.assertRaises(ValidationError) as refused:
            Rule.objects.create(name="Reminders", model=kind(DunningNotice), event="created", action="whatsapp",
                                whatsapp_template=template, whatsapp_to="invoice__customer",
                                whatsapp_params=["invoice__number"], created_by=clerk, updated_by=clerk)
        said = " ".join(sum(refused.exception.message_dict.values(), []))
        self.assertIn("clerk may not read", said)


class WebhookTests(WhatsAppTestCase):
    def sent(self):
        self.agree()
        self.rule()
        self.post_invoice()
        return WhatsAppMessage.objects.get()

    def test_w12_a_body_not_signed_by_the_provider_is_refused_and_changes_nothing(self):
        message = self.sent()
        self.assertEqual(self.hook(receipt("wamid.fake.1", "delivered", 1775030400), secret="guess").status_code, 403)
        raw = json.dumps(receipt("wamid.fake.1", "delivered", 1775030400)).encode()
        self.assertEqual(Client().generic("POST", HOOK, raw, content_type="application/json").status_code, 403)
        with override_settings(WHATSAPP_APP_SECRET=""):
            self.assertEqual(self.hook(receipt("wamid.fake.1", "delivered", 1775030400)).status_code, 403)
        message.refresh_from_db()
        self.assertEqual((message.status, WhatsAppReceipt.objects.count()), ("accepted", 0))

    def test_a_receipt_without_its_id_or_a_body_out_of_shape_changes_nothing(self):
        Fake.refuse_next.append("Refused by WhatsApp (132001): Template name does not exist in the translation.")
        message = self.sent()
        self.assertEqual((message.status, message.provider, message.provider_id), ("failed", "fake", ""))
        # Signed, but about no message: never matched to the one kept without an id.
        self.assertEqual(self.hook(receipt("", "delivered", 1775030400)).json(), {})
        self.assertEqual(self.hook({"entry": [{"changes": [{"value": ["not", "a", "record"]}, "x"]}, 7]}).json(), {})
        message.refresh_from_db()
        self.assertEqual((message.status, message.delivered_at, WhatsAppReceipt.objects.count()), ("failed", None, 0))

    def test_the_subscription_handshake_answers_only_the_verify_token(self):
        asked = {"hub.mode": "subscribe", "hub.challenge": "1158201444"}
        self.assertEqual(Client().get(HOOK, {**asked, "hub.verify_token": "verify-me"}).content, b"1158201444")
        self.assertEqual(Client().get(HOOK, {**asked, "hub.verify_token": "guess"}).status_code, 403)

    def test_h3_receipts_move_a_message_on_once_each(self):
        message = self.sent()
        outcomes = [self.hook(receipt("wamid.fake.1", status, stamp)).json()
                    for status, stamp in [("sent", 1775030340), ("delivered", 1775030400),
                                          ("delivered", 1775030400), ("read", 1775030700), ("sent", 1775030340)]]
        self.assertEqual(outcomes, [{"applied": 1}, {"applied": 1}, {"replayed": 1}, {"applied": 1}, {"replayed": 1}])
        message.refresh_from_db()
        self.assertEqual(message.status, "read")
        # calc: 1775030400 is 1 April 2026 08:00 UTC.
        self.assertEqual(message.delivered_at, datetime.datetime(2026, 4, 1, 8, 0, tzinfo=datetime.timezone.utc))

    def test_w13b_a_status_heard_late_keeps_its_moment_and_moves_nothing_back(self):
        message = self.sent()
        self.assertEqual(self.hook(receipt("wamid.fake.1", "delivered", 1775030400)).json(), {"applied": 1})
        self.assertEqual(self.hook(receipt("wamid.fake.1", "sent", 1775030340)).json(), {"stale": 1})
        message.refresh_from_db()
        self.assertEqual(message.status, "delivered")
        self.assertEqual(message.sent_at, datetime.datetime(2026, 4, 1, 7, 59, tzinfo=datetime.timezone.utc))

    def test_a_receipt_heard_before_the_providers_answer_was_kept_is_applied_once_it_is(self):
        self.assertEqual(self.hook(receipt("wamid.fake.1", "delivered", 1775030400)).json(), {"unknown": 1})
        message = self.sent()
        self.assertEqual(message.status, "delivered")
        self.assertEqual(WhatsAppReceipt.objects.get().message, message)

    def test_h4_a_failed_message_is_listed_and_sent_again_once_never_twice(self):
        message = self.sent()
        self.hook(receipt("wamid.fake.1", "failed", 1775030400,
                          [{"code": 131026, "title": "Message undeliverable",
                            "error_data": {"details": "The number is not on WhatsApp."}}]))
        message.refresh_from_db()
        self.assertEqual((message.status, message.failure),
                         ("failed", "(131026) Message undeliverable The number is not on WhatsApp."))
        client = self.api(self.manager)
        listed = client.get("/api/core/whatsapp-messages/", {"status": "failed"}).json()
        self.assertEqual([(row["id"], row["may_resend"]) for row in listed], [(message.pk, True)])
        with self.captureOnCommitCallbacks(execute=True):
            answer = client.post(f"/api/core/whatsapp-messages/{message.pk}/resend/", {}, format="json")
        self.assertEqual(answer.status_code, 201, answer.content)
        again = WhatsAppMessage.objects.get(pk=answer.json()["id"])
        self.assertEqual((again.status, again.resend_of, again.to_number, again.parameters, again.provider_id),
                         ("accepted", message, "919876543210", message.parameters, "wamid.fake.2"))
        second = client.post(f"/api/core/whatsapp-messages/{message.pk}/resend/", {}, format="json")
        self.assertEqual(second.status_code, 400)
        self.assertIn("a failed message is sent again once, never twice", str(second.json()))
        self.hook(receipt("wamid.fake.2", "failed", 1775030800, [{"code": 131026, "title": "Message undeliverable"}]))
        third = client.post(f"/api/core/whatsapp-messages/{again.pk}/resend/", {}, format="json")
        self.assertEqual(third.status_code, 400)
        self.assertIn("it is not sent a third time", str(third.json()))
        self.assertEqual((WhatsAppMessage.objects.count(), len(Fake.outbox)), (2, 2))

    def test_w14_only_a_failed_message_under_a_standing_opt_in_is_sent_again(self):
        message = self.sent()
        with self.assertRaisesMessage(ValidationError, "Only a failed message is sent again"):
            message.resend(self.manager)
        self.hook(receipt("wamid.fake.1", "failed", 1775030400, [{"code": 131047, "title": "Re-engagement message"}]))
        message.opt_in.withdraw(How.CALL, by=self.manager)
        message.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "it is not sent again"):
            message.resend(self.manager)
        with self.assertRaisesMessage(ValidationError, "for someone who may"):
            message.resend(self.rep_login)

    def test_h5_stop_withdraws_and_its_replay_never_touches_a_new_opt_in(self):
        opt_in = self.agree(on=datetime.date(2026, 3, 1))
        stop = written("wamid.in.1", "919876543210", "Stop", int(datetime.datetime(
            2026, 3, 20, 4, 0, tzinfo=datetime.timezone.utc).timestamp()))
        self.assertEqual(self.hook(stop).json(), {"withdrawn": 1})
        opt_in.refresh_from_db()
        self.assertEqual((opt_in.withdrawn_on, opt_in.withdrawn_how, opt_in.withdrawn_through),
                         (datetime.date(2026, 3, 20), "stop", "wamid.in.1"))
        again = self.agree(number="98765 43210", on=datetime.date(2026, 3, 25))
        self.assertEqual(self.hook(stop).json(), {"replayed": 1})
        crossed = written("wamid.in.2", "919876543210", "STOP", int(datetime.datetime(
            2026, 3, 21, 4, 0, tzinfo=datetime.timezone.utc).timestamp()))
        self.assertEqual(self.hook(crossed).json(), {"ignored": 1})
        self.assertEqual(self.hook(written("wamid.in.3", "919876543210", "Thanks", 1775030400)).json(),
                         {"ignored": 1})
        again.refresh_from_db()
        self.assertTrue(again.standing())


class ThroughTheApiTests(WhatsAppTestCase):
    def test_the_sales_manager_records_an_opt_in_and_its_withdrawal_never_an_edit(self):
        client = self.api(self.manager)
        made = client.post("/api/core/whatsapp-opt-ins/", {
            "contact": self.sanjay.pk, "mobile": "98765-43210", "given_on": "2026-03-01", "how": "form",
            "evidence": "Form in the customer file"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        row = made.json()
        self.assertEqual((row["mobile"], row["standing"], row["party_name"], row["recorded_by"]),
                         ("919876543210", True, "Acme", "manager"))
        # No route edits or deletes one: refused before any view (the right it would need nobody holds), 405 to a
        # superuser.
        self.assertIn(client.patch(f"/api/core/whatsapp-opt-ins/{row['id']}/", {"mobile": "1"},
                                   format="json").status_code, (403, 405))
        self.assertIn(client.delete(f"/api/core/whatsapp-opt-ins/{row['id']}/").status_code, (403, 405))
        boss = self.api(User.objects.create_superuser("boss"))
        self.assertEqual(boss.patch(f"/api/core/whatsapp-opt-ins/{row['id']}/", {"mobile": "1"},
                                    format="json").status_code, 405)
        self.assertEqual(boss.delete(f"/api/core/whatsapp-opt-ins/{row['id']}/").status_code, 405)
        self.assertEqual(WhatsAppOptIn.objects.get().mobile, "919876543210")
        withdrawn = client.post(f"/api/core/whatsapp-opt-ins/{row['id']}/withdraw/",
                                {"how": "call", "on": "2026-03-05", "note": "Rang to say stop"}, format="json")
        self.assertEqual(withdrawn.status_code, 200, withdrawn.content)
        self.assertEqual((withdrawn.json()["withdrawn_on"], withdrawn.json()["withdrawn_by_name"]),
                         ("2026-03-05", "manager"))
        twice = client.post(f"/api/core/whatsapp-opt-ins/{row['id']}/withdraw/", {"how": "call"}, format="json")
        self.assertEqual(twice.status_code, 400)
        stop = client.post("/api/core/whatsapp-opt-ins/", {"contact": self.sanjay.pk, "mobile": "98765-43210",
                                                           "given_on": "2026-03-06", "how": "form"}, format="json")
        self.assertEqual(client.post(f"/api/core/whatsapp-opt-ins/{stop.json()['id']}/withdraw/", {"how": "stop"},
                                     format="json").status_code, 400)

    def test_w16_a_sales_rep_reads_no_messages_and_records_no_opt_in(self):
        self.agree()
        self.rule()
        self.post_invoice()
        message = WhatsAppMessage.objects.get()
        client = self.api(self.rep_login)
        self.assertEqual(client.get("/api/core/whatsapp-messages/").status_code, 403)
        self.assertEqual(client.post(f"/api/core/whatsapp-messages/{message.pk}/resend/", {},
                                     format="json").status_code, 403)
        self.assertEqual(client.post("/api/core/whatsapp-opt-ins/", {
            "contact": self.meena.pk, "mobile": "98111 22233", "given_on": "2026-03-01", "how": "form"},
            format="json").status_code, 403)
        self.assertEqual(client.get("/api/core/whatsapp-templates/").status_code, 403)

    def test_a_records_messages_are_read_with_the_record(self):
        self.agree()
        self.rule()
        invoice = self.post_invoice()
        rows = self.api(self.manager).get("/api/core/whatsapp-messages/",
                                          {"model": "sales.invoice", "id": invoice.pk}).json()
        self.assertEqual([(row["contact_name"], row["status"], row["record"]) for row in rows],
                         [("Sanjay Patil", "accepted", str(invoice))])
        other = self.bill(self.make_order(), on=datetime.date(2026, 3, 2))
        self.assertEqual(self.api(self.manager).get("/api/core/whatsapp-messages/",
                                                    {"model": "sales.invoice", "id": other.pk}).json(), [])

    def test_the_controller_sets_up_a_whatsapp_rule_on_screen(self):
        controller = User.objects.create_user("keeper")
        controller.groups.add(*Group.objects.filter(name__in=["Controller", "AR Manager"]))
        client = self.api(controller)
        kinds = client.get("/api/core/rules/kinds/").json()
        invoice_kind = next(one for one in kinds["kinds"] if one["model"] == "sales.invoice")
        self.assertIn("customer", [one["key"] for one in invoice_kind["parties"]])
        self.assertIn("total", [one["key"] for one in invoice_kind["fills"]])
        self.assertIn(["whatsapp", "Send a WhatsApp message"], kinds["actions"])
        made = client.post("/api/core/rules/", {
            "name": "Invoices sent", "active": True, "model": kind(Invoice).pk, "event": "posted",
            "action": "whatsapp", "whatsapp_template": self.template.pk, "whatsapp_to": "customer",
            "whatsapp_params": "number, total, due_date", "conditions": []}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        self.assertEqual((made.json()["whatsapp_params"], Rule.objects.get().whatsapp_params),
                         ("number, total, due_date", ["number", "total", "due_date"]))
        templates = client.post("/api/core/whatsapp-templates/", {
            "purpose": "Dispatched", "name": "dispatched", "language": "en",
            "body": "Your goods left on {{1}} under e-way bill {{2}}."}, format="json")
        self.assertEqual((templates.status_code, templates.json()["places"]), (201, 2))


class WhatsAppReviewTests(WhatsAppTestCase):
    """The review of w3-portal: a contact who left, a template given a place its rule does not fill, the settings."""

    def test_a_failed_message_is_not_sent_again_to_a_contact_who_has_left(self):
        # Sanjay's first message was refused by the provider; he is then marked as no longer at Acme, and a rule
        # would write to nobody. Send again still wrote to him, with the invoice's number, amount and due date.
        from apps.core.whatsapp import standing_opt_ins

        self.agree()
        self.rule()
        Fake.refuse_next.append("Refused by WhatsApp (131026): Message undeliverable.")
        self.post_invoice()
        message = WhatsAppMessage.objects.get()
        self.assertEqual((message.status, len(Fake.outbox)), ("failed", 0))
        client = self.api(self.manager)
        listed = client.get("/api/core/whatsapp-messages/", {"status": "failed"}).json()
        self.assertEqual([row["may_resend"] for row in listed], [True])
        self.sanjay.is_active = False
        self.sanjay.save()
        self.assertEqual(standing_opt_ins(self.customer), [])
        listed = client.get("/api/core/whatsapp-messages/", {"status": "failed"}).json()
        self.assertEqual([row["may_resend"] for row in listed], [False])
        with self.assertRaisesMessage(ValidationError, "Sanjay Patil is no longer an active contact of Acme: it is not "
                                                       "sent again."):
            with self.captureOnCommitCallbacks(execute=True):
                message.resend(by=self.manager)
        self.assertEqual((WhatsAppMessage.objects.count(), len(Fake.outbox)), (1, 0))
        # Switched off, the template is not sent again either, and the screen does not offer it.
        self.sanjay.is_active = True
        self.sanjay.save()
        self.template.active = False
        self.template.save()
        self.assertEqual([row["may_resend"] for row in client.get("/api/core/whatsapp-messages/").json()], [False])

    def test_a_template_a_rule_sends_keeps_its_places(self):
        # The rule fills 3 places (number, total, due_date); the template, not yet sent, was given a fourth.
        self.agree()
        rule = self.rule()
        self.template.body = BODY + " Ref {{4}}."
        with self.assertRaisesMessage(ValidationError, "Invoices sent on WhatsApp fills 3 places of Invoice sent "
                                                       "(invoice_sent, en); a body with 4 would leave it sending nothing."):
            self.template.save()
        # Its words may change while its places stay as the rule fills them.
        self.template.body = "Dear customer, invoice {{1}} of Rs {{2}} falls due on {{3}}."
        self.template.save()
        # A mismatch that reaches a run all the same (a body changed in the database) is kept on the rule's runs:
        # it raised in the on_commit callback, which swallowed it, and nothing was kept or sent.
        WhatsAppTemplate.objects.filter(pk=self.template.pk).update(body=BODY + " Ref {{4}}.")
        self.post_invoice()
        self.assertEqual(list(RuleRun.objects.filter(rule=rule).values_list("done", "words")), [
            (False, "Not sent: invoice_sent has 4 places and the rule fills 3; say what fills each in the rule.")])
        self.assertEqual((WhatsAppMessage.objects.count(), len(Fake.outbox)), (0, 0))

    def test_whatsapp_is_set_up_from_the_environment(self):
        # A server set up through its environment: config/settings.py read none of these, so nothing was ever sent.
        import importlib.util
        import os
        from pathlib import Path
        from unittest import mock

        from django.conf import settings as django_settings

        given = {"WHATSAPP_PROVIDER": "meta", "WHATSAPP_TOKEN": "a-token", "WHATSAPP_PHONE_NUMBER_ID": "1234567890",
                 "WHATSAPP_APP_SECRET": "a-secret", "WHATSAPP_VERIFY_TOKEN": "verify-me"}
        path = Path(django_settings.BASE_DIR) / "config" / "settings.py"
        with mock.patch.dict(os.environ, given):
            spec = importlib.util.spec_from_file_location("settings_as_deployed", path)
            deployed = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(deployed)
        self.assertEqual({name: getattr(deployed, name, None) for name in given}, given)
        with mock.patch.dict(os.environ, {name: "" for name in given}):
            spec.loader.exec_module(deployed)
        self.assertEqual({getattr(deployed, name) for name in given}, {""})


def _perm(label):
    from django.contrib.auth.models import Permission

    app, codename = label.split(".")
    return Permission.objects.get(content_type__app_label=app, codename=codename)


class RuleMakerReviewTests(WhatsAppTestCase):
    """The review of w3-portal: what is asked of a rule's maker at save is asked at every run, and a maker who left."""

    def maker(self, name, *perms):
        user = User.objects.create_user(name)
        user.user_permissions.add(*[_perm(label) for label in perms])
        return User.objects.get(pk=user.pk)

    def keeper(self):
        # The Controller keeps the plant's rules (setup_roles: core.rule in full) and reads the invoices they watch: a
        # to-do goes only to someone who can open the rule (O869).
        keeper = User.objects.create_user("keeper")
        keeper.groups.add(Group.objects.get(name="Controller"))
        return keeper

    def test_a_whatsapp_rule_stops_sending_what_its_maker_can_no_longer_read(self):
        # vikram reads invoices, orders and parties, and sets up a rule sending each order's reference. He loses
        # sales.view_salesorder: the rule went on sending SECRET-REF-77, though it would be refused at save.
        self.agree()
        vikram = self.maker("vikram", "sales.view_invoice", "sales.view_salesorder", "core.view_party",
                            "core.add_rule", "core.view_rule")
        rule = Rule.objects.create(name="Invoices sent on WhatsApp", model=kind(Invoice), event="posted",
                                   action="whatsapp", whatsapp_template=self.template, whatsapp_to="customer",
                                   whatsapp_params=["number", "sales_order__reference", "due_date"],
                                   created_by=vikram, updated_by=vikram)
        vikram.user_permissions.remove(_perm("sales.view_salesorder"))
        order = self.make_order()
        SalesOrder.objects.filter(pk=order.pk).update(reference="SECRET-REF-77")
        order.refresh_from_db()
        with self.captureOnCommitCallbacks(execute=True):
            self.bill(order, on=datetime.date(2026, 3, 2))
        said = "vikram may not read sales orders; a rule sends only what whoever sets it up may read."
        self.assertEqual(list(RuleRun.objects.filter(rule=rule).values_list("done", "words")), [(False, "Refused: " + said)])
        self.assertEqual((WhatsAppMessage.objects.count(), len(Fake.outbox)), (0, 0))
        rule.updated_by = User.objects.get(pk=vikram.pk)
        with self.assertRaisesMessage(ValidationError, said):
            rule.save()

    def test_a_rule_goes_on_when_its_maker_leaves_and_its_keepers_are_told(self):
        # anita reads invoices and sets up "Tell AR of posted invoices". She leaves: every run said "Refused: anita may
        # not read invoices", though her roles still let her, and nobody was told the rule had stopped.
        from apps.core.chatter import FollowUp
        from apps.core.notifications import Notification

        keeper = self.keeper()
        anita = self.maker("anita", "sales.view_invoice", "core.add_rule", "core.view_rule")
        rule = Rule.objects.create(name="Tell AR of posted invoices", model=kind(Invoice), event="posted",
                                   action="notify", notify_role=Group.objects.get(name="AR Manager"),
                                   message="Posted", created_by=anita, updated_by=anita)
        self.post_invoice()
        anita.is_active = False
        anita.save()
        todo = FollowUp.objects.get(assigned_to=keeper)
        self.assertEqual((todo.summary, todo.object_id, todo.link),
                         ("Rule 'Tell AR of posted invoices' set up by anita: take it over or switch it off", rule.pk,
                          f"/open/core.rule/{rule.pk}"))
        self.assertIn("anita no longer signs in. The rule still acts", todo.note)
        before = Notification.objects.count()
        self.post_invoice()
        runs = list(RuleRun.objects.filter(rule=rule).order_by("pk").values_list("done", "words"))
        self.assertEqual([done for done, _words in runs], [True, True])
        self.assertTrue(runs[-1][1].startswith("Told 1 in AR Manager: Posted: INV-2026-00002"), runs[-1][1])
        self.assertEqual(Notification.objects.count() - before, 1)
        # Saved again, she is told of once: one to-do a rule and keeper while it is open.
        anita.save()
        self.assertEqual(FollowUp.objects.filter(assigned_to=keeper).count(), 1)

    def test_a_rule_whose_maker_loses_its_right_stops_and_its_keepers_are_told(self):
        from apps.core.chatter import FollowUp

        keeper = self.keeper()
        anita = self.maker("anita", "sales.view_invoice", "core.add_rule", "core.view_rule")
        rule = Rule.objects.create(name="Tell AR of posted invoices", model=kind(Invoice), event="posted",
                                   action="notify", notify_role=Group.objects.get(name="AR Manager"),
                                   message="Posted", created_by=anita, updated_by=anita)
        anita.user_permissions.remove(_perm("sales.view_invoice"))
        said = ("anita may not read invoices; a rule tells whoever sets it up which of them it ran on, and so what "
                "its conditions found in them.")
        todo = FollowUp.objects.get(assigned_to=keeper)
        self.assertEqual((todo.object_id, todo.note), (rule.pk, "It no longer acts: " + said))
        self.post_invoice()
        self.assertEqual(list(RuleRun.objects.filter(rule=rule).values_list("done", "words")), [(False, "Refused: " + said)])
