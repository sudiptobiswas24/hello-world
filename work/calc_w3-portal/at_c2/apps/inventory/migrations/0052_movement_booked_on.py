"""
Each stock movement keeps the day its document's entry is dated (O700): the day an as-at report counts it on.

A movement written before this counted on the plant's day of its moment (occurred_at__date, read in the active
time zone), so that is the day it is given: every report as at any day reads what it read before. Added empty,
filled in one statement by the same truncation the reports used, then required, so no existing row is ever
counted on a day it did not count on yesterday.
"""

from django.db import migrations, models
from django.db.models.functions import TruncDate


def count_each_on_the_day_it_counted_on(apps, schema_editor):
    Movement = apps.get_model("inventory", "StockMovement")
    Movement.objects.filter(booked_on__isnull=True).update(booked_on=TruncDate("occurred_at"))


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0051_gate_pass_challan_particulars"),
    ]

    operations = [
        migrations.AddField(
            model_name="stockmovement",
            name="booked_on",
            field=models.DateField(null=True, editable=False),
        ),
        migrations.RunPython(count_each_on_the_day_it_counted_on, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="stockmovement",
            name="booked_on",
            field=models.DateField(
                editable=False,
                help_text="The day its document's entry is dated: the day an as-at report counts it on, the "
                          "ledger's day for the same money (O700). occurred_at stays the moment it moved, the "
                          "order every replay priced by. Never after that moment's day, nor a day still to "
                          "come (O701).",
            ),
        ),
    ]
