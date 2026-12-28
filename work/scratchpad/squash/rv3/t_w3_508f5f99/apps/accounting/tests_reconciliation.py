"""
Bank reconciliation.

The control that proves the ledger matches reality. Everything else in
this system derives one number from another inside the same system; this
is the only place an outside source gets to disagree, and a
books-to-bank difference nobody has explained is how both fraud and
plain error stay invisible.
"""

import datetime
from decimal import Decimal

from django.db import IntegrityError
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone

from apps.core.models import (
    Company,
    Currency,
    Party,
    PartyRole,
    PartyRoleAssignment,
    UnitOfMeasure,
)

from .models import (
    Account,
    AccountType,
    BankStatement,
    BankStatementLine,
    Payment,
    PaymentDirection,
)


class ReconciliationTestCase(TestCase):
    def setUp(self):
        self.usd = Currency.objects.create(code="USD", name="USD", is_base=True)
        UnitOfMeasure.objects.create(code="ea", name="Each")
        acc = lambda c, n, t, **more: Account.objects.create(code=c, name=n, account_type=t, **more)
        self.bank = acc("1010", "Bank", AccountType.ASSET, holds_money=True)
        self.other_bank = acc("1011", "Savings", AccountType.ASSET, holds_money=True)
        self.ar = acc("1100", "AR", AccountType.ASSET)
        self.ap = acc("2000", "AP", AccountType.LIABILITY)
        self.charges = acc("5800", "Bank Charges", AccountType.EXPENSE)
        Company.objects.create(name="Test Co", base_currency=self.usd)

        self.customer = Party.objects.create(
            code="C-1", name="Acme", default_currency=self.usd
        )
        PartyRoleAssignment.objects.create(party=self.customer, role=PartyRole.CUSTOMER)

    def receipt(self, amount, on=datetime.date(2026, 1, 5), account=None):
        payment = Payment.objects.create(
            party=self.customer, direction=PaymentDirection.RECEIPT,
            payment_date=on, amount=Decimal(amount), currency=self.usd,
            bank_account=account or self.bank, counterpart_account=self.ar,
        )
        payment.post()
        return payment

    def disbursement(self, amount, on=datetime.date(2026, 1, 6)):
        payment = Payment.objects.create(
            party=self.customer, direction=PaymentDirection.DISBURSEMENT,
            payment_date=on, amount=Decimal(amount), currency=self.usd,
            bank_account=self.bank, counterpart_account=self.ap,
        )
        payment.post()
        return payment

    def statement(self, opening="0", closing="0"):
        return BankStatement.objects.create(
            bank_account=self.bank, start_date=datetime.date(2026, 1, 1),
            end_date=datetime.date(2026, 1, 31),
            opening_balance=Decimal(opening), closing_balance=Decimal(closing),
        )

    def line(self, statement, amount, on=datetime.date(2026, 1, 5), **kwargs):
        return BankStatementLine.objects.create(
            statement=statement, date=on, amount=Decimal(amount), **kwargs
        )


class StatementIntegrityTests(ReconciliationTestCase):
    def test_a_statement_that_does_not_foot_is_caught(self):
        """Keyed in wrong. No point reconciling against it until fixed."""
        statement = self.statement("0", "1000")
        self.line(statement, "900")

        self.assertEqual(statement.statement_difference(), Decimal("100"))
        with self.assertRaisesMessage(ValidationError, "Fix the statement"):
            statement.close()

    def test_a_statement_that_foots_passes_that_check(self):
        statement = self.statement("0", "1000")
        self.line(statement, "1000")
        self.assertEqual(statement.statement_difference(), Decimal("0"))

    def test_it_cannot_end_before_it_starts(self):
        statement = BankStatement(
            bank_account=self.bank, start_date=datetime.date(2026, 2, 1),
            end_date=datetime.date(2026, 1, 1),
            opening_balance=Decimal("0"), closing_balance=Decimal("0"),
        )
        with self.assertRaisesMessage(ValidationError, "cannot end before it starts"):
            statement.clean()


