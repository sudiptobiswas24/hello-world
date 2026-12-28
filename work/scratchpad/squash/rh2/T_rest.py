import json, sys
T = json.load(open("/tmp/claude-0/s/887869910331/scratchpad/squash/rh2/T_base.json"))
T["c3"] = sys.argv[1]
T["sqlite_result"] = sys.argv[2]
T["checks"] = f"""**Checks on the final tree**, each read off its output (raw files under `rh2/`):

- `python3 -m unittest scripts/gate/tests_migneeded.py scripts/gate/tests_lane.py scripts/gate/tests_depsaudit.py`:
  `Ran 61 tests in 20.713s`, `OK`.
- `PYTHONPATH=scripts/gate .venv/bin/python manage.py audit_invariants --settings=fastsettings` (as the ui lane
  runs it, with the gate's settings): `No invariant findings.`, exit 0, 2337.9 s.
- `makemigrations --check --dry-run`: `No changes detected`, exit 0.
- The remaining migration-tagged tests on PostgreSQL (all three: core's guarded rights, web's books log, the fresh
  build; `--settings` naming the test database `sq_t_mig`, one role): `Ran 3 tests in 3247.887s`, `OK`,
  `exit=0 seconds=6379.809776786`. The fresh build left nothing behind: its database `sq_t_mig_fresh` and role
  `sq_t_mig_fresh_app` were gone afterwards.
- SQLite, under nice, `PYTHONPATH=scripts/gate .venv/bin/python manage.py test apps.core apps.accounting apps.web
  --settings=fastsettings --exclude-tag migration --parallel 2`: {sys.argv[2]}.
- `migcount.py`: `core 1`, `web 2`, `total 3`; `--skips`: the books log test and the fresh build.
- Every test module in the tree imports (`imported 717 of 717 test modules`), and pyflakes finds no unused or
  undefined name in the changed test files, the new modules or the fresh migrations (only purchasing/models.py's
  existing re-export imports). The other apps' changed test files were not run: the brief leaves the whole suite
  to the gate.
- registercheck over `57248f7c..HEAD`: {sys.argv[3]}."""
T["unresolved"] = """1. **This is a rehearsal.** The branch is local and not pushed; the three commit messages carry `Gate: {GATE}`
   until a gate passes. The real squash is the list above, on the tree with wave 3.
2. **The whole suite was not run** (the brief leaves it to the gate). Run here: core, accounting and web on SQLite,
   the three migration-tagged tests on PostgreSQL, the gate's own tests, audit_invariants and makemigrations
   --check. The other apps' changed test files lost only step-test classes and the imports those used; they
   import cleanly but were not run.
3. **The lane still builds the history four times.** web's SQLite run builds the whole test database to skip its
   two PostgreSQL-only tests (TheBooksLogMigrationTests is a TransactionTestCase, so the runner makes the
   database). Skipping the SQLite run of an app whose every tagged test is in `skips.txt` would save one build of
   about 3,000 s; it changes what gateline.py adds up, so it is left for a decision, not done here.
4. **A build from nothing is a third faster, not ten times** (above): most of it is Django cloning the project
   state per operation in the large fresh migrations. Not changed: the brief has the fresh migrations written by
   makemigrations as they come.
5. **pg_trgm refused** (the surveys' question 5): behaviour unchanged, the build prints a line and carries on
   without the 22 indexes. Whether the plant's first database should refuse instead is the owner's decision. Note
   also that apps/core/trigram.py's advice ("migrate this app back and forward") now also unapplies and re-applies
   web's change-log migration, which depends on every app's last migration: the triggers are dropped and made
   again in between (the log table stays while it holds rows). The advice was not reworded here.
6. **Databases built on the old history** (erp_dev, demo databases, backups) were not touched (out of bounds
   here). Each must reach the last commit before the squash first, or be rebuilt; one stopped short is refused.
7. **RISKS rows about data made before a named step** (O248, O375, O763 and the upgrade notes) stay open: under
   replaces a database built before the squash continues and can still hold such data.
8. **Timings were taken under load 15 to 26** from other agents' runs; a quiet machine has not been measured.
9. The rehearsal's databases were dropped at the end (sq_old, sq_old_1r, sq_new, sq_new_1r, sq_old_copy,
   sq_partial, sq_short) with the role sq_app; the real squash rebuilds its own on the integrated tree."""
json.dump(T, open("/tmp/claude-0/s/887869910331/scratchpad/squash/rh2/T.json", "w"), indent=1)
print("ok")
