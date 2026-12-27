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

from apps.accounting.models import round_money

from .models import AssetStatus, DepreciationEntry, DepreciationMethod, FixedAsset, asset_register
from .schedule_ii import RESIDUAL_LIMIT_PERCENT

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
    by_category = {}
    for pk in sorted(concerned):
        by_category.setdefault(assets[pk].category_id, []).append(assets[pk])

    rows = {}

    def row_for(category):
        if category.pk not in rows:
            rows[category.pk] = {"category": category.code, "name": category.name, **{name: ZERO for name in FIGURES},
                                 **disclosure(category, start, end, by_category.get(category.pk, ()))}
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


def justification_of(asset):
    """Why its residual is above 5% of cost: kept as it went into service; a draft's is its category's, which it
    would go into service on."""
    if asset.status != AssetStatus.DRAFT:
        return asset.residual_justification
    over = (asset.salvage_value or ZERO) > round_money(asset.cost * RESIDUAL_LIMIT_PERCENT / 100)
    return asset.category.residual_justification if over else ""


def disclosure(category, start, end, assets):
    """
    What Schedule II asks the notes to say of a category for the period. The lives are the category's dated rows.
    The method, Part C class, residual and its justification are what the period's `assets` were charged under:
    each its own, kept as it went into service (a draft its category's). Read off the category as it stands, a
    category set for assets to come rewrote the policy printed for years already charged (the w3-acct review,
    finding 8). Where the assets differ, each is said: the methods and classes in turn, the highest residual, and
    every justification kept. A category has a row only for the assets of its period, so nothing is read off it
    for want of them (`manage.py audit_invariants`, kept_settings_read_live).
    """
    from .schedule_ii import SCHEDULE_II_METHODS, life_class_of

    assets = list(assets)
    methods = list(dict.fromkeys(asset.stands_on("method") for asset in assets))
    classes = list(dict.fromkeys(kept for kept in map(life_class_of, assets) if kept is not None))
    life_class = classes[0] if len(classes) == 1 else None
    by_schedule_ii = [asset for asset in assets if asset.stands_on("method") in SCHEDULE_II_METHODS and asset.cost]
    residuals = [round_money((asset.salvage_value or ZERO) * 100 / asset.cost) for asset in by_schedule_ii]
    justifications = list(dict.fromkeys(kept for kept in map(justification_of, by_schedule_ii) if kept.strip()))
    in_force = category.lives.filter(applies_from__lte=end).order_by("-applies_from").first()
    part_c_years = life_class.life_on(end) if life_class else None
    changes = [
        f"{row.life_months} months from {row.applies_from:%d %b %Y}" + (f": {row.justification}" if row.justification
                                                                        else "")
        for row in category.lives.filter(applies_from__gte=start, applies_from__lte=end).order_by("applies_from")
    ]
    return {
        "method": "; ".join(str(DepreciationMethod(method).label) for method in methods if method),
        "life_months": in_force.life_months if in_force else category.default_life_months,
        "part_c": "; ".join(str(kept) for kept in classes),
        "part_c_life_years": part_c_years,
        "life_justification": in_force.justification if in_force else "",
        "life_changes": changes,
        "residual_percent": max(residuals) if residuals else None,
        "residual_justification": " ".join(justifications),
    }

