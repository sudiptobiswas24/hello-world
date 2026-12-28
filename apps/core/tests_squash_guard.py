"""
A database that stopped part-way through the migrations the squash of 2026 replaced is refused at migrate, before
anything runs (apps/core/squash_guard.py). A database the squash finds whole, a fresh one, and one built from the
fresh migrations and stopped between two of them go on.

The recorder is stood in for: what is under test is the decision over the names recorded, and that migrate asks it
before anything runs. A database at the commit before the squash, and a copy of it one migration short, are proved
by the rehearsal (reports/sq-rehearsal.md, proof c).

And the fresh history leaves no later migration a replaced name: a fresh database records every one, so one taken
again would read as applied, and the graph breaks on it (CircularDependencyError) wherever it is loaded.
"""

from unittest import mock

from django.core.checks import Tags
from django.core.checks.registry import registry
from django.core.management import call_command
from django.core.management.base import CommandError, SystemCheckError
from django.core.management.commands.migrate import Command as DjangosMigrate
from django.db import connection
from django.db.migrations.autodetector import MigrationAutodetector
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.recorder import MigrationRecorder
from django.test import SimpleTestCase, TransactionTestCase

from .squash_guard import BEFORE_THE_SQUASH, a_history_stopped_part_way, stopped_part_way


def disk():
    return MigrationLoader(None, ignore_no_migrations=True).disk_migrations


def replaced():
    """Every old name a fresh migration replaces, by the fresh migration that replaces it."""
    return {key: [tuple(name) for name in migration.replaces]
            for key, migration in disk().items() if migration.replaces}


def everything():
    """What a database at the last commit before the squash has recorded: every replaced name, and every migration
    on disk that replaces nothing (Django's own)."""
    return ([name for names in replaced().values() for name in names]
            + [key for key, migration in disk().items() if not migration.replaces])


def recorded(names):
    return mock.patch.multiple(MigrationRecorder, has_table=mock.Mock(return_value=True),
                               applied_migrations=mock.Mock(return_value={tuple(name): None for name in names}))


class AHistoryStoppedPartWayIsRefusedTests(SimpleTestCase):
    def test_a_fresh_database_and_one_the_squash_finds_whole_go_on(self):
        self.assertTrue(replaced())
        with recorded([]):
            self.assertEqual(stopped_part_way(connection), [])
        with recorded(everything()):
            self.assertEqual(stopped_part_way(connection), [])
        with mock.patch.object(MigrationRecorder, "has_table", return_value=False):
            self.assertEqual(stopped_part_way(connection), [])

    def test_a_fresh_build_stopped_between_two_migrations_goes_on(self):
        # Each fresh migration records its replaced names with its own work, so a build stopped between two holds
        # whole sets, each with what it follows: what Django applied first.
        plan = MigrationLoader(None, ignore_no_migrations=True)
        first = plan.graph.forwards_plan(("core", "0001_squashed_2026"))
        names = [name for key in first for name in (replaced().get(key) or [key])]
        with recorded(names):
            self.assertEqual(stopped_part_way(connection), [])

    def test_one_name_short_of_a_fresh_migration_is_named(self):
        (key, names), *_ = sorted((key, names) for key, names in replaced().items() if len(names) > 1)
        with recorded(names[:-1]):
            self.assertEqual(stopped_part_way(connection), [
                f"{key[0]}.{key[1]} replaces {len(names)}, {len(names) - 1} of them recorded, "
                f"not {names[-1][0]}.{names[-1][1]}"])

    def test_a_database_one_migration_short_with_every_set_whole_or_empty_is_named(self):
        # An app's last old migration is the one its _links migration replaces: short of it, every set is whole or
        # empty, and what follows the empty one reads as applied.
        graph = MigrationLoader(None, ignore_no_migrations=True).graph
        fresh = replaced()
        (parent, child), *_ = sorted((node.key, child.key) for node in (graph.node_map[k] for k in fresh)
                                     for child in node.children if child.key in fresh)
        with recorded([name for name in everything() if name not in fresh[parent]]):
            found = stopped_part_way(connection)
        self.assertIn(f"{child[0]}.{child[1]} reads as applied, but {parent[0]}.{parent[1]}, which it follows, "
                      "does not", found)
        self.assertFalse([line for line in found if "of them recorded" in line])

    def test_the_check_names_the_tag_to_migrate_at_first(self):
        every = everything()
        with recorded(every[1:]):
            errors = a_history_stopped_part_way(databases=["default"])
            self.assertEqual([error.id for error in errors], ["core.E879"])
            self.assertIn(f"Check out the tag {BEFORE_THE_SQUASH}", errors[0].msg)
        with recorded(every):
            self.assertEqual(a_history_stopped_part_way(databases=["default"]), [])
        self.assertIn(a_history_stopped_part_way, registry.get_checks())
        self.assertEqual(a_history_stopped_part_way.tags, (Tags.database,))


