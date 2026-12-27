"""
The office application in a real browser against a running server: sign
in, see only what the role opens, find an invoice, and have the session
end mid-search.

Needs the built application (npm run build in frontend/) and a Chromium
Playwright can launch; skipped, saying which, where either is missing.
"""

import contextlib
import datetime
import os
import pickle
import re
import sqlite3
import threading
import time
import unittest
from decimal import Decimal
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import Group, User
from django.contrib.staticfiles import finders
from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from django.core.management import call_command
from django.core.signals import request_finished, request_started
from django.db import connections
from django.db.backends.sqlite3.base import DatabaseWrapper as SQLiteDatabase
from django.db.backends.sqlite3.base import SQLiteCursorWrapper
from django.utils import timezone

from apps.core.models import Party, PartyRole, PartyRoleAssignment
from apps.sales.models import Invoice, InvoiceLine
from apps.sales.tests_base import SalesTestCase, carries_every_customer

try:
    from playwright.sync_api import expect, sync_playwright
except ImportError:  # pragma: no cover - depends on the machine
    sync_playwright = None

PASSWORD = "plant-ledger-42"


def waits_by_this_thread(first=None):
    """
    The sleeps this thread takes in this module (OneCallAtATime between refusals, InFlight.wait), counted, with
    `first` called at the first: an order read from the waiting itself. A timer stood for it, with the time
    asserted after, and a slow machine failed a wait that had waited, or one that began after what it waited for
    had ended (O666).
    """
    me, slept, real = threading.get_ident(), [], time

    def sleep(seconds):
        if threading.get_ident() == me:
            if not slept and first:
                first()
            slept.append(seconds)
        real.sleep(seconds)

    return slept, mock.patch(f"{__name__}.time", SimpleNamespace(monotonic=real.monotonic, sleep=sleep))


class OneCallAtATime(SQLiteCursorWrapper):
    """
    On SQLite the live server's threads share one in-memory connection
    (and the test, which Playwright's greenlet hands a connection of its
    own, shares its cache). Two calls into it at once can deadlock: one
    holds SQLite's lock while it calls back into Python (Django's date
    functions) and waits for the GIL, while the other holds the GIL and
    waits for SQLite's lock. The stock valuation screen, asking two
    things at once, hung a run that way. One call at a time, whichever
    thread or connection makes it. PostgreSQL is left alone.

    The two connections also lock each other out by the table: one still
    reading auth_user for a request in flight blocks the other's write
    into it, and shared-cache SQLite refuses at once ("database table is
    locked") rather than waiting as it would for a busy file. The write
    waits here, for the request to end (tests_sqlite_locks.py).
    """

    lock = threading.RLock()
    waits_for = 15  # seconds, before a lock that never lifts is reported

    def _waiting(self, call, *args, **kwargs):
        deadline = time.monotonic() + self.waits_for
        while True:
            with self.lock:
                try:
                    return call(*args, **kwargs)
                except sqlite3.OperationalError as error:
                    if "is locked" not in str(error) or time.monotonic() >= deadline:
                        raise
            time.sleep(0.01)

    def execute(self, *args, **kwargs):
        return self._waiting(super().execute, *args, **kwargs)

    def executemany(self, *args, **kwargs):
        return self._waiting(super().executemany, *args, **kwargs)

    def fetchone(self):
        with self.lock:
            return super().fetchone()

    def fetchmany(self, *args, **kwargs):
        with self.lock:
            return super().fetchmany(*args, **kwargs)

    def fetchall(self):
        with self.lock:
            return super().fetchall()

    def __next__(self):
        with self.lock:
            return super().__next__()

    def close(self):
        with self.lock:
            return super().close()


_PLAIN_CURSOR = SQLiteDatabase.create_cursor
# The browser tests being pickled at this moment (BrowserMixin.__getstate__).
_PICKLING = set()


