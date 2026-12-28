"""
The server under the plant's load, measured: floor stations asking their scale once a second, office screens
reading lists, scale bridges posting readings, and a long posting (a pay run, a plan) holding the company's
numbering row in the middle of it, as one does at month end while the floor works (the panel's item 9).

    docker compose exec web python manage.py load_test --scratch

It speaks to the running server over HTTP, as the stations and screens do, so it measures what they would wait:
the workers (WEB_CONCURRENCY), the lock timeout (DATABASE_LOCK_TIMEOUT) and the database together. From inside
the web container it reaches the server at 127.0.0.1:8000, past the proxy: a caller on the server's own
loopback counts as the plant's (apps/core/plant_network.py), and the proxy's TLS is not what is being measured.

Only on a server whose books are not yet live, or on a restored copy: it makes three integrations and their API
keys (revoked when it ends), gives one person a new station PIN, and posts scale readings. `--scratch` says so.

What it reports, for each kind of request before, during and after the hold: how many, how long the median and
the slowest one in twenty took, the slowest, and what failed. It ends with the verdict, and exits 1 if any
line of it fails:
- the stations and the office screens kept answering while the row was held;
- a write behind the held row was answered, saved or "busy", within twice the lock timeout and a margin, and
  none was left hanging (PostgreSQL counts the timeout once for a place in the queue of waiters and again for the
  row: a second writer waited 8.4s behind the first, then 8.7s more, and saved after 17.1s);
- nothing failed on the server (a 500) and no request went unanswered.
"""

import datetime
import http.client
import json
import statistics
import threading
import time
import urllib.parse

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections, connection, transaction
from django.urls import resolve
from django.utils import timezone

# The office's lists, read as a person paging through them reads them.
READS = ("/api/sales/sales-orders/", "/api/sales/invoices/", "/api/inventory/stock-reports/",
         "/api/manufacturing/work-orders/", "/api/accounting/accounts/")
STATION_RIGHTS = ("manufacturing.weigh_at_station",)
SCALE_RIGHTS = ("manufacturing.add_scalereading",)
NAMES = {"office": "Load test office", "station": "Load test station", "scale": "Load test scale"}
# Seconds: a station's poll or a screen's list slower than this while the row is held fails the verdict.
ANSWERED_WITHIN = {"poll": 1.0, "read": 2.0}
# A write behind the held row is answered within twice the lock timeout and this much more. lock_timeout bounds
# each lock a statement waits for, and a writer behind another waiter waits twice: for its place in the queue (the
# tuple's lock, which the first waiter holds while it waits) and then for the row.
MARGIN = 5.0


