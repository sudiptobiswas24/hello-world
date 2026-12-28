# Squash rehearsal: every special operation in the old migration history (O879)

Tree: /home/user/work/sq-rehearsal at 57248f7c (branch claude/erp-squash-rehearsal). This was a read-only survey:
no file in the repository was changed. Every number below was read off a tool's output.

## The tools (re-runnable after wave 3)

- `/tmp/claude-0/s/887869910331/scratchpad/squash/survey_ops.py`: loads the migration graph from disk with no
  database (`MigrationLoader(None)`) and finds every special operation. Special means:
  - RunPython, RunSQL or SeparateDatabaseAndState;
  - any operation class the autodetector does not emit;
  - an AddIndex of anything but a plain field Index;
  - db_comment, db_collation or db_tablespace on a field or model, managed=False, or proxy;
  - AlterModelTable or AlterModelTableComment;
  - any operation whose deconstruction refers to project code outside a migrations package.

  It also scans every migration's source for a cursor, `.execute(`, `connection.vendor`, private
  `schema_editor._` calls, MigrationRecorder, and imports of `apps.*` modules. It lists:
  - non-migration modules inside migrations packages;
  - the project's post_migrate receivers;
  - project code that reads `django_migrations`.

  It compares all of that with a classification and **exits 1** on anything unclassified, changed (sha256 of the
  file), or stale, printing each problem as UNCLASSIFIED, CHANGED, STALE, HELPER, HOOK or NAMEREADER. With
  `--markdown OUT` it writes the table below.
- `/tmp/claude-0/s/887869910331/scratchpad/squash/build_classification.py`: holds the decisions, keyed
  `app/migration#op`. It writes `classification.json`, reading each operation's class and each file's sha256
  from the tree.
- `/tmp/claude-0/s/887869910331/scratchpad/squash/classification.json`: the classification for 57248f7c.
- `/tmp/claude-0/s/887869910331/scratchpad/squash/test_refs.py`: lists tests that name a migration node, split by
  whether the class is migration-tagged.

Run from a worktree root:

    PYTHONPATH=. .venv/bin/python <scratch>/survey_ops.py <scratch>/classification.json [--markdown out.md]

On 57248f7c it printed:

    migration files: 605; special operations found: 92; by class: {"CARRY-SCHEMA": 7, "CARRY-SEED": 4, "DROP-ROWFIX": 64, "REGENERATED": 17}
    RunPython ops: 75; files with RunPython: 73
    OK: every special operation is classified and every classified file is the one read.

I tested that it fails, on a copy with one entry removed, one hash corrupted and one hook unlisted. It printed
3 problems and exited 1:

    UNCLASSIFIED purchasing/0087_customs_valuation_defaults#0 RunPython {...}
    CHANGED sales/0043_list_indexes#4: apps/sales/migrations/0043_list_indexes.py differs from the file classified; read it again
    HOOK apps.purchasing.msme.keep_unkept_due_dates: a post_migrate receiver of the project, unclassified

A first run against an empty classification reported 98 problems (92 operations, 1 helper, 3 hooks, 2 name
readers), so nothing is found by luck. **After wave 3**, run it on the integrated tree:
- each new special operation, and each edited old file, fails by name;
- read it, add a decision to `build_classification.py`, rebuild, and run again until OK.

## Counts

- 12 apps with migrations: 605 migration files, plus one helper, `apps/accounting/migrations/_holds_money.py`.
  `apps.imports` has no migrations.
- RunPython: 69 files contain it literally, with 71 operations (purchasing 0098 and sales 0088 have two each).
  Four more operations are made by `apps.core.trigram.trigram_indexes(...)`. That is **75 RunPython operations
  in 73 files**. None is marked elidable.
- RunSQL: 0. SeparateDatabaseAndState: 0. Custom Operation subclasses: 0.
- AddIndex with opclasses, GinIndex or an expression: 0. CreateExtension or TrigramExtension: 0 (pg_trgm is made
  by raw SQL inside the trigram RunPython).
- db_comment, db_table_comment, db_collation and db_tablespace: 0.
- AlterModelTable, RenameModel, RenameField, RenameIndex, AlterUniqueTogether, AlterIndexTogether: 0.
- setval, RESTART, ALTER SEQUENCE, CREATE SEQUENCE: 0.
- Raw cursor or `.execute(` in a migration file: 3 files. These are hr 0045, manufacturing 0088 and web 0003.
  The cursor work of web 0001 and 0002 is inside `apps/core/ledger_log.py`, and that of the trigram migrations is
  inside `apps/core/trigram.py`.
- Vendor checks in migration files: hr 0045:41, manufacturing 0088:32, web 0003:31. Helpers: trigram.py:29,51;
  ledger_log.py:166,178,199,258.
- State diff, the old history's final state against the models (the same check as `makemigrations --check`):
  **no changes**. The only model the autodetector treats specially is core.LedgerChange (managed=False).

**92 special operations: CARRY-SCHEMA 7, CARRY-SEED 4, DROP-ROWFIX 64, REGENERATED 17, CHECK 0.**

- REGENERATED is not one of the brief's four classes. It covers 16 schema operations whose deconstruction names
  project code, plus the unmanaged LedgerChange CreateModel. The 16 are:
  - a model base: DatedRate, SpecificationMixin;
  - an `upload_to`: `attachments._path`, `photo_checks._path`;
  - a field class: SealedCharField, SealedDateField.
- They make no object that the models fail to describe. `makemigrations` writes them again from the models,
  with the same imports.
- The brief asked about files with "an import of a non-migration module", which is why they are listed rather
  than left out.
- No operation is left as CHECK. The open questions at the end are about tests and one runtime reader, not
  about operations.

## What to carry (frozen sources)

### C1, CARRY-SCHEMA: trigram search indexes (4 operations, 22 indexes)

