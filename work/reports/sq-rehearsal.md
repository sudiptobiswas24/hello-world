# Squash rehearsal (O879), waves 1+2, on 57248f7c

Worktree `/home/user/work/sq-rehearsal`, branch `claude/erp-squash-rehearsal`, local only (not pushed). Every number
below was read off the output of a command; the raw outputs are under
`/tmp/claude-0/s/887869910331/scratchpad/squash/rh/` and, for what was run after the restart,
`/tmp/claude-0/s/887869910331/scratchpad/squash/rh2/`. The machine had 4 CPUs and a load average of 15 to 26 from
other agents' runs the whole time, so the timings are slow: compare them with each other, not with a gate.

The agent that began this was stopped by a usage limit at about 18:43 UTC on 26 December, and the machine
restarted at 20:37 UTC. Its two commits and its uncommitted third were kept and finished, not redone. What had not
finished was dropped and run again on the final tree: the half-built `sq_t_mig` and `sq_t_old` test databases
were dropped; the one-test timing (old and new, side by side), the migration-tagged tests on PostgreSQL, the
SQLite suite and audit_invariants were run again; and proof (c) and the guard's refusals were run again with the
guard in place, since the first (c) ran before the guard existed. sq_old, sq_old_1r, sq_new and sq_new_1r were
kept for the comparisons (each build log ends `exit=0` with 622 or 39 applied lines, and django_migrations holds
623 or 644 rows), and dropped with every other sq_ database at the end.
sq_new and sq_new_1r were built from the fresh migrations committed in `009e17c3`: the files were written at
16:43:55, before either build began, and the script's one later amendment changed a refusal's wording only.

## Result

The rehearsal squash works on the waves 1+2 tree and each proof holds. Numbers as printed:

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
  run, side by side: 4316.804113479 s old, 2822.340147205 s new. About a third less, not ten times: the gate's
  saving is the step tests gone (69 of the 71 tagged methods; 3 remain, one of them new), not a faster build.
- **(f) Refusal.** A fake RunPython migration added on a scratch copy: exit 1, `UNCLASSIFIED
  sales/0111_wave3_fake_backfill#0: RunPython`, nothing changed.
- **Checks on the final tree.** Gate tests `Ran 61 tests` `OK`; audit_invariants `No invariant findings.`;
  makemigrations --check `No changes detected`; the 3 migration-tagged tests on PostgreSQL `Ran 3 tests in
  3247.887s` `OK` (`exit=0 seconds=6379.809776786`); SQLite core, accounting and web `Ran 2092 tests in
  9718.770s` `OK (skipped=328)`; registercheck `register: 0 row(s) named fixed and still open`.

Three commits on `claude/erp-squash-rehearsal`, local, not pushed. The real squash is re-run on the integrated tree
after wave 3 (below).

## Commits

| commit | what |
|---|---|
| `2978297a` | the script and its classification: `scripts/squash_migrations.py`, `scripts/squash_classified.py` |
| `009e17c3` | the squash: 605 old files and `_holds_money.py` deleted, 21 fresh migrations written by the script |
| `61a927cd` | tests, the mid-history guard, gate scripts and docs |

Each message ends `Gate: {GATE}` and the two attribution lines.

## What the script does, and what it found

`scripts/squash_migrations.py` (re-runnable on a clean checkout of any later tip):

1. reads every operation of the old history and refuses, naming each, while anything is not covered by
   `scripts/squash_classified.py`. It names special operations it has not classified (RunPython, RunSQL,
   SeparateDatabaseAndState, operations the autodetector does not write, special indexes, db_comment and the like,
   managed=False, anything naming project code). It also names classified files whose sha256 changed, classified
   operations no longer there, helpers in a migrations package, pre/post_migrate hooks and readers of
   django_migrations not listed, and frozen carries that no longer match the history (the guarded rights, the
   trigram columns). It refuses as well while `makemigrations --check` fails on the old history. `--check` stops
   there.
2. deletes the old files, `__pycache__` and helpers nothing uses any more;
3. runs `makemigrations --name squashed_2026` and names the autodetector's later parts `_links`;
4. gives every fresh migration `replaces` and writes `00NN_squashed_2026_special` per app from the frozen source;
5. checks what it wrote: replaces disjoint and complete, one leaf per app, `makemigrations --check`. Then it prints a
   summary, and the lines outside the migrations that still name an old migration.

`--check` on 57248f7c (exit 0, real 22.8s):
`old history: 605 migration files in 12 apps; special operations: 92 {"carry-schema": 7, "carry-seed": 4, "drop": 64,
"regenerated": 17}; RunPython 75` and `every special operation is classified and every classified file is the one
read`.

The squash run (exit 0, real 3m28.694s):
`verified: 605 old names each replaced once by 21 fresh migrations; one leaf an app; makemigrations --check clean`,
`deleted: 605 old migration files; helpers: apps/accounting/migrations/_holds_money.py`.

| app | old files | fresh migrations (names replaced) |
|---|---|---|
| accounting | 51 | 0001_squashed_2026 (49); 0002_squashed_2026_links (1); 0003_squashed_2026_special (1) |
| assets | 9 | 0001 (8); 0002_links (1) |
| core | 61 | 0001 (58); 0002_special (3: 0038, 0042, 0055) |
| gst | 18 | 0001 (17); 0002_links (1) |
| hr | 55 | 0001 (55) |
| inventory | 64 | 0001 (63); 0002_special (1) |
| manufacturing | 99 | 0001 (99) |
| planning | 16 | 0001 (15); 0002_links (1) |
| purchasing | 108 | 0001 (106); 0002_special (2: 0044, 0087) |
| quality | 11 | 0001 (11) |
| sales | 110 | 0001 (109); 0002_special (1) |
| web | 3 | 0001_squashed_2026_special (3) |

`operations: ... carried 11, written again by makemigrations 17, dropped 64`.

### Carried (11 operations, 5 things)

- **C1, carry-schema: the trigram indexes.** Four `trigram_indexes(...)` calls (accounting 0016, inventory 0033,
  purchasing 0044, sales 0043) give 22 GIN indexes on `UPPER(col::text)` and the pg_trgm extension. They are kept
  as calls to `apps.core.trigram.trigram_indexes`, as before, so audit_invariants still counts the helper as
  called. On SQLite they do nothing. If the owner may not create pg_trgm, the behaviour is unchanged: it prints a
  line and carries on.
- **C2, carry-schema: the books' change log**, web 0001-0003 merged into `web/0001_squashed_2026_special`. It calls
  the live `ledger_log.create()` and `grant_app()`, because post_migrate re-runs that live code after every migrate.
  It depends on every other app's last fresh migration, specials included, so it runs last and sees every table.
  It must never be made to depend on a later migration: a test that migrates an app back would then unapply it
  and drop the triggers. A table added after the squash gets its trigger from `grant_after_migrate`
  (post_migrate), as before.
- **C3, carry-seed: the 17 guarded rights** (core 0038 and 0055 merged), with the module-level `GUARDED` that
  `EveryGuardedRightIsSeededTests` reads. It equals `setup_roles.SECOND_FACTOR`.
- **C4, carry-seed: the DocumentNumbering row pk=1** (core 0042). post_migrate also makes it; it is kept because
  it is cheap and the history always had it.
- **C5, carry-seed: the CustomsValuationDefault of 2017-09-26** (purchasing 0087): freight 20.000, insurance 1.125,
  unconfirmed. Nothing else makes it.

### Dropped (64) and written again (17)