class InFlight:
    """
    The requests the live server has begun and not finished.

    The flush that ends each test waits until there are none. A page that
    navigates away gives up on what it asked, so to the browser it is
    idle, but the server is still answering: on PostgreSQL that request's
    SELECT and the flush's TRUNCATE deadlock, and the next test's setUp
    fails on what the flush left. Waiting for the page's network to
    settle did not see it, and timed out without a word under load.
    """

    waits_for = 60  # seconds, before a request that never ends is reported

    def __init__(self):
        self.count = 0
        self.lock = threading.Lock()

    def started(self, **kwargs):
        with self.lock:
            self.count += 1

    def finished(self, **kwargs):
        with self.lock:
            self.count -= 1

    def wait(self):
        deadline = time.monotonic() + self.waits_for
        while self.count > 0:
            if time.monotonic() >= deadline:
                raise AssertionError(f"The server was still answering {self.count} request(s) "
                                     f"{self.waits_for} seconds after the test's browsers closed.")
            time.sleep(0.02)


def _one_call_at_a_time(on):
    if any(connection.vendor == "sqlite" and connection.is_in_memory_db() for connection in connections.all()):
        SQLiteDatabase.create_cursor = (
            (lambda self, name=None: self.connection.cursor(factory=OneCallAtATime)) if on else _PLAIN_CURSOR)


def slowdown():
    """GATE_BROWSER_SLOWDOWN as a number, 1 where it is unset: how many times slower each browser runs (O628)."""
    return float(os.environ.get("GATE_BROWSER_SLOWDOWN") or 1)


# In a gate lane (GATE_BROWSERS=1, scripts/gate/lane.sh) a browser test that cannot run fails: skipped, it
# left the lane OK with none of them run (g27: 159 skipped, unseen). Elsewhere it skips, saying why.
GATE_BROWSERS = os.environ.get("GATE_BROWSERS") == "1"
CANNOT_RUN = ("Playwright is not installed" if sync_playwright is None else
              "The office application is not built (npm run build)" if not finders.find("web/index.html") else None)


