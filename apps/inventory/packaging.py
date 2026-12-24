"""
Returnable packaging: jumbo bags, pallets and cores that go out with goods and are owed back.

A woven-sack plant ships bales on pallets and fabric on cores, and its polymer arrives in a supplier's jumbo bags
on the supplier's pallets. None of it is sold. What matters is who holds whose, and how many: a customer holding
forty of our pallets is forty pallets the plant is short of, and a supplier's bags we still hold are bags we owe.

Two sides, kept apart because they are different things that share a name:
- ours with a party: sent (out on a delivery), back (returned by them);
- theirs with us: received (in on a receipt), returned (sent back to them).

A balance is never stored (derived, not stored): it is the sum of the movements still standing, per party and
packaging. A movement is never edited: a wrong one is cancelled, and cancelling is refused where it would leave a
party holding less than nothing, or where a later movement has already drawn on it (the reverse runs in the
order the forward ran).

The deposit is optional. A packaging type may carry one per unit; an increase (sent, received) records the rate
at that moment on the movement, a fact kept (mistake 4: never recomputed from today's rate). A decrease (back,
returned) refunds the earliest standing units' deposits first, and records what it refunded. What is held on
deposit for a party is the sum of those recorded amounts. Money is not posted here: billing a deposit is the
invoice's, and is a hook for sales (and purchasing for a supplier's).

Deliveries and receipts live in sales and purchasing, which inventory may not import. They record their
packaging with `record_for_document()` (one call after their own posting, inside its transaction), and take it
back with `cancel_for_document()` when the delivery or receipt is reversed.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.models import (AuditModel, DocumentSequence, day_that_has_come, lock_rows, numbered_in_one_transaction,
                              serialised, takes_back, to_date)

PLACES = Decimal("0.01")


class PackagingType(AuditModel):
    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=120)
    deposit_per_unit = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0"),
        help_text="Charged per unit sent out, and refunded as it comes back. Zero: no deposit. A change applies "
                  "to movements from then on; each movement keeps the rate it was made at.")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]
        constraints = [models.CheckConstraint(check=Q(deposit_per_unit__gte=0),
                                              name="packaging_deposit_not_negative")]

    def __str__(self):
        return f"{self.code} {self.name}"

    def delete(self, *args, **kwargs):
        if self.movements.exists():
            raise ValidationError(f"{self.code} has movements; mark it inactive instead.")
        return super().delete(*args, **kwargs)


class PackagingDirection(models.TextChoices):
    SENT = "sent", "Ours sent to them"
    BACK = "back", "Ours back from them"
    RECEIVED = "received", "Theirs received"
    RETURNED = "returned", "Theirs sent back"


# Which side each direction moves, and which way: +1 adds to what is held on that side.
SIDE = {
    PackagingDirection.SENT: ("ours", 1),
    PackagingDirection.BACK: ("ours", -1),
    PackagingDirection.RECEIVED: ("theirs", 1),
    PackagingDirection.RETURNED: ("theirs", -1),
}
# The reverse of each direction, for the document hooks' wording.
OPPOSITE = {
    PackagingDirection.SENT: PackagingDirection.BACK,
    PackagingDirection.RECEIVED: PackagingDirection.RETURNED,
}


def standing(packaging, party, side):
    """The movements of one side still standing, oldest first."""
    directions = [direction for direction, (which, _sign) in SIDE.items() if which == side]
    return PackagingMovement.objects.filter(packaging=packaging, party=party, direction__in=directions,
                                            cancelled_at__isnull=True).order_by("moved_on", "pk")


def held(packaging, party, side, excluding=None):
    """How many of one side a party holds now (ours with them) or we hold (theirs with us)."""
    total = 0
    for movement in standing(packaging, party, side):
        if excluding is not None and movement.pk == excluding:
            continue
        total += SIDE[movement.direction][1] * movement.quantity
    return total


def refund_for(packaging, party, side, quantity, excluding=None):
    """
    What a decrease of `quantity` refunds: the earliest standing units' deposits first. Replayed from the
    movements, each increase at the rate it recorded, each decrease taking units off the front.
    """
    layers = []  # [units, rate]
    for movement in standing(packaging, party, side):
        if excluding is not None and movement.pk == excluding:
            continue
        if SIDE[movement.direction][1] > 0:
            layers.append([movement.quantity, movement.deposit_rate])
            continue
        left = movement.quantity
        while left and layers:
            take = min(left, layers[0][0])
            layers[0][0] -= take
            left -= take
            if not layers[0][0]:
                layers.pop(0)
    refund, left = Decimal("0"), quantity
    for units, rate in layers:
        take = min(left, units)
        refund += rate * take
        left -= take
        if not left:
            break
    return refund.quantize(PLACES)


class PackagingMovement(AuditModel):
    """One movement of returnable packaging between the plant and a party. Stands as made; cancelled, not edited."""

    number = models.CharField(max_length=32, blank=True, editable=False)
    packaging = models.ForeignKey(PackagingType, on_delete=models.PROTECT, related_name="movements")
    party = models.ForeignKey("core.Party", on_delete=models.PROTECT, related_name="packaging_movements")
    direction = models.CharField(max_length=12, choices=PackagingDirection.choices)
    quantity = models.PositiveIntegerField()
    moved_on = models.DateField()
    document = models.CharField(max_length=64, blank=True,
                                help_text="The delivery or receipt it went out or came in with, by number.")
    deposit_rate = models.DecimalField(
        max_digits=12, decimal_places=2, null=True, blank=True,
        help_text="Sent or received: the deposit per unit charged, kept as it was then. Blank takes the "
                  "packaging's. Back or returned: left blank; the refund is worked from what is standing.")
    deposit_amount = models.DecimalField(
        max_digits=14, decimal_places=2, default=Decimal("0"), editable=False,
        help_text="Signed: the deposit this movement charged (+) or refunded (-), recorded as it was made.")
    note = models.CharField(max_length=255, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True, editable=False)
    cancel_reason = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ["-moved_on", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["number"], condition=~Q(number=""),
                                    name="packaging_movement_number_unique"),
            models.CheckConstraint(check=Q(quantity__gt=0), name="packaging_movement_quantity_positive"),
        ]

    def __str__(self):
        return self.number or f"Packaging movement {self.pk}"

    def side(self):
        return SIDE[self.direction][0]

    def signed(self):
        return SIDE[self.direction][1] * self.quantity

    @numbered_in_one_transaction
    def save(self, *args, **kwargs):
        if not self._state.adding:
            if set(kwargs.get("update_fields") or ()) != {"cancelled_at", "cancel_reason", "updated_at"}:
                raise ValidationError("A packaging movement stands as made; cancel it if it was wrong.")
            if PackagingMovement.objects.filter(pk=self.pk, cancelled_at__isnull=False).exists():
                raise ValidationError(f"{self} is cancelled already.")
            return super().save(*args, **kwargs)
        with transaction.atomic():
            self._decide()
            self.number = DocumentSequence.next_for("inventory.packaging_movement", to_date(self.moved_on),
                                                    name="Returnable packaging movements", prefix="PKG-")
            return super().save(*args, **kwargs)

    def _decide(self):
        """Asked as it is made, under the packaging's lock: what the party holds, and the deposit it moves."""
        if self.direction not in SIDE:
            raise ValidationError({"direction": "Sent, back, received or returned."})
        if not self.quantity or self.quantity <= 0:
            raise ValidationError({"quantity": "Say how many."})
        self.moved_on = day_that_has_come(self.moved_on or timezone.localdate(), "A packaging movement is not dated")
        packaging = PackagingType(pk=self.packaging_id)
        lock_rows(packaging)
        side, sign = SIDE[self.direction]
        last = standing(packaging, self.party_id, side).last()
        if last is not None and self.moved_on < last.moved_on:
            # Kept in the order it happened, so the deposit's replay (earliest first) reads them as they were.
            raise ValidationError({"moved_on": f"{last} moved {packaging.code} with {self.party.name} on "
                                               f"{last.moved_on}; a later movement is not dated before it."})
        if sign > 0:
            if not packaging.is_active:
                raise ValidationError({"packaging": f"{packaging.code} is no longer in use."})
            if self.deposit_rate is None:
                self.deposit_rate = packaging.deposit_per_unit
            if self.deposit_rate < 0:
                raise ValidationError({"deposit_rate": "A deposit is not negative."})
            self.deposit_amount = (self.deposit_rate * self.quantity).quantize(PLACES)
            return
        if self.deposit_rate is not None:
            raise ValidationError({"deposit_rate": "What comes back refunds what was charged for it; it takes no "
                                                   "rate of its own."})
        now = held(packaging, self.party_id, side)
        if self.quantity > now:
            whose = (f"{self.party.name} holds {now} of our {packaging.code}" if side == "ours"
                     else f"We hold {now} of {self.party.name}'s {packaging.code}")
            raise ValidationError({"quantity": f"{whose}; {self.quantity} cannot come back."})
        self.deposit_amount = -refund_for(packaging, self.party_id, side, self.quantity)

    @serialised("cancelled_at")
    @takes_back
    def cancel(self, reason=""):
        """
        A movement made in error, cancelled and kept. Nothing is cancelled while a later decrease stands on its
        side (cancel that first: the reverse runs in the order the forward ran): a decrease recorded its refund by
        replaying every earlier movement, earliest units first, and without one of them the replay values what is
        left at another mix, refunding more, or less, than was charged. An increase is not cancelled where it would
        leave less than nothing held. A decrease cancelled puts back what it took.
        """
        if self.cancelled_at is not None:
            raise ValidationError(f"{self} is cancelled already.")
        if not (reason or "").strip():
            raise ValidationError({"reason": "Say why it is cancelled."})
        packaging = PackagingType(pk=self.packaging_id)
        lock_rows(packaging)
        side, sign = SIDE[self.direction]
        decrease = OPPOSITE[self.direction] if sign > 0 else self.direction
        later = standing(packaging, self.party_id, side).filter(direction=decrease).filter(
            Q(moved_on__gt=self.moved_on) | Q(moved_on=self.moved_on, pk__gt=self.pk)).first()
        if later is not None:
            raise ValidationError(f"{later} took {packaging.code} back after {self}; cancel it first.")
        if sign > 0:
            if held(packaging, self.party_id, side, excluding=self.pk) < 0:
                raise ValidationError(f"Without {self}, less than nothing would be held: cancel what came back "
                                      "against it first.")
        self.cancelled_at = timezone.now()
        self.cancel_reason = reason.strip()[:255]
        # Who cancelled it is the edit log's (apps/core/history.py), as for every change.
        self.save(update_fields=["cancelled_at", "cancel_reason", "updated_at"])
        return self

    def delete(self, *args, **kwargs):
        raise ValidationError("A packaging movement stands as made; cancel it if it was wrong.")


