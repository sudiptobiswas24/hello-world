"""
The gate: which vehicle came in, when it left, what it carried and what it weighed (L17, L18).

Polymer arrives and sacks leave by truck. Until this nothing recorded the vehicle, so a short
delivery was found only on the invoice, and a motor sent out for rewinding was tracked nowhere.

Three documents, all kept at the gate:

- **a vehicle visit** (GateVisit): numbered as it comes in, its in-time and out-time from the
  server's clock (shown in the plant's zone), never typed. It leaves only through check_out(), the
  out-entry; one still in after the company's set hours shows on the health check. A mistaken visit
  is cancelled, never deleted. A truck out with a sale's goods leaves only with its papers: each
  delivery its weighing names posted, its invoice posted, its e-way bill generated for this vehicle
  where one is needed (asked of the modules that know them, registered with register_departure_check).
  Without them it goes only on the word of someone who may let it, with the reason kept on the visit
  and listed on the next morning's health check.
- **a weighing** (Weighing): gross and tare, each from the scale bridge (the latest settled reading
  of the weighbridge's scale, as a station weighs) or typed by somebody who may, with a reason. The
  net is gross less tare, derived. A wrong weighing is replaced: its predecessor is kept, marked
  replaced, its figures as they were. A goods receipt or a delivery names the weighing; the
  weighing names neither (the document that would be meaningless without the other holds the
  pointer).
- **a gate pass** (GatePass): returnable or not, numbered, listing items or assets. Approved by a
  role that may before its vehicle leaves; out with its vehicle; a returnable one is brought back
  in part or in full, and stays on the overdue list until it is. An item that leaves for good names
  the stock movement that took it off the shelf (a delivery, a write-off, a job-work challan), which
  costed it with cost_of_removing(); a non-returnable pass moves no stock of its own.

  An item out for repair is still ours, and still on the books, but not on our shelf (O730): as it
  goes out at the gate it moves from the pass's warehouse to an out-for-repair one (nobody picks
  from it), and comes back from there: good, to a shelf; damaged, to a quarantine bay or written off
  under a reason. A pass that will not come back is closed as lost, what is still out written off
  under a reason at what the shelf holds it at (cost_of_removing). Each has its reverse: a return
  cancelled moves the goods back out, a lost close reopened voids its write-off.
"""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.core.models import (
    answer_to_its_document,
    documents_it_answers_to,
    AuditModel, DocumentSequence, correction_date, lock_rows, numbered_in_one_transaction, serialised,
    takes_back, to_date,
)

from .locking import lock_positions
from .models import Item, MovementType, StockMovement, Warehouse
from .transfers import move_stock


def _shown(quantity):
    """A quantity in a sentence. Item.on_hand_at answers a bare 0 when the shelf is empty, which has no normalize():
    the refusal meant for an emptied shelf was a 500 instead."""
    return format((Decimal(quantity) + 0).normalize(), "f")


def _vehicle(number):
    """MH 12 AB 1234, mh12ab1234 and MH-12-AB-1234 are one lorry."""
    return "".join(ch for ch in (number or "").upper() if ch.isalnum())


class VisitPurpose(models.TextChoices):
    INWARD_ORDER = "inward_order", "Inward against a purchase order"
    INWARD_JOB_WORK = "inward_job_work", "Inward against a job-work challan"
    OUTWARD_DELIVERY = "outward_delivery", "Outward against a delivery"
    GATE_PASS = "gate_pass", "Against a gate pass"
    VISITOR = "visitor", "Visitor"


INWARD = {VisitPurpose.INWARD_ORDER, VisitPurpose.INWARD_JOB_WORK}
OUTWARD = {VisitPurpose.OUTWARD_DELIVERY, VisitPurpose.GATE_PASS}


class VisitStatus(models.TextChoices):
    IN = "in", "In"
    OUT = "out", "Left"
    CANCELLED = "cancelled", "Cancelled"


class GateVisit(AuditModel):
    number = models.CharField(max_length=32, blank=True, editable=False)
    vehicle_number = models.CharField(max_length=15)
    driver_name = models.CharField(max_length=100)
    driver_mobile = models.CharField(max_length=15, blank=True)
    transporter_name = models.CharField(max_length=100, blank=True,
                                        help_text="As the papers name them; a claim names the transporter's party.")
    purpose = models.CharField(max_length=20, choices=VisitPurpose.choices)
    reference = models.CharField(max_length=64, blank=True,
                                 help_text="The order, challan or delivery number its papers carry.")
    carried = models.TextField(blank=True, help_text="What it carried, as the gate saw it.")
    status = models.CharField(max_length=12, choices=VisitStatus.choices, default=VisitStatus.IN, editable=False)
    in_at = models.DateTimeField(editable=False, help_text="The gate's clock, as it came in.")
    out_at = models.DateTimeField(null=True, blank=True, editable=False, help_text="The gate's clock, as it left.")
    cancelled_at = models.DateTimeField(null=True, blank=True, editable=False)
    cancel_reason = models.CharField(max_length=255, blank=True, editable=False)
    # Let out without its papers: who said so and why, written as it left (check_out) and never after.
    released_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+", editable=False)
    release_reason = models.CharField(max_length=255, blank=True, editable=False)

    # What the guard keyed while the vehicle is in: anything else is the gate's clock or a step.
    KEYED = ("vehicle_number", "driver_name", "driver_mobile", "transporter_name", "purpose", "reference",
             "carried")

    class Meta:
        ordering = ["-in_at", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["number"], condition=~Q(number=""), name="gate_visit_number_unique"),
        ]
        permissions = [("release_without_papers", "Can let a vehicle out without its delivery papers, saying why")]

    def __str__(self):
        return f"{self.number or 'Visit'} {self.vehicle_number}"

    def hours_in(self, now=None):
        end = self.out_at or now or timezone.now()
        return Decimal((end - self.in_at).total_seconds()) / 3600

    def current_weighing(self):
        return self.weighings.filter(replaced_at__isnull=True).first()

    def papers_missing(self):
        """What it lacks to leave, in words, as every registered departure check says: none, it may go."""
        return [gap for check in DEPARTURE_CHECKS for gap in check(self)]

    @numbered_in_one_transaction
    def save(self, *args, **kwargs):
        self.vehicle_number = _vehicle(self.vehicle_number)
        if not self.vehicle_number:
            raise ValidationError({"vehicle_number": "Write the vehicle's number."})
        if self._state.adding:
            self.in_at = timezone.now()
            self.status = VisitStatus.IN
            self.number = DocumentSequence.next_for(
                "inventory.gate_visit", timezone.localdate(), name="Gate register", prefix="GATE-")
        else:
            stored = GateVisit.objects.filter(pk=self.pk).first()
            if stored is not None and stored.status != VisitStatus.IN:
                raise ValidationError(f"{stored.number} is {stored.get_status_display().lower()}; "
                                      "what it recorded stands.")
            if stored is not None and stored.purpose != self.purpose and self.weighings.exists():
                raise ValidationError({"purpose": "It has been weighed as what it came for; cancel it and "
                                                  "record the visit again."})
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A visit in the gate register is cancelled, never deleted.")

    @serialised("status")
    def start_weighing(self, scale_code=""):
        """A weighing of this vehicle; one at a time (a wrong one is replaced, not weighed beside)."""
        if self.status != VisitStatus.IN:
            raise ValidationError(f"{self.number} is {self.get_status_display().lower()}; weigh a vehicle "
                                  "while it is in.")
        if self.purpose == VisitPurpose.VISITOR:
            raise ValidationError("A visitor is not weighed.")
        current = self.current_weighing()
        if current is not None:
            raise ValidationError(f"{self.number} is being weighed already ({current.number}); replace that "
                                  "weighing if it was wrong.")
        return Weighing.objects.create(visit=self, scale_code=(scale_code or "").strip())

    @serialised("status")
    def check_out(self, by=None, release_reason=""):
        """
        The out-entry: the vehicle leaves, with the passes approved for it and its papers. Without the papers
        it leaves only with `release_reason`, from someone who may let it (release_without_papers), kept here.
        """
        if self.status != VisitStatus.IN:
            raise ValidationError(f"{self.number} is {self.get_status_display().lower()}.")
        weighing = self.current_weighing()
        if weighing is not None and not weighing.is_complete():
            raise ValidationError(f"{weighing.number} has no {'tare' if weighing.gross_kg is not None else 'gross'}"
                                  " weight yet: weigh it, or replace the weighing, before the vehicle leaves.")
        # Asked under the visit's lock, which holds the company's numbering row: nothing posts, voids or
        # cancels a paper between this look and the out-entry.
        missing = self.papers_missing()
        reason = " ".join((release_reason or "").split())
        if missing and not reason:
            raise ValidationError(f"{self.number} cannot leave without its papers: {'; '.join(missing)}. Someone who "
                                  "may let a vehicle out without them can, saying why.")
        if missing and (by is None or not by.has_perm("inventory.release_without_papers")):
            raise ValidationError(f"{self.number} lacks its papers ({'; '.join(missing)}), and letting it out "
                                  "without them is for someone who may.")
        # Held, and asked again as held: a pass approved or cancelled at this moment is seen as it ends.
        passes = list(self.gate_passes.order_by("pk"))
        lock_rows(*passes)
        passes = [each for each in passes if each.status != PassStatus.CANCELLED]
        waiting = [each.number for each in passes if each.status != PassStatus.APPROVED]
        if waiting:
            raise ValidationError(f"{', '.join(waiting)} is not approved; the vehicle cannot take it out.")
        self.out_at = timezone.now()
        self.status = VisitStatus.OUT
        fields = ["out_at", "status", "updated_at"]
        if missing:
            self.released_by, self.release_reason = by, reason[:255]
            fields += ["released_by", "release_reason"]
        super().save(update_fields=fields)
        for each in passes:
            each._go_out(self.out_at, by)
        return self

    @serialised("status")
    @takes_back
    def cancel(self, reason=""):
        """A visit recorded by mistake. Its weighings stay, read as cancelled with it."""
        if self.status == VisitStatus.CANCELLED:
            raise ValidationError(f"{self.number} is cancelled already.")
        if not (reason or "").strip():
            raise ValidationError({"reason": "Say why the visit is cancelled."})
        live = [each.number for each in self.gate_passes.exclude(status=PassStatus.CANCELLED)]
        if live:
            raise ValidationError(f"{', '.join(live)} is on this visit: cancel the pass first.")
        for weighing in self.weighings.all():
            named = weighing.named_by()
            if named:
                raise ValidationError(f"{weighing.number} is named by {named[0]}: that document weighs by it.")
        self.status = VisitStatus.CANCELLED
        self.cancelled_at = timezone.now()
        self.cancel_reason = reason.strip()[:255]
        super().save(update_fields=["status", "cancelled_at", "cancel_reason", "updated_at"])
        return self


