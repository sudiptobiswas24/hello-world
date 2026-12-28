"""
What stock is worth, and what it costs to take some off the shelf.

Weighted average was the only answer here, and it is a good default: it
needs no layer bookkeeping and it cannot be gamed by choosing which
physical unit to ship. It is not the only answer a business may be
required to give. A company reporting under a first-in-first-out policy,
or running to a standard cost with variances analysed monthly, cannot
use it and cannot bolt it on later without restating every period.

Three methods, one replay, chosen per item:

- **Average.** The running weighted average. What leaves costs what the
  shelf averages at that moment.
- **FIFO.** Each receipt is a layer. What leaves costs what the oldest
  layers cost, in the order they arrived. The shelf's total value is
  the sum of what is left.
- **Standard.** The shelf is worth quantity times the standard cost, and
  nothing else. What was actually paid is a separate fact, and the
  difference is a variance for somebody to explain, not a number to
  quietly absorb into inventory.
- **Specific identification.** Each batch keeps its own cost, and what
  leaves costs what *that* batch cost. Only available to an item that
  is tracked by lot or serial number, because the method's entire
  premise is knowing which physical goods left — an untracked item
  cannot say, and offering it the method would be offering an answer it
  has no way to compute.

  Within one batch the cost is still an average, because a batch that
  arrives twice at two prices has two prices and one identity. For
  serial tracking that average is over one unit and so is exact, which
  is the case the method is really for.

The one rule every caller depends on: `cost_of_removing()` must return
exactly what `replay()` will take off, or the ledger entry and the stock
ledger disagree by the difference, permanently. The two are written next
to each other here for that reason, and every outbound path in every
module asks this module rather than doing its own arithmetic.
"""

import contextvars
from collections import defaultdict
from contextlib import contextmanager
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from django.db import models


class CostingMethod(models.TextChoices):
    AVERAGE = "average", "Weighted average"
    FIFO = "fifo", "First in, first out"
    STANDARD = "standard", "Standard cost"
    SPECIFIC = "specific", "Specific identification"


_PRELOADED = contextvars.ContextVar("preloaded_positions", default=None)

CENT = Decimal("0.01")


def to_paisa(amount):
    """Money as a ledger keeps it: to the paisa, half up, as round_money does."""
    return (Decimal(amount) + 0).quantize(CENT, rounding=ROUND_HALF_UP)


def money_of(movement):
    """
    What a movement moved on its shelf: the paisa its document booked
    (StockMovement.value). Every replay sums this and nothing else, so the
    shelf moves by exactly what the inventory account moved (O269).
    """
    return movement.value if movement.value is not None else Decimal("0")


def _rate(quantity, money):
    """Money per unit, unrounded: what pricing reads, never what is booked."""
    return money / quantity if quantity else Decimal("0")


@contextmanager
def preloaded(items, warehouses, as_of=None):
    """
    Read every position a report walks in two queries, not two a position.

    A stock report asked each item and warehouse for its fold and then
    for the movements since it: 600 queries for 300 items, nearly two
    seconds. Inside this block the folds come from one query and the
    movements after each fold from another, and the replays — unchanged —
    walk those. Only the positions named, only at this `as_of`; anything
    else asks the database as before.
    """
    from .models import StockMovement
    from .snapshots import StockValuationSnapshot, usable_from

    items = [item for item in items]
    warehouses = [warehouse for warehouse in warehouses]
    item_ids = {item.pk for item in items}
    warehouse_ids = {warehouse.pk for warehouse in warehouses}
    folds = {}
    for snapshot in StockValuationSnapshot.objects.filter(
        item_id__in=item_ids, warehouse_id__in=warehouse_ids
    ):
        folds[(snapshot.item_id, snapshot.warehouse_id, snapshot.method)] = snapshot

    methods = {item.pk: item.costing_method for item in items}
    usable = {}
    for item_id in item_ids:
        for warehouse_id in warehouse_ids:
            usable[(item_id, warehouse_id)] = usable_from(
                folds.get((item_id, warehouse_id, methods[item_id])), as_of)
    # By lists of items and warehouses, each position's fold applied as
    # the rows are read. One OR clause a position, as this was, nests a
    # level a position: SQLite refused it short of a thousand (250 items
    # in four warehouses), "Expression tree is too large". The database
    # still starts at the earliest fold when every position has one.
    rows = StockMovement.objects.filter(item_id__in=item_ids, warehouse_id__in=warehouse_ids)
    boundaries = [fold.boundary_at for fold in usable.values() if fold is not None]
    if usable and len(boundaries) == len(usable):
        rows = rows.filter(occurred_at__gte=min(boundaries))
    if as_of is not None:
        rows = rows.filter(booked_on__lte=as_of)  # the day its entry is dated (O700): see _movements
    movements = defaultdict(list)
    for movement in rows.order_by("occurred_at", "id"):
        key = (movement.item_id, movement.warehouse_id)
        fold = usable.get(key)
        if fold is not None and (movement.occurred_at, movement.pk) <= (fold.boundary_at, fold.boundary_id):
            continue
        movements[key].append(movement)

    token = _PRELOADED.set({"as_of": as_of, "folds": usable, "movements": movements})
    try:
        yield
    finally:
        _PRELOADED.reset(token)