class MatchingTests(ReconciliationTestCase):
    def test_a_matched_line_is_explained(self):
        payment = self.receipt("1000")
        statement = self.statement("0", "1000")
        line = self.line(statement, "1000")

        line.match(payment)

        self.assertTrue(line.is_resolved())
        self.assertTrue(payment.is_reconciled())

    def test_the_sign_has_to_agree(self):
        """A bank showing money out cannot be a receipt."""
        payment = self.receipt("1000")
        statement = self.statement("0", "-1000")
        line = self.line(statement, "-1000")

        with self.assertRaisesMessage(ValidationError, "Matching them would hide"):
            line.match(payment)

    def test_the_amount_has_to_agree(self):
        payment = self.receipt("1000")
        statement = self.statement("0", "999")
        line = self.line(statement, "999")

        with self.assertRaisesMessage(ValidationError, "Matching them would hide"):
            line.match(payment)

    def test_another_account_s_payment_cannot_match(self):
        payment = self.receipt("1000", account=self.other_bank)
        statement = self.statement("0", "1000")
        line = self.line(statement, "1000")

        with self.assertRaisesMessage(ValidationError, "different bank account"):
            line.match(payment)

    def test_a_voided_payment_never_reached_the_bank(self):
        payment = self.receipt("1000")
        payment.void()
        statement = self.statement("0", "1000")
        line = self.line(statement, "1000")

        with self.assertRaisesMessage(ValidationError, "never reached the bank"):
            line.match(payment)

    def test_a_payment_can_only_be_matched_once(self):
        payment = self.receipt("1000")
        first = self.statement("0", "1000")
        self.line(first, "1000").match(payment)

        second = BankStatement.objects.create(
            bank_account=self.bank, start_date=datetime.date(2026, 2, 1),
            end_date=datetime.date(2026, 2, 28),
            opening_balance=Decimal("1000"), closing_balance=Decimal("2000"),
        )
        line = self.line(second, "1000", on=datetime.date(2026, 2, 5))

        with self.assertRaisesMessage(ValidationError, "already matched"):
            line.match(payment)
        # Written past match(), the database still refuses it.
        with self.assertRaises(IntegrityError):
            BankStatementLine.objects.filter(pk=line.pk).update(payment=payment)

    def test_a_line_can_be_unmatched(self):
        payment = self.receipt("1000")
        statement = self.statement("0", "1000")
        line = self.line(statement, "1000")
        line.match(payment)

        line.unmatch()

        self.assertFalse(line.is_resolved())