# What a vehicle must carry out, asked by the modules that know the papers: inventory imports neither sales nor
# gst (CLAUDE.md), so they register here at their ready(). Each takes the visit and answers what it lacks, in words.
DEPARTURE_CHECKS = []


def register_departure_check(check):
    if check not in DEPARTURE_CHECKS:
        DEPARTURE_CHECKS.append(check)


def left_without_papers(since):
    """Vehicles out since `since` that went on somebody's word, or whose papers have since been withdrawn."""
    visits = GateVisit.objects.filter(status=VisitStatus.OUT, out_at__gte=since).order_by("out_at", "pk")
    return [visit for visit in visits if visit.release_reason or visit.papers_missing()]


def open_too_long(hours=None, now=None):
    """
    Visits still in after `hours`, by default the company's (gate_visit_open_hours): a vehicle that
    left with no out-entry, or one stood at the dock. The health check lists them.
    """
    from apps.core.models import Company

    hours = Company.get().gate_visit_open_hours if hours is None else hours
    now = now or timezone.now()
    return GateVisit.objects.filter(status=VisitStatus.IN,
                                    in_at__lt=now - timezone.timedelta(hours=hours)).order_by("in_at")


class WeightSource(models.TextChoices):
    SCALE = "scale", "From the scale"
    TYPED = "typed", "Typed"


TYPED_REASONS = [
    ("scale_offline", "Scale bridge not connected"),
    ("calibration", "Weighbridge under calibration"),
    ("power", "Power failure"),
    ("other", "Other"),
]