def one_short_in(app):
    """What a database at the commit before the squash would record, but the last migration of `app`'s first fresh
    migration: sales 0110 or hr 0055, which other apps' fresh migrations point at."""
    first = sorted(key for key in replaced() if key[0] == app)[0]
    return [name for name in everything() if name != replaced()[first][-1]], replaced()[first][-1]


class MigrateAsksBeforeItReadsTheHistoryTests(SimpleTestCase):
    # The other database checks migrate runs read the test database; nothing here writes to it.
    databases = {"default"}

    def test_migrate_refuses_before_it_reads_the_history(self):
        with recorded(everything()[1:]), mock.patch.object(
                MigrationExecutor, "__init__", side_effect=AssertionError("migrate read the history")):
            with self.assertRaisesMessage(SystemCheckError, f"Check out the tag {BEFORE_THE_SQUASH}"):
                call_command("migrate", skip_checks=False, verbosity=0)

    def test_a_migrate_that_skips_the_checks_is_refused_by_the_command_itself(self):
        # call_command skips the checks unless asked, and so does --skip-checks. One short in sales or hr, Django's
        # own migrate stops while rendering the state of what is applied, before pre_migrate is sent, with words
        # that name no cause (the squash review, R4): the project's migrate asks before that.
        for app in ("sales", "hr"):
            names, missing = one_short_in(app)
            with self.subTest(app=app), recorded(names):
                with mock.patch.object(MigrationExecutor, "migrate", side_effect=AssertionError("it migrated")):
                    with self.assertRaisesMessage(ValueError, "was declared with a lazy reference"):
                        call_command(DjangosMigrate(), verbosity=0)
                with mock.patch.object(MigrationExecutor, "__init__",
                                       side_effect=AssertionError("migrate read the history")):
                    with self.assertRaises(CommandError) as refused:
                        call_command("migrate", verbosity=0)
                    self.assertIn(f"not {missing[0]}.{missing[1]}", str(refused.exception))
                    self.assertIn(f"Check out the tag {BEFORE_THE_SQUASH}", str(refused.exception))


class NoLaterMigrationTakesAReplacedNameTests(SimpleTestCase):
    def test_no_migration_on_disk_is_named_as_one_replaced(self):
        # Read from disk without building the graph: a clash breaks the graph before anything else could say why.
        loader = MigrationLoader(None, ignore_no_migrations=True, load=False)
        loader.load_disk()
        taken = {tuple(name): key for key, migration in loader.disk_migrations.items()
                 for name in migration.replaces or ()}
        self.assertTrue(taken)
        self.assertEqual(sorted(f"{key[0]}.{key[1]} takes a name {taken[key][0]}.{taken[key][1]} replaces"
                                for key in loader.disk_migrations if key in taken), [])

    def test_makemigrations_numbers_the_next_one_past_every_replaced_name(self):
        # Django reads a name with "_squashed_NNNN" as squashed up to NNNN, so after 0001_squashed_2026 the next
        # migration is 2027_...: past every old number, whatever it is called. A rename of the fresh migrations
        # that lost that would let makemigrations write an old name again (sales 0003_invoice_..., hr 0002_...).
        loader = MigrationLoader(None, ignore_no_migrations=True)
        for app in sorted({key[0] for key in replaced()}):
            (leaf,) = loader.graph.leaf_nodes(app)
            upto = max(MigrationAutodetector.parse_number(name) for key, names in replaced().items()
                       if key[0] == app for _app, name in names)
            with self.subTest(app=app):
                self.assertGreater(MigrationAutodetector.parse_number(leaf[1]), upto)