def percentile(values, share):
    """The value `share` of the way up `values`, nearest rank; None for none."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(share * len(ordered)) - 1))]


def phase_of(started, hold_from, hold_to):
    if hold_from is None or started < hold_from:
        return "before"
    return "during" if started < hold_to else "after"


def summary(samples, hold_from, hold_to):
    """
    {(kind, phase): {"count", "median", "p95", "slowest", "failed": {status: count}}} from (kind, started,
    seconds, status) samples: a status is the HTTP code, or the error's name for a request never answered.
    """
    grouped = {}
    for kind, started, seconds, status in samples:
        grouped.setdefault((kind, phase_of(started, hold_from, hold_to)), []).append((seconds, status))
    rows = {}
    for key, rows_of in grouped.items():
        seconds = [s for s, _ in rows_of]
        failed = {}
        for _, status in rows_of:
            if not (isinstance(status, int) and 200 <= status < 300):
                failed[status] = failed.get(status, 0) + 1
        rows[key] = {"count": len(rows_of), "median": statistics.median(seconds), "p95": percentile(seconds, 0.95),
                     "slowest": max(seconds), "failed": failed}
    return rows


def verdict(samples, hold_from, hold_to, lock_timeout):
    """[(passed, sentence)] for the run; `lock_timeout` in seconds, or None for none set."""
    rows = summary(samples, hold_from, hold_to)
    lines = []
    for kind, limit in ANSWERED_WITHIN.items():
        row = rows.get((kind, "during"))
        if hold_from is None or row is None:
            lines.append((False, f"No {kind} was asked while the row was held, so nothing is known of them."))
            continue
        kept = row["p95"] <= limit and not row["failed"]
        lines.append((kept, f"{kind}s while the row was held: 19 in 20 within {row['p95']:.2f}s "
                            f"(limit {limit:.1f}s), {sum(row['failed'].values())} failed."))
    writes = [s for s in samples if s[0] == "write" and hold_from is not None and hold_from <= s[1] < hold_to]
    if lock_timeout is None:
        lines.append((False, "No lock timeout is set: a write behind a long posting waits for all of it, and "
                             "holds a worker while it does (DATABASE_LOCK_TIMEOUT)."))
    elif writes:
        slowest = max(s[2] for s in writes)
        answered = all(isinstance(s[3], int) and (200 <= s[3] < 300 or s[3] == 503) for s in writes)
        lines.append((answered and slowest <= 2 * lock_timeout + MARGIN,
                      f"Writes behind the held row: {len(writes)}, the slowest answered in {slowest:.1f}s "
                      f"(twice the lock timeout of {lock_timeout:g}s, and {MARGIN:g}s), "
                      f"{'each saved or told busy' if answered else 'not each saved or told busy'}."))
    else:
        lines.append((False, "No write was sent while the row was held, so nothing is known of them."))
    broken = sum(1 for s in samples if not isinstance(s[3], int) or s[3] >= 500 and s[3] != 503)
    lines.append((broken == 0, f"Failed on the server or never answered: {broken} of {len(samples)}."))
    return lines


def seconds_of(lock_timeout):
    """A DATABASE_LOCK_TIMEOUT ("10s", "2500ms", "10000") in seconds; None for none."""
    text = (lock_timeout or "").strip()
    if text in ("", "0"):
        return None
    if text.endswith("ms"):
        return int(text[:-2]) / 1000
    if text.endswith("s"):
        return float(text[:-1])
    return int(text) / 1000


class Client:
    """One caller: its own connection, an API key, and the session a station keeps its operator in."""

    def __init__(self, url, key, timeout):
        parts = urllib.parse.urlsplit(url)
        self.host, self.port, self.secure = parts.hostname, parts.port, parts.scheme == "https"
        self.key, self.timeout, self.session = key, timeout, None
        self.connection = None

    def _connect(self):
        made = http.client.HTTPSConnection if self.secure else http.client.HTTPConnection
        self.connection = made(self.host, self.port, timeout=self.timeout)

    def ask(self, method, path, body=None):
        """(status, seconds, parsed body or None); the status is the error's name if nothing came back."""
        headers = {"Authorization": f"Api-Key {self.key}", "Accept": "application/json",
                   # The proxy says this of every request it passes on; without it the server sends http to https.
                   "X-Forwarded-Proto": "https"}
        if self.session:
            headers["Cookie"] = f"{settings.SESSION_COOKIE_NAME}={self.session}"
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        started = time.monotonic()
        try:
            if self.connection is None:
                self._connect()
            self.connection.request(method, path, body=data, headers=headers)
            response = self.connection.getresponse()
            raw = response.read()
            status = response.status
            for name, value in response.getheaders():
                # Kept by hand: the cookie is Secure, and a cookie jar sends none back over the loopback's http.
                if name.lower() == "set-cookie" and value.startswith(settings.SESSION_COOKIE_NAME + "="):
                    self.session = value.split(";", 1)[0].split("=", 1)[1] or None
        except (OSError, http.client.HTTPException) as error:
            if self.connection is not None:
                self.connection.close()
            self.connection = None
            return type(error).__name__, time.monotonic() - started, None
        try:
            parsed = json.loads(raw) if raw else None
        except ValueError:
            parsed = None
        return status, time.monotonic() - started, parsed


