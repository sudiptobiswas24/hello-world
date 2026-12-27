"""
Schedule II in the browser, as the people who do it (apps/assets/tests_schedule_ii.py has the figures by hand):
the controller dates a category's life and takes it back, splits a part off a machine still in its crate and
rejoins it; the bookkeeper keys in a double shift from the shift register and takes it back, and may split
nothing; the controller charges the year and reads it in the schedule for the notes.
"""

import datetime
import re
from decimal import Decimal

from django.contrib.staticfiles.testing import StaticLiveServerTestCase

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.assets.models import FixedAsset
from apps.assets.schedule_ii import EXTRA_SHIFT, CategoryLife, ShiftWorking, UsefulLife
from apps.assets.tests_schedule_ii import ScheduleIIFixture

from .tests_browser import BrowserMixin
from .tests_browser_excel import downloaded

D = datetime.date


def panel(page, title):
    return page.locator("section.related").filter(has=page.get_by_role("heading", name=title, exact=True))


class ScheduleIIInTheBrowserTests(BrowserMixin, ScheduleIIFixture, StaticLiveServerTestCase):
    def test_the_controller_dates_a_life_and_splits_a_part_off_and_back(self):
        line = self.capitalised("100000", D(2026, 4, 1), "5000", name="Extrusion line")
        page = self.sign_in(self.person("Controller"), f"/app/accounts/asset-categories/{self.category.pk}")
        lives = panel(page, "Useful lives")
        expect(lives.locator("tbody tr")).to_have_count(1)
        page.get_by_role("button", name="Add a life").click()
        form = page.get_by_role("form", name="Add a life")
        form.get_by_label("From the first of").fill("2027-05-01")
        form.get_by_label("Months").fill("120")
        form.get_by_label("Why it differs from Part C").fill("Three shifts since May: the dies wear out")
        form.get_by_role("button", name="Add a life").click()
        expect(lives.locator("tbody tr")).to_have_count(2)
        # Beside Part C's 180 months for the class on that day.
        expect(lives.locator("tbody tr", has_text="Three shifts")).to_contain_text("180")
        self.assertEqual(CategoryLife.objects.get(applies_from=D(2027, 5, 1)).life_months, 120)
        lives.locator("tbody tr", has_text="Three shifts").get_by_role("button", name="Remove the line").click()
        expect(lives.locator("tbody tr")).to_have_count(1)
        self.assertFalse(CategoryLife.objects.filter(applies_from=D(2027, 5, 1)).exists())

        # Part C's own lives: a life the law changes is a new row from its day, and the row taken back goes.
        page.goto(f"{self.live_server_url}/app/accounts/useful-lives")
        page.locator("tbody tr", has_text="IV(i)(a)").click()
        expect(page.get_by_role("heading", name=re.compile(r"IV\(i\)\(a\) · Plant and machinery"))).to_be_visible()
        part_c = panel(page, "Lives")
        expect(part_c.locator("tbody tr")).to_have_count(1)
        page.get_by_role("button", name="Add a life").click()
        form = page.get_by_role("form", name="Add a life")
        form.get_by_label("From", exact=True).fill("2027-06-01")
        form.get_by_label("Years", exact=True).fill("20")
        form.get_by_label("Source").fill("A notification, for the test")
        form.get_by_role("button", name="Add a life").click()
        expect(part_c.locator("tbody tr")).to_have_count(2)
        self.assertEqual(UsefulLife.objects.get(applies_from=D(2027, 6, 1)).life_years, 20)
        part_c.locator("tbody tr", has_text="for the test").get_by_role("button", name="Remove the line").click()
        expect(part_c.locator("tbody tr")).to_have_count(1)
        self.assertFalse(UsefulLife.objects.filter(applies_from=D(2027, 6, 1)).exists())

        page.goto(f"{self.live_server_url}/app/accounts/assets/{line.pk}")
        expect(page.get_by_role("heading", name=re.compile("Extrusion line"))).to_be_visible()
        page.get_by_role("button", name="Split off a component").click()
        form = page.get_by_role("form", name="Split off a component")
        form.get_by_label("Part").fill("Screw and barrel")
        form.get_by_label("Its cost").fill("20000")
        form.get_by_label("Its life (months)").fill("60")
        form.get_by_role("button", name="Split off a component").click()
        # The part's own page: its heading names it, which the machine's never does.
        expect(page.get_by_role("heading", name=re.compile("Screw and barrel"))).to_be_visible()
        part = FixedAsset.objects.get(name="Screw and barrel")
        self.assertEqual((part.parent, part.cost, part.salvage_value), (line, Decimal("20000.00"), Decimal("1000.00")))
        expect(page.get_by_label("Residual value", exact=True)).to_have_value(re.compile(r"^1,?000(\.00)?$"))
        # It stands on its machine's capitalisation, so its machine is shown, not offered for change (the review's
        # p3: cleared here, its own undo reversed the machine's whole entry).
        expect(page.get_by_label("Component of", exact=True)).to_have_js_property("tagName", "OUTPUT")
        # Nor is its capitalisation offered for undoing: it is the machine's, undone with the machine (O905).
        expect(page.get_by_role("button", name="Undo the capitalisation")).to_have_count(0)

        # Rejoined from its machine's page, where the part is listed: the part is gone, its cost back on the machine.
        page.goto(f"{self.live_server_url}/app/accounts/assets/{line.pk}")
        expect(page.get_by_role("heading", name=re.compile("Extrusion line"))).to_be_visible()
        parts = panel(page, "Components")
        parts.locator("tbody tr", has_text="Screw and barrel").get_by_role("button", name="Rejoin").click()
        expect(parts).to_contain_text("None yet")
        page.reload()
        expect(page.get_by_role("heading", name=re.compile("Extrusion line"))).to_be_visible()
        expect(page.get_by_label("Cost", exact=True)).to_have_value(re.compile(r"^1,?00,?000(\.00)?$"))
        expect(page.get_by_role("button", name="Undo the capitalisation")).to_be_visible()
        line.refresh_from_db()
        self.assertEqual((line.cost, FixedAsset.objects.filter(name="Screw and barrel").exists()),
                         (Decimal("100000.00"), False))
        self.assertEqual(self.problems, [])

    def test_the_bookkeeper_keys_in_a_double_shift_and_the_year_shows_it(self):
        asset = self.in_service("120000", D(2026, 4, 15), "6000", name="S1 looms' tape line")
        asset.depreciate(through=D(2026, 12, 31))
        crated = self.capitalised("30000", D(2026, 4, 1), "1500", name="Crated winder")

        keeper = self.sign_in(self.person("Bookkeeper"), f"/app/accounts/assets/{crated.pk}")
        expect(keeper.get_by_role("heading", name=re.compile("Crated winder"))).to_be_visible()
        expect(keeper.get_by_role("button", name="Split off a component")).to_have_count(0)

        keeper.goto(f"{self.live_server_url}/app/accounts/assets/{asset.pk}")
        shifts = panel(keeper, "Shift working")
        expect(shifts).to_contain_text("None yet")

        def key_in():
            keeper.get_by_role("button", name="Add days worked in shifts").click()
            form = keeper.get_by_role("form", name="Add days worked in shifts")
            form.get_by_label("From", exact=True).fill("2027-01-21")
            form.get_by_label("To", exact=True).fill("2027-02-20")
            form.get_by_label("Worked").select_option("2")
            form.get_by_label("From the record").fill("Shift register, January")
            form.get_by_role("button", name="Add days worked in shifts").click()
            expect(shifts.locator("tbody tr")).to_have_count(1)

        key_in()
        expect(shifts.locator("tbody tr")).to_contain_text("31")
        shifts.get_by_role("button", name="Remove the line").click()
        expect(shifts).to_contain_text("None yet")
        self.assertFalse(ShiftWorking.objects.exists())
        key_in()
        expect(keeper.get_by_role("button", name="Charge depreciation")).to_have_count(0)

        controller = self.sign_in(self.person("Controller"), f"/app/accounts/assets/{asset.pk}", page=self.new_page())
        controller.get_by_role("button", name="Charge depreciation").click()
        form = controller.get_by_role("form", name="Charge depreciation")
        form.get_by_label("Through").fill("2027-03-31")
        form.get_by_role("button", name="Charge depreciation").click()
        expect(controller.locator(".toast, [role=status]").first).to_contain_text("Depreciation posted")
        # January's 11 days and February's 20 at half again: 112.37 and 226.19.
        self.assertEqual(sorted(asset.depreciation_entries.filter(kind=EXTRA_SHIFT).values_list("amount", flat=True)),
                         [Decimal("112.37"), Decimal("226.19")])
        charged = panel(controller, "Depreciation charged")
        expect(charged.locator("tbody tr", has_text="Extra shift")).to_have_count(2)
        expect(charged).to_contain_text("226.19")

        controller.goto(f"{self.live_server_url}/app/accounts/fixed-asset-schedule?start=2026-04-01&end=2027-03-31")
        row = controller.locator("table tbody tr", has_text="Plant and machinery")
        # Added in the year: the tape line at 1,20,000.00 and the winder in its crate at 30,000.00, 1,50,000.00;
        # charged 7,304.44 and 338.56 extra, 7,643.00; net 1,50,000.00 less 7,643.00, 1,42,357.00.
        expect(row).to_contain_text("1,50,000.00")
        expect(row).to_contain_text("7,643.00")
        expect(row).to_contain_text("1,42,357.00")
        expect(controller.locator("section.notes")).to_contain_text("Straight line, Schedule II, 180 months")
        # The same figures as a workbook for the auditors.
        name, book = downloaded(self, controller)
        self.assertEqual(name, "fixed-asset-schedule.xlsx")
        header, *rows, foot = book["Fixed asset schedule"]
        labels = [value for value, _ in header]
        self.assertEqual(labels[:3], ["Category", "Gross, opening", "Additions"])
        (plant,) = [cells for cells in rows if cells[0][0] == "Plant and machinery"]
        self.assertEqual(plant[labels.index("Additions")], (Decimal("150000.00"), "#,##0.00"))
        self.assertEqual((plant[labels.index("For the period")][0], plant[labels.index("Net, closing")][0]),
                         (Decimal("7643.00"), Decimal("142357.00")))
        self.assertEqual(foot[0][0], "Total")
        self.assertEqual(self.problems, [])
