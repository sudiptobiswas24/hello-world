"""
The server under load (g111, the panel's item 9): a write that waits too long behind a long posting is turned
away in words instead of holding a worker, and the load test that measures it says what it measured.
"""

import threading
import unittest
from io import StringIO
from unittest import mock

from django.core.management import CommandError, call_command
from django.db import OperationalError, connection, transaction
from django.test import RequestFactory, SimpleTestCase, TestCase, TransactionTestCase

from apps.core.errors import BUSY, ErrorCapture, ServerError, lock_wait_ran_out
from apps.core.management.commands import load_test
from apps.core.management.commands.load_test import percentile, seconds_of, summary, verdict
# The module, not the class: a TestCase named here would be collected and run again in this module.
from apps.manufacturing import tests_station as station_fixture


def ran_out(cause=None):
    """An OperationalError as Django raises it from psycopg's: by default, a lock wait that ran out (55P03)."""
    from psycopg import errors

    error = OperationalError("canceling statement due to lock timeout")
    error.__cause__ = (cause or errors.LockNotAvailable)("canceling statement due to lock timeout")
    return error


class TurnedAwayInWordsTests(TestCase):
    def setUp(self):
        self.capture = ErrorCapture(lambda request: None)
        self.factory = RequestFactory()

    def test_a_lock_wait_that_ran_out_is_told_busy_over_the_api(self):
        with self.assertLogs("apps.core.errors", "WARNING") as said:
            response = self.capture.process_exception(self.factory.post("/api/sales/invoices/"), ran_out())
        self.assertIn("POST /api/sales/invoices/", said.output[0])
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response["Retry-After"], "60")
        self.assertIn(b"Nothing you sent was saved", response.content)
        self.assertEqual(response["Content-Type"], "application/json")
        self.assertFalse(ServerError.objects.exists())  # nothing went wrong: asked again, it does what it asked

    def test_and_as_a_page_anywhere_else(self):
        with self.assertLogs("apps.core.errors", "WARNING"):
            response = self.capture.process_exception(self.factory.get("/admin/sales/invoice/"), ran_out())
        self.assertEqual(response.status_code, 503)
        self.assertIn(b"The books are busy", response.content)
        self.assertEqual(response["Content-Type"], "text/html")

    def test_any_other_database_failure_is_still_a_fault_recorded(self):
        from psycopg import errors

        for error in (ran_out(errors.DeadlockDetected), OperationalError("server closed the connection")):
            with self.subTest(error=error), self.settings(DEBUG=False), self.assertLogs("django.request", "ERROR"):
                response = self.capture.process_exception(self.factory.post("/api/sales/invoices/"), error)
                self.assertEqual(response.status_code, 500)
        self.assertEqual(ServerError.objects.count(), 2)

    def test_only_a_lock_wait_reads_as_one(self):
        from psycopg import errors

        self.assertTrue(lock_wait_ran_out(ran_out()))
        self.assertFalse(lock_wait_ran_out(ran_out(errors.QueryCanceled)))  # a statement_timeout, not a lock
        plain = ValueError("x")
        plain.__cause__ = errors.LockNotAvailable("x")
        self.assertFalse(lock_wait_ran_out(plain))


@unittest.skipUnless(connection.vendor == "postgresql", "row locks need PostgreSQL")
class BehindTheHeldRowTests(TransactionTestCase):
    """A write over the API behind a held numbering row, with a lock timeout: busy, nothing saved; a read answers."""

    def setUp(self):
        from django.contrib.auth.models import Permission, User

        self.bridge = User.objects.create_user("bridge")
        self.bridge.user_permissions.add(Permission.objects.get(codename="add_scalereading"))
        self.reader = User.objects.create_user("reader")
        self.reader.user_permissions.add(Permission.objects.get(codename="view_account"))

    def client_for(self, user):
        from rest_framework.test import APIClient

        client = APIClient()
        client.force_authenticate(user)
        return client

    def holding(self):
        from apps.core.models import DocumentNumbering

        taken, done = threading.Event(), threading.Event()

        def hold():
            try:
                with transaction.atomic():
                    DocumentNumbering.hold()
                    taken.set()
                    done.wait(30)
            finally:
                connection.close()

        thread = threading.Thread(target=hold)
        thread.start()
        self.assertTrue(taken.wait(20), "the row was never taken")
        self.addCleanup(thread.join, 30)
        self.addCleanup(done.set)

    def test_a_write_is_told_busy_and_a_read_answers(self):
        from apps.manufacturing.station_scale import ScaleReading

        self.holding()
        with connection.cursor() as cursor:
            cursor.execute("SET lock_timeout = '1s'")
        self.addCleanup(lambda: connection.cursor().execute("RESET lock_timeout"))
        with self.assertLogs("apps.core.errors", "WARNING"):
            written = self.client_for(self.bridge).post("/api/manufacturing/scale-readings/", {
                "scale": "SC-1", "gross_kg": "41.250", "stable": True, "key": "behind-the-row-1"}, format="json")
        self.assertEqual(written.status_code, 503, written.content)
        self.assertEqual(written.json()["detail"], BUSY)
        self.assertFalse(ScaleReading.objects.filter(key="behind-the-row-1").exists())
        self.assertEqual(self.client_for(self.reader).get("/api/accounting/accounts/").status_code, 200)