class Command(BaseCommand):
    help = "Measure the running server under the plant's load, with a long posting held in the middle."

    def add_arguments(self, parser):
        parser.add_argument("--url", default="http://127.0.0.1:8000", help="The server, as the stations reach it.")
        parser.add_argument("--scratch", action="store_true",
                            help="Say that these books are not live: it issues keys, a PIN, and scale readings.")
        parser.add_argument("--seconds", type=int, default=180, help="How long the load runs.")
        parser.add_argument("--stations", type=int, default=6, help="Stations asking their scale once a second.")
        parser.add_argument("--readers", type=int, default=12, help="Office screens reading a list every 3 seconds.")
        parser.add_argument("--writers", type=int, default=3, help="Scale bridges posting a reading every 5 seconds.")
        parser.add_argument("--hold", type=int, default=60,
                            help="Seconds the numbering row is held, from a third of the way in; 0 for none.")

    def handle(self, *args, **options):
        if not options["scratch"]:
            raise CommandError("A load test issues keys, gives a person a new station PIN and posts scale readings. "
                               "Run it only where the books are not live, and say so with --scratch.")
        if connection.vendor != "postgresql":
            raise CommandError("A load test of SQLite says nothing of the plant's server: it queues every writer "
                               "behind one lock of its own. Point DATABASE_URL at PostgreSQL.")
        if options["seconds"] < 10 or options["hold"] < 0 or options["hold"] >= options["seconds"]:
            raise CommandError("Give it at least 10 seconds, and a hold shorter than the run.")
        lock_timeout = seconds_of(getattr(settings, "LOCK_TIMEOUT", ""))
        keys, stations, pin = self.prepare(options["stations"])
        try:
            samples = self.run(options, keys, stations, pin)
        finally:
            self.put_away(keys)
        self.say(samples, lock_timeout)

    # -- the callers ---------------------------------------------------------------------------------------

    def prepare(self, wanted):
        """The three integrations' keys, the stations to sign in at, and a PIN that signs someone in there."""
        from django.contrib.auth.models import Permission

        from apps.core.api_keys import Integration, issue
        from apps.core.second_factor import required
        from apps.hr.models import Employee, EmploymentStatus
        from apps.manufacturing.station import LoomStation
        from django.contrib.auth import get_user_model

        User = get_user_model()
        rights = {"office": sorted(set(self.reading_rights())), "station": STATION_RIGHTS, "scale": SCALE_RIGHTS}
        keys = {}
        with transaction.atomic():
            for role, name in NAMES.items():
                integration = Integration.objects.filter(name=name).select_related("user").first()
                if integration is None:
                    user = User.objects.create_user(f"integration-{'-'.join(name.lower().split())}",
                                                    first_name=name)
                    integration = Integration.objects.create(
                        name=name, user=user, description="Made by load_test; its keys are revoked as it ends.")
                user = integration.user
                user.user_permissions.set([self.permission(Permission, label) for label in rights[role]])
                user.groups.clear()
                user = User.objects.get(pk=user.pk)  # permissions are cached on the instance
                if required(user):
                    raise CommandError(f"{name} would hold a right that needs a second factor.")
                keys[role] = issue(integration, None, "load test",
                                   expires_at=timezone.now() + datetime.timedelta(days=1))
            stations = list(LoomStation.objects.filter(is_active=True).order_by("code")[:max(wanted, 1)])
            if not stations:
                raise CommandError("There is no station to sign in at: the floor's load cannot be made.")
            today = timezone.localdate()
            person = next((e for e in Employee.objects.filter(employment_status=EmploymentStatus.ACTIVE)
                           .order_by("pk") if e.is_employed_on(today)), None)
            if person is None:
                raise CommandError("Nobody works here today to sign in at a station.")
            pin = person.issue_pin()
        self.stdout.write(f"Signing in at {', '.join(s.code for s in stations)} as {person}; keys issued for "
                          f"{', '.join(NAMES.values())}.")
        return keys, [s.code for s in stations], pin

    def reading_rights(self):
        for path in READS:
            view = resolve(path).func
            cls = getattr(view, "cls", None)
            right = getattr(cls, "required_permission", None)
            if right:
                yield right
            else:
                model = cls.queryset.model
                yield f"{model._meta.app_label}.view_{model._meta.model_name}"

    @staticmethod
    def permission(Permission, label):
        app_label, codename = label.split(".", 1)
        return Permission.objects.get(content_type__app_label=app_label, codename=codename)

    def put_away(self, keys):
        from apps.core.api_keys import ApiKey

        with transaction.atomic():
            ApiKey.objects.filter(pk__in=[row.pk for _, row in keys.values()], revoked_at__isnull=True).update(
                revoked_at=timezone.now())

    # -- the load ------------------------------------------------------------------------------------------

    def run(self, options, keys, stations, pin):
        url, seconds, hold = options["url"].rstrip("/"), options["seconds"], options["hold"]
        samples, lock = [], threading.Lock()
        started = time.monotonic()
        stop = threading.Event()
        timeout = seconds + 60

        def record(kind, status, took, at):
            with lock:
                samples.append((kind, at - started, took, status))

        def every(period, kind, client, method, path, body=None, offset=0.0):
            stop.wait(offset)
            n = 0
            while not stop.is_set():
                at = time.monotonic()
                status, took, _ = client.ask(method, path, body() if callable(body) else body)
                record(kind, status, took, at)
                n += 1
                stop.wait(max(0.0, started + offset + n * period - time.monotonic()))

        threads = []
        for n in range(options["stations"]):
            client = Client(url, keys["station"][0], timeout)
            code = stations[n % len(stations)]
            status, _, answer = client.ask("POST", f"/api/manufacturing/stations/{code}/sign-in/", {"pin": pin})
            if status != 200:
                raise CommandError(f"Signing in at {code} was answered {status}: {answer}")
            threads.append(threading.Thread(target=every, args=(
                1.0, "poll", client, "GET", f"/api/manufacturing/stations/{code}/scale/"),
                kwargs={"offset": n / max(options["stations"], 1)}))
        for n in range(options["readers"]):
            client = Client(url, keys["office"][0], timeout)
            path = READS[n % len(READS)] + "?page_size=50"
            threads.append(threading.Thread(target=every, args=(3.0, "read", client, "GET", path),
                                            kwargs={"offset": 3.0 * n / max(options["readers"], 1)}))
        for n in range(options["writers"]):
            client = Client(url, keys["scale"][0], timeout)
            sequence = iter(range(10 ** 9))

            def reading(n=n, sequence=sequence):
                return {"scale": f"LOAD-{n + 1}", "gross_kg": "41.250", "stable": True,
                        "key": f"load-test:{started:.0f}:{n}:{next(sequence)}"}

            threads.append(threading.Thread(target=every, args=(5.0, "write", client, "POST",
                                                                 "/api/manufacturing/scale-readings/", reading),
                                            kwargs={"offset": 5.0 * n / max(options["writers"], 1)}))
        held = {}
        if hold:
            threads.append(threading.Thread(target=self.hold_the_row, args=(seconds / 3, hold, stop, held, started)))
        waiting = []
        threads.append(threading.Thread(target=self.count_the_waiting, args=(stop, waiting, started)))
        for thread in threads:
            thread.daemon = True
            thread.start()
        self.stdout.write(f"Running {seconds}s: {options['stations']} stations, {options['readers']} screens, "
                          f"{options['writers']} scale bridges" + (f", the row held {hold}s from "
                                                                     f"{seconds / 3:.0f}s." if hold else "."))
        stop.wait(seconds)
        stop.set()
        for thread in threads:
            thread.join(timeout=timeout)
        self.held = (held.get("from"), held.get("to"))
        self.waiting = max(waiting, default=0)
        return samples

    def hold_the_row(self, after, seconds, stop, held, started):
        """The numbering row held as a long posting holds it: taken after `after` seconds, for `seconds`."""
        from apps.core.models import DocumentNumbering

        if stop.wait(after):
            return
        try:
            with transaction.atomic():
                DocumentNumbering.hold()
                held["from"] = time.monotonic() - started
                stop.wait(seconds)
                held["to"] = time.monotonic() - started
                transaction.set_rollback(True)
        finally:
            close_old_connections()
            connection.close()

    def count_the_waiting(self, stop, waiting, started):
        """How many of the server's sessions wait on a lock, looked at once a second."""
        try:
            with connection.cursor() as cursor:
                while not stop.wait(1.0):
                    cursor.execute("SELECT pg_stat_clear_snapshot()")
                    cursor.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                                   "AND wait_event_type = 'Lock' AND pid <> pg_backend_pid()")
                    waiting.append(cursor.fetchone()[0])
        finally:
            connection.close()

    # -- the report ----------------------------------------------------------------------------------------

    def say(self, samples, lock_timeout):
        hold_from, hold_to = self.held
        if hold_from is not None and hold_to is None:
            hold_to = float("inf")
        rows = summary(samples, hold_from, hold_to)
        self.stdout.write("")
        self.stdout.write(f"{'request':<8}{'when':<8}{'count':>7}{'median':>9}{'19 in 20':>10}{'slowest':>9}  failed")
        for kind in ("poll", "read", "write"):
            for phase in ("before", "during", "after"):
                row = rows.get((kind, phase))
                if row is None:
                    continue
                failed = ", ".join(f"{status}: {count}" for status, count in sorted(
                    row["failed"].items(), key=lambda item: str(item[0]))) or "none"
                self.stdout.write(f"{kind:<8}{phase:<8}{row['count']:>7}{row['median']:>8.3f}s{row['p95']:>9.3f}s"
                                  f"{row['slowest']:>8.3f}s  {failed}")
        if hold_from is not None:
            self.stdout.write(f"The row was held from {hold_from:.1f}s to {hold_to:.1f}s; at most {self.waiting} "
                              "of the server's sessions waited on a lock at once.")
        self.stdout.write("")
        lines = verdict(samples, hold_from, hold_to, lock_timeout)
        for passed, sentence in lines:
            self.stdout.write(f"{'PASS' if passed else 'FAIL'}  {sentence}")
        if not all(passed for passed, _ in lines):
            raise SystemExit(1)