- **Dropped: 64 operations.** Every backfill, seal (core 0041, hr 0045) and holds-money mark (hr 0019,
  purchasing 0058 via `_holds_money.py`), and manufacturing 0088's repair of an unreleased draft's columns. Each
  acts on rows that exist only in a database built before it; one built from nothing has none.
  `_holds_money.py` went with them (nothing else imports it).
- **Written again by makemigrations: 17 operations.** State that refers to project code (DatedRate,
  SpecificationMixin, upload_to paths, the sealed field classes) and the unmanaged LedgerChange model.
- **Not seeds, despite the brief.** accounting 0030 and 0039, assets 0008, core 0023 and 0043, and manufacturing
  0001/0059/0099 seed nothing on an empty database; 0039, assets 0008, core 0023, core 0043 and manufacturing
  0001/0059/0099 have no RunPython at all. The "Scale bridge" group of the old history is dropped:
  `setup_roles` makes the same group with the same right (`ROLES["Scale bridge"] = ["manufacturing.add_scalereading"]`)
  at every start (deploy/entrypoint.sh line 21, after migrate).

## replaces: Django 5.2's rules, the scheme, and the guard

Read in `.venv/lib/python3.11/site-packages/django/db/migrations/loader.py`, `graph.py` and `executor.py`
(Django 5.2.20):

- A migration with `replaces` counts as applied iff **all** the names it replaces are recorded.
- If all or none are recorded, `remove_replaced_nodes` runs. It removes the replaced nodes that exist and does not
  mind ones absent from disk, so the old files need not stay.
- If only **some** are recorded, `remove_replacement_node` silently drops the fresh migration from the graph and
  remaps its children to the replaced nodes that exist. Here none exist, so the children lose a parent.
- `record_migration` of a replacing migration records only the replaced names, inside the migration's transaction.
  `check_replacements` records the fresh name at the end of a migrate. This is why a fresh database records
  `core 0047_followup_raised_by_a_rule`, and why `chatter.rule_arrived` keeps working.

**Scheme.** Each app's old names are split disjointly and completely between its fresh migrations, none empty:

- the special migration replaces the files whose operations it carries;
- each `_links` migration replaces the app's last old migration;
- the first migration replaces the rest.

A database at the last commit before the squash has every name, so it counts every fresh migration as applied
and migrates nothing (proof c).

**Guard (`apps/core/squash_guard.py`).** A database stopped short of the last commit before the squash is refused
before anything runs, in two shapes:

1. a fresh migration only some of whose names are recorded;
2. a fresh migration that reads as applied while one it follows does not. An app's last old migration is the one
   its `_links` migration replaces, so a database one migration short can have every set whole or empty and
   pass the first test.

A fresh build stopped between two migrations goes on: its sets are whole and closed under dependencies. The
guard is asked in two places. One is a database check (`core.E879`, `Tags.database`), which `manage.py migrate`
runs before it reads the history. The other is pre_migrate, for `call_command("migrate")`, which skips checks.

The pre_migrate receiver alone was not enough, which I found by trying it. On `sq_partial` (a copy of sq_old
without `sales 0110`), migrate failed before pre_migrate, while rendering the pre-migrate state:
`ValueError: The field gst.EInvoice.cancellation_note was declared with a lazy reference to 'sales.invoice', but
app 'sales' isn't installed.` (16 such lines). With the check (exit 1, 622 rows before and after):

- `sq_partial`: `?: (core.E879) This database stopped part-way through the migrations the squash of 2026 replaced
  (sales.0001_squashed_2026 replaces 109, 108 of them recorded, not sales.0110_credit_note_names_its_return).
  Check out the last commit before the squash ...`
- `sq_short` (sq_old without `accounting 0051_bank_rules`, the one `accounting 0002_squashed_2026_links`
  replaces): every set is whole or empty, so shape 1 alone would have passed it. It is refused with seven
  sentences, the first being `accounting.0003_squashed_2026_special reads as applied, but
  accounting.0002_squashed_2026_links, which it follows, does not`.
- `sq_short` with `migrate --skip-checks`: refused at pre_migrate with the same words (`CommandError: ...`).

`apps/core/tests_squash_guard.py` covers the same cases with a stand-in recorder: 6 tests, OK. Among them, migrate
refuses before `MigrationExecutor` is built, and a fresh build stopped after `core 0001` goes on.

## Proofs

### (a) Schema on PostgreSQL

Four databases, each built by `manage.py migrate --noinput` from nothing under `nice -n 19`:

| database | history | roles | exit | seconds | applied lines |
|---|---|---|---|---|---|
| sq_old | old (worktree sq-old, 57248f7c) | two | 0 | 4701.7 | 622 |
| sq_old_1r | old | one | 0 | 4466.0 | 622 |
| sq_new | new (sq-rehearsal) | two | 0 | 2922.5 | 39 |
| sq_new_1r | new | one | 0 | 3133.3 | 39 |

- **Two roles** (as deploy/entrypoint.sh does it):
  `DATABASE_OWNER_URL=postgres://erp:erp@.../<db>`, `DATABASE_URL=postgres://sq_app:sq_app_pw@.../<db>`,
  `ERP_DATABASE_AS_OWNER=1`. `grant_app()` makes the role, since erp has CREATEROLE.
- **One role**: `DATABASE_URL` only, as the test lanes run.

`pg_dump --schema-only`, normalised only for column order and comments (`proof/normdump.py`: drops `--` lines,
blank lines and `\restrict`; sorts the lines inside each CREATE TABLE body):

- sq_old vs sq_new: dumps 67435 and 67435 lines; normalised 21342 and 21342; **diff 0 lines**. Before normalising
  (comments dropped only), 1772 lines differ: column order.
- sq_old_1r vs sq_new_1r: dumps 60994 lines each, normalised 20421 and 20421; **diff 0 lines**.
- Each two-role dump against its one-role twin differs in the same 921 lines and nothing else (923 diff lines):
  458 `GRANT SELECT,INSERT,DELETE,UPDATE ON TABLE ... TO sq_app`, 458 `GRANT ALL ON SEQUENCE ... TO sq_app`,
  `GRANT SELECT` on the log, `GRANT SELECT,INSERT` on the edit log (`core_recordevent`), `GRANT USAGE` on the
  schema, and two `ALTER DEFAULT PRIVILEGES FOR ROLE erp ... TO sq_app` (tables and sequences): 921 lines, every
  one ending `TO sq_app;`. This is the app role's grant set, made only when an app role is named.

Counted in the normalised two-role dumps, identical old and new:

| tables | columns | indexes | partial | unique indexes | trigram | constraints | FK | FK deferrable |
|---|---|---|---|---|---|---|---|---|
| 460 | 6160 | 2385 | 130 | 131 | 22 | 2915 | 2178 | 2178 |

| checks | UNIQUE | PK | identity | DEFAULT | NOT NULL | triggers | functions | extensions | GRANT | REVOKE | default privs |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 493 | 408 | 460 | 458 | 491 | 4178 | 456 | 2 | 1 | 920 | 1 | 2 |

Outside the dump, both databases have the same:

- database ACL `{=Tc/erp,erp=CTc/erp,sq_app=c/erp}`;
- schema ACL `{pg_database_owner=UC/pg_database_owner,=U/pg_database_owner,sq_app=U/pg_database_owner}`;
- 1835 table grants to sq_app (DELETE, INSERT, SELECT, UPDATE), SELECT only on `core_ledgerchange`, and 0
  relations owned by sq_app;
- role `sq_app`: not superuser, no CREATEROLE or CREATEDB, can log in, and erp is a member (the creator's
  membership; a single cluster role, the same for both).

