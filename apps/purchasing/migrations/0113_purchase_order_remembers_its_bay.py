"""
O828: a consignment draw keeps the vendor's bay it took its goods from, where putting them back returns them.

Draws made before this release are found by what each did: the order's own number on the issue that took its
goods off a bay of its vendor's consignment stock, at nothing (draw_consignment). Each such order is given that
bay, so a draw made in error last month can be put back as one made today. An order no such issue names stays
blank. Undone, the column goes and nothing else changes.
"""

import django.db.models.deletion
from django.db import migrations, models


def remember_the_bays(apps, schema_editor):
    orders = apps.get_model("purchasing", "PurchaseOrder").objects
    movements = apps.get_model("inventory", "StockMovement").objects
    for order in orders.filter(drawn_from__isnull=True).exclude(number="").order_by("pk").only(
            "pk", "number", "vendor_id"):
        issue = (movements.filter(reference=order.number, movement_type="issue", value=0, quantity__lt=0,
                                  warehouse__consignment_vendor_id=order.vendor_id)
                 .order_by("pk").values_list("warehouse_id", flat=True).first())
        if issue is not None:
            orders.filter(pk=order.pk).update(drawn_from_id=issue)


class Migration(migrations.Migration):

    dependencies = [
        ("inventory", "0064_store_issue_cost_centre_help"),
        ("purchasing", "0112_purchase_order_keeps_its_rate"),
    ]

    operations = [
        migrations.AddField(
            model_name="purchaseorder",
            name="drawn_from",
            field=models.ForeignKey(
                blank=True,
                editable=False,
                help_text="The vendor's consignment bay this order drew its goods from, when it is a consignment draw (draw_consignment): where put_back_on_consignment returns them. Set by the draw alone.",
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="+",
                to="inventory.warehouse",
            ),
        ),
        migrations.RunPython(remember_the_bays, migrations.RunPython.noop),
    ]
