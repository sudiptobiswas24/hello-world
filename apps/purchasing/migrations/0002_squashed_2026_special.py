"""
The squash of 2026 (O879): what makemigrations cannot write from the models, carried from the history it replaced.

- The trigram indexes behind ?search= on PostgreSQL (apps/core/trigram.py), from purchasing 0044_list_indexes;
  SQLite: nothing.
- The customs valuation default of 26 September 2017 (purchasing 0087), unconfirmed: nothing else makes it, and
  CustomsValuationDefault.on() refuses a bill of entry without a row.
"""

import datetime
from decimal import Decimal

from django.db import migrations

from apps.core.trigram import trigram_indexes

CITATION = ("Customs Valuation (Determination of Value of Imported Goods) Rules, 2007, rule 10(2), "
            "provisos (i) and (ii), as amended by Notification 91/2017-Customs (N.T.) from 26 September 2017")


def load(apps, schema_editor):
    Default = apps.get_model("purchasing", "CustomsValuationDefault")
    Default.objects.get_or_create(valid_from=datetime.date(2017, 9, 26), defaults={
        "freight_percent": Decimal("20"), "insurance_percent": Decimal("1.125"), "citation": CITATION,
        "confirmed": False})


def unload(apps, schema_editor):
    apps.get_model("purchasing", "CustomsValuationDefault").objects.filter(
        valid_from=datetime.date(2017, 9, 26), citation=CITATION).delete()


class Migration(migrations.Migration):
    replaces = [
        ("purchasing", "0044_list_indexes"),
        ("purchasing", "0087_customs_valuation_defaults"),
    ]

    dependencies = [
        ("purchasing", "0001_squashed_2026"),
    ]

    operations = [
        trigram_indexes(
            ("purchasing_purchaseorder", "number"),
            ("purchasing_purchaseorder", "reference"),
            ("purchasing_bill", "number"),
            ("purchasing_bill", "reference"),
            ("purchasing_goodsreceipt", "number"),
            ("purchasing_goodsreceipt", "reference"),
        ),
        migrations.RunPython(load, unload),
    ]
