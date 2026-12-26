"""
O856: two notify() calls at once for one person and key, on PostgreSQL. Each read "nothing unread" and each made one,
and the older kept a stale count beside the newer for good. Held at the barrier on the insert, both read nothing;
the database's one-unread-a-key rule refuses the second insert once the first commits, and the second brings the
first's up to date instead. Without the rule, two rows.
"""
import unittest

from django.contrib.auth.models import User
from django.db import connection
from django.test import tag

from apps.core.notifications import Notification, notify
from apps.e2e.tests_races import RaceCase, race


@tag("race")
@unittest.skipUnless(connection.vendor == "postgresql", "races need PostgreSQL")
class TwoNotifyAtOnceTests(RaceCase):
    def test_two_calls_for_one_key_leave_one_unread(self):
        asha = User.objects.create_user("asha")
        outcomes = race(Notification,
                        lambda: notify(asha, "Invoices overdue: 4", "/sales/invoices", key="check:overdue"),
                        lambda: notify(asha, "Invoices overdue: 5", "/sales/invoices", key="check:overdue"))
        self.assertEqual(outcomes, ["done", "done"])
        rows = list(Notification.objects.filter(user=asha, key="check:overdue").values_list("text", "read_at"))
        self.assertEqual(len(rows), 1, rows)
        self.assertIn(rows[0][0], ("Invoices overdue: 4", "Invoices overdue: 5"))
        self.assertIsNone(rows[0][1])