@unittest.skipIf(CANNOT_RUN is not None and not GATE_BROWSERS, CANNOT_RUN or "")
class BrowserMixin:
    """
    A browser on the running server, and people to sign in as. Put in
    front of whichever fixture a test needs, then StaticLiveServerTestCase.
    """

    def __getstate__(self):
        # A failed subtest is sent back to the parallel runner with its test
        # attached, and the page and browser context cannot be pickled: the
        # runner died reporting nothing for the whole lane. What can travel does.
        #
        # What refers back to the test (a bound method kept as an attribute)
        # would pickle the test again, here, which tried every attribute again:
        # each level gave up only at the recursion limit, so a failed sweep
        # subtest hung its worker for good and the lane printed nothing (g22).
        # Asked again while it is answering, it refuses, and that stays behind.
        if id(self) in _PICKLING:
            raise TypeError("a browser test is already being pickled")
        _PICKLING.add(id(self))
        try:
            state = {}
            for key, value in self.__dict__.items():
                try:
                    pickle.dumps(value)
                except Exception:  # noqa: BLE001 - whatever cannot be pickled stays behind
                    continue
                state[key] = value
            return state
        finally:
            _PICKLING.discard(id(self))

    @classmethod
    def _databases_support_transactions(cls):
        # The live server's thread shares the in-memory database and
        # cannot see inside a test's transaction; flush between instead.
        return False

    @classmethod
    def setUpClass(cls):
        if CANNOT_RUN is not None:
            raise RuntimeError(f"GATE_BROWSERS is set and a browser test cannot run: {CANNOT_RUN}")
        os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"] = "true"
        _one_call_at_a_time(True)
        super().setUpClass()
        cls.playwright = sync_playwright().start()
        # Playwright's own five seconds for an expectation is a guess about
        # an idle machine. The gate runs its three suites side by side, and
        # a page rendering slowly under that load is not a defect; one that
        # never shows what it should still fails, fifteen seconds later.
        # At GATE_BROWSER_SLOWDOWN=4 each browser runs at a quarter of its
        # speed, so it waits four times as long (O889: a second person's
        # sign-in timed out at slowdown 4 still showing "Opening...").
        expect.set_options(timeout=15_000 * slowdown())
        executable = os.environ.get("PLAYWRIGHT_CHROMIUM_EXECUTABLE") or None
        try:
            cls.browser = cls.playwright.chromium.launch(executable_path=executable)
        except Exception as error:  # noqa: BLE001 - any launch failure means no browser
            cls.playwright.stop()
            super().tearDownClass()
            _one_call_at_a_time(False)
            if GATE_BROWSERS:
                raise RuntimeError(f"GATE_BROWSERS is set and there is no usable Chromium: {error}") from error
            raise unittest.SkipTest(f"No usable Chromium: {str(error).splitlines()[0]}")
        cls.in_flight = InFlight()
        request_started.connect(cls.in_flight.started, weak=False, dispatch_uid=f"in-flight-started-{id(cls)}")
        request_finished.connect(cls.in_flight.finished, weak=False, dispatch_uid=f"in-flight-finished-{id(cls)}")

    @classmethod
    def tearDownClass(cls):
        request_started.disconnect(dispatch_uid=f"in-flight-started-{id(cls)}")
        request_finished.disconnect(dispatch_uid=f"in-flight-finished-{id(cls)}")
        cls.browser.close()
        cls.playwright.stop()
        super().tearDownClass()
        _one_call_at_a_time(False)
        os.environ.pop("DJANGO_ALLOW_ASYNC_UNSAFE", None)

    def setUp(self):
        super().setUp()
        call_command("setup_roles", verbosity=0)
        self.problems = []
        self.contexts = []
        # Cleanups run last first: this one after every browser below has
        # closed, so nothing can ask again, and before the flush.
        self.addCleanup(self.in_flight.wait)
        self.page = self.new_page()

    def new_page(self):
        """A browser of its own: a second person signs in beside the first."""
        context = self.browser.new_context(viewport={"width": 1366, "height": 860})
        self.addCleanup(context.close)
        self.contexts.append(context)
        self.context = context
        page = context.new_page()
        # A test the machine's speed can decide is a defect. GATE_BROWSER_SLOWDOWN=4 runs each browser at a quarter of
        # its speed, which shows one in a single run instead of in one gate of many (O628).
        if slowdown() != 1:
            context.new_cdp_session(page).send("Emulation.setCPUThrottlingRate", {"rate": slowdown()})
        page.on("console", lambda message: message.type == "error" and self.problems.append(message.text))
        page.on("pageerror", lambda error: self.problems.append(str(error)))
        # A refusal, a missing page or a server fault, with its address:
        # the console says only "status of 500", not which request.
        page.on("response", lambda response: (response.status in (403, 404) or response.status >= 500)
                and self.problems.append(f"{response.status} {response.url}"))
        # A question nobody expected (leave and lose your changes?) is a
        # fault; a test that means to answer one says so with answering().
        def unexpected(dialog):
            self.problems.append(f"dialog: {dialog.message}")
            dialog.dismiss()

        page.on("dialog", unexpected)
        page._unexpected_dialog = unexpected
        return page

    @contextlib.contextmanager
    def answering(self, page, *replies):
        """The questions the next step asks, answered in turn with `replies`; any other is still a fault."""
        asked = []

        def answer(dialog):
            if len(asked) == len(replies):
                page._unexpected_dialog(dialog)
                return
            asked.append(dialog.message)
            dialog.accept(replies[len(asked) - 1])

        page.remove_listener("dialog", page._unexpected_dialog)
        page.on("dialog", answer)
        try:
            yield asked
        finally:
            page.remove_listener("dialog", answer)
            page.on("dialog", page._unexpected_dialog)
        self.assertEqual(len(asked), len(replies), "the step asked fewer questions than were answered")

    def invoice(self, customer, day, price, post=True):
        invoice = Invoice.objects.create(customer=customer, invoice_date=day,
                                         receivable_account=self.ar, currency=self.usd)
        InvoiceLine.objects.create(invoice=invoice, item=self.item, quantity=Decimal("1"),
                                   unit_price=Decimal(price), revenue_account=self.revenue)
        if post:
            invoice.post()
        return invoice

    def person(self, role):
        return self.login_for(role)

    def login_for(self, role):
        """person() by a name no fixture uses: payroll's keeps an employee in self.person."""
        user = User.objects.create_user(role.replace(" ", "_").lower(), password=PASSWORD, first_name="Asha")
        user.groups.add(Group.objects.get(name=role))
        if role == "Sales Rep":
            carries_every_customer(user)
        return user

    def sign_in(self, user, path="/app/", page=None):
        import pyotp

        from apps.core import second_factor
        from apps.core.tests_second_factor import factor_for_tests

        page = page or self.page
        # A login that posts payments, sees pay or keeps logins gives a code after the password (L12).
        factor = factor_for_tests(user) if second_factor.needs_code(User.objects.get(pk=user.pk)) else None
        page.goto(f"{self.live_server_url}{path}")
        page.fill("#id_username", user.username)
        page.fill("#id_password", PASSWORD)
        page.click("button[type=submit]")
        if factor is not None:
            # The code for the moment the server checks it at (second_factor: timezone.now), the same as pyotp's now
            # on the real clock, and still right when a test moves the plant's clock (OnTheDay).
            page.fill("#id_code", pyotp.TOTP(factor.secret).at(timezone.now()))
            page.click("button[type=submit]")
        if path.startswith("/app"):
            # The application shows "Opening..." until it knows who this is,
            # with no navigation at all: a test that counts a link absent
            # straight after signing in passed there, whatever the rail then
            # offered (a rep saw the Accounts tab for a week, unseen).
            # By its place, not its name: a person who chose Hindi reads the rail as "मॉड्यूल" (lib/i18n.ts).
            expect(page.locator("nav.rail")).to_be_visible()
        return page

    def links(self, page, name):
        """Every link named exactly `name`, shown or folded into a closed menu.

        A module's screens sit in menus (O392), and Playwright's role lookup
        skips what is hidden: get_by_role("link", ...).to_have_count(0) passes
        for a screen offered under a closed menu, so an absence asserted that
        way proves nothing. apps/web/tests.py refuses the form; ask this.
        """
        return page.locator("a").filter(has_text=re.compile(rf"^\s*{re.escape(name)}\s*$"))

    def rows(self):
        return self.page.locator("tbody tr:not(.skeleton)")

    def sideways(self, page):
        """How far the screen scrolls sideways, in pixels. It is the content pane that scrolls: the page itself is
        the window's width whatever is drawn in it, so measured there a board twice a phone's width read as fitting."""
        return page.evaluate("() => { const pane = document.querySelector('main.content');"
                             " return pane.scrollWidth - pane.clientWidth; }")

    def toast(self, page, text):
        expect(page.locator(".toast", has_text=text).first).to_be_visible()


