"""
A database that stopped part-way through the migrations the squash of 2026 replaced (O879) is refused at migrate.

Each fresh migration names in `replaces` the old migrations it stands for. Django counts it applied when every one
of those is recorded, and runs it when none is. When only some are, it drops the fresh migration from its plan and
looks for the old files instead, which the squash deleted. A database built before the squash reaches the last
commit before it first, where the old files still are, and migrates there; then the squash runs nothing on it
(RUNBOOK.md, "A database built before the squash").

Asked twice, in the same words. As a database check (Tags.database, apps.core.apps), which `manage.py migrate` runs
first, before it reads the history: on a copy of a database one migration short (the rehearsal's sq_partial),
migrate otherwise stopped at rendering a state with no `sales` app in it, in words that named no cause. And at
pre_migrate, for `call_command("migrate")`, which skips the checks unless asked.
"""

from django.core.management.base import CommandError


def stopped_part_way(connection):
    """
    What makes this database's history one the squash cannot carry on, one sentence each. Empty on a fresh
    database, on one built from the fresh migrations (whole, or stopped between two of them), and on one at the
    last commit before the squash.

    Two shapes. A fresh migration only some of whose replaced migrations are recorded. And a fresh migration that
    reads as applied while one it follows does not: an app's last old migration is the one its `_links` migration
    replaces, so a database one migration short can have every set whole or empty, and pass the first test.
    """
    from django.db.migrations.loader import MigrationLoader
    from django.db.migrations.recorder import MigrationRecorder

    recorder = MigrationRecorder(connection)
    if not recorder.has_table():
        return []
    applied = recorder.applied_migrations()
    loader = MigrationLoader(connection, ignore_no_migrations=True)
    found = []
    for (app, name), migration in sorted(loader.disk_migrations.items()):
        if not migration.replaces:
            continue
        recorded = [tuple(old) for old in migration.replaces if tuple(old) in applied]
        if recorded and len(recorded) < len(migration.replaces):
            missing = next(tuple(old) for old in migration.replaces if tuple(old) not in applied)
            found.append(f"{app}.{name} replaces {len(migration.replaces)}, {len(recorded)} of them recorded, "
                         f"not {missing[0]}.{missing[1]}")
        elif recorded and (app, name) in loader.graph.node_map:
            for parent in sorted(node.key for node in loader.graph.node_map[(app, name)].parents):
                if parent not in loader.applied_migrations:
                    found.append(f"{app}.{name} reads as applied, but {parent[0]}.{parent[1]}, which it follows, "
                                 "does not")
    return found


def refusal(found):
    return (f"This database stopped part-way through the migrations the squash of 2026 replaced ({'; '.join(found)}"
            "). Check out the last commit before the squash (the parent of the commit that added "
            "apps/core/migrations/0001_squashed_2026.py), migrate there, and then migrate here (RUNBOOK.md, "
            "\"A database built before the squash\").")


def a_history_stopped_part_way(app_configs=None, databases=None, **kwargs):
    """The database check (apps.core.apps): `manage.py migrate` runs it before it reads the history."""
    from django.core.checks import Error
    from django.db import connections

    errors = []
    for alias in databases or ():
        found = stopped_part_way(connections[alias])
        if found:
            errors.append(Error(refusal(found), id="core.E879"))
    return errors


def refuse_a_history_stopped_part_way(sender, using="default", **kwargs):
    """pre_migrate (apps.core.apps): before migrate runs anything, for a call that skipped the checks."""
    from django.db import connections

    found = stopped_part_way(connections[using])
    if found:
        raise CommandError(refusal(found))
