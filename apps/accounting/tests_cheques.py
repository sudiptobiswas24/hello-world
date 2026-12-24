"""
L19: cheques, the register of post-dated cheques held, the morning's reminder to deposit them, and a cheque the bank
returns, voided with its charges booked (apps/accounting/cheques.py). Figures in calc_w1-acct/cheques.py: Hooghly's
cheque 004512 for 1,18,000.00 dated 5 Feb 2026, received 10 Jan, deposited 5 Feb, returned 9 Feb with 590.00 charged.
"""

import datetime
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from apps.core.models import Party, PartyRole, PartyRoleAssignment

from .cheques import due_for_deposit, held
from .models import (Account, AccountType, BankStatement, BankStatementLine, Instrument, JournalLine, Payment,
                     PaymentDirection)

D = datetime.date
JAN10, FEB5, FEB9 = D(2026, 1, 10), D(2026, 2, 5), D(2026, 2, 9)


def on(day):
    return mock.patch("django.utils.timezone.localdate", return_value=day)


class ChequeTests(TestCase):
    def setUp(self):
        self.bank = Account.objects.create(code="1200", name="SBI", account_type=AccountType.ASSET, holds_money=True)
        self.ar = Account.objects.create(code="1100", name="Receivables", account_type=AccountType.ASSET)
        self.charges = Account.objects.create(code="5600", name="Bank charges", account_type=AccountType.EXPENSE)
        self.hooghly = Party.objects.create(code="C-HJ", name="Hooghly Jute")
        PartyRoleAssignment.objects.create(party=self.hooghly, role=PartyRole.CUSTOMER)

    def cheque(self, **more):
        return Payment.objects.create(**{
            "party": self.hooghly, "direction": PaymentDirection.RECEIPT, "payment_date": JAN10,
            "amount": Decimal("118000.00"), "bank_account": self.bank, "counterpart_account": self.ar,
            "instrument": Instrument.CHEQUE, "cheque_number": "004512", "cheque_date": FEB5,
            "drawn_on": "UCO Bank", "received_on": JAN10, **more})

    def balance(self, account, through=FEB9):
        return sum((line.debit - line.credit for line in JournalLine.objects.filter(
            account=account, entry__posted=True, entry__date__lte=through)), Decimal("0"))

    def test_a_cheque_names_its_number_and_date(self):
        with self.assertRaisesMessage(ValidationError, "A cheque has a number"):
            self.cheque(cheque_number="")
        with self.assertRaisesMessage(ValidationError, "A cheque has a date written on it"):
            self.cheque(cheque_date=None)
        with self.assertRaisesMessage(ValidationError, "say it is one"):
            self.cheque(instrument=Instrument.TRANSFER)

    def test_held_in_the_register_and_due_on_its_date(self):
        cheque = self.cheque()
        self.assertEqual(list(held()), [cheque])
        self.assertEqual(list(due_for_deposit(D(2026, 2, 4))), [])
        self.assertEqual(list(due_for_deposit(FEB5)), [cheque])

    def test_the_morning_checks_name_it_on_its_date_to_the_bookkeeper(self):
        from apps.web.checks import inbox

        call_command("setup_roles", verbosity=0)
        keeper = User.objects.create_user("keeper")
        keeper.groups.add(Group.objects.get(name="Bookkeeper"))
        self.cheque()
        due = lambda day: {row["key"]: row["count"] for row in inbox(keeper, day=day)}.get("cheques_due")
        self.assertIsNone(due(D(2026, 2, 4)))
        self.assertEqual(due(FEB5), 1)

    def test_not_deposited_before_its_date_and_not_posted_early_by_any_path(self):
        cheque = self.cheque()
        with on(D(2026, 2, 4)), self.assertRaisesMessage(ValidationError, "before its date. Hold it until then"):
            cheque.deposit()
        with self.assertRaisesMessage(ValidationError, "before its date"):
            Payment.objects.get(pk=cheque.pk).post()  # dated 10 Jan, the day it was received
        self.assertFalse(Payment.objects.get(pk=cheque.pk).posted)

    def test_deposited_on_its_day_leaves_the_register(self):
        with on(FEB5):
            cheque = self.cheque().deposit()
        self.assertTrue(cheque.posted)
        self.assertEqual(cheque.payment_date, FEB5)
        self.assertEqual(list(held()), [])
        self.assertEqual(self.balance(self.bank), Decimal("118000.00"))

    def test_returned_unpaid_it_is_voided_and_the_charges_booked(self):
        with on(FEB5):
            cheque = self.cheque().deposit()
        with on(D(2026, 2, 12)):
            cheque.bounce(on_date=FEB9, charges=Decimal("590.00"), charges_account=self.charges)
        cheque.refresh_from_db()
        self.assertEqual((cheque.bounced_on, cheque.bounce_charges, cheque.bounce_charges_account_id),
                         (FEB9, Decimal("590.00"), self.charges.pk))
        self.assertEqual(cheque.voided_entry.date, FEB9)
        self.assertEqual(cheque.bounce_charges_entry.date, FEB9)
        self.assertEqual(self.balance(self.bank), Decimal("-590.00"))
        self.assertEqual(self.balance(self.ar), Decimal("0"))  # 1,18,000 owed again: nothing received against it
        self.assertEqual(self.balance(self.charges), Decimal("590.00"))
        with self.assertRaisesMessage(ValidationError, "already voided, returned on 09 Feb 2026"):
            cheque.bounce(on_date=FEB9)
        with self.assertRaisesMessage(ValidationError, "correct it there"):
            cheque.bounce_charges_entry.reverse_by_hand()

    def test_the_returns_ledger_lines_say_it_was_returned_not_paid(self):
        """Drive acct8: the void's bank line read 'Payment PAY-...' exactly as the deposit's did, the other way."""
        with on(FEB5):
            cheque = self.cheque().deposit()
        with on(FEB9):
            cheque.bounce(charges=Decimal("590.00"), charges_account=self.charges, memo="Funds insufficient")
        cheque.refresh_from_db()
        paid = cheque.journal_entry.lines.get(account=self.bank).description
        returned = cheque.voided_entry.lines.get(account=self.bank)
        self.assertEqual(paid, f"Payment {cheque.number}")
        self.assertEqual((returned.description, cheque.voided_entry.memo), (
            f"Cheque 004512 returned unpaid: Funds insufficient (Payment {cheque.number})",
            "Cheque 004512 returned unpaid: Funds insufficient"))

    def test_the_bank_statement_matches_the_return_and_the_charges(self):
        with on(FEB5):
            cheque = self.cheque().deposit()
        with on(FEB9):
            cheque.bounce(charges=Decimal("590.00"), charges_account=self.charges)
        cheque.refresh_from_db()
        statement = BankStatement.objects.create(bank_account=self.bank, start_date=D(2026, 2, 1),
                                                 end_date=D(2026, 2, 28), opening_balance=0,
                                                 closing_balance=Decimal("-590.00"))
        deposited = BankStatementLine.objects.create(statement=statement, date=FEB5, amount=Decimal("118000.00"))
        returned = BankStatementLine.objects.create(statement=statement, date=FEB9, amount=Decimal("-118000.00"))
        charged = BankStatementLine.objects.create(statement=statement, date=FEB9, amount=Decimal("-590.00"))
        returned.match(Payment.objects.get(pk=cheque.pk))  # the return first, as a voided payment is matched
        deposited.match(Payment.objects.get(pk=cheque.pk))
        charged.match_entry(cheque.bounce_charges_entry)
        self.assertEqual(BankStatementLine.objects.get(pk=returned.pk).returned_payment_id, cheque.pk)
        BankStatement.objects.get(pk=statement.pk).close()

    def test_refusals(self):
        held_cheque = self.cheque()
        with self.assertRaisesMessage(ValidationError, "a cheque held does not bounce"):
            held_cheque.bounce()
        with on(FEB5):
            cheque = self.cheque(cheque_number="004513").deposit()
        with on(FEB9):
            with self.assertRaisesMessage(ValidationError, "Say where the bank's charges go"):
                cheque.bounce(charges=Decimal("590.00"))
            with self.assertRaisesMessage(ValidationError, "is not an expense account"):
                cheque.bounce(charges=Decimal("590.00"), charges_account=self.bank)
            with self.assertRaisesMessage(ValidationError, "is not returned on 2026-02-04"):
                cheque.bounce(on_date=D(2026, 2, 4))
            with self.assertRaisesMessage(ValidationError, "already deposited"):
                cheque.deposit()
        transfer = Payment.objects.create(party=self.hooghly, direction=PaymentDirection.RECEIPT, payment_date=FEB5,
                                          amount=Decimal("10.00"), bank_account=self.bank,
                                          counterpart_account=self.ar, instrument=Instrument.TRANSFER)
        transfer.post()
        with self.assertRaisesMessage(ValidationError, "is voided, not bounced"):
            transfer.bounce()

    def test_over_the_api_as_the_controller_and_refused_to_a_sales_rep(self):
        call_command("setup_roles", verbosity=0)
        controller = User.objects.create_user("controller")
        controller.groups.add(Group.objects.get(name="Controller"))
        client = APIClient()
        client.force_authenticate(controller)
        made = client.post("/api/accounting/payments/", {
            "party": self.hooghly.pk, "direction": "receipt", "payment_date": "2026-01-10", "amount": "118000.00",
            "bank_account": self.bank.pk, "counterpart_account": self.ar.pk, "instrument": "cheque",
            "cheque_number": "004512", "cheque_date": "2026-02-05", "drawn_on": "UCO Bank",
            "received_on": "2026-01-10"}, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        pk = made.json()["id"]
        with on(FEB5):
            register = client.get("/api/accounting/payments/", {"held": "true", "due": "true"})
            self.assertEqual([row["id"] for row in register.json()], [pk])
            early = client.post(f"/api/accounting/payments/{pk}/deposit/", {"date": "2026-02-04"}, format="json")
            self.assertEqual(early.status_code, 400)
            deposited = client.post(f"/api/accounting/payments/{pk}/deposit/", {}, format="json")
            self.assertEqual(deposited.status_code, 200, deposited.content)
            self.assertEqual((deposited.json()["posted"], deposited.json()["payment_date"]), (True, "2026-02-05"))
        with on(FEB9):
            bounced = client.post(f"/api/accounting/payments/{pk}/bounce/", {
                "charges": "590.00", "charges_account": self.charges.pk, "memo": "Funds insufficient"},
                format="json")
        self.assertEqual(bounced.status_code, 200, bounced.content)
        self.assertEqual((bounced.json()["bounced_on"], bounced.json()["bounce_charges"], bounced.json()["voided"]),
                         ("2026-02-09", "590.00", True))
        rep = User.objects.create_user("rep")
        rep.groups.add(Group.objects.get(name="Sales Rep"))
        client.force_authenticate(rep)
        other = self.cheque(cheque_number="004514")
        self.assertEqual(client.post(f"/api/accounting/payments/{other.pk}/deposit/", {}, format="json").status_code,
                         403)
