import datetime
from decimal import Decimal

from django.db import migrations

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


def load(apps, schema_editor):
    Rule = apps.get_model("purchasing", "ObligationRule")
    for row in RULES:
        row = dict(row)
        Rule.objects.get_or_create(kind=row.pop("kind"), valid_from=row.pop("valid_from"), defaults=row)


def unload(apps, schema_editor):
    Rule = apps.get_model("purchasing", "ObligationRule")
    for row in RULES:
        Rule.objects.filter(kind=row["kind"], valid_from=row["valid_from"], citation=row["citation"]).delete()


class Migration(migrations.Migration):
    dependencies = [("purchasing", "0110_licences")]
    operations = [migrations.RunPython(load, unload)]
