"""
The squash of 2026 (O879): what makemigrations cannot write from the models, carried from the history it replaced.
The trigram indexes behind ?search= on PostgreSQL (apps/core/trigram.py), from inventory 0033_list_indexes; SQLite: nothing.
"""

from django.db import migrations

from apps.core.trigram import trigram_indexes


class Migration(migrations.Migration):
    replaces = [
        ("inventory", "0033_list_indexes"),
    ]

    dependencies = [
        ("inventory", "0001_squashed_2026"),
    ]

    operations = [
        trigram_indexes(
            ("inventory_stockmovement", "reference"),
            ("inventory_lot", "code"),
            ("inventory_lot", "supplier_reference"),
        ),
    ]
