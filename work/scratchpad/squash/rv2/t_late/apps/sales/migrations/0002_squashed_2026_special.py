"""
The squash of 2026 (O879): what makemigrations cannot write from the models, carried from the history it replaced.
The trigram indexes behind ?search= on PostgreSQL (apps/core/trigram.py), from sales 0043_list_indexes; SQLite: nothing.
"""

from django.db import migrations

from apps.core.trigram import trigram_indexes


class Migration(migrations.Migration):
    replaces = [
        ("sales", "0110_credit_note_names_its_return"),
        ("sales", "0043_list_indexes"),
    ]

    dependencies = [
        ("sales", "0001_squashed_2026"),
    ]

    operations = [
        trigram_indexes(
            ("sales_invoice", "number"),
            ("sales_invoice", "reference"),
            ("sales_salesorder", "number"),
            ("sales_salesorder", "reference"),
            ("sales_delivery", "number"),
            ("sales_delivery", "reference"),
            ("sales_quotation", "number"),
            ("sales_quotation", "reference"),
        ),
    ]
