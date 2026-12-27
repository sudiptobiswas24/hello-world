"""
A database built from the migration history, the way the plant builds it, is the models' schema plus what only the
history makes (O879, the squash of 2026).

deploy/entrypoint.sh migrates as the owner (DATABASE_OWNER_URL, ERP_DATABASE_AS_OWNER=1) with the application's
own role named (DATABASE_URL), and post_migrate runs. This test does the same, in a database of its own beside the
test database (its name and "_fresh"), with a role of its own, and then asks of it:
- nothing is left to migrate;
- every product table has the books' change log trigger, and the application's role owns nothing, reads and
  writes the rows of every other table and uses every sequence, only reads the log and only reads and adds to the
  edit log, may not truncate, trigger or reference, and has the two default privileges that give it the same on
  what a later migration makes (apps/core/ledger_log.py, grant_app);
- before setup_roles has run, every right the setup guards is on file (g124), the numbering row is there, the
  customs valuation default of 26 September 2017 is, unconfirmed, and so are the rows wave 3's migrations loaded
  and the squash carries frozen: the 13 dated GST figures (gst 0019), confirmed on the day of the build; the two
  export obligation rules of the Foreign Trade Policy 2023 (purchasing 0111) and the realisation period of
  12 January 2016 (sales 0112), unconfirmed;
- the 22 trigram indexes the old history built, by name, are there (apps/core/trigram.py): the names are written
  out, as read off a database built from the old history at the squash, so a carry lost from the fresh history,
  or a change to trigram._name(), fails here rather than shrinking what is expected with it;
- the schema is the models': every table, column (type, null, default, identity), constraint (check, unique,
  partial, foreign key and whether deferrable) and index is the one a schema built from the models alone has, in
  a schema of the same database, but for the change log's table and the trigram indexes.

PostgreSQL only: on SQLite the history makes nothing the models do not describe. It takes a few minutes, so it runs
in the migration lane (@tag("migration")); the role it makes needs CREATEROLE, as tests_books_log_roles' does.
"""

import os
import re
import secrets
import subprocess
import sys
import unittest

from django.apps import apps
from django.conf import settings
from django.db import connection
from django.test import SimpleTestCase, tag

MODELS_ONLY = "models_only"
FACTS = {
    "columns": """
        SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull,
               coalesce(pg_get_expr(d.adbin, d.adrelid), ''), a.attidentity, a.attgenerated
        FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
        LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
        WHERE n.nspname = %s AND c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped""",
    "constraints": """
        SELECT c.relname, k.conname, k.contype, pg_get_constraintdef(k.oid), k.condeferrable, k.condeferred
        FROM pg_constraint k JOIN pg_class c ON c.oid = k.conrelid JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = %s""",
    "indexes": "SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = %s",
    "sequences": """
        SELECT t.relname, s.relname, format_type(q.seqtypid, NULL), q.seqstart, q.seqincrement, q.seqmax
        FROM pg_sequence q JOIN pg_class s ON s.oid = q.seqrelid JOIN pg_namespace n ON n.oid = s.relnamespace
        LEFT JOIN pg_depend d ON d.objid = s.oid AND d.classid = 'pg_class'::regclass
             AND d.refclassid = 'pg_class'::regclass
        LEFT JOIN pg_class t ON t.oid = d.refobjid
        WHERE n.nspname = %s""",
}


# Read off sq_w3_old, built by migrate from the old history at pre-squash-2026 (pg_indexes, "%_trgm"): 22, the
# same 22 as at 57248f7c (wave 3 added none). A trigram index a later migration adds is added here with it.
TRIGRAM_INDEXES = [
    "accounting_journalentry_memo_trgm", "accounting_journalentry_reference_trgm", "accounting_payment_memo_trgm",
    "accounting_payment_number_trgm", "accounting_payment_reference_trgm", "inventory_lot_code_trgm",
    "inventory_lot_supplier_reference_trgm", "inventory_stockmovement_reference_trgm", "purchasing_bill_number_trgm",
    "purchasing_bill_reference_trgm", "purchasing_goodsreceipt_number_trgm", "purchasing_goodsreceipt_reference_trgm",
    "purchasing_purchaseorder_number_trgm", "purchasing_purchaseorder_reference_trgm", "sales_delivery_number_trgm",
    "sales_delivery_reference_trgm", "sales_invoice_number_trgm", "sales_invoice_reference_trgm",
    "sales_quotation_number_trgm", "sales_quotation_reference_trgm", "sales_salesorder_number_trgm",
    "sales_salesorder_reference_trgm",
]


