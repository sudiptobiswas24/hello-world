"""Invoice PDF and email, dunning, revenue reporting, and quotations."""

import datetime
from decimal import Decimal

from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings

from apps.accounting.models import Account, AccountType, Tax
from apps.core.models import (
    PartyBankAccount,
    Address,
    AddressType,
    Company,
    Contact,
    Country,
    Currency,
    Party,
    PartyRole,
    PartyRoleAssignment,
    PaymentTerms,
    UnitOfMeasure,
)
from apps.inventory.models import Item

from .models import (
    CustomerProfile,
    DunningLevel,
    DunningNotice,
    Invoice,
    InvoiceLine,
    Quotation,
    QuotationLine,
    QuotationStatus,
    SalesOrder,
    SalesOrderLine,
    revenue_report,
    run_dunning,
    send_statements,
)


class SalesDocumentTestCase(TestCase):
    def setUp(self):
        self.usd = Currency.objects.create(code="USD", name="US Dollar", symbol="$", is_base=True)
        self.uom = UnitOfMeasure.objects.create(code="each", name="Each")
        self.item = Item.objects.create(
            sku="WDG-1", name="Widget", uom=self.uom, sale_price=Decimal("10")
        )
        self.ar = Account.objects.create(code="1100", name="AR", account_type=AccountType.ASSET)
        self.revenue = Account.objects.create(
            code="4000", name="Revenue", account_type=AccountType.INCOME
        )
        self.tax_payable = Account.objects.create(
            code="2100", name="Tax Payable", account_type=AccountType.LIABILITY
        )
        self.vat = Tax.objects.create(
            code="VAT20", name="VAT 20%", rate=Decimal("20"),
            collected_account=self.tax_payable, paid_account=self.tax_payable,
        )
        Company.objects.create(
            name="Test Co", legal_name="Test Co Ltd", tax_id="GB123",
            email="billing@testco.example", base_currency=self.usd,
        )

        self.net30 = PaymentTerms.objects.create(code="NET30", name="Net 30", net_days=30)
        self.customer = Party.objects.create(
            code="C-1", name="Acme", default_currency=self.usd,
            payment_terms=self.net30, email="ap@acme.example",
        )
        PartyRoleAssignment.objects.create(party=self.customer, role=PartyRole.CUSTOMER)
        country = Country.objects.create(code="US", name="United States")
        Address.objects.create(
            party=self.customer, address_type=AddressType.BILLING, line1="1 Main St",
            city="Springfield", postal_code="12345", country=country, is_primary=True,
        )

    def make_invoice(self, quantity="10", price="10", taxes=(), post=True,
                     invoice_date=datetime.date(2026, 3, 1), customer=None):
        invoice = Invoice.objects.create(
            customer=customer or self.customer, invoice_date=invoice_date,
            receivable_account=self.ar,
        )
        line = InvoiceLine.objects.create(
            invoice=invoice, item=self.item, description="Widgets",
            quantity=Decimal(quantity), unit_price=Decimal(price),
            revenue_account=self.revenue,
        )
        if taxes:
            line.taxes.set(taxes)
        if post:
            invoice.post()
        return invoice


