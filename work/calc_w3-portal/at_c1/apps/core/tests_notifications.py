"""
The notification centre (apps/core/notifications.py): notify() a login, a role or several; each person reads,
counts, marks read and unread and puts away only their own. Scenario table: calc_w2-plat/scenarios_345.py.
"""

from django.contrib.auth.models import Group, User
from django.core.exceptions import ValidationError
from django.test import TestCase, TransactionTestCase, tag
from rest_framework.test import APIClient

from .notifications import Notification, notify, withdraw

NOTICES = "/api/core/notifications/"


class NotifyTests(TestCase):
    def setUp(self):
        self.role = Group.objects.create(name="AR Manager")
        self.asha, self.ravi = User.objects.create_user("asha"), User.objects.create_user("ravi")
        self.gone = User.objects.create_user("gone", is_active=False)
        for user in (self.asha, self.ravi, self.gone):
            user.groups.add(self.role)

    # Refusals first.
    def test_what_is_refused(self):
        with self.assertRaises(ValidationError) as refused:
            notify(self.asha, "Look here", "https://elsewhere.example/steal")
        self.assertIn("A place in the application", str(refused.exception))
        with self.assertRaises(ValidationError):
            notify(self.asha, "Look here", "//elsewhere.example/")
        with self.assertRaises(ValidationError):
            notify(self.asha, "   ")
        with self.assertRaises(TypeError):
            notify(42, "Who?")
        self.assertEqual(notify("No such role", "Nobody hears this"), [])
        self.assertFalse(Notification.objects.exists())

    def test_a_role_is_told_person_by_person_and_a_switched_off_login_is_not(self):
        told = notify("AR Manager", "Invoices overdue: 4", "/sales/invoices?overdue=true")
        self.assertEqual(sorted(notice.user.username for notice in told), ["asha", "ravi"])
        notify([self.role, self.asha], "Once each", "")
        self.assertEqual(Notification.objects.filter(user=self.asha).count(), 2)
        self.assertEqual(Notification.objects.filter(user=self.gone).count(), 0)

    def test_an_unread_one_under_a_key_is_brought_up_to_date_and_a_read_one_is_not(self):
        first = notify(self.asha, "Invoices overdue: 4", "/sales/invoices", key="check:overdue")[0]
        again = notify(self.asha, "Invoices overdue: 5", "/sales/invoices", key="check:overdue")[0]
        self.assertEqual((again.pk, Notification.objects.get().text), (first.pk, "Invoices overdue: 5"))
        Notification.objects.update(read_at=first.created_at)
        fresh = notify(self.asha, "Invoices overdue: 6", "/sales/invoices", key="check:overdue")[0]
        self.assertNotEqual(fresh.pk, first.pk)
        self.assertEqual(Notification.objects.count(), 2)
        self.assertEqual(withdraw(self.asha, ["check:overdue"]), 1)
        self.assertEqual(list(Notification.objects.values_list("text", flat=True)), ["Invoices overdue: 5"])


