"""
Print a gate's Gate line from its lane logs, or say what is missing.

    python3 scripts/gate/gateline.py <prefix>

Reads $GATE_LOGS (default /tmp/gate-logs). Every lane must say "Ran N
tests" and "OK". The three PostgreSQL parts must add up to the Asia/Kolkata
lane's count, so an app left out of every part cannot pass unnoticed. A
browser test that cannot run (no build, no Chromium) fails in a gate lane
(GATE_BROWSERS=1, lane.sh) rather than skipping under an OK; until g51 the
check was that Asia/Kolkata skipped no more than a SQLite lane under UTC,
which the gate no longer runs.

A mig lane run with GATE_BASE leaves needed.txt: the apps it ran and the
ones it skipped. The list is worked out again here from the same range
($GATE_TREE, default this repository), and every app it names must have
passed on the gated commit. A skipped app is printed as skipped.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import migneeded  # noqa: E402

LOGS = os.environ.get("GATE_LOGS", "/tmp/gate-logs")
P = sys.argv[1]


def result(name):
    if not os.path.exists(os.path.join(LOGS, name)):
        raise SystemExit(f"{name}: not run")
    text = open(os.path.join(LOGS, name)).read()
    ran = re.search(r"^Ran (\d+) tests?", text, re.M)
    # "OK", "OK (skipped=N)" or "OK (skipped=N, expected failures=M)": g24 read the last as 0 skipped.
    ok = re.search(r"^OK(?: \((?:skipped=(\d+))?[^)]*\))?$", text, re.M)
    if not ran or not ok or re.search(r"^FAILED", text, re.M):
        raise SystemExit(f"{name}: not green")
    return int(ran.group(1)), int(ok.group(1) or 0)


def ui_problems(out):
    """What the ui lane's output (gate_<prefix>.out) says is not clean; the full gate and the hotfix lane ask alike."""
    problems = []
    if not re.search(r"Tests\s+(\d+) passed", out) or "UI FAILED" in out:
        problems.append("UI lane not clean")
    if "names: clean" not in out:
        problems.append("names check not clean")
    if not re.search(r"^gate tests: Ran (\d+) tests? in \S+ OK\s*$", out, re.M):
        problems.append("the gate's own tests (tests_migneeded, tests_lane) did not pass")
    if "No invariant findings" not in out or "No changes detected" not in out:
        problems.append("audit_invariants or makemigrations --check not clean")
    # Both printed a failure the gate line never read until g47: a commit naming a row still open passed.
    if "REGISTER FAILED" in out or not re.search(r"^register: 0 row\(s\)", out, re.M):
        problems.append("register check not clean: a commit names a row still open")
    if "SCREENS FAILED" in out or not re.search(r"^screens: .* 0 refused, unread or stale$", out, re.M):
        problems.append("screen check not clean: a screen sends a key its action does not take, or one is unread")
    if "DEPS FAILED" in out or not re.search(r"^deps: .*; 0 refused$", out, re.M):
        problems.append("dependency audit not clean: a pin carries a published vulnerability (scripts/gate/depsaudit.py)")
    return problems


if sys.argv[2:3] == ["hotfix"]:
    # The hotfix lane (lane.sh hotfix): the ui lane and the apps the range changed with apps.e2e. Said so in its
    # Gate line, which names what was left for the full gate.
    out = open(os.path.join(LOGS, f"gate_{P}.out")).read()
    problems = ui_problems(out)
    if problems:
        raise SystemExit("; ".join(problems))
    ran, skipped = result(f"{P}_hotfix.log")
    apps = re.search(r"^apps: (.*)$", open(os.path.join(LOGS, f"{P}_hotfix.log")).read(), re.M).group(1)
    vitest = re.search(r"Tests\s+(\d+) passed", out).group(1)
    print(f"Gate: hotfix lane, not the full gate: SQLite under Asia/Kolkata {ran} tests of {apps}, {skipped} "
          f"skipped; vitest {vitest}; names, register, screens and dependencies clean; audit_invariants no findings; "
          f"makemigrations --check no changes. The full gate runs on the next tip.")
    raise SystemExit(0)

