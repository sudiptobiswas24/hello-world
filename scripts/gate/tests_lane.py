"""
python3 -m unittest scripts/gate/tests_lane.py     (from the repository root; needs bash, not Django or PostgreSQL)

lane.sh's pg_up, run against a stub pg_isready and service: a lane that starts PostgreSQL goes on only once the
server takes connections (O622). After the container restart of 25 November, g59's pg-a and pg-b started a server
that was recovering from the unclean shutdown; `service postgresql start` returned while it was still starting,
and pg-a's DROP DATABASE and its run met "the database system is starting up" before any test ran.
"""
import os
import pathlib
import re
import subprocess
import tempfile
import textwrap
import unittest

LANE = pathlib.Path(__file__).resolve().parent / "lane.sh"


def pg_up_source():
    found = re.search(r"^pg_up\(\) \{.*?^\}$", LANE.read_text(), re.S | re.M)
    if not found:
        raise AssertionError("lane.sh has no pg_up() function")
    return found.group(0)


class PgUpTests(unittest.TestCase):
    def run_pg_up(self, answers):
        """
        pg_up against a server whose pg_isready gives these exit codes in turn and then the last one for ever.
        Returns (exit code, output, how many times pg_isready was asked, the service calls made).
        """
        with tempfile.TemporaryDirectory() as stubs:
            state = pathlib.Path(stubs)
            (state / "answers").write_text(" ".join(str(a) for a in answers))
            (state / "pg_isready").write_text(textwrap.dedent("""\
                #!/bin/bash
                read -ra a < "$STATE/answers"
                n=$(cat "$STATE/asked" 2>/dev/null || echo 0); echo $((n + 1)) > "$STATE/asked"
                [ "$n" -lt "${#a[@]}" ] && exit "${a[$n]}"; exit "${a[-1]}"
                """))
            (state / "service").write_text('#!/bin/bash\necho "$*" >> "$STATE/started"\n')
            for stub in ("pg_isready", "service"):
                os.chmod(state / stub, 0o755)
            # sleep is a no-op, so the 600 seconds' limit is counted, not waited
            script = f"sleep() {{ :; }}\n{pg_up_source()}\npg_up\n"
            env = dict(os.environ, PATH=f"{stubs}:{os.environ['PATH']}", STATE=stubs)
            done = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
            asked = int((state / "asked").read_text()) if (state / "asked").exists() else 0
            calls = (state / "started").read_text().splitlines() if (state / "started").exists() else []
            return done.returncode, done.stdout + done.stderr, asked, calls

    def test_a_server_down_is_started_and_waited_for_until_it_takes_connections(self):
        # down (2), then starting up three times (1), then taking connections (0)
        code, out, asked, calls = self.run_pg_up([2, 1, 1, 1, 0])
        self.assertEqual((code, out), (0, ""))
        self.assertEqual(asked, 5)
        self.assertEqual(calls, ["postgresql start"])

    def test_a_server_still_starting_is_waited_for(self):
        # The second lane of two finds the server the first one started still recovering: pg_isready says 1.
        code, out, asked, calls = self.run_pg_up([1, 1, 0])
        self.assertEqual((code, asked), (0, 3))
        self.assertEqual(calls, ["postgresql start"])

    def test_a_server_up_is_left_alone(self):
        code, out, asked, calls = self.run_pg_up([0])
        self.assertEqual((code, asked, calls), (0, 2, []))  # once before the start, once by the wait

    def test_a_server_that_never_takes_connections_stops_the_lane_with_a_reason(self):
        code, out, asked, calls = self.run_pg_up([2, 1])
        self.assertEqual(code, 4)
        self.assertIn("PostgreSQL is not taking connections after 600 seconds", out)
        self.assertEqual(asked, 1 + 301)  # the look before the start, then the wait's at 0, 2, ... 600 seconds

    def test_nothing_else_in_the_lane_starts_postgresql(self):
        # The mig lane's PostgreSQL-only step started it the same way as pg_half: one helper, so neither can drift.
        text = LANE.read_text()
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        self.assertEqual(code.count("service postgresql start"), 1)
        self.assertIn("service postgresql start", pg_up_source())
        before = [line for line in text.splitlines() if "DROP DATABASE" in line]
        self.assertEqual(len(before), len(re.findall(r"^\s+pg_up$", text, re.M)),
                         "every block that drops a test database calls pg_up first")


def alone_source():
    found = re.search(r"^alone\(\) \{.*?^\}$", LANE.read_text(), re.S | re.M)
    if not found:
        raise AssertionError("lane.sh has no alone() function")
    return found.group(0)


class AloneTests(unittest.TestCase):
    """
    O636: a lane is refused while the same lane runs. g73 started pg-a again over a pg-a near its end, read as
    killed by a restart there had not been (uptime was unbroken); its DROP DATABASE ... WITH (FORCE) ended the
    running lane's connections, and that run failed with 19 errors, every one a lost connection, an hour lost.
    """

    def run_alone(self, lane, own, running):
        """alone <lane> <own> with a pgrep that finds `running` (pids), recording the pattern it was asked."""
        with tempfile.TemporaryDirectory() as stubs:
            state = pathlib.Path(stubs)
            (state / "pgrep").write_text(textwrap.dedent("""\
                #!/bin/bash
                echo "$2" > "$STATE/pattern"
                [ -z "$RUNNING" ] && exit 1
                tr ' ' '\\n' <<< "$RUNNING"
                """))
            os.chmod(state / "pgrep", 0o755)
            script = f"{alone_source()}\nalone {lane} {own}\necho went on\n"
            env = dict(os.environ, PATH=f"{stubs}:{os.environ['PATH']}", STATE=stubs, RUNNING=" ".join(running))
            done = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True)
            return done.returncode, done.stdout + done.stderr, (state / "pattern").read_text().strip()

    def test_a_lane_alone_goes_on(self):
        self.assertEqual(self.run_alone("pg-a", "111", ["111"])[:2], (0, "went on\n"))
        self.assertEqual(self.run_alone("pg-a", "111", [])[:2], (0, "went on\n"))

    def test_a_lane_started_while_the_same_lane_runs_is_refused_before_anything_is_dropped(self):
        code, out, _ = self.run_alone("pg-a", "111", ["111", "222"])
        self.assertEqual(code, 3)
        self.assertIn("pg-a: REFUSED, a pg-a lane is running already (pid 222)", out)
        self.assertNotIn("went on", out)

    def test_it_asks_for_that_lane_alone_and_not_its_own_watchers(self):
        _, _, pattern = self.run_alone("pg-a", "111", [])
        lines = {
            "bash /home/user/work/g73/scripts/gate/lane.sh g73 pg-a": True,
            "bash scripts/gate/lane.sh g74 pg-a": True,
            "bash scripts/gate/lane.sh g73 pg-b": False,
            "bash scripts/gate/lane.sh g73 pg-ab": False,
            "timeout 7000 bash -c while pgrep -f \"[l]ane.sh g73 pg-a\" >/dev/null; do sleep 60; done": False,
        }
        for line, matched in lines.items():
            with self.subTest(line=line):
                found = subprocess.run(["grep", "-qE", pattern], input=line, text=True).returncode == 0
                self.assertEqual(found, matched)

    def test_every_lane_asks_before_it_drops_or_moves_anything(self):
        text = LANE.read_text()
        call = text.index('alone "$2" "$$"\ncase "$2" in')
        for later in ("DROP DATABASE", "keep \"$LOGS"):
            self.assertGreater(text.index(later, text.index("case \"$2\" in")), call)


if __name__ == "__main__":
    unittest.main()
