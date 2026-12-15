"""depsaudit.py's verdict (O689): a finding fails unless deps_allowed.txt lets it through, and only until its day."""

import datetime
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import depsaudit  # noqa: E402


class AFindingFailsUnlessLetThroughUntilItsDayTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp()
        self.addCleanup(lambda: [os.remove(os.path.join(folder, name)) for name in os.listdir(folder)]
                        and os.rmdir(folder))
        self.listed = os.path.join(folder, "deps_allowed.txt")
        patcher = mock.patch.object(depsaudit, "HERE", folder)
        patcher.start()
        self.addCleanup(patcher.stop)

    def verdict(self, allowed_text, python=(), npm=()):
        with open(self.listed, "w", encoding="utf-8") as kept:
            kept.write(allowed_text)
        out = io.StringIO()
        with mock.patch.object(depsaudit, "python_findings", return_value=(11, list(python))), \
                mock.patch.object(depsaudit, "npm_findings", return_value=(14, list(npm))), redirect_stdout(out):
            code = depsaudit.main()
        return code, out.getvalue()

    def test_a_finding_with_no_entry_fails_and_is_named(self):
        code, said = self.verdict("# none\n", python=[("CVE-2026-111211", "django 5.2.17")])
        self.assertEqual(code, 1)
        self.assertIn("REFUSED: CVE-2026-111211 (django 5.2.17)", said)
        self.assertTrue(said.rstrip().endswith("0 allowed; 1 refused"))

    def test_an_entry_past_its_day_lets_nothing_through(self):
        yesterday = datetime.date.today() - datetime.timedelta(days=1)
        code, said = self.verdict(f"GHSA-x {yesterday.isoformat()} waiting on the vendor\n",
                                  npm=[("GHSA-x", "react-router 8.0.0 - 8.5.0")])
        self.assertEqual(code, 1)
        self.assertIn("REFUSED: GHSA-x", said)

    def test_an_entry_until_today_or_later_lets_it_through_and_says_so(self):
        today = datetime.date.today()
        code, said = self.verdict(f"GHSA-x {today.isoformat()} the vendor's fix lands Friday\n",
                                  npm=[("GHSA-x", "react-router 8.0.0 - 8.5.0")])
        self.assertEqual(code, 0)
        self.assertIn(f"allowed until {today.isoformat()}: GHSA-x", said)
        self.assertTrue(said.rstrip().endswith("1 allowed; 0 refused"))

    def test_nothing_found_passes(self):
        code, said = self.verdict("")
        self.assertEqual(code, 0)
        self.assertEqual(said.strip(), "deps: 11 Python pins, 14 shipped npm packages asked; 0 allowed; 0 refused")


if __name__ == "__main__":
    unittest.main()
