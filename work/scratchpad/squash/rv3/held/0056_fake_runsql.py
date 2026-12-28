from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("hr", "0055_papers_training_accidents")]
    operations = [migrations.RunSQL("SELECT 1", migrations.RunSQL.noop)]
