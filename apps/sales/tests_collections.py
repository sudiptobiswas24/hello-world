"""
The collections basics the review panel's sales seat asked for before go-live (g116): a customer is written one
reminder for all they owe late, not one an invoice; an invoice they dispute is held out of it until accounts settle
the dispute; one customer's statement is read or mailed on its own; and a receipt is applied bill by bill, oldest
due first, as Tally does.

Invoices of 10 x 10 = 100.00, no tax, net 30, dated 1 March, 15 March and 1 April: due 31 March, 14 April and
1 May. On 22 April the first is 22 days late and the second 8; on 10 May 40, 26 and 9 (calc_g116/scenarios.py).
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, Permission, User
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounting.models import Account, AccountType, Payment, PaymentDirection

from .models import (CustomerProfile, Delivery, DunningLevel, DunningNotice, Invoice, InvoicePayment, InvoicePolicy,
                     run_dunning)
from .tests_base import SalesTestCase
from .tests_documents import SalesDocumentTestCase

APRIL_22, MAY_10 = datetime.date(2026, 4, 22), datetime.date(2026, 5, 10)


class CollectionsTestCase(SalesDocumentTestCase):
    def setUp(self):
        super().setUp()
        self.gentle = DunningLevel.objects.create(name="Gentle reminder", days_overdue=7)
        self.firm = DunningLevel.objects.create(name="Firm reminder", days_overdue=30)
        self.a = self.make_invoice(invoice_date=datetime.date(2026, 3, 1))
        self.b = self.make_invoice(invoice_date=datetime.date(2026, 3, 15))
        self.c = self.make_invoice(invoice_date=datetime.date(2026, 4, 1))

    def accounts(self):
        user = User.objects.create_user("accounts")
        user.user_permissions.add(Permission.objects.get(content_type__app_label="sales", codename="dispute_invoice"))
        return User.objects.get(pk=user.pk)


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class OneReminderACustomerTests(CollectionsTestCase):
    def test_two_late_invoices_go_in_one_mail_oldest_first_with_what_is_late_in_all(self):
        notices, refused = run_dunning(as_of=APRIL_22)
        self.assertEqual(refused, [])
        self.assertEqual(sorted((n.invoice_id, n.level_id, n.days_overdue) for n in notices),
                         [(self.a.pk, self.gentle.pk, 22), (self.b.pk, self.gentle.pk, 8)])
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        self.assertLess(body.index(self.a.number), body.index(self.b.number))
        self.assertIn(f"{self.a.number}  due 31 Mar 2026  22 days late  100.00", body)
        self.assertIn(f"{self.b.number}  due 14 Apr 2026  8 days late  100.00", body)
        self.assertIn("Overdue in all: 200.00", body)
        self.assertNotIn(self.c.number, body)  # not yet due
        self.assertEqual(mail.outbox[0].to, ["ap@acme.example"])
        self.assertEqual({n.sent_to for n in DunningNotice.objects.all()}, {"ap@acme.example"})

    def test_a_customer_is_written_when_one_reaches_a_new_level_and_the_mail_lists_all_that_is_late(self):
        run_dunning(as_of=APRIL_22)
        mail.outbox.clear()
        notices, _ = run_dunning(as_of=MAY_10)
        # Only the first reached a new level (firm); the second's gentle one was sent, the third reached gentle.
        self.assertEqual(sorted((n.invoice_id, n.level_id) for n in notices),
                         [(self.a.pk, self.firm.pk), (self.c.pk, self.gentle.pk)])
        self.assertEqual(len(mail.outbox), 1)
        for invoice in (self.a, self.b, self.c):
            self.assertIn(invoice.number, mail.outbox[0].body)
        self.assertIn("Overdue in all: 300.00", mail.outbox[0].body)
        self.assertEqual(mail.outbox[0].subject, "Firm reminder: 3 invoices overdue, 300.00 in all")
        # Nothing new reached: nobody is written to.
        mail.outbox.clear()
        self.assertEqual(run_dunning(as_of=MAY_10), ([], []))
        self.assertEqual(len(mail.outbox), 0)

    def test_a_mail_refused_takes_all_of_that_customers_notices_with_it(self):
        from unittest.mock import patch

        with patch("django.core.mail.EmailMessage.send", side_effect=OSError("refused")):
            notices, refused = run_dunning(as_of=APRIL_22)
        self.assertEqual(notices, [])
        self.assertEqual(sorted(invoice.pk for invoice, _ in refused), [self.a.pk, self.b.pk])
        self.assertFalse(DunningNotice.objects.exists())
        # The next run chases both again.
        notices, _ = run_dunning(as_of=APRIL_22)
        self.assertEqual(len(notices), 2)


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class ADisputeHoldsTheReminderTests(CollectionsTestCase):
    # -- refusals first --------------------------------------------------------------------------------

    def test_a_dispute_is_held_by_someone_who_may_saying_what_on_what_is_owed(self):
        who = self.accounts()
        with self.assertRaisesMessage(ValidationError, "for someone who may"):
            self.a.hold_in_dispute(User.objects.create_user("nobody"), "Short weight")
        with self.assertRaisesMessage(ValidationError, "Say what the customer disputes"):
            self.a.hold_in_dispute(who, "   ")
        draft = self.make_invoice(post=False)
        with self.assertRaisesMessage(ValidationError, "is a draft"):
            draft.hold_in_dispute(who, "Short weight")
        note = self.a.create_credit_note(quantities={self.a.lines.get(): Decimal("1")})
        with self.assertRaisesMessage(ValidationError, "is a credit note"):
            note.hold_in_dispute(who, "Short weight")
        self.b.hold_in_dispute(who, "Short  weight")
        with self.assertRaisesMessage(ValidationError, "is held in dispute already, by accounts"):
            type(self.b).objects.get(pk=self.b.pk).hold_in_dispute(who, "Again")
        with self.assertRaisesMessage(ValidationError, "not held in dispute"):
            type(self.c).objects.get(pk=self.c.pk).settle_dispute(who)
        with self.assertRaisesMessage(ValidationError, "for someone who may"):
            type(self.b).objects.get(pk=self.b.pk).settle_dispute(User.objects.create_user("other"))

    def test_a_settled_invoice_has_nothing_to_dispute(self):
        who = self.accounts()
        InvoicePayment.objects.create(invoice=self.c, payment=self.receipt("100.00"), amount=Decimal("100.00"))
        with self.assertRaisesMessage(ValidationError, "is settled"):
            type(self.c).objects.get(pk=self.c.pk).hold_in_dispute(who, "Short weight")

    def test_a_dispute_is_whole_or_not_there(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            type(self.a).objects.filter(pk=self.a.pk).update(disputed_at=timezone.now())

    # -- what it does ----------------------------------------------------------------------------------

    def test_a_disputed_invoice_is_not_chased_nor_listed_and_is_chased_again_once_settled(self):
        who = self.accounts()
        self.b.hold_in_dispute(who, "Short  weight on the 15 March load")
        held = type(self.b).objects.get(pk=self.b.pk)
        self.assertEqual((held.disputed_by_id, held.dispute_reason), (who.pk, "Short weight on the 15 March load"))
        notices, refused = run_dunning(as_of=APRIL_22)
        self.assertEqual([n.invoice_id for n in notices], [self.a.pk])
        self.assertEqual([(invoice.pk, "held in dispute (Short weight on the 15 March load)" in why)
                          for invoice, why in refused], [(self.b.pk, True)])
        self.assertNotIn(self.b.number, mail.outbox[0].body)
        self.assertIn("Overdue in all: 100.00", mail.outbox[0].body)
        held.settle_dispute(who)
        notices, refused = run_dunning(as_of=APRIL_22)
        self.assertEqual(([n.invoice_id for n in notices], refused), ([self.b.pk], []))

    def receipt(self, amount):
        bank = Account.objects.get_or_create(code="1000", defaults={
            "name": "Bank", "account_type": AccountType.ASSET, "holds_money": True})[0]
        payment = Payment.objects.create(party=self.customer, direction=PaymentDirection.RECEIPT,
                                         payment_date=datetime.date(2026, 4, 20), amount=Decimal(amount),
                                         currency=self.usd, bank_account=bank, counterpart_account=self.ar)
        payment.post()
        return payment


class OneCustomersStatementTests(CollectionsTestCase):
    def login(self, name, role):
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user(name)
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_a_rep_reads_only_their_own_customers_statement_and_sends_none(self):
        rep = self.login("rep", "Sales Rep")
        url = f"/api/sales/sales-reports/statement/?customer={self.customer.pk}"
        self.assertEqual(rep.get(url).status_code, 404)  # not one of theirs
        sent = rep.post("/api/sales/sales-reports/send-statement/", {"customer": self.customer.pk}, format="json")
        self.assertEqual(sent.status_code, 403)

    def test_accounts_read_it_as_a_pdf_and_mail_it_to_that_customer_alone(self):
        accounts = self.login("accounts", "AR Manager")
        read = accounts.get(f"/api/sales/sales-reports/statement/?customer={self.customer.pk}&as_of=2026-04-22")
        self.assertEqual((read.status_code, read["Content-Type"]), (200, "application/pdf"))
        self.assertIn(f"statement-{self.customer.code}-20260422.pdf", read["Content-Disposition"])
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            sent = accounts.post("/api/sales/sales-reports/send-statement/",
                                 {"customer": self.customer.pk, "as_of": "2026-04-22"}, format="json")
            self.assertEqual(sent.status_code, 200, sent.content)
            self.assertEqual((sent.data["sent_to"], sent.data["closing_balance"]), ("ap@acme.example", Decimal("300.00")))
            self.assertEqual([message.to for message in mail.outbox], [["ap@acme.example"]])

    def test_a_customer_who_owes_nothing_is_sent_theirs_when_asked_by_name_though_the_run_passes_them(self):
        from apps.core.models import Party, PartyRole, PartyRoleAssignment

        from .models import send_statements

        clear = Party.objects.create(code="C-2", name="Paid Up Ltd", default_currency=self.usd, email="ap@paidup.example")
        PartyRoleAssignment.objects.create(party=clear, role=PartyRole.CUSTOMER)
        accounts = self.login("accounts", "AR Manager")
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            self.assertEqual(send_statements(as_of=APRIL_22, customers=[clear]), ([], []))
            self.assertEqual(len(mail.outbox), 0)
            sent = accounts.post("/api/sales/sales-reports/send-statement/", {"customer": clear.pk}, format="json")
            self.assertEqual(sent.status_code, 200, sent.content)
            self.assertEqual((sent.data["sent_to"], sent.data["closing_balance"]), ("ap@paidup.example", Decimal("0")))
            self.assertEqual([message.to for message in mail.outbox], [["ap@paidup.example"]])

    def test_a_customer_with_no_address_is_told_so_and_one_unknown_is_not_found(self):
        accounts = self.login("accounts", "AR Manager")
        type(self.customer).objects.filter(pk=self.customer.pk).update(email="")
        with override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
            sent = accounts.post("/api/sales/sales-reports/send-statement/", {"customer": self.customer.pk},
                                 format="json")
        self.assertEqual(sent.status_code, 400)
        self.assertIn("has no email address", str(sent.data))
        self.assertEqual(accounts.get("/api/sales/sales-reports/statement/?customer=99999").status_code, 404)


class OldestFirstTests(CollectionsTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("accounts")
        user.groups.add(Group.objects.get(name="AR Manager"))
        self.api = APIClient()
        self.api.force_authenticate(user)

    def receipt(self, amount, post=True):
        bank = Account.objects.get_or_create(code="1000", defaults={
            "name": "Bank", "account_type": AccountType.ASSET, "holds_money": True})[0]
        payment = Payment.objects.create(party=self.customer, direction=PaymentDirection.RECEIPT,
                                         payment_date=datetime.date(2026, 4, 20), amount=Decimal(amount),
                                         currency=self.usd, bank_account=bank, counterpart_account=self.ar)
        if post:
            payment.post()
        return payment

    def apply(self, payment):
        return self.api.post("/api/sales/invoice-payments/oldest-first/", {"payment": payment.pk}, format="json")

    def applied(self, payment):
        return [(row.invoice_id, row.amount) for row in InvoicePayment.objects.filter(payment=payment)
                .order_by("invoice__due_date")]

    # -- refusals first --------------------------------------------------------------------------------

    def test_nothing_left_or_nothing_open_is_refused_in_words_and_a_draft_payment_applies_nothing(self):
        draft = self.receipt("250.00", post=False)
        refused = self.apply(draft)
        self.assertEqual(refused.status_code, 400)
        self.assertIn("Only a posted payment can be allocated", str(refused.data))
        self.assertFalse(InvoicePayment.objects.exists())
        spent = self.receipt("300.00")
        self.assertEqual(self.apply(spent).status_code, 201)
        again = self.apply(spent)
        self.assertEqual(again.status_code, 400)
        self.assertIn("nothing of it is left to apply", str(again.data))
        more = self.receipt("10.00")
        nothing_open = self.apply(more)
        self.assertEqual(nothing_open.status_code, 400)
        self.assertIn("nothing open in its currency", str(nothing_open.data))

    def test_a_payment_of_someone_unknown_is_not_found(self):
        self.assertEqual(self.api.post("/api/sales/invoice-payments/oldest-first/", {"payment": 99999},
                                          format="json").status_code, 404)

    # -- what goes -------------------------------------------------------------------------------------

    def test_a_receipt_is_applied_oldest_due_first_each_up_to_what_it_owes(self):
        payment = self.receipt("250.00")
        answer = self.apply(payment)
        self.assertEqual(answer.status_code, 201, answer.content)
        self.assertEqual(self.applied(payment), [(self.a.pk, Decimal("100.00")), (self.b.pk, Decimal("100.00")),
                                                 (self.c.pk, Decimal("50.00"))])
        self.assertEqual(type(self.c).objects.get(pk=self.c.pk).amount_due(), Decimal("50.00"))

    def test_what_is_disputed_or_applied_already_is_passed_over(self):
        who = User.objects.get(username="accounts")
        self.b.hold_in_dispute(who, "Short weight")
        payment = self.receipt("250.00")
        InvoicePayment.objects.create(invoice=self.c, payment=payment, amount=Decimal("30.00"))
        self.assertEqual(self.apply(payment).status_code, 201)
        # 30 on C by hand; of the 220 left, A takes 100 and C is passed over as applied already: 120 left.
        self.assertEqual(self.applied(payment), [(self.a.pk, Decimal("100.00")), (self.c.pk, Decimal("30.00"))])


class DueFromTheirReceiptTests(SalesTestCase):
    """
    A cement plant pays its terms from the day it received the goods, not from the invoice date (g116). Net 30: a
    load shipped on 3 March, billed on 4 March and received on 10 March falls due on 9 April, not on 3 April.
    """

    def setUp(self):
        super().setUp()
        self.order = self.make_order(quantity="10", price="100", policy=InvoicePolicy.DELIVERED)
        self.load = self.ship(self.order, "10")  # left on 3 March

    def from_receipt(self, yes=True):
        CustomerProfile.objects.update_or_create(party=self.customer, defaults={"due_from_receipt": yes})

    def billed(self):
        invoice = self.bill(self.order, on=datetime.date(2026, 3, 4))
        Delivery.objects.filter(pk=self.load.pk).update(invoice=invoice)  # the truck travelled on it
        return Invoice.objects.get(pk=invoice.pk)

    def test_a_customer_who_pays_from_receipt_falls_due_from_the_day_the_goods_arrived(self):
        self.from_receipt()
        invoice = self.billed()
        # Not yet received: from its own date, as anyone's.
        self.assertEqual((invoice.terms_from_receipt, invoice.terms_from, invoice.due_date),
                         (True, datetime.date(2026, 3, 4), datetime.date(2026, 4, 3)))
        Delivery.objects.get(pk=self.load.pk).record_receipt(datetime.date(2026, 3, 10), "Stores", "GRN-55")
        invoice = Invoice.objects.get(pk=invoice.pk)
        self.assertEqual((invoice.terms_from, invoice.due_date), (datetime.date(2026, 3, 10), datetime.date(2026, 4, 9)))
        self.assertEqual(invoice.days_overdue(datetime.date(2026, 4, 9)), 0)
        self.assertEqual(invoice.days_overdue(datetime.date(2026, 4, 12)), 3)
        # Received again, on another day (the first was typed wrong): it moves again.
        Delivery.objects.get(pk=self.load.pk).record_receipt(datetime.date(2026, 3, 8), "Stores", "GRN-55")
        self.assertEqual(Invoice.objects.get(pk=invoice.pk).due_date, datetime.date(2026, 4, 7))

    def test_goods_received_before_the_invoice_count_from_the_invoice(self):
        self.from_receipt()
        Delivery.objects.get(pk=self.load.pk).record_receipt(datetime.date(2026, 3, 3))
        invoice = self.billed()
        Delivery.objects.get(pk=self.load.pk).record_receipt(datetime.date(2026, 3, 3))
        invoice = Invoice.objects.get(pk=invoice.pk)
        self.assertEqual((invoice.terms_from, invoice.due_date), (datetime.date(2026, 3, 4), datetime.date(2026, 4, 3)))

    def test_anyone_else_counts_from_the_invoice_and_a_setting_changed_later_moves_nothing_already_sent(self):
        invoice = self.billed()
        self.from_receipt()  # set after it posted
        Delivery.objects.get(pk=self.load.pk).record_receipt(datetime.date(2026, 3, 10))
        invoice = Invoice.objects.get(pk=invoice.pk)
        self.assertEqual((invoice.terms_from_receipt, invoice.due_date), (False, datetime.date(2026, 4, 3)))

    def test_a_truck_tied_to_another_invoice_takes_its_receipt_day_with_it(self):
        self.from_receipt()
        invoice = self.billed()
        Delivery.objects.get(pk=self.load.pk).record_receipt(datetime.date(2026, 3, 10))
        self.assertEqual(Invoice.objects.get(pk=invoice.pk).due_date, datetime.date(2026, 4, 9))
        Delivery.objects.get(pk=self.load.pk).travel_on(None)
        self.assertEqual(Invoice.objects.get(pk=invoice.pk).due_date, datetime.date(2026, 4, 3))
        Delivery.objects.get(pk=self.load.pk).travel_on(Invoice.objects.get(pk=invoice.pk))
        self.assertEqual(Invoice.objects.get(pk=invoice.pk).due_date, datetime.date(2026, 4, 9))

    def test_an_invoice_sent_while_they_paid_from_receipt_still_does_after_the_setting_is_turned_off(self):
        self.from_receipt()
        invoice = self.billed()
        self.from_receipt(False)
        Delivery.objects.get(pk=self.load.pk).record_receipt(datetime.date(2026, 3, 10))
        self.assertEqual(Invoice.objects.get(pk=invoice.pk).due_date, datetime.date(2026, 4, 9))