class BrowserTestCase(BrowserMixin, SalesTestCase, StaticLiveServerTestCase):
    """The browser over the sales fixture: a customer, an item, a shelf."""


class OfficeApplicationTests(BrowserTestCase):
    def setUp(self):
        super().setUp()
        self.bolt = Party.objects.create(code="C-2", name="Bolt Traders", default_currency=self.usd)
        PartyRoleAssignment.objects.create(party=self.bolt, role=PartyRole.CUSTOMER)
        self.invoices = [
            self.invoice(self.customer, datetime.date(2026, 3, 1), "1250.50"),
            self.invoice(self.bolt, datetime.date(2026, 4, 1), "200"),
            self.invoice(self.customer, datetime.date(2026, 5, 1), "75"),
            self.invoice(self.bolt, datetime.date(2026, 5, 2), "80", post=False),
        ]

    def test_sign_in_returns_to_the_screen_asked_for(self):
        page = self.sign_in(self.person("AR Manager"), "/app/sales/invoices")
        expect(page.get_by_role("heading", name="Invoices")).to_be_visible()
        self.assertTrue(page.url.endswith("/app/sales/invoices"))
        expect(page.locator(".pager .count")).to_have_text("1–4 of 4")
        self.assertEqual(self.problems, [])

    def test_the_tab_and_the_badge_carry_the_plants_own_name(self):
        """They were the demo's (seen on a first installation)."""
        from apps.core.models import Company

        name = Company.objects.get().name
        page = self.sign_in(self.person("AR Manager"))
        expect(page).to_have_title(f"{name} ERP")
        expect(page.locator(".brand span")).to_have_text("".join(part[0].upper() for part in name.split()[:2]))
        self.assertEqual(self.problems, [])

    def test_a_printed_list_carries_no_shell(self):
        """The printed aging carried the navigation rail (O428): print shows the page, not the frame."""
        page = self.sign_in(self.person("AR Manager"), "/app/sales/invoices")
        expect(self.rows()).to_have_count(4)
        for path, heading in (("/app/sales/invoices", "Invoices"), ("/app/sales/aging", "Receivables by age")):
            with self.subTest(path):
                page.emulate_media(media="screen")
                page.goto(f"{self.live_server_url}{path}")
                expect(page.get_by_role("heading", name=heading)).to_be_visible()
                expect(page.get_by_role("navigation", name="Modules")).to_be_visible()
                page.emulate_media(media="print")
                expect(page.get_by_role("heading", name=heading)).to_be_visible()
                expect(page.get_by_role("navigation", name="Modules")).to_be_hidden()
                expect(page.locator("header.topbar")).to_be_hidden()
                # The page runs on: a list longer than the window is not cut at the scrolling pane.
                self.assertEqual(page.locator("main.content").evaluate("(el) => getComputedStyle(el).overflow"), "visible")
                self.assertEqual(page.locator("main.content").evaluate("(el) => el.getBoundingClientRect().left"), 0)
        page.emulate_media(media="screen")
        self.assertEqual(self.problems, [])

    def test_finding_an_invoice(self):
        page = self.sign_in(self.person("AR Manager"), "/app/sales/invoices")
        expect(self.rows()).to_have_count(4)

        page.keyboard.press("/")
        page.keyboard.type("bolt")
        expect(page.locator(".pager .count")).to_have_text("1–2 of 2")
        expect(self.rows()).to_have_count(2)
        self.assertIn("q=bolt", page.url)

        page.get_by_role("button", name="Drafts").click()
        expect(self.rows()).to_have_count(1)
        expect(self.rows().first).to_contain_text("Draft")

        page.get_by_role("button", name="Clear").click()
        expect(self.rows()).to_have_count(4)

        # Money as the exact figure, grouped the Indian way.
        expect(page.locator("td.k-money", has_text="1,250.50").first).to_be_visible()

        page.go_back()
        expect(self.rows()).to_have_count(1)
        self.assertEqual(self.problems, [])

    def test_the_palette_goes_where_it_is_told(self):
        page = self.sign_in(self.person("AR Manager"))
        expect(page.get_by_role("heading", name="Good", exact=False)).to_be_visible()
        page.keyboard.press("Control+k")
        page.keyboard.type("cust")
        page.keyboard.press("Enter")
        expect(page.get_by_role("heading", name="Customers")).to_be_visible()
        expect(self.rows()).to_have_count(2)

    def test_every_screen_of_a_module_is_reachable_from_its_bar(self):
        """Sales offers more screens than a 1366-pixel bar holds. The bar
        scrolled sideways without a sign, so Customers and Receivables by age
        sat past its edge, a label cut in half (O392). They are in menus by
        group now, and what still does not fit is under More."""
        page = self.sign_in(self.person("AR Manager"), "/app/sales/invoices")
        bar = page.get_by_role("navigation", name="Sales screens")
        clipped = page.evaluate("""() => [...document.querySelectorAll('nav.tabs > a, nav.tabs > .tabs-more')]
            .filter((tab) => tab.getBoundingClientRect().right > tab.closest('nav').getBoundingClientRect().right + 1).length""")
        self.assertEqual(clipped, 0)
        # The screen shown is under its group, and the group says so.
        invoicing = bar.get_by_role("button", name="Invoicing")
        expect(invoicing).to_have_class("active")
        # Every screen is a link in the navigation, shown or folded.
        self.assertGreater(bar.locator("a").count(), bar.locator(":scope > a").count())
        bar.get_by_role("button", name="Reporting").click()
        aging = bar.get_by_role("menuitem", name="Receivables by age")
        expect(aging).to_be_visible()
        aging.click()
        page.wait_for_url("**/sales/aging")
        expect(bar.get_by_role("button", name="Reporting")).to_have_class("active")
        expect(page.locator(".tabs-menu:visible")).to_have_count(0)
        self.assertEqual(self.problems, [])

    def test_an_address_naming_no_record_says_so(self):
        """Deliveries are made from an order, never New: /sales/deliveries/new
        read "new" as a record, asked nothing and showed "Opening..." for
        good, as /production/work-orders/new did for a planner (O404)."""
        page = self.sign_in(self.person("Warehouse Staff"), "/app/sales/deliveries/new")
        expect(page.get_by_role("heading", name="No such screen")).to_be_visible()
        page.goto(f"{self.live_server_url}/app/sales/deliveries/twelve")
        expect(page.get_by_role("heading", name="No such screen")).to_be_visible()
        self.problems.clear()  # the two 404s asked for above

    def test_a_phone_keeps_the_modules_on_screen(self):
        """At phone width the module rail becomes a bar along the bottom. A
        long list grew the page past the screen and squeezed the bar to an
        empty 8-pixel strip below it: no module could be reached but by Go to."""
        page = self.page
        # Short enough that the list runs past the screen, which is what squeezed the bar.
        page.set_viewport_size({"width": 390, "height": 420})
        self.sign_in(self.person("AR Manager"), "/app/sales/customers")
        expect(self.rows().first).to_be_visible()
        rail = page.get_by_role("navigation", name="Modules")
        box = rail.bounding_box()
        self.assertGreaterEqual(box["height"], 40)
        self.assertLessEqual(box["y"] + box["height"], 420 + 1)
        rail.get_by_role("link", name="Home").click()
        expect(page.get_by_role("heading", name="Good", exact=False)).to_be_visible()

    def test_only_what_the_role_opens_is_offered(self):
        """The store dispatches against orders, so it reads orders and
        customers; what was billed is not its business."""
        page = self.sign_in(self.person("Warehouse Staff"))
        expect(page.get_by_role("link", name="Orders", exact=True)).to_be_visible()
        expect(page.get_by_role("link", name="Deliveries", exact=True)).to_be_visible()
        expect(page.get_by_role("link", name="Customers")).to_be_visible()
        expect(self.links(page, "Invoices")).to_have_count(0)

        # Typed into the address bar anyway: the server refuses it.
        page.goto(f"{self.live_server_url}/app/sales/invoices")
        expect(page.get_by_role("heading", name="Not allowed")).to_be_visible()
        self.assertEqual(self.rows().count(), 0)

    def test_a_login_with_no_role_is_told_why_there_is_nothing(self):
        user = User.objects.create_user("newcomer", password=PASSWORD)
        page = self.sign_in(user)
        expect(page.get_by_text("Your account has no role yet")).to_be_visible()
        expect(page.locator(".rail-item")).to_have_count(1)  # Home only

    def test_a_session_that_ends_mid_search_goes_back_to_sign_in(self):
        page = self.sign_in(self.person("AR Manager"), "/app/sales/invoices")
        expect(self.rows()).to_have_count(4)
        self.context.clear_cookies()
        page.locator("input[type=search]").fill("bolt")
        page.wait_for_url("**/accounts/login/**")
        self.assertIn("next=%2Fapp%2Fsales%2Finvoices", page.url)

    def test_signing_out(self):
        page = self.sign_in(self.person("AR Manager"))
        page.locator(".avatar").click()
        page.get_by_role("menuitem", name="Sign out").click()
        page.wait_for_url("**/accounts/login/**")
        page.goto(f"{self.live_server_url}/app/")
        page.wait_for_url("**/accounts/login/**")

    def test_an_unknown_screen_says_so(self):
        page = self.sign_in(self.person("AR Manager"), "/app/nowhere")
        expect(page.get_by_role("heading", name="No such screen")).to_be_visible()
