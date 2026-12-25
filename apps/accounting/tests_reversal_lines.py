"""
Every reversal's lines say they take something back (drive acct8, and its review): an accrual's automatic reversal
and a restatement's void wrote their own lines, each copying the description it took back, so on the ledger they
read exactly as the entry they reversed, the other way. Words worked in calc_w1g-acct/item1_reversal_words.py.
"""

import datetime
import pathlib
import re
from decimal import Decimal
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase, TestCase

from apps.accounting.accruals import post_due_reversals

from .models import Account, AccountType, JournalEntry, JournalLine
from .restatement import Restatement
from .tests_restatement import YEAR_END, RestatementTestCase

DEC31 = datetime.date(2026, 12, 31)
JAN1 = datetime.date(2027, 1, 1)


class AnAccrualsAutomaticReversalTests(TestCase):
    def test_its_lines_say_they_are_its_reversal(self):
        expense = Account.objects.create(code="6100", name="Audit fees", account_type=AccountType.EXPENSE)
        accrued = Account.objects.create(code="2300", name="Accrued expenses", account_type=AccountType.LIABILITY)
        with mock.patch("django.utils.timezone.localdate", return_value=DEC31):
            accrual = JournalEntry.objects.create(date=DEC31, memo="Audit fee for December", auto_reverse=True)
            JournalLine.objects.create(entry=accrual, account=expense, debit=Decimal("45000.00"),
                                       description="Audit fee accrued")
            JournalLine.objects.create(entry=accrual, account=accrued, credit=Decimal("45000.00"))
            accrual.post()
        with mock.patch("django.utils.timezone.localdate", return_value=JAN1):
            (reversal,), refused = post_due_reversals()
        self.assertEqual(refused, [])
        memo = f"Automatic reversal of JE-{accrual.pk}: Audit fee for December"
        self.assertEqual(reversal.memo, memo)
        lines = {line.account_id: (line.debit, line.credit, line.description) for line in reversal.lines.all()}
        self.assertEqual(lines, {
            expense.pk: (Decimal("0.00"), Decimal("45000.00"), f"{memo} (Audit fee accrued)"),
            # None of its own: the ledger prints the memo in its place.
            accrued.pk: (Decimal("45000.00"), Decimal("0.00"), ""),
        })


class ARestatementsVoidTests(RestatementTestCase):
    def test_its_lines_say_they_are_its_void(self):
        self.invoice()
        made = Restatement.make(YEAR_END)
        made.void(on_date=YEAR_END)
        made.refresh_from_db()
        restated = {line.account_id: line for line in made.journal_entry.lines.all()}
        self.assertEqual(len(restated), 2)
        for line in made.void_entry.lines.all():
            took_back = restated[line.account_id]
            self.assertTrue(took_back.description.startswith(f"{made.number} {made.lines.get().label}: 1000.00 USD"))
            self.assertEqual((line.debit, line.credit, line.description),
                             (took_back.credit, took_back.debit, f"{made.number} void ({took_back.description})"))


class OnePlaceWritesAReversalsLinesTests(SimpleTestCase):
    """A line written as another's credit for its debit is a reversal: written anywhere but
    JournalEntry.write_lines_taking_back, it copies what it takes back in its own words, or none."""

    SWAPPED = re.compile(r"debit\s*=\s*\w+(?:\.\w+)*\.credit\b")

    def test_no_other_code_writes_one(self):
        apps = pathlib.Path(settings.BASE_DIR) / "apps"
        found = []
        for path in sorted(apps.rglob("*.py")):
            if path.name.startswith("tests") or "migrations" in path.parts:
                continue
            for number, text in enumerate(path.read_text().splitlines(), 1):
                if self.SWAPPED.search(text):
                    found.append(f"{path.relative_to(apps.parent)}:{number}")
        self.assertEqual(len(found), 1, found)
        self.assertTrue(found[0].startswith("apps/accounting/models.py:"), found)
        source = (apps / "accounting" / "models.py").read_text().splitlines()
        line = int(found[0].rsplit(":", 1)[1])
        above = next(text for text in reversed(source[:line]) if text.lstrip().startswith("def "))
        self.assertIn("def write_lines_taking_back(", above)
