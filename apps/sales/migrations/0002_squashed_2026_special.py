"""
The squash of 2026 (O879): what makemigrations cannot write from the models, carried from the history it replaced.

- The trigram indexes behind ?search= on PostgreSQL (apps/core/trigram.py), from sales 0043_list_indexes; SQLite:
  nothing.
- The realisation period of an export (sales 0112), nine months from 12 January 2016, unconfirmed until the
  accountant confirms it: nothing else makes it, and an export's realisation is due by the period on its day
  (RealisationPeriod.on).
"""

import datetime

from django.db import migrations

from apps.core.trigram import trigram_indexes

# The period the full value of goods exported is to be realised and brought home in, from the date of export.
# Unconfirmed until the accountant confirms it: a later period the Reserve Bank allows is a row from its day.
CITATION = ("Foreign Exchange Management (Export of Goods & Services) Regulations, 2015 (FEMA 23(R)/2015-RB), "
            "regulation 9(1): nine months from the date of export, in force from 12 January 2016")
FROM = datetime.date(2016, 1, 12)


def load_period(apps, schema_editor):
    Period = apps.get_model("sales", "RealisationPeriod")
    Period.objects.get_or_create(shipped_from=FROM, defaults={"months": 9, "citation": CITATION, "confirmed": False})


def unload_period(apps, schema_editor):
    apps.get_model("sales", "RealisationPeriod").objects.filter(shipped_from=FROM, citation=CITATION).delete()


class Migration(migrations.Migration):
    replaces = [
        ("sales", "0043_list_indexes"),
        ("sales", "0112_realisation_period_loaded"),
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
        migrations.RunPython(load_period, unload_period),
    ]