One-role databases: 456 triggers, 33 functions in public (pg_trgm's and the log's 2), 22 trigram indexes, pg_trgm,
and 0 grants to sq_app, old and new alike.

**No difference remains to fix or explain.** The survey's one difference, the id type of three auth through tables,
came from building with syncdb, not from the squash: built by migrate, they match.

### (b) Rows

`proof/rows.py` reads every table but django_migrations. Content type and permission ids are compared by natural
key, since the builds make them in different orders.

sq_old vs sq_new: `tables: sq_old 459, sq_new 459`; `tables holding rows in either: 8; identical: 4; differing: 4`.

- Identical: `auth_permission` 1769, `core_documentnumbering` 1, `core_guardedright` 17, `django_content_type` 426.
- `purchasing_customsvaluationdefault` 1 and 1: `without timestamps, row ids and content type ids: the same`
  (only created_at/updated_at differ).
- `auth_group` 1 and 0, `auth_group_permissions` 1 and 0: the "Scale bridge" group with
  `manufacturing.add_scalereading`. The old history's group seed is dropped; setup_roles makes the same group at
  every start.
- `core_recordevent` 7 and 19: the edit log's lines about the build itself. In the old history the edit log
  (core 0043) came after 0038's 13 rights and 0042's numbering row, so it logged only 0055's 4 rights, the customs
  default and the Scale bridge group (2 lines). In the new history the log's table exists from core 0001, so it
  logs the numbering row, all 17 rights and the customs default. By kind: old `auth.group created 1, updated 1;
  core.guardedright created 4; purchasing.customsvaluationdefault created 1`. New `core.documentnumbering created 1;
  core.guardedright created 17; purchasing.customsvaluationdefault created 1`.
- `core_ledgerchange`: 0 rows in both.

sq_old_1r vs sq_new_1r: the same 8 tables, 4 identical and 4 differing, with the same differences.

### (c) replaces, on a copy of the old database

`CREATE DATABASE sq_old_copy TEMPLATE sq_old` (623 django_migrations rows, 0 named `squashed_2026`). The new code
was pointed at it with the two-role environment:

- `migrate --noinput`: exit 0, 20 s, `No migrations to apply.`
- `migrate --check`: exit 0.
- `showmigrations`: exit 0, 39 `[X]`, 0 `[ ]`. Every fresh migration shows as `[X] ... (N squashed migrations)`.
- `makemigrations --check --dry-run`: exit 0, `No changes detected`.
- django_migrations: 644 rows after, 21 named `squashed_2026` (check_replacements recorded the fresh names). Schema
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
rows before=622 after=622`, `CommandError` in the same words.

### (d) SQLite

Scratch settings pointed at two files; `migrate --noinput` from nothing:

- old: exit 0, 4988 s, 622 applied;
- new: exit 0, 3178 s, 39 applied.

Rows (`sqlite/rows_sqlite.py`): `tables: A 458, B 458`; `tables holding rows in either: 8; identical: 4;
differing: 4`. The 4 identical are auth_permission 1769, core_documentnumbering 1, core_guardedright 17 and
django_content_type 426. The differences are the same as on PostgreSQL: Scale bridge group and its right; the
build's own edit-log lines (7 and 19); and the customs default, `the same` without timestamps.

Schema, read through PRAGMA:

- tables 459/459, columns 6141/6141, indexes 2551/2551, foreign keys 2178/2178 and check constraints 459/459, all
  0 only on one side;
- index columns: 10 differ, all `sqlite_autoindex_<table>_N`, SQLite's automatic unique indexes, numbered by column
  order. With the number left out: 2551/2551, 0 differ.

### (e) Time

PostgreSQL, migrate from nothing (load average 15 to 26 throughout):

| | old history | new history |
|---|---|---|
| two roles | 4701.7 s (622 migrations) | 2922.5 s (21 + Django's 18) |
| one role | 4466.0 s | 3133.3 s |

Test database creation in a one-test run: `manage.py test
apps.core.tests_review_audit.ApplicationLayerProbes.test_p02_a_set_null_cascade_on_user_delete_leaves_an_event_on_the_child
--parallel 1` on PostgreSQL, one role (`rh/e/one_test.sh`). Old (worktree sq-old) and new started together at
20:42:22 UTC, so they shared the machine's load (15 to 21 throughout):

| | old history | new history |
|---|---|---|
| whole run, from the `exit=` line | 4316.804113479 s (622 applied) | 2822.340147205 s (39 applied) |
| the test itself (`Ran 1 test in`) | 0.122s | 0.105s |

The run is the test database's creation. The stopped agent's own new-history run (17:58 to 18:49 UTC, load 15 to
19) took 3058.984014642 s; its old-history run had not finished when it stopped, and was run again here.

Where the new history's time goes, from the recorded times in sq_new (seconds): manufacturing 0001 833.3,
purchasing 0001 490.0, gst 0002_links 390.7, sales 0001 315.6, planning 0002_links 246.5, assets 0002_links 189.3,
inventory 0001 136.8, accounting 0002_links 85.4, hr 0001 74.0, quality 0001 52.3. Everything else is under 25.
The cost is Django's, not the database's. Every operation clones the project state, and every AddField of a
relation re-renders each model related to it. A `_links` migration is nothing but such fields, applied when
nearly all 426 models are in the state: gst 0002_links (72 AddField, 15 AddConstraint) took 390.7 s, about 4.5 s an
operation. **So the squash makes a build from nothing about a third faster, not ten times.** The gate's gain is
elsewhere: 69 of the 71 migration-tagged tests, each of which undid and redid the history after its own step, are
gone. 3 remain (one of them new), and the lane now builds the history four times: SQLite for core (one test),
SQLite for web (whose two tests are PostgreSQL's and skip there), and on PostgreSQL the test database and the fresh
build's own.

In the PostgreSQL run of the three tagged tests on the final tree (`rh2/mig_pg.log`, one role, `--parallel 1`,
load 16 to 24): `Ran 3 tests in 3247.887s`, `OK`, `exit=0 seconds=6379.809776786`. Creating and destroying the test
database took the other 3131.9 s. Within the tests, the fresh build's database was created at 21:46:46 (its
PG_VERSION file) and the test's `ok` was logged at 22:32:23, about 2737 s; the core and books-log tests took the
first 510 s or so.

### (f) The classification refuses what it has not classified

On a scratch copy of 2978297a (`rh/f_copy`, a git archive plus the script):

- Adding `apps/sales/migrations/0111_wave3_fake_backfill.py` (a RunPython): `--check` and the full run both exit
  1. Output: `old history: 606 migration files in 12 apps; special operations: 93 {...}; RunPython 76`,
  `REFUSED: 1 problem(s); the classification (scripts/squash_classified.py) does not cover this history. Nothing
  was changed.`, `UNCLASSIFIED sales/0111_wave3_fake_backfill#0: RunPython
  apps/sales/migrations/0111_wave3_fake_backfill.py []`. The file count was unchanged after the full run.
- Adding as well a comment to accounting 0016, `_wave3_helper.py` in sales/migrations, and an hr
  `0056_raw_sql_fake.py` (RunSQL): exit 1, `607 migration files ...; special operations: 94 ...; RunPython 76`,
  `REFUSED: 4 problem(s)`:
  - `CHANGED accounting/0016_list_indexes#2: ... is not the file classified; read it again`
  - `UNCLASSIFIED hr/0056_raw_sql_fake#0: RunSQL ...`
  - `UNCLASSIFIED sales/0111_wave3_fake_backfill#0: RunPython ...`
  - `HELPER apps/sales/migrations/_wave3_helper.py: a module in a migrations package that is not a migration`

## Tests, gate scripts and docs (commit 3)

