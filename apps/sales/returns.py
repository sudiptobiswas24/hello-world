"""
A customer return inspected (O721). Goods a customer sends back wait in a bay nobody picks from
(Delivery.create_return: `into`, or the inspection area of the warehouse they left), saying why they came back.
Somebody who may inspects each line: what is fit is moved onto a shelf (the one it left, by default) and can be
picked again; what is not stays in the bay as rejected, for the stores to write off with a stock adjustment. An
inspection is undone by moving the accepted goods back into the bay, which frees the line to be inspected again;
it is never edited or deleted.
"""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from apps.core.models import AuditModel, lock_rows


def _shown(quantity):
    return format(Decimal(quantity).normalize(), "f")


class ReturnInspection(AuditModel):
    return_line = models.ForeignKey("sales.DeliveryLine", on_delete=models.PROTECT, related_name="inspections",
                                    editable=False)
    accepted = models.DecimalField(max_digits=18, decimal_places=4, editable=False,
                                   help_text="Found fit, in the line's unit: moved onto a shelf.")
    rejected = models.DecimalField(max_digits=18, decimal_places=4, editable=False,
                                   help_text="Found unfit, in the line's unit: left in the bay to be written off.")
    accepted_to = models.ForeignKey("inventory.Warehouse", null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+", editable=False)
    inspected_on = models.DateField(editable=False)
    inspected_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT,
                                     related_name="+", editable=False)
    note = models.CharField(max_length=255, blank=True, editable=False)
    # What the acceptance moved onto the shelf, leg by leg: what an undo takes back (a fact, never recomputed).
    moved = models.ManyToManyField("inventory.StockMovement", related_name="+", editable=False)
    undone_at = models.DateTimeField(null=True, blank=True, editable=False)
    undone_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="+", editable=False)
    undone_reason = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ["-pk"]

    def __str__(self):
        return f"Inspection of {self.return_line.order_line.label()} on {self.return_line.delivery.number}"

    def delete(self, *args, **kwargs):
        raise ValidationError("An inspection stays on the return; undo it instead.")

    @classmethod
    @transaction.atomic
    def inspect(cls, return_line, accepted, rejected, to=None, note="", by=None):
        """`return_line` looked at: `accepted` moved from its bay to `to` (the shelf it left, by default)."""
        from apps.inventory.transfers import move_stock

        from .models import DeliveryLine

        if by is None or not by.has_perm("sales.add_returninspection"):
            raise ValidationError("Inspecting returned goods is for somebody who may.")
        lock_rows(return_line, refresh=False)
        line = DeliveryLine.objects.select_related("delivery", "warehouse", "order_line__item", "order_line__uom",
                                                   "reverses_line__warehouse").get(pk=return_line.pk)
        bay, delivery = line.warehouse, line.delivery
        if not delivery.is_return() or not delivery.posted or not bay.nobody_picks_from():
            raise ValidationError("Only goods taken back into a bay nobody picks from wait for inspection.")
        if line.inspections.filter(undone_at__isnull=True).exists():
            raise ValidationError(f"{line.order_line.label()} on {delivery.number} is inspected already: undo that "
                                  "first.")
        accepted, rejected = Decimal(str(accepted or 0)), Decimal(str(rejected or 0))
        if accepted < 0 or rejected < 0 or accepted + rejected != line.quantity_shipped:
            raise ValidationError(
                f"{_shown(line.quantity_shipped)} of {line.order_line.label()} came back: say how much of it is "
                f"fit and how much is not, the two making {_shown(line.quantity_shipped)}.")
        first = line.reverses_line
        destination = to or (first.warehouse if first else None)
        if accepted and (destination is None or not destination.is_active or destination.nobody_picks_from()):
            raise ValidationError({"to": [f"{destination or 'Nowhere'} is not a shelf goods can be picked from."]})
        allocations = list(line.allocations.select_related("lot").order_by("pk"))
        whole = accepted == line.quantity_shipped
        if accepted and not whole and len({row.lot_id for row in allocations}) > 1:
            raise ValidationError(f"{line.order_line.label()} came back in more than one batch: accept or reject "
                                  "it whole, or take the batches back on separate returns.")
        item = line.order_line.item
        in_stock = item.to_stock_quantity(accepted, line.order_line.uom) if accepted else Decimal("0")
        inspection = cls.objects.create(
            return_line=line, accepted=accepted, rejected=rejected, accepted_to=destination if accepted else None,
            inspected_on=timezone.localdate(), inspected_by=by, note=(note or "").strip()[:255])
        moved, left, now = [], in_stock, timezone.now()
        for row in allocations if allocations else [None]:
            if left <= 0:
                break
            quantity = min(left, row.quantity) if row is not None else left
            to_bin = first.bin if first and first.bin_id and destination.pk == first.warehouse_id else None
            _out, into = move_stock(item, bay, destination, quantity, reference=delivery.number, occurred_at=now,
                                    notes=f"Inspected and found fit on {delivery.number}"[:255],
                                    lot=row.lot if row is not None else None, to_bin=to_bin)
            moved.extend([_out, into])
            left -= quantity
        inspection.moved.set(moved)
        return inspection

    @transaction.atomic
    def undo(self, reason, by=None):
        """The acceptance taken back: what it moved onto the shelf goes back into the bay, and the line waits again."""
        from apps.inventory.locking import lock_positions
        from apps.inventory.models import MovementType
        from apps.inventory.transfers import move_stock

        if by is None or not by.has_perm("sales.change_returninspection"):
            raise ValidationError("Undoing an inspection is for somebody who may.")
        lock_rows(self, refresh=False)
        inspection = ReturnInspection.objects.select_related("return_line__warehouse", "return_line__delivery",
                                                             "return_line__order_line__item").get(pk=self.pk)
        if inspection.undone_at is not None:
            raise ValidationError("That inspection is undone already.")
        said = " ".join((reason or "").split())
        if not said:
            raise ValidationError({"reason": ["Say why the inspection is undone."]})
        line, bay = inspection.return_line, inspection.return_line.warehouse
        arrived = list(inspection.moved.filter(movement_type=MovementType.TRANSFER_IN).select_related("lot", "bin",
                                                                                                         "warehouse"))
        item = line.order_line.item
        if arrived:
            lock_positions([(item, bay)] + [(item, leg.warehouse) for leg in arrived])
            for leg in arrived:
                here = leg.lot.on_hand_at(leg.warehouse) if leg.lot_id else item.on_hand_at(leg.warehouse)
                place = f"at {leg.warehouse}"
                if leg.bin_id:
                    # And in the bin they were put in, as a transfer asks it: move_stock asks no bin, and the
                    # warehouse alone let a bin emptied since be taken below nothing.
                    here, place = min(here, leg.bin.on_hand(item)), f"in {leg.bin}"
                if here < leg.quantity:
                    raise ValidationError(
                        f"Only {_shown(here)} of {line.order_line.label()} is {place} now; the "
                        f"{_shown(leg.quantity)} found fit cannot go back into {bay}.")
            now = timezone.now()
            for leg in arrived:
                move_stock(item, leg.warehouse, bay, leg.quantity, reference=line.delivery.number, occurred_at=now,
                           notes=f"Inspection undone on {line.delivery.number}"[:255], lot=leg.lot, from_bin=leg.bin)
        inspection.undone_at, inspection.undone_by, inspection.undone_reason = timezone.now(), by, said[:255]
        super(ReturnInspection, inspection).save(update_fields=["undone_at", "undone_by", "undone_reason",
                                                                "updated_at"])
        return inspection