def preloaded_fold(item, warehouse, as_of):
    """(True, fold) when this position was read in advance, else (False, None)."""
    held = _PRELOADED.get()
    if held is None or warehouse is None or held["as_of"] != as_of:
        return False, None
    key = (item.pk, warehouse.pk)
    if key not in held["folds"]:
        return False, None
    return True, held["folds"][key]


def _movements(item, warehouse=None, before_id=None, as_of=None, after=None):
    held = _PRELOADED.get()
    if (held is not None and warehouse is not None and before_id is None
            and held["as_of"] == as_of and (item.pk, warehouse.pk) in held["folds"]
            and held["folds"][(item.pk, warehouse.pk)] == after):
        return held["movements"].get((item.pk, warehouse.pk), [])
    movements = item.movements.all()
    if warehouse is not None:
        movements = movements.filter(warehouse=warehouse)
    else:
        # The company's stock is what the company owns. A vendor's
        # consignment and a customer's material sit here at no cost; left
        # in, they drag the average of the company's own stock towards
        # nothing, and every margin check and cost fallback that asks for
        # it prices low.
        movements = movements.filter(warehouse__consignment_vendor__isnull=True,
                                     warehouse__held_for__isnull=True)
    if before_id is not None:
        movements = movements.filter(id__lt=before_id)
    if as_of is not None:
        # Valuation as at a date has to stop at that date. Reports ask
        # this; the posting paths never do, because they price a movement
        # against everything that came before it. The day is the one its
        # document's entry is dated (StockMovement.booked_on), not the
        # clock's: a write-off dated the 2nd and posted on the 3rd left the
        # shelf 16.00 above the ledger as at the 2nd (O700). Every replay's
        # value is the sum of its movements' money, so the walk still goes by
        # occurred_at, the order each withdrawal was priced in; and a fold,
        # which ends at a moment, holds nothing booked after that moment's
        # day (StockMovement._settle_day), so it stays a starting point.
        movements = movements.filter(booked_on__lte=as_of)
    if after is not None:
        # Everything since a fold, in the order the replay walks: by when
        # it happened, then by id where two share a moment.
        movements = movements.filter(
            models.Q(occurred_at__gt=after.boundary_at)
            | models.Q(occurred_at=after.boundary_at, id__gt=after.boundary_id)
        )
    return movements.order_by("occurred_at", "id")


def _fold_to_start_from(item, warehouse, before_id, as_of):
    """
    The snapshot this replay may begin at, if any.

    A `before_id` replay is skipped: it cuts the ledger by insertion
    order while the replay walks it by when things happened, and the two
    only agree when nothing was ever backdated. It is asked for by tests
    and by nothing else, so it pays the full walk.
    """
    if before_id is not None:
        return None
    from .snapshots import usable_snapshot

    return usable_snapshot(item, warehouse, item.costing_method, as_of)


def replay(item, warehouse=None, before_id=None, as_of=None):
    """(quantity, value) on the shelf, unrounded, by this item's method."""
    fold = _fold_to_start_from(item, warehouse, before_id, as_of)
    method = item.costing_method
    if method == CostingMethod.SPECIFIC:
        quantity, _pools, value = _replay_specific(
            item, warehouse, before_id, as_of, fold
        )
        return quantity, value
    if method == CostingMethod.FIFO:
        quantity, _layers, value = _replay_fifo(item, warehouse, before_id, as_of, fold)
        return quantity, value
    if method == CostingMethod.STANDARD:
        return _replay_standard(item, warehouse, before_id, as_of, fold)
    return _replay_average(item, warehouse, before_id, as_of, fold)