class AutoMatchTests(ReconciliationTestCase):
    def test_it_matches_the_obvious_ones(self):
        self.receipt("1000", on=datetime.date(2026, 1, 5))
        self.disbursement("250", on=datetime.date(2026, 1, 6))
        statement = self.statement("0", "750")
        self.line(statement, "1000", on=datetime.date(2026, 1, 6))
        self.line(statement, "-250", on=datetime.date(2026, 1, 7))

        matched = statement.auto_match()

        self.assertEqual(len(matched), 2)
        self.assertEqual(statement.unresolved_lines(), [])

    def test_two_candidates_means_neither_is_taken(self):
        """An automatic match that is wrong is worse than no match,
        because nobody looks at it again."""
        self.receipt("500", on=datetime.date(2026, 1, 5))
        self.receipt("500", on=datetime.date(2026, 1, 6))
        statement = self.statement("0", "500")
        self.line(statement, "500", on=datetime.date(2026, 1, 6))

        matched = statement.auto_match()

        self.assertEqual(matched, [])
        self.assertEqual(len(statement.unresolved_lines()), 1)

    def test_a_line_it_may_not_match_is_listed_and_the_rest_are_matched(self):
        """O414: one line on a voided receipt stopped the run, and the bank charges beside it went unmatched."""
        returned = self.receipt("1000", on=datetime.date(2026, 1, 5))
        # Voided after the statement's month, as the demo's was: on the statement's days it stood.
        returned.void(memo="Recalled", on_date=datetime.date(2026, 2, 3))
        self.disbursement("250", on=datetime.date(2026, 1, 6))
        statement = self.statement("0", "750")
        refused = self.line(statement, "1000", on=datetime.date(2026, 1, 6))
        self.line(statement, "-250", on=datetime.date(2026, 1, 7))

        not_matched = []
        matched = statement.auto_match(not_matched=not_matched)

        self.assertEqual([line.amount for line in matched], [Decimal("-250")])
        self.assertEqual([line for line, _why in not_matched], [refused])
        self.assertIn("voided", not_matched[0][1])

    def test_a_cheque_deposited_and_returned_in_one_statement_has_both_lines_matched(self):
        """
        Drive acct6: deposited on the 6th, returned unpaid on the 9th and voided that day. Its void took it off what
        is unpresented, so neither line had a candidate and the run said 'Matched 0' and nothing else. The return
        line is matched to the void and the deposit line to the payment, in that order, whatever order they come in.
        """
        bounced = self.receipt("1000", on=datetime.date(2026, 1, 5))
        bounced.void(memo="Funds insufficient", on_date=datetime.date(2026, 1, 9))
        statement = self.statement("0", "0")
        deposit = self.line(statement, "1000", on=datetime.date(2026, 1, 6))
        back = self.line(statement, "-1000", on=datetime.date(2026, 1, 9))

        not_matched = []
        matched = statement.auto_match(not_matched=not_matched)

        self.assertEqual((sorted(line.pk for line in matched), not_matched), (sorted([deposit.pk, back.pk]), []))
        deposit.refresh_from_db()
        back.refresh_from_db()
        self.assertEqual((deposit.payment_id, back.returned_payment_id), (bounced.pk, bounced.pk))
        self.assertEqual(statement.unresolved_lines(), [])

    def test_two_lines_the_books_never_had_are_not_explained_by_a_receipt_voided_as_keyed_twice(self):
        """
        Review of acct6: a receipt keyed twice and voided on the 6th never reached the bank. A withdrawal of 1,000 on
        the 8th and a customer's transfer of 1,000 on the 9th, neither in the books, were matched as its return and
        its deposit, and the statement closed over an unrecorded receipt and an unrecorded withdrawal. A bank returns
        nothing before it has credited it, and the books' void came before the bank showed any deposit at all.
        """
        mistake = self.receipt("1000", on=datetime.date(2026, 1, 5))
        mistake.void(memo="Keyed twice", on_date=datetime.date(2026, 1, 6))
        statement = self.statement("0", "0")
        withdrawal = self.line(statement, "-1000", on=datetime.date(2026, 1, 8), description="ATM WDL")
        transfer = self.line(statement, "1000", on=datetime.date(2026, 1, 9), description="NEFT OTHER CUSTOMER")

        not_matched = []
        self.assertEqual(statement.auto_match(not_matched=not_matched), [])

        self.assertEqual(not_matched, [])
        self.assertEqual(sorted(line.pk for line in statement.unresolved_lines()),
                         sorted([withdrawal.pk, transfer.pk]))
        with self.assertRaisesMessage(ValidationError, "2 statement line(s) are still unexplained"):
            statement.close()

    def test_a_payment_voided_before_the_bank_showed_any_deposit_was_not_sent_back_by_it(self):
        """The same two lines the other way round, the credit first: the void on the 6th still came before it."""
        mistake = self.receipt("1000", on=datetime.date(2026, 1, 5))
        mistake.void(memo="Keyed twice", on_date=datetime.date(2026, 1, 6))
        statement = self.statement("0", "0")
        self.line(statement, "1000", on=datetime.date(2026, 1, 8), description="NEFT OTHER CUSTOMER")
        self.line(statement, "-1000", on=datetime.date(2026, 1, 9), description="ATM WDL")

        self.assertEqual(statement.auto_match(), [])
        self.assertEqual(len(statement.unresolved_lines()), 2)

    def test_the_return_of_a_payment_the_bank_never_showed_is_not_matched_on_its_own(self):
        """
        Review of acct6: a voided payment the bank showed neither way is a candidate only for the pair of lines
        that shows both its movements. A debit of its amount near the void's day, with no deposit, is something
        else the books do not have.
        """
        never_banked = self.receipt("1000", on=datetime.date(2026, 1, 5))
        never_banked.void(memo="Customer stopped it", on_date=datetime.date(2026, 1, 9))
        statement = self.statement("0", "-1000")
        debit = self.line(statement, "-1000", on=datetime.date(2026, 1, 9))

        self.assertEqual(statement.auto_match(), [])

        debit.refresh_from_db()
        self.assertIsNone(debit.returned_payment_id)

    def test_a_genuine_deposit_is_matched_beside_its_voided_duplicate(self):
        """
        Review of acct6: the duplicate of a receipt, voided the same day, counted as a second candidate for the
        genuine deposit, and the line that used to be matched was left with '2 payments or entries ... by hand'.
        """
        genuine = self.receipt("1000", on=datetime.date(2026, 1, 5))
        duplicate = self.receipt("1000", on=datetime.date(2026, 1, 5))
        duplicate.void(memo="Keyed twice", on_date=datetime.date(2026, 1, 5))
        statement = self.statement("0", "1000")
        deposit = self.line(statement, "1000", on=datetime.date(2026, 1, 6))

        not_matched = []
        self.assertEqual(statement.auto_match(not_matched=not_matched), [deposit])

        deposit.refresh_from_db()
        self.assertEqual((deposit.payment_id, not_matched), (genuine.pk, []))

    def test_a_bounced_pair_whose_deposit_another_receipt_fits_is_left_with_why(self):
        """The deposit line fits a live receipt as well as the bounced cheque: neither line is matched, and it says so."""
        bounced = self.receipt("1000", on=datetime.date(2026, 1, 5))
        bounced.void(memo="Funds insufficient", on_date=datetime.date(2026, 1, 9))
        self.receipt("1000", on=datetime.date(2026, 1, 6))
        statement = self.statement("0", "0")
        deposit = self.line(statement, "1000", on=datetime.date(2026, 1, 6))
        back = self.line(statement, "-1000", on=datetime.date(2026, 1, 9))

        not_matched = []
        self.assertEqual(statement.auto_match(not_matched=not_matched), [])

        self.assertEqual([line for line, _why in not_matched], [deposit, back])
        self.assertEqual(not_matched[0][1], "2 payments or entries of 1000.00 are near it; match it by hand")
        self.assertIn(bounced.number, not_matched[1][1])

    def test_a_line_more_than_one_thing_fits_is_said_with_why(self):
        self.receipt("500", on=datetime.date(2026, 1, 5))
        self.receipt("500", on=datetime.date(2026, 1, 6))
        statement = self.statement("0", "500")
        line = self.line(statement, "500", on=datetime.date(2026, 1, 6))
        not_matched = []
        self.assertEqual(statement.auto_match(not_matched=not_matched), [])
        self.assertEqual(not_matched, [(line, "2 payments or entries of 500.00 are near it; match it by hand")])

    def test_a_distant_date_is_not_matched(self):
        self.receipt("1000", on=datetime.date(2026, 1, 1))
        statement = self.statement("0", "1000")
        self.line(statement, "1000", on=datetime.date(2026, 1, 30))

        self.assertEqual(statement.auto_match(tolerance_days=5), [])