**Migration-tagged tests.** 71 tagged test methods in 60 classes before; now 3.

- Deleted, with their steps: 14 whole files, 36 classes in 29 other files, and their helpers:
  - `_migrated_to_the_leaves` in inventory/tests_gate.py, purchasing/tests_tds.py and sales/tests_tcs.py;
  - `_SalesTakenBack` and `_at` in sales/tests_tcs.py;
  - `core/tests_schema_window.py`, dead once its users went.
- Kept: web `TheBooksLogMigrationTests` (PostgreSQL), which checks the log's triggers through migrating web to zero
  and back.
- Rewritten: core `TheGuardedRightsAreOnFileFromTheFirstMigrateTests`, now `@tag("migration")` instead of
  `tags = {...}`. It migrates core back to 0001_squashed_2026 (no rights), forward again, then checks that
  GuardedRight equals the special migration's GUARDED equals sorted(SECOND_FACTOR).
- New: `apps/web/tests_fresh_build.py`, PostgreSQL only. It builds a database of its own the way the plant builds
  it (owner role plus an app role of its own, post_migrate running) and checks:
  - `migrate --check`;
  - every table's trigger, and the app role owning nothing and only reading the log;
  - the 17 rights before setup_roles, the numbering row, and the customs default;
  - the trigram indexes by the names the history gives them;
  - every column, constraint (incl. deferrable), index and sequence of the project's tables against a schema built
    from the models alone in the same database.

  Before the long run I proved it on a copy of sq_new (`proof/fb_harness.py`), where it passed (`Ran 1 test in
  43.795s OK`). It caught each mutation: a dropped check constraint plus an FK made not deferrable (constraints
  differ), a dropped trigger (`['purchasing_approvaltier'] != []`), and a dropped trigram index.
  On the final tree it passed in the PostgreSQL run of the three tagged tests (below).
- Untagged tests that named the history:
  - core/tests_review_audit test_p01 now reads the loader's project state;
  - gst/tests_rcm_cutover lost its module-level import of accounting 0033 and the one test of that step;
  - manufacturing/tests_trace, purchasing/tests_review_purch test_08 and sales' seed test went with their steps;
  - imports/tests.py:892 is unchanged: under replaces, core 0047 is still recorded.

**Gate scripts.**

- `migneeded.py`: TAGGED now also matches `tags = {"migration"}` (a gap from before the squash; new test
  `test_a_class_tagged_by_its_tags_attribute_runs_its_app`, which fails with the old pattern).
- `lane.sh` mig section: comment rewritten; per-app limit from 18000 to 7200 s (one build from the history); the
  PostgreSQL step from 3000 to 10800 s, since it builds the history twice (the test database, and the fresh
  build's `test_erp9_fresh`). Both are about twice what one build took in this rehearsal under load (2822 to 3178
  s). The stopped agent had 3600 and 5400, which one loaded build (3178 s on SQLite) nearly used up.
- `gateline.py`: refuses a mig lane in which web was needed and the fresh build was not among the PostgreSQL tests,
  and says "with the fresh build" in the Gate line. After the restart it was tightened: the stopped agent's check
  asked only while web had a tagged test counted, so a lane whose web tests were all deleted passed. Now it asks
  whenever web is needed, counted or not. Three tests in tests_lane.py: a lane with the fresh build passes and
  says so; one without it is refused; one with no web tests at all is refused, and run against the stopped
  agent's gateline that last one fails (`AssertionError: 0 == 0`, it exited 0).
- `migcount.py` docstring and `scripts/gate/README.md` brought up to date.
- `python3 -m unittest scripts/gate/tests_migneeded.py scripts/gate/tests_lane.py scripts/gate/tests_depsaudit.py`:
  `Ran 61 tests in 20.713s` `OK` (after the last lane.sh change).
- `migcount.py`: `core 1 / web 2 / total 3`; skips: the books' log test and the fresh build.

**audit_invariants.** No check reads the migration history by name. The one that counts migration files as callers
(the trigram helper) still sees `trigram_indexes` called, from the four special migrations. Run on the final tree
(`rh2/audit.log`, `PYTHONPATH=scripts/gate ... audit_invariants --settings=fastsettings`):
`No invariant findings.`, `exit=0 seconds=2337.881298784`; then `makemigrations --check --dry-run`: `No changes
detected`, `makemigrations exit=0`.

**Docs.**

- CLAUDE.md: the line on migration test counts and costs, with the fresh build's measured time.
- RUNBOOK.md: new section "A database built before the squash". Reach the last version before the squash first
  (with a command that finds its tag), then update. The refusal names this section.
- docs/RISKS.md: row O879 removed.
- Comments that named deleted migrations reworded (ledger_log, purchasing/models.py, setup_roles, chatter, one
  imports test docstring). Comments that describe data made before an old step (msme.py, roles.py,
  purchasing/models.py and apps.py) stay: such data can still exist in a database built before the squash.

