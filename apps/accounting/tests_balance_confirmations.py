"""
Balance confirmations (accounting.confirmations). Figures from calc_w3-acct/confirmations.py: Kosi Polymers as at
30 Sep 2026 owed 1,11,100.00 (bill 1,18,000.00 less 50,000.00 paid; bill 59,000.00 less a debit note of 5,900.00;
10,000.00 paid ahead). After the letter, a bill of 27 Sep for 23,600.00 is posted and a payment of 3 Oct made; Kosi
replies on 10 Oct with 1,34,700.00 and its invoice KP/77: the difference is 23,600.00 against the balance the letter
told them, never against the books as they read on 10 Oct (which agree with Kosi). Refusals R1 to R14 first.
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core import mail
from django.core.exceptions import ValidationError
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.core.models import Party, PartyRole, PartyRoleAssignment
from apps.purchasing.models import Bill, BillLine, BillPayment
from apps.sales.models import InvoicePayment
from apps.sales.tests_base import SalesTestCase

from .confirmations import (BalanceConfirmation, BalanceConfirmationRun, LineKind, ReplyItem, ReplyStatus,
                            balance_as_at, differences_to_clear)
from .models import Account, AccountType, Payment, PaymentDirection

D = datetime.date
SEP30, OCT5, OCT10, OCT12 = D(2026, 9, 30), D(2026, 10, 5), D(2026, 10, 10), D(2026, 10, 12)


def on(day):
    return mock.patch("django.utils.timezone.localdate", return_value=day)


class ConfirmationTestCase(SalesTestCase):
    def setUp(self):
        super().setUp()
        self.payable = Account.objects.create(code="2000", name="Payables", account_type=AccountType.LIABILITY)
        self.expense = Account.objects.create(code="6000", name="Granules", account_type=AccountType.EXPENSE)
        self.kosi = self.vendor("V-KOSI", "Kosi Polymers", "accounts@kosi.example")
        self.ganga = self.vendor("V-GANGA", "Ganga Sacks", "")
        self.b1 = self.bill(self.kosi, D(2026, 9, 15), "KP/61", "118000")
        self.b2 = self.bill(self.kosi, D(2026, 9, 22), "KP/66", "59000")
        p1 = self.pay(self.kosi, D(2026, 9, 25), "50000")
        BillPayment.objects.create(bill=self.b1, payment=p1, amount=Decimal("50000"), date=D(2026, 9, 25))
        self.bill(self.kosi, D(2026, 9, 28), "KP/DN1", "5900", debits=self.b2)
        self.p2 = self.pay(self.kosi, D(2026, 9, 29), "10000")  # paid ahead, on account
        self.bill(self.ganga, D(2026, 9, 28), "GS/40", "35400")

    def vendor(self, code, name, email):
        party = Party.objects.create(code=code, name=name, email=email)
        PartyRoleAssignment.objects.create(party=party, role=PartyRole.VENDOR)
        return party

    def bill(self, vendor, day, reference, amount, debits=None):
        made = Bill.objects.create(vendor=vendor, bill_date=day, payable_account=self.payable, reference=reference,
                                   debits=debits)
        BillLine.objects.create(bill=made, description="Granules", quantity=Decimal("1"), unit_price=Decimal(amount),
                                expense_account=self.expense)
        made.post()
        return made

    def pay(self, vendor, day, amount):
        payment = Payment.objects.create(party=vendor, direction=PaymentDirection.DISBURSEMENT, payment_date=day,
                                         amount=Decimal(amount), bank_account=self.bank,
                                         counterpart_account=self.payable)
        payment.post()
        return payment

    def make_run(self, side="payable", as_at=SEP30):
        with on(OCT5):
            return BalanceConfirmationRun.objects.create(as_at=as_at, side=side)

    def letter(self, run=None, party=None):
        with on(OCT5):
            return BalanceConfirmation.make(run or self.make_run(), party or self.kosi)


class Refused(ConfirmationTestCase):
    def test_R1_R2_R4_the_run_a_day_to_come_a_side_and_fixed_once_made(self):
        with on(OCT5), self.assertRaisesMessage(ValidationError, "A balance is not confirmed as at 2026-10-06: that "
                                                                 "day has not come"):
            BalanceConfirmationRun.objects.create(as_at=D(2026, 10, 6), side="payable")
        with on(OCT5), self.assertRaisesMessage(ValidationError, "Customers or vendors"):
            BalanceConfirmationRun.objects.create(as_at=SEP30, side="stock")
        made = self.make_run()
        made.as_at = D(2026, 9, 29)
        with self.assertRaisesMessage(ValidationError, "The day and side of a run are fixed once it is made"):
            made.save()
        made = BalanceConfirmationRun.objects.get(pk=made.pk)
        made.note = "For the half-year audit."
        made.save()  # its note is not what a letter stated

    def test_R3_one_letter_a_party_a_run(self):
        made = self.letter()
        with on(OCT5), self.assertRaisesMessage(ValidationError, f"Kosi Polymers has a letter in {made.run} already"):
            BalanceConfirmation.make(made.run, self.kosi)

    def test_R5_to_R7_the_reply(self):
        letter = self.letter()
        with on(OCT10), self.assertRaisesMessage(ValidationError, "Say the balance they say is owed"):
            letter.record_reply(agreed=False)
        with on(OCT10), self.assertRaisesMessage(ValidationError, "Agreed is our 111,100.00; they say 134,700.00. "
                                                                  "Record that it differs"):
            letter.record_reply(agreed=True, their_balance=Decimal("134700"))
        with on(OCT10), self.assertRaisesMessage(ValidationError, "is the balance the letter told them: record that "
                                                                  "they agreed"):
            letter.record_reply(agreed=False, their_balance=Decimal("111100.00"))
        with on(OCT10), self.assertRaisesMessage(ValidationError, "not dated 29 Sep 2026, before it"):
            letter.record_reply(agreed=True, replied_on=D(2026, 9, 29))
        with on(OCT10), self.assertRaisesMessage(ValidationError, "that day has not come"):
            letter.record_reply(agreed=True, replied_on=D(2026, 10, 11))
        with on(OCT10):
            letter.record_reply(agreed=True)
        with on(OCT10), self.assertRaisesMessage(ValidationError, "reply is recorded (agreed). Withdraw it"):
            BalanceConfirmation.objects.get(pk=letter.pk).record_reply(agreed=True)

    def test_R8_their_items_only_on_a_reply_that_differs(self):
        letter = self.letter()
        with self.assertRaisesMessage(ValidationError, "record that it differs, with their balance, first"):
            ReplyItem.objects.create(confirmation=letter, reference="KP/77", amount=Decimal("23600"))
        with on(OCT10):
            letter.record_reply(agreed=True)
        with self.assertRaisesMessage(ValidationError, "record that it differs"):
            ReplyItem.objects.create(confirmation=letter, reference="KP/77", amount=Decimal("23600"))

    def test_R9_R11_R13_cleared_items_hold_the_reply(self):
        letter = self.letter()
        with on(OCT10):
            letter.record_reply(agreed=False, their_balance=Decimal("134700"))
        item = ReplyItem.objects.create(confirmation=letter, reference="KP/77", date=D(2026, 9, 27),
                                        amount=Decimal("23600"))
        with on(OCT12), self.assertRaisesMessage(ValidationError, "Say what was done about it"):
            item.clear()
        with on(OCT12), self.assertRaisesMessage(ValidationError, "it is not cleared on 09 Oct 2026, before it"):
            item.clear(on_date=D(2026, 10, 9), note="Posted")
        with on(OCT12), self.assertRaisesMessage(ValidationError, "that day has not come"):
            item.clear(on_date=D(2026, 10, 13), note="Posted")
        with on(OCT12):
            item.clear(note="Posted as their bill of 27 Sep")
        with on(OCT12), self.assertRaisesMessage(ValidationError, "KP/77 was cleared on 12 Oct 2026"):
            ReplyItem.objects.get(pk=item.pk).clear(note="again")
        with self.assertRaisesMessage(ValidationError, "un-clear it to delete it"):
            ReplyItem.objects.get(pk=item.pk).delete()
        changed = ReplyItem.objects.get(pk=item.pk)
        changed.amount = Decimal("23000")
        with self.assertRaisesMessage(ValidationError, "un-clear it to change it"):
            changed.save()
        with self.assertRaisesMessage(ValidationError, "KP/77 of the reply is cleared. Un-clear them first"):
            BalanceConfirmation.objects.get(pk=letter.pk).withdraw_reply()
        # The reverse of each: un-cleared, deleted; the reply withdrawn and the letter awaits one again.
        ReplyItem.objects.get(pk=item.pk).unclear()
        with self.assertRaisesMessage(ValidationError, "KP/77 is not cleared"):
            ReplyItem.objects.get(pk=item.pk).unclear()
        BalanceConfirmation.objects.get(pk=letter.pk).withdraw_reply()
        letter = BalanceConfirmation.objects.get(pk=letter.pk)
        self.assertEqual((letter.status, letter.their_balance, letter.replied_on, letter.reply_items.count()),
                         (ReplyStatus.AWAITING, None, None, 0))
        with self.assertRaisesMessage(ValidationError, "has not replied; there is nothing to withdraw"):
            letter.withdraw_reply()

    def test_R10_R12_a_letter_sent_or_answered_stays(self):
        letter = self.letter()
        quiet = self.letter(letter.run, self.ganga)
        with self.assertRaisesMessage(ValidationError, "Ganga Sacks has no email address"):
            quiet.email_to_party()
        self.assertIsNone(BalanceConfirmation.objects.get(pk=quiet.pk).emailed_at)
        self.assertEqual(letter.email_to_party(), "accounts@kosi.example")
        with self.assertRaisesMessage(ValidationError, "has been emailed; it stays as the record"):
            BalanceConfirmation.objects.get(pk=letter.pk).delete()
        with self.assertRaisesMessage(ValidationError, "has letters emailed or answered (V-KOSI)"):
            BalanceConfirmationRun.objects.get(pk=letter.run_id).delete()
        BalanceConfirmation.objects.get(pk=quiet.pk).delete()  # neither sent nor answered: taken back


class TheLetter(ConfirmationTestCase):
    def test_the_balance_and_its_open_documents_as_at_the_day(self):
        letter = self.letter()
        self.assertEqual(letter.balance, Decimal("111100.00"))
        lines = [(line.kind, line.reference, line.their_reference, line.amount) for line in letter.lines.order_by("pk")]
        self.assertEqual(lines, [
            (LineKind.DOCUMENT, self.b1.number, "KP/61", Decimal("68000.00")),
            (LineKind.DOCUMENT, self.b2.number, "KP/66", Decimal("53100.00")),
            (LineKind.ON_ACCOUNT, self.p2.number, "", Decimal("-10000.00")),
        ])
        self.assertEqual(sum(line[3] for line in lines), letter.balance)  # it foots: no line of other entries
        pdf = letter.render_pdf()
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(letter.email_to_party(), "accounts@kosi.example")
        self.assertEqual((mail.outbox[0].attachments[0][0], mail.outbox[0].to), (f"{letter.number}.pdf",
                                                                                 ["accounts@kosi.example"]))
        self.assertEqual(BalanceConfirmation.objects.get(pk=letter.pk).emailed_to, "accounts@kosi.example")

    def test_a_journal_to_the_control_account_is_a_line_of_its_own(self):
        from .models import JournalEntry, JournalLine

        entry = JournalEntry.objects.create(date=D(2026, 9, 30), reference="JV-1", memo="Rate difference agreed")
        JournalLine.objects.create(entry=entry, account=self.expense, debit=Decimal("500"))
        JournalLine.objects.create(entry=entry, account=self.payable, party=self.kosi, credit=Decimal("500"))
        entry.post()
        letter = self.letter()
        self.assertEqual(letter.balance, Decimal("111600.00"))
        other = letter.lines.get(kind=LineKind.OTHER)
        self.assertEqual(other.amount, Decimal("500.00"))

    def test_a_reply_after_a_later_posting_is_weighed_against_the_balance_as_told(self):
        letter = self.letter()
        # After the letter: a payment of 3 Oct (after the day), the advance applied on 4 Oct, and a bill dated 27 Sep
        # posted now, back into the day.
        p3 = self.pay(self.kosi, D(2026, 10, 3), "68000")
        BillPayment.objects.create(bill=self.b1, payment=p3, amount=Decimal("68000"), date=D(2026, 10, 3))
        BillPayment.objects.create(bill=self.b2, payment=self.p2, amount=Decimal("10000"), date=D(2026, 10, 4))
        self.bill(self.kosi, D(2026, 9, 27), "KP/77", "23600")
        self.assertEqual(balance_as_at("payable", self.kosi, SEP30), Decimal("134700.00"))
        with on(OCT10):
            letter.record_reply(agreed=False, their_balance=Decimal("134700.00"), note="Our KP/77 is missing")
        ReplyItem.objects.create(confirmation=letter, reference="KP/77", date=D(2026, 9, 27), amount=Decimal("23600"),
                                 description="Our invoice of 27 Sep")
        letter = BalanceConfirmation.objects.get(pk=letter.pk)
        self.assertEqual((letter.balance, letter.difference(), letter.unexplained(), letter.books_now()),
                         (Decimal("111100.00"), Decimal("23600.00"), Decimal("0.00"), Decimal("134700.00")))
        # The kept lines are what the letter said, not the books today.
        self.assertEqual(letter.lines.get(reference=self.b1.number).amount, Decimal("68000.00"))
        rows = differences_to_clear()
        self.assertEqual([(row["party"], row["reference"], row["amount"], row["difference"]) for row in rows],
                         [("V-KOSI", "KP/77", Decimal("23600.00"), Decimal("23600.00"))])
        with on(OCT12):
            letter.reply_items.get().clear(note="Posted as their bill of 27 Sep")
        self.assertEqual(differences_to_clear(), [])

    def test_what_their_items_leave_unexplained_is_listed(self):
        letter = self.letter()
        with on(OCT10):
            letter.record_reply(agreed=False, their_balance=Decimal("134700.00"))
        ReplyItem.objects.create(confirmation=letter, reference="KP/77", amount=Decimal("20000"))
        rows = differences_to_clear("payable")
        self.assertEqual([(row["reference"], row["amount"]) for row in rows],
                         [("KP/77", Decimal("20000.00")), ("", Decimal("3600.00"))])
        self.assertEqual(differences_to_clear("receivable"), [])

    def test_a_customer_letter_reads_the_receivable(self):
        order = self.make_order(quantity="10", price="100")
        invoice = order.create_invoice(self.ar, invoice_date=D(2026, 9, 10))
        invoice.post()
        first = self.receipt("400", on=D(2026, 9, 12))
        # Applied the day it came in: an allocation made without a date is dated the day it is made, after the run.
        InvoicePayment.objects.create(invoice=invoice, payment=first, amount=Decimal("400"), date=D(2026, 9, 12))
        on_account = self.receipt("150", on=D(2026, 9, 20))
        run = self.make_run(side="receivable")
        letter = self.letter(run, self.customer)
        self.assertEqual(letter.balance, Decimal("450.00"))
        self.assertEqual([(line.kind, line.amount) for line in letter.lines.order_by("pk")],
                         [(LineKind.DOCUMENT, Decimal("600.00")), (LineKind.ON_ACCOUNT, Decimal("-150.00"))])
        self.assertEqual(letter.lines.get(kind=LineKind.ON_ACCOUNT).reference, on_account.number)

    def test_every_party_with_a_balance(self):
        run = self.make_run()
        with on(OCT5):
            made = run.add_every_party()
        self.assertEqual(sorted(letter.party.code for letter in made), ["V-GANGA", "V-KOSI"])
        self.assertEqual(BalanceConfirmation.objects.get(run=run, party=self.ganga).balance, Decimal("35400.00"))
        with on(OCT5):
            self.assertEqual(run.add_every_party(), [])  # each written to once


class AsARole(ConfirmationTestCase):
    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)

    def as_(self, role):
        user, _ = User.objects.get_or_create(username=role.replace(" ", "_").lower())
        user.groups.add(Group.objects.get(name=role))
        client = APIClient()
        client.force_authenticate(user)
        return client


class OverTheApi(AsARole):
    def test_R14_the_bookkeeper_runs_it_and_a_clerk_or_a_rep_reads_nothing(self):
        for role in ("Purchasing Clerk", "Sales Rep"):
            client = self.as_(role)
            self.assertEqual(client.get("/api/accounting/balance-confirmation-runs/").status_code, 403, role)
            self.assertEqual(client.get("/api/accounting/balance-confirmations/").status_code, 403, role)
        keeper = self.as_("Bookkeeper")
        with on(OCT5):
            run = keeper.post("/api/accounting/balance-confirmation-runs/", {"as_at": "2026-09-30", "side": "payable"},
                              format="json")
        self.assertEqual(run.status_code, 201, run.content)
        with on(OCT5):
            letter = keeper.post("/api/accounting/balance-confirmations/", {"run": run.json()["id"],
                                                                            "party": self.kosi.pk}, format="json")
        self.assertEqual(letter.status_code, 201, letter.content)
        pk = letter.json()["id"]
        self.assertEqual(letter.json()["balance"], "111100.00")
        pdf = keeper.get(f"/api/accounting/balance-confirmations/{pk}/pdf/")
        self.assertEqual((pdf.status_code, pdf["Content-Type"]), (200, "application/pdf"))
        sent = keeper.post(f"/api/accounting/balance-confirmations/{pk}/send/", {}, format="json")
        self.assertEqual((sent.status_code, sent.json()["sent_to"]), (200, "accounts@kosi.example"), sent.content)
        self.bill(self.kosi, D(2026, 9, 27), "KP/77", "23600")
        with on(OCT10):
            replied = keeper.post(f"/api/accounting/balance-confirmations/{pk}/reply/", {
                "agreed": "false", "their_balance": "134700.00", "replied_on": "2026-10-10"}, format="json")
        self.assertEqual(replied.status_code, 200, replied.content)
        body = replied.json()
        self.assertEqual((body["status"], body["difference"], body["books_now"], body["moved_since"]),
                         ("differs", "23600.00", "134700.00", "23600.00"))
        item = keeper.post("/api/accounting/reply-items/", {"confirmation": pk, "reference": "KP/77",
                                                            "date": "2026-09-27", "amount": "23600.00"}, format="json")
        self.assertEqual(item.status_code, 201, item.content)
        listed = keeper.get("/api/accounting/balance-confirmations/differences/").json()
        self.assertEqual((listed["count"], listed["results"][0]["amount"]), (1, "23600.00"))
        with on(OCT12):
            cleared = keeper.post(f"/api/accounting/reply-items/{item.json()['id']}/clear/",
                                  {"note": "Posted as their bill"}, format="json")
        self.assertEqual((cleared.status_code, cleared.json()["cleared_on"]), (200, "2026-10-12"), cleared.content)
        self.assertEqual(keeper.post(f"/api/accounting/reply-items/{item.json()['id']}/unclear/", {},
                                     format="json").status_code, 200)
        with on(OCT12):  # the same from the letter, as its screen asks it
            cleared = keeper.post(f"/api/accounting/balance-confirmations/{pk}/clear_item/",
                                  {"item": str(item.json()["id"]), "note": "Posted as their bill"}, format="json")
        self.assertEqual((cleared.status_code, cleared.json()["reply_items"][0]["cleared_on"]), (200, "2026-10-12"),
                         cleared.content)
        self.assertEqual(keeper.get("/api/accounting/balance-confirmations/differences/").json()["count"], 0)
        self.assertEqual(self.as_("Purchasing Clerk").post(f"/api/accounting/balance-confirmations/{pk}/withdraw_reply/",
                                                           {}, format="json").status_code, 403)


class ANumberIsNeverUsedTwice(AsARole):
    """The review's p6: a letter deleted unsent left its run numbering into a number already taken."""

    def test_a_party_is_written_to_again_after_its_unsent_letter_was_deleted(self):
        run = self.make_run()
        with on(OCT5):
            kosi = BalanceConfirmation.make(run, self.kosi)
            ganga = BalanceConfirmation.make(run, self.ganga)
        deleted = kosi.number
        kosi.delete()  # not emailed, not answered: its reverse
        with on(OCT5):
            again = BalanceConfirmation.make(run, self.kosi)
        self.assertNotIn(again.number, (deleted, ganga.number))
        self.assertEqual(again.balance, Decimal("111100.00"))
        third = self.vendor("V-THIRD", "Third Weavers", "")
        self.bill(third, D(2026, 9, 20), "TW/1", "1000")
        fourth = self.vendor("V-FOURTH", "Fourth Films", "")
        self.bill(fourth, D(2026, 9, 21), "FF/9", "2000")
        keeper = self.as_("Bookkeeper")
        with on(D(2026, 10, 6)):
            one = keeper.post("/api/accounting/balance-confirmations/", {"run": run.pk, "party": third.pk},
                              format="json")
            every = keeper.post(f"/api/accounting/balance-confirmation-runs/{run.pk}/add_every_party/", {},
                                format="json")
        self.assertEqual(one.status_code, 201, one.content)
        self.assertEqual(one.json()["balance"], "1000.00")
        self.assertEqual(every.status_code, 200, every.content)
        numbers = list(BalanceConfirmation.objects.filter(run=run).values_list("number", flat=True))
        self.assertEqual((len(numbers), len(set(numbers)), deleted in numbers), (4, 4, False))
        self.assertEqual(BalanceConfirmation.objects.get(run=run, party=fourth).balance, Decimal("2000.00"))