class BankOriginatedTests(ReconciliationTestCase):
    """The handful of lines the bank starts — charges, interest. Without
    a way to post them, reconciliation stalls on exactly the entries
    nobody would otherwise record."""

    def test_a_bank_charge_can_be_posted_straight_out(self):
        statement = self.statement("0", "-15")
        line = self.line(statement, "-15", on=datetime.date(2026, 1, 31))

        line.post_to(self.charges, memo="Quarterly account fee")

        self.assertTrue(line.is_resolved())
        self.assertEqual(
            line.journal_entry.lines.get(account=self.charges).debit, Decimal("15")
        )
        self.assertEqual(
            line.journal_entry.lines.get(account=self.bank).credit, Decimal("15")
        )

    def test_interest_received_goes_the_other_way(self):
        interest = Account.objects.create(
            code="4800", name="Interest", account_type=AccountType.INCOME
        )
        statement = self.statement("0", "12")
        line = self.line(statement, "12")

        line.post_to(interest)

        self.assertEqual(line.journal_entry.lines.get(account=self.bank).debit, Decimal("12"))
        self.assertEqual(line.journal_entry.lines.get(account=interest).credit, Decimal("12"))

    def test_an_explained_line_cannot_be_explained_twice(self):
        statement = self.statement("0", "-15")
        line = self.line(statement, "-15")
        line.post_to(self.charges)

        with self.assertRaisesMessage(ValidationError, "already explained"):
            line.post_to(self.charges)