**Checks on the final tree**, each read off its output (raw files under `rh2/`):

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
  --settings=fastsettings --exclude-tag migration --parallel 2`: `Found 2092 test(s)`, `Ran 2092 tests in
  9718.770s`, `OK (skipped=328)`, `exit=0 seconds=9744.158586540`. The brief's command sets no Chromium, so the
  browser tests are among the skipped; the skips were not itemised.
- `migcount.py`: `core 1`, `web 2`, `total 3`; `--skips`: the books log test and the fresh build.
- Every test module in the tree imports (`imported 717 of 717 test modules`), and pyflakes finds no unused or
  undefined name in the changed test files, the new modules or the fresh migrations (only purchasing/models.py's
  existing re-export imports). The other apps' changed test files were not run: the brief leaves the whole suite
  to the gate.
- registercheck over `57248f7c..HEAD`: `register: 0 row(s) named fixed and still open`, exit 0.

## The surveys' open questions, answered from the code

1. **replaces or a reset?** replaces (decision 2). Django 5.2 tolerates the replaced files being absent when all or
   none are recorded (`remove_replaced_nodes`), so the 605 files are deleted. Under replaces a fresh build records
   every replaced name: sq_new has `core 0047_followup_raised_by_a_rule` recorded. So `chatter.rule_arrived`,
   go_live_check's to-dos line, the audit exemption and imports/tests.py:892 keep working and are kept.
2. **The six untagged tests**: handled as listed above.
3. **The guarded-rights seed**: kept, all 17, with module-level GUARDED; `EveryGuardedRightIsSeededTests` and
   `tests_second_factor` keep it honest (a partial seed would switch off second_factor's fallback, the g124 hole).
4. **web's migration depends on every app's last migration at squash time, never on later ones**: confirmed and
   written so by the script (C2). It also answers the other question: depending on every app, its `create()` sees
   every table even under a bare MigrationExecutor.
5. **pg_trgm refused**: behaviour unchanged (prints and carries on). Whether the plant's first database should
   refuse instead is a decision for the owner, not part of a squash.
6. **Names**: `0001_squashed_2026` and so on, never an old name, so no old migration is taken for a fresh one.
7. **The no-ops** (purchasing `keep_unkept_due_dates`, `record_posted_totals`, the TCS legacy refusal): kept. Under
   replaces, databases built before the squash continue, and these act on them. `core/tests_schema_window.py` went
   (dead).
8. **Migration-only seeds other code also makes**: Scale bridge dropped (setup_roles); DocumentNumbering kept
   (C4); view_every_customer comes from Meta.permissions via create_permissions.
9. **RISKS rows about data made before a named step** (O248, O375, O763, the upgrade notes): left open. A database
   built before the squash continues under replaces and can still hold such data. Only O879 is removed.
10. **migneeded's regex**: widened, and the core class converted to `@tag` as well.
11. **Where the fresh-build check lives**: a migration-tagged PostgreSQL-only test, so lane.sh's existing
    PostgreSQL step runs it (on erp9's test database: `test_erp9`, `test_erp9_fresh` and the role
    `test_erp9_fresh_app`, all dropped after). gateline refuses a lane without it.

## What the real squash after wave 3 must do

This branch is a rehearsal: it is not merged. On the tree with all three waves:

1. Cherry-pick the first commit (`scripts/squash_migrations.py`, `scripts/squash_classified.py`) and run
   `scripts/squash_migrations.py --check`. It will refuse, naming each operation wave 3 added (RunPython, RunSQL
   and the rest) and any classified file wave 3 edited. Classify each in `scripts/squash_classified.py`
   (OPERATIONS with a verdict and a reason, FILES with its sha256, and CARRIED with frozen source for anything a
   database built from nothing needs), list any new pre/post_migrate hook, migrations-package helper or
   django_migrations reader, and repeat until `--check` passes. Do not widen a pattern to make it pass: each line
   it names is one to read.
2. Run the script on a clean checkout (it refuses a dirty one) and commit what it wrote, as `009e17c3` was. Check
   that web's special migration depends on every app's last fresh migration and nothing later.
3. Cherry-pick the third commit and resolve it against wave 3: delete wave 3's step tests (each migration-tagged
   class that migrates to a named step), rewrite any untagged test the script's closing list names, and keep the
   guard, the fresh-build test, the gate changes and the docs. The RISKS row O879 comes off in that push, which
   registercheck needs since the subjects name it.
4. Re-prove on the integrated tree: (a) and (b) against a database built with the integrated tree's old history,
   (c) on a copy of that database, (d) on SQLite, (f) with a fake operation; then the PostgreSQL migration-tagged
   run, audit_invariants and makemigrations --check.
5. erp_dev, the demo databases and any backup built before the squash first reach the last commit before it
   (RUNBOOK.md, "A database built before the squash"); a database one migration short is refused (core.E879).
6. Gate it with all three waves. The mig lane then builds the history four times (SQLite for core, SQLite for web
   only to skip its two PostgreSQL tests, the PostgreSQL test database, and the fresh build): at the rehearsal's
   loaded speed about 3,000 seconds each, about 12,000 in all (3 h 20 min), where g135's lane was heading for ten
   hours. A quiet gate machine should do better; that is still to be measured.
   Skipping the SQLite run of an app whose every tagged test is PostgreSQL-only would save one build (see
   Unresolved).

## Unresolved

1. **This is a rehearsal.** The branch is local and not pushed; the three commit messages carry `Gate: {GATE}`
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
   sq_partial, sq_short) with the role sq_app; the real squash rebuilds its own on the integrated tree.

## Corrections (after the independent review, 27 December)

The review left fourteen findings, R1 to R14. I checked each one on this tree before changing anything.
R1, R3, R4, R5 and R6 are fixed. R2 is refuted as stated: makemigrations cannot write an old name. A
hand-named file still can, and two checks now catch that. Of the notes, R7 to R12 are done (R10 is fixed in
code). R13 and R14 are steps in "Running it after wave 3" below.

Every proof below ran on the corrected working tree on top of 61a927cd, before it was committed as the four
commits listed at the end. `dirty=29` in the logs is these changes. Every log and output named here is under
`/tmp/claude-0/s/887869910331/scratchpad/squash/fx/`.

### R1, the classification passed lookalikes and unusual Migration attributes: fixed

Confirmed. `special()` only compared `type(op).__name__` with STANDARD, and nothing else read the Migration
class or the module.

How it is fixed, in `scripts/squash_migrations.py`:

- `special()` now treats an operation as standard only when its class lives in
  `django.db.migrations.operations.*` and `type(op) is getattr(django.db.migrations, name)`. A same-named class
  from anywhere else is reported as "AddField (a class of apps.inventory.migrations.0065_fake_lookalike, not
  Django's own)". A subclass of a Django operation is reported the same way. So is a contrib operation such
  as `TrigramExtension`: it has to be classified like a RunPython.
- New `shape_problems()`. It parses each migration module (AST) and reads the loaded Migration object, and
  refuses:
  - any class other than the top-level Migration;
  - a Migration whose base is not `migrations.Migration`, in the source or at runtime;
  - any body item other than a docstring, `initial`, `dependencies` or `operations`;
  - `run_before`, `atomic` other than True, or `replaces`, even when inherited.
- Each such shape counts as UNCLASSIFIED unless `SHAPES` in `scripts/squash_classified.py` lists it with a
  reason. A listed shape also needs its file's sha256 in FILES. It is CHANGED when that hash moves, and STALE
  when the shape is no longer found.
- `SHAPES` is empty: the history to 57248f7c has none. An AST scan of all 605 modules found Migration body
  names `initial` 11, `dependencies` 605, `operations` 605, nothing else, and no other class.

Tests: the new `apps/core/tests_squash_script.py` checks `special()` and `shape_problems()` on:

- the reviewer's three fakes;
- a migration inheriting `atomic = False` and `replaces` from a base;
- a contrib operation;
- a lookalike whose `__module__` is forged to `django.db.migrations.operations.fields`;
- a plain migration (accepted).

Proof (f), re-run in the scratch worktree /home/user/work/sq-old (57248f7c, the old history) with the
corrected scripts copied in:

- the reviewer's three fakes added (`out/f_three.out`): exit=1, "old history: 608 migration files ... REFUSED:
  6 problem(s)". The problems are:
  - `inventory/0065_fake_lookalike#0: AddField (a class of ..., not Django's own)`;
  - `purchasing/0109_fake_subclass_index#0: AlterModelOptions (a class of ..., not Django's own)`;
  - `inventory/0065_fake_lookalike:class AddField`;
  - `purchasing/0109_fake_subclass_index:class AlterModelOptions`;
  - `manufacturing/0100_fake_run_before:run_before`;
  - `manufacturing/0100_fake_run_before:atomic`.
- with the reviewer's RunSQL and RunPython fakes as well (`out/f_five.out`): exit=1, "610 migration files ...
  REFUSED: 8 problem(s)". The 6 above, plus `hr/0056_fake_runsql#0: RunSQL` and
  `sales/0111_fake_runpython#0: RunPython`.
- fakes removed (`out/f_none.out`): exit=0, "old history: 605 migration files in 12 apps; special
  operations: 92 {"carry-schema": 7, "carry-seed": 4, "drop": 64, "regenerated": 17}; RunPython 75 / every
  special operation is classified and every classified file is the one read".

### R2, a later migration can take an old name: refuted as stated; the hand-written case is now checked

The danger is real only for a name typed by hand. The reviewer's example was a hand-named file:
`hr/0002_alter_leaverequest_options.py` gives `CircularDependencyError`.

makemigrations cannot produce that name. Django's `MigrationAutodetector.parse_number` reads any name matching
`.*_squashed_(\d+)` as "squashed up to that number". So after `0001_squashed_2026`, the next number is 2027.

Shown in a scratch copy of this tree (`t_next`), after a change to LeaveRequest's Meta:

- `makemigrations hr --dry-run` printed `apps/hr/migrations/2027_alter_leaverequest_options.py`;
- `makemigrations hr --empty` wrote `2027_auto_20261227_0446.py`.

The suggested renumbering (`accounting 0052_squashed_2026`, ...) would change nothing for makemigrations: the
name still ends in `_squashed_2026`, so the next migration is still 2027. Not renumbered.