**Carry:** in the **last** fresh migration of each of accounting, inventory, purchasing and sales (after all of
that app's tables exist), add as the final operation:

```python
from apps.core.trigram import trigram_indexes

# accounting
trigram_indexes(
    ("accounting_payment", "number"), ("accounting_payment", "reference"), ("accounting_payment", "memo"),
    ("accounting_journalentry", "reference"), ("accounting_journalentry", "memo"),
),
# inventory
trigram_indexes(
    ("inventory_stockmovement", "reference"), ("inventory_lot", "code"), ("inventory_lot", "supplier_reference"),
),
# purchasing
trigram_indexes(
    ("purchasing_purchaseorder", "number"), ("purchasing_purchaseorder", "reference"),
    ("purchasing_bill", "number"), ("purchasing_bill", "reference"),
    ("purchasing_goodsreceipt", "number"), ("purchasing_goodsreceipt", "reference"),
),
# sales
trigram_indexes(
    ("sales_invoice", "number"), ("sales_invoice", "reference"),
    ("sales_salesorder", "number"), ("sales_salesorder", "reference"),
    ("sales_delivery", "number"), ("sales_delivery", "reference"),
    ("sales_quotation", "number"), ("sales_quotation", "reference"),
),
```

**What it runs:** the frozen SQL (apps/core/trigram.py:28-55). On PostgreSQL only:

```sql
SAVEPOINT trigram; CREATE EXTENSION IF NOT EXISTS pg_trgm; RELEASE SAVEPOINT trigram;
-- on failure: ROLLBACK TO SAVEPOINT trigram, a line on stderr, return (search still works, slowly)
CREATE INDEX IF NOT EXISTS "<table>_<column>_trgm" ON "<table>" USING gin (UPPER("<column>"::text) gin_trgm_ops);
-- reverse: DROP INDEX IF EXISTS "<table>_<column>_trgm"   (the name is cut to 63; all 22 are 39 or fewer)
```

- **Live helper?** It need not be. `trigram_indexes` is an operation factory that only migrations use, and its SQL
  depends on nothing at run time. Keeping the import is the simplest choice. `scripts/gate/migneeded.py` already
  re-runs an app's migration tests when a module its migrations import changes. Inlining the SQL above is
  equivalent.
- **Needs first:** the tables named above. All 22 columns exist today as CharField or TextField (verified against
  the models).
- **SQLite:** returns at once (trigram.py:29-30, 51-52).
- **Not the extension's owner:** if the owner may not create pg_trgm, the migration prints the stderr line and
  carries on. Nothing else retries it.

### C2, CARRY-SCHEMA: the books' change log (web 0001, 0002 and 0003 merged into one operation)

**Carry:** one fresh `apps/web/migrations/0001_...py`:

```python
from django.db import migrations


def forwards(apps, schema_editor):
    from django.conf import settings
    from apps.core.ledger_log import create, grant_app

    # The log table, its two guard functions and triggers, REVOKE TRUNCATE, and the erp_ledger_change trigger on
    # every product table (create() with no list reads product_tables() by introspection).
    create(schema_editor.connection)
    # The application's role made if absent, granted rows only, default privileges; the log read only.
    grant_app(schema_editor.connection, settings.DATABASE_APP_ROLE, settings.DATABASE_APP_PASSWORD)


def backwards(apps, schema_editor):
    from apps.core.ledger_log import drop

    # Triggers on the books tables, then DROP FUNCTION erp_ledger_change() CASCADE takes every other table's
    # trigger with it; the log itself only while empty (ledger_log.py:176-190). Grants are left, as 0002 left them.
    drop(schema_editor.connection)


class Migration(migrations.Migration):
    dependencies = [  # the LAST fresh migration of every project app at squash time, and never moved later
        ("accounting", "<last>"), ("assets", "<last>"), ("core", "<last>"), ("gst", "<last>"), ("hr", "<last>"),
        ("inventory", "<last>"), ("manufacturing", "<last>"), ("planning", "<last>"), ("purchasing", "<last>"),
        ("quality", "<last>"), ("sales", "<last>"),
    ]
    operations = [migrations.RunPython(forwards, backwards)]
```

- **It must keep calling the live helpers.** There are three reasons:
  1. At the end of every migrate, post_migrate `ledger_log.grant_after_migrate` (core/apps.py:316;
     ledger_log.py:239-253) runs the live `CREATE_LOG`, `create()` on every product table and `grant_app()`
     again. A frozen copy in the migration would be replaced by the live code within the same `migrate`. It
     could only diverge from what the health probe (web/health.py:473) and the tests check.
  2. "Every product table" is computed by introspection at run time (`product_tables()`,
     ledger_log.py:147-152). A frozen table list goes stale as soon as wave 3 adds a table.
  3. `grant_app` reads the role name and password from settings (config/settings.py:231-258).
- **Needs first:**
  - every product table, including `core_recordevent`: `grant_app` names it unconditionally
    (ledger_log.py:235-236), and the guard `core_recordevent_kept` is made only if it exists;
  - the settings `DATABASE_APP_ROLE` and `DATABASE_APP_PASSWORD`;
  - on a two-role database, running as the owner (`ERP_DATABASE_AS_OWNER=1`, deploy/entrypoint.sh:18). Otherwise
    `grant_app` raises: "the role migrating ... would own the tables".
- **SQLite:** `create`, `drop` and `grant_app` each return on their first line (ledger_log.py:166, 178, 199).
- **Depend on the squash-time last migrations, not later ones.** web is a dependent of every app. A later test
  that migrates an app back to its fresh 0001 then does not unapply web; only migrating an app to zero does. That
  is how the old history behaved: web 0001 depended on mid-history nodes. Tables added by later migrations get
  their trigger from the post_migrate hook, as in the old history.

### C3, CARRY-SEED: guarded rights (core 0038 and 0055 merged)

**Carry:** one core migration, after the one that creates `GuardedRight`. It depends on that migration,
`("auth", "0012_alter_user_first_name_max_length")` and `("contenttypes", "0002_remove_content_type_name")`. It
holds the module-level `GUARDED` below (0038's 13 rows, then 0055's 4) and `seed`/`unseed` copied verbatim from
core 0038. `apps/core/tests_second_factor.py:88-99` reads that module-level name.

```python
GUARDED = [
    ("accounting", "payment", "post_payment", "Can post and void payments"),
    ("hr", "expenseclaim", "pay_expenseclaim", "Can pay an approved expense claim"),
    ("core", "partybankaccount", "add_partybankaccount", "Can add party bank account"),
    ("core", "partybankaccount", "change_partybankaccount", "Can change party bank account"),
    ("hr", "employeepaydetails", "add_employeepaydetails", "Can add employee pay details"),
    ("hr", "employeepaydetails", "change_employeepaydetails", "Can change employee pay details"),
    ("hr", "salarytransferfile", "add_salarytransferfile", "Can add salary transfer file"),
    ("hr", "salaryadvance", "add_salaryadvance", "Can add salary advance"),
    ("purchasing", "vendorprofile", "hold_vendor_payments", "Can hold or release a vendor's payments"),
    ("hr", "payslip", "view_payslip", "Can view payslip"),
    ("hr", "employeepaydetails", "view_employeepaydetails", "Can view employee pay details"),
    ("auth", "user", "change_user", "Can change user"),
    ("auth", "user", "add_user", "Can add user"),
    ("core", "partybankaccount", "confirm_partybankaccount",
     "Can confirm a party's bank account that somebody else entered or changed"),
    ("purchasing", "purchaseorder", "approve_purchaseorder", "Can approve orders that breach the spend policy"),
    ("hr", "employeepaydetails", "confirm_employeepaydetails",
     "Can confirm an employee's bank account that somebody else entered or changed"),
    ("inventory", "stockadjustment", "approve_stockadjustment",
     "Can approve a stock adjustment or count moving more than the company's limit"),
]


def seed(apps, schema_editor):
    ContentType = apps.get_model("contenttypes", "ContentType")
    Permission = apps.get_model("auth", "Permission")
    GuardedRight = apps.get_model("core", "GuardedRight")
    for app_label, model, codename, name in GUARDED:
        kind, _ = ContentType.objects.get_or_create(app_label=app_label, model=model)
        permission, _ = Permission.objects.get_or_create(content_type=kind, codename=codename,
                                                         defaults={"name": name})
        GuardedRight.objects.get_or_create(permission=permission)


def unseed(apps, schema_editor):
    GuardedRight = apps.get_model("core", "GuardedRight")
    for app_label, _model, codename, _name in GUARDED:
        GuardedRight.objects.filter(permission__content_type__app_label=app_label,
                                    permission__codename=codename).delete()
```

- **Verified:**
  - the 17 rows equal `setup_roles.SECOND_FACTOR` (17), with both set differences empty;
  - each name is exactly what Django's `create_permissions` gives today. The post_migrate step therefore finds
    these rows and makes no duplicates.
  - The ContentType rows for hr, purchasing and inventory models are plain rows, so no other app's tables are
    needed.
- **SQLite:** the same, since it is ORM only.
- **Why carry, given a fallback:**
  - `second_factor.required()` falls back to `SECOND_FACTOR` when the table is empty (second_factor.py:167-172).
    A fresh database would therefore not sign a guarded right in on a password alone even without the seed.
  - The seed is carried because `EveryGuardedRightIsSeededTests` (tests_second_factor.py:144, untagged) requires
    a core migration whose `GUARDED` covers `SECOND_FACTOR`.
  - **If it is carried, it must carry all 17.** A partial seed makes the table non-empty and switches the
    fallback off. That was the g124 hole.

### C4, CARRY-SEED: the numbering row (core 0042, operation 1)

```python
def make_the_row(apps, schema_editor):
    apps.get_model("core", "DocumentNumbering").objects.get_or_create(pk=1)   # DocumentNumbering.ROW == 1
# RunPython(make_the_row, migrations.RunPython.noop), in the core migration that creates DocumentNumbering
```

- The post_migrate hook `make_the_numbering_row` (core/apps.py:15-29, connected at :274) makes the same row after
  every `migrate` command.
- Its own comment, "migrating to before the table existed: its migration makes the row", relies on the migration
  for executor-driven migrates. MigrationExecutor in tests emits no post_migrate.
- So carry it. It costs nothing. SQLite: the same.

### C5, CARRY-SEED: the customs valuation default (purchasing 0087)

```python
import datetime
from decimal import Decimal

CITATION = ("Customs Valuation (Determination of Value of Imported Goods) Rules, 2007, rule 10(2), "
            "provisos (i) and (ii), as amended by Notification 91/2017-Customs (N.T.) from 26 September 2017")


def load(apps, schema_editor):
    Default = apps.get_model("purchasing", "CustomsValuationDefault")
    Default.objects.get_or_create(valid_from=datetime.date(2017, 9, 26), defaults={
        "freight_percent": Decimal("20"), "insurance_percent": Decimal("1.125"), "citation": CITATION,
        "confirmed": False})


def unload(apps, schema_editor):
    apps.get_model("purchasing", "CustomsValuationDefault").objects.filter(
        valid_from=datetime.date(2017, 9, 26), citation=CITATION).delete()
```

- Nothing else makes this row: no command, fixture, hook or `load_demo`.
- `CustomsValuationDefault.on()` refuses without it (purchasing/imports.py:71-78), and go_live_check.py:126
  reads it.
- The fields are 6.3, 6.3, char 255, a unique date, and a boolean. The citation is 181 characters. Both values fit
  their columns as written.
- Needs `purchasing_customsvaluationdefault`. SQLite: the same.

## Answers

### 1. Are the trigram indexes in model Meta?

**No. They exist only in the migrations**, as RunPython from `apps.core.trigram.trigram_indexes`:
- accounting 0016:27, inventory 0033:34, purchasing 0044:36 and sales 0043:38;
- 22 (table, column) pairs.

No model declares a GinIndex, opclasses, `gin_trgm_ops` or an expression index. The models have 0 expression
indexes and 0 conditional indexes; the only expression constraint is manufacturing Shift's `Lower("code")`
UniqueConstraint. `makemigrations` cannot regenerate them, hence C1.

The plain B-tree indexes added beside them in the same four migrations **are** in Meta, and are regenerated:
- accounting/models.py:477 `journal_entry_by_date`, :1676 `payment_by_date`;
- inventory/models.py:995 `movement_by_time`, :999 `movement_replay`;
- purchasing/models.py:3985 `bill_by_date`;
- sales/models.py:2634 `invoice_by_date`.

The search filter relies on the trigram indexes (apps/core/api.py:646, a comment).

### 2. How does a table added after web 0003 get its change-log trigger?

**From post_migrate.**
- `apps/core/apps.py:316` connects `ledger_log.grant_after_migrate`.
- At the end of every `migrate`, as the owner, it runs `create(connection)`: `CREATE_LOG` again, plus
  `DROP TRIGGER IF EXISTS` / `CREATE TRIGGER erp_ledger_change` on every `product_tables()` entry. It then runs
  `grant_app` (ledger_log.py:239-253).

No later migration adds a trigger. Two checks report a table that lacks one:
- the health probe `_books_change_log` (web/health.py:473-497, registered at :519) names any product table
  without a firing trigger (`tables_without_their_trigger`, ledger_log.py:265-278);
- audit_invariants leaves that to the health check (audit_invariants.py:351).

**The catch for the fresh history:**
- `grant_after_migrate` does nothing unless `core_ledgerchange` already exists (`present()`,
  ledger_log.py:249-250, 256-262).
- Only `ledger_log.create()` makes that table. core 0043's LedgerChange is managed=False and makes none, and
  makemigrations will never make it.

So the fresh history **must keep a migration that calls `create()`**, which is C2. If it were dropped, a fresh
PostgreSQL database would have no log, no guards and no triggers, and the post_migrate hook would never make
them.

With C2 as written:
- on PostgreSQL, every product table has its trigger at the end of web 0001, and again after every migrate;
- on SQLite every call returns at once, and `present()` is False, so the hook does nothing.

### 3. Which helpers in migrations packages are still used after the squash?

**None.**
- `apps/accounting/migrations/_holds_money.py` (`mark()`) is used only by accounting 0023, hr 0019 and purchasing
  0058, which are all DROP-ROWFIX. The only other mention is tests_money_accounts.py:279, a migration-tagged
  test naming those nodes. Delete the helper with them.
- `web 0001`'s `TABLES` is imported by 0002 and 0003 (importlib) and by nothing outside them; it goes with them.

Modules outside migrations packages that the fresh migrations will still import:
- `apps.core.trigram` (C1);
- `apps.core.ledger_log` (C2, which is also runtime code);
- whatever the regenerated operations name: `apps.accounting.dated_rates.DatedRate`,
  `apps.core.attachments._path`, `apps.core.sealed.SealedCharField/SealedDateField`,
  `apps.manufacturing.woven.SpecificationMixin`, `apps.manufacturing.photo_checks._path`.

`apps.core.ledger_log._Exact` was imported by core 0043 as the JSON decoder; the regenerated LedgerChange will
import it again.

### 4. Is there anything in the history that the models do not describe?

Only the PostgreSQL objects of C1 and C2:
- the `pg_trgm` extension and 22 `*_trgm` GIN indexes;
- `core_ledgerchange` with its `bigserial` sequence and two indexes;
- the functions `erp_ledger_change()` (SECURITY DEFINER, `search_path=public,pg_temp`) and
  `erp_ledger_change_kept()`;
- the triggers `core_ledgerchange_kept`, `core_ledgerchange_not_truncated` and `core_recordevent_kept`;
- `erp_ledger_change` on every product table;
- `REVOKE TRUNCATE` on the log;
- the app role, its grants and default privileges.

Nothing else would be lost by a fresh makemigrations:
- **no** db_table renames: AlterModelTable 0, RenameModel 0, RenameField 0, RenameIndex 0. The only `db_table` is
  `core_ledgerchange`, on an unmanaged model, and it is the default name.
- **no** db_comment or db_table_comment, db_collation, or db_tablespace;
- **no** raw constraints: RunSQL 0, and all 487 conditional constraints and 1 expression constraint are in Meta,
  with an empty state diff;
- **no** sequences restarted or created.

The one schema change done outside the autodetector, manufacturing 0088's raw `ALTER TABLE ... DROP COLUMN` (or
`_remake_table` on SQLite), removes stray columns of a never-released draft (g25 development databases). They
never exist on a database built from the released history. With no renames in the history, constraint and index
names on an old-history database should match a fresh one; the schema comparison will confirm.