# The GST figures gst 0019 loaded and gst 0003_squashed_2026_special carries, frozen (kind, from, value, confirmed),
# as read off sq_w3_old, built by migrate from the old history at pre-squash-2026.
GST_FIGURES = [
    ("einvoice_report_days", "2023-11-01", "30.0000", True),
    ("einvoice_report_turnover", "2023-11-01", "1000000000.0000", True),
    ("einvoice_report_turnover", "2025-04-01", "100000000.0000", True),
    ("interest_percent", "2017-07-01", "18.0000", True),
    ("late_fee_ceiling_1_5", "2017-07-01", "5000.0000", True),
    ("late_fee_ceiling_1_5", "2021-07-01", "1000.0000", True),
    ("late_fee_ceiling_5", "2017-07-01", "5000.0000", True),
    ("late_fee_ceiling_5", "2021-07-01", "2500.0000", True),
    ("late_fee_ceiling_above", "2017-07-01", "5000.0000", True),
    ("late_fee_per_day", "2017-07-01", "25.0000", True),
    ("nil_late_fee_ceiling", "2017-07-01", "5000.0000", True),
    ("nil_late_fee_ceiling", "2021-07-01", "250.0000", True),
    ("nil_late_fee_per_day", "2017-07-01", "10.0000", True),
]


def managed_models():
    return [model for model in apps.get_models(include_auto_created=True)
            if model._meta.managed and not model._meta.proxy and not model._meta.swapped]