class InvoicePdfTests(SalesDocumentTestCase):
    def test_a_posted_invoice_renders_a_pdf(self):
        invoice = self.make_invoice(taxes=[self.vat])
        pdf = invoice.render_pdf()

        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertGreater(len(pdf), 1000)

    def test_a_reprint_draws_the_logo_it_was_issued_with(self):
        """
        O841: posted with no logo, an invoice reprints with none; posted under logo A, it prints A, and once logo B is
        uploaded its reprint still draws A, not B. The logo is kept with the rest of what was issued.
        """
        from unittest import mock

        from apps.core import company_logo
        from apps.core.tests_company_logo import picture

        bare = self.make_invoice()
        first = company_logo.upload(Company.get(), picture(), name="a.png")
        under_a = self.make_invoice()
        drawn, real = [], company_logo.drawing

        def seen(logo):
            drawn.append(logo)
            return real(logo)

        with mock.patch.object(company_logo, "drawing", side_effect=seen):
            under_a.render_pdf()
            second = company_logo.upload(Company.get(), picture(80, 40), name="b.png")
            Invoice.objects.get(pk=under_a.pk).render_pdf()
            Invoice.objects.get(pk=bare.pk).render_pdf()
        self.assertNotEqual(first.pk, second.pk)
        self.assertEqual(drawn, [first.pk, first.pk, None])

    def test_a_draft_invoice_can_be_previewed(self):
        invoice = self.make_invoice(post=False)
        self.assertTrue(invoice.render_pdf().startswith(b"%PDF-"))

    def test_a_credit_note_renders_too(self):
        invoice = self.make_invoice()
        credit_note = invoice.create_credit_note()
        self.assertTrue(credit_note.render_pdf().startswith(b"%PDF-"))

    def test_an_invoice_with_no_addresses_still_renders(self):
        bare = Party.objects.create(code="C-2", name="No Address Co")
        PartyRoleAssignment.objects.create(party=bare, role=PartyRole.CUSTOMER)
        invoice = self.make_invoice(customer=bare)
        self.assertTrue(invoice.render_pdf().startswith(b"%PDF-"))

    def test_angle_brackets_and_ampersands_in_a_party_print_as_typed(self):
        """O319: reportlab read "<Raipur>" as a tag and printed "Sharma  & Sons"."""
        from apps.core.documents import printed_text

        self.customer.name = "Sharma <Raipur> & Sons"
        self.customer.legal_name = "Sharma's <Raipur> & Sons"
        self.customer.save()
        self.customer.addresses.update(line1="Plot <7> & 8, GIDC")
        invoice = self.make_invoice(post=False)
        invoice.lines.update(description="Sacks <50 kg> & liners")
        with printed_text() as seen:
            self.assertTrue(invoice.render_pdf().startswith(b"%PDF-"))
        printed = "\n".join(seen)
        self.assertIn("Sharma's <Raipur> & Sons", printed)
        self.assertIn("Plot <7> & 8, GIDC", printed)
        self.assertIn("Sacks <50 kg> & liners", printed)
        with printed_text() as seen:
            invoice.post()
            invoice.refresh_from_db()
            self.assertTrue(invoice.render_pdf().startswith(b"%PDF-"))
        self.assertIn("Sharma's <Raipur> & Sons", "\n".join(seen))  # the tax invoice prints what it was issued as
        # The markup the layout means still prints as markup, not as text.
        self.assertNotIn("<b>", printed)
        self.assertNotIn("<br/>", printed)


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class InvoiceEmailTests(SalesDocumentTestCase):
    def test_sending_attaches_the_pdf(self):
        invoice = self.make_invoice(taxes=[self.vat])
        recipient = invoice.email_to_customer()

        self.assertEqual(recipient, "ap@acme.example")
        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertIn(invoice.number, message.subject)
        self.assertEqual(message.to, ["ap@acme.example"])
        name, content, mimetype = message.attachments[0]
        self.assertEqual(name, f"{invoice.number}.pdf")
        self.assertEqual(mimetype, "application/pdf")
        self.assertTrue(content.startswith(b"%PDF-"))

    def test_sending_records_when_it_went(self):
        invoice = self.make_invoice()
        self.assertIsNone(invoice.sent_at)
        invoice.email_to_customer()
        invoice.refresh_from_db()
        self.assertIsNotNone(invoice.sent_at)

    def test_a_primary_contact_beats_the_party_address(self):
        Contact.objects.create(
            party=self.customer, first_name="Ada", email="ada@acme.example", is_primary=True
        )
        invoice = self.make_invoice()
        self.assertEqual(invoice.email_to_customer(), "ada@acme.example")

    def test_an_explicit_recipient_wins(self):
        invoice = self.make_invoice()
        self.assertEqual(
            invoice.email_to_customer(to="someone.else@acme.example"),
            "someone.else@acme.example",
        )

    def test_a_draft_invoice_cannot_be_sent(self):
        invoice = self.make_invoice(post=False)
        with self.assertRaises(ValidationError):
            invoice.email_to_customer()

    def test_a_customer_with_no_email_fails_loudly(self):
        silent = Party.objects.create(code="C-3", name="Unreachable")
        PartyRoleAssignment.objects.create(party=silent, role=PartyRole.CUSTOMER)
        invoice = self.make_invoice(customer=silent)
        with self.assertRaises(ValidationError):
            invoice.email_to_customer()
        self.assertEqual(len(mail.outbox), 0)


