"""
Moving stock between warehouses.

`MovementType.TRANSFER_IN` and `TRANSFER_OUT` existed from the start and
only purchasing wrote them, for subcontracting and for accepting goods
out of quarantine. Inventory itself could not move a pallet from one
site to another.

Nothing here posts to the ledger. The inventory account is chosen per
item, not per warehouse, so a transfer moves stock between shelves
without moving a penny between accounts — and inventing an entry that
debits and credits the same account would be noise in the general
ledger pretending to be information.

What it must not do is move value. The despatching leg is priced by the
replay at the source's running weighted average; the receiving leg has
to add back exactly that, to the cent, or every transfer quietly
revalues the company's stock.
"""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.models import AuditModel, DocumentSequence, correction_date, serialised, to_date

from .locking import lock_positions
from .models import Item, MovementType, StockMovement, Warehouse, shown_quantity


from apps.core.models import takes_back  # noqa: E402  (O354: a correction step)

def move_stock(item, source, destination, quantity, reference, occurred_at, notes,
               lot=None, from_bin=None, to_bin=None):
    """
    Take `quantity` (stocking units) off one shelf and put it on another,
    the same value at both ends. Returns (out, into).

    The one way stock moves between the company's own shelves: a transfer,
    a clearance out of inspection, components sent to a subcontractor.
    What leaving takes off is what cost_of_removing says, a total, because
    under FIFO the units span layers and under specific identification
    the batch decides; the arriving leg puts back that total, the money
    each leg moves (O269). Priced per unit and multiplied back up, three
    cases cleared at three eaches' rate turned 960 into 840; the rate is
    for reading.

    It takes both positions itself, in lock_positions' order, before it
    reads anything (review item 7): the docstring said the caller held them
    and nothing checked, and a caller that did not let a creel load and this
    move of the same doff both through. Taken again by a caller that holds
    them already, a row lock costs nothing.
    """
    with transaction.atomic():
        lock_positions([(item, source), (item, destination)])
        return _move_stock(item, source, destination, quantity, reference, occurred_at, notes,
                           lot=lot, from_bin=from_bin, to_bin=to_bin)


def _move_stock(item, source, destination, quantity, reference, occurred_at, notes,
                lot=None, from_bin=None, to_bin=None):
    from .tracking import refuse_drawing_what_is_promised

    # A batch promised to a backflushed run's creels stays where the run draws it (O276).
    refuse_drawing_what_is_promised(lot, source, quantity, action="be moved")
    leaving = item.cost_of_removing(source, quantity, lot=lot)
    rate = (leaving / quantity).quantize(Decimal("0.00000001"))
    # A move between the company's own shelves books nothing (the item's
    # inventory account is the same at both ends), so it counts on the day
    # it moved (O700).
    moved_on = to_date(occurred_at)
    out = StockMovement.objects.create(
        item=item, warehouse=source, movement_type=MovementType.TRANSFER_OUT,
        uom=item.uom, lot=lot, bin=from_bin, quantity=-quantity, unit_cost=rate,
        value=-leaving, reference=reference, occurred_at=occurred_at, booked_on=moved_on, notes=notes,
    )
    into = StockMovement.objects.create(
        item=item, warehouse=destination, movement_type=MovementType.TRANSFER_IN,
        uom=item.uom, lot=lot, bin=to_bin, quantity=quantity, unit_cost=rate,
        value=leaving, moved_from=out,
        reference=reference, occurred_at=occurred_at, booked_on=moved_on, notes=notes,
    )
    return out, into


class TransferStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    IN_TRANSIT = "in_transit", "In transit"
    RECEIVED = "received", "Received"
    CLOSED_SHORT = "closed_short", "Closed short"
    CANCELLED = "cancelled", "Cancelled"


# What a write-off raised by a transfer's short close says raised it: voided only through the transfer (O731).
TRANSFER_SHORT = "stock transfer"