## The brief's "known seeds" that are not seeds

| Named | What it is | Class |
|---|---|---|
| accounting 0030 "TDS rates by date" | Op 0: TdsRate table (bases DatedRate). Op 7: one rate per **existing** TdsSection. No migration makes sections; statutory_load.py:107-121 makes sections and rates together (setup_indian_books, setup_statutory, load_demo) | REGENERATED + DROP-ROWFIX |
| accounting 0039 "bank rate" | BankRate table only; the accountant enters the rows (accounting/bank_rate.py docstring) | REGENERATED |
| assets 0008 "tax depreciation blocks" | TaxBlock tables only; rows come from `load_tax_depreciation_rates` | REGENERATED |
| core 0023 "attachments" | `upload_to=attachments._path` | REGENERATED |
| core 0043 "edit log" | LedgerChange, managed=False, state only; the table is C2's | REGENERATED |
| manufacturing 0001, 0059 | bases `woven.SpecificationMixin` | REGENERATED |
| manufacturing 0099 | `upload_to=photo_checks._path`; the "sequence" in it is the field `operation__sequence` | REGENERATED |
| manufacturing 0088 | the stray-column repair above | DROP-ROWFIX |
| sales 0065 / 0067 "seed ..." | fill approved figures on **existing** orders | DROP-ROWFIX |