class Weighing(AuditModel):
    number = models.CharField(max_length=32, blank=True, editable=False)
    visit = models.ForeignKey(GateVisit, on_delete=models.PROTECT, related_name="weighings")
    scale_code = models.CharField(max_length=32, blank=True,
                                  help_text="The weighbridge's scale, as its bridge posts it.")
    gross_kg = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True, editable=False)
    gross_at = models.DateTimeField(null=True, blank=True, editable=False)
    gross_source = models.CharField(max_length=8, choices=WeightSource.choices, blank=True, editable=False)
    gross_reason = models.CharField(max_length=16, choices=TYPED_REASONS, blank=True, editable=False)
    gross_note = models.CharField(max_length=255, blank=True, editable=False)
    gross_typed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                       related_name="+", editable=False)
    tare_kg = models.DecimalField(max_digits=12, decimal_places=3, null=True, blank=True, editable=False)
    tare_at = models.DateTimeField(null=True, blank=True, editable=False)
    tare_source = models.CharField(max_length=8, choices=WeightSource.choices, blank=True, editable=False)
    tare_reason = models.CharField(max_length=16, choices=TYPED_REASONS, blank=True, editable=False)
    tare_note = models.CharField(max_length=255, blank=True, editable=False)
    tare_typed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                      related_name="+", editable=False)
    replaced_at = models.DateTimeField(null=True, blank=True, editable=False)
    replace_reason = models.CharField(max_length=255, blank=True, editable=False)
    replaces = models.OneToOneField("self", null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="replaced_by", editable=False)

    STEPS = {"gross_kg", "gross_at", "gross_source", "gross_reason", "gross_note",
             "gross_typed_by", "tare_kg", "tare_at", "tare_source", "tare_reason", "tare_note",
             "tare_typed_by", "replaced_at", "replace_reason", "updated_at"}

    class Meta:
        ordering = ["-id"]
        permissions = [("type_weight", "Can type a weight the weighbridge's scale did not report")]
        constraints = [
            models.UniqueConstraint(fields=["number"], condition=~Q(number=""), name="weighing_number_unique"),
            # One weighing of a vehicle at a time; a wrong one is replaced, and the replaced one stays.
            models.UniqueConstraint(fields=["visit"], condition=Q(replaced_at__isnull=True),
                                    name="one_current_weighing_per_visit"),
        ]

    def __str__(self):
        return f"{self.number} {self.visit.vehicle_number}"

    def net_kg(self):
        if self.gross_kg is None or self.tare_kg is None:
            return None
        return self.gross_kg - self.tare_kg

    def is_complete(self):
        return self.gross_kg is not None and self.tare_kg is not None

    def typed(self):
        return WeightSource.TYPED in (self.gross_source, self.tare_source)

    def is_usable(self):
        return self.is_complete() and self.replaced_at is None and self.visit.status != VisitStatus.CANCELLED

    def named_by(self):
        """The receipts and deliveries that name this weighing (their pointer, read back)."""
        names = [str(receipt) for receipt in self.goods_receipts.filter(reverses__isnull=True)]
        return names + [str(delivery) for delivery in self.deliveries.filter(reverses__isnull=True)]

    @numbered_in_one_transaction
    def save(self, *args, **kwargs):
        if self._state.adding:
            self.number = DocumentSequence.next_for(
                "inventory.weighing", timezone.localdate(), name="Weighbridge slips", prefix="WB-")
        else:
            updating = set(kwargs.get("update_fields") or ())
            if not updating or not updating <= self.STEPS:
                # Its figures are written by record() and replace() alone: a weighed figure is a fact.
                raise ValidationError(f"{self.number} is weighed as the scale said or as typed with a reason; "
                                      "replace it if it was wrong.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError(f"{self.number} is a weighed record: replace it, never delete it.")

    def locked_before_it(self):
        return [GateVisit(pk=self.visit_id)]

    def _check_side(self, side):
        if side not in ("gross", "tare"):
            raise ValidationError("Weigh the gross or the tare.")
        visit = GateVisit.objects.get(pk=self.visit_id)
        if visit.status != VisitStatus.IN:
            raise ValidationError(f"{visit.number} is {visit.get_status_display().lower()}; weigh a vehicle "
                                  "while it is in.")
        if self.replaced_at is not None:
            raise ValidationError(f"{self.number} was replaced; weigh on the weighing that replaced it.")
        if getattr(self, f"{side}_kg") is not None:
            raise ValidationError(f"{self.number} has its {side} weight; replace the weighing if it was wrong.")

    def _write(self, side, kg, at, source, reason="", note="", typer=None):
        other = self.tare_kg if side == "gross" else self.gross_kg
        if other is not None and (kg <= other if side == "gross" else kg >= other):
            raise ValidationError(f"The gross ({kg if side == 'gross' else other} kg) must be more than the tare "
                                  f"({other if side == 'gross' else kg} kg).")
        values = {"kg": kg, "at": at, "source": source, "reason": reason, "note": (note or "").strip()[:255],
                  "typed_by": typer}
        for name, value in values.items():
            setattr(self, f"{side}_{name}", value)
        super().save(update_fields=[f"{side}_{name}" for name in values] + ["updated_at"])
        return self

    @serialised("gross_kg", "tare_kg", "replaced_at", held_first=True)
    def record(self, side, source, kg=None, reason="", note="", by=None, at=None):
        """
        A typed gross or tare: by somebody who may, with a reason, and marked typed. A weight from the
        scale is not taken here: the scale bridge (apps.manufacturing.station_scale.weigh_from_bridge)
        locks its reading, refuses one already used, and calls from_scale(); the reading keeps the
        pointer to this weighing, and the weighing keeps the reading's figures as its own facts.
        """
        if source == WeightSource.SCALE:
            raise ValidationError("A weight from the scale is taken from the weighbridge's reading "
                                  "(the bridge's own action), not sent as a figure.")
        if source != WeightSource.TYPED:
            raise ValidationError("Say whether the weight is from the scale or typed.")
        self._check_side(side)
        if by is None or not by.has_perm("inventory.type_weight"):
            raise ValidationError("A typed weight needs somebody who may type one.")
        if reason not in dict(TYPED_REASONS):
            raise ValidationError({"reason": "Give the reason the scale was not used."})
        if reason == "other" and not (note or "").strip():
            raise ValidationError({"note": "Say what the other reason was."})
        try:
            kg = Decimal(str(kg))
        except Exception:  # noqa: BLE001 - anything not a number is refused in words
            raise ValidationError({"kg": "A weight is a number of kilogrammes."}) from None
        if not kg.is_finite() or kg <= 0:
            raise ValidationError({"kg": "A weight is a number of kilogrammes, more than nothing."})
        if kg != kg.quantize(Decimal("0.001")):
            raise ValidationError({"kg": "A weighbridge reads to the gramme at most."})
        return self._write(side, kg, at or timezone.now(), WeightSource.TYPED, reason, note, by)

    @serialised("gross_kg", "tare_kg", "replaced_at", held_first=True)
    def from_scale(self, side, kg, read_at):
        """
        The figures of a bridge reading, recorded as this weighing's own: its weight and the moment the
        scale reported it. Called by the scale bridge once it holds the reading (weigh_from_bridge).
        """
        self._check_side(side)
        if not self.scale_code:
            raise ValidationError("Say which scale the weighbridge is, or type the weight.")
        return self._write(side, kg, read_at, WeightSource.SCALE)

    @serialised("replaced_at", held_first=True)
    @takes_back
    def replace(self, reason=""):
        """A wrong weighing: kept as it was, marked replaced, and a fresh one begun for the same vehicle."""
        if self.replaced_at is not None:
            raise ValidationError(f"{self.number} was replaced already.")
        if not (reason or "").strip():
            raise ValidationError({"reason": "Say why the weighing is replaced."})
        visit = GateVisit.objects.get(pk=self.visit_id)
        if visit.status != VisitStatus.IN:
            raise ValidationError(f"{visit.number} is {visit.get_status_display().lower()}; a weighing is "
                                  "replaced while the vehicle is in.")
        named = self.named_by()
        if named:
            raise ValidationError(f"{named[0]} weighs by {self.number}: name another weighing there, or return "
                                  "it, first.")
        self.replaced_at = timezone.now()
        self.replace_reason = reason.strip()[:255]
        super().save(update_fields=["replaced_at", "replace_reason", "updated_at"])
        return Weighing.objects.create(visit=visit, scale_code=self.scale_code, replaces=self)


def check_weighing_for(weighing, inward):
    """What a receipt (inward) or a delivery asks of the weighing it names, under the visit's lock."""
    lock_rows(GateVisit(pk=weighing.visit_id), refresh=False)
    weighing.refresh_from_db()
    visit = GateVisit.objects.get(pk=weighing.visit_id)
    if visit.status == VisitStatus.CANCELLED:
        raise ValidationError(f"{weighing.number} is on {visit.number}, which was cancelled.")
    if weighing.replaced_at is not None:
        raise ValidationError(f"{weighing.number} was replaced; name the weighing that replaced it.")
    if not weighing.is_complete():
        raise ValidationError(f"{weighing.number} has no {'gross' if weighing.gross_kg is None else 'tare'} yet.")
    if inward and visit.purpose not in INWARD:
        raise ValidationError(f"{visit.number} came {visit.get_purpose_display().lower()}, not with goods in.")
    if not inward and visit.purpose not in OUTWARD:
        raise ValidationError(f"{visit.number} came {visit.get_purpose_display().lower()}, not for goods out.")
    return weighing


# -- gate passes ----------------------------------------------------------------------------------

class PassKind(models.TextChoices):
    RETURNABLE = "returnable", "Returnable"
    NON_RETURNABLE = "non_returnable", "Non-returnable"


class PassStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    APPROVED = "approved", "Approved"
    OUT = "out", "Out"
    RETURNED = "returned", "Returned"
    LOST = "lost", "Closed as lost"
    CANCELLED = "cancelled", "Cancelled"


# What a write-off raised by a pass says raised it: voided only through the pass (StockAdjustment.void).
GATE_PASS = "gate pass"


class GatePass(AuditModel):
    # The states in which its lines take no change (audit_invariants, O442): what was approved is what went out.
    CLOSED_STATES = ("approved", "out", "returned", "lost", "cancelled")

    number = models.CharField(max_length=32, blank=True, editable=False)
    kind = models.CharField(max_length=16, choices=PassKind.choices)
    pass_date = models.DateField(default=timezone.localdate)
    party_name = models.CharField(max_length=120, help_text="Who it goes to: the repairer, the buyer of the scrap.")
    # The consignee as the challan of rule 55 names them (g106): the pass printed for the driver carries them.
    party_address = models.TextField(blank=True, help_text="Where it goes, as the challan names it.")
    party_gstin = models.CharField(max_length=15, blank=True, help_text="The consignee's GSTIN, when registered.")
    purpose = models.CharField(max_length=255, blank=True)
    expected_return_date = models.DateField(null=True, blank=True)
    visit = models.ForeignKey(GateVisit, null=True, blank=True, on_delete=models.PROTECT, related_name="gate_passes",
                              help_text="The vehicle it leaves on.")
    from_warehouse = models.ForeignKey(
        Warehouse, null=True, blank=True, on_delete=models.PROTECT, related_name="gate_passes_out",
        help_text="A returnable pass: the shelf its items leave, and come back to when good.")
    repair_warehouse = models.ForeignKey(
        Warehouse, null=True, blank=True, on_delete=models.PROTECT, related_name="gate_passes_away",
        help_text="Where its items are on the books while they are out: an out-for-repair warehouse. Blank: the "
                  "plant's one, set as it is approved.")
    status = models.CharField(max_length=12, choices=PassStatus.choices, default=PassStatus.DRAFT, editable=False)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+", editable=False)
    approved_at = models.DateTimeField(null=True, blank=True, editable=False)
    out_at = models.DateTimeField(null=True, blank=True, editable=False,
                                  help_text="The gate's clock as it went out: with its vehicle, or carried out on foot.")
    checked_out_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                       related_name="+", editable=False, help_text="The guard who let it out.")
    cancelled_at = models.DateTimeField(null=True, blank=True, editable=False)
    cancel_reason = models.CharField(max_length=255, blank=True, editable=False)
    write_off_waiting = models.ForeignKey(
        "StockAdjustment", null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False,
        help_text="Closing as lost asked to write off more than one person posts alone: the draft write-off "
                  "waiting for approval. Deleted, the request is withdrawn.")

    class Meta:
        ordering = ["-pass_date", "-id"]
        permissions = [("approve_gatepass", "Can approve a gate pass")]
        constraints = [
            models.UniqueConstraint(fields=["number"], condition=~Q(number=""), name="gate_pass_number_unique"),
        ]

    def __str__(self):
        return self.number or f"Gate pass {self.pk}"

    def is_overdue(self, today=None):
        today = today or timezone.localdate()
        return (self.kind == PassKind.RETURNABLE and self.status == PassStatus.OUT
                and self.expected_return_date is not None and self.expected_return_date < today)

    def locked_before_it(self):
        return [GateVisit(pk=self.visit_id) if self.visit_id else None]

    @numbered_in_one_transaction
    def save(self, *args, **kwargs):
        if self._state.adding:
            self.status = PassStatus.DRAFT
            returnable = self.kind == PassKind.RETURNABLE
            self.number = DocumentSequence.next_for(
                f"inventory.gate_pass_{'returnable' if returnable else 'non_returnable'}", to_date(self.pass_date),
                name="Returnable gate passes" if returnable else "Non-returnable gate passes",
                prefix="RGP-" if returnable else "NRGP-")
        else:
            stored = GatePass.objects.filter(pk=self.pk).first()
            if stored is not None and stored.status != PassStatus.DRAFT:
                raise ValidationError(f"{stored.number} is {stored.get_status_display().lower()}; it stands as "
                                      "approved.")
            if stored is not None and stored.kind != self.kind:
                raise ValidationError({"kind": "A pass is numbered as what it is; cancel it and write another."})
        if self.kind == PassKind.NON_RETURNABLE:
            self.expected_return_date = None
        if self.party_gstin:
            from apps.accounting.gst import validate_gstin

            self.party_gstin = self.party_gstin.strip().upper()
            try:
                validate_gstin(self.party_gstin)
            except ValidationError as refused:
                raise ValidationError({"party_gstin": refused.messages}) from refused
        if self.visit_id and GateVisit.objects.filter(pk=self.visit_id).exclude(status=VisitStatus.IN).exists():
            raise ValidationError({"visit": "That vehicle is not in."})
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A gate pass is numbered: cancel it, never delete it.")

    @serialised("status", "visit", held_first=True)
    def approve(self, by):
        """
        Signed off by a role that may, never by whoever wrote it or its lines (core approvals: the maker does
        not approve), before the vehicle leaves. Approving sends nothing out: only the gate's check-out does.
        """
        from apps.core.approvals import authors, check_not_raised_by

        if by is None or not by.has_perm("inventory.approve_gatepass"):
            raise ValidationError("Approving a gate pass needs somebody who may.")
        check_not_raised_by(by, authors(self, "lines"), self)
        if self.status != PassStatus.DRAFT:
            raise ValidationError(f"{self.number} is {self.get_status_display().lower()}.")
        if self.visit_id and GateVisit.objects.get(pk=self.visit_id).status != VisitStatus.IN:
            raise ValidationError(f"{self.number}'s vehicle has left; a pass is approved before it goes.")
        if self.kind == PassKind.RETURNABLE:
            if self.expected_return_date is None:
                raise ValidationError({"expected_return_date": "Say when it is to come back."})
            if self.expected_return_date < to_date(self.pass_date):
                raise ValidationError({"expected_return_date": "It comes back after it goes."})
        lines = list(self.lines.order_by("pk"))
        if not lines:
            raise ValidationError(f"{self.number} lists nothing.")
        assets = [line.asset for line in lines if line.asset_id]
        lock_rows(*assets)
        if any(line.goes_away(self) for line in lines):
            self._check_warehouses()
        for line in lines:
            line.check_can_go(self)
        self.status = PassStatus.APPROVED
        self.approved_by = by
        self.approved_at = timezone.now()
        super().save(update_fields=["status", "approved_by", "approved_at", "repair_warehouse", "updated_at"])
        return self

    def _check_warehouses(self):
        """A returnable pass carrying stock: which shelf it leaves, and the out-for-repair place it goes to (O730)."""
        if self.from_warehouse_id is None:
            raise ValidationError({"from_warehouse": "Say which warehouse the items leave: while they are out they "
                                                     "are taken off its shelf."})
        source = self.from_warehouse
        if source.nobody_picks_from() or not source.is_active:
            raise ValidationError({"from_warehouse": f"{source} is not a shelf goods are sent out from."})
        if self.repair_warehouse_id is None:
            away = list(Warehouse.objects.filter(is_out_for_repair=True, is_active=True).order_by("pk")[:2])
            if len(away) != 1:
                raise ValidationError({"repair_warehouse": "Say which out-for-repair warehouse holds the items while "
                                                           "they are out." if away else
                                       "Open a warehouse marked out for repair: goods at a repairer are on the books "
                                       "there, and nobody picks them."})
            self.repair_warehouse = away[0]
        if not self.repair_warehouse.is_out_for_repair or not self.repair_warehouse.is_active:
            raise ValidationError({"repair_warehouse": f"{self.repair_warehouse} is not an out-for-repair warehouse."})

    def _go_out(self, at, by=None):
        """
        Out at the gate: with its vehicle (GateVisit.check_out, which holds this pass), or on foot (check_out).
        A returnable pass's stock leaves its shelf for the out-for-repair warehouse now, as it goes (O730).
        """
        with transaction.atomic():
            for line in self.lines.select_related("item", "lot", "bin").order_by("pk"):
                if line.goes_away(self):
                    line._send_away(self, at)
        self.status = PassStatus.OUT
        self.out_at = at
        self.checked_out_by = by
        super().save(update_fields=["status", "out_at", "checked_out_by", "updated_at"])

    @serialised("status", "visit", held_first=True)
    def check_out(self, by=None):
        """
        A pass carried out on foot: checked out at the gate, with the gate's clock and the guard. One on a
        vehicle goes out with the vehicle's out-entry instead. The asset reads as out, and the pass can go
        overdue, only from here.
        """
        if self.visit_id:
            raise ValidationError(f"{self.number} goes out on {GateVisit.objects.get(pk=self.visit_id)}: record the "
                                  "vehicle's out-entry.")
        if self.status != PassStatus.APPROVED:
            raise ValidationError(f"{self.number} is {self.get_status_display().lower()}; a pass goes out once "
                                  "approved.")
        self._go_out(timezone.now(), by)
        return self

    @serialised("status", held_first=True)
    @takes_back
    def cancel(self, reason=""):
        if self.status not in (PassStatus.DRAFT, PassStatus.APPROVED):
            raise ValidationError(f"{self.number} is {self.get_status_display().lower()}: what went out went.")
        if not (reason or "").strip():
            raise ValidationError({"reason": "Say why the pass is cancelled."})
        self.status = PassStatus.CANCELLED
        self.cancelled_at = timezone.now()
        self.cancel_reason = reason.strip()[:255]
        super().save(update_fields=["status", "cancelled_at", "cancel_reason", "updated_at"])
        return self

    @serialised("status")
    def record_return(self, line, quantity, returned_on=None, condition="good", note="", visit=None,
                      warehouse=None, reason=None, by=None):
        """
        What came back against a returnable pass, in part or in full; damaged is said, not hidden.

        Stock that went out to the out-for-repair warehouse comes back from it (O730): good, to `warehouse` or the
        shelf it left; damaged, to a quarantine `warehouse` where somebody looks at it, or written off under
        `reason` at what the out-for-repair shelf holds it at. Each moves the goods' value with them.
        """
        if self.kind != PassKind.RETURNABLE:
            raise ValidationError(f"{self.number} is non-returnable: nothing comes back on it.")
        if self.status != PassStatus.OUT:
            raise ValidationError(f"{self.number} is {self.get_status_display().lower()}; only what went out "
                                  "comes back.")
        line = GatePassLine.objects.select_related("item", "lot", "bin").get(pk=line.pk)
        if line.gate_pass_id != self.pk:
            raise ValidationError("That line is on another pass.")
        quantity = Decimal(str(quantity))
        if quantity <= 0:
            raise ValidationError({"quantity": "Say how many came back."})
        if quantity > line.outstanding():
            raise ValidationError({"quantity": f"Only {line.outstanding().normalize():f} of {line.label()} is out."})
        if condition not in dict(ReturnCondition.choices):
            raise ValidationError({"condition": "Say whether it came back good or damaged."})
        if condition == ReturnCondition.DAMAGED and not (note or "").strip():
            raise ValidationError({"note": "Say what the damage is."})
        day = correction_date(returned_on, to_date(self.out_at), f"{self.number} is not returned on", "it went out")
        # What comes back is not lost: a close as lost waiting for approval is withdrawn.
        self._withdraw_write_off()
        made = GatePassReturn(line=line, quantity=quantity, returned_on=day, condition=condition,
                              note=(note or "").strip()[:255], visit=visit)
        if line.away_movement_id:
            self._bring_back(made, warehouse, reason, by)
        elif warehouse is not None or reason is not None:
            raise ValidationError(f"{line.label()} moved no stock as it went out; nothing is put anywhere as it "
                                  "comes back.")
        made.save()
        self._settle_status()
        return made

    def _bring_back(self, made, warehouse, reason, by=None):
        """Where stock out for repair lands as it comes back, and the movement or write-off that puts it there."""
        line, quantity = made.line, made.quantity
        if made.condition == ReturnCondition.GOOD:
            if reason is not None:
                raise ValidationError({"reason": "Goods back in good condition go to a shelf, not written off."})
            destination = warehouse or self.from_warehouse
            if destination.nobody_picks_from() or not destination.is_active:
                raise ValidationError({"warehouse": f"{destination} is not a shelf good goods go back to."})
        else:
            if (warehouse is None) == (reason is None):
                raise ValidationError({"warehouse": "Say where the damaged goods go: a quarantine warehouse where "
                                                    "somebody looks at them, or a reason to write them off under."})
            destination = warehouse
            if destination is not None and (not destination.is_quarantine or not destination.is_active):
                raise ValidationError({"warehouse": f"{destination} is not a quarantine warehouse: damaged goods "
                                                    "wait where nobody picks them."})
        away = self.repair_warehouse
        if destination is None:
            if by is not None and not by.has_perm("inventory.add_stockadjustment"):
                raise ValidationError({"reason": "Writing damaged goods off is for somebody who may write stock off; "
                                                 "send them to quarantine instead."})
            made.reason = reason
            lock_positions([(line.item, away)])
            made.adjustment = self._write_off(away, [(line, quantity)], reason, made.returned_on,
                                              f"Damaged back on {self.number}: {made.note}", by)
            if not made.adjustment.posted:
                # Above the company's limit a write-off is approved by somebody else first (g105). A return is
                # recorded as the goods come in, so it does not wait: they go to quarantine, and are written off
                # the bay by a stock adjustment, which asks the approval.
                from apps.core.approvals import PolicyRefusal, joined

                raise PolicyRefusal(
                    f"Writing {line.label()} off as it comes back needs approval: ",
                    *joined(made.adjustment.approval_reasons()),
                    " Send it to a quarantine warehouse, and write it off there by a stock adjustment, which "
                    "somebody who may approves.")
            return
        made.warehouse = destination
        lock_positions([(line.item, away), (line.item, destination)])
        on_hand = line.lot.on_hand_at(away) if line.lot_id else line.item.on_hand_at(away)
        if quantity > on_hand:
            raise ValidationError(f"Only {_shown(on_hand)} of {line.label()} is at {away}.")
        to_bin = line.bin if line.bin_id and destination.pk == self.from_warehouse_id else None
        made.out_movement, made.in_movement = move_stock(
            line.item, away, destination, quantity, reference=self.number, occurred_at=timezone.now(),
            notes=f"Back on {self.number} from {self.party_name}"[:255], lot=line.lot, to_bin=to_bin)

    def _write_off(self, warehouse, rows, reason, day, memo, by, waiting=None):
        """
        Stock out on this pass written off at the out-for-repair shelf, under `reason`: a StockAdjustment raised by
        the pass, so it posts as every write-off posts (cost_of_removing, the reason's account, the company's
        approval limit) and is voided only through the pass. Returned unposted when it waits for approval.
        """
        from .adjustments import raise_write_off

        if reason is None:
            raise ValidationError({"reason": "Say which adjustment reason the loss is written off under."})
        if not reason.is_active or not reason.permits(Decimal("-1")):
            raise ValidationError({"reason": f"{reason} does not write stock off."})
        return raise_write_off(GATE_PASS, warehouse, reason, day, memo, rows, by, waiting=waiting)

    def _withdraw_write_off(self):
        """A close as lost waiting for approval, withdrawn: what is still out has changed."""
        waiting = self.write_off_waiting
        if waiting is not None:
            self.write_off_waiting = None
            super().save(update_fields=["write_off_waiting", "updated_at"])
            if not waiting.posted:
                waiting.delete()

    @serialised("status")
    @takes_back
    def cancel_return(self, entry, reason=""):
        """
        A return recorded against the wrong pass or line: kept, marked cancelled, and out again. What it moved goes
        back to the out-for-repair warehouse, at what its new shelf holds it at; what it wrote off is voided (O730).
        """
        entry = GatePassReturn.objects.select_related("line__item", "line__lot", "warehouse", "cleared_to").get(
            pk=entry.pk)
        if entry.line.gate_pass_id != self.pk:
            raise ValidationError("That return is on another pass.")
        if entry.cancelled_at is not None:
            raise ValidationError("That return is cancelled already.")
        if self.status not in (PassStatus.OUT, PassStatus.RETURNED):
            raise ValidationError(f"{self.number} is {self.get_status_display().lower()}; reopen it before "
                                  "cancelling what came back on it.")
        if not (reason or "").strip():
            raise ValidationError({"reason": "Say why the return is cancelled."})
        self._withdraw_write_off()
        fields = ["cancelled_at", "cancel_reason", "updated_at"]
        if entry.in_movement_id:
            # From where the goods are now: the shelf they were cleared to out of quarantine, else where they landed.
            line, away = entry.line, self.repair_warehouse
            there = entry.cleared_to if entry.cleared_to_id else entry.warehouse
            landed = entry.cleared_movement if entry.cleared_movement_id else entry.in_movement
            lock_positions([(line.item, there), (line.item, away)])
            on_hand = line.lot.on_hand_at(there) if line.lot_id else line.item.on_hand_at(there)
            if entry.quantity > on_hand:
                raise ValidationError(f"Only {_shown(on_hand)} of {line.label()} is at {there} "
                                      "now; what has been used from it cannot go back out.")
            _out, entry.reversal_movement = move_stock(
                line.item, there, away, entry.quantity, reference=self.number, occurred_at=timezone.now(),
                notes=f"Return on {self.number} cancelled: {reason.strip()}"[:255], lot=line.lot,
                from_bin=landed.bin)
            fields.append("reversal_movement")
        if entry.adjustment_id:
            entry.adjustment.void(memo=f"Return on {self.number} cancelled"[:255], through=GATE_PASS)
        entry.cancelled_at = timezone.now()
        entry.cancel_reason = reason.strip()[:255]
        entry.save(update_fields=fields)
        self._settle_status()
        return entry

    @serialised("status")
    def clear_from_quarantine(self, entry, warehouse=None, by=None):
        """
        Damaged goods that came back to a quarantine bay, looked at and found fit: moved to `warehouse` (a shelf;
        the one they left by default) at what the bay holds them at. Without it nothing took them out of
        quarantine: a transfer refuses it, and acceptance is a receipt's. The reverse is cancel_return, which takes
        them from the shelf back out on the pass; found unfit, they are written off the bay by a stock adjustment.
        """
        if by is None or not by.has_perm("inventory.add_stockadjustment"):
            raise ValidationError("Clearing goods out of quarantine is for the store's head.")
        entry = GatePassReturn.objects.select_related("line__item", "line__lot", "warehouse").get(pk=entry.pk)
        if entry.line.gate_pass_id != self.pk:
            raise ValidationError("That return is on another pass.")
        if entry.cancelled_at is not None or entry.cleared_to_id is not None:
            raise ValidationError("That return is cancelled or cleared already.")
        if entry.condition != ReturnCondition.DAMAGED or entry.warehouse is None or not entry.warehouse.is_quarantine:
            raise ValidationError("Only damaged goods that came back to a quarantine bay are cleared out of it.")
        destination = warehouse or self.from_warehouse
        if destination is None or destination.nobody_picks_from() or not destination.is_active:
            raise ValidationError({"warehouse": f"{destination} is not a shelf goods are cleared to."})
        line, bay = entry.line, entry.warehouse
        lock_positions([(line.item, bay), (line.item, destination)])
        on_hand = line.lot.on_hand_at(bay) if line.lot_id else line.item.on_hand_at(bay)
        if entry.quantity > on_hand:
            raise ValidationError(f"Only {_shown(on_hand)} of {line.label()} is at {bay} now.")
        to_bin = line.bin if line.bin_id and destination.pk == self.from_warehouse_id else None
        _out, entry.cleared_movement = move_stock(
            line.item, bay, destination, entry.quantity, reference=self.number, occurred_at=timezone.now(),
            notes=f"Cleared out of quarantine on {self.number}"[:255], lot=line.lot, to_bin=to_bin)
        entry.cleared_to = destination
        entry.save(update_fields=["cleared_to", "cleared_movement", "updated_at"])
        return entry

    @serialised("status")
    def close_lost(self, reason, note="", on_date=None, by=None):
        """
        A pass that will not come back, closed as lost (O730): what is still out is written off the out-for-repair
        warehouse under `reason` (an adjustment reason) at cost_of_removing, in one adjustment the pass raised. An
        asset on it is closed with it; its loss is the asset register's disposal, which the pass no longer stops.
        """
        if by is None or not by.has_perm("inventory.approve_gatepass") or not by.has_perm(
                "inventory.add_stockadjustment"):
            raise ValidationError("Closing a gate pass as lost writes stock off: it needs somebody who may approve "
                                  "a pass and write stock off.")
        if self.kind != PassKind.RETURNABLE or self.status != PassStatus.OUT:
            raise ValidationError(f"{self.number} is {self.get_status_display().lower()}; only a returnable pass "
                                  "still out is closed as lost.")
        if not (note or "").strip():
            raise ValidationError({"note": "Say why it is not coming back."})
        day = correction_date(on_date, to_date(self.out_at), f"{self.number} is not closed on", "it went out")
        rows = []
        for line in self.lines.select_related("item", "lot").order_by("pk"):
            left = line.outstanding()
            if left <= 0 or line.asset_id:
                continue
            if line.away_movement_id:
                rows.append((line, left))
            elif line.item_id and line.item.track_inventory:
                raise ValidationError(f"{line.label()} went out before a pass moved stock, so it is still on its "
                                      "shelf's books: write it off there with a stock adjustment, then close the "
                                      "pass.")
        adjustment = None
        if rows:
            lock_positions((line.item, self.repair_warehouse) for line, _ in rows)
            # Above the company's limit the write-off waits for somebody who may approve it, other than `by`
            # (g105): kept as a draft, the pass stays out, and closing it as lost again once approved posts it.
            # The draft deleted, or anything returned or a return cancelled, withdraws the request.
            adjustment = self._write_off(self.repair_warehouse, rows, reason, day,
                                         f"Lost on {self.number} with {self.party_name}: {note.strip()}", by,
                                         waiting=self.write_off_waiting)
            if not adjustment.posted:
                self.write_off_waiting = adjustment
                super().save(update_fields=["write_off_waiting", "updated_at"])
                return None
        else:
            self._withdraw_write_off()
        loss = GatePassLoss.objects.create(gate_pass=self, adjustment=adjustment, reason=reason, closed_on=day,
                                           note=note.strip()[:255], closed_by=by)
        self.status, self.write_off_waiting = PassStatus.LOST, None
        super().save(update_fields=["status", "write_off_waiting", "updated_at"])
        return loss

    @serialised("status")
    @takes_back
    def reopen(self, reason="", on_date=None, by=None):
        """The reverse of close_lost: the goods turned up. Its write-off is voided and the pass is out again."""
        if by is None or not by.has_perm("inventory.approve_gatepass") or not by.has_perm(
                "inventory.add_stockadjustment"):
            raise ValidationError("Reopening a pass closed as lost voids its write-off: it needs somebody who may "
                                  "approve a pass and write stock off.")
        if self.status != PassStatus.LOST:
            raise ValidationError(f"{self.number} is {self.get_status_display().lower()}, not closed as lost.")
        if not (reason or "").strip():
            raise ValidationError({"reason": "Say why the pass is reopened."})
        for line in self.lines.filter(asset__isnull=False).select_related("asset").order_by("pk"):
            # Closed lost, the pass stopped holding its asset, and the register may have disposed of it since: a
            # disposed asset is not out on a pass again. Reverse the disposal first.
            if line.asset.status == "disposed":
                raise ValidationError(f"{line.asset} was disposed of after {self.number} was closed as lost; reverse "
                                      "the disposal before reopening the pass.")
        loss = self.losses.filter(found_at__isnull=True).get()
        if loss.adjustment_id:
            loss.adjustment.void(on_date=on_date, memo=f"{self.number} reopened: {reason.strip()}"[:255],
                                 through=GATE_PASS)
        loss.found_at = timezone.now()
        loss.found_reason = reason.strip()[:255]
        loss.save(update_fields=["found_at", "found_reason", "updated_at"])
        self.status = PassStatus.OUT
        super().save(update_fields=["status", "updated_at"])
        return loss

    def _settle_status(self):
        back = all(line.outstanding() == 0 for line in self.lines.all())
        status = PassStatus.RETURNED if back else PassStatus.OUT
        if status != self.status:
            self.status = status
            super().save(update_fields=["status", "updated_at"])