class ThroughTheSquashCase(TransactionTestCase):
    """
    A step the squash of 2026 carried into an app's special migration (a seed and its reverse), run through the
    migration that holds it now, back and forth. A test that ran a carried step goes with the step: it is pointed at
    the migration that carries it, not deleted with the old one (squash review SQ1). EveryCarriedStepIsRunTests names
    the test of each.
    """

    def through(self, before, read, emptied=None):
        """
        `read(apps)`: what the carried step put on file, read through the historical models `apps`. Migrated back to
        `before` (the app's migration before its special one), forward to the end, back again, and forward again
        over what the reverse left: the four readings. `emptied(apps)`, given, runs at the first stop back, for a
        step whose reverse leaves its row (core's numbering row), so that forward has to make it. Left at the end
        whatever happens, so a failure part-way is the only thing reported.
        """
        def ends():
            return MigrationExecutor(connection).loader.graph.leaf_nodes()

        def at(targets, then=None):
            MigrationExecutor(connection).migrate(targets)
            apps = MigrationExecutor(connection).loader.project_state(targets).apps
            if then is not None:
                then(apps)
            return read(apps)

        self.addCleanup(lambda: MigrationExecutor(connection).migrate(ends()))
        return at([before], emptied), at(ends()), at([before]), at(ends())


# Each special migration whose operations run code of its own (a seed, a log), and the test that migrates through it.
# The trigram indexes are apps.core.trigram's, and the fresh build compares them on PostgreSQL (tests_fresh_build).
CARRIED_STEP_TESTS = {
    ("core", "0002_squashed_2026_special"):
        "apps.core.tests_second_factor.TheGuardedRightsAreOnFileFromTheFirstMigrateTests",
    ("gst", "0003_squashed_2026_special"): "apps.gst.tests_figures_migration.FiguresCarriedAsDatedRowsTests",
    ("purchasing", "0002_squashed_2026_special"): "apps.purchasing.tests_licences.SeedsCarriedMigrationTests",
    ("sales", "0002_squashed_2026_special"): "apps.sales.tests_exports.RealisationPeriodLoadedMigrationTests",
    ("web", "0001_squashed_2026_special"): "apps.web.tests_books_change_log.TheBooksLogMigrationTests",
}


class EveryCarriedStepIsRunTests(SimpleTestCase):
    def test_each_special_migrations_own_code_has_a_migration_test(self):
        # The squash deleted the load-and-unload tests of gst 0019, purchasing 0111 and sales 0112 with their old
        # migrations while their steps stayed in the history, and core 0042's row with them: nothing ran the reverses
        # (squash review SQ1). A carry a later squash writes needs its test named here.
        from django.db.migrations.operations.special import RunPython
        from django.utils.module_loading import import_string

        loader = MigrationLoader(None, ignore_no_migrations=True)
        carried = {key for key, migration in loader.disk_migrations.items() if migration.replaces and any(
            isinstance(operation, RunPython) and operation.code.__module__ == type(migration).__module__
            for operation in migration.operations)}
        self.assertEqual(sorted(carried), sorted(CARRIED_STEP_TESTS))
        for key, path in CARRIED_STEP_TESTS.items():
            with self.subTest(migration=key):
                test = import_string(path)
                self.assertTrue(issubclass(test, TransactionTestCase), path)
                self.assertIn("migration", getattr(test, "tags", set()), path)