def replay_with_state(item, warehouse=None):
    """
    The current position, the method's working state, and the movement
    the walk ended on — everything a fold needs to be written.
    """
    fold = _fold_to_start_from(item, warehouse, None, None)
    method = item.costing_method
    if method == CostingMethod.SPECIFIC:
        quantity, pools, value = _replay_specific(item, warehouse, None, None, fold)
        state = {"pools": {str(k): [str(p[0]), str(p[1])] for k, p in pools.items()}}
    elif method == CostingMethod.FIFO:
        quantity, layers, value = _replay_fifo(item, warehouse, None, None, fold)
        state = {"layers": [[str(q), str(c), pk] for q, c, pk in layers]}
    elif method == CostingMethod.STANDARD:
        quantity, value = _replay_standard(item, warehouse, None, None, fold)
        state = {}
    else:
        quantity, value = _replay_average(item, warehouse, None, None, fold)
        state = {}
    last = _movements(item, warehouse).last()
    return quantity, value, state, last


def cost_of_removing(item, warehouse, quantity, lot=None):
    """
    What taking `quantity` off this shelf will take off its value.

    A total, not a rate: under FIFO the units leaving may span two
    layers bought at different prices, and there is no single per-unit
    figure that multiplies back to the right answer.

    It assumes the movement it is being asked about will be the next one
    written, which is what every caller here does — compute the cost,
    then write the movement. A movement dated into the past would be
    replayed somewhere else in the sequence and priced differently, and
    that is a property of weighted average and FIFO rather than of this
    function.
    """
    return _removing(item, warehouse, quantity, lot, to_paisa)


def _removing(item, warehouse, quantity, lot, money):
    """cost_of_removing, each figure passed through `money`: to_paisa to book, unrounded to price."""
    quantity = Decimal(quantity)
    if quantity <= 0:
        return Decimal("0")
    method = item.costing_method
    fold = _fold_to_start_from(item, warehouse, None, None)

    if method == CostingMethod.SPECIFIC:
        if lot is None:
            # The method's whole premise is knowing which goods left.
            # Guessing here would be weighted average wearing another
            # name, and it would be wrong by exactly the amount the
            # method exists to get right.
            raise ValidationError(
                f"{item} is costed by specific identification, so what a withdrawal "
                "costs depends on which batch it comes from. Say which."
            )
        _held, pools, _value = _replay_specific(item, warehouse, fold=fold)
        pool_quantity, pool_value = pools.get(lot.pk, (Decimal("0"), Decimal("0")))
        if pool_quantity <= 0:
            return money(quantity * _last_cost_for_lot(item, warehouse, lot))
        return _share(quantity, pool_quantity, pool_value, money)

    if method == CostingMethod.STANDARD:
        if warehouse is not None and warehouse.holds_others_goods():
            return Decimal("0")
        held, value = _replay_standard(item, warehouse, fold=fold)
        if held > 0 and quantity == held:
            # The last of it takes what is left, so an emptied shelf reads
            # nothing rather than the paisas its receipts rounded to.
            return money(value)
        return money(quantity * (item.standard_cost or Decimal("0")))

    if method == CostingMethod.FIFO:
        _held, layers, _value = _replay_fifo(item, warehouse, fold=fold)
        return _fifo_draw([list(layer) for layer in layers], quantity, item, None, money)

    held, value = _replay_average(item, warehouse, fold=fold)
    if held <= 0:
        return Decimal("0")
    return _share(quantity, held, value, money)


def _exact(amount):
    return amount


def _share(quantity, held, value, money=to_paisa):
    """
    What `quantity` of `held` worth `value` takes, to the paisa: all of it
    when it is all of it, so a shelf emptied reads nothing; otherwise its
    share rounded once, total first and divided last.
    """
    if quantity == held:
        return money(value)
    return money(quantity * value / held)