@override_settings(EMAIL_BACKEND="apps.core.mail.NotConfiguredBackend")
class NoMailServerTests(SalesDocumentTestCase):
    """A server nobody has given a mail server says so, and records nothing as sent."""

    def test_sending_an_invoice_is_refused_in_a_sentence(self):
        from django.contrib.auth.models import User
        from rest_framework.test import APIClient

        invoice = self.make_invoice()
        client = APIClient()
        client.force_authenticate(User.objects.create_superuser("clerk"))
        response = client.post(f"/api/sales/invoices/{invoice.pk}/send/")
        invoice.refresh_from_db()
        self.assertEqual((response.status_code, invoice.sent_at), (400, None))
        self.assertIn("Email is not set up on this server", response.content.decode())

    def test_nor_is_a_reminder_left_behind(self):
        DunningLevel.objects.create(name="Gentle reminder", days_overdue=7)
        invoice = self.make_invoice()
        with self.assertRaisesMessage(ValidationError, "Email is not set up"):
            run_dunning(as_of=datetime.date(2026, 4, 10))
        self.assertFalse(invoice.dunning_notices.exists())


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class DunningTests(SalesDocumentTestCase):
    def setUp(self):
        super().setUp()
        self.gentle = DunningLevel.objects.create(name="Gentle reminder", days_overdue=7)
        self.firm = DunningLevel.objects.create(name="Firm reminder", days_overdue=30)
        self.final = DunningLevel.objects.create(name="Final notice", days_overdue=60)

    def test_an_invoice_not_yet_due_is_left_alone(self):
        self.make_invoice()  # due 2026-03-31
        self.assertEqual(run_dunning(as_of=datetime.date(2026, 3, 15)), ([], []))

    def test_the_first_level_fires_once_overdue(self):
        invoice = self.make_invoice()
        notices, _ = run_dunning(as_of=datetime.date(2026, 4, 10))  # 10 days over

        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0].level, self.gentle)
        self.assertEqual(notices[0].invoice, invoice)
        self.assertEqual(len(mail.outbox), 1)

    def test_a_reminder_that_never_went_is_not_counted_as_sent(self):
        # Found in review: the notice was written before the email went,
        # outside any transaction. A mail server that refused left a
        # notice behind, and the next run, seeing that level "sent",
        # never chased the customer at it again.
        from unittest.mock import patch

        invoice = self.make_invoice()
        with patch("django.core.mail.EmailMessage.send", side_effect=OSError("refused")):
            # Handed back, not raised: a refusal raised stopped the run at this invoice, every one after it
            # unchased (O673).
            self.assertEqual(run_dunning(as_of=datetime.date(2026, 4, 10)),
                             ([], [(invoice, "The connection to the mail server failed: refused.")]))
        self.assertFalse(invoice.dunning_notices.exists())
        notices, _ = run_dunning(as_of=datetime.date(2026, 4, 10))
        self.assertEqual(([n.level for n in notices], len(mail.outbox)), ([self.gentle], 1))

    def test_the_same_level_is_never_sent_twice(self):
        self.make_invoice()
        run_dunning(as_of=datetime.date(2026, 4, 10))
        self.assertEqual(run_dunning(as_of=datetime.date(2026, 4, 12)), ([], []))

    def test_it_escalates_as_the_debt_ages(self):
        self.make_invoice()
        run_dunning(as_of=datetime.date(2026, 4, 10))   # gentle
        second, _ = run_dunning(as_of=datetime.date(2026, 5, 10))  # 40 days -> firm
        self.assertEqual(second[0].level, self.firm)

    def test_it_jumps_straight_to_the_level_reached(self):
        """A long-ignored invoice shouldn't be sent the earlier reminders too."""
        self.make_invoice()
        notices, _ = run_dunning(as_of=datetime.date(2026, 7, 1))  # ~92 days over
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0].level, self.final)

    def test_a_paid_invoice_is_not_chased(self):
        invoice = self.make_invoice()
        invoice.create_credit_note()  # settles it
        self.assertEqual(run_dunning(as_of=datetime.date(2026, 7, 1)), ([], []))

    def test_the_notice_records_the_debt_at_the_time(self):
        self.make_invoice("10", "10")
        (notice,), _ = run_dunning(as_of=datetime.date(2026, 4, 10))
        self.assertEqual(notice.amount_due, Decimal("100.00"))
        self.assertEqual(notice.days_overdue, 10)
        self.assertEqual(notice.sent_to, "ap@acme.example")

    def test_the_message_is_rendered_from_the_level(self):
        self.make_invoice()
        run_dunning(as_of=datetime.date(2026, 4, 10))
        message = mail.outbox[0]
        self.assertIn("Acme", message.body)
        self.assertIn("10 days", message.body)

    def test_it_can_run_without_sending(self):
        self.make_invoice()
        notices, _ = run_dunning(as_of=datetime.date(2026, 4, 10), send=False)
        self.assertEqual(len(notices), 1)
        self.assertIsNone(notices[0].sent_at)
        self.assertEqual(len(mail.outbox), 0)

    def test_no_levels_configured_means_no_chasing(self):
        DunningLevel.objects.all().delete()
        self.make_invoice()
        self.assertEqual(run_dunning(as_of=datetime.date(2026, 7, 1)), ([], []))