class ReconcileTests(ReconciliationTestCase):
    def test_a_clean_period_reconciles_and_closes(self):
        payment = self.receipt("1000")
        statement = self.statement("0", "1000")
        self.line(statement, "1000").match(payment)

        report = statement.reconciliation()
        self.assertEqual(report["difference"], Decimal("0"))
        self.assertTrue(statement.is_reconciled())

        statement.close()
        self.assertTrue(statement.closed)

    def test_an_uncashed_cheque_is_a_named_reconciling_item(self):
        """The legitimate reason the books and the bank differ. Naming it
        is the difference between a reconciliation and a shrug."""
        received = self.receipt("1000")
        self.disbursement("300", on=datetime.date(2026, 1, 20))
        statement = self.statement("0", "1000")
        self.line(statement, "1000").match(received)

        report = statement.reconciliation()

        self.assertEqual(report["ledger_balance"], Decimal("700"))
        self.assertEqual(report["statement_balance"], Decimal("1000"))
        self.assertEqual(report["unpresented_total"], Decimal("-300"))
        self.assertEqual(report["difference"], Decimal("0"))
        self.assertEqual(len(report["unpresented"]), 1)

    def test_an_unexplained_line_blocks_closing(self):
        statement = self.statement("0", "40")
        self.line(statement, "40")

        with self.assertRaisesMessage(ValidationError, "still unexplained"):
            statement.close()

    def test_a_real_difference_blocks_closing(self):
        """A reconciliation that closes over a difference is not a
        reconciliation."""
        statement = self.statement("0", "500")
        line = self.line(statement, "500")
        line.post_to(self.charges)
        # The posting moved the ledger with it, so force a mismatch by
        # recording money the bank never saw on another account.
        self.receipt("125", on=datetime.date(2026, 1, 9), account=self.other_bank)
        statement.closing_balance = Decimal("600")
        statement.save()

        with self.assertRaises(ValidationError):
            statement.close()

    def test_a_closed_statement_is_frozen(self):
        payment = self.receipt("1000")
        statement = self.statement("0", "1000")
        self.line(statement, "1000").match(payment)
        statement.close()

        with self.assertRaisesMessage(ValidationError, "statement is closed"):
            self.line(statement, "50")

    def test_it_can_be_reopened(self):
        payment = self.receipt("1000")
        statement = self.statement("0", "1000")
        self.line(statement, "1000").match(payment)
        statement.close()

        statement.reopen()

        self.assertFalse(statement.closed)
        self.line(statement, "50")  # must not raise

    def test_it_cannot_be_closed_twice(self):
        payment = self.receipt("1000")
        statement = self.statement("0", "1000")
        self.line(statement, "1000").match(payment)
        statement.close()

        with self.assertRaisesMessage(ValidationError, "already closed"):
            statement.close()


