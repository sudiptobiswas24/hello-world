"""
A database that stopped part-way through the migrations the squash of 2026 replaced is refused at migrate, before
anything runs (apps/core/squash_guard.py). A database the squash finds whole, a fresh one, and one built from the
fresh migrations and stopped between two of them go on.

The recorder is stood in for: what is under test is the decision over the names recorded, and that migrate asks it
before anything runs. A database at the commit before the squash, and a copy of it one migration short, are proved
by the rehearsal (reports/sq-rehearsal.md, proof c).
"""

from unittest import mock

from django.core.checks import Tags
from django.core.checks.registry import registry
from django.core.management import call_command
from django.core.management.base import CommandError, SystemCheckError
from django.core.management.sql import emit_pre_migrate_signal
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.recorder import MigrationRecorder
from django.test import SimpleTestCase

from .squash_guard import a_history_stopped_part_way, stopped_part_way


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

    def test_the_check_and_the_pre_migrate_receiver_refuse_in_the_same_words(self):
        every = everything()
        with recorded(every[1:]):
            errors = a_history_stopped_part_way(databases=["default"])
            self.assertEqual([error.id for error in errors], ["core.E879"])
            self.assertIn("Check out the last commit before the squash", errors[0].msg)
            with self.assertRaisesMessage(CommandError, errors[0].msg):
                emit_pre_migrate_signal(0, False, "default")
        with recorded(every):
            self.assertEqual(a_history_stopped_part_way(databases=["default"]), [])
            emit_pre_migrate_signal(0, False, "default")
        self.assertIn(a_history_stopped_part_way, registry.get_checks())
        self.assertEqual(a_history_stopped_part_way.tags, (Tags.database,))


class MigrateAsksBeforeItReadsTheHistoryTests(SimpleTestCase):
    # The other database checks migrate runs read the test database; nothing here writes to it.
    databases = {"default"}

    def test_migrate_refuses_before_it_reads_the_history(self):
        # Without the check, a copy of a database one migration short stopped at rendering a state with no sales
        # app in it (reports/sq-rehearsal.md, proof c), before pre_migrate.
        with recorded(everything()[1:]), mock.patch.object(
                MigrationExecutor, "__init__", side_effect=AssertionError("migrate read the history")):
            with self.assertRaisesMessage(SystemCheckError, "Check out the last commit before the squash"):
                call_command("migrate", skip_checks=False, verbosity=0)