pg_a, _ = result(f"{P}_pg_A.log")
pg_b, _ = result(f"{P}_pg_B.log")
pg_c, _ = result(f"{P}_pg_C.log")
ist, ist_skip = result(f"{P}_ist.log")
# The mig lane runs one app at a time (O429): each app's log must be green, they must add up to the
# count taken when the lane began, and the tests SQLite skipped must have passed on PostgreSQL.
counts = dict(line.split() for line in open(os.path.join(LOGS, f"{P}_mig", "count.txt")).read().split("\n") if line)
mig_total = int(counts.pop("total"))
MIG = os.path.join(LOGS, f"{P}_mig")
pg_only = [line for line in open(os.path.join(MIG, "skips.txt")).read().split("\n") if line]
unchanged = ""
if os.path.exists(os.path.join(MIG, "needed.txt")):
    # The lane ran part of the apps (GATE_BASE). Its list is not taken on trust: the same range is read
    # again, an app the range needs must have passed on the gated commit, and the count says "of".
    base, tip, need, skip = migneeded.read(open(os.path.join(MIG, "needed.txt")).read())
    tree = os.environ.get("GATE_TREE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    try:
        again = set(migneeded.needed(base, tip, tree)[0])
    except migneeded.Unreadable as problem:
        raise SystemExit(f"the migration lane's range cannot be read again: {problem}")
    if again != need:
        raise SystemExit(f"the migration lane ran for {sorted(need)}; {base[:7]}..{tip[:7]} needs {sorted(again)}")
    unlisted = sorted(set(counts) - need - skip)
    if unlisted:
        raise SystemExit(f"the migration lane neither ran nor skipped {unlisted}")
    ran = sorted(set(counts) & need)
    mig = 0
    for app in ran:
        got = result(os.path.join(f"{P}_mig", f"{app}.log"))[0]
        done = os.path.join(MIG, f"{app}.done")
        if got != int(counts[app]):
            raise SystemExit(f"migration app {app} ran {got}, the lane counted {counts[app]}")
        if not os.path.exists(done) or open(done).read().strip() != tip:
            raise SystemExit(f"migration app {app} is needed and has not passed on {tip[:7]}")
        mig += got
    every = [line for line in open(os.path.join(MIG, "skips.all.txt")).read().split("\n") if line]
    if pg_only != [test for test in every if test.split(".")[1] in need]:
        raise SystemExit("the PostgreSQL-only migration tests listed are not those of the apps that need them")
    if set(counts) - need:
        unchanged = (f"0 of {mig_total} needed: no migration changed since {base[:7]}" if not ran else
                     f"{mig} of {mig_total}, apps {','.join(ran)}; others unchanged since {base[:7]}")
else:
    mig = sum(result(os.path.join(f"{P}_mig", f"{app}.log"))[0] for app in counts)
    if mig != mig_total:
        raise SystemExit(f"migration apps ran {mig}, the lane counted {mig_total}")
# Since the squash of 2026 (O879) almost nothing is tagged, and a lane that ran nothing would pass: whenever web
# is needed (always, when any migration changed: web's migration depends on every app's), the database built from
# the history on PostgreSQL must be among the tests that passed there. Asked whether or not web has tagged tests
# left: a lane whose fresh build was deleted outright counts no web at all, and is refused the same.
FRESH_BUILD = ("apps.web.tests_fresh_build.AFreshDatabaseIsTheModelsAndWhatOnlyTheHistoryMakesTests."
               "test_built_as_the_plant_builds_it")
web_needed = "web" in counts and (not os.path.exists(os.path.join(MIG, "needed.txt")) or "web" in need)
if web_needed and FRESH_BUILD not in pg_only:
    raise SystemExit("the migration lane built no fresh database from the history on PostgreSQL "
                     f"({FRESH_BUILD} is not among its PostgreSQL-only tests)")
mig_pg, mig_pg_skip = result(os.path.join(f"{P}_mig", "pg.run.log")) if pg_only else (0, 0)
if mig_pg != len(pg_only) or mig_pg_skip:
    raise SystemExit(f"PostgreSQL ran {mig_pg} of the {len(pg_only)} migration tests SQLite skips, skipping {mig_pg_skip}")
out = open(os.path.join(LOGS, f"gate_{P}.out")).read()
vitest = re.search(r"Tests\s+(\d+) passed", out)
problems = []
if pg_a + pg_b + pg_c != ist:
    problems.append(f"PostgreSQL parts ran {pg_a}+{pg_b}+{pg_c}, Asia/Kolkata {ist}: an app is missing from a part")
gate_tests = re.search(r"^gate tests: Ran (\d+) tests? in \S+ OK\s*$", out, re.M)
problems += ui_problems(out)
if problems:
    raise SystemExit("; ".join(problems))
migration = (f"{mig}, one app at a time, the {mig_pg} PostgreSQL-only on PostgreSQL"
             + (" with the fresh build" if FRESH_BUILD in pg_only else ""))
if unchanged:
    migration = unchanged + (f", the {mig_pg} PostgreSQL-only on PostgreSQL" if mig_pg else "")
print(f"Gate: SQLite under Asia/Kolkata {ist} tests, {ist_skip} skipped; PostgreSQL {pg_a + pg_b + pg_c}; "
      f"migration-tagged {migration}; vitest {vitest.group(1)}; gate tests {gate_tests.group(1)}; names clean; "
      f"register clean; screens clean; dependencies audited; "
      f"audit_invariants no findings; makemigrations --check no changes.")
