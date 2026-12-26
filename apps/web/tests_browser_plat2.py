"""
Part 2 of the platform's wave, each driven in the browser by the people who do the work:

- A person chooses Hindi from their own menu: the shell speaks it (the rail, the menu, the list's buttons, the help's
  frame), it is kept on the server for them alone, so a second browser opens in it, and English is chosen back.
- Help opens from the top bar on the screen on show: the registry entry's what-this-is and steps where written (every
  Settings screen), what every list does where not, New offered only to whoever may make one.
Scenario table: /home/user/work/calc_w2-plat/part2/scenarios.py.
"""

import re

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from .tests_browser import BrowserTestCase


class LanguageInTheBrowserTests(BrowserTestCase):
    def test_a_person_chooses_hindi_the_shell_speaks_it_everywhere_they_sign_in_and_back(self):
        from apps.core.preferences import language_of

        controller = self.person("Controller")
        rep = self.person("Sales Rep")
        page = self.sign_in(controller, "/app/settings/company")
        rail = page.locator("nav.rail")
        expect(rail).to_contain_text("Settings")
        page.locator("button.avatar").click()
        page.get_by_role("combobox", name="Language").select_option("hi")
        # Drawn again in Hindi: the rail, the top bar's help and the list's own buttons.
        expect(page.get_by_role("navigation", name="मॉड्यूल")).to_contain_text("सेटिंग्स")
        expect(page.get_by_role("button", name="इस स्क्रीन की सहायता")).to_be_visible()
        expect(page.get_by_role("button", name="Excel")).to_be_visible()
        expect(page.get_by_role("button", name="समूह")).to_be_visible()
        self.assertEqual(language_of(controller), "hi")
        # The help's frame is Hindi; the screen's own words stay English for now.
        page.get_by_role("button", name="इस स्क्रीन की सहायता").click()
        help_panel = page.get_by_role("dialog", name="सहायता: Company")
        expect(help_panel.get_by_role("heading", name="चरण")).to_be_visible()
        expect(help_panel).to_contain_text("Who the company is")
        help_panel.get_by_role("button", name="बंद करें").click()
        expect(help_panel).to_have_count(0)

        # Kept on the server: another browser opens in Hindi at once.
        other = self.new_page()
        self.sign_in(controller, "/app/", page=other)
        expect(other.get_by_role("navigation", name="मॉड्यूल")).to_contain_text("सेटिंग्स")
        other.locator("button.avatar").click()
        expect(other.get_by_role("menuitem", name="साइन आउट")).to_be_visible()

        # A colleague's shell is untouched.
        theirs = self.new_page()
        self.sign_in(rep, "/app/", page=theirs)
        expect(theirs.get_by_role("navigation", name="Modules")).to_contain_text("Sales")

        # The reverse: English chosen back.
        page.locator("button.avatar").click()
        page.get_by_role("combobox", name="भाषा").select_option("en")
        expect(page.get_by_role("navigation", name="Modules")).to_contain_text("Settings")
        page.locator("button.avatar").click()
        expect(page.get_by_role("menuitem", name="Sign out")).to_be_visible()
        self.assertEqual(language_of(controller), "en")
        self.assertEqual(self.problems, [])


