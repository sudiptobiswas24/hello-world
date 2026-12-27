"""
Machine counters read automatically (L25): loom picks and extruder kilogrammes.

A small program beside each machine (the scale bridge's way: deploy/scale_bridge, its own API key) posts what the
machine's counter reads, a running total, as often as it likes. Each reading:

- **never goes backwards**: a total lower than the last standing one is refused. A counter that was reset or
  replaced is told so by a person (reset(), with the new starting figure and why); the next reading counts from
  that.
- **becomes output on the run the machine was on throughout**: what the counter moved since the last standing
  reading, in the machine's own measure, and in kilogrammes, is a run's only where that run was on the machine
  when the counter showed the reading before and still is (O813). Each reading keeps the run on the machine when
  the counter showed it: the run on it now (station.run_on), unless a run came onto the floor or left it since
  (running_when). A movement across a change of run, a changeover, or a run released, reopened, closed or
  cancelled while the bridge was out of touch, is no one run's, and says so. The bridge says when the counter showed each figure (taken_at), so a reading it held through
  a network outage is read for the moment it was taken, not the moment it arrived. A loom's picks are metres of tube
  at the run's fabric specification (a pick advances it one pick-spacing: 0.0254 m over picks an inch) and those
  metres kilogrammes at its weight a metre; an extruder's counter already counts kilogrammes. Kept on the reading,
  with what it was worked from, because the specification moves on.
- is **counted, not booked**: the rolls and doffs are weighed and booked as they always were. What the counters
  say a run made stands beside what was weighed off it (counted_for), so a loom whose rolls weigh less than its
  picks made is seen the same day. Booking stock from the counters too would put every roll on the shelf twice.
- **a reading with no run** (the machine idle, on two runs, or a run with no specification) is kept with why, and
  its movement is no run's output.

The first reading of a counter starts it: there is nothing to count from. A reading posted again under the same key
(its answer lost) is the first one, answered again. A wrong reading is voided, the latest of its counter first,
since every later one counts from it; never edited or deleted.
"""

from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import IntegrityError, models, transaction
from django.utils import timezone

from apps.core.models import AuditModel, lock_rows, serialised, to_date

INCH_IN_METRES = Decimal("0.0254")
GRAMMES_PER_KG = Decimal("1000")


class CounterKind(models.TextChoices):
    PICKS = "picks", "Loom picks"
    KG = "kg", "Extruder kilogrammes"


