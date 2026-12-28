from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("sales", "0110_credit_note_names_its_return")]
    operations = [migrations.RunPython(migrations.RunPython.noop, migrations.RunPython.noop)]
