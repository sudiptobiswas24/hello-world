from django.db import migrations


def seed(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [("sales", "0110_credit_note_names_its_return")]
    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