@tag("migration")
@unittest.skipUnless(connection.vendor == "postgresql", "the history makes nothing beyond the models on SQLite")
class AFreshDatabaseIsTheModelsAndWhatOnlyTheHistoryMakesTests(SimpleTestCase):
    def setUp(self):
        from django.db.backends.postgresql.base import DatabaseWrapper

        self.owner = connection.settings_dict
        self.name = f"{self.owner['NAME']}_fresh"[:63]
        self.role, self.password = f"{self.name}_app"[:63], secrets.token_hex(16)
        self.server = DatabaseWrapper({**self.owner, "NAME": "postgres"}, alias="fresh_build_server")
        self.addCleanup(self.server.close)
        with self.server.cursor() as cursor:
            cursor.execute("SELECT rolcreaterole OR rolsuper FROM pg_roles WHERE rolname = current_user")
            if not cursor.fetchone()[0]:
                self.skipTest("the test role cannot make a role: ALTER ROLE <it> CREATEROLE")
        self.drop()
        self.addCleanup(self.drop)
        with self.server.cursor() as cursor:
            cursor.execute(f'CREATE DATABASE "{self.name}"')
        self.fresh = DatabaseWrapper({**self.owner, "NAME": self.name}, alias="fresh_build")
        self.addCleanup(self.fresh.close)

    def drop(self):
        if getattr(self, "fresh", None) is not None:
            self.fresh.close()
        with self.server.cursor() as cursor:
            cursor.execute(f'DROP DATABASE IF EXISTS "{self.name}" WITH (FORCE)')
            cursor.execute(f'DROP ROLE IF EXISTS "{self.role}"')

    def manage(self, *args):
        def url(user, password):
            host, port = self.owner.get("HOST") or "localhost", self.owner.get("PORT") or "5432"
            return f"postgres://{user}:{password}@{host}:{port}/{self.name}"

        env = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings", "ERP_DATABASE_AS_OWNER": "1",
               "DATABASE_OWNER_URL": url(self.owner["USER"], self.owner["PASSWORD"]),
               "DATABASE_URL": url(self.role, self.password)}
        done = subprocess.run([sys.executable, "manage.py", *args], cwd=settings.BASE_DIR, env=env, text=True,
                              capture_output=True)
        return done.returncode, done.stdout + done.stderr

    def rows(self, sql, *params):
        with self.fresh.cursor() as cursor:
            cursor.execute(sql, params)
            return cursor.fetchall()

    def test_built_as_the_plant_builds_it(self):
        from apps.core import ledger_log
        from apps.core.management.commands.setup_roles import SECOND_FACTOR

        code, said = self.manage("migrate", "--noinput")
        self.assertEqual(code, 0, said[-4000:])
        code, said = self.manage("migrate", "--check")
        self.assertEqual(code, 0, f"migrations left after a migrate: {said[-2000:]}")

        # The books' change log, and the application's role: owns nothing; every table's rows to read and write
        # and every sequence to use, but the log only to read and the edit log only to read and add to; nothing
        # more; and the same on whatever a later migration makes (grant_app).
        self.assertTrue(ledger_log.present(self.fresh))
        self.assertEqual(ledger_log.tables_without_their_trigger(self.fresh), [])
        self.assertEqual(self.rows("""
            SELECT c.relname FROM pg_class c JOIN pg_roles r ON r.oid = c.relowner WHERE r.rolname = %s""",
                                   self.role), [])
        tables = "c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')"
        rights = {name: rights for name, rights in self.rows(f"""
            SELECT c.relname, string_agg(p, ',' ORDER BY p) FROM pg_class c,
                   unnest(ARRAY['DELETE', 'INSERT', 'SELECT', 'UPDATE']) p
            WHERE {tables} AND has_table_privilege(%s, c.oid, p) GROUP BY c.relname""", self.role)}
        every = {name for (name,) in self.rows(f"SELECT c.relname FROM pg_class c WHERE {tables}")}
        self.assertEqual(rights.pop(ledger_log.LOG), "SELECT")
        self.assertEqual(rights.pop("core_recordevent"), "INSERT,SELECT")
        self.assertEqual(sorted(name for name in every - {ledger_log.LOG, "core_recordevent"}
                                if rights.get(name) != "DELETE,INSERT,SELECT,UPDATE"), [])
        self.assertGreater(len(rights), 400)
        self.assertEqual(self.rows(f"""
            SELECT c.relname FROM pg_class c WHERE {tables} AND (has_table_privilege(%s, c.oid, 'TRUNCATE')
                OR has_table_privilege(%s, c.oid, 'TRIGGER') OR has_table_privilege(%s, c.oid, 'REFERENCES'))""",
                                   self.role, self.role, self.role), [])
        self.assertEqual(self.rows("""
            SELECT c.relname FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'S'
            AND c.relname <> %s AND NOT (has_sequence_privilege(%s, c.oid, 'USAGE')
                AND has_sequence_privilege(%s, c.oid, 'SELECT') AND has_sequence_privilege(%s, c.oid, 'UPDATE'))""",
                                   f"{ledger_log.LOG}_id_seq", self.role, self.role, self.role), [])
        self.assertEqual(self.rows("""
            SELECT d.defaclobjtype::text, a.privilege_type FROM pg_default_acl d
            JOIN pg_namespace n ON n.oid = d.defaclnamespace, aclexplode(d.defaclacl) a
            WHERE n.nspname = 'public' AND a.grantee = (SELECT oid FROM pg_roles WHERE rolname = %s)
            ORDER BY 1, 2""", self.role), [("S", "SELECT"), ("S", "UPDATE"), ("S", "USAGE"), ("r", "DELETE"),
                                            ("r", "INSERT"), ("r", "SELECT"), ("r", "UPDATE")])

        # What only the history puts on file, before setup_roles has run.
        guarded = self.rows("""
            SELECT t.app_label || '.' || p.codename FROM core_guardedright g
            JOIN auth_permission p ON p.id = g.permission_id JOIN django_content_type t ON t.id = p.content_type_id
            ORDER BY 1""")
        self.assertEqual([right for (right,) in guarded], sorted(SECOND_FACTOR))
        self.assertEqual(self.rows("SELECT id FROM core_documentnumbering"), [(1,)])
        self.assertEqual([(str(day), str(freight), str(insurance), confirmed) for day, freight, insurance, confirmed
                          in self.rows("""SELECT valid_from, freight_percent, insurance_percent, confirmed
                                          FROM purchasing_customsvaluationdefault""")],
                         [("2017-09-26", "20.000", "1.125", False)])
        self.assertEqual([(kind, str(day), str(value), confirmed) for kind, day, value, confirmed in self.rows("""
            SELECT kind, applies_from, value, confirmed_on IS NOT NULL FROM gst_gstfigure ORDER BY kind, applies_from
            """)], GST_FIGURES)
        self.assertEqual([tuple(str(value) if value is not None and not isinstance(value, bool) else value
                                for value in row) for row in self.rows("""
            SELECT kind, valid_from, months, multiple, first_block_months, first_block_percent, confirmed
            FROM purchasing_obligationrule ORDER BY kind""")],
                         [("advance", "2023-04-01", "18", None, None, None, False),
                          ("epcg", "2023-04-01", "72", "6.00", "48", "50.00", False)])
        self.assertEqual([(str(day), months, confirmed) for day, months, confirmed in self.rows(
            "SELECT shipped_from, months, confirmed FROM sales_realisationperiod")], [("2016-01-12", 9, False)])

        # The trigram indexes, by the names the old history built.
        expected = set(TRIGRAM_INDEXES)
        found = {name for (name,) in self.rows(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'public' AND indexname LIKE '%%\\_trgm'")}
        self.assertEqual(sorted(found), sorted(expected))

        # The schema is the models': built from them alone in a schema of its own, every fact the same.
        with self.fresh.cursor() as cursor:
            cursor.execute(f"CREATE SCHEMA {MODELS_ONLY}")
            cursor.execute(f"SET search_path TO {MODELS_ONLY}")
        # Not atomic: a transaction asks for the connection by alias, and this one is not in settings.DATABASES.
        with self.fresh.schema_editor(atomic=False) as editor:
            for model in managed_models():
                if not model._meta.auto_created:
                    editor.create_model(model)
        with self.fresh.cursor() as cursor:
            cursor.execute("SET search_path TO pg_catalog")

        def facts(schema):
            unqualified = re.compile(rf"\b(?:{schema}|public)\.")
            return {kind: {tuple(unqualified.sub("", value) if isinstance(value, str) else value for value in row)
                           for row in self.rows(sql, schema)} for kind, sql in FACTS.items()}

        built, models = facts("public"), facts(MODELS_ONLY)
        tables = {model._meta.db_table for model in managed_models()}
        self.assertEqual(sorted({row[0] for row in built["columns"]} - tables),
                         sorted(["django_migrations", ledger_log.LOG]))
        self.assertEqual(sorted(tables - {row[0] for row in built["columns"]}), [])
        # Django's own tables are built by Django's own migrations, which the squash leaves alone; the project's
        # are compared, fact by fact. The trigram indexes are the one thing of theirs the models do not describe.
        project = {model._meta.db_table for model in managed_models()
                   if model._meta.app_config.name.startswith("apps.")}
        differences = {}
        for kind in FACTS:
            ours, theirs = ({row for row in side[kind] if row[0] in project} for side in (built, models))
            only_built = sorted(row for row in ours - theirs if not (kind == "indexes" and row[1] in expected))
            only_models = sorted(theirs - ours)
            if only_built or only_models:
                differences[kind] = {"only in the database the history built": only_built,
                                     "only in the schema the models built": only_models}
        self.assertEqual(differences, {})
        self.assertEqual(len({row[0] for row in built["columns"]} & project), len(project))