class ReturnedPaymentTests(ReconciliationTestCase):
    """
    A cheque the bank returned unpaid: the payment is voided, and the
    bank's line taking it back is matched as its return, on that month's
    statement or a later one. Nothing could explain that line before:
    matching refused a voided payment, and posting it took the money off
    the books a second time, so the statement never closed.
    """

    def february(self, opening):
        return BankStatement.objects.create(
            bank_account=self.bank, start_date=datetime.date(2026, 2, 1), end_date=datetime.date(2026, 2, 28),
            opening_balance=Decimal(opening), closing_balance=Decimal("0"))

    def test_a_cheque_returned_on_next_months_statement(self):
        cheque = self.receipt("1000")
        january = self.statement(closing="1000")
        self.line(january, "1000").match(cheque)
        january.close()
        cheque.void(memo="Returned unpaid", on_date=datetime.date(2026, 2, 3))
        february = self.february("1000")
        returned = self.line(february, "-1000", on=datetime.date(2026, 2, 3))
        returned.match(cheque)
        self.assertEqual(returned.returned_payment, cheque)
        february.close()
        self.assertEqual(february.reconciliation()["difference"], Decimal("0"))

    def test_a_transfer_recalled_the_other_way_round(self):
        transfer = self.disbursement("500")
        statement = self.statement(closing="0")
        self.line(statement, "-500", on=datetime.date(2026, 1, 6)).match(transfer)
        transfer.void(memo="Recalled", on_date=datetime.date(2026, 1, 9))
        self.line(statement, "500", on=datetime.date(2026, 1, 9)).match(transfer)
        statement.close()

    def test_in_one_month_the_return_is_matched_before_the_cheque(self):
        cheque = self.receipt("1000")
        cheque.void(memo="Returned unpaid", on_date=datetime.date(2026, 1, 8))
        statement = self.statement(closing="0")
        paid_in = self.line(statement, "1000")
        with self.assertRaisesMessage(ValidationError, "match the line that returned it first"):
            paid_in.match(cheque)
        returned = self.line(statement, "-1000", on=datetime.date(2026, 1, 8))
        returned.match(cheque)
        paid_in.match(cheque)
        with self.assertRaisesMessage(ValidationError, "unmatch that line first"):
            returned.unmatch()
        paid_in.unmatch()
        returned.unmatch()
        returned.match(cheque)
        paid_in.match(cheque)
        statement.close()

    def test_a_payment_voided_because_it_never_happened_matches_no_money_in(self):
        mistake = self.receipt("1000")
        mistake.void(memo="Keyed twice")
        statement = self.statement(closing="1000")
        with self.assertRaisesMessage(ValidationError, "A voided payment never reached the bank"):
            self.line(statement, "1000").match(mistake)

    def test_a_return_is_matched_once_and_can_be_unmatched(self):
        cheque = self.receipt("1000")
        cheque.void(memo="Returned unpaid")
        statement = self.statement(closing="-1000")
        first = self.line(statement, "-1000", on=datetime.date(2026, 1, 8))
        first.match(cheque)
        with self.assertRaisesMessage(ValidationError, "already matched"):
            self.line(statement, "-1000", on=datetime.date(2026, 1, 9)).match(cheque)
        first.unmatch()
        first.refresh_from_db()
        self.assertFalse(first.is_resolved())

    def test_matched_through_the_api(self):
        from django.contrib.auth.models import User
        from rest_framework.test import APIClient

        cheque = self.receipt("1000")
        cheque.void(memo="Returned unpaid")
        statement = self.statement(closing="-1000")
        returned = self.line(statement, "-1000", on=datetime.date(2026, 1, 8))
        client = APIClient()
        client.force_authenticate(User.objects.create_superuser("controller"))
        answer = client.post(f"/api/accounting/bank-statements/{statement.pk}/match/",
                             {"line": returned.pk, "payment": cheque.pk}, format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        row = client.get(f"/api/accounting/bank-statement-lines/{returned.pk}/").json()
        self.assertEqual(row["returned_payment_number"], cheque.number)

    def test_a_void_is_dated_the_day_the_bank_returned_it(self):
        cheque = self.receipt("1000")
        with self.assertRaisesMessage(ValidationError, "is not voided on 2026-01-04: it was made on"):
            cheque.void(memo="Returned unpaid", on_date=datetime.date(2026, 1, 4))
        with self.assertRaisesMessage(ValidationError, "that day has not come"):
            cheque.void(memo="Returned unpaid", on_date=timezone.localdate() + datetime.timedelta(days=1))
        cheque.void(memo="Returned unpaid", on_date=datetime.date(2026, 1, 8))
        self.assertEqual(cheque.voided_entry.date, datetime.date(2026, 1, 8))


class VoidedWhileMatchedTests(ReconciliationTestCase):
    """
    O230: a cheque deposited, matched, bounced and voided. Its deposit line
    stays matched to it (the deposit happened); the void's reversal is a
    reconciling item until the bank's return line is matched to it; the
    statement foots throughout.
    """

    february = ReturnedPaymentTests.february

    def test_on_one_statement_the_void_is_named_until_its_return_is_matched(self):
        cheque = self.receipt("1000")
        statement = self.statement(closing="0")
        self.line(statement, "1000").match(cheque)
        cheque.void(memo="Returned unpaid", on_date=datetime.date(2026, 1, 8))
        report = statement.reconciliation()
        # Books 0, the bank's lines 1,000 so far: the return the bank has not shown is -1,000.
        self.assertEqual((report["unreturned"], report["unpresented_total"]), ([cheque], Decimal("-1000")))
        returned = self.line(statement, "-1000", on=datetime.date(2026, 1, 8))
        returned.match(cheque)
        report = statement.reconciliation()
        self.assertEqual((report["unreturned"], report["difference"]), ([], Decimal("0")))
        statement.close()
        self.assertTrue(BankStatementLine.objects.filter(payment=cheque).exists())

    def test_voided_in_january_with_the_bank_return_on_februarys_statement(self):
        # Bounced on 29 January, voided that day; the bank's return line is dated 2 February.
        cheque = self.receipt("1000")
        january = self.statement(closing="1000")
        self.line(january, "1000").match(cheque)
        cheque.void(memo="Returned unpaid", on_date=datetime.date(2026, 1, 29))
        report = january.reconciliation()
        # Ledger 0, unpresented -1,000 (the return), bank 1,000: (0 - -1,000) - 1,000 = 0.
        self.assertEqual((report["ledger_balance"], report["unpresented_total"], report["difference"]),
                         (Decimal("0"), Decimal("-1000"), Decimal("0")))
        january.close()
        february = self.february("1000")
        self.line(february, "-1000", on=datetime.date(2026, 2, 2)).match(cheque)
        self.assertEqual(february.reconciliation()["unpresented_total"], Decimal("0"))
        february.close()
        # January as it stood: still the return unseen at its end.
        self.assertEqual(january.reconciliation()["difference"], Decimal("0"))

    def test_never_presented_and_voided_nets_to_nothing_and_is_not_listed(self):
        mistake = self.receipt("1000")
        mistake.void(memo="Keyed twice", on_date=datetime.date(2026, 1, 6))
        report = self.statement(closing="0").reconciliation()
        self.assertEqual((report["unpresented"], report["unreturned"], report["difference"]), ([], [], Decimal("0")))

    def test_the_reconciliation_names_the_return_to_the_controller(self):
        from django.core.management import call_command
        from django.contrib.auth.models import Group, User
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        cheque = self.receipt("1000")
        statement = self.statement(closing="1000")
        self.line(statement, "1000").match(cheque)
        cheque.void(memo="Returned unpaid", on_date=datetime.date(2026, 1, 29))
        user = User.objects.create_user("controller")
        user.groups.add(Group.objects.get(name="Controller"))
        client = APIClient()
        client.force_authenticate(user)
        data = client.get(f"/api/accounting/bank-statements/{statement.pk}/reconciliation/").json()
        self.assertEqual(data["difference"], "0.00")
        self.assertEqual([(row["number"], row["amount"]) for row in data["unpresented"]],
                         [(f"Return of {cheque.number}", "-1000.00")])


class PastStatementAsItStoodTests(TestCase):
    """
    O52 (StatementProbe). September: +1,000 received on the 2nd (on the
    statement, matched); a cheque of 400 written on the 25th and presented
    on 2 October. September reads 0 -> 1,000; the books at 30 September,
    600. The cheque was unpresented at 30 September whatever happened to
    it after; with it named, the difference is 0.
    """

    def setUp(self):
        from apps.core.models import Company, Currency, Party, PartyRole, PartyRoleAssignment

        inr = Currency.objects.create(code="INR", name="Rupee", is_base=True)
        Company.objects.create(name="Co", base_currency=inr)
        acc = lambda c, t, **more: Account.objects.create(code=c, name=c, account_type=t, **more)  # noqa: E731
        self.bank = acc("1010", AccountType.ASSET, holds_money=True)
        self.ar = acc("1100", AccountType.ASSET)
        self.ap = acc("2000", AccountType.LIABILITY)
        self.party = Party.objects.create(code="P", name="P", default_currency=inr)
        PartyRoleAssignment.objects.create(party=self.party, role=PartyRole.CUSTOMER)
        PartyRoleAssignment.objects.create(party=self.party, role=PartyRole.VENDOR)
        self.inr = inr
        self.receipt = self.pay("receipt", "1000", datetime.date(2026, 9, 2))
        self.cheque = self.pay("disbursement", "400", datetime.date(2026, 9, 25))

    def pay(self, direction, amount, on):
        payment = Payment.objects.create(
            party=self.party, direction=direction, payment_date=on, amount=Decimal(amount), currency=self.inr,
            bank_account=self.bank, counterpart_account=self.ar if direction == "receipt" else self.ap)
        payment.post()
        return payment

    def september(self):
        statement = BankStatement.objects.create(
            bank_account=self.bank, start_date=datetime.date(2026, 9, 1), end_date=datetime.date(2026, 9, 30),
            opening_balance=Decimal("0"), closing_balance=Decimal("1000"))
        BankStatementLine.objects.create(statement=statement, date=datetime.date(2026, 9, 2),
                                         amount=Decimal("1000")).match(self.receipt)
        return statement

    def test_a_cheque_presented_next_month_is_unpresented_at_this_months_end(self):
        september = self.september()
        october = BankStatement.objects.create(
            bank_account=self.bank, start_date=datetime.date(2026, 10, 1), end_date=datetime.date(2026, 10, 31),
            opening_balance=Decimal("1000"), closing_balance=Decimal("600"))
        BankStatementLine.objects.create(statement=october, date=datetime.date(2026, 10, 2),
                                         amount=Decimal("-400")).match(self.cheque)
        report = september.reconciliation()
        self.assertEqual((report["unpresented_total"], report["difference"]), (Decimal("-400"), Decimal("0")),
                         "(unpresented, difference) of September after October presented the cheque")
        self.assertEqual(october.reconciliation()["difference"], Decimal("0"))

    def test_a_cheque_cancelled_next_month_is_unpresented_at_this_months_end(self):
        self.cheque.void(memo="Cancelled, never presented", on_date=datetime.date(2026, 10, 3))
        report = self.september().reconciliation()
        self.assertEqual((report["unpresented_total"], report["difference"]), (Decimal("-400"), Decimal("0")),
                         "(unpresented, difference) of September after the cheque was cancelled on 3 October")

    def test_a_cheque_cancelled_within_the_month_is_not(self):
        self.cheque.void(memo="Cancelled, never presented", on_date=datetime.date(2026, 9, 28))
        statement = self.september()
        report = statement.reconciliation()
        self.assertEqual((report["unpresented_total"], report["difference"]), (Decimal("0"), Decimal("0")))


class AnAccountInAnotherCurrencyTests(ReconciliationTestCase):
    """O24: a bank account kept in a currency other than the base (an EEFC account) moves only that currency."""

    def test_a_payment_in_another_currency_is_refused_in_words(self):
        from apps.core.models import ExchangeRate

        eur = Currency.objects.create(code="EUR", name="Euro")
        ExchangeRate.objects.create(currency=eur, rate=Decimal("1.1"), valid_from=datetime.date(2026, 1, 1))
        eefc = Account.objects.create(code="1020", name="EEFC EUR", account_type=AccountType.ASSET,
                                      holds_money=True, currency=eur)
        with self.assertRaisesMessage(ValidationError, "is kept in EUR; a payment through it is in EUR, not USD"):
            self.receipt("100", account=eefc)
        payment = Payment.objects.create(
            party=self.customer, direction=PaymentDirection.RECEIPT, payment_date=datetime.date(2026, 1, 5),
            amount=Decimal("100"), currency=eur, bank_account=eefc, counterpart_account=self.ar)
        payment.post()
        self.assertEqual(payment.base_amount(), Decimal("110.00"))

    def test_an_entry_keyed_by_hand_or_a_statement_line_posted_to_it_is_refused(self):
        # Review F8: the other doors into an account kept in euros carry base money, and are refused in words.
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        from .models import JournalEntry, JournalLine

        eur = Currency.objects.create(code="EUR", name="Euro")
        eefc = Account.objects.create(code="1020", name="EEFC EUR", account_type=AccountType.ASSET,
                                      holds_money=True, currency=eur)
        entry = JournalEntry.objects.create(date=datetime.date(2026, 1, 5), memo="Keyed by hand")
        JournalLine.objects.create(entry=entry, account=eefc, debit=Decimal("100"))
        JournalLine.objects.create(entry=entry, account=self.charges, credit=Decimal("100"))
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("controller")
        user.groups.add(Group.objects.get(name="Controller"))
        client = APIClient()
        client.force_authenticate(user)
        answer = client.post(f"/api/accounting/journal-entries/{entry.pk}/post_entry/", {}, format="json")
        self.assertEqual(answer.status_code, 400, answer.content)
        self.assertIn("is kept in EUR; an entry keyed by hand carries base money only", answer.content.decode())
        entry.refresh_from_db()
        self.assertFalse(entry.posted)
        statement = BankStatement.objects.create(bank_account=eefc, start_date=datetime.date(2026, 1, 1),
                                                 end_date=datetime.date(2026, 1, 31), opening_balance=Decimal("0"),
                                                 closing_balance=Decimal("-5"))
        line = self.line(statement, "-5")
        with self.assertRaisesMessage(ValidationError, "is kept in EUR; a line posted from its statement"):
            line.post_to(self.charges)


class AReturnBeforeItsLateVoidTests(ReconciliationTestCase):
    """
    Review F7: deposited 5 Jan and matched, returned by the bank 28 Jan (January closes at 0), voided in the
    books on 2 Feb. January: ledger 1,000, bank 0, the return named as a reconciling item of 1,000 until the
    void; February: the void books it and nothing is left.
    """

    def test_named_until_the_void_and_the_statements_foot(self):
        cheque = self.receipt("1000")
        january = self.statement(closing="0")
        self.line(january, "1000").match(cheque)
        cheque.void(memo="Returned unpaid", on_date=datetime.date(2026, 2, 2))
        self.line(january, "-1000", on=datetime.date(2026, 1, 28)).match(cheque)
        report = january.reconciliation()
        self.assertEqual((report["returned_unvoided"], report["unpresented_total"], report["difference"]),
                         ([cheque], Decimal("1000"), Decimal("0")))
        january.close()
        february = BankStatement.objects.create(bank_account=self.bank, start_date=datetime.date(2026, 2, 1),
                                                end_date=datetime.date(2026, 2, 28), opening_balance=Decimal("0"),
                                                closing_balance=Decimal("0"))
        report = february.reconciliation()
        self.assertEqual((report["returned_unvoided"], report["difference"]), ([], Decimal("0")))
