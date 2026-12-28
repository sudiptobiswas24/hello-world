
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
