"""
A movement that undoes another names it (O761): a return to stores gives back its issue. The returns to stores
already posted say so too, so consumption reads one pointer for every return: each posted return line's movement
gives back its issue line's movement.
"""

import django.db.models.deletion
from django.db import migrations, models


def returns_to_stores_give_back_their_issues(apps, schema_editor):
    StockMovement = apps.get_model("inventory", "StockMovement")
    StoreReturnLine = apps.get_model("inventory", "StoreReturnLine")
    for movement_id, issued_id in (StoreReturnLine.objects
                                   .filter(movement__isnull=False, issue_line__movement__isnull=False)
                                   .order_by("id").values_list("movement_id", "issue_line__movement_id")):
        StockMovement.objects.filter(pk=movement_id, gives_back__isnull=True).update(gives_back_id=issued_id)


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0062_store_issue_approved_above_the_limit"),
    ]

    operations = [
        migrations.AddField(
            model_name="stockmovement",
            name="gives_back",
            field=models.ForeignKey(
                blank=True, editable=False,
                help_text="On a movement that undoes another, the one it undoes, said by its writer as the goods "
                          "move: a return to stores gives back its issue, a return to the vendor its receipt. What "
                          "was used is an issue less what gave it back, and a give-back is never use (O761).",
                null=True, on_delete=django.db.models.deletion.PROTECT, related_name="given_back_by",
                to="inventory.stockmovement"),
        ),
        migrations.RunPython(returns_to_stores_give_back_their_issues, migrations.RunPython.noop),
    ]