class WhatTheLoadTestSaysTests(SimpleTestCase):
    HELD = (60.0, 120.0)

    def samples(self, **during):
        made = [("poll", 10.0, 0.05, 200), ("read", 11.0, 0.2, 200), ("write", 12.0, 0.1, 201)]
        made += during.get("rows", [("poll", 70.0, 0.08, 200), ("read", 71.0, 0.3, 200), ("write", 72.0, 10.2, 503)])
        made += [("poll", 130.0, 0.05, 200), ("read", 131.0, 0.2, 200), ("write", 132.0, 0.1, 201)]
        return made

    def test_a_server_that_kept_answering_passes(self):
        lines = verdict(self.samples(), *self.HELD, lock_timeout=10)
        self.assertEqual([passed for passed, _ in lines], [True, True, True, True], lines)

    def test_a_slow_station_or_screen_fails(self):
        for slow in (("poll", 70.0, 1.5, 200), ("read", 71.0, 2.5, 200), ("poll", 70.0, 0.1, 400)):
            with self.subTest(slow=slow):
                rows = [slow, ("write", 72.0, 1.0, 201)] + [
                    (kind, 73.0, 0.1, 200) for kind in ("poll", "read") if kind != slow[0]]
                lines = verdict(self.samples(rows=rows), *self.HELD, lock_timeout=10)
                self.assertFalse(all(passed for passed, _ in lines), lines)

    def test_a_writer_behind_another_waiter_waits_up_to_twice_the_timeout(self):
        # PostgreSQL's lock_timeout counts each lock: the queue's place, then the row. The baseline saw 17.1s at 10s.
        for took, passed in ((17.1, True), (25.0, True), (25.1, False)):
            with self.subTest(took=took):
                rows = [("poll", 70.0, 0.1, 200), ("read", 71.0, 0.2, 200), ("write", 72.0, took, 201)]
                self.assertEqual(verdict(self.samples(rows=rows), *self.HELD, lock_timeout=10)[2][0], passed)

    def test_a_write_left_hanging_fails(self):
        rows = [("poll", 70.0, 0.1, 200), ("read", 71.0, 0.2, 200), ("write", 72.0, 59.0, 201)]
        lines = verdict(self.samples(rows=rows), *self.HELD, lock_timeout=10)
        self.assertEqual([passed for passed, _ in lines], [True, True, False, True], lines)

    def test_no_lock_timeout_fails_whatever_else(self):
        lines = verdict(self.samples(), *self.HELD, lock_timeout=None)
        self.assertEqual([passed for passed, _ in lines], [True, True, False, True], lines)
        self.assertIn("DATABASE_LOCK_TIMEOUT", lines[2][1])

    def test_a_500_or_a_request_never_answered_fails(self):
        for broken in (500, "RemoteDisconnected", 502):
            with self.subTest(broken=broken):
                rows = [("poll", 70.0, 0.1, 200), ("read", 71.0, 0.2, 200), ("write", 72.0, 10.2, 503),
                        ("write", 130.5, 0.2, broken)]
                lines = verdict(self.samples(rows=rows), *self.HELD, lock_timeout=10)
                self.assertFalse(lines[-1][0], lines)

    def test_nothing_asked_during_the_hold_is_nothing_known(self):
        lines = verdict(self.samples(rows=[]), *self.HELD, lock_timeout=10)
        self.assertEqual([passed for passed, _ in lines], [False, False, False, True], lines)
        lines = verdict(self.samples(), None, None, lock_timeout=10)
        self.assertFalse(lines[0][0])

    def test_the_figures(self):
        self.assertEqual(percentile([0.1 * n for n in range(1, 21)], 0.95), 0.1 * 19)
        self.assertIsNone(percentile([], 0.95))
        rows = summary(self.samples(), *self.HELD)
        self.assertEqual(rows[("write", "during")]["failed"], {503: 1})
        self.assertEqual(rows[("poll", "after")]["count"], 1)
        self.assertEqual(sorted({phase for _, phase in rows}), ["after", "before", "during"])

    def test_the_lock_timeout_read_as_settings_take_it(self):
        self.assertEqual([seconds_of(t) for t in ("10s", "2500ms", "10000", "", "0", None)],
                         [10.0, 2.5, 10.0, None, None, None])


