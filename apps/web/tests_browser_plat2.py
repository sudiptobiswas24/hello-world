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


class BulkInTurnsTests(BrowserTestCase):
    """
    O865: a choice longer than one request takes (25) is sent in turns, its progress said; where a turn fails, the bar
    says how far it got and that the rest were not tried. 30 draft invoices of 2 March 2026: in two turns, 25 and 5.
    """

    def setUp(self):
        super().setUp()
        import datetime

        day = datetime.date(2026, 3, 2)
        self.drafts = [self.invoice(self.customer, day, "100.00", post=False) for _ in range(30)]

    def choose_all_and_set(self, page, value):
        page.get_by_label("Choose every row on this page").check()
        bar = page.get_by_role("region", name="Set a field on the chosen rows")
        expect(bar).to_contain_text("30 chosen")
        bar.get_by_label("Field to set").select_option(label="Reference")
        bar.get_by_label("New value").fill(value)
        bar.get_by_role("button", name="Set on 30").click()
        return bar

    def test_thirty_rows_go_in_two_turns_and_a_failed_turn_says_how_far_it_got(self):
        from apps.sales.models import Invoice

        manager = self.person("AR Manager")
        page = self.sign_in(manager, "/app/sales/invoices")
        expect(page.get_by_label(f"Choose #{self.drafts[-1].pk}")).to_be_visible()
        turns = []
        page.on("request", lambda request: turns.append(request.post_data_json["ids"])
                if request.method == "POST" and request.url.endswith("/api/web/bulk/") else None)
        bar = self.choose_all_and_set(page, "PO-77")
        self.toast(page, "30 changed")
        expect(bar).to_have_count(0)  # every row changed, and each changed row is let go: the bar goes with them
        self.assertEqual([len(ids) for ids in turns], [25, 5])
        self.assertEqual(Invoice.objects.filter(reference="PO-77").count(), 30)

        # The second turn's answer lost after the server saved its rows (a gateway's timeout): the bar cannot know
        # what the turn did, so it says those 5 may have changed and to reload. Said to stand as they were, as before
        # O939, it was wrong: all 30 changed.
        page.reload()
        expect(page.get_by_label(f"Choose #{self.drafts[-1].pk}")).to_be_visible()
        seen = []

        def lose_the_seconds_answer(route):
            seen.append(route.request)
            if len(seen) == 2:
                route.fetch()  # the server does the turn
                route.abort("timedout")  # and its answer never arrives
            else:
                route.continue_()

        page.route("**/api/web/bulk/", lambda route: lose_the_seconds_answer(route) if route.request.method == "POST"
                   else route.continue_())
        bar = self.choose_all_and_set(page, "PO-78")
        expect(bar.get_by_text("Stopped after 25 of 30: the next 5 had no answer and may have changed; reload the list "
                               "to see which. Any after them were not tried.")).to_be_visible()
        self.assertEqual(Invoice.objects.filter(reference="PO-78").count(), 30)
        page.unroute("**/api/web/bulk/")

        # The second turn refused whole (a 400, answered before any of its rows is touched): those 5 stand as they were.
        page.reload()
        expect(page.get_by_label(f"Choose #{self.drafts[-1].pk}")).to_be_visible()
        seen.clear()

        def refuse_the_second(route):
            seen.append(route.request)
            if len(seen) == 2:
                route.fulfill(status=400, content_type="application/json", body='{"detail": "Refused by the test."}')
            else:
                route.continue_()

        page.route("**/api/web/bulk/", lambda route: refuse_the_second(route) if route.request.method == "POST"
                   else route.continue_())
        bar = self.choose_all_and_set(page, "PO-79")
        expect(bar.get_by_text("Stopped after 25 of 30: the rest were not tried, and stand as they were.")).to_be_visible()
        self.assertEqual(Invoice.objects.filter(reference="PO-79").count(), 25)
        self.assertEqual(Invoice.objects.filter(reference="PO-78").count(), 5)
        self.problems.clear()  # the lost answer and the refusal are this test's own doing


