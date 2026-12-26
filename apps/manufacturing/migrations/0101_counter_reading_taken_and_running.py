"""
O813: a counter reading keeps when the counter showed it and the run on the machine then; the next reading's movement
is a run's only if that run is still on the machine.

A reading already kept whose movement was given to a run is taken to have been read on it: the next reading counts
on that run as before. One kept with no run (a first reading, a reset, an idle machine) knew none, so the first
reading after it counts for no run, once, and says why.
"""

import django.db.models.deletion
from django.db import migrations, models
from django.db.models import F


def run_it_was_read_on(apps, schema_editor):
    CounterReading = apps.get_model("manufacturing", "CounterReading")
    CounterReading.objects.filter(work_order__isnull=False).update(running=F("work_order"))


class Migration(migrations.Migration):

    dependencies = [
        ("manufacturing", "0100_print_design_artwork"),
    ]

    operations = [
        migrations.AddField(
            model_name="counterreading",
            name="running",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                help_text="The run on the machine when the counter showed it: the next reading's movement is that run's only if it is still the run on the machine then (O813).",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="manufacturing.workorder",
            ),
        ),
        migrations.AddField(
            model_name="counterreading",
            name="taken_at",
            field=models.DateTimeField(
                blank=True,
                editable=False,
                help_text="When the counter showed it, as its bridge says: a reading held through an outage arrives later. Blank: when it arrived.",
                null=True,
            ),
        ),
        migrations.RunPython(run_it_was_read_on, migrations.RunPython.noop),
    ]
