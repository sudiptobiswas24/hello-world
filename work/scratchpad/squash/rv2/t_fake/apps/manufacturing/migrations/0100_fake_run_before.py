from django.db import migrations


class Migration(migrations.Migration):
    atomic = False
    dependencies = [("manufacturing", "0099_photo_checks")]
    run_before = [("web", "0001_books_change_log")]
    operations = []
