"""
L27: a recipe proposed from what a run actually used.

A closed run's issues are final: what it drew, less what went back, against what came off its machine, good and
rejected. A recipe's lines are per batch of what comes off: release scales them on bom.start_for(), which grosses the
order up by the reject allowance. Divided by the good alone, a run that went exactly to plan proposed every line
1/(1 - reject) heavier, and applied, the next run drew reject on top of reject. The allowance itself is copied to the
draft unchanged (raise_change); it is the engineer's to change. The proposal is a change order on the run's recipe
(changes.raise_change), its draft lines rewritten so that the new recipe's gross for one batch is what the run used
for one batch. Each line keeps its own waste allowance, and the net is written back out of
the gross through it (net = gross x (1 - waste/100)), because a line's quantity is what ends up in the product and its
waste is what the plant loses on the way. Worked total first and divided last, then kept at the six places the column
holds.

It proposes and decides nothing: the engineer reads the draft beside the version in use, edits it, and applies or
rejects it as any change order. A line the run drew none of is left as it was and named in the order's reason, since
a run that drew none of something may have run on a substitute or on stock issued to another run.
"""

from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import transaction

from .changes import raise_change

SIX = Decimal("0.000001")
EXACT = Decimal("1000000")


def _in_unit(item, stock_quantity, uom):
    """A quantity in the item's stocking unit restated in `uom`, from a large figure so no rate is rounded first."""
    per_million = item.to_stock_quantity(EXACT, uom)
    return stock_quantity * EXACT / per_million


def propose_from_run(run, effective_from, reason="", by=None):
    if run.status != "closed":
        raise ValidationError(f"{run} is {run.get_status_display().lower()}; a recipe is proposed from a closed run, "
                              "whose issues and output are final.")
    if run.quantity_produced() <= 0:
        raise ValidationError(f"{run} made nothing; there is nothing to propose a recipe from.")
    came_off = run.item.to_stock_quantity(run.quantity_produced() + run.quantity_scrapped(), run.uom)
    bom = run.bom
    batch = bom.item.to_stock_quantity(bom.quantity_produced, bom.uom)
    used = {component.item_id: component.quantity_issued() for component in run.components.all()}
    unused = []
    with transaction.atomic():
        order = raise_change(bom, effective_from, reason or f"Proposed from what {run.number} used.", by=by)
        for line in order.draft.components.select_related("item", "uom"):
            drawn = used.get(line.item_id) or Decimal("0")
            if drawn <= 0:
                unused.append(line.item.sku)
                continue
            gross = _in_unit(line.item, drawn * batch / came_off, line.uom)
            line.quantity = (gross * (1 - line.waste_percent / 100)).quantize(SIX, ROUND_HALF_UP)
            line.save(update_fields=["quantity", "updated_at"])
        if unused:
            order.reason = (f"{order.reason} {run.number} drew none of {', '.join(unused)}; "
                            "those lines are left as they were.")
            order.save(update_fields=["reason", "updated_at"])
    return order