Sealing (core 0041, hr 0045) and holds-money marks (accounting 0023, hr 0019, purchasing 0058) all act on existing
rows only: DROP-ROWFIX. A sealed field seals every value it saves (core/sealed.py:104-108). hr 0045's six
AlterFields are REGENERATED: the column type comes from `get_internal_type` = TextField, core/sealed.py:93-94.

## post_migrate hooks and runtime readers of migration names (survive the squash unchanged)

| Receiver or reader | What it does | After the squash |
|---|---|---|
| `apps.core.apps.make_the_numbering_row` (core/apps.py:274) | DocumentNumbering pk=1 | stays; C4 covers executor paths |
| `apps.core.ledger_log.grant_after_migrate` (core/apps.py:316) | log, guards, a trigger on every product table, grants | stays; needs C2 to have made the log |
| `apps.purchasing.msme.keep_unkept_due_dates` (purchasing/apps.py:18, msme.py:286) | terms_due_date and accepted_on on posted bills from before purchasing 0090/0091 | stays; nothing to do on a fresh database |
| `apps/core/chatter.py:138` `RULE_MIGRATION = ("core", "0047_followup_raised_by_a_rule")`, `rule_arrived()` :141-150, `todos_from_before_the_rule()` :153-185, used by go_live_check.py:451-472 | when the rule arrived, read off the django_migrations row | without `replaces` a fresh database has no such row: `rule_arrived()` is None and go_live_check says nothing, which is right for a fresh database. See open question 1 |
| `apps/core/ledger_log.py:46-47` | names `django_migrations` only to leave it out of the triggers | unchanged |

`sales 0067` reads `django_migrations` for when 0065 ran. It is DROP-ROWFIX and goes with the history.

## Tests the squash breaks that are NOT migration-tagged

`test_refs.py` found 47 test files that name a migration node. Their classes: 52 migration-tagged, 5 untagged.
The migration-tagged ones go with the old history. The untagged ones, plus two the pattern does not see, run in
every lane and fail after the squash:

- `apps/core/tests_review_audit.py:25` `ApplicationLayerProbes`: builds `project_state` at core `0043_edit_log`.
- `apps/imports/tests.py:904` `GoLiveCheckTests`: `test_when_the_rule_arrived_is_read_off_the_migrations_this_database_recorded`
  (:892) expects the django_migrations row core 0047.
- `apps/manufacturing/tests_trace.py:183` `WhoHoldsItTests`: imports the sales 0032 backfill.
- `apps/purchasing/tests_review_purch.py:344` `OneVendorInvoiceNumberTests`: imports purchasing 0079.
- `apps/sales/tests_seed_approved_figures.py:87` `AnOrderCutBeforeTheSeedKeepsItsApprovalTests`: imports sales 0065.
  The other class in that file is tagged.
- `apps/gst/tests_rcm_cutover.py:18`: a **module-level** import of accounting 0033, so the whole module fails to
  import, including `WaitingAccountCutoverTests` (:21).
- `apps/core/tests_second_factor.py:144` `EveryGuardedRightIsSeededTests` (SimpleTestCase): passes only if a core
  migration keeps the module-level `GUARDED` covering `SECOND_FACTOR`, which C3 does.

## Database check: the old history against a build straight from the models

I built two PostgreSQL databases, then dropped both. Each ran with `nice -n 19`; GATE_RUNNING was absent.

- `sq_survey_old`: the old history migrated as it stands (`migrate --noinput`). It printed `exit=0` with 623
  migrations applied, in `real 39m3.659s` on a machine at load average about 9.
- `sq_survey_models`: every table built straight from the models. This used a scratch settings module
  (`/tmp/claude-0/s/887869910331/scratchpad/squash/sq_models_settings.py`, `MIGRATION_MODULES` set to None for
  every app) and `migrate --run-syncdb`. It printed `exit=0` and took 1 min 25 s by the clock.

Script `/tmp/claude-0/s/887869910331/scratchpad/squash/schema_facts.sql` listed each schema as facts:
- tables;
- columns, with type, length, precision, nullability, default and collation;
- constraints, by name and definition;
- indexes, by name and definition;
- triggers, functions, extensions, comments and sequences.

There were 14,100 facts for the old database (460 tables) and 13,563 for the models build (458 tables).

**Only in the old history**, and nothing else:

| Kind | Count | What |
|---|---|---|
| extension | 1 | `pg_trgm` (C1) |
| function | 33 | 31 of pg_trgm's, `erp_ledger_change` (SECURITY DEFINER, `search_path=public, pg_temp`), `erp_ledger_change_kept` (C1, C2) |
| index | 26 | the 22 `*_trgm` (C1); `core_ledgerchange_pkey`, `_at`, `_row` (C2); `django_migrations_pkey` |
| trigger | 456 | `erp_ledger_change` on 453 tables, plus `core_ledgerchange_kept`, `core_ledgerchange_not_truncated`, `core_recordevent_kept` (C2) |
| table, columns, sequence, constraint | 2, 15, 2, 2 | `core_ledgerchange` (11 columns, `bigserial`, defaults `clock_timestamp()`, `CURRENT_USER`, `txid_current()`) (C2); `django_migrations`, which a syncdb with no migrations does not make |
| column type | 3 | `auth_group_permissions.id`, `auth_user_groups.id`, `auth_user_user_permissions.id` are bigint in the old history and integer in the models build |

The 3 auth columns come from how the models build was made, not from anything the squash would lose. auth's
AppConfig sets `default_auto_field = AutoField`, while the project's `DEFAULT_AUTO_FIELD` is `BigAutoField`.
Django's own auth migrations build those through tables at the project default. Those migrations are not
squashed, so the fresh history keeps bigint.

**Every project table, column, constraint, index name and sequence otherwise matched exactly.** There were no
comments in either database. This confirms answer 4 empirically: apart from C1 and C2, a fresh history built
from the models loses nothing.

Further checks in the old database:
- 460 public tables. 453 carry `erp_ledger_change`, enabled. The 7 without it are exactly `auth_permission`,
  `django_admin_log`, `django_content_type`, `django_migrations`, `django_session`, `core_ledgerchange` and
  `core_recordevent`.
- The log has owner ACL `{erp=arwdxt/erp}`, so the owner has no TRUNCATE (D) left, as `REVOKE TRUNCATE ... FROM
  CURRENT_USER` intends. It held 0 rows.
- Roles: only `erp` and `postgres`. This lane runs with one role (`DATABASE_APP_ROLE` empty), so `grant_app` did
  nothing, as designed.
- Seeds:
  - `core_guardedright` 17 (C3);
  - `core_documentnumbering` 1 (C4);
  - `purchasing_customsvaluationdefault` one row, `2017-09-26 20.000 1.125 false` (C5).

  The models build had 0, 1 (made by post_migrate) and 0 of these. That is what C3 and C5 add and C4 only backs
  up.

## Open questions (CHECK)

1. Will the fresh migrations carry `replaces`? The brief says fresh starting migrations for databases built only
   from them, so I assumed not.
   - Without `replaces`, chatter's `RULE_MIGRATION` / `rule_arrived()` and go_live_check's "to-dos from before
     the rule" line can never fire again. Retire them, and with them change apps/imports/tests.py:892 and
     audit_invariants.py:348's exemption `core.todos_from_before_the_rule`.
   - With `replaces`, the 605 old files must stay on disk beside the new ones, which defeats the gate saving.
2. Rewrite or delete the six untagged tests above. They test row-fixes that will no longer exist; a fresh
   database has nothing to fix.
3. C3 is carried to keep `EveryGuardedRightIsSeededTests` and the "on file from the first migrate" rule. The
   alternative is to drop both seeds and that test, relying on `second_factor.required()`'s fallback to
   `SECOND_FACTOR` on an empty table (second_factor.py:167-172). This is the owner's choice; it changes no data.
4. Delete `apps/accounting/migrations/_holds_money.py` with the history. Nothing else uses it.
5. On a database whose owner may not `CREATE EXTENSION pg_trgm`, C1 prints a line and carries on without the
   indexes, exactly as today. Nothing ever retries. Is that still wanted for the plant's first database, or
   should it refuse?

## The full table (one row per operation)

Columns: app, migration, op index, operation class, class, reason, carry source or literal. "C1" to "C5" refer to
the sections above.