def goods_held(item, warehouse, quantity, sources=(), lot=None):
    """
    [(source, quantity)]: how much of `quantity` of some goods, put on
    `warehouse` by the movements `sources` (oldest first), is still there
    for a value-only movement written next to land on, and on which of
    those movements it lands.

    What a cost incurred on those goods, landed after some of them have
    gone, may put on the shelf: only the share the goods still there
    bear. Ten of a receipt on the shelf and nine written off, the shelf
    holds one, and 80 of freight on that one unit priced it at 85; nine
    tenths of the freight left with the nine, and belongs where they went.

    By method, as the replays value it: under FIFO each source is a layer
    and what is left of those layers is what is held, each part landing
    on its own layer (_apply_adjustment); under the average, what the
    shelf holds, up to `quantity`; under specific identification, what
    the batch holds there; at the standard nothing lands. A caller posts
    the rest somewhere else.
    """
    quantity = Decimal(quantity)
    method = item.costing_method
    if quantity <= 0 or method == CostingMethod.STANDARD:
        return []
    fold = _fold_to_start_from(item, warehouse, None, None)
    if method == CostingMethod.FIFO:
        _held, layers, _value = _replay_fifo(item, warehouse, fold=fold)
        left = {source: layer for layer, _cost, source in layers if layer > 0}
        found, wanted = [], quantity
        for source in sources:
            there = min(left.get(source.pk, Decimal("0")), wanted)
            if there > 0:
                found.append((source, there))
                wanted -= there
        return found
    if method == CostingMethod.SPECIFIC:
        _held, pools, _value = _replay_specific(item, warehouse, fold=fold)
        there = pools.get(lot.pk if lot is not None else None, (Decimal("0"),))[0]
    else:
        there, _value = _replay_average(item, warehouse, fold=fold)
    there = min(there, quantity)
    return [(sources[-1] if sources else None, there)] if there > 0 else []


def value_still_held(movement):
    """
    What of a value-only movement's value its shelves still hold: the share
    the goods it landed on that are still there bear, on whatever shelf
    they have been moved to since (where_value_is). The mirror of
    goods_held, for taking it back off.
    """
    return sum((value for kind, _row, value in where_value_is(movement) if kind == "held"), Decimal("0"))


def where_value_is(movement):
    """
    [(kind, row, value)]: where a value-only movement's value is now.
    "held": still on a shelf, `row` being the movement it sits on there
    (the landing itself, or the arrival of a transfer that carried it on);
    "gone": left with goods, `row` the movement that took them out (an
    issue to a run, a delivery, a write-off).

    Landed on ten and eight written off since, the two left carry a fifth
    of it; the eight took the rest with them, wherever they went. Taken
    back whole, 80 came off two units worth 26 and priced them at minus
    27. Under FIFO it is what is left of the layer it raised; under the
    average, and within a batch, each withdrawal since took its share of
    the shelf's value, this included, as the replays take it. A move
    between shelves is not a withdrawal: what it took arrived on the next
    shelf and is followed there, whatever moved it (O42: landed on the bay
    and put away, the bay gave up nothing, cost of sales was credited 80
    and the stock room kept it; O210, the same for a clearance out of
    inspection).

    Walked from the start, not from a fold: the movement may be older
    than the fold, which keeps no trace of it.
    """
    amount = movement.value_adjustment or Decimal("0")
    item = movement.item
    if amount <= 0 or item.costing_method == CostingMethod.STANDARD:
        return []
    return follow_value(movement, amount)


# Moves that pool several batches into others on one shelf (a rebatch), asked
# of the module that makes them: `ask(movement) -> [(arrival, share)]` for a
# departure it wrote, shares summing to one; [] for any other. Inventory
# cannot import manufacturing.
POOLED_MOVES = []


def register_pooled_move(ask):
    if ask not in POOLED_MOVES:
        POOLED_MOVES.append(ask)


def _pooled_into(row):
    from .models import MovementType

    if row.movement_type != MovementType.TRANSFER_OUT:
        return []
    return next((found for found in (ask(row) for ask in POOLED_MOVES) if found), [])


