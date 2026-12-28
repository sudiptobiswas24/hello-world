"""Fix E: the notes print the policy the period's assets were charged under, and each asset keeps its justification."""
import pathlib

import sys
root = pathlib.Path(sys.argv[1])
DRY = len(sys.argv) > 2


def edit(path, pairs):
    s = path.read_text()
    for old, new in pairs:
        assert s.count(old) == 1, (path, old[:80])
        s = s.replace(old, new)
    if not DRY:
        path.write_text(s)


edit(root / "models.py", [
    ('''    life_class = models.ForeignKey(
        "assets.UsefulLifeClass", null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="Its Schedule II Part C class: its category's when it went into service. Whether it earns extra "
                  "shift depreciation is read from this, not from what the category says by then.")
    parent = models.ForeignKey(''',
     '''    life_class = models.ForeignKey(
        "assets.UsefulLifeClass", null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="Its Schedule II Part C class: its category's when it went into service. Whether it earns extra "
                  "shift depreciation is read from this, not from what the category says by then.")
    residual_justification = models.TextField(
        blank=True, editable=False,
        help_text="Why its residual is above 5% of cost: its category's justification when it went into service, "
                  "which the notes print for the years it is charged. Empty for a residual within 5%.")
    parent = models.ForeignKey('''),
    ('''    # The category's own Part C class, read for the category's own rows: the life a category dates and what the
    # notes print beside it are the category's as it stands. An asset's class is its own (life_class_of).''',
     '''    # The category's own Part C class, read for the category's own rows: the life a category dates is measured
    # against the category's class as it stands. An asset's class is its own (life_class_of), and the notes print
    # the classes its assets kept (notes.disclosure).'''),
    ('''        if residual > limit and not category.residual_justification.strip():
            raise ValidationError({"salvage_value": [
                f"A residual of {residual} is above 5% of its cost ({limit}): Schedule II allows that only with a "
                f"justification the notes disclose, set on {category}."]})''',
     '''        if residual > limit and not category.residual_justification.strip():
            raise ValidationError({"salvage_value": [
                f"A residual of {residual} is above 5% of its cost ({limit}): Schedule II allows that only with a "
                f"justification the notes disclose, set on {category}."]})
        # Kept as it goes into service, as its method and class are: the notes print the justification its residual
        # was allowed on, for every year it is charged, whatever the category says for assets to come.
        self.residual_justification = category.residual_justification if residual > limit else ""'''),
    ('''        self.save(update_fields=["number", "in_service_date", "status", "capitalisation_entry",
                                 "depreciated_before", "opening_depreciation", "life_months", "updated_at"])''',
     '''        self.save(update_fields=["number", "in_service_date", "status", "capitalisation_entry",
                                 "depreciated_before", "opening_depreciation", "life_months",
                                 "residual_justification", "updated_at"])'''),
])

edit(root / "serializers.py", [
    ('''                  "life_class", "life_class_name", "split_off"]''',
     '''                  "life_class", "life_class_name", "split_off", "residual_justification"]'''),
    ('''                            "buyer", "proceeds_account", "retired_by", "life_class"]''',
     '''                            "buyer", "proceeds_account", "retired_by", "life_class", "residual_justification"]'''),
])

edit(root / "notes.py", [
    ('''from .models import AssetStatus, DepreciationEntry, FixedAsset, asset_register''',
     '''from apps.accounting.models import round_money

from .models import AssetStatus, DepreciationEntry, DepreciationMethod, FixedAsset, asset_register
from .schedule_ii import RESIDUAL_LIMIT_PERCENT'''),
    ('''    assets = {asset.pk: asset for asset in FixedAsset.objects.select_related("category").filter(pk__in=concerned)}

    rows = {}

    def row_for(category):
        if category.pk not in rows:
            rows[category.pk] = {"category": category.code, "name": category.name, **{name: ZERO for name in FIGURES},
                                 **disclosure(category, start, end)}
        return rows[category.pk]''',
     '''    assets = {asset.pk: asset for asset in FixedAsset.objects.select_related("category").filter(pk__in=concerned)}
    by_category = {}
    for pk in sorted(concerned):
        by_category.setdefault(assets[pk].category_id, []).append(assets[pk])

    rows = {}

    def row_for(category):
        if category.pk not in rows:
            rows[category.pk] = {"category": category.code, "name": category.name, **{name: ZERO for name in FIGURES},
                                 **disclosure(category, start, end, by_category.get(category.pk, ()))}
        return rows[category.pk]'''),
    ('''def disclosure(category, start, end):
    """What Schedule II asks the notes to say of a category, as it stood at the end of the period."""
    from .schedule_ii import statutory_class

    life_class = statutory_class(category)
    in_force = category.lives.filter(applies_from__lte=end).order_by("-applies_from").first()
    part_c_years = life_class.life_on(end) if life_class else None''',
     '''def justification_of(asset):
    """Why its residual is above 5% of cost: kept as it went into service; a draft's is its category's, which it
    would go into service on."""
    if asset.status != AssetStatus.DRAFT:
        return asset.residual_justification
    over = (asset.salvage_value or ZERO) > round_money(asset.cost * RESIDUAL_LIMIT_PERCENT / 100)
    return asset.category.residual_justification if over else ""


def disclosure(category, start, end, assets=()):
    """
    What Schedule II asks the notes to say of a category for the period. The lives are the category's dated rows.
    The method, Part C class, residual and its justification are what the period's `assets` were charged under:
    each its own, kept as it went into service (a draft its category's). Read off the category as it stands, a
    category set for assets to come rewrote the policy printed for years already charged (the w3-acct review,
    finding 8). Where the assets differ, each is said: the methods and classes in turn, the highest residual, and
    every justification kept.
    """
    from .schedule_ii import SCHEDULE_II_METHODS, life_class_of, statutory_class

    assets = list(assets)
    if assets:
        methods = list(dict.fromkeys(asset.stands_on("method") for asset in assets))
        classes = list(dict.fromkeys(kept for kept in map(life_class_of, assets) if kept is not None))
    else:
        methods = [category.method]
        classes = [statutory_class(category)] if statutory_class(category) else []
    life_class = classes[0] if len(classes) == 1 else None
    by_schedule_ii = [asset for asset in assets if asset.stands_on("method") in SCHEDULE_II_METHODS and asset.cost]
    residuals = [round_money((asset.salvage_value or ZERO) * 100 / asset.cost) for asset in by_schedule_ii]
    justifications = list(dict.fromkeys(kept for kept in map(justification_of, by_schedule_ii) if kept.strip()))
    in_force = category.lives.filter(applies_from__lte=end).order_by("-applies_from").first()
    part_c_years = life_class.life_on(end) if life_class else None'''),
    ('''    return {
        "method": category.get_method_display(),
        "life_months": in_force.life_months if in_force else category.default_life_months,
        "part_c": str(life_class) if life_class else "",
        "part_c_life_years": part_c_years,
        "life_justification": in_force.justification if in_force else "",
        "life_changes": changes,
        "residual_percent": category.residual_percent if category.is_schedule_ii() else None,
        "residual_justification": category.residual_justification,
    }''',
     '''    return {
        "method": "; ".join(str(DepreciationMethod(method).label) for method in methods if method),
        "life_months": in_force.life_months if in_force else category.default_life_months,
        "part_c": "; ".join(str(kept) for kept in classes),
        "part_c_life_years": part_c_years,
        "life_justification": in_force.justification if in_force else "",
        "life_changes": changes,
        "residual_percent": max(residuals) if residuals else None,
        "residual_justification": " ".join(justifications),
    }'''),
])
print("E applied")