| app | migration | op | op class | class | reason | carry source or literal |
|---|---|---|---|---|---|---|
| accounting | 0016_list_indexes | 2 | RunPython | CARRY-SCHEMA | pg_trgm and 5 GIN trigram indexes on UPPER(col::text) (apps/core/trigram.py:25-57), made by RunPython only: no model Meta declares them, so makemigrations cannot regenerate them; ?search= reads them (apps/core/api.py:646). | C1 trigram_indexes(('accounting_payment', 'number'), ('accounting_payment', 'reference'), ('accounting_payment', 'memo'), ('accounting_journalentry', 'reference'), ('accounting_journalentry', 'memo')); needs accounting_journalentry, accounting_payment; SQLite: returns at once (trigram.py:29-30). |
| accounting | 0023_account_holds_money | 1 | RunPython | DROP-ROWFIX | Marks holds_money on accounts existing payments, statements and the company's bank named (_holds_money.mark). Fresh DB: no such rows at migrate time. setup_indian_books makes each account with holds_money set (setup_indian_books.py:278-298). |  |
| accounting | 0030_tds_rates_by_date | 0 | CreateModel | REGENERATED | State reference to project code (TdsRate bases=(apps.accounting.dated_rates.DatedRate, Model)); not a database object. The autodetector writes it again from the models (state diff old history vs models: no changes). | nothing: makemigrations |
| accounting | 0030_tds_rates_by_date | 7 | RunPython | DROP-ROWFIX | One unconfirmed TdsRate per existing TdsSection, from the section's old columns before they go. No migration makes a TdsSection; on a fresh DB sections and dated rates come together from statutory_load (statutory_load.py:107-121), via setup_indian_books / setup_statutory. |  |
| accounting | 0033_reverse_charge_waiting_account_cutover | 0 | RunPython | DROP-ROWFIX | Sets reverse_charge_waiting_account to 1319 on existing reverse-charge taxes. setup_indian_books does the same for new books (setup_indian_books.py:189-190). |  |
| accounting | 0035_tcs_declaration_form_follows_its_date | 1 | RunPython | DROP-ROWFIX | Re-names TcsDeclaration.form by date on existing rows. save() sets it on every new row (accounting/tcs.py:149). |  |
| accounting | 0039_bank_rate | 0 | CreateModel | REGENERATED | State reference to project code (BankRate bases DatedRate; table only, it seeds nothing: rows are entered by the accountant, accounting/bank_rate.py:1-11); not a database object. The autodetector writes it again from the models (state diff old history vs models: no changes). | nothing: makemigrations |
| assets | 0007_what_each_asset_stands_on | 3 | RunPython | DROP-ROWFIX | Freezes asset account, accumulated account and method on existing fixed assets from their posted entries. Fresh DB: no such rows at migrate time. |  |
| assets | 0008_tax_depreciation_by_block | 4 | CreateModel | REGENERATED | State reference to project code (bases DatedRate; table only: blocks and rates come from load_tax_depreciation_rates.py:37-46); not a database object. The autodetector writes it again from the models (state diff old history vs models: no changes). | nothing: makemigrations |
| core | 0017_sequence_counter_per_year | 1 | RunPython | DROP-ROWFIX | Copies each existing yearly DocumentSequence counter into DocumentSequenceYear before current_year goes. Fresh DB: no such rows at migrate time. |  |
| core | 0023_attachments | 0 | CreateModel | REGENERATED | State reference to project code (upload_to=apps.core.attachments._path); not a database object. The autodetector writes it again from the models (state diff old history vs models: no changes). | nothing: makemigrations |
| core | 0033_kept_credentials_digested | 1 | RunPython | DROP-ROWFIX | Digests existing kept passwords; one KeptCredential per existing User. No migration makes a User. Fresh DB: no such rows at migrate time. |  |
| core | 0034_kept_credentials_at_the_event | 3 | RunPython | DROP-ROWFIX | Re-keeps existing KeptCredential rows at the event, from RecordEvent history. Fresh DB: no such rows at migrate time. |  |
| core | 0038_guarded_rights_seeded | 0 | RunPython | CARRY-SEED | 13 GuardedRight rows (Permission and ContentType made if missing) on file from the first migrate, before setup_roles: a database migrated and not yet set up signed a guarded right in on a password alone (review F3, F10). Nothing else makes them until setup_roles runs. | C3, merged with core 0055: module-level GUARDED (17 tuples) + seed()/unseed() verbatim; the name GUARDED is read by tests_second_factor.py:88-99,144-151. |
| core | 0041_secondfactor_sealed_secret | 1 | RunPython | DROP-ROWFIX | Seals existing SecondFactor.secret into sealed_secret before the clear column goes. Fresh DB: no such rows at migrate time. |  |
| core | 0042_documentnumbering | 1 | RunPython | CARRY-SEED | The DocumentNumbering row pk=1 (O257). post_migrate make_the_numbering_row also makes it (core/apps.py:15-29,274), so a full migrate is covered either way; carried for a partial migrate, at no cost. | C4 apps.get_model('core','DocumentNumbering').objects.get_or_create(pk=1); reverse noop; needs core.DocumentNumbering. |
| core | 0043_edit_log | 0 | CreateModel | REGENERATED | LedgerChange, managed=False, db_table core_ledgerchange (the default name), decoder=ledger_log._Exact: state only, makes no table. Regenerated from the model. The table itself is ledger_log.create()'s (C2). | nothing: makemigrations |
| core | 0055_guarded_rights_added | 0 | RunPython | CARRY-SEED | 4 more GuardedRight rows (confirm_partybankaccount, approve_purchaseorder, confirm_employeepaydetails, approve_stockadjustment): 0038+0055 = setup_roles.SECOND_FACTOR's 17. | C3 (merged with core 0038). |
| gst | 0012_kept_as_issued | 4 | RunPython | DROP-ROWFIX | Fills recipient_gstin and letterhead on existing self-invoices and payment vouchers from today's settings. Fresh DB: no such rows at migrate time. |  |
| hr | 0009_statutory_contributions | 12 | RunPython | DROP-ROWFIX | posted_liability_account on lines of posted pay runs. Fresh DB: no such rows at migrate time. |  |
| hr | 0019_claims_paid_from_hold_money | 0 | RunPython | DROP-ROWFIX | Marks holds_money on accounts existing claims were paid from (_holds_money.mark). Fresh DB: no such rows at migrate time. |  |
| hr | 0021_a_claim_keeps_every_entry_it_posted | 1 | RunPython | DROP-ROWFIX | Links existing claims to the entries they name. Fresh DB: no such rows at migrate time. |  |
| hr | 0034_esi_reads_the_dated_rates | 0 | RunPython | DROP-ROWFIX | Clears ESI components' ceilings; existing ESI compensation rows become 1. Fresh DB: no such rows at migrate time. |  |
| hr | 0043_punched_days_a_hand_corrected | 0 | RunPython | DROP-ROWFIX | Re-marks hand-corrected punched days as manual. Fresh DB: no such rows at migrate time. |  |
| hr | 0045_seal_a_persons_particulars | 0 | AlterField | REGENERATED | State reference to project code (apps.core.sealed.SealedCharField; column type TextField from get_internal_type, sealed.py:93-94); not a database object. The autodetector writes it again from the models (state diff old history vs models: no changes). | nothing: makemigrations |
| hr | 0045_seal_a_persons_particulars | 1 | AlterField | REGENERATED | State reference to project code (apps.core.sealed.SealedCharField); not a database object. The autodetector writes it again from the models (state diff old history vs models: no changes). | nothing: makemigrations |
| hr | 0045_seal_a_persons_particulars | 2 | AlterField | REGENERATED | State reference to project code (apps.core.sealed.SealedCharField); not a database object. The autodetector writes it again from the models (state diff old history vs models: no changes). | nothing: makemigrations |
| hr | 0045_seal_a_persons_particulars | 3 | AlterField | REGENERATED | State reference to project code (apps.core.sealed.SealedDateField); not a database object. The autodetector writes it again from the models (state diff old history vs models: no changes). | nothing: makemigrations |
| hr | 0045_seal_a_persons_particulars | 4 | AlterField | REGENERATED | State reference to project code (apps.core.sealed.SealedCharField); not a database object. The autodetector writes it again from the models (state diff old history vs models: no changes). | nothing: makemigrations |
| hr | 0045_seal_a_persons_particulars | 5 | AlterField | REGENERATED | State reference to project code (apps.core.sealed.SealedCharField); not a database object. The autodetector writes it again from the models (state diff old history vs models: no changes). | nothing: makemigrations |
| hr | 0045_seal_a_persons_particulars | 6 | RunPython | DROP-ROWFIX | Seals plaintext in 6 columns and scrubs them from core_recordevent.changes, by raw SQL (cursor; ::jsonb cast on PostgreSQL, hr 0045:41). Fresh DB: no plaintext, the field seals every value it saves (sealed.py:104-108). |  |
| inventory | 0009_stockmovement_document_quantity_stockmovement_uom_and_more | 2 | RunPython | DROP-ROWFIX | uom and document_quantity on existing movements. Fresh DB: no such rows at migrate time. |  |
| inventory | 0030_refold_company_wide_valuation | 0 | RunPython | DROP-ROWFIX | Deletes company-wide valuation snapshots, a cache the next read refolds. Fresh DB: no such rows at migrate time. |  |
| inventory | 0033_list_indexes | 3 | RunPython | CARRY-SCHEMA | pg_trgm and 3 GIN trigram indexes on UPPER(col::text) (apps/core/trigram.py:25-57), made by RunPython only: no model Meta declares them, so makemigrations cannot regenerate them; ?search= reads them (apps/core/api.py:646). | C1 trigram_indexes(('inventory_stockmovement', 'reference'), ('inventory_lot', 'code'), ('inventory_lot', 'supplier_reference')); needs inventory_lot, inventory_stockmovement; SQLite: returns at once (trigram.py:29-30). |
| inventory | 0037_refold_below_zero_fifo_and_specific | 0 | RunPython | DROP-ROWFIX | Deletes FIFO and specific snapshots (cache). Fresh DB: no such rows at migrate time. |  |
| inventory | 0039_moved_from | 1 | RunPython | DROP-ROWFIX | moved_from on existing arrivals. Fresh DB: no such rows at migrate time. |  |
| inventory | 0040_movement_money | 1 | RunPython | DROP-ROWFIX | Gives each existing movement its money by replay, deletes every snapshot, prints what it could not read. Fresh DB: no such rows at migrate time. |  |
| inventory | 0047_reason_follows_books_opening | 1 | RunPython | DROP-ROWFIX | The existing OPENING reason follows the books' opening account. setup_stores makes it with follows_books_opening (setup_stores.py:80). |  |
| inventory | 0052_movement_booked_on | 1 | RunPython | DROP-ROWFIX | booked_on from occurred_at on existing movements; new rows set it. Fresh DB: no such rows at migrate time. |  |
| inventory | 0063_stockmovement_gives_back | 1 | RunPython | DROP-ROWFIX | gives_back on existing return-to-stores movements. Fresh DB: no such rows at migrate time. |  |
| manufacturing | 0001_initial | 3 | CreateModel | REGENERATED | State reference to project code (bases apps.manufacturing.woven.SpecificationMixin); not a database object. The autodetector writes it again from the models (state diff old history vs models: no changes). | nothing: makemigrations |
| manufacturing | 0001_initial | 4 | CreateModel | REGENERATED | State reference to project code (bases apps.manufacturing.woven.SpecificationMixin); not a database object. The autodetector writes it again from the models (state diff old history vs models: no changes). | nothing: makemigrations |
| manufacturing | 0001_initial | 5 | CreateModel | REGENERATED | State reference to project code (bases apps.manufacturing.woven.SpecificationMixin); not a database object. The autodetector writes it again from the models (state diff old history vs models: no changes). | nothing: makemigrations |
| manufacturing | 0032_fold_thread_colours_solvents | 14 | RunPython | DROP-ROWFIX | Folds print colours on existing bag specifications. Fresh DB: no such rows at migrate time. |  |
| manufacturing | 0033_coating_blend | 1 | RunPython | DROP-ROWFIX | One coating line per existing specification with a lamination item. Fresh DB: no such rows at migrate time. |  |
| manufacturing | 0059_liner_line | 1 | CreateModel | REGENERATED | State reference to project code (bases apps.manufacturing.woven.SpecificationMixin); not a database object. The autodetector writes it again from the models (state diff old history vs models: no changes). | nothing: makemigrations |
| manufacturing | 0059_liner_line | 2 | CreateModel | REGENERATED | State reference to project code (bases apps.manufacturing.woven.SpecificationMixin); not a database object. The autodetector writes it again from the models (state diff old history vs models: no changes). | nothing: makemigrations |
| manufacturing | 0078_workorder_wip_account | 1 | RunPython | DROP-ROWFIX | Freezes wip_account on existing released and closed runs. Fresh DB: no such rows at migrate time. |  |
| manufacturing | 0086_scale_readings_are_the_bridges | 0 | RunPython | DROP-ROWFIX | Moves add_scalereading from existing Station and Production Supervisor groups to Scale bridge. On a fresh DB it only makes the Scale bridge group (and the permission, named as create_permissions names it): setup_roles makes that group with that right (setup_roles.py:965) at every start (deploy/entrypoint.sh:21), as it makes every other role; every test using the role calls setup_roles. |  |
| manufacturing | 0088_scale_reading_names_its_weighing | 3 | RunPython | DROP-ROWFIX | Repairs a never-released draft (g25 test and dev databases): carries inventory_weighing.gross/tare_reading_id across and drops them (raw ALTER on PostgreSQL, _remake_table on SQLite). Those columns never exist on a database built from the released history: elsewhere it introspects and returns. |  |
| manufacturing | 0089_shift_code_unique_whatever_the_case | 0 | RunPython | DROP-ROWFIX | Pre-check: refuses, changing nothing, when two shifts share a code in other letters. Fresh DB: no such rows at migrate time. The Lower(code) UniqueConstraint is in Meta and regenerated. |  |
| manufacturing | 0090_work_centre_rate_positive | 0 | RunPython | DROP-ROWFIX | Pre-check: refuses when a work centre is rated at nought or less. Fresh DB: no such rows at migrate time. The constraint is in Meta. |  |
| manufacturing | 0099_photo_checks | 4 | CreateModel | REGENERATED | State reference to project code (upload_to=apps.manufacturing.photo_checks._path); not a database object. The autodetector writes it again from the models (state diff old history vs models: no changes). | nothing: makemigrations |
| purchasing | 0044_list_indexes | 3 | RunPython | CARRY-SCHEMA | pg_trgm and 6 GIN trigram indexes on UPPER(col::text) (apps/core/trigram.py:25-57), made by RunPython only: no model Meta declares them, so makemigrations cannot regenerate them; ?search= reads them (apps/core/api.py:646). | C1 trigram_indexes(('purchasing_purchaseorder', 'number'), ('purchasing_purchaseorder', 'reference'), ('purchasing_bill', 'number'), ('purchasing_bill', 'reference'), ('purchasing_goodsreceipt', 'number'), ('purchasing_goodsreceipt', 'reference')); needs purchasing_bill, purchasing_goodsreceipt, purchasing_purchaseorder; SQLite: returns at once (trigram.py:29-30). |
| purchasing | 0058_challans_paid_from_hold_money | 0 | RunPython | DROP-ROWFIX | Marks holds_money on accounts existing TDS challans were paid from (_holds_money.mark). Fresh DB: no such rows at migrate time. |  |
| purchasing | 0060_allocation_dated_on_its_own_day | 1 | RunPython | DROP-ROWFIX | BillPayment.date from its payment's day. Fresh DB: no such rows at migrate time. |  |
| purchasing | 0061_bill_keeps_its_msme_category | 1 | RunPython | DROP-ROWFIX | msme_category on posted bills from the vendor's profile. Fresh DB: no such rows at migrate time. |  |
| purchasing | 0063_a_supplier_credit_note_is_one_in_its_year | 3 | RunPython | DROP-ROWFIX | supplier_note_key on existing debit notes; clashes printed, not merged. Fresh DB: no such rows at migrate time. |  |
| purchasing | 0074_posted_account | 1 | RunPython | DROP-ROWFIX | posted_account on existing TDS deductions from their entries; refuses where an entry does not say. Fresh DB: no such rows at migrate time. |  |
| purchasing | 0076_a_vendor_invoice_is_one_in_its_year | 2 | RunPython | DROP-ROWFIX | reference_key on existing bills. Fresh DB: no such rows at migrate time. |  |
| purchasing | 0079_document_numbers_keyed_by_one_rule | 0 | RunPython | DROP-ROWFIX | Re-keys reference_key and supplier_note_key on every existing bill. Fresh DB: no such rows at migrate time. |  |
| purchasing | 0081_approved_figures_in_base | 0 | RunPython | DROP-ROWFIX | approved_figures put in the base currency on existing approved orders. Fresh DB: no such rows at migrate time. |  |
| purchasing | 0082_billlinetax_owed_account | 1 | RunPython | DROP-ROWFIX | owed_account on existing reverse-charge bill line taxes. Fresh DB: no such rows at migrate time. |  |
| purchasing | 0083_billlinetax_credit_accounts | 3 | RunPython | DROP-ROWFIX | waiting and credit accounts on existing reverse-charge bill line taxes. Fresh DB: no such rows at migrate time. |  |
| purchasing | 0087_customs_valuation_defaults | 0 | RunPython | CARRY-SEED | The one CustomsValuationDefault row (Customs Valuation Rules 2007 r.10(2) provisos: freight 20%, insurance 1.125% of FOB, from 26 Sep 2017, unconfirmed). Nothing else makes it; CustomsValuationDefault.on() refuses without a row (purchasing/imports.py:71-78). | C5 get_or_create(valid_from=date(2017, 9, 26), defaults={'freight_percent': Decimal('20'), 'insurance_percent': Decimal('1.125'), 'citation': CITATION, 'confirmed': False}); reverse unload(). |
| purchasing | 0089_taxes_taken_under | 3 | RunPython | DROP-ROWFIX | taxes_taken_under on existing bills and orders. Fresh DB: no such rows at migrate time. |  |
| purchasing | 0090_bill_keeps_its_terms_due_date | 1 | RunPython | DROP-ROWFIX | terms_due_date from due_date on existing bills; MSME bills left to post_migrate keep_unkept_due_dates. Fresh DB: no such rows at migrate time. |  |
| purchasing | 0093_a_discount_a_row | 1 | RunPython | DROP-ROWFIX | One BillDiscount per existing bill's settlement discount. Fresh DB: no such rows at migrate time. |  |
| purchasing | 0095_what_a_note_undid_of_each_discount | 2 | RunPython | DROP-ROWFIX | undone_amount on existing discounts. Fresh DB: no such rows at migrate time. |  |
| purchasing | 0098_deduction_at_a_nil_rate | 3 | RunPython | DROP-ROWFIX | reversed_on from the reversal entry's day on existing deductions. Fresh DB: no such rows at migrate time. |  |
| purchasing | 0098_deduction_at_a_nil_rate | 5 | RunPython | DROP-ROWFIX | Forward is noop; backward refuses while nil-rate rows exist. A fresh history has no backward across it. |  |
| sales | 0032_return_allocations | 0 | RunPython | DROP-ROWFIX | DeliveryAllocation rows for existing posted returns. Fresh DB: no such rows at migrate time. |  |
| sales | 0037_order_line_tolerance | 7 | RunPython | DROP-ROWFIX | Tolerance 0 on existing order lines. Fresh DB: no such rows at migrate time. |  |
| sales | 0043_list_indexes | 4 | RunPython | CARRY-SCHEMA | pg_trgm and 8 GIN trigram indexes on UPPER(col::text) (apps/core/trigram.py:25-57), made by RunPython only: no model Meta declares them, so makemigrations cannot regenerate them; ?search= reads them (apps/core/api.py:646). | C1 trigram_indexes(('sales_invoice', 'number'), ('sales_invoice', 'reference'), ('sales_salesorder', 'number'), ('sales_salesorder', 'reference'), ('sales_delivery', 'number'), ('sales_delivery', 'reference'), ('sales_quotation', 'number'), ('sales_quotation', 'reference')); needs sales_delivery, sales_invoice, sales_quotation, sales_salesorder; SQLite: returns at once (trigram.py:29-30). |
| sales | 0046_customer_sales_rep | 2 | RunPython | DROP-ROWFIX | view_every_customer to existing groups and users that read parties. On a fresh DB view_party does not exist yet during migrate, so it returns having made only the permission row create_permissions makes anyway, with the same name; setup_roles gives it. |  |
| sales | 0063_allocation_dated_on_its_own_day | 1 | RunPython | DROP-ROWFIX | InvoicePayment.date from its payment's day. Fresh DB: no such rows at migrate time. |  |
| sales | 0065_seed_approved_figures | 0 | RunPython | DROP-ROWFIX | Despite the name: approved_figures on existing approved orders. Fresh DB: no such rows at migrate time. |  |
| sales | 0067_seed_charge_lines_by_name | 0 | RunPython | DROP-ROWFIX | Despite the name: raises charge lines' figures on orders 0065 seeded (reads django_migrations for when 0065 ran). Fresh DB: no such rows at migrate time. |  |
| sales | 0071_posted_account | 1 | RunPython | DROP-ROWFIX | posted_account on existing TCS collections; refuses where an entry does not say. Fresh DB: no such rows at migrate time. |  |
| sales | 0072_tcs_section_by_date | 1 | RunPython | DROP-ROWFIX | section_code on existing TCS collections. Fresh DB: no such rows at migrate time. |  |
| sales | 0075_tcs_codes_kept | 2 | RunPython | DROP-ROWFIX | collection_code and section_code on existing collections and challans. Fresh DB: no such rows at migrate time. |  |
| sales | 0077_one_opportunity_an_order | 0 | RunPython | DROP-ROWFIX | Pre-check: refuses when two opportunities were won into one order. Fresh DB: no such rows at migrate time. The constraint is in Meta. |  |
| sales | 0079_b2cl_limit_filled | 0 | RunPython | DROP-ROWFIX | b2cl_limit on posted invoices from the setting; prints the count. Fresh DB: no such rows at migrate time. |  |
| sales | 0080_approved_figures_in_base | 0 | RunPython | DROP-ROWFIX | approved_figures put in the base currency on existing approved sales orders. Fresh DB: no such rows at migrate time. |  |
| sales | 0084_taxes_taken_under | 4 | RunPython | DROP-ROWFIX | taxes_taken_under on existing documents. Fresh DB: no such rows at migrate time. |  |
| sales | 0086_a_discount_a_row | 1 | RunPython | DROP-ROWFIX | One InvoiceDiscount per existing invoice's settlement discount. Fresh DB: no such rows at migrate time. |  |
| sales | 0088_what_a_note_undid_of_each_discount | 2 | RunPython | DROP-ROWFIX | undone_amount on existing discounts. Fresh DB: no such rows at migrate time. |  |
| sales | 0088_what_a_note_undid_of_each_discount | 4 | RunPython | DROP-ROWFIX | undone_amount on existing write-offs. Fresh DB: no such rows at migrate time. |  |
| sales | 0103_returns_made_before_replacements_count_as_credited | 0 | RunPython | DROP-ROWFIX | credited=True on existing posted returns. Fresh DB: no such rows at migrate time. |  |
| web | 0001_books_change_log | 0 | RunPython | CARRY-SCHEMA | The books' change log (ledger_log.py:88-173): core_ledgerchange with its bigserial and 2 indexes, functions erp_ledger_change() and erp_ledger_change_kept(), guard triggers on the log (UPDATE/DELETE, TRUNCATE) and core_recordevent, REVOKE TRUNCATE, the erp_ledger_change trigger on the 19 books tables. Not in any model (LedgerChange is managed=False). | C2: one op for web 0001-0003, calling the live ledger_log.create() and grant_app(); reverse drops the triggers then drop(). Needs every product table and core_recordevent. SQLite: returns at once. |
| web | 0002_books_log_two_roles | 0 | RunPython | CARRY-SCHEMA | The trigger function made again SECURITY DEFINER (the same create()) and grant_app(): the application's role made if absent, rows to read and write, default privileges, the log read only (ledger_log.py:193-236). | C2. |
| web | 0003_every_table_logged | 0 | RunPython | CARRY-SCHEMA | The trigger on every product table: create() with no list reads product_tables() by introspection (ledger_log.py:147-152,168-173). | C2. |
