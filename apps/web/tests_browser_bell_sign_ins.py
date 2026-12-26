"""
The notification centre and sign-in history, each driven in the browser by the people who use it.

- The bell counts what the person has not read; opening one goes where it is about and marks it read; the list
  marks one unread again, all read, and puts one away. Another person's bell counts only their own.
- A failed sign-in, a sign-in and a sign-out are in the person's own history, with the address and the browser;
  the login keeper (HR Admin) reads everyone's and narrows it to the failures.
Scenario table: /home/user/work/calc_w2-plat/scenarios_345.py.
"""

import re

from django.contrib.auth.models import Group, User

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from .tests_browser import PASSWORD, BrowserTestCase
from .tests_browser_shared_views import answered

UNREAD = "/api/core/notifications/unread/"


class NotificationsInTheBrowserTests(BrowserTestCase):
    def test_the_bell_counts_opens_and_the_list_marks_and_puts_away(self):
        from apps.core.notifications import Notification, notify

        asha = self.person("AR Manager")
        ravi = User.objects.create_user("ravi", password=PASSWORD, first_name="Ravi")
        ravi.groups.add(Group.objects.get(name="AR Manager"))
        notify(asha, "Licences to renew: 1", "/settings/licences")
        notify(asha, "Posted invoices to look at: 3", "/sales/invoices?posted=true", key="check:posted")
        notify(ravi, "For Ravi alone", "")

        page = self.sign_in(asha, "/app/")
        bell = page.get_by_role("button", name=re.compile(r"^Notifications"))
        expect(bell).to_have_accessible_name("Notifications, 2 unread")
        bell.click()
        panel = page.get_by_role("dialog", name="Notifications")
        expect(panel.get_by_role("listitem")).to_have_count(2)
        expect(panel).not_to_contain_text("For Ravi alone")
        panel.get_by_role("button", name="Posted invoices to look at: 3").click()
        page.wait_for_url(re.compile(r"/app/sales/invoices\?posted=true$"))
        expect(bell).to_have_accessible_name("Notifications, 1 unread")
        self.assertIsNotNone(Notification.objects.get(key="check:posted").read_at)

        bell.click()
        page.get_by_role("dialog", name="Notifications").get_by_role("link", name="Every notification").click()
        page.wait_for_url(re.compile(r"/app/notifications$"))
        read = page.get_by_role("listitem", name="Read: Posted invoices to look at: 3")
        unread = page.get_by_role("listitem", name="Unread: Licences to renew: 1")
        expect(read).to_be_visible()
        expect(unread).to_be_visible()
        # The reverse of reading: marked unread again, the bell counts it again.
        read.get_by_role("button", name="Mark unread").click()
        self.toast(page, "Marked unread")
        expect(bell).to_have_accessible_name("Notifications, 2 unread")
        page.get_by_role("button", name="Mark all read").click()
        self.toast(page, "Every notification marked read")
        expect(bell).to_have_accessible_name("Notifications")
        expect(page.get_by_role("listitem", name=re.compile(r"^Unread"))).to_have_count(0)
        page.get_by_role("listitem", name="Read: Licences to renew: 1").get_by_role("button", name="Put away").click()
        self.toast(page, "Put away")
        expect(page.locator("ul.notices > li")).to_have_count(1)
        self.assertEqual(list(Notification.objects.filter(user=asha).values_list("text", flat=True)),
                         ["Posted invoices to look at: 3"])

        # Ravi's bell counts his own, untouched by what Asha read.
        theirs = self.new_page()
        count = answered(theirs, UNREAD, lambda: self.sign_in(ravi, "/app/", page=theirs))
        self.assertEqual(count, {"count": 1})
        expect(theirs.get_by_role("button", name=re.compile(r"^Notifications"))).to_have_accessible_name(
            "Notifications, 1 unread")
        self.assertEqual(self.problems, [])


