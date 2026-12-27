"""
scripts/squash_migrations.py refuses what its classification does not cover, whatever it is called (the squash
review, R1), and the fresh history it wrote names only the project code the classification lets it (R3, R8).

The script reads an old history; this tree has the fresh one. So its readings are asked of migration modules built
here from source: the three a review wrote to get past it (an operation class of its own named AddField that seeds
through the ORM, a subclass of AlterModelOptions that builds a GIN index, a Migration with atomic=False and
run_before), more of the same shape, and a plain migration that must pass. The whole script was run against these
on a copy of the old history (reports/sq-rehearsal.md, Corrections).
"""

import importlib.util
import pathlib
import sys
import tempfile
import textwrap

from django.conf import settings
from django.db import models
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.state import ModelState
from django.test import SimpleTestCase

from .squash_guard import BEFORE_THE_SQUASH


def load_script():
    spec = importlib.util.spec_from_file_location("squash_migrations_under_test",
                                                  pathlib.Path(settings.BASE_DIR) / "scripts" / "squash_migrations.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SCRIPT = load_script()

LOOKALIKE = '''
    from django.db import migrations
    from django.db.migrations.operations.base import Operation


    class AddField(Operation):
        """Named like Django's AddField; seeds a row through the ORM, no SQL text in this file."""

        reversible = True

        def state_forwards(self, app_label, state):
            pass

        def database_forwards(self, app_label, schema_editor, from_state, to_state):
            to_state.apps.get_model("inventory", "Warehouse").objects.get_or_create(code="SEED")

        def database_backwards(self, app_label, schema_editor, from_state, to_state):
            pass

        def deconstruct(self):
            return ("AddField", [], {})


    class Migration(migrations.Migration):
        dependencies = [("inventory", "0064_store_issue_cost_centre_help")]
        operations = [AddField()]
'''

SUBCLASS = '''
    from django.contrib.postgres.indexes import GinIndex
    from django.db import migrations


    class AlterModelOptions(migrations.AlterModelOptions):
        """A subclass keeping its parent's name: the state left alone, and a GIN index made in the database."""

        def state_forwards(self, app_label, state):
            pass

        def database_forwards(self, app_label, schema_editor, from_state, to_state):
            model = to_state.apps.get_model(app_label, self.name)
            schema_editor.add_index(model, GinIndex(fields=["number"], name="fake_gin_bill_number"))


    class Migration(migrations.Migration):
        dependencies = [("purchasing", "0108_freight_taken_back")]
        operations = [AlterModelOptions("bill", {})]
'''

RUN_BEFORE = '''
    from django.db import migrations


    class Migration(migrations.Migration):
        atomic = False
        dependencies = [("manufacturing", "0099_photo_checks")]
        run_before = [("web", "0001_books_change_log")]
        operations = []
'''

INHERITED = '''
    from django.db import migrations


    class NotAtomic(migrations.Migration):
        atomic = False


    class Migration(NotAtomic):
        dependencies = []
        replaces = [("hr", "0001_initial")]
        operations = []

        def apply(self, project_state, schema_editor, collect_sql=False):
            return super().apply(project_state, schema_editor, collect_sql)
'''

CONTRIB = '''
    from django.contrib.postgres.operations import TrigramExtension
    from django.db import migrations


    class Migration(migrations.Migration):
        dependencies = []
        operations = [TrigramExtension()]
'''

PLAIN = '''
    from django.db import migrations, models


    class Migration(migrations.Migration):
        initial = True
        dependencies = [("core", "0001_squashed_2026")]
        operations = [
            migrations.CreateModel(name="Thing", fields=[("id", models.BigAutoField(primary_key=True)),
                                                         ("code", models.CharField(max_length=10))]),
            migrations.AddField("thing", "note", models.TextField(blank=True)),
            migrations.AlterModelOptions("thing", {"ordering": ["code"]}),
            migrations.AddIndex("thing", models.Index(fields=["code"], name="thing_code_idx")),
        ]
'''


class ReadsTheShapeNotTheNameTests(SimpleTestCase):
    def read(self, source, app, name):
        folder = pathlib.Path(tempfile.mkdtemp())
        path = folder / f"{name}.py"
        path.write_text(textwrap.dedent(source))
        spec = importlib.util.spec_from_file_location(f"squash_fake_{app}_{name}", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        self.addCleanup(sys.modules.pop, spec.name, None)
        spec.loader.exec_module(module)
        migration = module.Migration(name, app)
        return ([SCRIPT.special(op) for op in migration.operations],
                SCRIPT.shape_problems(app, name, migration, path))

    def test_an_operation_class_of_its_own_named_addfield_is_special(self):
        kinds, shapes = self.read(LOOKALIKE, "inventory", "0065_fake_lookalike")
        self.assertEqual(len(kinds), 1)
        self.assertIn("not Django's own", kinds[0])
        self.assertIn("inventory/0065_fake_lookalike:class AddField", shapes)

    def test_a_subclass_of_a_standard_operation_keeping_its_name_is_special(self):
        kinds, shapes = self.read(SUBCLASS, "purchasing", "0109_fake_subclass_index")
        self.assertIn("not Django's own", kinds[0])
        self.assertIn("purchasing/0109_fake_subclass_index:class AlterModelOptions", shapes)
        # And one whose module passes for Django's: still not the standard class of that name.
        lookalike = type("AddField", (object,), {"__module__": "django.db.migrations.operations.fields"})
        self.assertEqual(SCRIPT.special(lookalike()), "AddField")

    def test_run_before_and_atomic_false_are_refused(self):
        kinds, shapes = self.read(RUN_BEFORE, "manufacturing", "0100_fake_run_before")
        self.assertEqual(kinds, [])
        self.assertEqual(sorted(shapes), ["manufacturing/0100_fake_run_before:atomic",
                                          "manufacturing/0100_fake_run_before:run_before"])

    def test_what_a_base_class_or_a_method_of_its_own_brings_is_refused(self):
        _kinds, shapes = self.read(INHERITED, "hr", "0056_fake_inherited")
        self.assertEqual(sorted(shapes), sorted(f"hr/0056_fake_inherited:{what}" for what in (
            "class NotAtomic", "Migration base", "Migration.apply", "atomic", "replaces")))

    def test_a_contrib_operation_is_special(self):
        kinds, _shapes = self.read(CONTRIB, "core", "0099_fake_contrib")
        self.assertIn("django.contrib.postgres.operations", kinds[0])

    def test_a_plain_migration_passes(self):
        self.assertEqual(self.read(PLAIN, "core", "0099_fake_plain"), ([None, None, None, None], {}))

    def test_no_migration_the_old_history_had_was_shaped_beyond_a_plain_one(self):
        # The classification holds no shape: the old history to pre-squash-2026 had none (run against it, exit 0).
        self.assertEqual(SCRIPT.classified.SHAPES, {})


class TheFreshHistoryNamesOnlyWhatItMayTests(SimpleTestCase):
    def test_the_fresh_migrations_name_exactly_the_project_code_classified(self):
        named = set()
        for (app, name), migration in MigrationLoader(None, ignore_no_migrations=True).disk_migrations.items():
            if SCRIPT.NAME in name:
                named |= SCRIPT.source_refs(pathlib.Path(sys.modules[migration.__module__].__file__).read_text())
        self.assertEqual(sorted(named), sorted(SCRIPT.classified.FRESH_REFS))

    def test_a_parameter_called_apps_is_not_project_code(self):
        self.assertEqual(SCRIPT.source_refs(textwrap.dedent('''
            import apps.core.sealed
            from apps.core.trigram import trigram_indexes


            def forwards(apps, schema_editor):
                from apps.core.ledger_log import create
                apps.get_model("core", "DocumentNumbering").objects.get_or_create(pk=1)


            field = apps.core.sealed.SealedCharField(max_length=10)
        ''')), {"apps.core.sealed.SealedCharField", "apps.core.trigram.trigram_indexes",
                "apps.core.ledger_log.create"})

    def test_a_plain_project_mixin_is_left_out_of_the_bases(self):
        mixin = type("Mixin", (), {"__module__": "apps.accounting.dated_rates"})
        state = ModelState("accounting", "rate", [], bases=(mixin, models.Model))
        self.assertEqual(SCRIPT.leave_out_mixins(state).bases, (models.Model,))
        other = type("Mixin", (), {"__module__": "somewhere.else"})
        state = ModelState("accounting", "rate", [], bases=(other, "accounting.base"))
        self.assertEqual(SCRIPT.leave_out_mixins(state).bases, (other, "accounting.base"))

    def test_the_tag_the_script_asks_for_is_the_one_the_refusal_and_runbook_name(self):
        self.assertEqual(SCRIPT.classified.SQUASH_TAG, BEFORE_THE_SQUASH)
        self.assertIn(f"git checkout {BEFORE_THE_SQUASH}",
                      (pathlib.Path(settings.BASE_DIR) / "RUNBOOK.md").read_text())
