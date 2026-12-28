"""
Prepaid expenses and deferred income released monthly, with void (apps/accounting/prepaid.py).
Figures in calc_w1-acct/prepaid.py: a fire policy of 1,00,000.00 over 12 months from April 2026, an AMC billed at
50,000.00 over 7 months from January 2026.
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

from apps.accounting.models import Account, AccountingPeriod, AccountType, JournalEntry, JournalLine
from apps.accounting.prepaid import PrepaidKind, PrepaidSchedule, PrepaidStatus, release_due

POLICY = ["8333.33", "8333.34", "8333.33", "8333.33", "8333.34", "8333.33",
          "8333.33", "8333.34", "8333.33", "8333.33", "8333.34", "8333.33"]


def on(day):
    return mock.patch("django.utils.timezone.localdate", return_value=day)


class PrepaidTests(TestCase):
    def setUp(self):
        self.prepaid = Account.objects.create(code="1450", name="Prepaid insurance", account_type=AccountType.ASSET)
        self.insurance = Account.objects.create(code="5450", name="Insurance", account_type=AccountType.EXPENSE)
        self.deferred = Account.objects.create(code="2450", name="Deferred income",
                                               account_type=AccountType.LIABILITY)
        self.service = Account.objects.create(code="4450", name="AMC income", account_type=AccountType.INCOME)
        self.bank = Account.objects.create(code="1100", name="Bank", account_type=AccountType.ASSET,
                                           holds_money=True)

    def policy(self, **terms):
        return PrepaidSchedule.objects.create(**{
            "code": "FIRE-26", "description": "Fire policy 2026-27", "held_in": self.prepaid,
            "release_account": self.insurance, "amount": Decimal("100000.00"),
            "first_month": datetime.date(2026, 4, 1), "months": 12, **terms})

    def balance(self, account, end, start=datetime.date(2000, 1, 1)):
        return sum((line.debit - line.credit for line in JournalLine.objects.filter(
            account=account, entry__posted=True, entry__date__gte=start, entry__date__lte=end)), Decimal("0"))

    def test_the_plan_adds_to_the_amount_and_each_month_is_released_on_its_end(self):
        schedule = self.policy()
        with on(datetime.date(2026, 4, 15)):
            self.assertEqual(schedule.start(), [])
        self.assertEqual([str(release.amount) for release in schedule.releases.all()], POLICY)
        self.assertEqual(sum(release.amount for release in schedule.releases.all()), Decimal("100000.00"))
        self.assertEqual(schedule.releases.last().month_end, datetime.date(2027, 3, 31))
        with on(datetime.date(2026, 6, 30)):
            posted, refused = release_due()
        self.assertEqual((len(posted), refused), (3, []))
        self.assertEqual(self.balance(self.insurance, datetime.date(2026, 6, 30)), Decimal("25000.00"))
        self.assertEqual(self.balance(self.insurance, datetime.date(2026, 4, 30)), Decimal("8333.33"))
        schedule.refresh_from_db()
        self.assertEqual(schedule.released(), Decimal("25000.00"))
        with on(datetime.date(2026, 6, 30)):
            self.assertEqual(release_due(), ([], []))  # once only

    def test_deferred_income_is_release_account_income(self):
        amc = PrepaidSchedule.objects.create(
            code="AMC-26", description="Loom AMC billed", kind=PrepaidKind.DEFERRED, held_in=self.deferred,
            release_account=self.service, amount=Decimal("50000.00"), first_month=datetime.date(2026, 1, 10), months=7)
        with on(datetime.date(2026, 3, 31)):
            self.assertEqual(len(amc.start()), 3)  # the months already past, as it starts
        self.assertEqual(self.balance(self.service, datetime.date(2026, 3, 31)), Decimal("-21428.57"))
        self.assertEqual(self.balance(self.deferred, datetime.date(2026, 3, 31)), Decimal("21428.57"))

    def test_the_morning_run_releases(self):
        schedule = self.policy()
        with on(datetime.date(2026, 4, 1)):
            schedule.start()
        out = StringIO()
        with on(datetime.date(2026, 4, 30)):
            call_command("generate_recurring", stdout=out)
        self.assertIn("1 prepaid or deferred release(s) posted.", out.getvalue())

    def test_void_on_the_first_release_day_brings_every_month_back(self):
        schedule = self.policy()
        with on(datetime.date(2026, 7, 5)):
            schedule.start()
            reversals = schedule.void(on_date=datetime.date(2026, 4, 30), memo="Policy placed in error")
        self.assertEqual([entry.date for entry in reversals],
                         [datetime.date(2026, 4, 30), datetime.date(2026, 5, 31), datetime.date(2026, 6, 30)])
        for end in (datetime.date(2026, 4, 30), datetime.date(2026, 5, 31), datetime.date(2026, 7, 5)):
            self.assertEqual(self.balance(self.insurance, end), Decimal("0"))
        schedule.refresh_from_db()
        self.assertEqual((schedule.status, schedule.released()), (PrepaidStatus.VOIDED, Decimal("0")))
        with on(datetime.date(2026, 9, 30)):
            self.assertEqual(release_due(), ([], []))  # nothing more is made
        with self.assertRaisesMessage(ValidationError, "only a running schedule is voided"):
            schedule.void()

    def test_void_today_leaves_the_months_gone_and_nets_today(self):
        schedule = self.policy()
        with on(datetime.date(2026, 7, 5)):
            schedule.start()
            schedule.void()
        self.assertEqual(self.balance(self.insurance, datetime.date(2026, 6, 30)), Decimal("25000.00"))
        self.assertEqual(self.balance(self.insurance, datetime.date(2026, 7, 5)), Decimal("0"))

    def test_a_release_is_not_reversed_from_the_journal(self):
        schedule = self.policy()
        with on(datetime.date(2026, 4, 30)):
            schedule.start()
            entry = schedule.releases.first().entry
            with self.assertRaisesMessage(ValidationError, "correct it there"):
                entry.reverse_by_hand()

    def test_terms_are_fixed_once_started_and_it_is_not_deleted(self):
        schedule = self.policy()
        with on(datetime.date(2026, 4, 30)):
            schedule.start()
        schedule.amount = Decimal("90000.00")
        with self.assertRaisesMessage(ValidationError, "its amount are fixed"):
            schedule.save()
        schedule.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "Void it instead"):
            schedule.delete()
        with self.assertRaisesMessage(ValidationError, "already running"):
            schedule.start()

    def test_wrong_accounts_are_refused(self):
        with self.assertRaisesMessage(ValidationError, "not a bank or cash"):
            self.policy(held_in=self.bank)
        with self.assertRaisesMessage(ValidationError, "is not an expense"):
            self.policy(release_account=self.service)
        with self.assertRaisesMessage(ValidationError, "is not where a deferred income waits"):
            self.policy(kind=PrepaidKind.DEFERRED)

    def test_the_month_does_not_close_with_its_release_owed(self):
        april = AccountingPeriod.objects.create(name="Apr", start_date=datetime.date(2026, 4, 1),
                                                end_date=datetime.date(2026, 4, 30))
        schedule = self.policy()
        with on(datetime.date(2026, 4, 1)):
            schedule.start()
        with self.assertRaisesMessage(ValidationError, "FIRE-26 for Apr 2026"):
            april.close()
        with on(datetime.date(2026, 4, 30)):
            release_due()
        april.close()

    def test_over_the_api_as_the_controller(self):
        call_command("setup_roles", verbosity=0)
        user = User.objects.create_user("controller")
        user.groups.add(Group.objects.get(name="Controller"))
        client = APIClient()
        client.force_authenticate(user)
        made = client.post("/api/accounting/prepaid-schedules/", {
            "code": "FIRE-26", "description": "Fire policy", "held_in": self.prepaid.pk,
            "release_account": self.insurance.pk, "amount": "100000.00", "first_month": "2026-04-01", "months": 12,
        }, format="json")
        self.assertEqual(made.status_code, 201, made.content)
        pk = made.json()["id"]
        with on(datetime.date(2026, 5, 31)):
            started = client.post(f"/api/accounting/prepaid-schedules/{pk}/start/", {}, format="json")
        self.assertEqual(started.status_code, 200, started.content)
        body = started.json()
        self.assertEqual(body["released"], "16666.67")
        self.assertEqual([row["amount"] for row in body["releases"]], POLICY)
        self.assertEqual(body["releases"][0]["entry"], JournalEntry.objects.order_by("date").first().pk)
        with on(datetime.date(2026, 5, 31)):
            voided = client.post(f"/api/accounting/prepaid-schedules/{pk}/void/",
                                 {"date": "2026-04-30", "memo": "Wrong policy"}, format="json")
        self.assertEqual(voided.status_code, 200, voided.content)
        self.assertEqual((voided.json()["status"], voided.json()["released"]), ("voided", "0.00"))
        self.assertEqual(self.balance(self.insurance, datetime.date(2026, 5, 31)), Decimal("0"))

    def test_a_bookkeeper_draws_one_but_does_not_start_it_and_a_rep_reads_none(self):
        call_command("setup_roles", verbosity=0)
        keeper = User.objects.create_user("keeper")
        keeper.groups.add(Group.objects.get(name="Bookkeeper"))
        client = APIClient()
        client.force_authenticate(keeper)
        schedule = self.policy()
        self.assertEqual(client.get("/api/accounting/prepaid-schedules/").status_code, 200)
        self.assertEqual(client.post(f"/api/accounting/prepaid-schedules/{schedule.pk}/start/", {},
                                     format="json").status_code, 403)
        rep = User.objects.create_user("rep")
        rep.groups.add(Group.objects.get(name="Sales Rep"))
        client.force_authenticate(rep)
        self.assertEqual(client.get("/api/accounting/prepaid-schedules/").status_code, 403)