class HelpInTheBrowserTests(BrowserTestCase):
    def test_help_opens_on_the_screen_on_show_written_or_what_every_list_does(self):
        controller = self.person("Controller")
        page = self.sign_in(controller, "/app/settings/currencies")
        page.get_by_role("button", name="Help for this screen").click()
        panel = page.get_by_role("dialog", name="Help: Currencies")
        expect(panel).to_contain_text("The currencies documents may be in, and which one the books are kept in")
        expect(panel.get_by_role("listitem")).to_have_count(3)
        page.keyboard.press("Escape")
        expect(panel).to_have_count(0)
        # A record's own page is its screen's: the same help.
        page.goto(f"{self.live_server_url}/app/settings/company")
        page.get_by_role("button", name="Help for this screen").click()
        expect(page.get_by_role("dialog", name="Help: Company")).to_contain_text(
            "The logo every document prints is kept under Logo and letterhead.")

        # A screen with no help written yet says what every list does, New only to whoever may make one.
        rep = self.person("Sales Rep")
        theirs = self.new_page()
        self.sign_in(rep, "/app/sales/orders", page=theirs)
        theirs.get_by_role("button", name="Help for this screen").click()
        written = theirs.get_by_role("dialog", name="Help: Orders")
        expect(written).to_contain_text("No help has been written for this screen yet")
        expect(written).to_contain_text("New makes one.")
        # The auditor reads every order and makes none: the same help without New.
        auditor = self.person("Auditor")
        third = self.new_page()
        self.sign_in(auditor, "/app/sales/orders", page=third)
        third.get_by_role("button", name="Help for this screen").click()
        read_only = third.get_by_role("dialog", name="Help: Orders")
        expect(read_only).to_contain_text("Open a row to see the record")
        expect(read_only).not_to_contain_text("New makes one.")
        self.assertEqual(self.problems, [])


class LogoInTheBrowserTests(BrowserTestCase):
    def test_the_controller_uploads_the_logo_every_page_prints_it_and_takes_it_off(self):
        from io import BytesIO

        from PIL import Image

        from apps.core.models import Company

        buffer = BytesIO()
        Image.new("RGB", (300, 120), (200, 30, 30)).save(buffer, format="PNG")
        company = Company.objects.get()
        controller = self.person("Controller")
        page = self.sign_in(controller, "/app/settings/letterhead")
        expect(page.get_by_role("heading", name="Logo and letterhead")).to_be_visible()
        expect(page.get_by_text("No logo: documents print the letterhead alone.")).to_be_visible()
        page.get_by_label("Logo picture").set_input_files(
            {"name": "mark.png", "mimeType": "image/png", "buffer": buffer.getvalue()})
        page.get_by_role("button", name="Upload").click()
        self.toast(page, "Logo kept: every document prints it")
        expect(page.get_by_role("img", name=f"{company.name}'s logo")).to_be_visible()
        expect(page.locator(".logo-facts")).to_contain_text("mark.png: 300 × 120 pixels")
        # The sample page draws one picture: the logo, at the head.
        sample = page.get_by_role("link", name="Print a sample page").get_attribute("href")
        answer = page.request.get(f"{self.live_server_url}{sample}")
        self.assertEqual((answer.status, answer.body().count(b"/Subtype /Image")), (200, 1))

        # A file that is not a picture is refused in words, and the logo stays.
        page.get_by_label("Logo picture").set_input_files(
            {"name": "notes.png", "mimeType": "image/png", "buffer": b"not a picture"})
        page.get_by_role("button", name="Upload").click()
        self.toast(page, "This is not a PNG or JPEG picture.")
        expect(page.get_by_role("img", name=f"{company.name}'s logo")).to_be_visible()
        self.problems.clear()  # the refusal is the point here

        # The reverse: taken off, the sample prints without it.
        with self.answering(page, ""):
            page.get_by_role("button", name="Take the logo off").click()
            self.toast(page, "Logo taken off")
        expect(page.get_by_text("No logo: documents print the letterhead alone.")).to_be_visible()
        answer = page.request.get(f"{self.live_server_url}{sample}")
        self.assertEqual(answer.body().count(b"/Subtype /Image"), 0)
        company.refresh_from_db()
        self.assertIsNone(company.logo_id)
        self.assertEqual(self.problems, [])

    def test_whoever_only_reads_the_company_sees_the_logo_and_cannot_change_it(self):
        auditor = self.person("Auditor")
        page = self.sign_in(auditor, "/app/settings/letterhead")
        expect(page.get_by_role("heading", name="Logo and letterhead")).to_be_visible()
        expect(page.get_by_text("No logo: documents print the letterhead alone.")).to_be_visible()
        expect(page.get_by_label("Logo picture")).to_have_count(0)
        expect(page.get_by_role("button", name="Upload")).to_have_count(0)
        self.assertEqual(self.problems, [])


