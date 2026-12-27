"""
Django's migrate, refusing first a database that stopped part-way through the history the squash of 2026 replaced
(apps/core/squash_guard.py).

The refusal is asked in handle(), before Django's own migrate reads the history, whatever skip_checks says: the
database check (core.E879) is not run by `--skip-checks` or by `call_command("migrate")`, and pre_migrate comes too
late, after the state of what is applied is rendered, which is where such a database stops otherwise.
"""

from django.core.management.commands.migrate import Command as DjangosMigrate
from django.db import connections

from apps.core.squash_guard import refuse_a_history_stopped_part_way


class Command(DjangosMigrate):
    def handle(self, *args, **options):
        refuse_a_history_stopped_part_way(connections[options["database"]])
        return super().handle(*args, **options)