class StockTransfer(AuditModel):
    """
    Stock leaving one warehouse for another.

    Two shapes, because warehouses come in two kinds. A move between
    racks on one site lands the moment it is made, so `post()` does both
    legs at once. A move between sites takes days, and during those days
    the stock is neither at the origin — it has gone — nor at the
    destination, where it has not arrived. Naming a transit warehouse
    makes it a two-step: `dispatch()` then `receive()`, and in between
    the stock sits somewhere owned, valued, and unpickable.

    Pretending the second case is the first is how a warehouse ships
    goods it does not have: the destination shows stock that is still on
    a lorry.
    """

    # The states in which its lines take no change (audit_invariants, O442); its lines are what moved.
    CLOSED_STATES = ("in_transit", "received", "closed_short", "cancelled")

    number = models.CharField(max_length=32, blank=True)
    transfer_date = models.DateField()
    from_warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, related_name="transfers_out"
    )
    to_warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, related_name="transfers_in"
    )
    transit_warehouse = models.ForeignKey(
        Warehouse, null=True, blank=True, on_delete=models.PROTECT,
        related_name="transfers_through",
        help_text="Set for a move that takes time. The stock rests here between "
                  "leaving and arriving, instead of being in two places or none.",
    )
    status = models.CharField(
        max_length=16, choices=TransferStatus.choices, default=TransferStatus.DRAFT
    )
    reference = models.CharField(max_length=64, blank=True)
    memo = models.CharField(max_length=255, blank=True)
    dispatched_at = models.DateTimeField(null=True, blank=True, editable=False)
    received_at = models.DateTimeField(null=True, blank=True, editable=False)
    cancelled_at = models.DateTimeField(null=True, blank=True, editable=False)
    write_off_waiting = models.ForeignKey(
        "StockAdjustment", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False,
        help_text="Closing short asked to write off more than one person posts alone: the draft write-off waiting "
                  "for approval. Deleted, the request is withdrawn.")

    class Meta:
        ordering = ["-transfer_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["number"], condition=~Q(number=""), name="stock_transfer_number_unique"
            ),

        ]

    def __str__(self):
        return self.number or f"Draft transfer {self.pk}"

    def is_two_step(self):
        return self.transit_warehouse_id is not None

    # Same building is allowed — shelf to shelf is a real move — so
    # "two warehouses" became "somewhere else", which is a fact about the
    # lines and not about this row. It is checked in _check_somewhere_else()
    # when the stock actually moves, where the lines exist to be read.

    # -- the outbound half ------------------------------------------------

    @serialised("status")
    def dispatch(self, occurred_at=None):
        """Take the stock off the source shelf and put it in transit."""
        if not self.is_two_step():
            raise ValidationError(
                "This transfer has no transit warehouse, so there is nothing to "
                "despatch into. Post it instead."
            )
        return self._move_out(TransferStatus.IN_TRANSIT, occurred_at)

    @serialised("status")
    def post(self, occurred_at=None):
        """Move the stock straight from one shelf to the other."""
        if self.is_two_step():
            raise ValidationError(
                "This transfer goes through a transit warehouse. Despatch it, then "
                "receive it when it arrives."
            )
        return self._move_out(TransferStatus.RECEIVED, occurred_at)

    def _move_out(self, next_status, occurred_at):
        if self.status != TransferStatus.DRAFT:
            raise ValidationError(f"This transfer is already {self.get_status_display().lower()}.")
        lines = list(self.lines.select_related("item", "uom"))
        if not lines:
            raise ValidationError("Cannot move a transfer with no lines.")

        self._check_warehouses()
        self._check_somewhere_else(lines)
        # Both ends of every line, in a fixed order. A transfer reads the
        # source shelf and then empties part of it, and two transfers the
        # other way round would otherwise deadlock.
        lock_positions(
            pair
            for line in lines
            for pair in (
                (line.item, self.from_warehouse),
                (line.item, self.to_warehouse),
                (line.item, self.transit_warehouse),
            )
        )
        self.transfer_date = to_date(self.transfer_date)
        occurred_at = occurred_at or timezone.now()
        if not self.number:
            self.number = DocumentSequence.next_for(
                "inventory.transfer", self.transfer_date,
                name="Stock Transfers", prefix="TRF-",
            )

        target = self.transit_warehouse if self.is_two_step() else self.to_warehouse
        for line in lines:
            line.move(self, self.from_warehouse, target, line.stock_quantity(), occurred_at, leg="out")

        self.status = next_status
        self.dispatched_at = occurred_at
        if next_status == TransferStatus.RECEIVED:
            self.received_at = occurred_at
        super().save(update_fields=[
            "number", "transfer_date", "status", "dispatched_at", "received_at", "updated_at",
        ])
        return self

    def _check_somewhere_else(self, lines):
        """
        A transfer has to move stock somewhere it is not already.

        Two warehouses is the usual answer; one warehouse and two bins is
        the other. What it may not be is neither, which would write a
        matched pair of movements that cancel and call it a journey.
        """
        if self.from_warehouse_id != self.to_warehouse_id:
            return
        for line in lines:
            if line.from_bin_id is None or line.from_bin_id == line.to_bin_id:
                raise ValidationError(
                    f"{line.item} would end up where it started. A transfer within "
                    f"{self.from_warehouse} has to name a different bin to move to."
                )

    def _check_warehouses(self):
        for warehouse, role in (
            (self.from_warehouse, "from"), (self.to_warehouse, "to"),
        ):
            if warehouse.holds_others_goods():
                raise ValidationError(
                    f"{warehouse} holds {warehouse.owner()}'s stock, which is "
                    f"not the company's to transfer {role}."
                )
        for warehouse in (self.from_warehouse, self.to_warehouse, self.transit_warehouse):
            if warehouse is not None and warehouse.is_out_for_repair:
                # Goods go out for repair and come back on their gate pass, which says where they are (O730).
                raise ValidationError(f"{warehouse} holds goods out for repair: they move on their gate pass, "
                                      "not on a transfer.")
        if self.from_warehouse.is_quarantine:
            raise ValidationError(
                f"{self.from_warehouse} holds goods awaiting inspection; accept them "
                "before moving them elsewhere."
            )
        if self.is_two_step() and not self.transit_warehouse.is_transit:
            raise ValidationError(
                f"{self.transit_warehouse} is not marked as a transit warehouse. Stock "
                "resting there would look pickable."
            )

    # -- the inbound half -------------------------------------------------

    @serialised("status")
    def receive(self, quantities=None, occurred_at=None):
        """
        Land the stock at its destination.

        `quantities` is {line: quantity in the line's unit} for a lorry
        that arrived with less than it left with. What is not received
        stays in transit, which is the truthful answer: it has not
        arrived and it is not lost.
        """
        if self.status != TransferStatus.IN_TRANSIT:
            raise ValidationError("Only a transfer in transit can be received.")
        occurred_at = occurred_at or timezone.now()
        selected = self._receipt_selection(quantities)
        # What arrives is no longer short: a write-off waiting for approval of it is withdrawn.
        self._withdraw_write_off()
        lock_positions(
            pair
            for line, _quantity in selected
            for pair in (
                (line.item, self.transit_warehouse),
                (line.item, self.to_warehouse),
            )
        )
        for line, quantity in selected:
            line.move(
                self, self.transit_warehouse, self.to_warehouse, quantity, occurred_at,
                leg="in",
            )
        if all(line.quantity_outstanding() <= 0 for line in self.lines.all()):
            self.status = TransferStatus.RECEIVED
            self.received_at = occurred_at
            super().save(update_fields=["status", "received_at", "updated_at"])
        return selected

    def _receipt_selection(self, quantities):
        lines = list(self.lines.select_related("item", "uom"))
        if quantities is None:
            selected = [
                (line, line.quantity_outstanding()) for line in lines
                if line.quantity_outstanding() > 0
            ]
            if not selected:
                raise ValidationError("Every line on this transfer has already arrived.")
            return selected

        selected = []
        for line, quantity in quantities.items():
            quantity = Decimal(quantity)
            if quantity <= 0:
                continue
            if line.transfer_id != self.pk:
                raise ValidationError("That line belongs to a different transfer.")
            outstanding = line.quantity_outstanding()
            if quantity > outstanding:
                raise ValidationError(
                    f"Only {outstanding} {line.item.uom} of {line.item} is still in "
                    f"transit; cannot receive {quantity}."
                )
            selected.append((line, quantity))
        if not selected:
            raise ValidationError("Nothing to receive.")
        return selected

    # -- received short --------------------------------------------------

    @serialised("status")
    def close_short(self, reason, note="", on_date=None, by=None):
        """
        A lorry that arrived with less than it left with, and the rest is not coming (O731): what is still in
        transit is written off the transit warehouse under `reason` (an adjustment reason), at what that shelf holds
        it at (cost_of_removing), in one adjustment the transfer raised, and the transfer is closed. What did arrive
        stands. The reverse is reopen_short().
        """
        from .adjustments import raise_write_off

        if by is None or not by.has_perm("inventory.add_stockadjustment"):
            raise ValidationError("Closing a transfer short writes stock off: it is for somebody who may.")
        if self.status != TransferStatus.IN_TRANSIT:
            raise ValidationError(f"{self} is {self.get_status_display().lower()}; only a transfer in transit is "
                                  "closed short.")
        if not (note or "").strip():
            raise ValidationError({"note": "Say what happened to what did not arrive."})
        if reason is None or not reason.is_active or not reason.permits(Decimal("-1")):
            raise ValidationError({"reason": "Say which adjustment reason writes the shortage off."})
        day = correction_date(on_date, to_date(self.dispatched_at), f"{self} is not closed short on",
                              "it was despatched")
        lines = [(line, line.quantity_outstanding()) for line in self.lines.select_related("item", "lot")]
        lines = [(line, short) for line, short in lines if short > 0]
        if not lines:
            raise ValidationError(f"Everything on {self} has arrived.")
        lock_positions((line.item, self.transit_warehouse) for line, _ in lines)
        # Above the company's limit the write-off waits for somebody who may approve it, other than `by` (g105):
        # it is kept as a draft, the transfer stays in transit, and closing short again once it is approved posts
        # it. The draft deleted, or anything more received, withdraws the request.
        adjustment = raise_write_off(TRANSFER_SHORT, self.transit_warehouse, reason, day,
                                     f"Short on {self.number}: {note.strip()}", lines, by,
                                     waiting=self.write_off_waiting)
        if not adjustment.posted:
            self.write_off_waiting = adjustment
            super().save(update_fields=["write_off_waiting", "updated_at"])
            return None
        closed = StockTransferShortClose.objects.create(transfer=self, adjustment=adjustment, reason=reason,
                                                        closed_on=day, note=note.strip()[:255], closed_by=by)
        self.status, self.write_off_waiting = TransferStatus.CLOSED_SHORT, None
        super().save(update_fields=["status", "write_off_waiting", "updated_at"])
        return closed

    def _withdraw_write_off(self):
        """A short close waiting for approval, withdrawn: what it would write off has changed or gone."""
        waiting = self.write_off_waiting
        if waiting is not None:
            self.write_off_waiting = None
            super().save(update_fields=["write_off_waiting", "updated_at"])
            if not waiting.posted:
                waiting.delete()

    @serialised("status")
    @takes_back
    def reopen_short(self, reason="", on_date=None, by=None):
        """The reverse of close_short: the rest turned up. Its write-off is voided and the transfer is in transit."""
        if by is None or not by.has_perm("inventory.add_stockadjustment"):
            raise ValidationError("Reopening a transfer closed short is for somebody who may write stock off.")
        if self.status != TransferStatus.CLOSED_SHORT:
            raise ValidationError(f"{self} is {self.get_status_display().lower()}, not closed short.")
        if not (reason or "").strip():
            raise ValidationError({"reason": "Say why the transfer is reopened."})
        closed = self.short_closes.filter(reopened_at__isnull=True).get()
        closed.adjustment.void(on_date=on_date, memo=f"{self.number} reopened: {reason.strip()}"[:255],
                               through=TRANSFER_SHORT)
        closed.reopened_at = timezone.now()
        closed.reopened_reason = reason.strip()[:255]
        closed.save(update_fields=["reopened_at", "reopened_reason", "updated_at"])
        self.status = TransferStatus.IN_TRANSIT
        super().save(update_fields=["status", "updated_at"])
        return closed

    # -- the reverse path -------------------------------------------------

    @serialised("status")
    @takes_back
    def cancel(self, occurred_at=None, memo=""):
        """
        Undo the transfer, putting every unit back where it came from.

        Written in the same sitting as the forward path. A transfer that
        can only go forwards leaves stock stranded in transit the first
        time a lorry turns round, and the only way out is a hand-written
        adjustment that nothing ties back to the move it is correcting.
        """
        if self.status == TransferStatus.CANCELLED:
            raise ValidationError("This transfer has already been cancelled.")
        if self.status == TransferStatus.DRAFT:
            raise ValidationError("A draft transfer has moved nothing; delete it instead.")
        if self.status == TransferStatus.CLOSED_SHORT:
            # What was written off is not in transit to send back (O731).
            raise ValidationError(f"{self} was closed short; reopen it before cancelling it.")

        occurred_at = occurred_at or timezone.now()
        label = memo or f"Cancellation of transfer {self.number}"
        self._withdraw_write_off()
        lock_positions(
            pair
            for line in self.lines.select_related("item")
            for pair in (
                (line.item, self.from_warehouse),
                (line.item, self.to_warehouse),
                (line.item, self.transit_warehouse),
            )
        )
        for line in self.lines.select_related("item", "uom"):
            line.unwind(self, occurred_at, label)
        self.status = TransferStatus.CANCELLED
        self.cancelled_at = occurred_at
        super().save(update_fields=["status", "cancelled_at", "updated_at"])
        return self

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            previous = StockTransfer.objects.filter(pk=self.pk).first()
            if previous is not None and previous.status != TransferStatus.DRAFT:
                raise ValidationError(
                    "Cannot modify a transfer that has already moved stock. Cancel it "
                    "and raise another."
                )
        super().save(*args, **kwargs)


