"""
Money and the books, driven on screen as the people who do it (drive acct0): the day book's window typed in.
"""

import re
from decimal import Decimal

try:
    from playwright.sync_api import expect
except ImportError:  # pragma: no cover - the base class skips, saying why
    expect = None

from apps.accounting.models import Account, JournalEntry, JournalLine

from .tests_browser import BrowserTestCase


class TheDayBooksWindowTests(BrowserTestCase):
    def test_a_window_typed_into_from_and_to_stays_and_shows_its_entries(self):
        """acct0: each box snapped back to today, so no day but today could be read from the screen."""
        revenue = Account.objects.get(code="4000")
        entry = JournalEntry.objects.create(date="2026-05-10", reference="CASH-1", memo="Cash sale banked")
        JournalLine.objects.create(entry=entry, account=self.bank, debit=Decimal("1250.00"))
        JournalLine.objects.create(entry=entry, account=revenue, credit=Decimal("1250.00"))
        entry.post()
        page = self.sign_in(self.person("Controller"), "/app/accounts/day-book?page=2")
        expect(page.locator("footer.pager")).to_contain_text("entries")
        page.get_by_label("From").fill("2026-05-01")
        expect(page).to_have_url(re.compile(r"from=2026-05-01"))
        page.get_by_label("To", exact=True).fill("2026-05-31")
        expect(page).to_have_url(re.compile(r"/accounts/day-book\?from=2026-05-01&to=2026-05-31$"))
        expect(page.get_by_label("From")).to_have_value("2026-05-01")
        expect(page.locator("tbody tr", has_text="CASH-1")).to_contain_text("1,250.00")
        self.assertEqual(self.problems, [])