def follow_value(start, amount, layer_id=None, depth=0):
    """
    Where `amount`, put on the goods on `start`'s shelf at `start`, went:
    [(kind, row, value)] as where_value_is says. `start` may be a goods
    movement (an arrival), asked what share of a cost incurred on what it
    brought would have gone where.
    """
    from .models import StockMovement

    item, warehouse = start.item, start.warehouse
    method = item.costing_method
    history = _movements(item, warehouse)
    # Every move between the company's shelves, whoever made it: a
    # transfer's hop, a clearance out of inspection, components sent to a
    # subcontractor. Followed by transfer steps alone, goods cleared out of
    # inspection were "gone" at the clearance, and a release took the
    # freight out of cost of sales while the stock room kept it (O210).
    hops = {
        arrival.moved_from_id: arrival
        for arrival in StockMovement.objects.filter(
            moved_from__item=item, moved_from__warehouse=warehouse,
        ).select_related("warehouse", "item")
    }
    found = []

    def took(row, value):
        if value <= 0:
            return
        arrived = hops.get(row.pk)
        pooled = _pooled_into(row) if arrived is None and depth < 32 else []
        if arrived is not None and depth < 32:
            found.extend(follow_value(arrived, value, layer_id=arrived.pk, depth=depth + 1))
        elif pooled:
            # Re-batched: what the batch took went into the batches made, each its share of
            # the value the rebatch put on them; stopped here, it read as sold (seen #9).
            for arrival, share in pooled:
                found.extend(follow_value(arrival, value * share, layer_id=arrival.pk, depth=depth + 1))
        else:
            found.append(("gone", row, value))

    if layer_id is None and start.quantity > 0:
        layer_id = start.pk
    elif layer_id is None:
        layer_id = start.adjusts_id
    if method == CostingMethod.FIFO and layer_id is not None:
        def layer(layers):
            return next((each[0] for each in layers if each[2] == layer_id and each[0] > 0), Decimal("0"))

        layers, raised = [], None
        for row in history:
            before = layer(layers) if raised else None
            _fifo_step(layers, row, item)
            if raised and row.quantity < 0:
                took(row, amount * (before - layer(layers)) / raised)
            if row.pk == start.pk:
                raised = layer(layers)
                if not raised:
                    return []
        if raised is None:
            return []
        left = amount * layer(layers) / raised
        return found + ([("held", start, left)] if left > 0 else [])
    left, held = None, Decimal("0")
    for row in history:
        if method == CostingMethod.SPECIFIC and row.lot_id != start.lot_id:
            continue
        if row.quantity < 0 and left is not None and held > 0:
            taken = left * min(-row.quantity, held) / held
            left -= taken
            took(row, taken)
        held += row.quantity
        if row.pk == start.pk:
            left = amount
    left = max(left or Decimal("0"), Decimal("0"))
    return found + ([("held", start, left)] if left > 0 else [])


def unit_cost_for(item, warehouse, quantity, lot=None):
    """
    `cost_of_removing` expressed per unit, for the places that must put
    a rate on a movement rather than a total.

    Unrounded: a rate is for pricing and planning, read to every place it
    has, and only money is kept to the paisa (O269). What a path books is
    cost_of_removing's total, never this times the quantity.
    """
    quantity = Decimal(quantity)
    if quantity <= 0:
        return Decimal("0")
    return _removing(item, warehouse, quantity, lot, _exact) / quantity


def _last_cost(layers, item):
    """The newest layer's rate, for a shortfall: money over quantity, unrounded."""
    for layer in reversed(layers):
        if layer[0]:
            return _rate(layer[0], layer[1])
    return item.standard_cost or Decimal("0")


def _last_cost_for_lot(item, warehouse, lot, before=None):
    """
    What a batch cost the last time any of it arrived, before `before`
    when a replay asks it of a movement in the ledger.

    Only reached when the batch is empty and something is still going
    out of it — shipping into negative stock. The price it last came in
    at is the only honest guess, and the receipt that covers the
    shortfall will correct the total.
    """
    latest = item.movements.filter(lot=lot, quantity__gt=0)
    if warehouse is not None:
        latest = latest.filter(warehouse=warehouse)
    if before is not None:
        latest = latest.filter(models.Q(occurred_at__lt=before.occurred_at)
                               | models.Q(occurred_at=before.occurred_at, id__lt=before.pk))
    latest = latest.order_by("-occurred_at", "-id").first()
    if latest is not None and latest.value is not None and latest.quantity:
        return latest.value / latest.quantity
    if latest is not None and latest.unit_cost is not None:
        return latest.unit_cost
    return item.standard_cost or Decimal("0")


