"""
WhatsApp in the browser, as the people who use it (w3-portal part 2; calc_w3-portal/whatsapp_scenarios.py).

The Controller enters the template WhatsApp approved and a rule that sends it when an invoice is posted, to the
customer's people, filled with the invoice's number and total. The AR Manager records that Acme's buyer agreed, on a
signed form, posts an invoice of 1,000.00 from its screen and reads on it the message sent, to 919876543210, accepted
by the provider. The provider then says it failed: the AR Manager finds it under Failed, sends it again (once: the
button is gone after), and records the buyer's withdrawal. A Sales Rep is offered none of it.
"""

import datetime
import hashlib
import hmac
import json
import re

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from django.test import Client, override_settings

from apps.core.models import Contact
from apps.core.rules import Rule
from apps.core.whatsapp import Fake, WhatsAppMessage, WhatsAppOptIn, WhatsAppTemplate

from .tests_browser import BrowserTestCase

SECRET = "app-secret"


@override_settings(WHATSAPP_PROVIDER="fake", WHATSAPP_APP_SECRET=SECRET)
class WhatsAppInTheBrowserTests(BrowserTestCase):
    def setUp(self):
        super().setUp()
        Fake.reset()
        self.sanjay = Contact.objects.create(party=self.customer, first_name="Sanjay", last_name="Patil",
                                             mobile="+91 98765 43210")
        self.draft = self.invoice(self.customer, datetime.date(2026, 3, 2), "1000.00", post=False)

    def tearDown(self):
        super().tearDown()
        from apps.core import rules

        rules.forget_watched(known=set())

    def failed_at_the_provider(self, provider_id):
        body = {"object": "whatsapp_business_account", "entry": [{"id": "1", "changes": [{"field": "messages", "value": {
            "statuses": [{"id": provider_id, "status": "failed", "timestamp": "1775030400",
                          "errors": [{"code": 131026, "title": "Message undeliverable"}]}]}}]}]}
        raw = json.dumps(body).encode()
        answer = Client().generic("POST", "/api/core/whatsapp/webhook/", raw, content_type="application/json",
                                  HTTP_X_HUB_SIGNATURE_256="sha256=" + hmac.new(SECRET.encode(), raw,
                                                                                hashlib.sha256).hexdigest())
        self.assertEqual(answer.json(), {"applied": 1})

    def test_the_controller_sets_it_up_the_ar_manager_sends_resends_once_and_withdraws(self):
        page = self.sign_in(self.person("Controller"), "/app/settings/whatsapp-templates/new")
        page.get_by_label("For", exact=True).fill("Invoice sent")
        page.get_by_label("Name at WhatsApp").fill("invoice_sent")
        page.get_by_label("Body").fill("Dear customer, invoice {{1}} for Rs {{2}} is on your account.")
        page.get_by_role("button", name="Create", exact=True).click()
        expect(page.get_by_role("heading", name="Invoice sent")).to_be_visible()
        self.assertEqual(WhatsAppTemplate.objects.get().places(), 2)

        page.goto(f"{self.live_server_url}/app/settings/rules/new")
        page.get_by_label("Name", exact=True).fill("Invoices sent on WhatsApp")
        page.get_by_label("Watches").select_option(label="Invoice (sales)")
        page.get_by_label("When it").select_option(label="Is posted")
        page.get_by_label("Then").select_option(label="Send a WhatsApp message")
        page.get_by_label("Template").select_option(label="Invoice sent (invoice_sent, 2 places)")
        page.get_by_label("To the people of").select_option(label="Customer")
        page.get_by_label("Fills its places with").fill("number, total")
        page.get_by_label("On", exact=True).check()
        page.get_by_role("button", name="Create", exact=True).click()
        expect(page.get_by_role("heading", name="Invoices sent on WhatsApp")).to_be_visible()
        rule = Rule.objects.get()
        self.assertEqual((rule.active, rule.whatsapp_to, rule.whatsapp_params), (True, "customer", ["number", "total"]))
        self.assertEqual(self.problems, [])

        # The AR Manager records that Acme's buyer agreed.
        manager = self.person("AR Manager")
        theirs = self.sign_in(manager, "/app/sales/whatsapp-opt-ins/new", page=self.new_page())
        theirs.get_by_role("combobox", name="Contact").fill("Sanjay")
        theirs.get_by_role("option", name=re.compile("Sanjay Patil · Acme")).click()
        theirs.get_by_label("Number").fill("+91 98765 43210")
        theirs.get_by_label("Proof kept").fill("Signed form in Acme's file")
        theirs.get_by_role("button", name="Create", exact=True).click()
        expect(theirs.get_by_role("heading", name="Sanjay Patil · Acme")).to_be_visible()
        opt_in = WhatsAppOptIn.objects.get()
        self.assertEqual((opt_in.mobile, opt_in.how, opt_in.created_by), ("919876543210", "form", manager))

        # Posted from its screen: the message is kept on the invoice, with the figures it carried.
        theirs.goto(f"{self.live_server_url}/app/sales/invoices/{self.draft.pk}")
        theirs.get_by_role("button", name="Post").click()
        self.toast(theirs, "posted")
        self.draft.refresh_from_db()
        message = WhatsAppMessage.objects.get()
        self.assertEqual((message.parameters, message.to_number, message.status),
                         ([self.draft.number, "1,000.00"], "919876543210", "accepted"))
        theirs.reload()
        panel = theirs.get_by_role("region", name="WhatsApp messages")
        expect(panel).to_contain_text("Invoice sent")
        expect(panel).to_contain_text("919876543210")
        expect(panel).to_contain_text("Accepted by the provider")

        # The provider says it failed: listed under Failed, sent again once.
        self.failed_at_the_provider(message.provider_id)
        theirs.goto(f"{self.live_server_url}/app/sales/whatsapp-messages")
        theirs.get_by_role("group", name="Narrow the list").get_by_role("button", name="Failed").click()
        expect(self.rows_of(theirs)).to_have_count(1)
        expect(self.rows_of(theirs).first).to_contain_text("(131026) Message undeliverable")
        theirs.get_by_role("link", name=re.compile(r"\d")).first.click()
        expect(theirs.get_by_role("heading", name="Invoice sent · Sanjay Patil")).to_be_visible()
        theirs.get_by_role("button", name="Send again").click()
        self.toast(theirs, "Sent again")
        again = WhatsAppMessage.objects.exclude(pk=message.pk).get()
        theirs.wait_for_url(f"**/app/sales/whatsapp-messages/{again.pk}")
        expect(theirs.get_by_text("Accepted by the provider").first).to_be_visible()
        self.assertEqual((again.resend_of, again.made_by, again.provider_id), (message, manager, "wamid.fake.2"))
        theirs.goto(f"{self.live_server_url}/app/sales/whatsapp-messages/{message.pk}")
        expect(theirs.get_by_text("#" + str(again.pk))).to_be_visible()
        expect(theirs.get_by_role("button", name="Send again")).to_have_count(0)

        # The buyer rang to say stop.
        theirs.goto(f"{self.live_server_url}/app/sales/whatsapp-opt-ins/{opt_in.pk}")
        expect(theirs.get_by_role("heading", name="Sanjay Patil · Acme")).to_be_visible()
        theirs.get_by_role("button", name="Withdraw").click()
        form = theirs.get_by_role("form", name="Withdraw")
        form.get_by_label("What they said").fill("Rang to say no more messages")
        form.get_by_role("button", name="Withdraw").click()
        self.toast(theirs, "Withdrawn: nothing more is sent to them")
        opt_in.refresh_from_db()
        self.assertEqual((opt_in.withdrawn_how, opt_in.withdrawn_note, opt_in.withdrawn_by),
                         ("call", "Rang to say no more messages", manager))
        self.assertEqual(self.problems, [])

        # A Sales Rep is offered none of it.
        rep = self.sign_in(self.person("Sales Rep"), "/app/sales/orders", page=self.new_page())
        expect(rep.get_by_role("heading", name="Orders", exact=True)).to_be_visible()
        expect(self.links(rep, "WhatsApp messages")).to_have_count(0)
        expect(self.links(rep, "WhatsApp opt-ins")).to_have_count(0)
        self.assertEqual(self.problems, [])

        # The template's reverse: sent, it is switched off by the Controller, its words kept as they were.
        template = WhatsAppTemplate.objects.get()
        page.goto(f"{self.live_server_url}/app/settings/whatsapp-templates/{template.pk}")
        expect(page.get_by_text("It has been sent")).to_be_visible()
        page.get_by_label("On", exact=True).uncheck()
        page.get_by_role("button", name="Save", exact=True).click()
        self.toast(page, "Saved")
        template.refresh_from_db()
        self.assertEqual((template.active, template.body),
                         (False, "Dear customer, invoice {{1}} for Rs {{2}} is on your account."))
        self.assertEqual(self.problems, [])

    @staticmethod
    def rows_of(page):
        return page.locator("tbody tr:not(.skeleton)")
