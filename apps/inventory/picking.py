"""
Deciding what actually comes off the shelf.

`allocate()` chose lots first-expired-first-out, `suggest_pick()` routed
a picker through bins in walking order, and `suggest_putaway()` said
where goods should land. All three were built, tested, and called by
nothing: a delivery still refused to post unless somebody typed in the
lot and the bin by hand.

That is the worst shape in this codebase's own list — fully modelled,
admin-editable, and read by no code path. It looks handled. FEFO in
particular was advisory: the system knew which batch should go first
and was never asked.

This module is the part that was missing — one function that turns "ship
forty of these" into the specific lots and bins that will satisfy it,
so the documents can ask instead of demanding an answer.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Sum

from .bins import suggest_pick, suggest_putaway, unbinned
from .tracking import allocate, lot_held


def plan_issue(item, warehouse, quantity, lot=None, storage_bin=None,
               on_date=None, allow_expired=False, holds_let_through=None, preferring=None, holder=None):
    """
    Work out which lots and bins a withdrawal will actually take.

    Returns [(lot, bin, quantity)] in the item's stocking unit, summing
    to `quantity`. One entry when there is nothing to choose between;
    several when the withdrawal spans batches, shelves, or both.

    Anything named explicitly is honoured rather than second-guessed. A
    picker who says which batch they took is reporting a fact, and a
    system that overrules them with its own idea of what should have
    happened is recording fiction.

    Every withdrawal it plans asks the release gate, from this warehouse:
    what it chooses, batch by batch (`allocate`), and what it is told or
    has no batch to choose. Each outbound door that asked for itself was
    a door the warehouse went unasked through: components went to a
    subcontractor out of the quarantine bay (O147). `holds_let_through`
    and `preferring` are `allocate`'s.
    """
    quantity = Decimal(quantity)
    if quantity <= 0:
        raise ValidationError("Nothing to issue.")
    if warehouse is not None and warehouse.is_out_for_repair:
        # Out with a repairer on a gate pass (O730): it comes back on the pass, or is closed lost there.
        raise ValidationError(f"{warehouse} holds goods out for repair on gate passes; nothing is picked or issued "
                              "from it.")

    tracked = item.tracking != "none"
    if not tracked and lot is not None:
        raise ValidationError(
            f"{item} is not tracked by lot or serial number, so a batch cannot be "
            "named for it."
        )

    if tracked and lot is None:
        chosen = allocate(
            item, warehouse, quantity, on_date=on_date, allow_expired=allow_expired,
            holds_let_through=holds_let_through, preferring=preferring,
        )
    else:
        chosen = [(lot if tracked else None, quantity)]
        said = lot_held(item, chosen[0][0], warehouse)
        if said and not (holds_let_through and holds_let_through(item, chosen[0][0])):
            raise ValidationError(said)
        if tracked:
            from .tracking import refuse_drawing_what_is_promised

            # A batch named by hand past what allocate leaves out (O340): tape on a
            # backflushed run's creels is that run's, asked when the plan is made,
            # not only at the door that draws it.
            refuse_drawing_what_is_promised(lot, warehouse, quantity, holder=holder, action="be planned to go")

    plan = []
    for chosen_lot, chosen_quantity in chosen:
        plan.extend(
            _split_across_bins(item, warehouse, chosen_lot, chosen_quantity, storage_bin)
        )
    return plan


def _split_across_bins(item, warehouse, lot, quantity, storage_bin):
    """
    Turn one lot's share into the bins it comes off.

    A warehouse that does not track bins gets one entry with no bin,
    which is the truthful answer rather than an invented shelf.
    """
    if storage_bin is not None:
        return [(lot, storage_bin, quantity)]
    if not warehouse.requires_bins:
        # Bins may still exist here without being compulsory. Routing a
        # picker through them anyway would refuse a withdrawal that the
        # warehouse is perfectly happy to satisfy from unbinned stock.
        return [(lot, None, quantity)]

    loose = unbinned(item, warehouse)
    if loose > 0:
        raise ValidationError(
            f"{loose} of {item} at {warehouse} is on the shelf with no bin recorded. "
            "A binned warehouse cannot route a pick around it; count it into a bin "
            "first."
        )
    return [
        (lot, chosen_bin, chosen_quantity)
        for chosen_bin, chosen_quantity in suggest_pick(item, warehouse, quantity, lot=lot)
    ]


def plan_putaway(item, warehouse, storage_bin=None):
    """
    Where arriving goods should land.

    Only answers when the warehouse insists on bins. Somewhere that does
    not track them has no answer to give, and inventing one would put
    stock on a shelf nobody asked for.
    """
    if storage_bin is not None:
        return storage_bin
    if not warehouse.requires_bins:
        return None
    chosen = suggest_putaway(item, warehouse)
    if chosen is None:
        raise ValidationError(
            f"{warehouse} requires a bin and has none that stock can sit in. Add a "
            "pickable bin before receiving into it."
        )
    return chosen


def describe_plan(plan):
    """A plan in words, for a pick list or an error message."""
    parts = []
    for lot, storage_bin, quantity in plan:
        where = []
        if lot is not None:
            where.append(f"batch {lot.code}")
        if storage_bin is not None:
            where.append(f"bin {storage_bin.code}")
        parts.append(f"{quantity}" + (f" from {' in '.join(where)}" if where else ""))
    return "; ".join(parts)


def pick_list(needs, on_date=None):
    """
    One route for several withdrawals: what to take from where, in
    walking order, merged where two needs come off the same shelf.

    `needs` is [(item, warehouse, quantity, lot, storage_bin, reference)].
    Returns [{item, warehouse, lot, bin, quantity, for, problem}] sorted
    by warehouse, bin walking order, item and batch. A need the shelf
    cannot meet is still a row, its problem said in words, rather than
    the whole list refusing to print. Each need is planned against the
    whole shelf, so two off one shelf can add up to more than is there:
    that is said too.
    """
    merged, order = {}, []

    def row_for(item, warehouse, lot, storage_bin):
        key = (warehouse.pk, storage_bin.pk if storage_bin else None, item.pk, lot.pk if lot else None)
        if key not in merged:
            merged[key] = {"item": item, "warehouse": warehouse, "lot": lot, "bin": storage_bin,
                           "quantity": Decimal("0"), "for": [], "problem": ""}
            order.append(key)
        return merged[key]

    for item, warehouse, quantity, lot, storage_bin, reference, *holder in needs:
        try:
            # A need may name what draws it (a delivery line loaded with a bale draws the bale's bags, O691).
            plan = plan_issue(item, warehouse, quantity, lot=lot, storage_bin=storage_bin, on_date=on_date,
                              holder=holder[0] if holder else None)
        except ValidationError as error:
            row = row_for(item, warehouse, lot, storage_bin)
            row["quantity"] += Decimal(quantity)
            row["problem"] = " ".join(error.messages)
            plan = []
        else:
            row = None
        for chosen_lot, chosen_bin, chosen_quantity in plan:
            row = row_for(item, warehouse, chosen_lot, chosen_bin)
            row["quantity"] += chosen_quantity
            if reference not in row["for"]:
                row["for"].append(reference)
        if row is not None and not plan and reference not in row["for"]:
            row["for"].append(reference)

    rows = [merged[key] for key in order]
    for row in rows:
        if row["problem"]:
            continue
        there = _on_the_shelf(row)
        if row["quantity"] > there:
            row["problem"] = (f"Only {format(there.normalize(), 'f')} here; "
                              f"{format((row['quantity'] - there).normalize(), 'f')} short.")
    rows.sort(key=lambda row: (
        row["warehouse"].code, row["bin"] is None,
        row["bin"].sequence if row["bin"] else 0, row["bin"].code if row["bin"] else "",
        row["item"].sku, row["lot"].code if row["lot"] else "",
    ))
    return rows


def _on_the_shelf(row):
    """What the ledger says is where the row sends the picker."""
    movements = row["item"].movements.filter(warehouse=row["warehouse"])
    if row["lot"] is not None:
        movements = movements.filter(lot=row["lot"])
    if row["bin"] is not None:
        movements = movements.filter(bin=row["bin"])
    return movements.aggregate(total=Sum("quantity"))["total"] or Decimal("0")
