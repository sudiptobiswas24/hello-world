"""
One batch made into several, or several into one.

A bundle of 500 bags half rejected at a customer's inspection is two
batches from then on: the 250 that passed and the 250 going back to be
re-sorted. Three short ends of a print run are one pallet. Neither is a
run — nothing is made — and neither may lose where the sacks came
from.

**A re-batch is a document**, not an edit to a lot: so much out of
each batch it takes, so much into each new one, the same sack on the
same shelf, and what goes in comes out. It moves stock between batches
at the cost it came off at, so the shelf is worth the same after. The
movements are transfers rather than receipts and issues, because the
latest receipt is what a quote prices material at, and a re-batch is
not a purchase.

**The new batches remember their sources**, and everything that asks
where a batch came from asks through them: the runs that made it
(customer ownership, material rules, genealogy, certificate ancestry)
and the batches made from it (recall).

**A new batch carries its sources' standing until it has its own.**
With no inspection of its own, it is released only if every source is
released, held if any is held, and not yet inspected otherwise. Mixing
a held batch into released ones holds the lot of them; it never passes
the held sacks. It expires when its soonest-expiring source does.

**A customer's inspector released the source, not the new batch.** A
third-party release names batches, and a re-batched sack must be
offered again.

**Refused:** a batch already in a sealed bale (break the bale first); a
new batch that has ever held stock (a re-batch makes batches, it does
not top them up); the consignor's stock; serial-numbered items; one
batch into one batch, which is the same batch.

**Voided** while the new batches are untouched: nothing has moved them
since, and none of them is in a bale.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.models import AuditModel, DocumentSequence, serialised, to_date

from .bales import baled

ZERO = Decimal("0")
# A rate a movement keeps: eight places, as its column does.
RATE_PLACES = Decimal("0.00000001")


from apps.core.models import takes_back  # noqa: E402  (O354: a correction step)

def _q(value):
    return format(Decimal(value).normalize(), "f")


class Rebatch(AuditModel):
    number = models.CharField(max_length=32, blank=True, editable=False)
    item = models.ForeignKey("inventory.Item", on_delete=models.PROTECT, related_name="+")
    warehouse = models.ForeignKey("inventory.Warehouse", on_delete=models.PROTECT,
                                  related_name="+")
    rebatched_on = models.DateField()
    reason = models.CharField(max_length=255)
    posted = models.BooleanField(default=False, editable=False)
    posted_at = models.DateTimeField(null=True, blank=True, editable=False)
    voided_at = models.DateTimeField(null=True, blank=True, editable=False)
    voided_reason = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ["-rebatched_on", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["number"], condition=~Q(number=""),
                                    name="rebatch_number_unique"),
        ]

    def __str__(self):
        return self.number or f"Draft re-batch {self.pk}"

    def save(self, *args, **kwargs):
        if self.pk and Rebatch.objects.filter(pk=self.pk, posted=True).exists() \
                and not getattr(self, "_writing", False):
            raise ValidationError(f"{self} is posted. Void it and re-batch again.")
        super().save(*args, **kwargs)

    @serialised("posted")
    def delete(self, *args, **kwargs):
        if self.posted:
            raise ValidationError(f"{self} is posted; void it.")
        return super().delete(*args, **kwargs)

    def _write(self, fields):
        self.write_past_its_guard(fields)

    def taken(self):
        return self.lines.filter(side=RebatchSide.IN).select_related("lot")

    def made(self):
        return self.lines.filter(side=RebatchSide.OUT).select_related("lot")

    @serialised("posted")
    def post(self):
        from apps.inventory.locking import lock_positions
        from apps.inventory.tracking import TrackingMode

        if self.posted:
            raise ValidationError(f"{self} is already posted.")
        if not (self.reason or "").strip():
            raise ValidationError("Say why the batches are being re-made.")
        if self.item.tracking != TrackingMode.LOT:
            raise ValidationError(f"{self.item} is not kept in batches that can be split "
                                  "or joined.")
        if self.warehouse.consignment_vendor_id:
            raise ValidationError(f"{self.warehouse} holds "
                                  f"{self.warehouse.consignment_vendor}'s stock.")
        from apps.core.models import UnitOfMeasureCategory

        counted = self.item.uom.category == UnitOfMeasureCategory.COUNT
        taken, made = list(self.taken()), list(self.made())
        if not taken or not made:
            raise ValidationError("A re-batch takes from at least one batch and makes at "
                                  "least one.")
        if len(taken) == 1 and len(made) == 1:
            raise ValidationError("One batch into one batch is the same batch.")
        lots = [line.lot for line in taken + made]
        if len({lot.pk for lot in lots}) != len(lots):
            raise ValidationError("Each batch appears once, on one side.")
        for line in taken + made:
            if line.lot.item_id != self.item_id:
                raise ValidationError(f"{line.lot} is not {self.item}.")
            if line.quantity is None or line.quantity <= 0:
                raise ValidationError(f"{line.lot}: a quantity is more than nothing.")
            if counted and line.quantity != line.quantity.to_integral_value():
                raise ValidationError(f"{line.lot}: {self.item} is counted whole.")
        total_in = sum((line.quantity for line in taken), ZERO)
        total_out = sum((line.quantity for line in made), ZERO)
        if total_in != total_out:
            raise ValidationError(f"{_q(total_in)} taken and {_q(total_out)} made: what goes "
                                  "in comes out.")
        lock_positions([(self.item, self.warehouse)])
        for line in taken:
            free = line.lot.on_hand_at(self.warehouse) - baled(line.lot)
            if line.quantity > free:
                raise ValidationError(
                    f"{line.lot.code} has {_q(free)} on the shelf and not in a sealed bale; "
                    f"{_q(line.quantity)} were asked for."
                )
        for line in made:
            if line.lot.movements.exists():
                raise ValidationError(f"{line.lot.code} has held stock before; a re-batch "
                                      "makes new batches.")
        self.rebatched_on = to_date(self.rebatched_on)
        self.number = DocumentSequence.next_for("manufacturing.rebatch", self.rebatched_on,
                                                name="Re-batches", prefix="RB-")
        occurred_at = timezone.now()
        notes = f"Re-batch {self.number}: {self.reason.strip()}"[:255]
        value = self._take_out(taken, occurred_at, self.rebatched_on, notes)
        rate = (value / total_in).quantize(RATE_PLACES)
        expiries = [line.lot.expires_on for line in taken if line.lot.expires_on]
        for line, movement in zip(made, self._bring_in(
                [(line, rate) for line in made], value, occurred_at, self.rebatched_on, notes)):
            line.stock_movement = movement
            line._write(["stock_movement"])
            if expiries and (line.lot.expires_on is None
                             or line.lot.expires_on > min(expiries)):
                # A fact of the goods: the soonest of what went into it.
                line.lot.expires_on = min(expiries)
                line.lot.save(update_fields=["expires_on", "updated_at"])
        self.reason = self.reason.strip()
        self.posted, self.posted_at = True, timezone.now()
        self._write(["number", "rebatched_on", "reason", "posted", "posted_at"])

    @serialised("posted", "voided_at")
    @takes_back
    def void(self, reason):
        from apps.inventory.locking import lock_positions

        if not self.posted or self.voided_at is not None:
            raise ValidationError(f"{self} is not a standing re-batch.")
        if not (reason or "").strip():
            raise ValidationError("Say why the re-batch is withdrawn.")
        lock_positions([(self.item, self.warehouse)])
        made = list(self.made())
        for line in made:
            # Value put on the batch or taken off it (a landed cost, its release) moves no goods: not a use (review F10).
            others = line.lot.movements.exclude(pk=line.stock_movement_id).exclude(quantity=0)
            if others.exists() or baled(line.lot):
                raise ValidationError(f"{line.lot.code} has been used since it was made; "
                                      "the re-batch stands.")
        occurred_at = timezone.now()
        notes = f"Void of {self.number}: {reason.strip()}"[:255]
        # The new batches go out at what taking them off now removes, and
        # the sources come back carrying exactly that: put back at what
        # they went out at, after the shelf's average had moved, the sacks
        # were worth 2,500 where they had been worth 3,000, and a re-batch
        # posts no journal to say where the 500 went.
        # It books nothing and is dated by nothing but the day it is withdrawn.
        voided_on = timezone.localdate()
        removed = self._take_out(made, occurred_at, voided_on, notes)
        sources = list(self.taken())
        list(self._bring_in(
            [(line, line.stock_movement.unit_cost) for line in sources],
            removed, occurred_at, voided_on, notes))
        self.voided_at, self.voided_reason = timezone.now(), reason.strip()
        self._write(["voided_at", "voided_reason"])


    def _take_out(self, lines, occurred_at, booked_on, notes):
        """Each line's sacks off the shelf at what removing them takes off it; the total."""
        from apps.inventory.models import MovementType, StockMovement

        from apps.inventory.tracking import refuse_drawing_what_is_promised

        value = ZERO
        for line in lines:
            # Tape on a backflushed run's creels is that run's (O276): re-batched away, the
            # run's roll had nothing to draw. Asked by every door that takes a batch off by name.
            refuse_drawing_what_is_promised(line.lot, self.warehouse, line.quantity, action="be re-batched")
            cost = self.item.cost_of_removing(self.warehouse, line.quantity, lot=line.lot)
            value += cost
            movement = StockMovement.objects.create(
                item=self.item, warehouse=self.warehouse, lot=line.lot,
                movement_type=MovementType.TRANSFER_OUT, uom=self.item.uom,
                quantity=-line.quantity, unit_cost=(cost / line.quantity).quantize(RATE_PLACES),
                value=-cost, reference=self.number, occurred_at=occurred_at, booked_on=booked_on,
                notes=notes)
            if line.stock_movement_id is None:
                line.stock_movement = movement
                line._write(["stock_movement"])
        return value

    def _bring_in(self, rows, value, occurred_at, booked_on, notes):
        """
        [(line, rate)] onto the shelf carrying exactly `value` between them:
        each its share by quantity at its rate, to the paisa, and the last
        what is left (O269). A rate rounded to six places took sacks worth
        10,000.00 down to 9,999.99 with no journal to absorb it.
        """
        from apps.accounting.models import round_money
        from apps.inventory.models import MovementType, StockMovement

        weights = [line.quantity * (rate or ZERO) for line, rate in rows]
        whole = sum(weights, ZERO)
        given = ZERO
        for index, ((line, rate), weight) in enumerate(zip(rows, weights)):
            last = index == len(rows) - 1
            if last:
                money = value - given
            elif whole:
                money = round_money(value * weight / whole)
            else:
                money = round_money(value * line.quantity / sum((row.quantity for row, _rate in rows), ZERO))
            given += money
            yield StockMovement.objects.create(
                item=self.item, warehouse=self.warehouse, lot=line.lot,
                movement_type=MovementType.TRANSFER_IN, uom=self.item.uom,
                quantity=line.quantity, unit_cost=(money / line.quantity).quantize(RATE_PLACES),
                value=money, reference=self.number, occurred_at=occurred_at, booked_on=booked_on,
                notes=notes)


