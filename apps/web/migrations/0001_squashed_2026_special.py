"""
The squash of 2026 (O879): the books' own change log on PostgreSQL (apps/core/ledger_log.py), web 0001 to 0003 in
one: the append-only table, its guards, a trigger on every table of the product, and the application's role (when
settings name one: DATABASE_URL beside DATABASE_OWNER_URL) given rows to read and write and nothing more. It calls
the live helpers, as post_migrate does again at the end of every migrate: the tables are found by introspection
and the role is read from settings. Here, not in core, because it reaches every module's tables and core depends
on none of them.

It depends on the last migration of every app as the squash wrote them, and is never moved later: a test that
migrates an app back to one of those leaves it applied. A table a later migration adds gets its trigger from
post_migrate (apps.core.apps), and the health check names a product table without one. Reverse: every product
table's trigger and the functions; the log only while it holds no row; the grants are left (revoking them would
stop the application). SQLite: nothing.
"""

from django.db import migrations


def forwards(apps, schema_editor):
    from django.conf import settings

    from apps.core.ledger_log import create, grant_app

    create(schema_editor.connection)
    grant_app(schema_editor.connection, settings.DATABASE_APP_ROLE, settings.DATABASE_APP_PASSWORD)


def backwards(apps, schema_editor):
    from apps.core.ledger_log import drop, product_tables

    connection = schema_editor.connection
    if connection.vendor != "postgresql":
        return
    drop(connection, product_tables(connection))


class Migration(migrations.Migration):
    replaces = [
        ("web", "0001_books_change_log"),
        ("web", "0002_books_log_two_roles"),
        ("web", "0003_every_table_logged"),
    ]

    dependencies = [
        ("accounting", "0003_squashed_2026_special"),
        ("assets", "0002_squashed_2026_links"),
        ("core", "0002_squashed_2026_special"),
        ("gst", "0003_squashed_2026_special"),
        ("hr", "0001_squashed_2026"),
        ("inventory", "0002_squashed_2026_special"),
        ("manufacturing", "0001_squashed_2026"),
        ("planning", "0002_squashed_2026_links"),
        ("portal", "0001_squashed_2026"),
        ("purchasing", "0002_squashed_2026_special"),
        ("quality", "0001_squashed_2026"),
        ("sales", "0002_squashed_2026_special"),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
