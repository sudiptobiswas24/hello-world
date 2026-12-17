"""
The office screens on a phone.

Many staff open the office from outside the plant on a phone (RUNBOOK.md,
"Reached from outside the plant"). At a phone's width a table was scrolled
sideways in its box: a rep's order list showed the number, the customer and
the date, and the total was off the screen, as were the amount of an
order's lines and a ledger's debits, credits and balance. A table of four
columns or more is drawn one card a row there now, each cell under its
column's name, read from the table's own header (frontend/src/lib/
cellLabels.ts), so the tables written by hand have it as well as the
shared list.
"""

from django.contrib.staticfiles.testing import StaticLiveServerTestCase
from playwright.sync_api import expect

from apps.inventory.models import Item
from apps.planning.tests_mrp import PlanningTestCase

from .tests_browser import BrowserMixin, BrowserTestCase

PHONE = {"width": 390, "height": 844}


class OfficeScreensOnAPhoneTests(BrowserTestCase):
    def on_the_phone(self, role, path, page=None):
        page = self.sign_in(self.person(role), "/app/", page=page)
        page.set_viewport_size(PHONE)
        page.goto(f"{self.live_server_url}/app{path}")
        return page

    def on_screen(self, cell, text):
        """`cell` says `text` and lies inside the phone's width, nothing scrolled."""
        expect(cell).to_have_text(text)
        box = cell.bounding_box()
        self.assertGreaterEqual(box["x"], 0)
        self.assertLessEqual(box["x"] + box["width"], PHONE["width"])

    def test_a_rep_reads_an_order_and_its_lines_without_scrolling_sideways(self):
        self.make_order(quantity="10", price="100")
        page = self.on_the_phone("Sales Rep", "/sales/orders")
        self.on_screen(self.rows().first.locator("td[data-label='Total']"), "1,000.00")
        self.on_screen(self.rows().first.locator("td[data-label='Dispatched']"), "Not started")
        self.assertEqual(self.sideways(page), 0)
        # Sorting is kept: the header shows its sort buttons alone.
        expect(page.get_by_role("button", name="Date")).to_be_visible()

        self.rows().first.locator("td").first.click()
        amount = page.locator(".lines td[data-label='Amount']").first
        self.on_screen(amount, "1,000.00")
        self.on_screen(page.locator(".lines td[data-label='Quantity']").first, "10")
        self.assertEqual(self.sideways(page), 0)

        # On a desk it is a table again: the amount sits in its column, on the item's line.
        page.set_viewport_size({"width": 1366, "height": 860})
        expect(page.locator(".lines thead th", has_text="Amount")).to_be_visible()
        # Both read in one frame and waited for. Read in two calls, the layout still settling after the resize moved
        # between them, and on a loaded machine the amount read 62 pixels below the item (g131's ist lane): the
        # machine's speed decided the test. This fails only if the amount never comes to sit on the item's line.
        page.wait_for_function("""() => {
            const amount = document.querySelector(".lines td[data-label='Amount']");
            const item = document.querySelector(".lines td.line-what");
            return Boolean(amount && item)
                && Math.abs(amount.getBoundingClientRect().top - item.getBoundingClientRect().top) <= 2;
        }""", timeout=10000)

    def test_the_books_read_a_ledger_on_a_phone(self):
        order = self.make_order(quantity="10", price="100")
        self.ship(order, "10")
        self.allocate(self.receipt("600"), self.bill(order), "600")
        page = self.on_the_phone("Bookkeeper", f"/accounts/chart/{self.bank.pk}")
        # The ledger's table is written by hand (modules/accounts/Ledger.tsx), not the shared list.
        line = page.locator("tbody tr:not(.skeleton)").first
        self.on_screen(line.locator("td[data-label='Debit']"), "600.00")
        self.on_screen(line.locator("td[data-label='Balance']"), "600.00")
        # The pager's Older ran out of its 32-pixel button and 16 pixels past the phone's edge, on a desk too.
        self.assertEqual(self.sideways(page), 0)
        for name in ("Newer", "Older"):
            self.assertEqual(page.get_by_role("button", name=name).evaluate("b => b.scrollWidth - b.clientWidth"), 0)

    def test_a_board_and_a_long_count_stay_inside_a_phone(self):
        # The board's columns stand side by side and scroll in the board's own box: they ran the screen sideways.
        page = self.on_the_phone("AR Manager", "/sales/board")
        board = page.locator(".board")
        expect(board.get_by_role("region", name="Qualified")).to_be_visible()
        self.assertEqual(self.sideways(page), 0)
        self.assertGreater(board.evaluate("b => b.scrollWidth - b.clientWidth"), 0)
        # An empty list's count and its arrows wrap: they were two pixels wider than the phone.
        page = self.on_the_phone("Stores Manager", "/stores/customer-material", page=self.new_page())
        expect(page.locator(".pager .count")).to_have_text("No customer material receipts")
        self.assertEqual(self.sideways(page), 0)


class StockOnAPhoneTests(BrowserMixin, PlanningTestCase, StaticLiveServerTestCase):
    def test_the_store_reads_stock_on_hand_on_a_phone(self):
        # Three columns stay a table on a phone; an item's code and name ran it past the edge until its words wrapped.
        Item.objects.filter(pk=self.tape.pk).update(name="PP tape, 1000 denier, natural, UV stabilised, for cement sacks")
        self.stock(self.tape, "2000")
        page = self.sign_in(self.login_for("Warehouse Staff"), "/app/")
        page.set_viewport_size(PHONE)
        page.goto(f"{self.live_server_url}/app/stores/on-hand")
        row = page.locator("tbody tr:not(.skeleton)", has_text="TAPE-1000")
        expect(row).to_contain_text("2,000")
        table = page.locator("main table").first
        self.assertFalse(table.evaluate("t => t.hasAttribute('data-cards')"))
        self.assertEqual(page.locator("main .table-wrap").first.evaluate("w => w.scrollWidth - w.clientWidth"), 0)
        self.assertEqual(self.sideways(page), 0)