class RulesInTheBrowserTests(BrowserTestCase):
    """
    Scenario R17 in calc_w2-plat/part2/scenarios.py: the Controller sets up a rule on screen (an invoice posted at
    250.00 or more tells the AR Managers); an AR Manager posts invoices of 100.00 and 300.00 from their screens and is
    told of the second alone; the Controller switches the rule off and a third, of 400.00, tells nobody. The rule's
    page lists what it did. An AR Manager is offered no rules screen.
    """

    def setUp(self):
        super().setUp()
        import datetime

        day = datetime.date(2026, 3, 2)
        self.small, self.big, self.later = (self.invoice(self.customer, day, price, post=False)
                                            for price in ("100.00", "300.00", "400.00"))

    def tearDown(self):
        super().tearDown()
        from apps.core import rules

        # The rules made here go with the test's tables: none is watched now (rules.SEEN_FOR).
        rules.forget_watched(known=set())

    def post_from_its_screen(self, page, invoice):
        page.goto(f"{self.live_server_url}/app/sales/invoices/{invoice.pk}")
        page.get_by_role("button", name="Post").click()
        self.toast(page, "posted")  # the number is given as it posts: read once the screen says so
        invoice.refresh_from_db()
        self.toast(page, f"{invoice.number} posted")

    def test_the_controller_sets_a_rule_up_it_tells_the_ar_manager_once_and_switched_off_tells_nobody(self):
        from apps.core.notifications import Notification
        from apps.core.rules import Rule, RuleRun

        controller = self.person("Controller")
        page = self.sign_in(controller, "/app/settings/rules")
        page.get_by_role("link", name="New").click()
        page.get_by_label("Name", exact=True).fill("Big invoices to the AR Managers")
        page.get_by_label("Watches").select_option(label="Invoice (sales)")
        page.get_by_label("When it").select_option(label="Is posted")
        page.get_by_label("Then").select_option(label="Tell a role")
        page.get_by_label("Tell the role").select_option(label="AR Manager")
        page.get_by_label("Saying").fill("An invoice of 250.00 or more is posted")
        page.get_by_label("On", exact=True).check()
        page.get_by_role("button", name="Create").click()
        expect(page.get_by_role("heading", name="Big invoices to the AR Managers")).to_be_visible()
        conditions = page.get_by_role("region", name="Conditions")
        conditions.get_by_label("Condition field").select_option(label="Posted total")
        conditions.get_by_label("Compared").select_option(label="is at least")
        conditions.get_by_label("Condition value").fill("250.00")
        conditions.get_by_role("button", name="Add the condition").click()
        self.toast(page, "Condition added")
        expect(conditions).to_contain_text("Posted total is at least 250.00")
        rule = Rule.objects.get()
        self.assertEqual((rule.active, rule.conditions), (True, [{"field": "posted_total", "op": "at_least",
                                                                    "value": "250.00"}]))

        manager = self.person("AR Manager")
        theirs = self.new_page()
        self.sign_in(manager, "/app/sales/invoices", page=theirs)
        self.post_from_its_screen(theirs, self.small)
        self.post_from_its_screen(theirs, self.big)
        self.big.refresh_from_db()
        told = Notification.objects.filter(user=manager)
        self.assertEqual([row.text for row in told], [f"An invoice of 250.00 or more is posted: {self.big}"])
        theirs.reload()
        theirs.get_by_role("button", name="Notifications, 1 unread").click()
        bell = theirs.get_by_role("dialog", name="Notifications")
        expect(bell).to_contain_text("An invoice of 250.00 or more is posted")
        # Opened, it goes to the invoice's own screen (review F5: /open/sales.invoice/<id> through the registry).
        bell.get_by_text("An invoice of 250.00 or more is posted").click()
        theirs.wait_for_url(f"**/app/sales/invoices/{self.big.pk}")
        expect(theirs.get_by_role("heading", name=re.compile(re.escape(self.big.number)))).to_be_visible()

        # What it did, on its own page.
        page.reload()
        done = page.locator("section.related").filter(has=page.get_by_role("heading", name="What it did", exact=True))
        expect(done.get_by_role("row")).to_have_count(2)  # its heading and the one run
        expect(done).to_contain_text("Told 1 in AR Manager")

        # The reverse: switched off, a third posting tells nobody.
        page.get_by_label("On", exact=True).uncheck()
        page.get_by_role("button", name="Save").click()
        self.toast(page, "Saved")
        self.post_from_its_screen(theirs, self.later)
        self.assertEqual(Notification.objects.filter(user=manager).count(), 1)
        self.assertEqual(RuleRun.objects.filter(rule=rule).count(), 1)
        self.assertEqual(self.problems, [])

    def test_an_ar_manager_is_offered_no_rules(self):
        manager = self.person("AR Manager")
        page = self.sign_in(manager, "/app/sales/invoices")
        expect(page.get_by_role("row", name=re.compile(r"100\.00"))).to_be_visible()
        expect(self.links(page, "Rules")).to_have_count(0)
        # Typed into the address bar anyway: the server refuses it.
        page.goto(f"{self.live_server_url}/app/settings/rules")
        expect(page.get_by_role("heading", name="Not allowed")).to_be_visible()
        self.problems.clear()  # the refusal is the point here