class OlderNotificationsTests(BrowserTestCase):
    def test_older_notifications_are_a_page_further_on(self):
        """O859: the list read the newest 200 alone; past them, older notifications could not be reached."""
        import datetime

        from django.utils import timezone

        from apps.core.notifications import Notification, notify

        asha = self.person("AR Manager")
        start = timezone.now() - datetime.timedelta(days=60)
        for n in range(1, 61):
            made = notify(asha, f"Morning {n:02d}")[0]
            Notification.objects.filter(pk=made.pk).update(created_at=start + datetime.timedelta(days=n),
                                                           read_at=start + datetime.timedelta(days=n, hours=1))
        page = self.sign_in(asha, "/app/notifications")
        expect(page.get_by_text("1–50 of 60")).to_be_visible()
        expect(page.get_by_role("listitem", name="Read: Morning 60")).to_be_visible()
        expect(page.get_by_role("listitem", name="Read: Morning 10")).to_have_count(0)
        page.get_by_role("button", name="Older").click()
        expect(page.get_by_text("51–60 of 60")).to_be_visible()
        expect(page.get_by_role("listitem", name="Read: Morning 01")).to_be_visible()
        expect(page.locator("ul.notices > li")).to_have_count(10)
        expect(page.get_by_role("button", name="Older")).to_be_disabled()
        page.get_by_role("button", name="Newer").click()
        expect(page.get_by_text("1–50 of 60")).to_be_visible()
        expect(page.get_by_role("listitem", name="Read: Morning 60")).to_be_visible()
        self.assertEqual(self.problems, [])


class SignInsInTheBrowserTests(BrowserTestCase):
    def test_each_reads_their_own_and_the_login_keeper_everyones(self):
        from apps.core.sign_ins import SignInEvent

        rep = self.person("Sales Rep")
        page = self.page
        page.goto(f"{self.live_server_url}/app/")
        page.fill("#id_username", rep.username)
        page.fill("#id_password", "not the password")
        page.click("button[type=submit]")
        expect(page.locator("#id_username")).to_be_visible()
        self.sign_in(rep, "/app/")
        page.locator("button.avatar").click()
        page.get_by_role("menuitem", name="My sign-ins").click()
        page.wait_for_url(re.compile(r"/app/sign-ins$"))
        expect(page.get_by_text("1–2 of 2")).to_be_visible()
        rows = page.locator(".list table tbody tr")
        expect(rows.nth(0)).to_contain_text("Signed in")
        expect(rows.nth(0)).to_contain_text("Password")
        expect(rows.nth(0)).to_contain_text("127.0.0.1")
        expect(rows.nth(1)).to_contain_text("Failed")
        expect(rows.nth(1)).to_contain_text("Wrong password")
        device = SignInEvent.objects.filter(user=rep).first().device
        self.assertIn("Mozilla", device)
        # Signing out is kept too; the next sign-in reads it.
        page.locator("button.avatar").click()
        page.get_by_role("menuitem", name="Sign out").click()
        expect(page.locator("#id_username")).to_be_visible()
        self.sign_in(rep, "/app/sign-ins")
        expect(page.get_by_text("1–4 of 4")).to_be_visible()
        expect(page.locator(".list table tbody tr").nth(1)).to_contain_text("Signed out")
        # Not everyone's: the rep is offered no log of everyone, shown or folded into a menu.
        expect(self.links(page, "Sign-ins")).to_have_count(0)

        keeper = self.new_page()
        hr = self.person("HR Admin")
        self.sign_in(hr, "/app/settings/sign-ins", page=keeper)
        expect(keeper.get_by_role("heading", name="Sign-ins")).to_be_visible()
        # The rep's four and the keeper's own two: the password with its code asked, then the code.
        expect(keeper.get_by_text("1–6 of 6")).to_be_visible()
        keeper.get_by_role("button", name="Failed", exact=True).click()
        expect(keeper.get_by_text("1–1 of 1")).to_be_visible()
        failed = keeper.locator(".list table tbody tr").first
        expect(failed).to_contain_text(rep.username)
        expect(failed).to_contain_text("Wrong password")
        self.assertEqual(self.problems, [])