class RevenueReportTests(SalesDocumentTestCase):
    def test_revenue_grouped_by_customer(self):
        other = Party.objects.create(code="C-9", name="Globex", default_currency=self.usd)
        PartyRoleAssignment.objects.create(party=other, role=PartyRole.CUSTOMER)

        self.make_invoice("10", "10")                      # Acme 100
        self.make_invoice("5", "10", customer=other)       # Globex 50

        report = {row["key"]: row["net"] for row in revenue_report(group_by="customer")}
        self.assertEqual(report[str(self.customer)], Decimal("100.00"))
        self.assertEqual(report[str(other)], Decimal("50.00"))

    def test_credit_notes_reduce_revenue(self):
        invoice = self.make_invoice("10", "10")
        invoice.create_credit_note(quantities={invoice.lines.get(): Decimal("4")})

        report = revenue_report(group_by="customer")
        self.assertEqual(report[0]["net"], Decimal("60.00"))

    def test_tax_is_reported_separately_from_net(self):
        self.make_invoice("10", "10", taxes=[self.vat])
        row = revenue_report(group_by="customer")[0]
        self.assertEqual(row["net"], Decimal("100.00"))
        self.assertEqual(row["tax"], Decimal("20.00"))
        self.assertEqual(row["gross"], Decimal("120.00"))

    def test_grouping_by_item(self):
        gadget = Item.objects.create(sku="GDG-1", name="Gadget", uom=self.uom)
        invoice = self.make_invoice("10", "10", post=False)
        InvoiceLine.objects.create(
            invoice=invoice, item=gadget, description="Gadgets",
            quantity=Decimal("2"), unit_price=Decimal("25"), revenue_account=self.revenue,
        )
        invoice.post()

        report = {row["key"]: row["net"] for row in revenue_report(group_by="item")}
        self.assertEqual(report[str(self.item)], Decimal("100.00"))
        self.assertEqual(report[str(gadget)], Decimal("50.00"))

    def test_grouping_by_month(self):
        self.make_invoice("10", "10", invoice_date=datetime.date(2026, 1, 15))
        self.make_invoice("20", "10", invoice_date=datetime.date(2026, 2, 15))

        report = {row["key"]: row["net"] for row in revenue_report(group_by="month")}
        self.assertEqual(report["2026-01"], Decimal("100.00"))
        self.assertEqual(report["2026-02"], Decimal("200.00"))

    def test_the_period_is_respected(self):
        self.make_invoice("10", "10", invoice_date=datetime.date(2026, 1, 15))
        self.make_invoice("20", "10", invoice_date=datetime.date(2026, 2, 15))

        report = revenue_report(
            date_from=datetime.date(2026, 2, 1), date_to=datetime.date(2026, 2, 28)
        )
        self.assertEqual(len(report), 1)
        self.assertEqual(report[0]["net"], Decimal("200.00"))

    def test_drafts_are_excluded(self):
        self.make_invoice("10", "10", post=False)
        self.assertEqual(revenue_report(), [])

    def test_an_unknown_grouping_is_rejected(self):
        self.make_invoice()
        with self.assertRaises(ValueError):
            revenue_report(group_by="colour")