class ApprovalStagesInTheBrowserTests(BrowserTestCase):
    """
    Scenarios S7 to S11 in calc_w2-plat/part2/scenarios.py, on screen: the Controller sets up two stages for sales
    orders (a Sales Manager for every order that needs approval, then an AR Manager from 5,00,000.00); order B, 50,000
    at 12.00 = 6,00,000.00, is approved by a Sales Manager and then by an AR Manager, each from the order's own
    screen. Switched off, stage 2 is asked of no new order, and stage 1, which has no amount, brings nothing into
    approval by itself: a new order of 6,00,000.00 that breaches nothing is confirmed from its screen at once (review
    F3). A Sales Manager is offered no stages screen.
    """

    def tearDown(self):
        super().tearDown()
        from apps.core import approval_stages

        # The stages made here go with the test's tables: no kind is staged now (approval_stages._STAGED).
        approval_stages.forget_staged(known=set())

    def draft(self, quantity):
        import datetime
        from decimal import Decimal

        from apps.sales.models import SalesOrder, SalesOrderLine

        order = SalesOrder.objects.create(customer=self.customer, order_date=datetime.date(2026, 3, 2), currency=self.usd)
        SalesOrderLine.objects.create(order=order, item=self.item, uom=self.uom, quantity=Decimal(quantity),
                                      unit_price=Decimal("12.00"), revenue_account=self.revenue)
        return order

    def add_stage(self, page, sequence, name, role, from_amount=""):
        page.goto(f"{self.live_server_url}/app/settings/approval-stages/new")
        page.get_by_label("Document").select_option(label="Sales order (sales)")
        page.get_by_label("Stage", exact=True).fill(str(sequence))
        page.get_by_label("Name", exact=True).fill(name)
        page.get_by_label("Approved by").select_option(label=role)
        if from_amount:
            page.get_by_label("From", exact=True).fill(from_amount)
        page.get_by_role("button", name="Create").click()
        expect(page.get_by_role("heading", name=f"Sales order · stage {sequence}")).to_be_visible()

    def test_two_stages_set_up_on_screen_each_approved_by_its_role_and_one_switched_off(self):
        from decimal import Decimal

        from apps.sales.models import SalesOrder

        order = self.draft("50000")
        controller = self.person("Controller")
        page = self.sign_in(controller, "/app/settings/approval-stages")
        self.add_stage(page, 1, "Sales head", "Sales Manager")
        self.add_stage(page, 2, "Credit", "AR Manager", "500000")
        page.goto(f"{self.live_server_url}/app/settings/approval-stages")
        expect(page.get_by_role("row", name=re.compile("Credit"))).to_contain_text("5,00,000.00")

        reasons = "Needs approval before it can be confirmed."
        manager = self.person("Sales Manager")
        theirs = self.new_page()
        self.sign_in(manager, f"/app/sales/orders/{order.pk}", page=theirs)
        note = theirs.get_by_text(reasons).locator("..")
        expect(note).to_contain_text("Stage 1, Sales head (Sales Manager): awaits approval.")
        expect(note).to_contain_text("Stage 2, Credit (AR Manager) (from 5,00,000.00 USD): awaits approval.")
        theirs.get_by_role("button", name="Approve").click()
        expect(note).to_contain_text("Stage 1, Sales head (Sales Manager): approved by sales_manager.")
        self.assertIsNone(SalesOrder.objects.get(pk=order.pk).approved_at)

        credit = self.person("AR Manager")
        third = self.new_page()
        self.sign_in(credit, f"/app/sales/orders/{order.pk}", page=third)
        expect(third.get_by_text("Stage 2, Credit (AR Manager) (from 5,00,000.00 USD): awaits approval.")).to_be_visible()
        third.get_by_role("button", name="Approve").click()
        expect(third.get_by_text(reasons)).to_have_count(0)
        approved = SalesOrder.objects.get(pk=order.pk)
        self.assertEqual(approved.approved_by, credit)

        # The reverse: stage 2 switched off, a new order of the same value, which breaches nothing, needs no approval:
        # stage 1 has no amount, and is asked only of an order that needs approval otherwise.
        page.goto(f"{self.live_server_url}/app/settings/approval-stages")
        page.get_by_role("row", name=re.compile("Credit")).click()
        page.get_by_label("On", exact=True).uncheck()
        page.get_by_role("button", name="Save").click()
        self.toast(page, "Saved")
        second = self.draft("50000")
        theirs.goto(f"{self.live_server_url}/app/sales/orders/{second.pk}")
        theirs.get_by_role("button", name="Confirm").click()
        self.toast(theirs, "confirmed")
        confirmed = SalesOrder.objects.get(pk=second.pk)
        self.assertEqual((confirmed.status, confirmed.approved_at, confirmed.total_in_base()),
                         ("confirmed", None, Decimal("600000.00")))
        self.assertEqual(self.problems, [])

    def test_a_sales_manager_approves_orders_and_keeps_no_stages(self):
        self.draft("100")
        manager = self.person("Sales Manager")
        page = self.sign_in(manager, "/app/sales/orders")
        expect(page.get_by_role("row", name=re.compile(self.customer.name))).to_be_visible()
        page.goto(f"{self.live_server_url}/app/settings/approval-stages")
        expect(page.get_by_role("heading", name="Not allowed")).to_be_visible()
        self.problems.clear()  # the refusal is the point here
