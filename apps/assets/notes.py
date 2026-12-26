"""
The fixed-asset schedule for the notes to the accounts (Schedule III to the Companies Act, 2013, property, plant
and equipment): for each category, the gross block (opening, additions, disposals, adjustments, closing), the
accumulated depreciation the same way (opening, charge for the period, on disposals, adjustments, closing) and
the net block; with what Schedule II asks the notes to disclose beside it (method, useful life against Part C's,
residual value, and the justification for any departure).

Everything is read from the register as it stood (asset_register) and the charges as posted, so it foots to
the ledger as the register does: the opening is the register the day before the period, the closing the
register on its last day. A part split off a machine is an asset of its own in the same category, so the
schedule needs no word for it. Adjustments are what is neither bought nor sold: a capitalisation undone in the
period (gross), and what the old system had depreciated, for an asset brought in at go-live within the period
(accumulated).
"""

import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError

from apps.core.models import to_date

from .models import AssetStatus, DepreciationEntry, FixedAsset, asset_register

FIGURES = ("gross_opening", "additions", "disposals", "gross_adjustments", "gross_closing",
           "depreciation_opening", "depreciation_for_period", "depreciation_on_disposals",
           "depreciation_adjustments", "depreciation_closing", "net_opening", "net_closing")
ZERO = Decimal("0")


def fixed_asset_schedule(start, end):
    """
    {"start", "end", "rows": [one per category with any figure], "totals"}: the schedule for the period from
    `start` to `end`, both counted. Each row foots: opening + additions - disposals + adjustments = closing,
    for the gross block and the accumulated depreciation alike.
    """
    start, end = to_date(start), to_date(end)
    if start is None or end is None or end < start:
        raise ValidationError("The schedule is for a period: a start, and an end on or after it.")
    before = start - datetime.timedelta(days=1)
    opening = {row["asset"].pk: row for row in asset_register(before)}
    closing = {row["asset"].pk: row for row in asset_register(end)}
    disposed = {asset.pk: asset for asset in FixedAsset.objects.select_related("category").filter(
        status=AssetStatus.DISPOSED, disposed_on__gte=start, disposed_on__lte=end)}
    concerned = set(opening) | set(closing) | set(disposed)
    assets = {asset.pk: asset for asset in FixedAsset.objects.select_related("category").filter(pk__in=concerned)}

    rows = {}

    def row_for(category):
        if category.pk not in rows:
            rows[category.pk] = {"category": category.code, "name": category.name, **{name: ZERO for name in FIGURES},
                                 **disclosure(category, start, end)}
        return rows[category.pk]

    for pk in sorted(concerned):
        asset = assets[pk]
        row = row_for(asset.category)
        was, now, gone = opening.get(pk), closing.get(pk), disposed.get(pk)
        if was is not None:
            row["gross_opening"] += was["cost"]
            row["depreciation_opening"] += was["accumulated"]
        else:
            row["additions"] += asset.cost
        if now is not None:
            row["gross_closing"] += now["cost"]
            row["depreciation_closing"] += now["accumulated"]
        if gone is not None:
            row["disposals"] += asset.cost
            row["depreciation_on_disposals"] += asset.accumulated(gone.disposed_on)
        elif now is None:
            # On the books at the start, neither on them at the end nor sold: its capitalisation was undone.
            row["gross_adjustments"] -= asset.cost
        # What the old system had taken, brought in within the period: on the books, not charged in it.
        taken = to_date(asset.depreciated_before)
        if asset.opening_depreciation and taken and start <= taken <= end and (now is not None or gone is not None):
            row["depreciation_adjustments"] += asset.opening_depreciation
    for entry in DepreciationEntry.objects.select_related("asset__category").filter(
            reversal__isnull=True, period_end__gte=start, period_end__lte=end, asset__in=concerned):
        row_for(entry.asset.category)["depreciation_for_period"] += entry.amount

    result = []
    for row in sorted(rows.values(), key=lambda row: row["category"]):
        row["net_opening"] = row["gross_opening"] - row["depreciation_opening"]
        row["net_closing"] = row["gross_closing"] - row["depreciation_closing"]
        result.append(row)
    totals = {name: sum((row[name] for row in result), ZERO) for name in FIGURES}
    return {"start": start, "end": end, "rows": result, "totals": totals}


def disclosure(category, start, end):
    """What Schedule II asks the notes to say of a category, as it stood at the end of the period."""
    from .schedule_ii import statutory_class

    life_class = statutory_class(category)
    in_force = category.lives.filter(applies_from__lte=end).order_by("-applies_from").first()
    part_c_years = life_class.life_on(end) if life_class else None
    changes = [
        f"{row.life_months} months from {row.applies_from:%d %b %Y}" + (f": {row.justification}" if row.justification
                                                                        else "")
        for row in category.lives.filter(applies_from__gte=start, applies_from__lte=end).order_by("applies_from")
    ]
    return {
        "method": category.get_method_display(),
        "life_months": in_force.life_months if in_force else category.default_life_months,
        "part_c": str(life_class) if life_class else "",
        "part_c_life_years": part_c_years,
        "life_justification": in_force.justification if in_force else "",
        "life_changes": changes,
        "residual_percent": category.residual_percent if category.is_schedule_ii() else None,
        "residual_justification": category.residual_justification,
    }

