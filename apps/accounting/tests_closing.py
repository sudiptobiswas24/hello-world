"""
A period's close asks the books (accounting/closing.py): a reconciled bank reconciled through it, and the year end's
foreign balances restated. TDS deposited is purchasing's (purchasing/tests_tds_close.py).
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase

from .models import Account, AccountingPeriod, AccountType, BankStatement, JournalEntry, JournalLine
from .restatement import Restatement
from .tests_restatement import YEAR_END, RestatementTestCase  # noqa: F401 (its fixtures)

D = datetime.date


class ABankReconciledThroughThePeriodTests(TestCase):
    def setUp(self):
        self.bank = Account.objects.create(code="1010", name="HDFC", account_type=AccountType.ASSET,
                                           holds_money=True, reconciled_from=D(2026, 4, 1))
        self.cash = Account.objects.create(code="1000", name="Cash", account_type=AccountType.ASSET,
                                           holds_money=True)
        self.sales = Account.objects.create(code="4000", name="Sales", account_type=AccountType.INCOME)
        self.april = AccountingPeriod.objects.create(name="Apr 2026", start_date=D(2026, 4, 1),
                                                     end_date=D(2026, 4, 30))

    def moved(self, account, day=D(2026, 4, 10)):
        entry = JournalEntry.objects.create(date=day, memo="Cash sale")
        JournalLine.objects.create(entry=entry, account=account, debit=Decimal("500"))
        JournalLine.objects.create(entry=entry, account=self.sales, credit=Decimal("500"))
        entry.post()

    def statement(self, start, end, closed):
        return BankStatement.objects.create(bank_account=self.bank, start_date=start, end_date=end,
                                            opening_balance=0, closing_balance=0, closed=closed)

    def test_no_statement_refuses_the_close(self):
        self.moved(self.bank)
        with self.assertRaisesMessage(ValidationError, "1010 - HDFC is not reconciled from 01 Apr 2026"):
            self.april.close()

    def test_an_open_statement_refuses_it(self):
        self.moved(self.bank)
        self.statement(D(2026, 4, 1), D(2026, 4, 30), closed=False)
        with self.assertRaisesMessage(ValidationError, "statement 01 Apr to 30 Apr 2026 is not closed"):
            self.april.close()

    def test_a_gap_between_statements_refuses_it(self):
        self.moved(self.bank)
        self.statement(D(2026, 4, 1), D(2026, 4, 15), closed=True)
        self.statement(D(2026, 4, 20), D(2026, 4, 30), closed=True)
        with self.assertRaisesMessage(ValidationError, "is not reconciled from 16 Apr 2026"):
            self.april.close()

    def test_closed_statements_covering_it_let_it_close(self):
        self.moved(self.bank)
        self.statement(D(2026, 4, 1), D(2026, 4, 15), closed=True)
        self.statement(D(2026, 4, 16), D(2026, 5, 15), closed=True)
        self.april.close()

    def test_cash_and_a_bank_that_did_not_move_are_not_asked(self):
        self.moved(self.cash)
        self.april.close()

    def test_over_the_api_as_the_controller(self):
        from django.contrib.auth.models import Group, User
        from django.core.management import call_command
        from rest_framework.test import APIClient

        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("controller")
        user.groups.add(Group.objects.get(name="Controller"))
        client = APIClient()
        client.force_authenticate(user)
        self.moved(self.bank)
        refused = client.post(f"/api/accounting/periods/{self.april.pk}/close/", {}, format="json")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("1010 - HDFC is not reconciled from 01 Apr 2026", refused.content.decode())
        self.statement(D(2026, 4, 1), D(2026, 4, 30), closed=True)
        self.assertEqual(client.post(f"/api/accounting/periods/{self.april.pk}/close/", {}, format="json")
                         .status_code, 200)

    def test_a_bank_reconciled_from_later_is_asked_from_that_day(self):
        Account.objects.filter(pk=self.bank.pk).update(reconciled_from=D(2026, 4, 20))
        self.moved(self.bank, D(2026, 4, 25))
        self.statement(D(2026, 4, 20), D(2026, 4, 30), closed=True)
        self.april.close()


class TheYearEndRestatedTests(RestatementTestCase):
    def setUp(self):
        super().setUp()
        from apps.core.models import Company

        Company.objects.update(fiscal_year_start_month=4)  # April to March: 31 March is the year end

    def test_an_open_dollar_invoice_needs_the_restatement(self):
        self.invoice()
        march = self.march()
        with self.assertRaisesMessage(ValidationError, "1 foreign-currency item(s) are open at the year end, "
                                                       "31 Mar 2026"):
            march.close()
        restated = Restatement.make(YEAR_END)
        march.close()
        march.reopen()
        restated.void(on_date=YEAR_END)
        with self.assertRaisesMessage(ValidationError, "no restatement stands at that day"):
            march.close()

    def test_a_month_inside_the_year_is_not_asked(self):
        self.invoice()
        AccountingPeriod.objects.create(name="Feb", start_date=D(2026, 2, 1), end_date=D(2026, 2, 28)).close()

    def test_nothing_open_nothing_asked(self):
        self.march().close()
