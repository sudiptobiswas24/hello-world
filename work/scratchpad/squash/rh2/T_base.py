import json
T = {}
T["e_old"] = "4316.804113479"
T["e_new"] = "2822.340147205"
T["mig_result"] = "`Ran 3 tests in 3247.887s` `OK` (`exit=0 seconds=6379.809776786`)"
T["mig_time"] = """In the PostgreSQL run of the three tagged tests on the final tree (`rh2/mig_pg.log`, one role, `--parallel 1`,
load 16 to 24): `Ran 3 tests in 3247.887s`, `OK`, `exit=0 seconds=6379.809776786`. Creating and destroying the test
database took the other 3131.9 s. Within the tests, the fresh build's database was created at 21:46:46 (its
PG_VERSION file) and the test's `ok` was logged at 22:32:23, about 2737 s; the core and books-log tests took the
first 510 s or so."""
json.dump(T, open("/tmp/claude-0/s/887869910331/scratchpad/squash/rh2/T_base.json", "w"), indent=1)