def _replay_specific(item, warehouse=None, before_id=None, as_of=None, fold=None):
    """
    Walk the ledger keeping each batch's own cost.

    Returns (quantity, pools, value), where pools maps a lot to what is
    left of it and what that is worth. A batch is its own little
    warehouse: goods entering it raise its value, goods leaving take
    their share of it, and a landed cost attached to a receipt lands on
    the batch that receipt brought in.

    Movements with no lot are pooled together under None. An item costed
    this way must be tracked, so that pool only ever holds history
    written before the method was chosen — and it is still counted,
    because it is still on the shelf.
    """
    pools = {}
    if fold is not None:
        pools = {
            (None if key == "None" else int(key)): [Decimal(pair[0]), Decimal(pair[1])]
            for key, pair in fold.state.get("pools", {}).items()
        }
    # A batch is the sum of what its movements moved: each its document's
    # paisa, landed cost on the batch it was incurred for included. What a
    # withdrawal takes is cost_of_removing's question, answered before it
    # was written; the replay only adds up the answers (O269).
    for movement in _movements(item, warehouse, before_id, as_of, fold):
        pool = pools.setdefault(movement.lot_id, [Decimal("0"), Decimal("0")])
        pool[0] += movement.quantity
        pool[1] += money_of(movement)

    quantity = sum((pool[0] for pool in pools.values()), Decimal("0"))
    value = sum((pool[1] for pool in pools.values()), Decimal("0"))
    return quantity, {key: tuple(pool) for key, pool in pools.items()}, value


def _replay_average(item, warehouse=None, before_id=None, as_of=None, fold=None):
    """
    The shelf is the sum of what its movements moved, each the paisa its
    document booked, and the average is that over the quantity, unrounded,
    for pricing. A withdrawal's share was cost_of_removing's question,
    answered before it was written; re-asked here at the running average it
    kept a paisa's fraction the ledger never booked (O269). Landed cost and
    revaluations are movements like any other: their money is their value.
    """
    quantity = fold.quantity if fold is not None else Decimal("0")
    value = fold.value if fold is not None else Decimal("0")
    for movement in _movements(item, warehouse, before_id, as_of, fold):
        quantity += movement.quantity
        value += money_of(movement)
    return quantity, value


def _replay_fifo(item, warehouse=None, before_id=None, as_of=None, fold=None):
    """
    Walk the ledger keeping the layers that are still on the shelf.

    Returns (quantity, layers, value). The layers are what makes FIFO
    FIFO, and they are rebuilt from the movements every time rather than
    stored, for the same reason the average is: a stored layer table
    drifts the moment a movement is corrected, and nothing would say so.
    """
    layers = []
    if fold is not None:
        # The movement each layer came from is kept, not dropped. A
        # landed cost names the receipt it was incurred on, and that
        # invoice can arrive months after the receipt has been folded in
        # — a layer with no id would not match, the cost would be
        # silently discarded, and the shelf would disagree with the
        # ledger by the freight.
        layers = [
            [Decimal(quantity), Decimal(money), pk]
            for quantity, money, pk in fold.state.get("layers", [])
        ]
    for movement in _movements(item, warehouse, before_id, as_of, fold):
        _fifo_step(layers, movement, item)

    quantity = sum((layer[0] for layer in layers), Decimal("0"))
    value = sum((layer[1] for layer in layers), Decimal("0"))
    return quantity, [(layer[0], layer[1], layer[2]) for layer in layers], value


def _fifo_step(layers, movement, item):
    """
    One movement through the FIFO layers: the walk _replay_fifo and
    follow_value share. A layer is [quantity, money, source]: the money its
    receipt booked, not a rate, so what a layer is worth is what was booked
    for it and a rate never multiplies back to a total (O269).
    """
    money = money_of(movement)
    if movement.quantity > 0:
        layers.append([movement.quantity, money, movement.pk])
    elif movement.quantity < 0:
        natural = _fifo_draw(layers, -movement.quantity, item, movement.pk)
        # The movement took what its document booked. Where that is not the
        # split cost_of_removing would give today (a row written before the
        # shelf kept money), the difference stays on what is left, so the
        # shelf still moves by exactly the booked figure.
        _apply_amount(layers, -money - natural, movement, take=True)
    elif money:
        _apply_adjustment(layers, movement, money)


