# Squash rehearsal (O879): the migration-tagged tests, and every reference to the history

Read-only survey of the rehearsal tree, /home/user/work/sq-rehearsal at 57248f7c (claude/erp-squash-rehearsal).
No file in the repository was changed. No database was made, no migrate and no test was run. The only commands
run against Django were read-only listings: `scripts/gate/migcount.py`, its `--skips` form, and a DiscoverRunner
listing. Scratch scripts and their outputs are in /tmp/claude-0/s/887869910331/scratchpad/squash/.

## Counts (each read off a command's output)

| What | Number | Source |
|---|---|---|
| Migration files under apps/*/migrations | 605 (accounting 51, assets 9, core 61, gst 18, hr 55, inventory 64, manufacturing 99, planning 16, purchasing 108, quality 11, sales 110, web 3) | `ls` per app |
| Migration-tagged test methods | 71 | `migcount.py`: accounting 3, assets 1, core 7, gst 1, hr 3, inventory 13, manufacturing 7, purchasing 17, sales 18, web 1, total 71 |
| Migration-tagged classes | 60 | DiscoverRunner(tags=["migration"]) listing: "classes 60 tests 71" |
| `@tag("migration")` decorations | 58: 55 `@tag` in 42 files plus 3 `@_tag` in purchasing/tests.py (43 files) | grep and AST |
| Tagged by class attribute `tags = {"migration"}` | 2 classes, both in core/tests_second_factor.py | AST |
| PostgreSQL-only tagged tests (run on erp9 by the lane) | 1: web TheBooksLogMigrationTests | `migcount.py --skips` |
| (app, "NNNN_name") tuples outside migration files | 139 in 46 files; 6 of them are synthetic, in scripts/gate/tests_migneeded.py | grep |
| importlib imports of a migration module outside migration files | 4 test files (plus the pkgutil walk in core/tests_second_factor.py) | grep |

The brief's "58 decorations, about 43 files" holds. RISKS O879 still cites 623 migrations and 55 tests; at
57248f7c the numbers are 605 and 71.

## Verdict in one paragraph

Of the 60 tagged classes, 58 are step tests: each migrates to a named migration, builds rows the old way, migrates
one step on, and checks what that one data step did. They go when their step goes. They cannot be rewritten,
because what they test, a transform of rows made before the step, does not exist in a fresh history. One class
survives whole: web `TheBooksLogMigrationTests` (the change log's triggers come and go with the web app's
migrations). One survives in part: the tail of core `TheGuardedRightsAreOnFileFromTheFirstMigrateTests` (migrated
to the end, before `setup_roles`, every guarded right is on file). Outside the tagged set, six untagged tests
break because they name or import a migration. One untagged test, `EveryGuardedRightIsSeededTests`, puts a
constraint on the squash itself. In product code, one feature reads the recorder for a named migration
(`chatter.rule_arrived`, core 0047). It and the audit's uncalled-helper check (`core.trigram_indexes`) are the
only places where the shape of the squash changes behaviour. The gate needs one change before it can pass a
squashed tree honestly: with no tagged tests the mig lane prints "migration-tagged 0" and passes vacuously.

---

## Part 1. The migration-tagged tests

Key to the verdicts:
- **GOES**: a step test. Delete it in the squash commit, together with its step.
- **KEEP**: proves something the fresh history must still do. Keep it and run it against the fresh history.
- **SPLIT**: part step, part survivor.

Every class below was checked for the migration names it holds (AST over the class body). The "steps" column
gives the from and to migrations, read off the file.

### accounting (3 tests)

| File::class | Steps | What it proves | Verdict |
|---|---|---|---|
| tests_waiting_account_migration.py::WaitingAccountCutoverMigrationTests | accounting 0032 to 0033 (module BEFORE/AFTER) | 0033 sets the reverse-charge waiting account (1319) where the account exists and names the rest | GOES (the whole file) |
| tests_fx_settlement.py::AllocationsDatedAsTheyWereMigrationTests | sales 0062 to 0063, purchasing 0059 to 0060, accounting 0045 | an allocation made before allocations kept a day gets its payment's day | GOES |
| tests_money_accounts.py::MoneyAlreadyMovedMigrationTests | accounting 0022 to 0023, hr 0018 to 0019, purchasing 0057 to 0058 | the holds-money marks (`_holds_money.py`) land on the accounts money already went through | GOES; `apps/accounting/migrations/_holds_money.py` goes with the three steps, since nothing else imports it |

### assets (1)

| tests_posted_facts.py::AssetsAlreadyOnTheBooksMigrationTests | assets 0006 to 0007 | an asset already on the books keeps the accounts its postings used | GOES |
|---|---|---|---|

### core (7)

| File::class | Steps | What it proves | Verdict |
|---|---|---|---|
| tests_numbering_years.py::CountersCarryAcrossTests | 0016 to 0017 | the old counters carry into per-year counters | GOES. The surviving behaviour is covered by the untagged EachYearCountsOnItsOwnTests in the same file |
| tests_probe_review_sec_migrations.py::MigrationProbes | 0035 to 0037 and back | 0036 and 0037 leave existing logins alone, and reverse | GOES (the whole file) |
| tests_review_numbering.py::Migration0042Probes | 0041 to 0042, forward, back, forward | the one numbering row is made and survives a round trip | GOES. That the row exists after a migrate is also covered by untagged NumberingProbes.test_p6 (post_migrate `make_the_numbering_row`) |
| tests_users_api.py::KeptPasswordsAreDigestedTests | 0032 to 0033 | kept hashes are digested and makers recorded | GOES |
| tests_users_api.py::KeptCredentialsAtTheEventTests | 0033 to 0034 | kept credentials as set at the event | GOES |
| tests_second_factor.py::TheGuardedRightsAreOnFileFromTheFirstMigrateTests (class attribute tag) | 0037 to 0038 and back, then to the leaf | 0038 puts the guarded rights on file and its reverse removes them; migrated to the end, every right in SECOND_FACTOR is on file before setup_roles (g124) | **SPLIT**. The 0037/0038 round trip goes. The tail must be rewritten as a fresh-build check (see Part 3): on a database built by `migrate` and not yet set up, GuardedRight equals SECOND_FACTOR |
| tests_second_factor.py::TheSecretIsSealedByTheMigrationTests (class attribute tag) | 0040 to 0041 | the sealing migration seals every secret on file; backwards it opens them | GOES. A fresh database has nothing to seal; the sealed field is in the model |

### gst (1)

| tests_rcm_cash.py::KeptAsIssuedMigrationTests | gst 0011 to 0012 | a row issued before 0012 keeps the settings of the day it ran | GOES. Its base IssuedThenMoved STAYS: the untagged WhatWasIssuedIsWhatReprints uses it |
|---|---|---|---|

### hr (3)

| File::class | Steps | What it proves | Verdict |
|---|---|---|---|
| tests_statutory.py::LinesAlreadyPostedMigrate | 0008 to 0009 | posted lines get the liability account they were owed into | GOES |
| tests_attendance.py::PunchedDaysCorrectedByHandMigrate | 0042 to 0043 | days a hand corrected are marked so the punch file does not undo them | GOES |
| tests_sealed_particulars.py::WhatIsThereIsSealedTests | 0044 to 0045, forward and back | the sealing migration seals PAN and the rest and scrubs the change log | GOES. The untagged APersonsParticularsAreSealedTests in the same file covers the sealed fields from here on |

### inventory (13)

| File::class | Steps | What it proves | Verdict |
|---|---|---|---|
| tests_migrations.py::CompanyWideSnapshotsDroppedTests | 0029 to 0030 | company-wide valuation snapshots dropped | GOES |
| ::BelowZeroFifoAndSpecificSnapshotsDroppedTests | 0036 to 0037 | FIFO and specific snapshots dropped | GOES |
| ::EachArrivalNamesItsDepartureTests | 0038 to 0039 | each arrival traced to its departure | GOES |
| ::EachMovementGivenItsMoneyTests | 0039 to 0040 | O269: each old movement given its money to the paisa | GOES |
| ::EachMovementGivenWhatItsDocumentBookedTests (3 tests) | 0039 to 0040 | O329: the row takes its document's booked figure | GOES |
| ::TheOpeningReasonFollowsTheBooksFromHereTests (2 tests) | 0046 to 0047 | the seeded OPENING reason follows the books | GOES |
| ::EachMovementCountsOnTheDayItCountedOnTests | 0051 to 0052 | O700: booked_on filled from the plant's day | GOES |
| ::AReturnToStoresGivesBackItsIssueTests | 0062 to 0063, with leaves accounting 0051, hr 0055, core 0055 | O761: each posted return names the issue it gives back | GOES |
| tests_audit2_stores_migration.py::Mixed | 0039 to 0040 | 0040 on rows of every costing method does not crash | GOES (the whole file; it imports tests_migrations, which also goes whole) |
| tests_gate.py::ThePointerCarriedToTheReadingMigrationTests | manufacturing 0087 to 0088 over inventory 0042 | the weighing pointer is carried to the reading | GOES, together with the local helper `_migrated_to_the_leaves` (tests_gate.py:398) |

### manufacturing (7)

| File::class | Steps | What it proves | Verdict |
|---|---|---|---|
| tests_bag_finishing.py::PrintedFacesMigrate | 0031 to 0032 | colours per face folded to the back | GOES |
| tests_coating.py::SinglePolymerMigrates | 0032 to 0033 | single polymer becomes a blend | GOES |
| tests_orders.py::RunsKeepTheAccountTheyWereReleasedOnTests | 0077 to 0078 (with accounting 0023) | released runs freeze the WIP account | GOES |
| tests_routing.py::ABankAtNoughtStopsTheMigrationTests | 0089 to 0090 | refusal: a bank at nought is named before the constraint | GOES. The constraint itself is covered by untagged tests_routing.py:506 (IntegrityError) |
| tests_shifts.py::ShiftCodesTheSameInOtherLettersStopTheMigrationTests | 0088 to 0089 | refusal: N and n named before the constraint | GOES. Covered from here on by untagged test_the_model_refuses_the_same_code_in_other_letters (tests_shifts.py:627) |
| tests_station_scale.py::ScaleReadingRightMovesToTheBridgeMigrationTests | 0085 to 0086 | add_scalereading moves from the Station and supervisor roles to Scale bridge | GOES. On a fresh database 0086 only makes the "Scale bridge" group, which setup_roles also makes (ROLES["Scale bridge"], setup_roles.py:965) |
| tests_weight_contract.py::ExistingFabricsKeepTheirWeight | 0030 to 0031 | a costed fabric is not reweighed | GOES |

### purchasing (17)

| File::class | Steps | What it proves | Verdict |
|---|---|---|---|
| tests.py::SupplierNoteKeyMigrationTests (2 tests, `@_tag`) | 0062 to 0063 | O177: credit notes keyed without crashing on case twins | GOES |
| tests.py::VendorInvoiceKeyMigrationTests (`@_tag`) | 0075 to 0076 | O95: vendor invoices keyed within their year | GOES |
| tests.py::OneRuleForDocumentNumbersMigrationTests (`@_tag`) | 0078 to 0079 | rekeyed by one rule | GOES |
| tests_budgets.py::ApprovedFiguresPutInTheBaseMigrationTests | 0080 to 0081 | O337: approvals put in base currency | GOES |
| tests_discount_rows_migration.py::EachBillDiscountBecomesItsRowTests | 0092 to 0093 | O250: each discount becomes a row | GOES (the whole file) |
| tests_msme.py::CategoryKeptMigrationTests | 0060 to 0061 | bills keep their vendor's MSME category | GOES |
| tests_msme.py::TermsDayKeptMigrationTests | 0089 to 0090 (calls keep_unkept_due_dates) | O498: the terms' day kept | GOES |
| tests_note_undo_migration.py::WhatEachNoteUndidIsKeptTests (3 tests) | 0094 to 0095 | O600 | GOES (the whole file) |
| tests_receiving_tolerance_migration.py::LinesPlacedBeforeTheToleranceTests | 0104 to 0105 | O733: tolerance added at the old meaning | GOES (the whole file) |
| tests_review_purch_migrations.py::KeyedAndDatedMigrationTests (2 tests) | accounting 0029 to 0030, purchasing 0075 to 0076 | review probes of the fix_purch data steps | GOES (the whole file) |
| tests_tds.py::DeductionsAlreadyPostedMigrationTests | 0073 to 0074 | posted_account kept | GOES |
| tests_tds.py::TdsRatesByDateMigrationTests | accounting 0029 to 0030 | O233: each section's rate becomes a dated row from 1 April 2000 | GOES. accounting 0030 converts existing TdsSection rows only; it seeds nothing on a fresh database |
| tests_tds.py::ReversedOnMigrationTests | 0097 to 0098 | O618: reversals keep their day | GOES, together with the local `_migrated_to_the_leaves` (tests_tds.py:1385) |

### sales (18)

| File::class | Steps | What it proves | Verdict |
|---|---|---|---|
| tests_seed_approved_figures.py::AnOrderApprovedBefore0063KeepsItsApprovalTests | 0064 to 0065 | O174: approved_figures seeded | GOES |
| tests_seed_approved_figures.py::AChargeLineCutBeforeTheSeedKeepsItsApprovalTests | 0066 to 0067 | O200 | GOES (the whole file goes, including its untagged class, see below) |
| tests_approvals.py::ApprovedFiguresPutInTheBaseMigrationTests | 0079 to 0080 | O337 | GOES |
| tests_reps.py::EveryoneKeepsSeeingEveryCustomerMigrationTests | 0045 to 0046 | upgraded without setup_roles, only a Sales Rep is limited | GOES. The permission it grants is also declared in Meta.permissions |
| tests_tcs.py::CollectionsAlreadyPostedMigrationTests | 0070 to 0071 | posted_account kept | GOES |
| tests_tcs.py::SectionsAlreadyCollectedUnderMigrationTests | 0071 to 0072 | the section code kept as issued | GOES; their base `_SalesTakenBack` and the local `_migrated_to_the_leaves` (tests_tcs.py:668) go with them |
| tests_tolerance.py::LinesAlreadyTakenMigrate | 0036 to 0037 | lines taken before tolerances were exact | GOES |
| tests_return_inspection.py::ReturnsMadeBeforeReplacementsMigrate | 0102 to 0103 | old returns count as credited | GOES |
| tests_b2cl_migration.py::TheKeptLimitIsFilledMigrationTests | 0078 to 0079 | O287 | GOES (the whole file) |
| tests_discount_rows_migration.py::EachInvoiceDiscountBecomesItsRowTests (2 tests) | 0085 to 0086 | O250 | GOES (the whole file) |
| tests_review_core_migration.py::OneOpportunityAnOrderMigrationProbe | 0076 to 0077 | O136 review probe | GOES (the whole file) |
| tests_crm.py::OneOpportunityAnOrderMigrationTests | 0076 to 0077 | refusal, then the constraint stands | GOES. The rule from here on is covered by the untagged OpportunityTests.test_one_order_wins_one_opportunity (tests_crm.py:232, through the API) |
| tests_note_undo_migration.py::WhatEachNoteUndidIsKeptTests (4 tests) | 0087 to 0088 | O600 | GOES (the whole file) |
| tests_taxes_taken_under_migration.py::ADocumentMadeBeforeTheFieldTests | back to 0083, then forward | O446: 0084 records the party's position | GOES (the whole file) |

### web (1)

| tests_books_change_log.py::TheBooksLogMigrationTests (PostgreSQL only) | none named: `migrate([("web", None)])`, then `leaf_nodes("web")` | after migrate, tables_without_their_trigger is empty; create() is idempotent; a JournalEntry write leaves one LedgerChange row; migrating web to zero drops the triggers and keeps the log with its rows; migrating forward makes them again | **KEEP**. It names no step and runs against whatever web history exists. It stays in the mig lane's PostgreSQL part |
|---|---|---|---|

### Files that go whole, and helpers that go with them

These 14 test files hold nothing but step tests, and nothing outside the set imports them:
accounting/tests_waiting_account_migration.py, core/tests_probe_review_sec_migrations.py,
inventory/tests_migrations.py, inventory/tests_audit2_stores_migration.py,
purchasing/tests_discount_rows_migration.py, purchasing/tests_note_undo_migration.py,
purchasing/tests_receiving_tolerance_migration.py, purchasing/tests_review_purch_migrations.py,
sales/tests_b2cl_migration.py, sales/tests_discount_rows_migration.py, sales/tests_note_undo_migration.py,
sales/tests_review_core_migration.py, sales/tests_seed_approved_figures.py, sales/tests_taxes_taken_under_migration.py.

A fifteenth file, core/tests_schema_window.py (TodaysColumns), becomes dead once they go. Its only users are
tagged step tests: purchasing tests_budgets, and sales tests_approvals, tests_b2cl_migration, tests_crm and
tests_review_core_migration.

The other 28 files keep their untagged classes. Only the tagged class, and any base or helper used by it alone,
comes out. Shared bases to keep: accounting MoneyTestCase, assets CategoryMovedTestCase, gst IssuedThenMoved,
manufacturing FinishingTestCase, CoatingTestCase and BridgedTestCase. All of them are used by untagged classes.

### Untagged tests that name the history (must be handled in the squash commit)

| Test | What it does with the history | After the squash |
|---|---|---|
| core/tests_second_factor.py::EveryGuardedRightIsSeededTests (SimpleTestCase, every lane) | `_seeded_by_migrations()` walks every core migration module with pkgutil and unions their module-level `GUARDED` (today only 0038 and 0055 define one). It asserts that SECOND_FACTOR minus that union is empty | SURVIVES unchanged, and **constrains the squash**: the squashed core must keep a module-level `GUARDED` holding the union of 0038's and 0055's 4-tuples, and must seed it in a RunPython. Otherwise the test fails, and a database migrated but not yet set up lets the guarded rights sign in on a password alone (g124) |
| core/tests_review_audit.py::ApplicationLayerProbes.test_p01 | `project_state([("core", "0043_edit_log")])`, then writes through a historical Currency and expects RecordEvent rows | BREAKS (the node does not exist). Rewrite it on `loader.project_state()` at the leaf; it proves a RunPython write through `apps.get_model` leaves an event, which still matters for every future data migration |
| gst/tests_rcm_cutover.py (4 tests) | module level: `importlib.import_module("apps.accounting.migrations.0033_reverse_charge_waiting_account_cutover")` | the WHOLE MODULE fails on import. Delete test_the_migration_sets_it_where_the_account_exists_and_names_the_rest, and drop the module-level import; the other three stay |
| manufacturing/tests_trace.py::test_returns_posted_before_they_recorded_it_are_backfilled | imports `backfill` from sales 0032 | delete it with the step |
| purchasing/tests_review_purch.py::test_08_the_migrations_frozen_key_is_the_models | imports purchasing 0079 and compares its frozen key function with the model's | delete it with the step. Its point (the frozen copy agrees with the model) dies with the frozen copy; purchasing/models.py:3782 and :3807 say "Migration 0079 keeps a frozen copy" and must lose that sentence |
| sales/tests_seed_approved_figures.py::AnOrderCutBeforeTheSeedKeepsItsApprovalTests (SalesTestCase, untagged) | calls `seed` from sales 0065 and borrows methods from the tagged class | delete it with the step (the file goes whole) |
| imports/tests.py::test_when_the_rule_arrived_is_read_off_the_migrations_this_database_recorded (line 892) | `MigrationRecorder.Migration.objects.get(app="core", name="0047_followup_raised_by_a_rule")` | after a squash without `replaces` it raises DoesNotExist on every lane that builds through migrations (the pg lanes). Under `replaces` it still passes. Decide together with chatter.rule_arrived (Part 2) |
| imports/tests.py:721 | comment "As migration 0087 loads them" (the CustomsValuationDefault seed) | the comment only; it still needs to make the row itself under fastsettings |

These survive unchanged; they name the machinery, not a step:
- web/tests_load_demo.py and planning/tests_default_receiving.py mock `load_demo.MigrationExecutor`;
- core/tests_schedule.py and web/tests_health.py mock `_migrations_pending`;
- core/tests_lock_order.py::test_a_migrations_own_models_are_not_held_to_the_order uses `MigrationLoader(connection).project_state()` at the leaf;
- purchasing/tests_msme_interest.py calls `keep_unkept_due_dates` directly, which only goes if that hook is retired;
- core/tests_edit_log.py:221 and web/tests_books_log_roles.py:22 carry comments "made by migration web 0001" and call `create()` themselves;
- accounting/tests_reversal_lines.py:74 and core/tests_plant_name.py:51 skip the migrations paths;
- core/tests_settings.py tests the owner-role settings.

---

## Part 2. References to the history outside migration files

### Product code

| Where | What it does with the history | What must change |
|---|---|---|
| apps/core/chatter.py:138-170 `RULE_MIGRATION = ("core", "0047_followup_raised_by_a_rule")`, `rule_arrived()`, `todos_from_before_the_rule()` | reads the recorder for when core 0047 reached this database; go_live_check._old_todos (go_live_check.py:451-467, text "when core migration 0047 reached this database") lists open to-dos made before then (O454/O457) | **Decision needed.** After a squash without `replaces`, rule_arrived() returns None on every new database, so the go-live line never shows. That is correct (no to-do predates a database built from the squash), but the imports test above fails. Two clean choices. (a) Retire it: delete rule_arrived, todos_from_before_the_rule, go_live_check._old_todos, the audit exemption at audit_invariants.py:348, and the two imports tests at 884 and 892. No production database exists, so no database predates 0047. (b) Squash with `replaces`, so (core, 0047_...) is still recorded. (a) is simpler and honest |
| apps/core/apps.py (post_migrate: `make_the_numbering_row`, `ledger_log.grant_after_migrate`) | runs at the end of every `migrate` command (not after a bare MigrationExecutor.migrate) | survives. grant_after_migrate returns early when present() is false, i.e. before web's log exists |
| apps/purchasing/apps.py:17 (post_migrate `msme.keep_unkept_due_dates`, msme.py:284-310, "posted before migration 0090/0091") | fills the terms' day on bills posted before purchasing 0090 and 0091, at every migrate | a no-op on any database built from the squash. Retire it (and its direct test in tests_msme_interest) or keep it as harmless; if kept, reword the comments |
| apps/core/trigram.py `trigram_indexes(*columns)` | the RunPython builder for the PostgreSQL GIN trigram indexes (accounting 0016, inventory 0033, purchasing 0044, sales 0043) | the squash must keep calling it. The audit's uncalled-helper check counts migration files as callers (`all_code = non_test_text(...)`, audit_invariants.py:59 and :248): with migrations it is mentioned 5 times, without them 1. If the squashed files stop calling it, `audit_invariants` reports `core.trigram_indexes` uncalled. My scan found no other helper, Company field or FigureKind that only migrations reach |
| apps/web/health.py:826-829 `_migrations_pending`, shown in Health.tsx and by `check_health` | `migration_plan(leaf_nodes())` | generic, survives. A database built on the old history reads as pending, or breaks, against the squashed tree (see "existing databases" below) |
| apps/core/management/commands/run_schedule.py:13-23 | refuses to run jobs while migrations are pending | generic, survives |
| apps/web/management/commands/load_demo.py:101-102 | refuses on a database with pending migrations | generic, survives |
| apps/core/ledger_log.py:14, 19, 47, 250 | comments name web 0001 and web 0002; INFRASTRUCTURE_TABLES lists django_migrations; line 250 tolerates a state before web 0001 | survives; the comments should name the squashed web migration |
| apps/web/migrations/0002 and 0003 `importlib.import_module("apps.web.migrations.0001_books_change_log").TABLES` | inside migration files, but the squash script must know: web 0003's reverse drops only the triggers on tables beyond 0001's list | the squashed web migration's reverse drops them all, which TheBooksLogMigrationTests accepts. Web's squashed migration must depend on every app whose tables it logs (today web 0001 depends on core 0043, accounting 0031, sales 0080, purchasing 0081, inventory 0041, hr 0032, assets 0007), or `create()` covers fewer tables and leaves the rest to post_migrate |
| apps/core/history.py:236 `logging_now()` ("before core 0043"); core/models.py:2084 DocumentNumbering.hold savepoint ("migrated back before 0042"); core/lock_order.py:495 and `_historical` | tolerate states reached by migrating backwards | keep the code; step tests written after the squash still migrate backwards. Reword the comments |
| apps/sales/tcs.py:133, sales/tcs_api.py:20 ("sales 0072") | a row the 0072 upgrade could not tell is refused at print | after a squash this path is for old rows only: the collection paths (tcs.py:237, :271, :392, :465) always write section_code. Keep it as a guard or retire it, and reword the comment either way |
| apps/purchasing/models.py:3782, :3807 ("Migration 0079 keeps a frozen copy"), :4122 ("a note migration 0063 left unkeyed"), :4682 ("a bill migration 0076 left unkeyed") | comments only | reword: the frozen copy is gone, and no row can be unkeyed |
| apps/core/roles.py:320 ("migration 0033") | comment: set_by None means set before makers were kept | reword |
| apps/core/management/commands/setup_roles.py:1057 ("Migration core 0038 put this list on file first; keep the two in step") | an instruction to keep SECOND_FACTOR and the migration's GUARDED in step | point it at the squashed core migration's GUARDED, and at any later migration that adds a right |
| apps/core/management/commands/audit_invariants.py:348 | exemption for `core.todos_from_before_the_rule` ("from before core 0047") | goes if (a) above is chosen |
| audit_invariants.py, every file walk (lines 432, 470, 522, 2326, and about 40 others) | skips `migrations` in path.parts as a subject of checks | survives unchanged. No check reads the migration graph or the recorder |
| apps/purchasing/management/commands/record_posted_totals.py, run by deploy/entrypoint.sh:19 at every start | backfills posted totals on documents posted before they were kept | a no-op on a database built from the squash. Retire it from the entrypoint, or keep it as harmless |
| config/settings.py (DATABASE_URL app role, DATABASE_OWNER_URL, ERP_DATABASE_AS_OWNER; LOCK_ORDER_SENTINEL) | no migration names | survives |

### Gate scripts (scripts/gate/)

| Script | What it does with the history | After the squash |
|---|---|---|
| migneeded.py | apps from the migrations dirs; dependencies by the regex `\(\s*["'][a-z_0-9]+["'],\s*["'][0-9]{4}_`; modules that migration files import; tagged files by `TAGGED = tag\(\s*["']migration["']` | works as is. The squash commit itself touches every migration file, so every app is "needed" on that push. **Pre-existing gap:** TAGGED misses the class-attribute form `tags = {"migration"}` (core/tests_second_factor.py's two classes). A change to that file alone does not make core needed, and the workflow's `tested` set (gate.yml:213) misses an app whose only tagged tests use that form. Rewrite survivors with `@tag`, or widen the regex |
| migcount.py | DiscoverRunner(tags=["migration"]) per app, and `--skips` (the tests SQLite skips) | works. With every step test deleted it prints `total 2` (the two survivors), or `total 0` if they are moved out of the tag |
| lane.sh, mig section (lines 193-248) | count.txt, then per app `manage.py test apps.<app> --tag migration --parallel 2` under `timed 18000`, then the PostgreSQL-only skips on erp9 | runs only what is tagged. With almost nothing tagged, the lane finishes in minutes and proves almost nothing. It needs the fresh-build step of Part 3. The 18,000-second comment (g135) is then stale |
| gateline.py:82-125 | the mig lane's apps must add up to count.txt and the skips must have passed on PostgreSQL | **With count 0 it passes vacuously** ("migration-tagged 0"). It must also require the fresh-build step's log and its OK line, so a lane that proves nothing cannot pass |
| finalize.py:47 | checks that needed.txt's range is this gate's | survives |
| tests_migneeded.py | synthetic trees in temp dirs (its 6 history tuples, and a `0001_squashed.py` case at line 234, are made up) | survives |
| tests_lane.py, tests_depsaudit.py | self-contained | survive |
| names.py, structcheck.py, depsaudit.py, failgroups.py, registercheck.py | no history references (structcheck hardcodes /home/user/hello-world as its base, which is unrelated) | survive. registercheck will fail a push whose subjects name a row still open, which matters if the squash commit names O763 and friends (below) |
| fastsettings.py | `TEST["MIGRATE"] = False` for the ist lane | survives; the ist lane never runs the history |
| README.md:72-103, 134-141 | "51 migration-tagged tests", "four hours" | stale already; rewrite with the new lane |

### CI workflow (.github/workflows/gate.yml)

The plan job (lines 188-222) runs migneeded and builds the matrix from `need & tested`. The mig matrix (255-262)
runs `--tag migration` per app on SQLite, then the PostgreSQL skips on erp9. mig-none (268-275) prints a notice
when no job ran. Line 85 runs `makemigrations --check --dry-run`. Line 127 runs ist under fastsettings. Line 185
runs the pg jobs with `--keepdb --exclude-tag migration`. After the squash, the matrix holds only the apps with a
surviving tagged test, so it needs the same fresh-build job as lane.sh. mig-none's notice must not stand in for it.

### deploy/, RUNBOOK.md, CLAUDE.md, docs, frontend

| Where | What it says | After the squash |
|---|---|---|
| deploy/entrypoint.sh:11-19 | `ERP_DATABASE_AS_OWNER=1 python manage.py migrate --noinput`, then record_posted_totals, collectstatic, setup_roles | survives (record_posted_totals: see above). This is the build the fresh-build check should copy |
| deploy/restore.sh:58-71 | drops the schema and reloads a dump, then the next migrate gives the grants again | survives. A dump taken before the squash holds old django_migrations rows. Restored into squashed code it either reads as fully migrated (if a new initial keeps the name `0001_initial`, which old databases have recorded) or fails at CREATE TABLE (with a new name). See the open question on naming |
| deploy/backup.sh:31, wait_for_db.py:3, docker-compose.yml:59-60 | comments on the roles and the first migrate | survive |
| RUNBOOK.md:210, :1090; README.md:600 | role passwords; "nothing else is migrated back"; `python manage.py migrate` | survive |
| CLAUDE.md:187 | "The four @tag("migration") tests take minutes each on PostgreSQL" | already stale (71 tests); rewrite after the squash |
| CLAUDE.md:208-217 (Migrations checklist) | redirect makemigrations, RemoveField first, AddField defaults, MigrationExecutor in a TransactionTestCase | survives: it governs every migration written after the squash |
| docs/handoff/fix_common.md:30, fix_brief.md:67-72 | "run the touched apps with --tag migration"; "write a migration test only if it moves data" | survive, and are what keeps the step tests of new migrations coming |
| docs/HANDOFF.md | gate history, databases, quick runs | history stays; add the squash and the new lane |
| docs/RISKS.md | O879 (623 migrations, 55 tests). Open rows about data made before a named step: O248 (purchasing 0075), O375 (inventory 0040), O763 (inventory 0056, gate passes approved before it), and the upgrade notes at 75, 86 and 457-463 (hr 0020 and 0022, manufacturing 0079, 0080, 0091 and 0092, purchasing 0059, sales 0064 and 0085) | with no database older than the squash, these describe data that cannot exist. Whether to close them in the squash commit (naming each id, for registercheck) is the owner's call. O763 is the clearest case |
| .claude/skills/audit/SKILL.md | no history references | none |
| frontend/ | Health.tsx shows `migrations_pending`; a registry keyword | none |

### Existing databases built on the old history

erp_dev, the demo databases, and any backup of them hold the old django_migrations rows. None is production, and
O879 says none must survive. But each one will, against the squashed tree, either read as pending (health,
run_schedule and load_demo refuse) or be silently taken as migrated, depending on the naming question below.
They should be rebuilt from the squash, not migrated.

---

## What a fresh database gets from the history today (what the squash must keep)

This was found with a heuristic script (seeds_on_empty.py, output in seeds_on_empty.txt) and then read by hand.
Of the 69 RunPython files, these do something on an EMPTY database:

| Made by | What | Another source? | Squash must |
|---|---|---|---|
| core 0038 + 0055 | GuardedRight rows for GUARDED, with Permission and ContentType made if missing | setup_roles (setup_roles.py:1113), but only when it runs | keep: module-level GUARDED (union) and its seed |
| core 0042 | DocumentNumbering pk=1 | post_migrate make_the_numbering_row | optional; post_migrate covers a `migrate` command |
| manufacturing 0086 | ContentType and Permission add_scalereading; Group "Scale bridge" | setup_roles ROLES["Scale bridge"] | optional |
| purchasing 0087 | CustomsValuationDefault valid_from 2017-09-26, unconfirmed (go_live_check.py:126 reads it) | **none** | keep |
| sales 0046 | Permission view_every_customer | Meta.permissions through post_migrate | optional |
| web 0001-0003 | change log table, function, a trigger on every product table, roles and grants | post_migrate grant_after_migrate re-runs create() and the grants | keep (the log table itself is only made here) |
| accounting 0016, inventory 0033, purchasing 0044, sales 0043 | trigram GIN indexes (PostgreSQL only) | none | keep, through `trigram_indexes` |

Corrections to the brief, from reading the files:
- accounting 0030 only converts existing TdsSection rows; on a fresh database it seeds nothing.
- accounting 0039, assets 0008, core 0023, core 0043 and manufacturing 0001, 0059 and 0099 contain NO RunPython.
  They import app code only for model bases (DatedRate, SpecificationMixin), upload_to callables and JSON
  decoders. The squash script must still carry those imports.
- The sealing migrations (core 0041, hr 0045) and the holds-money marks (accounting 0023, hr 0019,
  purchasing 0058) transform existing rows; they are no-ops on an empty database.
- The steps that refuse (raise) on existing data: manufacturing 0089 and 0090, sales 0071, 0077 and 0086,
  purchasing 0074, and purchasing 0098 in reverse. None of them applies to an empty database.

---

## Part 3. What the mig lane should run after the squash

The aim: every gate proves that a database built from the squashed history, the way the plant will build it,
matches the models and holds every object and row that only the history makes. Every migration added after the
squash still gets its step test.

1. **Keep `makemigrations --check --dry-run`** (ui lane, gate.yml:85). It proves the history's STATE matches the
   models. It does not prove the database does.

2. **A fresh-build step (new; PostgreSQL; a few minutes).** Build it as deploy/entrypoint.sh does. Drop and create
   a lane-owned database. Run `ERP_DATABASE_AS_OWNER=1 manage.py migrate --noinput` with DATABASE_URL naming a
   separate app role and DATABASE_OWNER_URL the owner, so the post_migrate hooks run exactly as on the plant.
   Then a checker (a script or a management command, not a TestCase: a TransactionTestCase elsewhere in a run
   flushes the seeded rows) asserts:
   - nothing pending: `migration_plan(leaf_nodes()) == []`, and `check_health` reports 0 pending;
   - `ledger_log.present()` and `tables_without_their_trigger() == []`;
   - the app role owns nothing and cannot UPDATE, DELETE or TRUNCATE core_ledgerchange or disable a trigger.
     Reuse the assertions of web/tests_books_log_roles.py; the test lanes run as one role and do not prove this
     on a migrated database;
   - before setup_roles: GuardedRight's set equals SECOND_FACTOR. This is the surviving tail of
     TheGuardedRightsAreOnFileFromTheFirstMigrateTests;
   - DocumentNumbering pk=1; the CustomsValuationDefault row of 2017-09-26, unconfirmed; Permission
     sales.view_every_customer; and, if the squash keeps it, Group "Scale bridge" holding
     manufacturing.add_scalereading;
   - the trigram GIN indexes, by the names `trigram_indexes` gives them;
   - **schema equivalence**: `pg_dump --schema-only` of this database against one built from the models alone
     (`migrate --run-syncdb` with MIGRATION_MODULES disabled, i.e. what TEST MIGRATE=False builds), both
     normalised. The only differences allowed are listed by name: the log, its function and triggers, the trigram
     indexes, and the grants. Any other difference fails. This is the database-level proof that the history
     reaches the models, which no lane gives today;
   - then `setup_roles` runs cleanly on it.

3. **Reversibility, on the same database.** Run `migrate <app> zero` for each app in reverse dependency order,
   then `migrate` again, and repeat the trigger and seed assertions. With about a dozen migrations this costs
   minutes. Keep TheBooksLogMigrationTests (PostgreSQL-only, tagged) as the web app's own reverse proof.

4. **Step tests for every migration added after the squash**, exactly as now. migneeded picks the apps whose
   migrations changed since GATE_BASE, and fix_brief.md:67-72 says when one is owed. Each is cheap again: it
   undoes and redoes only the migrations after its own, on a short history.

5. **gateline.py and finalize.py require the fresh-build log** and its OK line on the gated commit. A mig lane
   with "migration-tagged 0" and no fresh-build OK must fail; today it passes. Mirror this in gate.yml: a
   fresh-build job always runs, so mig-none can no longer be the whole story.

6. **For the rehearsal itself (one-off, not in the gate)**: build sq_old from the old history (in sq-old at
   57248f7c) and sq_new from the squash. Compare their normalised schema dumps, pg_trigger and pg_proc, grants
   (information_schema.role_table_grants and the default privileges), index lists, and the seeded rows
   (django_content_type, auth_permission, auth_group, auth_group_permissions, core_guardedright,
   core_documentnumbering, purchasing_customsvaluationdefault). Everything must be identical except
   django_migrations. Re-run the same diff on the integrated tree after wave 3.

Note on the pg lanes: they already build their test database through the whole history (config.settings, test
MIGRATE on, `--keepdb` after a drop) and run the suite on it, post_migrate included. After the squash they get
faster and keep proving that the suite passes on a history-built database. They do not replace step 2: they run
as one role, and TransactionTestCase flushes remove the seeded rows during a run.

---

## Open questions for the squash design

1. **A reset, or `replaces`?** Django's executor records every replaced name for a migration that has `replaces`
   (executor.py:266-272 in Django 5.2.20). So under `replaces`, (core, 0047_followup_raised_by_a_rule) and the
   rest are still recorded on a fresh database, and chatter.rule_arrived and the imports test keep working. After
   a reset they are not. A reset is the simpler and more honest result. It needs the decision on the chatter
   machinery (Part 2) taken in the same commit.
2. **Names of the new initial migrations.** If a reset names them `0001_initial`, an old-history database (whose
   recorder has `0001_initial` for most apps) reads as fully migrated and is silently accepted with whatever
   schema it has. A distinctive name (for example `0001_squashed_o879`) makes such a database fail loudly at
   CREATE TABLE. I recommend the distinctive name, and rebuilding erp_dev and the demo databases.
3. **What to retire with the history.** No database will predate the squash, so these are no-ops. Retire them,
   or keep them as harmless?
   - chatter.rule_arrived and todos_from_before_the_rule, go_live_check._old_todos, the audit exemption at 348, and the imports tests at 884 and 892;
   - the purchasing post_migrate keep_unkept_due_dates (and tests_msme_interest's direct test);
   - record_posted_totals in the entrypoint;
   - the sales TCS legacy refusal (tcs.py:133);
   - core/tests_schema_window.py.
4. **The squashed core must keep a module-level `GUARDED`** (the union of 0038's and 0055's) and seed it, or
   EveryGuardedRightIsSeededTests fails and g124 comes back.
5. **The squashed migrations must keep calling `apps.core.trigram.trigram_indexes`**, or audit_invariants
   reports it uncalled. The alternative is an entry in CALLED_FROM_OUTSIDE, which would be a lie.
6. **Web's squashed migration must depend on every app whose tables it logs.** Otherwise its create() sees fewer
   tables and the rest wait for post_migrate, which a bare MigrationExecutor.migrate does not fire, so a step test
   that migrates through it would see tables without triggers.
7. **RISKS rows about data from before a step** (O248, O375, O763, and the upgrade notes at 75, 86 and 457-463):
   close them as moot in the squash commit, naming each id, or leave them? O879's own row closes with the squash.
8. **migneeded's TAGGED regex** misses `tags = {"migration"}`. This is pre-existing. Fix the regex, or write the
   survivors with `@tag`.
9. **Stale text to rewrite in the same commit:** CLAUDE.md:187, scripts/gate/README.md (51 tests, four hours),
   lane.sh's 18,000-second comment, O879's counts (623 and 55, now 605 and 71), and the comments naming old
   numbers in product code (listed in Part 2).
10. **Should the deleted step tests be kept anywhere?** They cannot run without their migrations. Git history at
    the last pre-squash commit keeps them, and the squash commit message could name that commit as the record.