class CounterReading(AuditModel):
    machine = models.ForeignKey("manufacturing.Machine", on_delete=models.PROTECT, related_name="counter_readings")
    kind = models.CharField(max_length=8, choices=CounterKind.choices)
    value = models.DecimalField(max_digits=18, decimal_places=3, help_text="What the counter read: a running total.")
    read_at = models.DateTimeField(help_text="When the server received it.")
    taken_at = models.DateTimeField(
        null=True, blank=True, editable=False,
        help_text="When the counter showed it, as its bridge says: a reading held through an outage arrives later. "
                  "Blank: when it arrived.")
    running = models.ForeignKey(
        "manufacturing.WorkOrder", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        editable=False,
        help_text="The run on the machine when the counter showed it: the next reading's movement is that run's only "
                  "if it is still the run on the machine then (O813).")
    key = models.CharField(
        max_length=96, null=True, blank=True, unique=True,
        help_text="The counter bridge's key for one reading: posted again because its answer was lost, it is the "
                  "same reading.")
    is_reset = models.BooleanField(
        default=False, editable=False,
        help_text="A person's note that the counter was reset or replaced: the next reading counts from this value.")
    reason = models.CharField(max_length=255, blank=True, editable=False, help_text="Why it was reset.")
    previous = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="The standing reading this one counts from.")
    moved = models.DecimalField(
        max_digits=18, decimal_places=3, default=Decimal("0"), editable=False,
        help_text="What the counter moved since the reading before: picks, or kilogrammes.")
    work_order = models.ForeignKey(
        "manufacturing.WorkOrder", null=True, blank=True, on_delete=models.PROTECT, related_name="counter_readings",
        editable=False, help_text="The run the machine was on when it arrived, whose output the movement is.")
    picks_per_inch = models.DecimalField(
        max_digits=6, decimal_places=2, null=True, blank=True, editable=False,
        help_text="The run's fabric specification as it stood: kept, since the specification moves on.")
    grams_per_metre = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True, editable=False)
    metres = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True, editable=False)
    kg = models.DecimalField(max_digits=18, decimal_places=6, null=True, blank=True, editable=False,
                             help_text="The run's output the movement counts for, in kilogrammes.")
    no_run = models.CharField(max_length=255, blank=True, editable=False,
                              help_text="Why the movement is no run's output, when it is not.")
    voided_at = models.DateTimeField(null=True, blank=True, editable=False)
    voided_reason = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ["-read_at", "-id"]
        constraints = [models.CheckConstraint(check=models.Q(value__gte=0), name="counter_reading_not_negative")]

    def __str__(self):
        what = "reset to" if self.is_reset else "read"
        return f"{self.machine.code} {self.get_kind_display().lower()} {what} {format(self.value.normalize(), ',f')}"

    def save(self, *args, **kwargs):
        if self.pk is not None and not self._state.adding:
            raise ValidationError("A counter reading is what the machine said: it is voided, never edited.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A counter reading is not deleted. Void it, saying why.")

    def moment(self):
        """When the counter showed it: the bridge's word, else when it arrived."""
        return self.taken_at or self.read_at

    def held_for_void(self):
        """The machine before the reading, as a new reading takes it: one order for both."""
        return [self.machine]

    @serialised("voided_at", held_first="held_for_void")
    def void(self, reason, by=None):
        reason = (reason or "").strip()
        if self.voided_at is not None:
            raise ValidationError(f"{self} is already voided.")
        if not reason:
            raise ValidationError({"reason": "Say why: a voided reading stays, with its reason."})
        later = latest(self.machine, self.kind)
        if later is not None and later.pk != self.pk:
            raise ValidationError(f"{later} came after it and counts from it: void that first.")
        self.voided_at = timezone.now()
        self.voided_reason = reason[:255]
        fields = ["voided_at", "voided_reason", "updated_at"]
        if by is not None:
            self.updated_by = by
            fields.append("updated_by")
        super().save(update_fields=fields)
        return self


def latest(machine, kind):
    """The counter's standing reading the next one counts from, or None."""
    return CounterReading.objects.filter(machine=machine, kind=kind, voided_at__isnull=True).order_by(
        "-read_at", "-id").first()


def _number(value, what="value"):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError({what: "A counter reads a number."})
    if not number.is_finite() or number < 0:
        raise ValidationError({what: "A counter reads a number, nought or more."})
    if number != number.quantize(Decimal("0.001")):
        raise ValidationError({what: "A counter reads to three places at most."})
    return number


def _machine(code):
    from .machines import Machine

    code = (code or "").strip()
    if not code:
        raise ValidationError({"machine": "Say which machine this is."})
    machine = Machine.objects.filter(code=code).first()
    if machine is None:
        raise ValidationError({"machine": f"No machine {code}."})
    if not machine.is_active:
        raise ValidationError({"machine": f"{code} is not in use."})
    return machine


def _kind(kind):
    if kind not in CounterKind.values:
        raise ValidationError({"kind": f"A counter is one of {', '.join(CounterKind.values)}."})
    return kind


def _local(moment):
    return f"{timezone.localtime(moment):%H:%M on %d %b %Y}"


def _when(taken_at, arrived):
    """When the counter showed the figure, from what its bridge said; a moment still to come is refused."""
    from django.utils.dateparse import parse_datetime

    if taken_at in (None, ""):
        return None
    if isinstance(taken_at, str):
        try:
            parsed = parse_datetime(taken_at.strip())
        except ValueError:
            parsed = None
        if parsed is None:
            raise ValidationError({"taken_at": "When the counter showed it, as a date and time: "
                                               "2026-06-01T10:05:00+05:30."})
        taken_at = parsed
    if timezone.is_naive(taken_at):
        taken_at = timezone.make_aware(taken_at)
    if taken_at > arrived:
        raise ValidationError({"taken_at": f"{_local(taken_at)} has not come: the bridge's clock is ahead of the "
                                           "server's."})
    return taken_at