def _fifo_draw(layers, quantity, item, source, money_of_share=to_paisa):
    """
    Take `quantity` off the layers, oldest first, and say what it took, to
    the paisa: a layer emptied gives up all its money, a layer drawn in part
    its share rounded once, and anything beyond the layers is a shortfall
    priced at the newest layer's rate as it stood before any of it was drawn
    (a negative layer the next receipt fills). cost_of_removing asks it of a
    copy and the replay of the ledger, so the two cannot answer differently.
    """
    remaining = Decimal(quantity)
    shortfall_rate = _last_cost(layers, item)
    taken = Decimal("0")
    while remaining > 0 and layers:
        layer = layers[0]
        drawn = min(layer[0], remaining)
        money = layer[1] if drawn == layer[0] else money_of_share(drawn * layer[1] / layer[0])
        layer[0] -= drawn
        layer[1] -= money
        taken += money
        remaining -= drawn
        if layer[0] <= 0:
            layers.pop(0)
            if layer[1] and layers:
                layers[0][1] += layer[1]
            elif layer[1]:
                layers.append([Decimal("0"), layer[1], layer[2]])
                break
    if remaining > 0:
        money = money_of_share(remaining * shortfall_rate)
        layers.append([-remaining, -money, source])
        taken += money
    return taken


def _apply_amount(layers, amount, movement, take=False):
    """Money with no quantity of its own: on the first layer, or held loose."""
    if not amount:
        return
    if take:
        amount = -amount
    if layers:
        layers[0][1] += amount
    else:
        layers.append([Decimal("0"), amount, movement.pk])


def _apply_adjustment(layers, movement, amount=None):
    """
    Put a value-only movement on the layer it belongs to.

    Landed cost belongs to the goods it was incurred on, and says which
    receipt those were, so it lands on that receipt's layer. Anything
    else — a revaluation, a correction — belongs to the shelf as a whole
    and is spread across what is left in proportion to value, each share
    to the paisa and the last taking what is left, so the shelf moves by
    exactly the amount. Spreading is a judgement, said out loud rather
    than dressed up as precision. A landed cost whose layer has shipped is
    spread too: its movement says what the ledger put on the shelf
    (goods_held decided that), and the shelf takes exactly that.
    """
    if amount is None:
        amount = money_of(movement)
    target = movement.adjusts_id
    if target is not None:
        for layer in layers:
            if layer[2] == target and layer[0] > 0:
                layer[1] += amount
                return
    held = [layer for layer in layers if layer[0] > 0]
    if not held:
        _apply_amount(layers, amount, movement)
        return
    total = sum((layer[1] for layer in held), Decimal("0"))
    weights = [layer[1] for layer in held] if total > 0 else [layer[0] for layer in held]
    whole = sum(weights, Decimal("0"))
    given = Decimal("0")
    for layer, weight in zip(held[:-1], weights[:-1]):
        share = to_paisa(amount * weight / whole)
        layer[1] += share
        given += share
    held[-1][1] += amount - given


def _replay_standard(item, warehouse=None, before_id=None, as_of=None, fold=None):
    """
    What the standard put on the shelf, and nothing else.

    What was actually paid does not touch stock value under this method
    — that is the whole point of it. The difference is a variance
    somebody analyses, and a landed cost that quietly raised the shelf's
    value would be that variance hiding in an asset account: nothing
    lands on a standard item (goods_held), so every movement here moved
    the standard, to the paisa its document booked.
    """
    quantity = fold.quantity if fold is not None else Decimal("0")
    value = fold.value if fold is not None else Decimal("0")
    for movement in _movements(item, warehouse, before_id, as_of, fold):
        quantity += movement.quantity
        value += money_of(movement)
    if warehouse is not None and warehouse.holds_others_goods():
        # A vendor's consignment or a customer's material is on the
        # premises and off the books; under every other method it comes
        # in at nothing, and the standard is what the company's own stock
        # is deemed to be worth. Valued here, ten of a vendor's at 5 read
        # 50 against a ledger of nothing.
        return quantity, Decimal("0")
    # The sum of what was booked: each receipt at the standard to the
    # paisa, each change of standard as the revaluation it posted. Quantity
    # times today's standard read 10.005 for a kilo the books took at 10.01
    # (O269); set_standard_cost() is what moves the shelf to a new standard.
    return quantity, value
