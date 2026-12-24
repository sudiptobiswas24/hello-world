"""
An accrual takes itself back on the first day of the next period, and voiding it voids its reversal
(apps/accounting/accruals.py). Figures in calc_w1-acct/accruals.py: March's electricity accrued at 45,000.00,
April's bill 47,500.00, so April reads 2,500.00.
"""

import datetime
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from apps.accounting.accruals import next_period_start, post_due_reversals
from apps.accounting.models import Account, AccountingPeriod, AccountType, JournalEntry, JournalLine

MAR31 = datetime.date(2026, 3, 31)
APR1 = datetime.date(2026, 4, 1)
APR10 = datetime.date(2026, 4, 10)
APR15 = datetime.date(2026, 4, 15)


def on(day):
    return mock.patch("django.utils.timezone.localdate", return_value=day)


class AccrualTests(TestCase):
    def setUp(self):
        self.expense = Account.objects.create(code="5300", name="Power", account_type=AccountType.EXPENSE)
        self.accrued = Account.objects.create(code="2300", name="Accrued expenses",
                                              account_type=AccountType.LIABILITY)
        self.bank = Account.objects.create(code="1100", name="Bank", account_type=AccountType.ASSET,
                                           holds_money=True)

    def entry(self, day, debit, credit, amount, auto_reverse=False, post=True):
        entry = JournalEntry.objects.create(date=day, memo="March power", auto_reverse=auto_reverse)
        JournalLine.objects.create(entry=entry, account=debit, debit=amount)
        JournalLine.objects.create(entry=entry, account=credit, credit=amount)
        if post:
            entry.post()
        return entry

    def accrue(self):
        return self.entry(MAR31, self.expense, self.accrued, Decimal("45000.00"), auto_reverse=True)

    def balance(self, account, start, end):
        return sum((line.debit - line.credit for line in JournalLine.objects.filter(
            account=account, entry__posted=True, entry__date__gte=start, entry__date__lte=end)), Decimal("0"))

    def test_it_reverses_on_the_first_of_the_next_month_when_its_day_comes(self):
        with on(MAR31):
            accrual = self.accrue()
            self.assertEqual(accrual.reverses_on, APR1)
            self.assertEqual(post_due_reversals(), ([], []))  # its day has not come: nothing posted ahead
        with on(APR1):
            made, refused = post_due_reversals()
        self.assertEqual(refused, [])
        self.assertEqual(len(made), 1)
        reversal = made[0]
        self.assertEqual((reversal.date, reversal.accrual_id, reversal.posted), (APR1, accrual.pk, True))
        with on(APR10):
            self.entry(APR10, self.expense, self.bank, Decimal("47500.00"))
            self.assertEqual(post_due_reversals(), ([], []))  # once only
        self.assertEqual(self.balance(self.expense, MAR31, MAR31), Decimal("45000.00"))
        self.assertEqual(self.balance(self.expense, APR1, APR10), Decimal("2500.00"))
        self.assertEqual(self.balance(self.accrued, MAR31, APR10), Decimal("0"))

    def test_the_morning_run_takes_it_back(self):
        with on(MAR31):
            accrual = self.accrue()
        out = StringIO()
        with on(APR1):
            call_command("generate_recurring", stdout=out)
        self.assertIn("1 accrual(s) taken back.", out.getvalue())
        self.assertTrue(JournalEntry.objects.filter(accrual=accrual, date=APR1, posted=True).exists())

    def test_posted_after_its_day_it_reverses_as_it_posts(self):
        with on(APR10):
            accrual = self.accrue()
        self.assertEqual(accrual.automatic_reversal.date, APR1)

    def test_the_next_period_is_the_drawn_one(self):
        AccountingPeriod.objects.create(name="Q4", start_date=datetime.date(2026, 1, 1), end_date=MAR31)
        self.assertEqual(next_period_start(datetime.date(2026, 2, 28)), APR1)
        self.assertEqual(next_period_start(datetime.date(2026, 5, 31)), datetime.date(2026, 6, 1))
        self.assertEqual(next_period_start(datetime.date(2026, 12, 15)), datetime.date(2027, 1, 1))

    def test_the_day_is_kept_as_posted(self):
        with on(MAR31):
            accrual = self.accrue()
        AccountingPeriod.objects.create(name="Mar-Apr", start_date=datetime.date(2026, 3, 1),
                                        end_date=datetime.date(2026, 4, 30))
        accrual.refresh_from_db()
        self.assertEqual(accrual.reverses_on, APR1)

    def test_voided_on_its_day_both_periods_come_back_to_nothing(self):
        with on(MAR31):
            accrual = self.accrue()
        with on(APR10):
            post_due_reversals()
            self.entry(APR10, self.expense, self.bank, Decimal("47500.00"))
            accrual.reverse_by_hand(on_date=MAR31)
        self.assertEqual(self.balance(self.expense, MAR31, MAR31), Decimal("0"))
        self.assertEqual(self.balance(self.expense, APR1, APR10), Decimal("47500.00"))
        self.assertEqual(self.balance(self.accrued, MAR31, APR10), Decimal("0"))
        automatic = accrual.automatic_reversal
        self.assertEqual(JournalEntry.objects.get(reverses=automatic).date, APR1)
        self.assertEqual(JournalEntry.objects.get(reverses=accrual).date, MAR31)

    def test_voided_later_the_void_nets_to_nothing_on_its_day(self):
        with on(MAR31):
            accrual = self.accrue()
        with on(APR15):
            post_due_reversals()
            accrual.reverse_by_hand()
        self.assertEqual(self.balance(self.expense, MAR31, MAR31), Decimal("45000.00"))
        self.assertEqual(self.balance(self.expense, MAR31, APR15), Decimal("0"))
        self.assertEqual(JournalEntry.objects.filter(date=APR15).count(), 2)

    def test_voided_before_its_day_it_never_reverses(self):
        with on(MAR31):
            accrual = self.accrue()
            accrual.reverse_by_hand()
        with on(APR1):
            self.assertEqual(post_due_reversals(), ([], []))
        self.assertFalse(JournalEntry.objects.filter(accrual=accrual).exists())
        self.assertEqual(self.balance(self.expense, MAR31, APR1), Decimal("0"))

    def test_its_reversal_alone_is_refused(self):
        with on(APR1):
            accrual = self.accrue()
            with self.assertRaisesMessage(ValidationError, f"Void JE-{accrual.pk}, which takes back both"):
                accrual.automatic_reversal.reverse_by_hand()

    def test_voided_twice_is_refused(self):
        with on(APR1):
            accrual = self.accrue()
            accrual.reverse_by_hand()
            with self.assertRaisesMessage(ValidationError, "has already been reversed"):
                JournalEntry.objects.get(pk=accrual.pk).reverse_by_hand()

    def test_a_void_before_the_accrual_is_refused(self):
        with on(APR1):
            accrual = self.accrue()
            with self.assertRaisesMessage(ValidationError, "is not voided on 2026-03-30"):
                accrual.reverse_by_hand(on_date=datetime.date(2026, 3, 30))

    def test_the_period_it_reverses_in_does_not_close_before_it_does(self):
        april = AccountingPeriod.objects.create(name="Apr", start_date=APR1, end_date=datetime.date(2026, 4, 30))
        with on(MAR31):
            accrual = self.accrue()
        with self.assertRaisesMessage(ValidationError, f"JE-{accrual.pk} on 2026-04-01"):
            april.close()
        with on(APR1):
            post_due_reversals()
        april.close()

    def test_a_closed_day_is_refused_and_the_rest_go_on(self):
        with on(MAR31):
            first = self.accrue()
            second = self.entry(datetime.date(2026, 4, 30), self.expense, self.accrued, Decimal("1.00"),
                                auto_reverse=True, post=False)
        AccountingPeriod.objects.create(name="Apr", start_date=APR1, end_date=datetime.date(2026, 4, 30))
        AccountingPeriod.objects.create(name="May", start_date=datetime.date(2026, 5, 1),
                                        end_date=datetime.date(2026, 5, 31))
        with on(datetime.date(2026, 4, 30)):
            second.post()
        with on(datetime.date(2026, 5, 2)):
            AccountingPeriod.objects.filter(name="May").update(closed=True)
            made, refused = post_due_reversals()
        self.assertEqual([entry.accrual_id for entry in made], [first.pk])
        self.assertEqual(refused[0][0], f"JE-{second.pk}")
        self.assertIn("May is closed", refused[0][1])

    def test_over_the_api_as_the_controller(self):
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("controller")
        user.groups.add(Group.objects.get(name="Controller"))
        client = APIClient()
        client.force_authenticate(user)
        with on(MAR31):
            made = client.post("/api/accounting/journal-entries/", {
                "date": "2026-03-31", "memo": "March power", "auto_reverse": True}, format="json")
            self.assertEqual(made.status_code, 201, made.content)
            entry = JournalEntry.objects.get(pk=made.json()["id"])
            JournalLine.objects.create(entry=entry, account=self.expense, debit=Decimal("45000.00"))
            JournalLine.objects.create(entry=entry, account=self.accrued, credit=Decimal("45000.00"))
            posted = client.post(f"/api/accounting/journal-entries/{entry.pk}/post_entry/", {}, format="json")
            self.assertEqual(posted.status_code, 200, posted.content)
            self.assertEqual(posted.json()["reverses_on"], "2026-04-01")
        with on(APR10):
            post_due_reversals()
            automatic = JournalEntry.objects.get(accrual=entry)
            alone = client.post(f"/api/accounting/journal-entries/{automatic.pk}/reverse/", {}, format="json")
            self.assertEqual(alone.status_code, 400)
            voided = client.post(f"/api/accounting/journal-entries/{entry.pk}/reverse/", {"date": "2026-03-31"},
                                 format="json")
            self.assertEqual(voided.status_code, 200, voided.content)
            self.assertEqual(voided.json()["date"], "2026-03-31")
        self.assertEqual(self.balance(self.expense, MAR31, APR10), Decimal("0"))
        self.assertEqual(self.balance(self.expense, MAR31, MAR31), Decimal("0"))

    def test_a_sales_rep_may_not_post_one(self):
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("rep")
        user.groups.add(Group.objects.get(name="Sales Rep"))
        client = APIClient()
        client.force_authenticate(user)
        with on(MAR31):
            entry = self.entry(MAR31, self.expense, self.accrued, Decimal("1.00"), auto_reverse=True, post=False)
            response = client.post(f"/api/accounting/journal-entries/{entry.pk}/post_entry/", {}, format="json")
        self.assertEqual(response.status_code, 403)
