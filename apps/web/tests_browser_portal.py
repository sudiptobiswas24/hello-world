"""
The customer portal in the browser, as the people who use it (w3-portal; calc_w3-portal/portal_scenarios.py).

Acme's buyer signs in at /portal/ with the password and the code from their phone, reads what Acme owes (600.00 of
an invoice of 1,000.00, all of it overdue), the order's 10 sacks sent and none to come, the batch the challan
names, the statement's closing 600.00, and downloads the invoice's PDF. They raise a complaint naming the batch they
were sent, are told in words that a batch never sent to them is not theirs to name, approve the artwork sent to
them and take the answer back. An office address and another customer's order are not theirs. The Sales Manager
gives a new person at Acme an account, closes it and reopens it; a Sales Rep is offered none of it.
"""

import datetime
import re
from decimal import Decimal

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from django.core import mail

from apps.core.models import Currency, ExchangeRate
from apps.manufacturing.complaints import Complaint
from apps.portal.models import AccountStatus, PortalAccount
from apps.portal.tests import MARCH, PortalFixture
from apps.sales.models import SalesOrder, SalesOrderLine

from .tests_browser import PASSWORD, BrowserTestCase

# The refusals the tests ask for, as the browser logs them.
REFUSED = "Failed to load resource: the server responded with a status of 400 (Bad Request)"
NOT_FOUND = "Failed to load resource: the server responded with a status of 404 (Not Found)"