What is added, so the hand-written case is named instead of breaking the graph:

- step 7 (`child_verify`) refuses a fresh leaf whose number does not pass every old number of its app;
- `apps/core/tests_squash_guard.py`, `NoLaterMigrationTakesAReplacedNameTests`:
  - `test_no_migration_on_disk_is_named_as_one_replaced` reads the files without building the graph, so it
    names the clash rather than failing with a cycle. In the scratch copy with the reviewer's hr file, it
    printed "hr.0002_alter_leaverequest_options takes a name hr.0001_squashed_2026 replaces";
  - `test_makemigrations_numbers_the_next_one_past_every_replaced_name`.
- CLAUDE.md now says the first migration after the squash is numbered 2027 and why.

### R3, the fresh migrations named seven project mixins the old history never imported: fixed

Confirmed. The rehearsal's fresh files named 19 project objects. Nine of them were mixin classes in `bases=`:
the reviewer's seven, plus DatedRate and SpecificationMixin, which the old history also named. All nine are
plain classes, not models, and carry no fields.

How it is fixed:

- Step 5 runs makemigrations with `ModelState.from_model` wrapped (`mixins_left_out()`): bases leave out any
  plain class from `apps.*` that is not a model, as Django's documentation allows for mixins with no fields.
- New `FRESH_REFS` in `scripts/squash_classified.py`. It lists the project code the fresh history may name, each
  with its reason: 10 entries, the rule included.
- Two places compare what is named with `FRESH_REFS`, in both directions, and fail as FRESHREF:
  - `--check` works out what the fresh history will name, from the state and the carried code;
  - step 7 reads what the written files actually import (`source_refs`).
- Before relying on this, I checked that no carried RunPython uses a model that has one of the nine mixins.

Re-run of the script on the old history:

- `out/squash_run.out`: exit 0, "verified: 605 old names each replaced once by 21 fresh migrations; one leaf an
  app; the next makemigrations past the replaced numbers; project code named: 10, each in FRESH_REFS;
  makemigrations --check clean".
- The rewritten files differ from the rehearsal's only in bases, the imports bases used, and the "Generated by"
  line: 15 files, 15 insertions, 68 deletions. The names and the special migrations are unchanged.
- The rehearsal's own fresh files would now be refused: 9 names not in FRESH_REFS (PaidChallan, DatedRate,
  AsksTheRestatement, LateByItsInstallments, RealisedOnItsOwnDay, ChangesWithinItsApproval, VoidedNotDeleted,
  SpecificationMixin, PlacedWhereTheGoodsGo).
- A `tests_squash_script` test checks that the fresh files name exactly FRESH_REFS.

### R4, the documented pre_migrate guard was not what refused: fixed

Confirmed: Django renders the applied state before it sends pre_migrate. The pre_migrate receiver is gone.

How it is fixed:

- New `apps/core/management/commands/migrate.py`. It subclasses Django's migrate, and `handle()` first calls
  `squash_guard.refuse_a_history_stopped_part_way()`. That covers `--skip-checks` and `call_command`, before
  anything reads the history.
- Check core.E879 stays for `manage.py migrate` and `manage.py check`.
- The docstring says which of the two answers when, and why pre_migrate is not used.

Tests:

- `test_a_migrate_that_skips_the_checks_is_refused_by_the_command_itself`, for sales and hr:
  - control: Django's own migrate on a recorder one name short fails with "was declared with a lazy
    reference";
  - ours: `call_command("migrate")` raises CommandError naming the missing migration and the tag, and never
    builds a MigrationExecutor.
- Mutation check: with migrate.py moved away, the tests gave FAILED (failures=2), "migrate read the history".

Live, on copies of sq_rv_old with one row deleted, migrate run three ways each (`logs/guard.log`):

| Row deleted | manage.py | --skip-checks | call_command | Rows before / after |
|---|---|---|---|---|
| sales.0110_credit_note_names_its_return | exit=1, E879 | exit=1, CommandError | exit=1, CommandError | 622 / 622 |
| hr.0055_papers_training_accidents | exit=1, E879 | exit=1, CommandError | exit=1, CommandError | 622 / 622 |
| accounting.0051_bank_rules | exit=1, E879 | exit=1, CommandError | exit=1, CommandError | 622 / 622 |
| web.0003_every_table_logged | exit=1, E879 | exit=1, CommandError | exit=1, CommandError | 622 / 622 |

Every one of the 12 runs names `pre-squash-2026`, shows 0 lazy-reference ValueErrors and 0 Applying lines. The
reviewer saw the ValueError on the sales and hr rows.

### R5, the RUNBOOK's describe pipeline finds no tag: fixed

Confirmed: there is no tag reachable from 2978297a.

How it is fixed:

- `SQUASH_TAG = "pre-squash-2026"` in `scripts/squash_classified.py`.
- The script refuses a real run (anything but `--check` and `--rehearsal`) until `refs/tags/pre-squash-2026`
  names HEAD. HEAD is the last commit with the old history and the scripts, so the tag lands on the parent of
  the squash commit.
- The refusal (`squash_guard.BEFORE_THE_SQUASH`), RUNBOOK.md ("A database built before the squash":
  `git checkout pre-squash-2026`; the backup restores at that tag) and CLAUDE.md all name the tag. The describe
  pipeline is gone.
- A test checks that the guard's tag and the script's tag are the same, and that the RUNBOOK has
  `git checkout pre-squash-2026`.

The tag is not made on this local rehearsal branch. The real squash makes it and pushes it: see the steps below.

### R6, O879 deleted while its premise is not met: fixed

Confirmed. Counted on disk (`opcount.py`): the fresh history is 21 migrations and 1,389 operations, against 605
migrations and 2,197 operations before. Building is per operation, which is why a build is about a third
faster and not ten times.

New row O880 in docs/RISKS.md ("What the squash of 2026 (O879) did not change"). It records:

- the operation counts, and the largest fresh migrations (manufacturing 0001 with 311 operations, accounting
  0002_links 210, sales 0001 167);
- the measured builds: PostgreSQL with two roles 2,683.5 / 4,701.7 s before and 1,795.5 / 2,922.5 s after;
  SQLite 4,988 s before and 3,178 s after;
- that the lane still builds the history at least three times;
- that step tests come back with each new migration;
- the options: TEST MIGRATE=False for lanes that need no history, skipping web's SQLite build, fewer and larger
  operations, a later squash.

O879 stays off, since the commits name it. On the real squash its id must be checked again: wave 3 may have
used O880.

This correction's own build from the fresh history took 1,677.4 s (PostgreSQL, two roles, load 12 to 19).

### R7, the fresh-build test could not see a lost trigram carry or a missing grant: fixed

`apps/web/tests_fresh_build.py` changes:

- `TRIGRAM_INDEXES` is now a literal list of the 22 names, read off sq_rv_old (the old history). Both the
  "found equals expected" check and the schema-diff exemption use the list, so a lost carry, or a change to
  `trigram._name()`, fails the test.
- The app role, asserted exactly:
  - every table except the log has SELECT, INSERT, UPDATE and DELETE;
  - the log (`core_ledgerchange`) has SELECT only, and `core_recordevent` has INSERT and SELECT only;
  - no table has TRUNCATE, TRIGGER or REFERENCES;
  - every sequence except the log's has USAGE, SELECT and UPDATE;
  - the two default-privilege rows: S with SELECT, UPDATE, USAGE; r with DELETE, INSERT, SELECT, UPDATE.

I ran the same queries (`grants.sql`) against both histories before writing the test:

