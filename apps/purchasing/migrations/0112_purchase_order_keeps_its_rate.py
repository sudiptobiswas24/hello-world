"""
O825: a purchase order keeps the exchange rate it was confirmed at, so the scorecard's value figures stop moving
when a past day's rate is corrected.

Orders confirmed before this release are given the rate as the table stands now, the figure every reader has
been taking for them: the currency's rate on the order's own date (the most recent effective on or before it),
1 for an order in the base currency or with no currency. An order with no rate on its date is left blank; the
scorecard then reads the table, or the first receipt's rate, as it did. Drafts and cancelled orders stay blank.
Undone, the column goes and nothing else changes.
"""

from decimal import Decimal

from django.db import migrations, models


def keep_the_rates(apps, schema_editor):
    orders = apps.get_model("purchasing", "PurchaseOrder")
    currencies = apps.get_model("core", "Currency").objects
    rates = apps.get_model("core", "ExchangeRate").objects
    base = set(currencies.filter(is_base=True).values_list("pk", flat=True))
    for order in orders.objects.filter(status="confirmed", exchange_rate__isnull=True).order_by("pk").only(
            "pk", "currency_id", "order_date"):
        if order.currency_id is None or order.currency_id in base:
            rate = Decimal("1")
        else:
            found = (rates.filter(currency_id=order.currency_id, valid_from__lte=order.order_date)
                     .order_by("-valid_from").first())
            rate = found.rate if found else None
        if rate is not None:
            orders.objects.filter(pk=order.pk).update(exchange_rate=rate)


class Migration(migrations.Migration):

    dependencies = [
        ("purchasing", "0111_obligation_rules_loaded"),
    ]

    operations = [
        migrations.AddField(
            model_name="purchaseorder",
            name="exchange_rate",
            field=models.DecimalField(
                blank=True,
                decimal_places=8,
                editable=False,
                help_text="The rate to the base currency on the order's day, as the rate table stood when it was confirmed (O825): a fact of the order, which its later readers (the scorecard) take, so a rate corrected afterwards does not re-value it. 1 in the base currency; blank on a draft.",
                max_digits=18,
                null=True,
            ),
        ),
        migrations.RunPython(keep_the_rates, migrations.RunPython.noop),
    ]
