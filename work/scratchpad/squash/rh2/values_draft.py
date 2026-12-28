import json, sys
T = json.load(open(sys.argv[1]))  # numbers read off the logs: filled in by hand from their printed lines
v = {}
v["C3"] = T["c3"]
v["RESULT"] = f"""The rehearsal squash works on the waves 1+2 tree and each proof holds. Numbers as printed:

- **(a) Schema, PostgreSQL.** sq_old (old history) and sq_new (new history), each migrated from nothing with two
  roles as the plant does it: normalised `pg_dump --schema-only` 21342 and 21342 lines, **0 lines differ**. Built
  with one role as the test lanes do: 20421 and 20421, 0 differ. Two roles against one differ by the app role's 921
  grant lines and nothing else, alike for both histories.
- **(b) Rows.** 8 tables hold rows in either; 4 identical, 4 differ, each explained: the customs default differs
  only in its timestamps; the "Scale bridge" group of the old history is not seeded (setup_roles makes the same group
  at every start); and the edit log holds the build's own lines, 7 and 19.
- **(c) replaces.** A copy of the old-history database under the new code: `No migrations to apply.`, `[X] 39, [ ]
  0`, migrate --check exit 0, `No changes detected`; schema and rows equal to sq_old. Run again on the final tree
  with the guard: the same. Copies one migration short are refused (core.E879, exit 1, nothing written).
- **(d) SQLite.** The new history migrates from nothing (exit 0, 39 applied); seed rows split as on PostgreSQL;
  PRAGMA schema equal but for SQLite's autoindex numbering.
- **(e) Time.** PostgreSQL migrate from nothing, two roles: 4701.7 s old, 2922.5 s new. Test database in a one-test
  run, side by side: {T['e_old']} s old, {T['e_new']} s new. About a third less, not ten times: the gate's saving is
  the 68 step tests gone (71 tagged methods to 3), not a faster build.
- **(f) Refusal.** A fake RunPython migration added on a scratch copy: exit 1, `UNCLASSIFIED
  sales/0111_wave3_fake_backfill#0: RunPython`, nothing changed.
- **Checks on the final tree.** Gate tests `Ran 61 tests` `OK`; audit_invariants `No invariant findings.`;
  makemigrations --check `No changes detected`; the 3 migration-tagged tests on PostgreSQL {T['mig_result']};
  SQLite core, accounting and web {T['sqlite_result']}.

Three commits on `claude/erp-squash-rehearsal`, local, not pushed. The real squash is re-run on the integrated tree
after wave 3 (below)."""
v["E_TEST"] = f"""Test database creation in a one-test run: `manage.py test
apps.core.tests_review_audit.ApplicationLayerProbes.test_p02_a_set_null_cascade_on_user_delete_leaves_an_event_on_the_child
--parallel 1` on PostgreSQL, one role (`rh/e/one_test.sh`). Old (worktree sq-old) and new started together at
20:42:22 UTC, so they shared the machine's load (15 to 21 throughout):

| | old history | new history |
|---|---|---|
| whole run, from the `exit=` line | {T['e_old']} s (622 applied) | {T['e_new']} s (39 applied) |
| the test itself (`Ran 1 test in`) | 0.122s | 0.105s |

The run is the test database's creation. The stopped agent's own new-history run (17:58 to 18:49 UTC, load 15 to
19) took 3058.984014642 s; its old-history run had not finished when it stopped, and was run again here."""
v["MIG_TIME"] = T["mig_time"]
v["AUDIT"] = """Run on the final tree (`rh2/audit.log`, `PYTHONPATH=scripts/gate ... audit_invariants --settings=fastsettings`):
`No invariant findings.`, `exit=0 seconds=2337.881298784`; then `makemigrations --check --dry-run`: `No changes
detected`, `makemigrations exit=0`."""
v["CHECKS"] = T["checks"]
v["UNRESOLVED"] = T["unresolved"]
json.dump(v, open(sys.argv[2], "w"), indent=1)