class QuotationTests(SalesDocumentTestCase):
    def make_quotation(self, quantity="10", price="10", valid_until=None, taxes=()):
        quotation = Quotation.objects.create(
            customer=self.customer, quotation_date=datetime.date(2026, 3, 1),
            valid_until=valid_until,
        )
        line = QuotationLine.objects.create(
            quotation=quotation, item=self.item, uom=self.uom,
            quantity=Decimal(quantity), unit_price=Decimal(price),
            revenue_account=self.revenue,
        )
        if taxes:
            line.taxes.set(taxes)
        return quotation

    def test_a_quote_totals_like_an_order(self):
        quotation = self.make_quotation("10", "10", taxes=[self.vat])
        self.assertEqual(quotation.subtotal(), Decimal("100.00"))
        self.assertEqual(quotation.tax_total(), Decimal("20.00"))
        self.assertEqual(quotation.total(), Decimal("120.00"))

    def test_sending_assigns_a_number(self):
        quotation = self.make_quotation()
        quotation.mark_sent()
        self.assertEqual(quotation.number, "QT-2026-00001")
        self.assertEqual(quotation.status, QuotationStatus.SENT)

    def test_an_empty_quote_cannot_be_sent(self):
        quotation = Quotation.objects.create(
            customer=self.customer, quotation_date=datetime.date(2026, 3, 1)
        )
        with self.assertRaises(ValidationError):
            quotation.mark_sent()

    def test_accepting_creates_a_confirmed_order(self):
        quotation = self.make_quotation("10", "10", taxes=[self.vat])
        quotation.mark_sent()

        order = quotation.accept(order_date=datetime.date(2026, 3, 5))

        self.assertEqual(order.status, "confirmed")
        self.assertEqual(order.total(), Decimal("120.00"))
        self.assertEqual(list(order.lines.get().taxes.all()), [self.vat])
        quotation.refresh_from_db()
        self.assertEqual(quotation.status, QuotationStatus.ACCEPTED)
        self.assertEqual(quotation.sales_order, order)

    def test_the_quoted_price_carries_over_even_if_the_list_changed(self):
        quotation = self.make_quotation("10", "7.50")
        quotation.mark_sent()
        self.item.sale_price = Decimal("99")
        self.item.save()

        order = quotation.accept(order_date=datetime.date(2026, 3, 5))
        self.assertEqual(order.lines.get().unit_price, Decimal("7.50"))

    def test_an_expired_quote_cannot_be_accepted(self):
        quotation = self.make_quotation(valid_until=datetime.date(2026, 3, 10))
        quotation.mark_sent()

        with self.assertRaises(ValidationError):
            quotation.accept(order_date=datetime.date(2026, 4, 1))

        quotation.refresh_from_db()
        self.assertEqual(quotation.status, QuotationStatus.EXPIRED)

    def test_a_quote_is_valid_up_to_its_last_day(self):
        quotation = self.make_quotation(valid_until=datetime.date(2026, 3, 10))
        quotation.mark_sent()
        order = quotation.accept(order_date=datetime.date(2026, 3, 10))
        self.assertEqual(order.status, "confirmed")

    def test_accepting_twice_is_refused(self):
        quotation = self.make_quotation()
        quotation.mark_sent()
        quotation.accept(order_date=datetime.date(2026, 3, 5))
        with self.assertRaises(ValidationError):
            quotation.accept(order_date=datetime.date(2026, 3, 6))

    def test_a_declined_quote_cannot_be_accepted(self):
        quotation = self.make_quotation()
        quotation.mark_sent()
        quotation.decline()
        with self.assertRaises(ValidationError):
            quotation.accept()

    def test_validity_cannot_precede_the_quote_date(self):
        quotation = Quotation(
            customer=self.customer, quotation_date=datetime.date(2026, 3, 1),
            valid_until=datetime.date(2026, 2, 1),
        )
        with self.assertRaises(ValidationError):
            quotation.full_clean()

    def test_a_quote_line_resolves_its_price_like_an_order_line(self):
        quotation = Quotation.objects.create(
            customer=self.customer, quotation_date=datetime.date(2026, 3, 1)
        )
        line = QuotationLine.objects.create(
            quotation=quotation, item=self.item, uom=self.uom,
            quantity=Decimal("3"), revenue_account=self.revenue,
        )
        self.assertEqual(line.unit_price, Decimal("10"))

    def test_accepting_respects_the_credit_limit(self):
        CustomerProfile.objects.create(party=self.customer, credit_limit=Decimal("50"))
        quotation = self.make_quotation("10", "10")
        quotation.mark_sent()
        with self.assertRaises(ValidationError):
            quotation.accept(order_date=datetime.date(2026, 3, 5))


