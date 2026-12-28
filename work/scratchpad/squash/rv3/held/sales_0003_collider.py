from django.db import migrations


def ran(apps, schema_editor):
    print("COLLIDER RAN")


class Migration(migrations.Migration):
    dependencies = [("sales", "0002_squashed_2026_special")]
    operations = [migrations.RunPython(ran, migrations.RunPython.noop)]