class PortalInTheBrowserTests(PortalFixture, BrowserTestCase):
    def setUp(self):
        super().setUp()
        self.build_portal()
        for login in (self.ravi.user, self.manager):
            login.set_password(PASSWORD)
            login.save()

    def open_portal(self):
        page = self.sign_in(self.ravi.user, "/portal/")
        # The page draws nothing of the account until it has read it: wait for its figures, never a fixed time.
        expect(page.get_by_role("heading", name="Your account")).to_be_visible()
        return page

    def go(self, page, name):
        page.get_by_role("navigation", name="Portal").get_by_role("link", name=name, exact=True).click()

    def test_the_buyer_reads_their_account_and_downloads_the_invoice(self):
        page = self.open_portal()
        self.assertTrue(page.url.endswith("/portal/"))
        expect(page.get_by_test_id("amount-due")).to_have_text("600.00")
        expect(page.get_by_test_id("overdue")).to_have_text("600.00")
        expect(page.get_by_test_id("artwork-waiting")).to_have_text("1")

        self.go(page, "Invoices")
        row = page.get_by_test_id(f"invoice-{self.a_invoice.number}")
        expect(row).to_contain_text("1,000.00")
        expect(row).to_contain_text("600.00")
        expect(row).to_contain_text("Overdue")
        # Another customer's invoice is not on their list.
        expect(page.locator("tbody tr")).to_have_count(1)
        pdf = row.get_by_role("link", name="PDF")
        href = pdf.get_attribute("href")
        self.assertEqual(href, f"/api/portal/invoices/{self.a_invoice.pk}/pdf/")
        answer = page.request.get(f"{self.live_server_url}{href}")
        self.assertEqual((answer.status, answer.headers["content-type"]), (200, "application/pdf"))
        self.assertTrue(answer.body().startswith(b"%PDF"))

        self.go(page, "Orders")
        page.get_by_role("link", name=self.a_order.number).click()
        expect(page.get_by_test_id("order-total")).to_have_text("USD 1,000.00")
        expect(page.get_by_test_id("sent")).to_have_text("10")
        expect(page.get_by_test_id("to-come")).to_have_text("0")
        page.get_by_role("link", name=self.a_delivery.number).click()
        expect(page.get_by_test_id("batches")).to_have_text("LOT-A1")

        self.go(page, "Statement")
        expect(page.get_by_test_id("closing-balance")).to_have_text("600.00")
        self.go(page, "Tenders")
        expect(page.get_by_role("cell", name="ACME/T/7")).to_be_visible()
        self.go(page, "Samples")
        expect(page.get_by_role("link", name=self.a_sample.number)).to_be_visible()
        self.assertEqual(self.problems, [])

    def test_a_cancelled_order_offers_no_papers_and_two_currencies_read_one_at_a_time(self):
        # The review of w3-portal (calc_w3-portal/review_fix_scenarios.py). Acme is billed once more, in EUR: 2 x 50.00
        # at 1.10. The summary waited on a statement in no currency, which sales refuses across two, and drew nothing.
        eur = Currency.objects.create(code="EUR", name="Euro")
        ExchangeRate.objects.create(currency=eur, rate=Decimal("1.10"), valid_from=datetime.date(2026, 1, 1))
        in_euros = SalesOrder.objects.create(customer=self.customer, order_date=MARCH, currency=eur)
        SalesOrderLine.objects.create(order=in_euros, item=self.item, uom=self.uom, quantity=Decimal("2"),
                                      unit_price=Decimal("50"), revenue_account=self.revenue)
        in_euros.confirm()
        self.ship(in_euros, "2")
        self.bill(in_euros, on=MARCH)
        to_cancel = self.order_for(self.customer, "4", "100")

        page = self.open_portal()
        # 600.00 of the dollar invoice and 100.00 EUR at 1.10: 710.00 in the company's own dollars.
        expect(page.get_by_test_id("amount-due")).to_have_text("710.00")
        expect(page.get_by_label("Overdue in USD")).to_contain_text("600.00")
        expect(page.get_by_label("Overdue in EUR")).to_contain_text("100.00")
        page.get_by_label("Overdue in EUR").click()
        expect(page.get_by_role("heading", name="Statement of account")).to_be_visible()
        expect(page.get_by_label("Currency")).to_have_value("EUR")
        expect(page.get_by_test_id("closing-balance")).to_have_text("100.00")
        page.get_by_label("Currency").select_option("USD")
        expect(page.get_by_test_id("closing-balance")).to_have_text("600.00")

        # The order as confirmed offers both its papers; once cancelled, neither.
        self.go(page, "Orders")
        page.get_by_role("link", name=to_cancel.number).click()
        expect(page.get_by_test_id("order-total")).to_have_text("USD 400.00")
        expect(page.get_by_role("link", name="Order acknowledgement (PDF)")).to_be_visible()
        expect(page.get_by_role("link", name="Proforma invoice (PDF)")).to_be_visible()
        to_cancel.cancel()
        page.reload()
        # Absent only once the page has drawn the order again: its status, which only the cancelled order shows.
        expect(page.get_by_text("Cancelled", exact=False).first).to_be_visible()
        expect(page.get_by_test_id("order-total")).to_have_text("USD 400.00")
        expect(self.links(page, "Order acknowledgement (PDF)")).to_have_count(0)
        expect(self.links(page, "Proforma invoice (PDF)")).to_have_count(0)
        answer = page.request.get(f"{self.live_server_url}/api/portal/orders/{to_cancel.pk}/pdf/?kind=proforma")
        self.assertEqual(answer.status, 400)
        self.assertEqual(answer.json(), {"kind": ["This order is cancelled; nothing of it is sent."]})
        self.assertEqual(self.problems, [])

    def test_the_buyer_raises_a_complaint_on_the_batch_they_were_sent(self):
        page = self.open_portal()
        self.go(page, "Complaints")
        expect(page.get_by_test_id(f"complaint-{self.a_complaint.number}")).to_be_visible()
        page.get_by_role("link", name="Raise a complaint").click()
        page.get_by_label("What is wrong").select_option(label="Strength or bursting")
        page.get_by_label("Tell us what you found").fill("Bags burst when filled to 40 kg")
        page.get_by_label("How many are affected").fill("20")
        # A batch never sent to them, first: refused in words, and nothing raised.
        page.get_by_label("Batch codes").fill("LOT-B9")
        page.get_by_role("button", name="Raise the complaint").click()
        expect(page.locator(".field-error")).to_have_text(
            "No batch LOT-B9 was shipped to you: give the code on the bag's label.")
        self.assertFalse(Complaint.objects.filter(description="Bags burst when filled to 40 kg").exists())

        page.get_by_label("Batch codes").fill("LOT-A1")
        page.get_by_role("button", name="Raise the complaint").click()
        self.toast(page, "Your complaint is raised")
        made = Complaint.objects.get(description="Bags burst when filled to 40 kg")
        row = page.get_by_test_id(f"complaint-{made.number}")
        expect(row).to_contain_text("LOT-A1")
        expect(row).to_contain_text("Open")
        self.assertEqual((made.customer, made.created_by), (self.customer, self.ravi.user))
        self.assertEqual(self.problems, [REFUSED])

    def test_the_buyer_approves_the_artwork_and_takes_the_answer_back(self):
        page = self.open_portal()
        self.go(page, "Artwork")
        card = page.get_by_test_id(f"artwork-{self.a_version.pk}")
        expect(card.get_by_test_id("artwork-status")).to_have_text("Sent to the customer")
        card.get_by_role("button", name="Approve").click()
        self.toast(page, "is approved")
        expect(card.get_by_test_id("artwork-status")).to_have_text("Approved by the customer")
        expect(card).to_contain_text("by Ravi Kumar (portal)")
        self.a_version.refresh_from_db()
        self.assertEqual((self.a_version.status, self.a_version.decided_by), ("approved", "Ravi Kumar (portal)"))

        card.get_by_label("Why you take your answer back").fill("Our marketing wants another look")
        card.get_by_role("button", name="Take my answer back").click()
        self.toast(page, "is taken back")
        expect(card.get_by_test_id("artwork-status")).to_have_text("Sent to the customer")
        # The reason for taking it back is not carried into the next answer's note.
        expect(card.get_by_label("Your note")).to_have_value("")
        # A rejection says what to change, or is refused in words.
        card.get_by_role("button", name="Reject").click()
        self.toast(page, "Say what the customer asked to change.")
        card.get_by_label("Your note").fill("Print the grade in red")
        card.get_by_role("button", name="Reject").click()
        expect(card.get_by_test_id("artwork-status")).to_have_text("Rejected by the customer")
        self.a_version.refresh_from_db()
        self.assertEqual((self.a_version.status, self.a_version.decision_note), ("rejected", "Print the grade in red"))
        self.assertEqual(self.problems, [REFUSED])

    def test_the_office_and_other_customers_are_not_theirs(self):
        page = self.open_portal()
        # The office's application sends them back to the portal.
        page.goto(f"{self.live_server_url}/app/sales/invoices")
        expect(page.get_by_role("heading", name="Your account")).to_be_visible()
        self.assertTrue(page.url.endswith("/portal/"))
        # Another customer's order, by its address: not there.
        page.goto(f"{self.live_server_url}/portal/orders/{self.b_order.pk}")
        expect(page.get_by_role("heading", name="Not found")).to_be_visible()
        expect(page.get_by_text("Bharat")).to_have_count(0)
        self.assertEqual([problem for problem in self.problems if problem != NOT_FOUND],
                         [f"404 {self.live_server_url}/api/portal/orders/{self.b_order.pk}/"])
        self.problems.clear()
        # Signed out, they are at the sign-in page.
        page.get_by_role("button", name="Sign out").click()
        page.wait_for_url(re.compile(r"/accounts/login/"))
        expect(page.locator("#id_username")).to_be_visible()
        self.assertEqual(self.problems, [])

    def test_the_sales_manager_gives_an_account_closes_it_and_reopens_it(self):
        mail.outbox.clear()
        page = self.sign_in(self.manager, "/app/sales/portal-accounts/new")
        page.get_by_role("combobox", name="Customer").fill("Acme")
        page.get_by_role("option", name=re.compile("C-1 · Acme")).click()
        page.get_by_label("Person").fill("Meena Iyer")
        page.get_by_label("Their own email").fill("meena@acme.example")
        page.get_by_role("button", name="Create", exact=True).click()
        page.wait_for_url(re.compile(r"/sales/portal-accounts/\d+$"))
        account = PortalAccount.objects.get(email="meena@acme.example")
        expect(page.get_by_role("heading", name="Meena Iyer · Acme")).to_be_visible()
        self.assertEqual([message.to for message in mail.outbox], [["meena@acme.example"]])

        page.get_by_role("button", name="Close").click()
        form = page.get_by_role("form", name="Close")
        form.get_by_label("Why").fill("Left Acme")
        form.get_by_role("button", name="Close").click()
        self.toast(page, "Closed: they are signed out")
        account.refresh_from_db()
        self.assertEqual((account.status, account.closed_reason, account.user.is_active),
                         (AccountStatus.CLOSED, "Left Acme", False))

        page.get_by_role("button", name="Reopen").click()
        form = page.get_by_role("form", name="Reopen")
        form.get_by_label("Why").fill("Back at Acme")
        form.get_by_role("button", name="Reopen").click()
        self.toast(page, "Reopened, and invited again")
        account.refresh_from_db()
        self.assertEqual((account.status, account.user.is_active, len(mail.outbox)), (AccountStatus.OPEN, True, 2))
        self.assertEqual(self.problems, [])

        # A Sales Rep is offered no portal accounts at all.
        rep = self.sign_in(self.person("Sales Rep"), "/app/sales/orders", page=self.new_page())
        expect(rep.get_by_role("heading", name="Orders", exact=True)).to_be_visible()
        expect(self.links(rep, "Portal accounts")).to_have_count(0)
        self.assertEqual(self.problems, [])
