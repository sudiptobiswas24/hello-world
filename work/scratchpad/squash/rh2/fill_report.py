"""Fill the stopped agent's draft report with what was finished after the restart. Usage: fill_report.py VALUES.json"""
import json, sys
p = "/home/user/work/reports/sq-rehearsal.md"
v = json.load(open(sys.argv[1]))
s = open(p).read()

def rep(old, new):
    global s
    assert s.count(old) == 1, (s.count(old), old[:80])
    s = s.replace(old, new)

rep("""below was read off the output of a command; the raw outputs are under
`/tmp/claude-0/s/887869910331/scratchpad/squash/rh/`. The machine had 4 CPUs and a load average of 15 to 26 from
other agents' runs the whole time, so the timings are slow: compare them with each other, not with a gate.""",
"""below was read off the output of a command; the raw outputs are under
`/tmp/claude-0/s/887869910331/scratchpad/squash/rh/` and, for what was run after the restart,
`/tmp/claude-0/s/887869910331/scratchpad/squash/rh2/`. The machine had 4 CPUs and a load average of 15 to 26 from
other agents' runs the whole time, so the timings are slow: compare them with each other, not with a gate.

The agent that began this was stopped by a usage limit at about 18:43 UTC on 26 December, and the machine
restarted at 20:37 UTC. Its two commits and its uncommitted third were kept and finished, not redone. What had not
finished was dropped and run again on the final tree: the half-built `sq_t_mig` and `sq_t_old` test databases
were dropped; the one-test timing (old and new, side by side), the migration-tagged tests on PostgreSQL, the
SQLite suite and audit_invariants were run again; and proof (c) and the guard's refusals were run again with the
guard in place, since the first (c) ran before the guard existed. sq_old, sq_old_1r, sq_new and sq_new_1r were
kept: each build log ends `exit=0` with 622 or 39 applied lines, and django_migrations holds 623 or 644 rows.
sq_new and sq_new_1r were built from the fresh migrations committed in `009e17c3`: the files were written at
16:43:55, before either build began, and the script's one later amendment changed a refusal's wording only.""")

rep("{RESULT}", v["RESULT"])
rep("{C3}", v["C3"])

rep("""- django_migrations: 644 rows after, 21 named `squashed_2026` (check_replacements recorded the fresh names). Schema
  dump against sq_old: 0 lines differ. Rows: `identical: 8; differing: 0`.""",
"""- django_migrations: 644 rows after, 21 named `squashed_2026` (check_replacements recorded the fresh names). Schema
  dump against sq_old: 0 lines differ. Rows: `identical: 8; differing: 0`.

That ran at 17:48, before the guard existed (17:52). Run again after the restart on the final tree, guard
included, on a new `sq_old_copy` made the same way (`rh2/proof_c.sh`, output `rh2/proof_c.out`):
`before: 623|0`; `migrate: exit=0 seconds=28.893236427`, `No migrations to apply.`; `check: exit=0`;
`show: exit=0`, `[X] 39, [ ] 0, squashed lines 21`; `mm: exit=0`, `No changes detected`; `after: 644|21`;
`dump lines: 67435, normalised 21342; diff against sq_old normalised: 0 lines`;
`rows: tables holding rows in either: 8; identical: 8; differing: 0`. The guard lets a whole old database through.

The guard's refusals, run again on the final tree (two-role environment, `rh2/c/guard_*.out`):
`sq_partial migrate --noinput: exit=1 rows before=622 after=622` (core.E879, `sales.0001_squashed_2026 replaces
109, 108 of them recorded, not sales.0110_credit_note_names_its_return`); `sq_short migrate --noinput: exit=1 rows
before=622 after=622` (core.E879, `accounting.0003_squashed_2026_special reads as applied, but
accounting.0002_squashed_2026_links, which it follows, does not`, and six more); with `--skip-checks`: `exit=1
rows before=622 after=622`, `CommandError` in the same words.""")

rep("{E_TEST}", v["E_TEST"])

rep("""operation. **So the squash makes a build from nothing about a third faster, not ten times.** The gate's gain is
elsewhere: the 71 migration-tagged tests that each undid and redid the history after their own step are gone. 3
remain, and each builds the history once or twice.""",
"""operation. **So the squash makes a build from nothing about a third faster, not ten times.** The gate's gain is
elsewhere: the 71 migration-tagged tests that each undid and redid the history after their own step are gone. 3
remain, and the lane now builds the history four times: SQLite for core (one test), SQLite for web (whose two
tests are PostgreSQL's and skip there), and on PostgreSQL the test database and the fresh build's own. """
+ v["MIG_TIME"])

rep("""  43.795s OK`). It caught each mutation: a dropped check constraint plus an FK made not deferrable (constraints
  differ), a dropped trigger (`['purchasing_approvaltier'] != []`), and a dropped trigram index.""",
"""  43.795s OK`). It caught each mutation: a dropped check constraint plus an FK made not deferrable (constraints
  differ), a dropped trigger (`['purchasing_approvaltier'] != []`), and a dropped trigram index.
  On the final tree it passed in the PostgreSQL run of the three tagged tests (below).""")

rep("""- `lane.sh` mig section: comment rewritten; per-app limit from 18000 to 3600 s; the PostgreSQL step 3000 to 5400 s,
  since it builds the history twice (the test database, and the fresh build's `test_erp9_fresh`).
- `gateline.py`: refuses a mig lane in which web was needed and the fresh build was not among the PostgreSQL tests,
  and says "with the fresh build" in the Gate line. New tests in tests_lane.py: the old gateline passed such a lane
  (exit 0); the new one refuses it.""",
"""- `lane.sh` mig section: comment rewritten; per-app limit from 18000 to 7200 s (one build from the history); the
  PostgreSQL step from 3000 to 10800 s, since it builds the history twice (the test database, and the fresh
  build's `test_erp9_fresh`). Both are about twice what one build took in this rehearsal under load (2822 to 3178
  s). The stopped agent had 3600 and 5400, which one loaded build (3178 s on SQLite) nearly used up.
- `gateline.py`: refuses a mig lane in which web was needed and the fresh build was not among the PostgreSQL tests,
  and says "with the fresh build" in the Gate line. After the restart it was tightened: the stopped agent's check
  asked only while web had a tagged test counted, so a lane whose web tests were all deleted passed. Now it asks
  whenever web is needed, counted or not. Three tests in tests_lane.py: a lane with the fresh build passes and
  says so; one without it is refused; one with no web tests at all is refused, and run against the stopped
  agent's gateline that last one fails (`AssertionError: 0 == 0`, it exited 0).""")

rep("""  `Ran 60 tests ... OK`.""", """  `Ran 61 tests in 20.713s` `OK` (after the last lane.sh change).""")
rep("{AUDIT}", v["AUDIT"])
rep("""- CLAUDE.md: the line on migration test counts and costs.""",
    """- CLAUDE.md: the line on migration test counts and costs, with the fresh build's measured time.""")
rep("{CHECKS}", v["CHECKS"])
rep("{UNRESOLVED}", v["UNRESOLVED"])
assert "{" + "GATE}" not in s.replace("Gate: {GATE}", "")
open(p, "w").write(s)
print("filled; placeholders left:", [t for t in ("{RESULT}", "{C3}", "{E_TEST}", "{AUDIT}", "{CHECKS}", "{UNRESOLVED}") if t in s])