class NotificationApiTests(TestCase):
    def setUp(self):
        self.asha, self.ravi = User.objects.create_user("asha"), User.objects.create_user("ravi")
        self.web = APIClient()
        self.web.force_authenticate(self.asha)
        self.mine = notify(self.asha, "Invoices overdue: 4", "/sales/invoices")[0]
        self.older = notify(self.asha, "Licences to renew: 1", "/settings/licences")[0]
        self.theirs = notify(self.ravi, "Not for Asha", "")[0]

    def unread(self, web=None):
        return (web or self.web).get(f"{NOTICES}unread/").json()["count"]

    def test_what_is_refused(self):
        self.assertEqual(APIClient().get(NOTICES).status_code, 403)
        self.assertEqual(APIClient().get(f"{NOTICES}unread/").status_code, 403)
        for answer in (self.web.post(f"{NOTICES}{self.theirs.pk}/read/"), self.web.delete(f"{NOTICES}{self.theirs.pk}/"),
                       self.web.get(f"{NOTICES}{self.theirs.pk}/")):
            self.assertEqual(answer.status_code, 404, answer.content)
        self.assertEqual(self.web.post(NOTICES, {"text": "made up"}).status_code, 405)
        self.assertEqual(self.web.patch(f"{NOTICES}{self.mine.pk}/", {"text": "changed"}).status_code, 405)
        self.assertIsNone(Notification.objects.get(pk=self.theirs.pk).read_at)

    def test_read_unread_read_all_and_put_away(self):
        listed = self.web.get(NOTICES).json()
        self.assertEqual([row["text"] for row in listed], ["Licences to renew: 1", "Invoices overdue: 4"])
        self.assertEqual(self.unread(), 2)
        read = self.web.post(f"{NOTICES}{self.mine.pk}/read/")
        self.assertEqual((read.status_code, read.json()["read"]), (200, True))
        self.assertEqual(self.unread(), 1)
        self.assertEqual([row["text"] for row in self.web.get(NOTICES, {"unread": "true"}).json()], ["Licences to renew: 1"])
        self.assertEqual(len(self.web.get(NOTICES, {"unread": "false"}).json()), 2)
        again = self.web.delete(f"{NOTICES}{self.mine.pk}/read/")
        self.assertEqual((again.status_code, again.json()["read"]), (200, False))
        self.assertEqual(self.unread(), 2)
        self.assertEqual(self.web.post(f"{NOTICES}read-all/").json(), {"marked": 2})
        self.assertEqual(self.unread(), 0)
        ravi = APIClient()
        ravi.force_authenticate(self.ravi)
        self.assertEqual(self.unread(ravi), 1)
        self.assertEqual(self.web.delete(f"{NOTICES}{self.older.pk}/").status_code, 204)
        self.assertEqual([row["text"] for row in self.web.get(NOTICES).json()], ["Invoices overdue: 4"])


class OneUnreadAKeyTests(TestCase):
    """
    O856, O857: one person has at most one unread notification under a key. calc_w3-portal/part3_scenarios.py.
    """

    def setUp(self):
        self.asha = User.objects.create_user("asha")
        self.web = APIClient()
        self.web.force_authenticate(self.asha)

    # Refusals first.
    def test_the_database_holds_one_unread_a_key(self):
        from django.db import IntegrityError, transaction

        Notification.objects.create(user=self.asha, text="Invoices overdue: 4", key="check:overdue")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Notification.objects.create(user=self.asha, text="Invoices overdue: 5", key="check:overdue")
        # Without a key, or read, as many as are told.
        Notification.objects.create(user=self.asha, text="Once")
        Notification.objects.create(user=self.asha, text="Twice")
        Notification.objects.create(user=self.asha, text="Invoices overdue: 3", key="check:overdue",
                                    read_at=Notification.objects.first().created_at)
        self.assertEqual(Notification.objects.filter(key="check:overdue", read_at__isnull=True).count(), 1)

    def test_an_old_one_is_not_marked_unread_beside_a_newer_unread_one(self):
        older = notify(self.asha, "Invoices overdue: 3", "/sales/invoices", key="check:overdue")[0]
        self.web.post(f"{NOTICES}{older.pk}/read/")
        newer = notify(self.asha, "Invoices overdue: 4", "/sales/invoices", key="check:overdue")[0]
        self.assertNotEqual(newer.pk, older.pk)
        refused = self.web.delete(f"{NOTICES}{older.pk}/read/")
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn('"Invoices overdue: 4" is unread and says what this one said', refused.json()["read_at"][0])
        self.assertIsNotNone(Notification.objects.get(pk=older.pk).read_at)
        self.assertEqual(Notification.objects.filter(key="check:overdue", read_at__isnull=True).get().pk, newer.pk)
        # The newer read, the older may be unread again: it is then the one notify() brings up to date.
        self.web.post(f"{NOTICES}{newer.pk}/read/")
        again = self.web.delete(f"{NOTICES}{older.pk}/read/")
        self.assertEqual((again.status_code, again.json()["read"]), (200, False))
        told = notify(self.asha, "Invoices overdue: 5", "/sales/invoices", key="check:overdue")[0]
        self.assertEqual((told.pk, Notification.objects.get(pk=older.pk).text), (older.pk, "Invoices overdue: 5"))
        self.assertEqual(Notification.objects.filter(key="check:overdue").count(), 2)

    def test_a_notify_that_finds_one_made_since_its_read_brings_that_one_up_to_date(self):
        # The second of two at once: it read nothing unread, and the first's row stands when it inserts.
        from unittest import mock

        made = Notification.objects.create(user=self.asha, text="Invoices overdue: 4", key="check:overdue")
        empty = Notification.objects.none()
        real = Notification.objects.select_for_update

        def first_read_finds_none(**how):
            calls["n"] += 1
            return empty.select_for_update(**how) if calls["n"] == 1 else real(**how)

        calls = {"n": 0}
        with mock.patch.object(Notification.objects, "select_for_update", side_effect=first_read_finds_none):
            told = notify(self.asha, "Invoices overdue: 5", "/sales/invoices", key="check:overdue")
        self.assertEqual([row.pk for row in told], [made.pk])
        self.assertEqual(list(Notification.objects.values_list("text", flat=True)), ["Invoices overdue: 5"])


