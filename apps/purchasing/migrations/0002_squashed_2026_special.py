"""
The squash of 2026 (O879): what makemigrations cannot write from the models, carried from the history it replaced.

- The trigram indexes behind ?search= on PostgreSQL (apps/core/trigram.py), from purchasing 0044_list_indexes;
  SQLite: nothing.
- The customs valuation default of 26 September 2017 (purchasing 0087), unconfirmed: nothing else makes it, and
  CustomsValuationDefault.on() refuses a bill of entry without a row.
- The export obligation rules of the Foreign Trade Policy 2023 (purchasing 0111), advance and EPCG, unconfirmed
  until the accountant or the DGFT consultant confirms each: nothing else makes them, and a licence is issued under
  the rule standing on its day (ObligationRule.on).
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


# How long a licence has to export, and an EPCG licence's multiple of the duty saved and its first block, for licences
# issued from 1 April 2023 (Foreign Trade Policy 2023). A frozen copy of purchasing.licences.RULES: unconfirmed until
# the accountant or the DGFT consultant confirms each; a later rule is a row from its day.
RULES = [
    {"kind": "advance", "valid_from": datetime.date(2023, 4, 1), "months": 18, "multiple": None,
     "first_block_months": None, "first_block_percent": None, "confirmed": False,
     "citation": "Foreign Trade Policy 2023, chapter 4 and its Handbook of Procedures: an Advance Authorisation's "
                 "export obligation fulfilled within 18 months from its date of issue (paragraph to be confirmed)"},
    {"kind": "epcg", "valid_from": datetime.date(2023, 4, 1), "months": 72, "multiple": Decimal("6"),
     "first_block_months": 48, "first_block_percent": Decimal("50"), "confirmed": False,
     "citation": "Foreign Trade Policy 2023, para 5.01(c): six times the duties, taxes and cess saved, within six "
                 "years from the date of issue; block-wise, at least half in years one to four (Handbook of "
                 "Procedures, paragraph to be confirmed)"},
]


def load_rules(apps, schema_editor):
    Rule = apps.get_model("purchasing", "ObligationRule")
    for row in RULES:
        row = dict(row)
        Rule.objects.get_or_create(kind=row.pop("kind"), valid_from=row.pop("valid_from"), defaults=row)


def unload_rules(apps, schema_editor):
    Rule = apps.get_model("purchasing", "ObligationRule")
    for row in RULES:
        Rule.objects.filter(kind=row["kind"], valid_from=row["valid_from"], citation=row["citation"]).delete()


class Migration(migrations.Migration):
    replaces = [
        ("purchasing", "0044_list_indexes"),
        ("purchasing", "0087_customs_valuation_defaults"),
        ("purchasing", "0111_obligation_rules_loaded"),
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
        migrations.RunPython(load_rules, unload_rules),
    ]
