from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("hr", "0055_papers_training_accidents")]

    operations = [migrations.RunSQL("UPDATE hr_employee SET notes = '' WHERE notes IS NULL", migrations.RunSQL.noop)]
