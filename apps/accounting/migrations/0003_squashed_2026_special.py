"""
The squash of 2026 (O879): what makemigrations cannot write from the models, carried from the history it replaced.
The trigram indexes behind ?search= on PostgreSQL (apps/core/trigram.py), from accounting 0016_list_indexes; SQLite: nothing.
"""

from django.db import migrations

from apps.core.trigram import trigram_indexes


class Migration(migrations.Migration):
    replaces = [
        ("accounting", "0016_list_indexes"),
    ]

    dependencies = [
        ("accounting", "0002_squashed_2026_links"),
    ]

    operations = [
        trigram_indexes(
            ("accounting_payment", "number"),
            ("accounting_payment", "reference"),
            ("accounting_payment", "memo"),
            ("accounting_journalentry", "reference"),
            ("accounting_journalentry", "memo"),
        ),
    ]