def running_when(machine, moment):
    """
    (the run on the machine when its counter showed a figure, or None; why none). The run on it now (station.run_on),
    only where nothing that decides which run is on it has changed since that moment: the run now on it came onto the
    floor after it (released, or reopened), or a run that could have been on it then left the floor after it (closed
    or cancelled). Could have been: one naming this machine, or one left to its section's bank, unless the run now on
    it is named on it (a run named on a machine outranks the bank's, so a bank run leaving changed nothing for it).
    Any of those, and which run the machine was on then is not known. Asking only whether the run now on it was
    released after the moment, a bridge that held its readings through an outage gave the run that waited in the bank
    every pick the closed run wove before the changeover (review of O813).
    """
    from .orders import WorkOrder
    from .station import run_on

    try:
        run, why = run_on(machine), ""
    except ValidationError as refused:
        run, why = None, " ".join(refused.messages)
    here = models.Q(operations__machine=machine)
    if run is None or not run.operations.filter(machine=machine).exists():
        here |= models.Q(operations__machine__isnull=True)
    # The runs run_on chooses from, as it filters them, that were on the floor at the moment and are off it now.
    left = WorkOrder.objects.filter(operations__work_centre=machine.work_centre, released_at__lte=moment).filter(
        here).filter(models.Q(closed_at__gt=moment) | models.Q(cancelled_at__gt=moment)).distinct().order_by(
        "pk").first()
    if left is not None:
        how, when = (("closed", left.closed_at) if left.closed_at is not None and left.closed_at > moment
                     else ("cancelled", left.cancelled_at))
        return None, (f"{left.number} was {how} at {_local(when)}, after the counter showed this ({_local(moment)}): "
                      f"which run {machine.code} was on then is not known.")
    if run is None:
        return None, why
    for how, when in (("released", run.released_at), ("reopened", run.reopened_at)):
        if when is not None and when > moment:
            return None, (f"{run.number} was {how} at {_local(when)}, after the counter showed this "
                          f"({_local(moment)}): which run {machine.code} was on then is not known.")
    return run, ""


def output(reading, moved, before, run, why):
    """
    Fill in the run the movement belongs to and what it made: `run`, the run on the machine when the counter showed
    this reading (running_when), and only if it was also the run on it at the reading before.
    """
    from .station import specification_for

    if run is not None and before.running_id != run.pk:
        was = before.running.number if before.running_id else "no run known"
        why = (f"{reading.machine.code} was on {was} when the counter showed the reading before "
               f"({_local(before.moment())}) and on {run.number} at this one: what it moved in between is not one "
               "run's.")
        run = None
    if run is None:
        reading.no_run = why[:255]
        if reading.kind == CounterKind.KG:
            reading.kg = moved
        return
    reading.work_order = run
    if reading.kind == CounterKind.KG:
        reading.kg = moved
        return
    spec = specification_for(run.item, to_date(reading.moment()))
    if spec is None:
        reading.no_run = f"{run} makes {run.item.sku}, which has no fabric specification to turn picks into metres."
        reading.work_order = None
        return
    reading.picks_per_inch = spec.picks_per_inch
    # Frozen at the column's places first, and the kilogrammes worked from the frozen figure: a reader who checks
    # the reading against what it kept gets the same answer.
    reading.grams_per_metre = spec.grams_per_metre().quantize(Decimal("0.0001"))
    # Total first, divided last: the metres and the kilogrammes from the picks, each rounded once.
    reading.metres = (moved * INCH_IN_METRES / spec.picks_per_inch).quantize(Decimal("0.000001"))
    reading.kg = (moved * INCH_IN_METRES * reading.grams_per_metre
                  / (spec.picks_per_inch * GRAMMES_PER_KG)).quantize(Decimal("0.000001"))