class StockTransferLine(AuditModel):
    transfer = models.ForeignKey(StockTransfer, related_name="lines", on_delete=models.CASCADE)
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="transfer_lines")
    uom = models.ForeignKey(
        "core.UnitOfMeasure", on_delete=models.PROTECT, related_name="+",
        help_text="The unit this line is written in.",
    )
    lot = models.ForeignKey(
        "Lot", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Which batch is moving. Required when the item is tracked — a "
                  "transfer that cannot say which batch left has broken the trail.",
    )
    from_bin = models.ForeignKey(
        "StorageBin", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Which shelf it is coming off.",
    )
    to_bin = models.ForeignKey(
        "StorageBin", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Which shelf it is going on. On a two-step transfer this is where "
                  "it lands at the far end, not where it rests in transit.",
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=4)
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                check=Q(quantity__gt=0), name="transfer_line_quantity_positive"
            ),
            models.UniqueConstraint(
                fields=["transfer", "item"], condition=Q(lot__isnull=True),
                name="one_transfer_line_per_untracked_item",
            ),
            models.UniqueConstraint(
                fields=["transfer", "item", "lot"], condition=Q(lot__isnull=False),
                name="one_transfer_line_per_item_lot",
            ),
        ]

    def __str__(self):
        return f"{self.quantity} {self.uom} {self.item.sku}"

    def stock_quantity(self):
        return self.item.to_stock_quantity(self.quantity, self.uom)

    def quantity_dispatched(self):
        return self._leg_total("out")

    def quantity_received(self):
        return self._leg_total("in")

    def quantity_outstanding(self):
        """Still in transit: sent and not yet arrived."""
        return self.quantity_dispatched() - self.quantity_received()

    def _leg_total(self, leg):
        """
        Signed sum of the hops on one leg.

        A reversing step carries the leg it undoes and a negative
        quantity, so cancelling a despatch takes the despatch back out of
        the total rather than adding to the opposite one — which would
        read as twenty units in transit after ten went nowhere.
        """
        total = Decimal("0")
        for step in self.steps.filter(leg=leg):
            total += step.quantity
        return total

    @transaction.atomic
    def move(self, transfer, source, destination, quantity, occurred_at, leg):
        """
        One hop: out of `source` and into `destination`, same value both
        ends.

        The despatching movement takes what cost_of_removing says, and the
        receiving one puts back exactly that money (move_stock).
        """
        item = self.item
        if not item.track_inventory:
            raise ValidationError(f"{item} is not stocked, so there is nothing to move.")

        # Held before the shelf is read, not only inside move_stock (review item 7): the posting paths
        # that call this hold them already, and a second take of a row lock is free.
        lock_positions([(item, source), (item, destination)])
        from_bin, to_bin = self._bins_for(transfer, source, destination)
        on_hand = (
            from_bin.on_hand(item) if from_bin is not None
            else (
                self.lot.on_hand_at(source) if self.lot_id is not None
                else item.on_hand_at(source)
            )
        )
        if quantity > on_hand and not source.allow_negative_stock:
            raise ValidationError(
                f"Only {shown_quantity(on_hand)} {item.uom} of "
                f"{self.lot.code if self.lot_id else item} at {source}; "
                f"cannot move {shown_quantity(quantity)}."
            )

        out, into = move_stock(
            item, source, destination, quantity, lot=self.lot,
            from_bin=from_bin, to_bin=to_bin, reference=transfer.number,
            occurred_at=occurred_at,
            notes=f"Transfer {transfer.number}: {source.code} to {destination.code}",
        )
        return StockTransferStep.objects.create(
            line=self, leg=leg, quantity=quantity,
            source=source, destination=destination,
            out_movement=out, in_movement=into, occurred_at=occurred_at,
        )

    def _bins_for(self, transfer, source, destination):
        """
        Which shelf each end of this hop uses.

        A transit warehouse has no bin of its own on this line: the
        stock is on a lorry, and `to_bin` describes where it lands at the
        far end, not where it rests on the way.
        """
        from_bin = self.from_bin if source.pk == transfer.from_warehouse_id else None
        to_bin = self.to_bin if destination.pk == transfer.to_warehouse_id else None
        return from_bin, to_bin

    @transaction.atomic
    def unwind(self, transfer, occurred_at, label):
        """Reverse every step this line made, latest first."""
        undone = []
        # Original hops only, and only ones not already sent back. Latest
        # first, so a partial receipt is returned to transit before the
        # transit leg is returned to the origin.
        steps = list(
            self.steps.filter(reversed_step__isnull=True, reverses__isnull=True)
            .order_by("-id")
        )
        for step in steps:
            undone.append(step.reverse(self, occurred_at, label))
        return undone

    def locked_before_it(self):
        """The transfers it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        from apps.core.models import documents_it_answers_to

        return documents_it_answers_to(self, "transfer")

    @staticmethod
    def _moved(transfer):
        return transfer.status != TransferStatus.DRAFT

    @transaction.atomic
    def save(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        # Shared rule B (O435): the transfer it leaves and the one it joins, both held before either is read.
        # Read unheld, a line raised to 50 as its transfer dispatched 30 said 50 on a transfer that moved 30.
        answer_to_its_document(self, "transfer", "Cannot modify a line on a transfer that has already moved stock.",
                               fixed=self._moved)
        if self.uom_id is None and self.item_id:
            self.uom = self.item.uom
        if self.item_id and self.uom_id:
            self.item.check_uom(self.uom)
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        answer_to_its_document(self, "transfer", "Cannot delete a line on a transfer that has already moved stock.",
                               fixed=self._moved)
        super().delete(*args, **kwargs)


class StockTransferStep(AuditModel):
    """
    One hop actually made, and the two movements that made it.

    Recorded rather than recomputed. How much is still in transit is the
    difference between the hops out and the hops in, and a partial
    receipt followed by a cancellation has to put back what each hop
    moved — not what the line says it intended to move.
    """

    line = models.ForeignKey(StockTransferLine, related_name="steps", on_delete=models.CASCADE)
    leg = models.CharField(
        max_length=8,
        choices=(("out", "Out"), ("in", "In")),
        help_text="'out' left the origin, 'in' arrived at the destination.",
    )
    quantity = models.DecimalField(
        max_digits=18, decimal_places=4, help_text="In the item's stocking unit."
    )
    source = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="+")
    destination = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="+")
    out_movement = models.ForeignKey(
        StockMovement, on_delete=models.PROTECT, related_name="+", editable=False
    )
    in_movement = models.ForeignKey(
        StockMovement, on_delete=models.PROTECT, related_name="+", editable=False
    )
    reversed_step = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reverses",
        editable=False,
        help_text="On a reversing step, the step it undid.",
    )
    occurred_at = models.DateTimeField()

    # Kept as moved (O639): nothing is written to a hop after it is made; one is reversed by a hop back the
    # other way (reverse), which names it.
    WRITTEN_AFTER = ()
    CORRECTED_BY = "reversed by a hop back the other way"

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.leg} {self.quantity} {self.source.code}->{self.destination.code}"

    @transaction.atomic
    @takes_back
    def reverse(self, line, occurred_at, label):
        """
        Send this hop back the way it came, at the value it carried.

        Not at today's average: the destination's average after other
        receipts is a different number. Both legs move the money the hop
        carried, so the two hops cancel to nothing.
        """
        item = line.item
        # What the hop carried: its arrival's money (O269).
        moved_value = self.in_movement.value
        on_hand = (
            line.lot.on_hand_at(self.destination) if line.lot_id is not None
            else item.on_hand_at(self.destination)
        )
        if self.quantity > on_hand and not self.destination.allow_negative_stock:
            raise ValidationError(
                f"Only {shown_quantity(on_hand)} {item.uom} of {item} remains at {self.destination}; "
                f"cannot send back {shown_quantity(self.quantity)}."
            )
        from .tracking import refuse_drawing_what_is_promised

        # Sent back from a shelf where a backflushed run's creels may hold it now (O276).
        refuse_drawing_what_is_promised(line.lot, self.destination, self.quantity, action="be sent back")
        # Each leg moves exactly what the hop carried, whatever the
        # destination's average is now: the two hops cancel to nothing
        # rather than revaluing stock every time a lorry turns round.
        unit_cost = (moved_value / self.quantity).quantize(Decimal("0.00000001"))
        # Back the way it came, shelf included: the out movement's bin is
        # where this hop put the stock, and the in movement's is where it
        # took it from.
        out = StockMovement.objects.create(
            item=item, warehouse=self.destination, movement_type=MovementType.TRANSFER_OUT,
            uom=item.uom, lot=line.lot, bin=self.in_movement.bin,
            quantity=-self.quantity, unit_cost=unit_cost, value=-moved_value,
            reference=line.transfer.number, occurred_at=occurred_at, booked_on=to_date(occurred_at),
            notes=label,
        )
        into = StockMovement.objects.create(
            item=item, warehouse=self.source, movement_type=MovementType.TRANSFER_IN,
            uom=item.uom, lot=line.lot, bin=self.out_movement.bin,
            quantity=self.quantity, unit_cost=unit_cost, value=moved_value, moved_from=out,
            reference=line.transfer.number, occurred_at=occurred_at, booked_on=to_date(occurred_at),
            notes=label,
        )
        return StockTransferStep.objects.create(
            line=line, leg=self.leg,
            quantity=-self.quantity,
            source=self.destination, destination=self.source,
            out_movement=out, in_movement=into,
            reversed_step=self, occurred_at=occurred_at,
        )


class StockTransferShortClose(AuditModel):
    """
    A transfer closed short (O731), and the write-off of what never arrived. Reopened (the rest turned up), its
    write-off is voided; closed short again, it has a second row, so each close stays readable.
    """

    transfer = models.ForeignKey(StockTransfer, on_delete=models.PROTECT, related_name="short_closes")
    adjustment = models.ForeignKey("StockAdjustment", on_delete=models.PROTECT, related_name="+")
    reason = models.ForeignKey("AdjustmentReason", on_delete=models.PROTECT, related_name="+")
    closed_on = models.DateField()
    note = models.CharField(max_length=255)
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    reopened_at = models.DateTimeField(null=True, blank=True)
    reopened_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [models.UniqueConstraint(fields=["transfer"], condition=Q(reopened_at__isnull=True),
                                               name="one_standing_short_close_per_transfer")]

    def __str__(self):
        return f"{self.transfer} closed short {self.closed_on}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            if set(kwargs.get("update_fields") or ()) != {"reopened_at", "reopened_reason", "updated_at"}:
                raise ValidationError("A short close stands as written; reopen the transfer if the rest arrived.")
            if StockTransferShortClose.objects.filter(pk=self.pk, reopened_at__isnull=False).exists():
                raise ValidationError("That short close was reopened already.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A short close stands as written; reopen the transfer if the rest arrived.")