class TotalInWordsTests(SalesDocumentTestCase):
    def test_a_rupee_invoice_says_its_total_in_words_and_a_dollar_one_does_not(self):
        from apps.core.documents import rupees_in_words
        from apps.core.models import Currency

        from .documents import total_in_words

        invoice = self.make_invoice()
        self.assertIsNone(total_in_words(invoice))
        invoice.currency = Currency.objects.create(code="INR", name="Rupee", symbol="₹")
        words = total_in_words(invoice)
        self.assertEqual(words, f"Total in words: {rupees_in_words(invoice.total())}.")
        self.assertTrue(words.startswith("Total in words: Rupees ") and words.endswith(" only."), words)
        self.assertTrue(invoice.render_pdf().startswith(b"%PDF-"))


class OrderPaperTests(SalesDocumentTestCase):
    """
    The order on paper twice: acknowledged once confirmed, and as a
    proforma asking for the money before that, with where to pay when
    the company has said.
    """

    def make_order(self, confirm=True):
        order = SalesOrder.objects.create(customer=self.customer, order_date=datetime.date(2026, 3, 1),
                                          currency=self.usd, reference="PO-ACME-77")
        line = SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("10"),
                                             unit_price=Decimal("10"), revenue_account=self.revenue)
        line.taxes.set([self.vat])
        if confirm:
            order.confirm()
        return order

    def test_both_papers_render(self):
        from .documents import order_note

        order = self.make_order()
        self.assertTrue(order.render_pdf().startswith(b"%PDF-"))
        self.assertTrue(order.render_pdf(proforma=True).startswith(b"%PDF-"))
        self.assertIn("We acknowledge your order", order_note(order, proforma=False))
        self.assertEqual(order_note(order, proforma=True),
                         "Proforma invoice: not a tax invoice, and no supply has been made under it. The tax invoice "
                         "follows the delivery.")
        company = Company.get()
        company.bank_name, company.bank_account_number, company.bank_ifsc = "HDFC Bank, Chakan", "50100123456789", "hdfc0001234"
        company.save()
        self.assertTrue(order_note(order, proforma=True).endswith(
            "Please remit to HDFC Bank, Chakan, A/c 50100123456789, IFSC HDFC0001234."))
        # The invoice says where to pay too, once the company does.
        invoice = self.make_invoice()
        self.assertTrue(invoice.render_pdf().startswith(b"%PDF-"))

    def test_an_ifsc_is_checked(self):
        company = Company.get()
        company.bank_ifsc = "HDFC1234"
        with self.assertRaisesMessage(ValidationError, "four letters, a zero and six characters"):
            company.save()
        account = PartyBankAccount(party=self.customer, account_name="Acme", account_number="1", ifsc="icic0000001")
        account.save()
        self.assertEqual((account.ifsc, account.particulars()), ("ICIC0000001", "A/c 1, IFSC ICIC0000001"))

    def test_acknowledged_once_confirmed_and_a_proforma_before(self):
        from apps.core.history import RecordEvent

        order = self.make_order(confirm=False)
        with self.assertRaisesMessage(ValidationError, "acknowledged once it is confirmed"):
            order.email_to_customer()
        self.assertEqual(order.email_to_customer(proforma=True), "ap@acme.example")
        name, content, mimetype = mail.outbox[0].attachments[0]
        self.assertEqual((name, mimetype, content[:5]), ("Proforma invoice draft.pdf", "application/pdf", b"%PDF-"))
        self.assertIn("Proforma invoice", mail.outbox[0].subject)
        order.confirm()
        order.email_to_customer()
        self.assertEqual(mail.outbox[1].attachments[0][0], f"Order acknowledgement {order.number}.pdf")
        self.assertEqual([event.summary for event in RecordEvent.objects.filter(object_id=order.pk, kind="mail").order_by("id")],
                         ["Proforma invoice to ap@acme.example", "Order acknowledgement to ap@acme.example"])
        order.cancel()
        with self.assertRaisesMessage(ValidationError, "cancelled"):
            order.email_to_customer(proforma=True)

    def test_from_the_office(self):
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        order = self.make_order()
        rep = User.objects.create_user("rep")
        rep.groups.add(Group.objects.get(name="AR Manager"))
        client = APIClient()
        client.force_authenticate(rep)
        paper = client.get(f"/api/sales/sales-orders/{order.pk}/pdf/", {"kind": "proforma"})
        self.assertEqual((paper.status_code, paper["Content-Type"]), (200, "application/pdf"))
        self.assertIn("proforma-", paper["Content-Disposition"])
        self.assertEqual(client.get(f"/api/sales/sales-orders/{order.pk}/pdf/", {"kind": "receipt"}).status_code, 400)
        sent = client.post(f"/api/sales/sales-orders/{order.pk}/send/", {"kind": "acknowledgement"}, format="json")
        self.assertEqual((sent.status_code, sent.json()), (200, {"sent_to": "ap@acme.example"}), sent.content)
        self.assertEqual(len(mail.outbox), 1)