class BulkInTheBrowserTests(BrowserTestCase):
    """
    Scenario B7 to B9 in calc_w2-plat/part2/scenarios.py: three invoices of 2 March 2026, two drafts and one posted;
    an AR Manager sets the sales rep on all three: two changed, the posted one refused in its own words; the reverse
    sets nothing on the two. An Auditor, who changes no invoice, is offered no checkboxes.
    """

    def setUp(self):
        super().setUp()
        import datetime

        from apps.core.models import Party, PartyRole, PartyRoleAssignment

        self.imran = Party.objects.create(code="E-2", name="Imran")
        PartyRoleAssignment.objects.create(party=self.imran, role=PartyRole.EMPLOYEE)
        day = datetime.date(2026, 3, 2)
        self.drafts = [self.invoice(self.customer, day, "100.00", post=False),
                       self.invoice(self.customer, day, "200.00", post=False)]
        self.posted = self.invoice(self.customer, day, "300.00")

    def test_an_ar_manager_sets_the_rep_on_three_invoices_two_change_the_posted_one_is_refused_and_back(self):
        from apps.core.history import RecordEvent

        manager = self.person("AR Manager")
        page = self.sign_in(manager, "/app/sales/invoices")
        expect(page.get_by_role("row", name=re.compile(self.posted.number))).to_be_visible()
        page.get_by_label("Choose every row on this page").check()
        bar = page.get_by_role("region", name="Set a field on the chosen rows")
        expect(bar).to_contain_text("3 chosen")
        bar.get_by_label("Field to set").select_option(label="Sales rep")
        bar.get_by_label("New value").select_option(label="Imran")
        bar.get_by_role("button", name="Set on 3").click()
        self.toast(page, "2 changed, 1 refused")
        refused = bar.get_by_role("status")
        expect(refused).to_contain_text("Refused, and left as they were:")
        expect(refused).to_contain_text(
            f"{self.posted.number}: This invoice is posted and immutable. Issue a credit note instead.")
        expect(bar).to_contain_text("1 chosen")  # the refused one stays chosen; the changed ones are let go
        for draft in self.drafts:
            draft.refresh_from_db()
            self.assertEqual(draft.sales_rep_id, self.imran.pk)
            line = RecordEvent.objects.filter(object_id=draft.pk, changes__has_key="sales_rep").get()
            self.assertEqual((line.who_id, line.through), (manager.pk, "api: bulk"))
        self.posted.refresh_from_db()
        self.assertIsNone(self.posted.sales_rep_id)

        # The reverse: the two drafts chosen, set to nothing.
        page.get_by_label(f"Choose {self.posted.number}").uncheck()
        expect(bar).to_have_count(0)
        for draft in self.drafts:
            page.get_by_label(f"Choose #{draft.pk}").check()
        expect(bar).to_contain_text("2 chosen")
        bar.get_by_label("Field to set").select_option(label="Sales rep")
        bar.get_by_label("New value").select_option(label="Nothing")
        bar.get_by_role("button", name="Set on 2").click()
        self.toast(page, "2 changed")
        expect(bar).to_have_count(0)
        for draft in self.drafts:
            draft.refresh_from_db()
            self.assertIsNone(draft.sales_rep_id)
        self.assertEqual(self.problems, [])

    def test_an_auditor_who_changes_no_invoice_is_offered_no_checkboxes(self):
        auditor = self.person("Auditor")
        page = self.sign_in(auditor, "/app/sales/invoices")
        expect(page.get_by_role("row", name=re.compile(self.posted.number))).to_be_visible()
        expect(page.get_by_label("Choose every row on this page")).to_have_count(0)
        expect(page.get_by_role("region", name="Set a field on the chosen rows")).to_have_count(0)
        self.assertEqual(self.problems, [])