@tag("migration")
class OlderUnreadPutAwayTests(TransactionTestCase):
    """O856: migration 0063 keeps each person's newest unread notification under a key before the rule holds."""

    before = [("core", "0062_whatsapp")]
    after = [("core", "0063_one_unread_notification_a_key")]

    def test_the_newest_unread_under_each_key_is_kept(self):
        import datetime

        from django.db import connection
        from django.db.migrations.executor import MigrationExecutor
        from django.utils import timezone

        executor = MigrationExecutor(connection)
        executor.migrate(self.before)
        apps = executor.loader.project_state(self.before).apps
        user, notice = apps.get_model("auth", "User"), apps.get_model("core", "Notification")
        asha, ravi = user.objects.create(username="asha"), user.objects.create(username="ravi")
        day = timezone.make_aware(datetime.datetime(2026, 4, 1, 6, 0))
        for n in (1, 2, 3):
            notice.objects.create(user=asha, text=f"Invoices overdue: {n}", key="check:overdue",
                                  created_at=day + datetime.timedelta(days=n - 1))
        notice.objects.create(user=asha, text="Read: 0", key="check:overdue", created_at=day, read_at=day)
        notice.objects.create(user=ravi, text="Invoices overdue: 9", key="check:overdue", created_at=day)
        notice.objects.create(user=asha, text="No key", created_at=day)
        notice.objects.create(user=asha, text="No key", created_at=day)

        executor = MigrationExecutor(connection)
        executor.migrate(self.after)
        notice = executor.loader.project_state(self.after).apps.get_model("core", "Notification")
        self.assertEqual(sorted(notice.objects.values_list("user__username", "text")),
                         [("asha", "Invoices overdue: 3"), ("asha", "No key"), ("asha", "No key"),
                          ("asha", "Read: 0"), ("ravi", "Invoices overdue: 9")])
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())


class PrunedTests(TestCase):
    """O858: read notifications are kept 90 days after they were read; unread ones however old."""

    def test_read_more_than_ninety_days_ago_removed(self):
        import datetime
        from io import StringIO

        from django.core.management import call_command
        from django.utils import timezone

        from .notifications import KEPT_READ_DAYS, prune

        asha = User.objects.create_user("asha")
        today = datetime.date(2026, 6, 30)

        def moment(day, hour=9):
            return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour)))

        old = notify(asha, "Read on 31 Mar")[0]
        kept = notify(asha, "Read on 1 Apr")[0]
        unread = notify(asha, "Unread since 1 Jan")[0]
        Notification.objects.filter(pk=old.pk).update(read_at=moment(datetime.date(2026, 3, 31), 23))
        Notification.objects.filter(pk=kept.pk).update(read_at=moment(datetime.date(2026, 4, 1), 0))
        Notification.objects.filter(pk=unread.pk).update(created_at=moment(datetime.date(2026, 1, 1)))
        self.assertEqual(KEPT_READ_DAYS, 90)
        self.assertEqual(prune(today), 1)
        self.assertEqual(sorted(Notification.objects.values_list("text", flat=True)),
                         ["Read on 1 Apr", "Unread since 1 Jan"])
        out = StringIO()
        call_command("prune_notifications", stdout=out)  # today, far past June: the one read on 1 Apr goes too
        self.assertEqual(list(Notification.objects.values_list("text", flat=True)), ["Unread since 1 Jan"])
        self.assertIn("1 notification(s) read more than 90 days ago removed.", out.getvalue())