def ar_manager():
    """A client signed in as a person in the AR Manager role, who sends the papers and runs the reminders."""
    from django.contrib.auth.models import Group, User
    from django.core.management import call_command
    from rest_framework.test import APIClient

    call_command("setup_roles", verbosity=0)
    user = User.objects.create_user("ar")
    user.groups.add(Group.objects.get(name="AR Manager"))
    client = APIClient()
    client.force_authenticate(user)
    return client


@override_settings(EMAIL_BACKEND="apps.core.tests_mail.RefusingBackend")
class OneRefusedMailStopsOnlyItself(SalesDocumentTestCase):
    """
    Three customers owing, each an invoice of 100.00 due 30 days on; the mail server does not know B Traders'
    address (apps.core.tests_mail.RefusingBackend). The reminders and the statements each stopped at B, every
    customer after it with it, and the reminders' API answered a server error with A's reminder gone (O673); the
    statements' API said "2 statements sent" whatever went, and neither answer named whom it did not reach (O674).
    """

    LATE = datetime.date(2026, 4, 15)
    REFUSED_B = "The mail server refused ap@b.example: 550 5.1.1 User unknown."

    def setUp(self):
        super().setUp()
        DunningLevel.objects.create(name="Gentle reminder", days_overdue=7)
        self.invoices = {}
        # Newest first is the reminders' order (Invoice: -invoice_date), code order the statements': A, B, C each.
        for key, day in (("A", 3), ("B", 2), ("C", 1)):
            party = Party.objects.create(code=f"C-{key}", name=f"{key} Traders", default_currency=self.usd,
                                         payment_terms=self.net30, email=f"ap@{key.lower()}.example")
            PartyRoleAssignment.objects.create(party=party, role=PartyRole.CUSTOMER)
            self.invoices[key] = self.make_invoice(customer=party, invoice_date=datetime.date(2026, 3, day))

    def mailed(self):
        return [message.to for message in mail.outbox]

    def chased(self):
        return sorted(DunningNotice.objects.values_list("invoice__customer__code", flat=True))

    def as_ar(self):
        return ar_manager()

    def test_the_reminders_run_chases_the_others_and_hands_back_the_refused_one(self):
        notices, refused = run_dunning(as_of=self.LATE)
        self.assertEqual(([notice.invoice for notice in notices], refused),
                         ([self.invoices["A"], self.invoices["C"]], [(self.invoices["B"], self.REFUSED_B)]))
        self.assertEqual((self.chased(), self.mailed()), (["C-A", "C-C"], [["ap@a.example"], ["ap@c.example"]]))

    def test_the_reminders_api_says_what_it_raised_and_what_it_did_not(self):
        response = self.as_ar().post("/api/sales/dunning-levels/run/", {"as_of": str(self.LATE)}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(([row["invoice_number"] for row in response.json()["raised"]], response.json()["refused"]),
                         ([self.invoices["A"].number, self.invoices["C"].number],
                          [{"code": self.invoices["B"].number, "why": self.REFUSED_B}]))

    def test_a_customer_with_no_address_is_named_in_the_answer_not_only_the_log(self):
        b = self.invoices["B"].customer
        b.email = ""
        b.save()
        response = self.as_ar().post("/api/sales/dunning-levels/run/", {"as_of": str(self.LATE)}, format="json")
        self.assertEqual(response.json()["refused"], [
            {"code": self.invoices["B"].number,
             "why": f"{b} has no email address on the party or its primary contact."}])
        self.assertEqual(self.chased(), ["C-A", "C-C"])

    def test_the_statements_run_sends_the_others_and_hands_back_the_refused_one(self):
        sent, skipped = send_statements(as_of=self.LATE)
        self.assertEqual(([statement["customer"].code for statement in sent], skipped),
                         (["C-A", "C-C"], [(self.invoices["B"].customer, self.REFUSED_B)]))
        self.assertEqual(self.mailed(), [["ap@a.example"], ["ap@c.example"]])

    def test_the_statements_api_counts_what_it_sent_and_names_what_it_did_not(self):
        client = self.as_ar()
        url = "/api/sales/sales-reports/statements/"
        self.assertEqual(client.post(url, {"as_of": str(self.LATE)}, format="json").json(),
                         {"sent": 2, "refused": [{"code": "C-B", "why": self.REFUSED_B}]})
        # Nobody owed anything on 1 January, before any invoice was dated: none sent, where it said 2.
        self.assertEqual(client.post(url, {"as_of": "2026-01-01"}, format="json").json(), {"sent": 0, "refused": []})
        b = self.invoices["B"].customer
        b.email = "accounts@b.example"
        b.save()
        self.assertEqual(client.post(url, {"as_of": str(self.LATE)}, format="json").json(), {"sent": 3, "refused": []})


@override_settings(EMAIL_BACKEND="apps.core.tests_mail.RefusingBackend")
class OneDocumentToAnAddressTheServerRefuses(SalesDocumentTestCase):
    """
    B Traders' address is unknown to the mail server. Sending one of its papers answered a server error with an
    error id, where the clerk could mend the address (O675): the invoice and the quotation built their own mail
    beside deliver, and deliver let the server's refusal through. Each is now refused in what the server said, and
    nothing is written as sent.
    """

    REFUSED_B = "The mail server refused ap@b.example: 550 5.1.1 User unknown."

    def setUp(self):
        super().setUp()
        self.b = Party.objects.create(code="C-B", name="B Traders", default_currency=self.usd,
                                      payment_terms=self.net30, email="ap@b.example")
        PartyRoleAssignment.objects.create(party=self.b, role=PartyRole.CUSTOMER)
        self.clerk = ar_manager()

    def mails(self, document):
        from apps.core.history import RecordEvent

        return list(RecordEvent.objects.filter(object_id=document.pk, kind="mail").values_list("summary", flat=True))

    def test_an_invoice(self):
        invoice = self.make_invoice(customer=self.b)
        with self.assertRaises(ValidationError) as refused:
            invoice.email_to_customer()
        self.assertEqual(refused.exception.messages, [self.REFUSED_B])
        response = self.clerk.post(f"/api/sales/invoices/{invoice.pk}/send/", {}, format="json")
        invoice.refresh_from_db()
        self.assertEqual((response.status_code, response.json(), invoice.sent_at, self.mails(invoice)),
                         (400, [self.REFUSED_B], None, []))
        # Mended, it goes.
        sent = self.clerk.post(f"/api/sales/invoices/{invoice.pk}/send/", {"to": "accounts@b.example"}, format="json")
        self.assertEqual((sent.status_code, self.mails(invoice)), (200, ["Invoice to accounts@b.example"]))

    def test_a_quotation_keeps_no_number_and_is_not_sent(self):
        def quotation(customer):
            made = Quotation.objects.create(customer=customer, quotation_date=datetime.date(2026, 3, 1))
            QuotationLine.objects.create(quotation=made, item=self.item, uom=self.uom, quantity=Decimal("10"),
                                         unit_price=Decimal("10"), revenue_account=self.revenue)
            return made

        to_b = quotation(self.b)
        response = self.clerk.post(f"/api/sales/quotations/{to_b.pk}/send/", {}, format="json")
        to_b.refresh_from_db()
        self.assertEqual((response.status_code, response.json()), (400, [self.REFUSED_B]))
        self.assertEqual((to_b.number, to_b.status, to_b.sent_at, self.mails(to_b)),
                         ("", QuotationStatus.DRAFT, None, []))
        # The number it took is given back: the next quotation sent is the first.
        to_acme = quotation(self.customer)
        sent = self.clerk.post(f"/api/sales/quotations/{to_acme.pk}/send/", {}, format="json")
        self.assertEqual((sent.status_code, sent.json()["number"]), (200, "QT-2026-00001"))

    def test_an_order_s_acknowledgement(self):
        order = SalesOrder.objects.create(customer=self.b, order_date=datetime.date(2026, 3, 1), currency=self.usd)
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal("10"),
                                      unit_price=Decimal("10"), revenue_account=self.revenue)
        order.confirm()
        response = self.clerk.post(f"/api/sales/sales-orders/{order.pk}/send/", {"kind": "acknowledgement"},
                                format="json")
        self.assertEqual((response.status_code, response.json(), self.mails(order)), (400, [self.REFUSED_B], []))
