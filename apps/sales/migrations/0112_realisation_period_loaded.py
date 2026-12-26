import datetime

from django.db import migrations

# The period the full value of goods exported is to be realised and brought home in, from the date of export.
# Unconfirmed until the accountant confirms it: a later period the Reserve Bank allows is a row from its day.
CITATION = ("Foreign Exchange Management (Export of Goods & Services) Regulations, 2015 (FEMA 23(R)/2015-RB), "
            "regulation 9(1): nine months from the date of export, in force from 12 January 2016")
FROM = datetime.date(2016, 1, 12)


def load(apps, schema_editor):
    Period = apps.get_model("sales", "RealisationPeriod")
    Period.objects.get_or_create(shipped_from=FROM, defaults={"months": 9, "citation": CITATION, "confirmed": False})


def unload(apps, schema_editor):
    apps.get_model("sales", "RealisationPeriod").objects.filter(shipped_from=FROM, citation=CITATION).delete()


class Migration(migrations.Migration):
    dependencies = [("sales", "0111_export_papers")]
    operations = [migrations.RunPython(load, unload)]