class RebatchSide(models.TextChoices):
    IN = "in", "Taken from"
    OUT = "out", "Made into"


class RebatchLine(AuditModel):
    rebatch = models.ForeignKey(Rebatch, on_delete=models.CASCADE, related_name="lines")
    side = models.CharField(max_length=3, choices=RebatchSide.choices)
    lot = models.ForeignKey("inventory.Lot", on_delete=models.PROTECT,
                            related_name="rebatch_lines")
    quantity = models.DecimalField(max_digits=18, decimal_places=4,
                                   help_text="In the item's stocking unit.")
    stock_movement = models.ForeignKey("inventory.StockMovement", null=True, blank=True,
                                       on_delete=models.PROTECT, related_name="+",
                                       editable=False)

    class Meta:
        ordering = ["rebatch", "side", "id"]
        constraints = [
            models.CheckConstraint(check=Q(quantity__gt=0), name="rebatch_line_positive"),
        ]

    def __str__(self):
        return f"{self.get_side_display()} {self.lot}: {_q(self.quantity)}"

    def save(self, *args, **kwargs):
        if self.rebatch.posted and not getattr(self, "_writing", False):
            raise ValidationError(f"{self.rebatch} is posted; its lines do not change.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.rebatch.posted:
            raise ValidationError(f"{self.rebatch} is posted; its lines do not change.")
        return super().delete(*args, **kwargs)

    def _write(self, fields):
        self.write_past_its_guard(fields, save=super().save)


def _standing_lines(**filters):
    return RebatchLine.objects.filter(rebatch__posted=True, rebatch__voided_at__isnull=True,
                                      **filters)


def sources(lot):
    """The batches this one was re-made from, directly."""
    rebatches = _standing_lines(lot=lot, side=RebatchSide.OUT).values("rebatch")
    return [line.lot for line in _standing_lines(
        rebatch__in=rebatches, side=RebatchSide.IN).select_related("lot").order_by("id")]


def pooled_into(movement):
    """
    [(arrival, share)]: where a re-batch's take-out went, for follow_value
    (inventory.costing.register_pooled_move), each by its share of the
    value put on them. Its own take-out goes into the batches it made,
    whether or not it was voided since; the void's take-out of those
    batches goes back into the batches it was made from (review F1: voided,
    the take-out had no standing line, and the freight on it read as sold).
    [] for any other movement.
    """
    from apps.inventory.models import MovementType, StockMovement

    taken = RebatchLine.objects.filter(stock_movement=movement, side=RebatchSide.IN,
                                       rebatch__posted=True).first()
    if taken is not None:
        arrivals = [line.stock_movement for line in RebatchLine.objects.filter(
            rebatch_id=taken.rebatch_id, side=RebatchSide.OUT, stock_movement__isnull=False,
        ).select_related("stock_movement").order_by("id")]
    else:
        voided = Rebatch.objects.filter(number=movement.reference, posted=True, voided_at__isnull=False,
                                        item_id=movement.item_id, warehouse_id=movement.warehouse_id).first()
        if voided is None or not voided.lines.filter(side=RebatchSide.OUT, lot_id=movement.lot_id).exists():
            return []
        recorded = set(voided.lines.exclude(stock_movement__isnull=True).values_list("stock_movement_id", flat=True))
        if movement.pk in recorded:
            return []
        # The void brought the sources back under the re-batch's number, after taking the batches out.
        arrivals = list(StockMovement.objects.filter(
            reference=voided.number, movement_type=MovementType.TRANSFER_IN, item_id=movement.item_id,
            warehouse_id=movement.warehouse_id, pk__gt=movement.pk,
            lot_id__in=voided.lines.filter(side=RebatchSide.IN).values("lot_id"),
        ).exclude(pk__in=recorded).order_by("pk"))
    values = [arrival.value for arrival in arrivals]
    total = sum(values, ZERO)
    if total <= 0:
        return []
    return [(arrival, value / total) for arrival, value in zip(arrivals, values)]


def _sources_for_page(lots):
    """`sources` for a page of batches in two queries (O231): {lot pk: [batch, ...]}."""
    made = {}
    for rebatch_id, lot_id in _standing_lines(lot__in=lots, side=RebatchSide.OUT).values_list("rebatch_id", "lot_id"):
        made.setdefault(rebatch_id, []).append(lot_id)
    found = {}
    for line in _standing_lines(rebatch__in=list(made), side=RebatchSide.IN).select_related("lot").order_by("id"):
        for lot_id in made[line.rebatch_id]:
            found.setdefault(lot_id, []).append(line.lot)
    return found


sources.for_page = _sources_for_page


def made_into(lot):
    """The batches re-made from this one, directly: `sources` the other way, for a recall (O207)."""
    rebatches = _standing_lines(lot=lot, side=RebatchSide.IN).values("rebatch")
    return [line.lot for line in _standing_lines(
        rebatch__in=rebatches, side=RebatchSide.OUT).select_related("lot").order_by("id")]


def followed(lot):
    """
    The batch, then every batch re-made from it since, through each later re-batch, in the order they were made:
    where goods that came in as `lot` may be now. A return to the vendor sends back any of them under the line that
    brought `lot` in (O648), and create_return takes from them in this order (O650).
    """
    found = [lot]
    for batch in found:
        found.extend(made for made in made_into(batch) if made not in found)
    return found


def remade_into(lot):
    """[(re-batch, quantity taken from this batch, batches it made)], oldest first."""
    rows = []
    for line in _standing_lines(lot=lot, side=RebatchSide.IN).select_related(
            "rebatch").order_by("rebatch__rebatched_on", "rebatch_id"):
        rows.append((line.rebatch, line.quantity, [row.lot for row in line.rebatch.made()]))
    return rows


def rebatch(item, warehouse, taken, made, reason, on_date=None):
    """Take [(lot, quantity)] and make [(lot, quantity)], posted."""
    document = Rebatch.objects.create(item=item, warehouse=warehouse, reason=reason or "",
                                      rebatched_on=to_date(on_date) or timezone.localdate())
    for side, rows in ((RebatchSide.IN, taken), (RebatchSide.OUT, made)):
        for lot, quantity in rows:
            RebatchLine.objects.create(rebatch=document, side=side, lot=lot,
                                       quantity=Decimal(str(quantity)))
    document.post()
    return document

