from django.db import migrations


def fill(apps, schema_editor):
    Invoice = apps.get_model("sales", "Invoice")
    Invoice.objects.filter(notes="").update(notes="filled")


class Migration(migrations.Migration):
    dependencies = [("sales", "0110_credit_note_names_its_return")]

    operations = [migrations.RunPython(fill, migrations.RunPython.noop)]
