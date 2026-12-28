# Squash rehearsal (O879), waves 1+2, on 57248f7c

Worktree `/home/user/work/sq-rehearsal`, branch `claude/erp-squash-rehearsal`, local only (not pushed). Every number
below was read off the output of a command; the raw outputs are under
`/tmp/claude-0/s/887869910331/scratchpad/squash/rh/`. The machine had 4 CPUs and a load average of 15 to 26 from
other agents' runs the whole time, so the timings are slow: compare them with each other, not with a gate.

## Result

{RESULT}

## Commits

| commit | what |
|---|---|
| `2978297a` | the script and its classification: `scripts/squash_migrations.py`, `scripts/squash_classified.py` |
| `009e17c3` | the squash: 605 old files and `_holds_money.py` deleted, 21 fresh migrations written by the script |
| `{C3}` | tests, the mid-history guard, gate scripts and docs |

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
  458 `GRANT ALL ... TO erp` and 458 `GRANT SELECT,INSERT,DELETE,UPDATE ... TO sq_app`; `GRANT SELECT` on the log,
  `GRANT SELECT,INSERT` on the edit log (`core_recordevent`), `GRANT USAGE` on the schema, and two
  `ALTER DEFAULT PRIVILEGES`. This is the app
  role's grant set, made only when an app role is named.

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

{E_TEST}

Where the new history's time goes, from the recorded times in sq_new (seconds): manufacturing 0001 833.3,
purchasing 0001 490.0, gst 0002_links 390.7, sales 0001 315.6, planning 0002_links 246.5, assets 0002_links 189.3,
inventory 0001 136.8, accounting 0002_links 85.4, hr 0001 74.0, quality 0001 52.3. Everything else is under 25.
The cost is Django's, not the database's. Every operation clones the project state, and every AddField of a
relation re-renders each model related to it. A `_links` migration is nothing but such fields, applied when
nearly all 426 models are in the state: gst 0002_links (72 AddField, 15 AddConstraint) took 390.7 s, about 4.5 s an
operation. **So the squash makes a build from nothing about a third faster, not ten times.** The gate's gain is
elsewhere: the 71 migration-tagged tests that each undid and redid the history after their own step are gone. 3
remain, and each builds the history once or twice.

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
- Untagged tests that named the history:
  - core/tests_review_audit test_p01 now reads the loader's project state;
  - gst/tests_rcm_cutover lost its module-level import of accounting 0033 and the one test of that step;
  - manufacturing/tests_trace, purchasing/tests_review_purch test_08 and sales' seed test went with their steps;
  - imports/tests.py:892 is unchanged: under replaces, core 0047 is still recorded.

**Gate scripts.**

- `migneeded.py`: TAGGED now also matches `tags = {"migration"}` (a gap from before the squash; new test
  `test_a_class_tagged_by_its_tags_attribute_runs_its_app`, which fails with the old pattern).
- `lane.sh` mig section: comment rewritten; per-app limit from 18000 to 3600 s; the PostgreSQL step 3000 to 5400 s,
  since it builds the history twice (the test database, and the fresh build's `test_erp9_fresh`).
- `gateline.py`: refuses a mig lane in which web was needed and the fresh build was not among the PostgreSQL tests,
  and says "with the fresh build" in the Gate line. New tests in tests_lane.py: the old gateline passed such a lane
  (exit 0); the new one refuses it.
- `migcount.py` docstring and `scripts/gate/README.md` brought up to date.
- `python3 -m unittest scripts/gate/tests_migneeded.py scripts/gate/tests_lane.py scripts/gate/tests_depsaudit.py`:
  `Ran 60 tests ... OK`.
- `migcount.py`: `core 1 / web 2 / total 3`; skips: the books' log test and the fresh build.

**audit_invariants.** No check reads the migration history by name. The one that counts migration files as callers
(the trigram helper) still sees `trigram_indexes` called, from the four special migrations. {AUDIT}

**Docs.**

- CLAUDE.md: the line on migration test counts and costs.
- RUNBOOK.md: new section "A database built before the squash". Reach the last version before the squash first
  (with a command that finds its tag), then update. The refusal names this section.
- docs/RISKS.md: row O879 removed.
- Comments that named deleted migrations reworded (ledger_log, purchasing/models.py, setup_roles, chatter, one
  imports test docstring). Comments that describe data made before an old step (msme.py, roles.py,
  purchasing/models.py and apps.py) stay: such data can still exist in a database built before the squash.

{CHECKS}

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

1. On the integrated tree, run `scripts/squash_migrations.py --check`. Classify every special operation wave 3
   added in `scripts/squash_classified.py` (OPERATIONS, FILES with sha256, and CARRIED for anything a fresh
   database needs). Update FILES for any classified file wave 3 changed. List any new pre/post_migrate hook or
   django_migrations reader. Repeat until `--check` passes.
2. Delete wave 3's step tests (each migration-tagged class that migrates to a named step) and rewrite any untagged
   test that names a wave-3 migration. The script's closing list and `migcount.py` show them.
3. Run the script on a clean checkout. Check that web's special migration still depends on every app's last fresh
   migration.
4. Commit the squash in the same order. Re-prove (a) to (d) on the integrated tree, and (c) on a copy of a
   database at the last pre-squash commit of the integrated tree.
5. erp_dev, the demo databases and any backup must first reach the last pre-squash commit (RUNBOOK).
6. Gate it with all three waves. The mig lane now needs about four builds of the history (SQLite core, SQLite web
   for two tests SQLite skips, the PostgreSQL test database, and the fresh build), not ten hours.

## Unresolved

{UNRESOLVED}