| Database | Tables with SIUD | Tables with TRUNCATE/TRIGGER/REFERENCES | Sequences without the three | Default privileges |
|---|---|---|---|---|
| sq_rv_old (old history) | 458 | 0 | 0 of 459 | S 3, r 4 |
| sq_fx_new (this tree) | 458 | 0 | 0 of 459 | S 3, r 4 |

The test itself passed in the PostgreSQL migration-tagged run below.

### R8, the carried operations call live code: done (recorded)

`FRESH_REFS` lists the live imports with their rule:

- `apps.core.ledger_log` `create`, `grant_app`, `drop`, `product_tables`, `_Exact`;
- `apps.core.trigram.trigram_indexes`;
- the two upload-path functions and the sealed fields, which the old history named too.

The rule: CREATE_LOG and `trigram._name` must keep working at the squash's position in the history. A change
that breaks this is caught by tests_fresh_build, which now pins the 22 index names and the grants.

The SQL is not frozen into the migrations. The same functions bring existing databases up to date after every
migrate (`grant_after_migrate`), so two copies would drift apart.

### R9, the Scale bridge reason undersold what goes: done

The manufacturing/0086 DROP reason now says the migration also makes the Scale bridge group on a fresh
database, and that setup_roles makes it with its right at every start (deploy/entrypoint.sh).

The rows comparison below shows the group and its permission row as the only seed missing from a fresh build.

### R10, `migrate purchasing zero` exited 1: fixed

Confirmed by reading `keep_unkept_due_dates`: post_migrate is sent after `migrate purchasing zero` too, and
nothing checked that the table was still there. It now returns when `purchasing_bill` is not in the
connection's table names.

Tests:

- new `test_after_migrate_purchasing_zero_there_is_no_bill_to_keep`;
- with the guard removed, it failed with "AssertionError: read the bills".

Live, on a copy of sq_fx_new (`logs/zero.log`): 

