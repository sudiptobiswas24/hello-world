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
import signal
import subprocess
import tempfile
import textwrap
import time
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


class AStoppedLaneStopsItsTestsTests(unittest.TestCase):
    """
    O702: a lane stopped leaves nothing running. Each test command ran under timeout, which puts itself and the
    tests in a process group of their own, and lane.sh had no trap: killing lane.sh, or the chain above it with
    its whole group, ended lane.sh and left the tests running. The g98 gate's first try was stopped at 21:59; its
    mig tests ran on, orphaned, beside the restarted lane, and at 22:50 the machine ran out of memory and killed a
    worker of the new run.

    The real lane.sh runs its ist lane on a tree whose python is a stand-in: it starts a worker the way the test
    runner starts its workers and its browsers, and writes the worker's pid down. The lane is stopped as a person
    stops one (its pid) and as a chain is stopped (its whole group); the worker must be gone either way.
    """

    def run_and_stop(self, whole_group):
        with tempfile.TemporaryDirectory() as tree, tempfile.TemporaryDirectory() as stubs:
            tree, state = pathlib.Path(tree), pathlib.Path(stubs)
            (tree / "apps/web/static/web").mkdir(parents=True)
            (tree / "apps/web/static/web/index.html").write_text("built")
            (tree / ".venv/bin").mkdir(parents=True)
            (tree / ".venv/bin/python").write_text(textwrap.dedent("""\
                #!/bin/bash
                sleep 300 &
                echo $! > "$STATE/worker"
                wait
                """))
            # No other lane is running, whatever this machine runs: alone() and built() ask pgrep.
            (state / "pgrep").write_text("#!/bin/bash\nexit 1\n")
            for stub in (tree / ".venv/bin/python", state / "pgrep"):
                os.chmod(stub, 0o755)
            env = dict(os.environ, PATH=f"{stubs}:{os.environ['PATH']}", STATE=stubs, GATE_TREE=str(tree),
                       GATE_LOGS=str(state / "logs"))
            lane = subprocess.Popen(["bash", str(LANE), "t702", "ist"], env=env, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, start_new_session=True)
            worker = None
            try:
                for _ in range(200):
                    if (state / "worker").exists() and (state / "worker").read_text().strip():
                        worker = int((state / "worker").read_text())
                        break
                    time.sleep(0.05)
                self.assertIsNotNone(worker, "the stand-in's worker never started")
                if whole_group:
                    os.killpg(lane.pid, signal.SIGTERM)
                else:
                    os.kill(lane.pid, signal.SIGTERM)
                out, _ = lane.communicate(timeout=30)
                for _ in range(200):
                    if not alive(worker):
                        break
                    time.sleep(0.05)
                return lane.returncode, out, alive(worker)
            finally:
                if lane.poll() is None:
                    os.killpg(lane.pid, signal.SIGKILL)
                    lane.wait()
                if worker and alive(worker):
                    os.kill(worker, signal.SIGKILL)

    def test_a_lane_stopped_by_its_pid_stops_its_tests(self):
        code, out, left = self.run_and_stop(whole_group=False)
        self.assertFalse(left, f"the lane's worker is still running after the lane was stopped:\n{out}")
        self.assertEqual(code, 143, out)
        self.assertIn("ist: stopped, and the tests it started with it", out)

    def test_a_lane_stopped_with_the_chain_above_it_stops_its_tests(self):
        code, out, left = self.run_and_stop(whole_group=True)
        self.assertFalse(left, f"the lane's worker is still running after its group was stopped:\n{out}")

    def test_every_command_the_lane_times_runs_where_a_stop_reaches_it(self):
        # One way to start a timed command, so the next one written cannot leave the trap behind.
        text = LANE.read_text()
        code = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
        bare = [line for line in code if re.match(r"\s*timeout\s", line)]
        self.assertEqual(bare, ['    timeout "$@" 3>&- &'], "a test command started under timeout outside timed()")
        self.assertGreaterEqual(sum(1 for line in code if re.match(r"\s*timed\s\d+\s", line)), 5)


GATELINE = pathlib.Path(__file__).resolve().parent / "gateline.py"
FRESH_BUILD = ("apps.web.tests_fresh_build.AFreshDatabaseIsTheModelsAndWhatOnlyTheHistoryMakesTests."
               "test_built_as_the_plant_builds_it")
BOOKS_LOG = ("apps.web.tests_books_change_log.TheBooksLogMigrationTests."
             "test_back_drops_the_triggers_and_keeps_the_rows_forward_makes_them_again")


class AMigrationLaneWithoutTheFreshBuildIsRefusedTests(unittest.TestCase):
    """
    gateline.py, on a full gate's logs: since the squash of 2026 (O879) the mig lane tags three tests, and a lane
    that ran none of them would pass. When web is needed, the PostgreSQL build from the history must have passed.
    """

    def logs(self, pg_only, web=2):
        logs = pathlib.Path(tempfile.mkdtemp())
        mig = logs / "t_mig"
        mig.mkdir()
        for part in "ABC":
            (logs / f"t_pg_{part}.log").write_text("Ran 10 tests in 1.0s\n\nOK\n")
        (logs / "t_ist.log").write_text("Ran 30 tests in 1.0s\n\nOK (skipped=2)\n")
        (mig / "count.txt").write_text(f"core 1\nweb {web}\ntotal {1 + web}\n" if web else "core 1\ntotal 1\n")
        (mig / "core.log").write_text("Ran 1 test in 1.0s\n\nOK\n")
        if web:
            (mig / "web.log").write_text(f"Ran {web} tests in 1.0s\n\nOK (skipped={web})\n")
        (mig / "skips.txt").write_text("".join(f"{test}\n" for test in pg_only))
        (mig / "pg.run.log").write_text(f"Ran {len(pg_only)} tests in 1.0s\n\nOK\n")
        (logs / "gate_t.out").write_text(
            "Tests  12 passed\nnames: clean\ngate tests: Ran 58 tests in 1.0s OK\nNo invariant findings.\n"
            "No changes detected\nregister: 0 row(s) named and still open\n"
            "screens: 40 screens, 0 refused, unread or stale\ndeps: 30 pins; 0 refused\n")
        return logs

    def gateline(self, logs):
        return subprocess.run(["python3", str(GATELINE), "t"], capture_output=True, text=True,
                              env={**os.environ, "GATE_LOGS": str(logs)})

    def test_a_lane_that_built_from_the_history_passes_and_says_so(self):
        done = self.gateline(self.logs([BOOKS_LOG, FRESH_BUILD]))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("migration-tagged 3, one app at a time, the 2 PostgreSQL-only on PostgreSQL with the fresh "
                      "build;", done.stdout)

    def test_a_lane_without_the_fresh_build_is_refused(self):
        done = self.gateline(self.logs([BOOKS_LOG], web=1))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("built no fresh database from the history on PostgreSQL", done.stderr)

    def test_a_lane_whose_web_tests_were_all_deleted_is_refused(self):
        # No web in the count at all: before, the check asked only when web was counted, and this passed.
        done = self.gateline(self.logs([], web=0))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("built no fresh database from the history on PostgreSQL", done.stderr)


def alive(pid):
    """Running, not a zombie nobody has reaped yet (a container's first process may never reap)."""
    try:
        stat = pathlib.Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


if __name__ == "__main__":
    unittest.main()
