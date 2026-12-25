"""
A kept view shared with a role, driven in the browser by the people who use it.

Asha, an AR Manager, keeps the posted invoices as a view shared with the AR Managers; Ravi, one too, picks it
(three of the four invoices) and may not forget it; a Sales Rep is never offered it. Asha stops sharing it (the
reverse) and Ravi no longer has it; she forgets it (the delete). Scenario table:
/home/user/work/calc_w2-plat/scenarios_345.py.
"""

import datetime
import re

from django.contrib.auth.models import Group, User

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from .tests_browser import PASSWORD, BrowserTestCase

SAVED = "/api/core/saved-filters/"


def answered(page, path, act):
    """Do `act` and wait for the GET of `path` it causes; its JSON. What is asserted absent waits on this first."""
    with page.expect_response(lambda response: path in response.url and response.request.method == "GET") as reply:
        act()
    return reply.value.json()


class SharedViewInTheBrowserTests(BrowserTestCase):
    def test_a_view_shared_with_a_role_is_picked_by_its_people_and_unshared_by_its_keeper(self):
        from apps.core.saved_filters import SavedFilter

        for month, price in ((3, "100"), (4, "200"), (5, "300")):
            self.invoice(self.customer, datetime.date(2026, month, 1), price)
        self.invoice(self.customer, datetime.date(2026, 5, 2), "80", post=False)
        asha = self.person("AR Manager")
        ravi = User.objects.create_user("ravi", password=PASSWORD, first_name="Ravi")
        ravi.groups.add(Group.objects.get(name="AR Manager"))
        rep = self.person("Sales Rep")

        page = self.sign_in(asha, "/app/sales/invoices")
        expect(page.get_by_text("1–4 of 4")).to_be_visible()
        page.get_by_role("button", name="Posted", exact=True).click()
        expect(page.get_by_text("1–3 of 3")).to_be_visible()
        narrowing = page.get_by_role("group", name="How the list is narrowed")
        narrowing.get_by_role("button", name="Keep this view").click()
        narrowing.get_by_label("Name of the view").fill("Posted only")
        narrowing.get_by_label("Share with").select_option(label="Everyone in AR Manager")
        narrowing.get_by_role("button", name="Keep", exact=True).click()
        self.toast(page, "View kept and shared with AR Manager")
        expect(narrowing.get_by_role("button", name="★ Posted only")).to_be_visible()
        expect(narrowing).to_contain_text("shared with AR Manager")
        kept = SavedFilter.objects.get()
        self.assertEqual((kept.user, kept.shared_with.name, kept.query), (asha, "AR Manager", {"posted": "true"}))

        theirs = self.new_page()
        self.sign_in(ravi, "/app/sales/invoices", page=theirs)
        expect(theirs.get_by_text("1–4 of 4")).to_be_visible()
        offered = theirs.get_by_role("group", name="How the list is narrowed")
        expect(offered.get_by_role("button", name="☆ Posted only")).to_be_visible()
        expect(offered).to_contain_text("from Asha")
        expect(offered.get_by_role("button", name="Forget the view Posted only")).to_have_count(0)
        expect(offered.get_by_role("button", name="Stop sharing the view Posted only")).to_have_count(0)
        offered.get_by_role("button", name="☆ Posted only").click()
        theirs.wait_for_url(re.compile(r"/sales/invoices\?posted=true$"))
        expect(theirs.get_by_text("1–3 of 3")).to_be_visible()

        # A Sales Rep is in no AR Manager role: the views of this list it is given are none.
        outsider = self.new_page()
        views = answered(outsider, SAVED, lambda: self.sign_in(rep, "/app/sales/invoices", page=outsider))
        self.assertEqual(views, [])
        expect(outsider.get_by_text("1–4 of 4")).to_be_visible()
        expect(outsider.get_by_role("button", name="☆ Posted only")).to_have_count(0)

        # The reverse: Asha stops sharing it, and Ravi no longer has it.
        narrowing.get_by_role("button", name="Stop sharing the view Posted only").click()
        self.toast(page, "View no longer shared")
        expect(narrowing).not_to_contain_text("shared with AR Manager")
        self.assertIsNone(SavedFilter.objects.get().shared_with)
        views = answered(theirs, SAVED, lambda: theirs.goto(f"{self.live_server_url}/app/sales/invoices?posted=true"))
        self.assertEqual(views, [])
        expect(theirs.get_by_text("1–3 of 3")).to_be_visible()
        expect(theirs.get_by_role("button", name="☆ Posted only")).to_have_count(0)

        # The delete: she forgets it.
        narrowing.get_by_role("button", name="Forget the view Posted only").click()
        self.toast(page, "View forgotten")
        expect(page.get_by_role("button", name="★ Posted only")).to_have_count(0)
        self.assertFalse(SavedFilter.objects.exists())
        self.assertEqual(self.problems, [])