def post_reading(machine_code, kind, value, key=None, by=None, taken_at=None):
    """Keep what a machine's counter says, as its bridge posts it (`by`: the bridge's login; `taken_at`: when the
    counter showed it, by the bridge's clock); refuse a total lower than the last, or one taken before it."""
    machine, kind, value = _machine(machine_code), _kind(kind), _number(value)
    arrived = timezone.now()
    taken_at = _when(taken_at, arrived)
    key = (str(key).strip() or None) if key is not None else None
    if key is not None:
        if len(key) > CounterReading._meta.get_field("key").max_length:
            raise ValidationError({"key": "A reading's key is 96 characters or fewer."})
        kept = CounterReading.objects.filter(key=key).first()
        if kept is not None:
            kept.kept_again = True
            return kept
    try:
        with transaction.atomic():
            # The machine first: two readings of one counter at once would each count from the same one.
            lock_rows(machine, refresh=False)
            before = latest(machine, kind)
            if before is not None and value < before.value:
                raise ValidationError({"value": (
                    f"{machine.code}'s {CounterKind(kind).label.lower()} went backwards, from "
                    f"{format(before.value.normalize(), ',f')} to {format(value.normalize(), ',f')}. If the counter "
                    "was reset or replaced, a supervisor records the reset and the bridge posts again.")})
            if before is not None and taken_at is not None and taken_at < before.moment():
                raise ValidationError({"taken_at": (
                    f"Taken at {_local(taken_at)}, before {before} ({_local(before.moment())}), which it would count "
                    "from: the bridge posts its readings in the order the counter showed them.")})
            reading = CounterReading(machine=machine, kind=kind, value=value, key=key, read_at=arrived,
                                     taken_at=taken_at, previous=before, created_by=by, updated_by=by)
            run, why = running_when(machine, reading.moment())
            reading.running = run
            if before is not None:
                reading.moved = value - before.value
                output(reading, reading.moved, before, run, why)
            else:
                reading.no_run = "The counter's first reading: it starts the count."
            reading.save()
            return reading
    except IntegrityError:
        # The same key posted twice at once: the other one kept it.
        kept = CounterReading.objects.filter(key=key).first() if key else None
        if kept is None:
            raise
        kept.kept_again = True
        return kept


def reset(machine, kind, value, reason, by=None):
    """A person's word that the counter was reset or replaced and now reads `value`: the next reading counts from it."""
    kind, value = _kind(kind), _number(value)
    reason = (reason or "").strip()
    if not reason:
        raise ValidationError({"reason": "Say why the counter starts again: reset, replaced, rolled over."})
    with transaction.atomic():
        lock_rows(machine, refresh=False)
        before = latest(machine, kind)
        if before is not None and before.value == value:
            raise ValidationError({"value": f"{machine.code}'s counter already stands at "
                                            f"{format(value.normalize(), ',f')}: there is nothing to reset."})
        now = timezone.now()
        return CounterReading.objects.create(
            machine=machine, kind=kind, value=value, read_at=now, is_reset=True, reason=reason[:255],
            running=running_when(machine, now)[0],
            previous=before, no_run="A reset: the counter starts again here.", created_by=by, updated_by=by)


def counted_for(work_order):
    """
    What the counters say a run made: kilogrammes and metres, against what was weighed and booked off it, good and
    spoiled. The difference is in kilogrammes where the run's item is stocked by weight; a run of sacks counted in
    pieces has none: its counters count the fabric, not the sacks.
    """
    from .daily import kilogramme

    standing = list(work_order.counter_readings.filter(voided_at__isnull=True))
    # Each reading's six places summed, and rounded once.
    kg = sum((row.kg or Decimal("0") for row in standing), Decimal("0")).quantize(Decimal("0.001"))
    metres = sum((row.metres or Decimal("0") for row in standing), Decimal("0")).quantize(Decimal("0.001"))
    stock_uom = work_order.item.uom
    booked = work_order.item.to_stock_quantity(
        work_order.quantity_produced() + work_order.quantity_scrapped(), work_order.uom)
    kilo = kilogramme()
    booked_kg = None
    if kilo is not None and stock_uom.category == kilo.category:
        booked_kg = stock_uom.convert_to(booked, kilo).quantize(Decimal("0.001"))
    return {"kg": kg, "metres": metres, "readings": len(standing), "booked": booked, "booked_uom": stock_uom.code,
            "booked_kg": booked_kg, "difference_kg": (kg - booked_kg) if booked_kg is not None else None}


def last_readings():
    """The last standing reading of every counter, machine by machine: what each bridge said last and when."""
    rows = []
    seen = set()
    for reading in CounterReading.objects.filter(voided_at__isnull=True).select_related(
            "machine", "machine__work_centre", "work_order").order_by("machine__code", "kind", "-read_at", "-id"):
        if (reading.machine_id, reading.kind) in seen:
            continue
        seen.add((reading.machine_id, reading.kind))
        rows.append(reading)
    return rows