def record_for_document(party, document, rows, direction, moved_on=None, note=""):
    """
    The hook for a delivery (direction "sent", or "back" for a customer's return) and a goods receipt
    ("received", or "returned" for a return to the vendor): `rows` is [(packaging, quantity)]. Called after the
    document's own posting, inside its transaction, so the two stand or fall together. Returns the movements.
    """
    if not document:
        raise ValidationError("Name the document the packaging moved with.")
    made = []
    with transaction.atomic():
        for packaging, quantity in sorted(rows, key=lambda row: row[0].pk):
            if quantity:
                made.append(PackagingMovement.objects.create(
                    packaging=packaging, party=party, direction=direction, quantity=quantity,
                    moved_on=moved_on or timezone.localdate(), document=document, note=note[:255]))
    return made


def cancel_for_document(document, reason):
    """The reverse hook: the delivery or receipt was reversed; what moved with it is cancelled, newest first."""
    with transaction.atomic():
        for movement in PackagingMovement.objects.filter(document=document, cancelled_at__isnull=True).order_by("-pk"):
            movement.cancel(reason=reason)


def balances(party=None, packaging=None):
    """
    Per party and packaging: ours they hold, theirs we hold, and the deposit standing on each side. Replayed
    from the movements still standing, never stored.
    """
    rows = {}
    movements = PackagingMovement.objects.filter(cancelled_at__isnull=True).select_related("party", "packaging")
    if party is not None:
        movements = movements.filter(party=party)
    if packaging is not None:
        movements = movements.filter(packaging=packaging)
    for movement in movements.order_by("party_id", "packaging_id", "pk"):
        key = (movement.party_id, movement.packaging_id)
        row = rows.setdefault(key, {
            "party": movement.party_id, "party_name": movement.party.name,
            "packaging": movement.packaging_id, "packaging_code": movement.packaging.code,
            "packaging_name": movement.packaging.name,
            "ours_with_them": 0, "theirs_with_us": 0,
            "deposit_ours": Decimal("0.00"), "deposit_theirs": Decimal("0.00"), "last_moved_on": None})
        side = movement.side()
        row["ours_with_them" if side == "ours" else "theirs_with_us"] += movement.signed()
        row["deposit_ours" if side == "ours" else "deposit_theirs"] += movement.deposit_amount
        if row["last_moved_on"] is None or movement.moved_on > row["last_moved_on"]:
            row["last_moved_on"] = movement.moved_on
    return [row for row in rows.values() if row["ours_with_them"] or row["theirs_with_us"]
            or row["deposit_ours"] or row["deposit_theirs"]]
