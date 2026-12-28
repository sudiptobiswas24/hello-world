from django.db import migrations, models


def seed(apps, schema_editor):
    apps.get_model("sales", "AfterTheSquash").objects.create(note="seeded")


class Migration(migrations.Migration):
    dependencies = [("sales", "0002_squashed_2026_special")]
    operations = [
        migrations.CreateModel(
            name="AfterTheSquash",
            fields=[("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                    ("note", models.CharField(max_length=20))],
        ),
        migrations.RunPython(seed, migrations.RunPython.noop),
    ]