def approved_not_out(hours=None, now=None):
    """Passes approved more than the company's gate hours ago and still not checked out at the gate."""
    from apps.core.models import Company

    hours = Company.get().gate_visit_open_hours if hours is None else hours
    now = now or timezone.now()
    return GatePass.objects.filter(status=PassStatus.APPROVED,
                                   approved_at__lt=now - timezone.timedelta(hours=hours)).order_by("approved_at")


def refuse_disposing_of_an_asset_on_a_pass(asset):
    """
    Asked by FixedAsset.dispose() (registered at inventory's ready()): an asset approved on a pass, or out on
    a returnable one and not back, is not disposed of. Bring it back, or cancel the pass, first.
    """
    for line in GatePassLine.objects.filter(asset_id=asset.pk, gate_pass__status__in=[
            PassStatus.APPROVED, PassStatus.OUT]).select_related("gate_pass").order_by("pk"):
        gate_pass = line.gate_pass
        if gate_pass.status == PassStatus.APPROVED:
            raise ValidationError(f"{asset} is approved to go out on {gate_pass}: cancel the pass before disposing "
                                  "of it.")
        if line.outstanding() > 0:
            raise ValidationError(f"{asset} is out on {gate_pass} with {gate_pass.party_name} and not back: record "
                                  "its return before disposing of it.")


