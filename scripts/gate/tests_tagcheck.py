"""
python3 -m unittest scripts/gate/tests_tagcheck.py      (from the repository root; needs git, not Django)

tagcheck on small repositories made here, each with a bare one standing for origin.
"""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tagcheck  # noqa: E402

GUARD = 'BEFORE_THE_SQUASH = "pre-squash-2026"\n'


class TagOnOriginTests(unittest.TestCase):
    def setUp(self):
        top = tempfile.TemporaryDirectory()
        self.addCleanup(top.cleanup)
        self.origin, self.tree = os.path.join(top.name, "origin.git"), os.path.join(top.name, "tree")
        subprocess.run(["git", "init", "-q", "--bare", self.origin], check=True)
        subprocess.run(["git", "init", "-q", self.tree], check=True)
        self.git("remote", "add", "origin", self.origin)
        self.old = self.commit("apps/core/migrations/0042_old.py", "# the old history\n")
        self.git("tag", "-a", "pre-squash-2026", "-m", "the last commit with the old history", self.old)
        self.tip = self.commit("apps/core/squash_guard.py", GUARD)
        self.git("push", "-q", "origin", "HEAD:refs/heads/main")

    def git(self, *args):
        done = subprocess.run(["git", "-C", self.tree, "-c", "user.name=t", "-c", "user.email=t@t", *args],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def commit(self, path, text):
        os.makedirs(os.path.dirname(os.path.join(self.tree, path)), exist_ok=True)
        with open(os.path.join(self.tree, path), "w") as written:
            written.write(text)
        self.git("add", path)
        self.git("commit", "-q", "-m", path)
        return self.git("rev-parse", "HEAD")

    def problem(self, tip=None):
        return tagcheck.problem(tip or self.tip, self.tree)

    def test_a_tip_without_the_guard_needs_no_tag(self):
        self.assertIsNone(self.problem(self.old))

    def test_the_branch_pushed_without_the_tag_is_refused(self):
        # The squash review's SQ2: the branch on origin, the tag not.
        found = self.problem()
        self.assertIn("origin does not have it", found)
        self.assertIn("`git push origin pre-squash-2026` first", found)

    def test_the_tag_pushed_lets_it_go(self):
        self.git("push", "-q", "origin", "pre-squash-2026")
        self.assertIsNone(self.problem())

    def test_a_lightweight_tag_on_origin_at_the_commit_lets_it_go(self):
        self.git("push", "-q", "origin", f"{self.old}:refs/tags/pre-squash-2026")
        self.assertIsNone(self.problem())

    def test_the_tag_on_origin_at_another_commit_is_refused(self):
        self.git("push", "-q", "origin", f"{self.tip}:refs/tags/pre-squash-2026")
        self.assertIn(f"origin has it at {self.tip[:7]}", self.problem())

    def test_no_tag_here_is_refused(self):
        self.git("tag", "-d", "pre-squash-2026")
        self.assertIn("which is not in", self.problem())

    def test_a_tag_outside_the_tips_history_is_refused(self):
        self.git("checkout", "-q", "--orphan", "elsewhere")
        stray = self.commit("README", "elsewhere\n")
        self.git("tag", "-f", "-a", "pre-squash-2026", "-m", "moved", stray)
        self.assertIn("which is not in the history of", self.problem())

    def test_a_guard_naming_no_tag_is_refused(self):
        self.git("checkout", "-q", self.tip)
        tip = self.commit("apps/core/squash_guard.py", "BEFORE = 'x'\n")
        self.assertIn("names no tag", self.problem(tip))

    def test_a_remote_that_cannot_be_read_is_refused(self):
        self.git("remote", "set-url", "origin", os.path.join(self.tree, "nowhere.git"))
        self.assertIn("git ls-remote origin failed", self.problem())


class FinalizeAsksTests(unittest.TestCase):
    def test_finalize_asks_before_it_writes_a_gate_line(self):
        # finalize.py runs a gate's lanes' results into Gate lines and then the branch is pushed: it is the last step
        # the gate holds before the push, so it asks there, before it replays anything.
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "finalize.py")) as source:
            text = source.read()
        self.assertIn("tagcheck.problem(tip, TREE)", text)
        self.assertLess(text.index("tagcheck.problem(tip, TREE)"), text.index('git("checkout", "-q", base)'))


if __name__ == "__main__":
    unittest.main()