class TheLoadTestRefusesTests(TestCase):
    def test_not_without_saying_the_books_are_not_live(self):
        with self.assertRaisesMessage(CommandError, "--scratch"):
            call_command("load_test", stdout=StringIO())

    @unittest.skipUnless(connection.vendor == "sqlite", "the refusal of SQLite")
    def test_nor_on_sqlite(self):
        with self.assertRaisesMessage(CommandError, "SQLite"):
            call_command("load_test", "--scratch", stdout=StringIO())

    def test_nor_a_hold_as_long_as_the_run(self):
        with mock.patch.object(load_test.connection, "vendor", "postgresql"), \
                self.assertRaisesMessage(CommandError, "a hold shorter than the run"):
            call_command("load_test", "--scratch", "--seconds", "30", "--hold", "30", stdout=StringIO())


class TheLoadTestSetsUpAndPutsAwayTests(station_fixture.StationTestCase):
    """What the load test makes before it runs and takes back after (prepare, put_away)."""

    def test_three_keys_rights_enough_and_a_pin_then_revoked(self):
        from rest_framework.test import APIClient

        from apps.core.api_keys import ApiKey, Integration
        from apps.hr.models import Employee

        command = load_test.Command(stdout=StringIO())
        keys, stations, pin = command.prepare(4)
        self.assertEqual(stations, [self.station.code])  # the stations there are, however many were asked for
        self.assertIsNotNone(Employee.by_pin(pin))
        integrations = {i.name: i for i in Integration.objects.filter(name__in=load_test.NAMES.values())}
        self.assertEqual(len(integrations), 3)
        rights = {role: integrations[name].user.get_all_permissions() for role, name in load_test.NAMES.items()}
        self.assertEqual(rights["station"], {"manufacturing.weigh_at_station"})
        self.assertEqual(rights["scale"], {"manufacturing.add_scalereading"})
        self.assertEqual(rights["office"], set(command.reading_rights()))
        client = APIClient()
        for path in load_test.READS:
            with self.subTest(path=path):
                self.assertEqual(client.get(path, HTTP_AUTHORIZATION=f"Api-Key {keys['office'][0]}").status_code, 200)

        command.put_away(keys)
        self.assertFalse(ApiKey.objects.filter(pk__in=[row.pk for _, row in keys.values()],
                                               revoked_at__isnull=True).exists())
        refused = client.get(load_test.READS[0], HTTP_AUTHORIZATION=f"Api-Key {keys['office'][0]}")
        self.assertEqual((refused.status_code, refused.json()["detail"]), (403, "This API key was revoked."))
        # A second run finds its integrations and issues new keys, holding again only what it needs: a login put in
        # a group between runs would carry the group's rights into the test.
        from django.contrib.auth.models import Group, Permission

        widened = Group.objects.create(name="Widened")
        widened.permissions.add(Permission.objects.get(codename="change_account"))
        integrations[load_test.NAMES["station"]].user.groups.add(widened)
        again, _, _ = command.prepare(1)
        self.assertEqual(Integration.objects.filter(name__in=load_test.NAMES.values()).count(), 3)
        self.assertNotEqual(again["office"][0], keys["office"][0])
        station = Integration.objects.get(name=load_test.NAMES["station"]).user
        self.assertEqual(type(station).objects.get(pk=station.pk).get_all_permissions(), {"manufacturing.weigh_at_station"})