- before: django_migrations 644 rows (21 fresh), 455 change-log triggers, 22 trigram indexes, 460 tables;
- `migrate purchasing zero`: exit=0 in 1216.9 s, 0 error lines (the reviewer's run exited 1 here);
- afterwards: 524 rows, 15 fresh, 0 triggers, 16 trigram indexes, 408 tables;
- migrating back: exit=0 in 359.1 s; `migrate --check` exit=0;
- afterwards: 644 rows, 21 fresh, 455 triggers, 22 trigram indexes, 460 tables;
- catalogue and normalised pg_dump against sq_fx_new: 0 and 0 lines differ.

The fix is in the same commit, so no RISKS row is needed.

### R11, column order differs between the histories: done

Re-measured on this tree (`colorder.py sq_rv_old sq_fx_new`): "tables 460 / 460; column order differs in 196
(same columns, other order: 196)"; "dropped-column slots: sq_rv_old 13 in 9 tables; sq_fx_new 1".

RUNBOOK.md, in the restore section, now says to move data between the two histories only with pg_dump and
pg_restore, never with COPY or INSERT without a column list.

### R12, still_naming() looked only at apps/: done

`still_naming()` now scans:

- `apps/` Python files;
- `scripts/` Python and shell files;
- `docs/*.md` (not `docs/handoff/`);
- the root `*.md`.

It matches both paths (`apps/hr/migrations/0039_...`) and prose (`hr 0039`). The squash run listed 53 lines
(`out/squash_run.out`).

`scripts/gate/tests_migneeded.py` now uses `apps/hr/migrations/0099_x.py` and
`apps/accounting/migrations/0099_x.py` instead of real old names. Its remaining `0001_initial` names belong to
the small repository the test builds for itself.

### R13, wave 3 needs new carried seeds and a new app: accepted

Not re-run here: the wave-3 tips belong to other worktrees. Folded into the steps below:

- frozen values for the obligation rules, the realisation period and the dated GST and TDS figures, carried
  with tests;
- the portal app's triggers and grants;
- web's special migration after portal's last fresh migration.

### R14, the full suite has not run over the fresh history: accepted

Not run here. It is many hours on PostgreSQL, and the brief's list of proofs does not include it. It is a
required step before the real squash lands: see below.

### Re-run proofs, corrected tree

All runs were on the working tree above, under `nice -n 19`, with load 12 to 26 from other agents' runs.

- **Classification** (sq-old with the corrected scripts): exit 0 with no fakes, exit 1 with them (R1 above).
- **Script run on the old history** (`--rehearsal --allow-dirty`): exit 0, 605 names replaced once by 21 fresh
  migrations, project code named 10, makemigrations --check clean.
- **(a)/(b) PostgreSQL, two roles**: sq_fx_new built from nothing, exit=0, 1677.4 s, 39 applied,
  django_migrations 644 rows (21 fresh). Against sq_rv_old (the old history, two roles):
  - catalogue 0 lines differ, normalised pg_dump 0 lines differ;
  - trigram indexes 22, names 0 lines differ;
  - rows: 2,223 old against 2,233 new. With timestamps masked, 18 lines differ: the Scale bridge group and its
    permission (R9), and the change-log events of the seeds. The fresh history makes all its seeds after the
    edit log exists, so it records 19 events where the old history recorded 7.
  - Against the rehearsal's own fresh build (sq_rv_new): catalogue 0, dump 0, rows with timestamps masked 0.
    The bases change altered nothing in the database.
- **(c) replaces**: sq_fx_c, a copy of sq_rv_old (623 rows, 0 fresh names), migrated with the new code:
  - migrate exit=0, "No migrations to apply.";
  - migrate --check exit=0;
  - showmigrations: [X] 39, [ ] 0, 21 squashed lines;
  - makemigrations --check "No changes detected";
  - afterwards 644 rows, 21 fresh names;
  - catalogue, normalised dump and rows against sq_rv_old: 0, 0 and 0 lines differ.
- **(d) SQLite**: built from nothing, exit=0, 1612.95 s, 39 applied. Against the reviewer's old-history SQLite
  file:
  - schema 11,313 / 11,313 lines, 0 only on either side;
  - rows 2,223 / 2,233 (only old 10, only new 20, the same seed differences plus timestamps);
  - migrations 623 / 644.
  - Against the rehearsal's fresh SQLite: schema 0 and 0, sequences 0 and 0.
- **Guard** (R4 table): 12 refusals, every one naming the tag, rows unchanged.
- **Gate script tests** (`python3 -m unittest scripts/gate/tests_migneeded.py scripts/gate/tests_lane.py
  scripts/gate/tests_depsaudit.py`): "Ran 61 tests in 12.426s" OK.
- **audit_invariants** (fastsettings): "No invariant findings.", exit=0, 1403.2 s.
- **makemigrations --check --dry-run**: "No changes detected", exit=0.
- **New and changed tests** (fastsettings, tests_squash_guard, tests_squash_script, purchasing
  tests_msme_interest): "Ran 49 tests in 53.919s" OK.
- **Migration-tagged tests on PostgreSQL** (one role, as the lane runs them): "Ran 3 tests in 1637.936s" OK, exit=0, 3398.4 s in all (`logs/mig_pg.log`). The three tests are guarded rights seeded and taken back, the change log's round trip, and the fresh build with the pinned names and grants. The rehearsal's run was "Ran 3 tests in 3247.887s".
- **SQLite sanity run** (core, accounting and web; fastsettings, --exclude-tag migration, --parallel 2):
  "Ran 2106 tests in 4660.905s" "OK (skipped=328)", exit=0 (`logs/suite_sqlite.log`). The rehearsal ran 2,092; the 14 more are the new tests in core.
- **registercheck 57248f7c HEAD**: "register: 0 row(s) named fixed and still open". No commit subject names O880.

### Commits

Four commits on claude/erp-squash-rehearsal, after 61a927cd. They are local and not pushed, and each ends
`Gate: {GATE}`:

- `49414241` squash (O879): the classification refuses lookalike operations, odd migrations and project code
  it does not list (C1: the two scripts);
- `36c40c9e` squash (O879): the fresh migrations written again, their bases without the project mixins (C2);
- `9e1c3d7a` squash (O879): migrate itself refuses a history stopped part-way, at the tag pre-squash-2026 (C3:
  the guard, the migrate command, the tests, RUNBOOK, CLAUDE.md, RISKS O880, tests_migneeded);
- `5f6ca0b6` squash (O879): migrate purchasing zero no longer reads the bills' table it has just dropped (C4).

Against 61a927cd: 29 files changed, 717 insertions, 167 deletions. The committed tip is the tree every proof
above ran on: nothing was edited while they ran, and the tree was clean after the last commit.

The scratch databases made here are all dropped, with the role sq_fx_app:

- sq_fx_new, sq_fx_c, sq_fx_z;
- the four sq_fx_g_* copies;
- the test lane's sq_fx_tmig and sq_fx_tmig_fresh, with its role.

The reviewer's sq_rv_old, sq_rv_old1, sq_rv_new and sq_rv_new1, with the roles sq_rv_bold and sq_rv_bnew, are
left as the review left them. The scratch worktree /home/user/work/sq-old is back to a clean 57248f7c.

## Running it after wave 3

Run this on the integrated tree, once all three waves are merged and the gate is idle. `W` is a clean worktree
at that tip. Run each step only after the one before it has printed what it should.

1. **Bring the scripts.** Make a branch at the integrated tip and take the script commits from this branch:
   `git switch -c claude/erp-squash-2026 <tip>`, then `git cherry-pick 2978297a 49414241`. Those are the
   scripts and their corrections. Do not take 009e17c3 or 36c40c9e: they are this tree's generated
   migrations.
2. **Classify wave 3.** Run `nice -n 19 .venv/bin/python scripts/squash_migrations.py --check`. It exits 1 and
   names every new special operation, shape, helper, hook or name reader. The review saw, on the wave-3 tips:
   - core 0063 RunPython;
   - manufacturing 0100 and 0101 RunPython;
   - accounting 0052 RunPython, and the 0053 DatedRate CreateModels;
   - gst 0019, two CreateModels and a RunPython;
   - purchasing 0111 (seeds ObligationRule rows);
   - sales 0111 #7, and sales 0112 (seeds RealisationPeriod);
   - the new portal app.

   Classify each one in scripts/squash_classified.py:
   - OPERATIONS: a verdict and a reason.
   - FILES: the sha256.
   - CARRIED: frozen literal values for every seed that a database built from nothing needs. That includes the
     obligation rules, the realisation period, and the dated GST and TDS figures. No seed may import live code.
   - SHAPES: any shape `--check` reports.
   - FRESH_REFS: only if a carry truly needs live code, with the rule it must keep.

   Repeat until `--check` exits 0. Never widen a pattern to make it pass. Commit: "squash (O879): the
   classification read against wave 3".
3. **Tag the last commit with the old history.** It must be this commit, with the scripts and before any
   migration changes:
   `git tag -a pre-squash-2026 -m "The last commit with the migration history before the squash of 2026" HEAD`.
   It is pushed with the squash (`git push origin pre-squash-2026`) when the owner pushes. The guard's refusal,
   the RUNBOOK and every database still on the old history depend on it.
4. **Squash.** On the clean checkout, run `nice -n 19 .venv/bin/python scripts/squash_migrations.py`. It refuses
   if the tree is dirty, if the tag is not on HEAD, or if the models have an undescribed change. Read its output:
   - the `verified:` line: every old name replaced once, one leaf per app, the next number past the replaced
     ones, project code named = FRESH_REFS, makemigrations --check clean;
   - the closing list of files that still name the old history.

   Check that web's special migration depends on portal's last fresh migration:
   `grep -A 20 dependencies apps/web/migrations/0001_squashed_2026_special.py`. Then
   `git add -A apps/*/migrations` and commit: "squash (O879): each app's history replaced by fresh migrations,
   written by the script".
5. **The rest of the change.** Cherry-pick 61a927cd, 9e1c3d7a and 5f6ca0b6, resolving against wave 3:
   - Delete wave 3's step tests: each `@tag("migration")` class that migrates to a named step
     (`grep -rln 'tag("migration")' apps`). Rewrite any other test the closing list names.
   - Add to apps/web/tests_fresh_build.py:
     - each new carried seed, with its values;
     - any new trigram index, in TRIGRAM_INDEXES, read off a database built at pre-squash-2026
       (`select indexname from pg_indexes where indexname like '%\_trgm' order by 1`);
     - portal's tables: their triggers and grants are covered by the existing assertions over every table.
   - O879 comes off in this push. Register the build-cost row (O880 here) with the next free id
     (`grep -o '^| O[0-9]*' docs/RISKS.md | sort -t O -k2 -n | tail -1`). Never name it in a commit subject
     while it is open: registercheck would refuse the push.
6. **Prove it.** Use the scripts under fx/ (build_pg.sh, compare.sh, proof_c.sh, guard.sh, zero.sh,
   sqlite/build.sh) with new `sq_` names:
   - (a)/(b): build sq_x_old from a worktree at pre-squash-2026 (`git worktree add --detach ../sq-x-old
     pre-squash-2026`, link .venv) and sq_x_new from the squash tip, both with two roles:
     `DATABASE_OWNER_URL=postgres://erp:erp@localhost:5432/<db>
     DATABASE_URL=postgres://<role>:<pw>@localhost:5432/<db> ERP_DATABASE_AS_OWNER=1 nice -n 19 .venv/bin/python
     manage.py migrate --noinput`. Compare catalogue, normalised pg_dump and rows: expect 0 and 0, and rows
     differing only in the Scale bridge group and the change-log events of the seeds.
   - (c): `CREATE DATABASE sq_x_c TEMPLATE sq_x_old`, then migrate with the squash tip. Expect "No migrations to
     apply.", `migrate --check` exit 0, `makemigrations --check` clean, and 0 lines different.
   - The guard: delete one django_migrations row from a copy, then migrate three ways (manage.py,
     --skip-checks, call_command). Each must refuse and name pre-squash-2026, with rows unchanged.
   - (d): a SQLite build from each history, schemas compared.
   - (f): `--check` in a scratch worktree at pre-squash-2026 with the review's fakes added: exit 1, naming each.
   - The PostgreSQL migration-tagged tests: `DATABASE_URL=postgres://erp:erp@localhost:5432/<db> nice -n 19
     .venv/bin/python manage.py test --tag migration --parallel 1`.
   - audit_invariants, `makemigrations --check --dry-run`, `python3 -m unittest scripts/gate/tests_*.py`, and
     `python3 scripts/gate/registercheck.py <base> HEAD`.
   - R14, before it lands: the whole suite once over the fresh history, without fastsettings:
     `DATABASE_URL=postgres://erp:erp@localhost:5432/<db> nice -n 19 .venv/bin/python manage.py test apps
     --exclude-tag migration --parallel 2`, and again with `DJANGO_TIME_ZONE=Asia/Kolkata`.
7. **Databases on the old history** (erp_dev, demo databases, backups). Each runs `git checkout
   pre-squash-2026` and migrates there, then migrates at the squash tip, which records the fresh names. A
   database one migration short is refused, naming the tag.
8. **Gate it** with all three waves. Each commit's `Gate: {GATE}` takes the gate's id once every lane prints OK
   on the same tip.
