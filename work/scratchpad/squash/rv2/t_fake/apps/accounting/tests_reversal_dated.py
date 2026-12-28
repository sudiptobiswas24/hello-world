"""
A journal reversed by hand is dated as a correction (O657).

The journal's Reverse names no day, and create_reversal() took today: an accrual dated 28 December, reversed on
the 8th, stood twenty days before what it took back, cash at -100.00 between. correction_date dates it today,
or on the entry's own day while that is still to come. Worked in calc_g81/calc_g81.py.
"""

import datetime
from decimal import Decimal

from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounting.models import Account, AccountType, JournalEntry, JournalLine


class AHandReversalIsDatedAsACorrectionTests(TestCase):
    def setUp(self):
        self.cash = Account.objects.create(code="1000", name="Cash", account_type=AccountType.ASSET, holds_money=True)
        self.sales = Account.objects.create(code="4000", name="Sales", account_type=AccountType.INCOME)
        self.today = timezone.localdate()

    def entry(self, day):
        entry = JournalEntry.objects.create(date=day, memo="Accrual")
        JournalLine.objects.create(entry=entry, account=self.cash, debit=Decimal("100"))
        JournalLine.objects.create(entry=entry, account=self.sales, credit=Decimal("100"))
        entry.post()
        return entry

    def cash_at(self, day):
        return sum((line.debit - line.credit for line in JournalLine.objects.filter(
            account=self.cash, entry__posted=True, entry__date__lte=day)), Decimal("0"))

    def test_an_entry_still_to_come_is_reversed_on_its_own_day(self):
        entry = self.entry(self.today + datetime.timedelta(days=20))
        reversal = entry.reverse_by_hand()
        self.assertEqual(reversal.date, entry.date)
        self.assertTrue(reversal.posted)
        self.assertEqual(self.cash_at(self.today), Decimal("0"))
        self.assertEqual(self.cash_at(entry.date), Decimal("0"))

    def test_an_entry_of_a_day_gone_is_reversed_today(self):
        entry = self.entry(self.today - datetime.timedelta(days=5))
        self.assertEqual(entry.reverse_by_hand().date, self.today)

    def test_over_the_api_as_the_controller(self):
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("controller")
        user.groups.add(Group.objects.get(name="Controller"))
        client = APIClient()
        client.force_authenticate(user)
        entry = self.entry(self.today + datetime.timedelta(days=20))
        response = client.post(f"/api/accounting/journal-entries/{entry.pk}/reverse/", {}, format="json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(JournalEntry.objects.get(reverses=entry).date, entry.date)
        self.assertEqual(self.cash_at(self.today), Decimal("0"))