def overdue_passes(today=None):
    today = today or timezone.localdate()
    return GatePass.objects.filter(kind=PassKind.RETURNABLE, status=PassStatus.OUT,
                                   expected_return_date__lt=today).order_by("expected_return_date", "id")


class GatePassLine(AuditModel):
    gate_pass = models.ForeignKey(GatePass, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey(Item, null=True, blank=True, on_delete=models.PROTECT, related_name="gate_pass_lines")
    asset = models.ForeignKey("assets.FixedAsset", null=True, blank=True, on_delete=models.PROTECT,
                              related_name="gate_pass_lines")
    description = models.CharField(max_length=255, blank=True)
    quantity = models.DecimalField(max_digits=18, decimal_places=4,
                                   help_text="In the item's stocking unit; an asset is one.")
    # Rule 55 asks the challan for the goods' value (g106): what is declared, else what the stock left at.
    value = models.DecimalField(max_digits=16, decimal_places=2, null=True, blank=True,
                                help_text="The goods' value for the challan. Blank: what the stock left the shelf at.")
    movement = models.ForeignKey(
        StockMovement, null=True, blank=True, on_delete=models.PROTECT, related_name="gate_pass_lines",
        help_text="An item leaving for good: the stock movement that took it off the shelf (a delivery, a "
                  "write-off, a challan). The pass moves no stock of its own.")
    lot = models.ForeignKey("Lot", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                            help_text="A returnable pass: the batch that goes out, for an item tracked by batch.")
    bin = models.ForeignKey("StorageBin", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                            help_text="A returnable pass: the shelf it comes off, in a warehouse that keeps bins.")
    away_movement = models.ForeignKey(
        StockMovement, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="A returnable pass: its arrival at the out-for-repair warehouse as it went out (O730).")

    class Meta:
        ordering = ["gate_pass", "id"]
        constraints = [
            models.CheckConstraint(check=Q(quantity__gt=0), name="gate_pass_line_quantity_positive"),
            models.CheckConstraint(check=Q(value__isnull=True) | Q(value__gte=0), name="gate_pass_line_value_not_negative"),
            models.CheckConstraint(check=Q(item__isnull=True) ^ Q(asset__isnull=True),
                                   name="gate_pass_line_item_or_asset"),
        ]

    def __str__(self):
        return f"{self.label()} x {self.quantity.normalize():f}"

    def label(self):
        if self.asset_id:
            return f"{self.asset.number} {self.asset.name}"
        return f"{self.item.sku} {self.item.name}" if self.item_id else self.description

    def value_for_the_challan(self):
        """
        What the challan says the goods are worth (g106): declared, else what the stock left at, None unknown. The
        stock leaves on `movement` for good, or on `away_movement` for a returnable pass's goods sent for repair:
        the second was never read, and the rule 55 challan for goods at a repairer printed no value (inv3).
        """
        if self.value is not None:
            return self.value
        for moved in (self.movement if self.movement_id else None,
                      self.away_movement if self.away_movement_id else None):
            if moved is not None and moved.value is not None:
                return abs(moved.value)
        return None

    def returned(self):
        return self.returns.filter(cancelled_at__isnull=True).aggregate(total=Sum("quantity"))["total"] or Decimal("0")

    def outstanding(self):
        if self.gate_pass.kind != PassKind.RETURNABLE or self.gate_pass.status not in (PassStatus.OUT,
                                                                                         PassStatus.RETURNED):
            return Decimal("0")
        return self.quantity - self.returned()

    def goes_away(self, gate_pass):
        """A stocked item on a returnable pass: taken off its shelf to the out-for-repair warehouse as it goes."""
        return bool(gate_pass.kind == PassKind.RETURNABLE and self.item_id and self.item.track_inventory)

    def _send_away(self, gate_pass, at):
        """Off the pass's shelf onto the out-for-repair warehouse, at what the shelf holds it at (O730); called by
        GatePass._go_out alone, under the pass's lock."""
        item, source, away = self.item, gate_pass.from_warehouse, gate_pass.repair_warehouse
        lock_positions([(item, source), (item, away)])
        on_hand = (self.bin.on_hand(item) if self.bin_id else
                   self.lot.on_hand_at(source) if self.lot_id else item.on_hand_at(source))
        if self.quantity > on_hand:
            raise ValidationError(f"{gate_pass.number}: only {_shown(on_hand)} of {self.label()} "
                                  f"is at {source} to go out.")
        _out, into = move_stock(item, source, away, self.quantity, reference=gate_pass.number, occurred_at=at,
                                notes=f"Out on {gate_pass.number} to {gate_pass.party_name}"[:255], lot=self.lot,
                                from_bin=self.bin)
        # Written as it goes, once: the line is fixed since approval, so the pointer is written past its guard.
        GatePassLine.objects.filter(pk=self.pk).update(away_movement=into)
        self.away_movement = into

    def check_can_go(self, gate_pass):
        """Asked as the pass is approved, when every answer can be known."""
        if self.asset_id:
            from apps.assets.models import AssetStatus

            if self.quantity != 1:
                raise ValidationError(f"{self.label()}: an asset goes out one at a time.")
            if self.asset.status != AssetStatus.IN_SERVICE:
                raise ValidationError(f"{self.label()} is {self.asset.get_status_display().lower()}.")
            if gate_pass.kind == PassKind.NON_RETURNABLE:
                raise ValidationError(f"{self.label()} is an asset: one leaving for good is disposed of on the "
                                      "register; a pass for repair is returnable.")
            elsewhere = GatePassLine.objects.filter(
                asset_id=self.asset_id, gate_pass__status__in=[PassStatus.APPROVED, PassStatus.OUT]
            ).exclude(gate_pass=gate_pass)
            if any(other.gate_pass.status == PassStatus.APPROVED or other.outstanding() > 0 for other in elsewhere):
                raise ValidationError(f"{self.label()} is out on another pass already.")
            return
        if gate_pass.kind == PassKind.RETURNABLE:
            if self.movement_id:
                raise ValidationError(f"{self.label()} comes back: it stays on the books, and names no movement.")
            if self.goes_away(gate_pass):
                item, source = self.item, gate_pass.from_warehouse
                if item.tracking != "none" and self.lot_id is None:
                    raise ValidationError(f"{self.label()} is tracked by batch: say which batch goes out.")
                if self.lot_id and self.lot.item_id != item.pk:
                    raise ValidationError(f"{self.label()}: that batch is another item's.")
                if source.requires_bins and self.bin_id is None:
                    raise ValidationError(f"{self.label()}: {source} keeps bins; say which shelf it comes off.")
                if self.bin_id and self.bin.warehouse_id != source.pk:
                    raise ValidationError(f"{self.label()}: that shelf is not in {source}.")
                quantity = self.quantity
                if item.to_stock_quantity(quantity, item.uom) != quantity:
                    raise ValidationError(f"{self.label()}: write the quantity in {item.uom}.")
                on_hand = (self.bin.on_hand(item) if self.bin_id else
                           self.lot.on_hand_at(source) if self.lot_id else item.on_hand_at(source))
                if quantity > on_hand:
                    raise ValidationError(f"{self.label()}: only {_shown(on_hand)} at {source}.")
            return
        # Leaving for good: through a stock path, never on the pass alone.
        if not self.movement_id:
            raise ValidationError(f"{self.label()} leaves for good: name the delivery, write-off or challan that "
                                  "took it off the shelf.")
        movement = StockMovement.objects.get(pk=self.movement_id)
        if movement.item_id != self.item_id or movement.quantity >= 0:
            raise ValidationError(f"{self.label()}: that movement did not take this item off the shelf.")
        if movement.movement_type not in (MovementType.ISSUE, MovementType.ADJUSTMENT):
            # A transfer moves stock between our own warehouses: it never took it out of the plant.
            raise ValidationError(f"{self.label()}: that movement was a {movement.get_movement_type_display().lower()}, "
                                  "within the plant; name the delivery, write-off or challan that took it out.")
        covered = GatePassLine.objects.filter(movement_id=self.movement_id).exclude(
            gate_pass__status=PassStatus.CANCELLED).exclude(pk=self.pk).filter(
            gate_pass__status__in=[PassStatus.APPROVED, PassStatus.OUT]).aggregate(
            total=Sum("quantity"))["total"] or Decimal("0")
        if covered + self.quantity > -movement.quantity:
            raise ValidationError(f"{self.label()}: that movement took {(-movement.quantity).normalize():f} off the "
                                  f"shelf, and {covered.normalize():f} of it is on other passes.")

    def _passes_asked(self):
        """The pass it is on now and, for a line that stood, the pass it stood on: both must be drafts."""
        stored = None if self._state.adding else GatePassLine.objects.filter(pk=self.pk).first()
        return stored, {self.gate_pass_id} | ({stored.gate_pass_id} if stored is not None else set())

    def locked_before_it(self):
        """The passes it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        return documents_it_answers_to(self, "gate_pass")

    # Shared rule B (O458): both passes held before either is read, both drafts. Asked unheld, a line could be added
    # as the pass was approved.
    LINES_FIXED = "A pass's lines change only while it is a draft."

    @staticmethod
    def _approved(gate_pass):
        return gate_pass.status != PassStatus.DRAFT

    @transaction.atomic
    def save(self, *args, **kwargs):
        stored, _passes = self._passes_asked()
        if stored is not None and stored.gate_pass_id != self.gate_pass_id:
            raise ValidationError({"gate_pass": "A line stays on the pass it was written on; remove it and write "
                                                "it on the other."})
        answer_to_its_document(self, "gate_pass", self.LINES_FIXED, fixed=self._approved)
        if self.asset_id:
            from apps.assets.models import AssetStatus

            if self.asset.status == AssetStatus.DISPOSED:
                raise ValidationError({"asset": f"{self.asset} was disposed of: it is not ours to send out."})
            if self.quantity is None:
                self.quantity = Decimal("1")
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        answer_to_its_document(self, "gate_pass", self.LINES_FIXED, fixed=self._approved)
        super().delete(*args, **kwargs)


class ReturnCondition(models.TextChoices):
    GOOD = "good", "Good"
    DAMAGED = "damaged", "Damaged"


class GatePassReturn(AuditModel):
    line = models.ForeignKey(GatePassLine, on_delete=models.PROTECT, related_name="returns")
    quantity = models.DecimalField(max_digits=18, decimal_places=4)
    returned_on = models.DateField()
    condition = models.CharField(max_length=8, choices=ReturnCondition.choices, default=ReturnCondition.GOOD)
    note = models.CharField(max_length=255, blank=True)
    visit = models.ForeignKey(GateVisit, null=True, blank=True, on_delete=models.PROTECT, related_name="pass_returns",
                              help_text="The vehicle it came back on.")
    # Where stock out for repair landed (O730): a shelf or a quarantine bay, with the move that put it there; or,
    # damaged beyond use, the write-off the pass raised. Written as it is recorded, never after.
    warehouse = models.ForeignKey(Warehouse, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
                                  editable=False)
    reason = models.ForeignKey("AdjustmentReason", null=True, blank=True, on_delete=models.PROTECT,
                               related_name="+", editable=False)
    out_movement = models.ForeignKey(StockMovement, null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="+", editable=False)
    in_movement = models.ForeignKey(StockMovement, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+", editable=False)
    adjustment = models.ForeignKey("StockAdjustment", null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="+", editable=False)
    reversal_movement = models.ForeignKey(
        StockMovement, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="Cancelled: the goods' arrival back at the out-for-repair warehouse.")
    cleared_to = models.ForeignKey(
        Warehouse, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="Damaged goods sent to quarantine, looked at and found fit: the shelf they were cleared to.")
    cleared_movement = models.ForeignKey(
        StockMovement, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="Their arrival on that shelf, out of quarantine.")
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancel_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["returned_on", "id"]
        constraints = [models.CheckConstraint(check=Q(quantity__gt=0), name="gate_pass_return_quantity_positive")]

    def __str__(self):
        return f"{self.quantity.normalize():f} of {self.line.label()} back {self.returned_on}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            fields = set(kwargs.get("update_fields") or ())
            if fields == {"cleared_to", "cleared_movement", "updated_at"}:
                # Cleared out of quarantine, once (GatePass.clear_from_quarantine).
                if GatePassReturn.objects.filter(pk=self.pk).filter(
                        Q(cleared_to__isnull=False) | Q(cancelled_at__isnull=False)).exists():
                    raise ValidationError("That return is cleared or cancelled already.")
                return super().save(*args, **kwargs)
            if fields - {"reversal_movement"} != {"cancelled_at", "cancel_reason", "updated_at"}:
                raise ValidationError("What came back stands; cancel the entry if it was wrong.")
            # Its cancellation is written once: the same three fields saved again rewrote why (O637).
            if GatePassReturn.objects.filter(pk=self.pk, cancelled_at__isnull=False).exists():
                raise ValidationError("That return is cancelled already; its cancellation stands as written.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("What came back stands; cancel the entry if it was wrong.")


class GatePassLoss(AuditModel):
    """
    A returnable pass closed as lost (O730), and what it wrote off. Reopened (the goods turned up), its write-off
    is voided and it is marked found; a pass lost again has a second row, so each close stays readable.
    """

    gate_pass = models.ForeignKey(GatePass, on_delete=models.PROTECT, related_name="losses")
    adjustment = models.ForeignKey("StockAdjustment", null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="+", help_text="The write-off of what was still out; none for assets.")
    reason = models.ForeignKey("AdjustmentReason", on_delete=models.PROTECT, related_name="+")
    closed_on = models.DateField()
    note = models.CharField(max_length=255)
    closed_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                  related_name="+")
    found_at = models.DateTimeField(null=True, blank=True)
    found_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [models.UniqueConstraint(fields=["gate_pass"], condition=Q(found_at__isnull=True),
                                               name="one_standing_loss_per_gate_pass")]

    def __str__(self):
        return f"{self.gate_pass} lost {self.closed_on}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            if set(kwargs.get("update_fields") or ()) != {"found_at", "found_reason", "updated_at"}:
                raise ValidationError("A lost close stands as written; reopen the pass if the goods turned up.")
            if GatePassLoss.objects.filter(pk=self.pk, found_at__isnull=False).exists():
                raise ValidationError("That loss was reopened already.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A lost close stands as written; reopen the pass if the goods turned up.")
