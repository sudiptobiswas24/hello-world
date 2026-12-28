"""
What each machine should make in a shift, and yesterday read against it
and against the specification's stage norms (O736).

The morning report (daily.py) says what each section made. It cannot say
whether that was a good day: a loom that made 90 kg on a shift is fine if
it is rated for 90 and a stoppage if it is rated for 140, and a tape line
that lost 4% is fine on a specification that allows 4% and burning polymer
on one that allows 3%. This puts the three side by side, by machine and
shift, with who ran it:

- **The target** is a dated row: what one machine of a section, or one
  machine, should make in one shift, or in one named shift. The most
  particular row in force on the day answers (the machine and the shift,
  then the machine, then the section and the shift, then the section). It
  is superseded from a date, never edited (quoting.DatedRate), and never
  entered from a day gone by (O817), so last month's report still reads
  against last month's target.
- **The norm** is the specification the run's bill was computed from
  (traveller.specification_of), as the run was released against it (kept on
  the run, WorkOrder.norms: a specification is edited in place, and an edit
  must not move a past day's reading), at the stage the machine's section does:
  extrusion, weaving, lamination, BOPP and conversion waste, each "of what
  is fed in", so the actual is what was booked spoiled over everything that
  came off (good and spoiled). A section says its stage (WorkCentre.stage);
  one that does not is taken to do what its run makes: tape is extruded,
  fabric woven, a sack cut and stitched.
- **The blend** of a tape run (masterbatch and regrind per cent) is what was
  issued to the run up to the day, against its specification as released.

What was never booked, as output or as spoiled, is not here: the material
issued to a run and never accounted for is its material variance, read on
the run. A machine with a target that booked nothing on a shift is a row
of its own with nothing made: the day it stood is the day worth reading.

Who ran it is the entry's own shift and operator where the entry names
them, else what the station weighed it with: the roll's weaver (or who
weighed it), the doff's or the bag count's operator.
"""

from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.models import lock_rows

from .quoting import STAGE_NAMES, DatedRate

ZERO = Decimal("0")
HUNDRED = Decimal("100")
PERCENT = Decimal("0.01")
THOUSANDTH = Decimal("0.001")

# The stage a specification's waste norm is stated for, and where it is kept on which specification.
NORMS = {
    "tape": ("tapespecification", "extrusion_waste_percent"),
    "weaving": ("fabricspecification", "weaving_waste_percent"),
    "lamination": ("bagspecification", "lamination_waste_percent"),
    "printing": ("bagspecification", "bopp_waste_percent"),
    "cutting": ("bagspecification", "conversion_waste_percent"),
}
# What a section with no stage of its own is taken to do: what its run makes.
INFERRED = {"tapespecification": "tape", "fabricspecification": "weaving", "bagspecification": "cutting"}


class ProductionTarget(DatedRate):
    """What one machine should make in one shift, from a day."""

    SUPERSEDE_WORDS = (
        "A target is what each day's production was read against from its date. Enter a new one from "
        "the day it changes.")

    work_centre = models.ForeignKey("manufacturing.WorkCentre", on_delete=models.PROTECT,
                                    related_name="targets")
    machine = models.ForeignKey(
        "manufacturing.Machine", null=True, blank=True, on_delete=models.PROTECT, related_name="targets",
        help_text="One machine's own target. Blank: each machine of the section.")
    shift = models.ForeignKey(
        "manufacturing.Shift", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="One shift's own target, where the night shift is not expected to make what the day does. "
                  "Blank: each shift.")
    quantity = models.DecimalField(
        max_digits=14, decimal_places=3,
        help_text="What one machine should make in one shift, in the unit beside it.")
    uom = models.ForeignKey("core.UnitOfMeasure", on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["work_centre__code", "-valid_from", "id"]
        constraints = [
            models.CheckConstraint(check=Q(quantity__gt=0), name="production_target_positive"),
        ]

    def __str__(self):
        where = self.machine.code if self.machine_id else self.work_centre.code
        when = f", {self.shift.code} shift" if self.shift_id else ""
        return f"{where}{when}: {self.quantity} {self.uom} from {self.valid_from}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            return super().save(*args, **kwargs)  # refused there: superseded, never rewritten
        with transaction.atomic():
            # The section held: two targets for the same slot and day made at once each found none.
            lock_rows(self.work_centre)
            if self.machine_id is not None:
                self.machine.check_in(self.work_centre)
            twin = ProductionTarget.objects.filter(
                work_centre=self.work_centre, machine=self.machine, shift=self.shift,
                valid_from=self.valid_from).first()
            if twin is not None:
                raise ValidationError(f"{twin} already stands; a second from the same day would leave the "
                                      "report to pick one.")
            # O817: from a day gone by, it would re-read every day since against itself, which is what the refused
            # edit would have done. A target is what each day was read against: it starts today or later. Not
            # correction_date(), which refuses a day still to come, and a target from next month is one.
            today = timezone.localdate()
            if self.valid_from < today:
                raise ValidationError({"valid_from": [
                    f"From {self.valid_from:%d %b %Y} it would re-read every day since against itself; the days "
                    f"already read stay read against what stood then. Enter it from today ({today:%d %b %Y}) or a "
                    "day to come."]})
            super().save(*args, **kwargs)

    @staticmethod
    def answering(machine, shift, day, targets):
        """The most particular target in force for this machine and shift on `day`, from `targets`."""
        standing = [t for t in targets if t.work_centre_id == machine.work_centre_id and t.valid_from <= day
                    and t.machine_id in (None, machine.pk)
                    and t.shift_id in (None, shift.pk if shift is not None else None)]
        if not standing:
            return None
        return max(standing, key=lambda t: (t.machine_id is not None, t.shift_id is not None, t.valid_from))


def stage_of(entry, spec):
    """The stage the entry's machine does: its section's, else what the run makes."""
    centre = entry.work_centre or (entry.machine.work_centre if entry.machine_id else None)
    if centre is not None and centre.stage:
        return centre.stage
    return INFERRED.get(spec._meta.model_name) if spec is not None else None


def norms_of(spec):
    """
    What a specification allows, as a run is released against it: the waste per cent at each stage it states, and
    a tape's blend (the masterbatch and regrind item, and per cent). WorkOrder.release keeps it on the run.
    """
    if spec is None:
        return {"waste": {}, "blend": {}}

    def kept(field):
        """The figure as its column stores it: the specification in hand may hold what was typed, 3 for 3.00."""
        value = getattr(spec, field)
        if value is None:
            return None
        return str(Decimal(value).quantize(Decimal(1).scaleb(-spec._meta.get_field(field).decimal_places)))

    model = spec._meta.model_name
    waste = {}
    for stage, (owner, field) in NORMS.items():
        if owner != model:
            continue
        if stage == "printing" and not spec.bopp_film_item_id:
            continue  # printed straight on the fabric: no film, no film's waste
        value = kept(field)
        if value is not None:
            waste[stage] = value
    blend = {}
    if model == "tapespecification":
        for key, item_id, field in (("masterbatch", spec.masterbatch_item_id, "masterbatch_percent"),
                                    ("regrind", spec.regrind_item_id, "regrind_percent")):
            if item_id is None and not getattr(spec, field):
                continue
            blend[key] = {"item": item_id, "percent": kept(field)}
    return {"waste": waste, "blend": blend}


def norm_for(stage, norms):
    """The waste allowance at `stage` in `norms` (norms_of), per cent, or None where none is stated."""
    value = norms.get("waste", {}).get(stage) if stage else None
    return Decimal(value) if value is not None else None


def _specifications():
    from .traveller import specification_of

    found = {}

    def of(order):
        if order.pk not in found:
            found[order.pk] = specification_of(order)
        return found[order.pk]
    return of


def _norms(spec_of):
    """
    A run's norms: those it was released against, or, for a run released before they were kept and a draft, its
    specification's as they stand (as WorkOrder.wip reads the setting for a run released before it kept one).
    """
    found = {}

    def of(order):
        if order.pk not in found:
            found[order.pk] = order.norms if order.norms is not None else norms_of(spec_of(order))
        return found[order.pk]
    return of


def attribution(entries):
    """{entry id: (shift, [operators])}: the entry's own, else what the station weighed it with."""
    from .conversion import BagCount
    from .rolls import FabricRoll
    from .station_tape import TapeDoff

    found = {entry.pk: (entry.shift, [entry.operator] if entry.operator_id else []) for entry in entries}
    loose = [pk for pk, (shift, people) in found.items() if shift is None or not people]
    if not loose:
        return found
    weighed = defaultdict(list)
    for roll in FabricRoll.objects.filter(entry__in=loose).select_related("shift", "woven_by__party",
                                                                         "weighed_by__party"):
        weighed[roll.entry_id].append((roll.shift, roll.woven_by or roll.weighed_by))
    for doff in TapeDoff.objects.filter(entry__in=loose, voided_at__isnull=True).select_related(
            "shift", "weighed_by__party"):
        weighed[doff.entry_id].append((doff.shift, doff.weighed_by))
    for count in BagCount.objects.filter(entry__in=loose).select_related("shift", "operator__party"):
        weighed[count.entry_id].append((count.shift, count.operator))
    for pk in loose:
        shift, people = found[pk]
        shifts = {row[0] for row in weighed.get(pk, []) if row[0] is not None}
        if shift is None and len(shifts) == 1:
            shift = shifts.pop()
        if not people:
            people = list({row[1].pk: row[1] for row in weighed.get(pk, []) if row[1] is not None}.values())
        found[pk] = (shift, people)
    return found


def _blend(order, day, norms):
    """{masterbatch, regrind: (actual per cent, norm per cent)} of a tape run as issued to it up to `day`."""
    blend = norms.get("blend", {})
    if not blend:
        return {}
    issued, total = defaultdict(lambda: ZERO), ZERO
    for issue in order.posted_issues().filter(issue_date__lte=day):
        for line in issue.lines.select_related("item", "uom"):
            kg = line.stock_quantity() * issue.sign()
            issued[line.item_id] += kg
            total += kg
    found = {}
    for key in ("masterbatch", "regrind"):
        if key not in blend:
            continue
        item_id, norm = blend[key]["item"], blend[key]["percent"]
        actual = (issued[item_id] / total * HUNDRED).quantize(PERCENT) if total and item_id else None
        found[key] = (actual, Decimal(norm) if norm is not None else None)
    return found


def _posted(start, end):
    from .orders import ProductionEntry

    return list(ProductionEntry.objects.filter(
        posted=True, voided_at__isnull=True, entry_date__gte=start, entry_date__lte=end,
    ).select_related("work_order__item__uom", "work_order__bom", "uom", "machine__work_centre", "work_centre",
                     "shift", "operator__party", "stock_movement").order_by("pk"))


def _kilograms(entries, day):
    from .daily import kilogramme, kilograms_of, weighed

    kg, per_kg, scale = kilogramme(), {}, weighed(entries)

    def of(entry, quantity):
        """`quantity` of the entry's own unit, in kg, or None where nothing converts it."""
        whole = kilograms_of(entry, kg, day, per_kg, scale)
        counted = entry.quantity_produced
        if whole is None:
            return None
        if quantity == counted:
            return whole
        if counted:
            return whole * quantity / counted
        # Scrap alone: through the item's own conversion, which kilograms_of reads for the produced figure.
        item = entry.work_order.item
        factor = per_kg.get(item.pk)
        if factor:
            return entry.uom.convert_to(quantity, item.uom) / factor
        return None
    return of


def _in_target_unit(target, made, kg, unit):
    """What was made, in the target's unit, or None where the two do not measure the same thing."""
    if target.uom.code == unit:
        return made
    if target.uom.category == "weight" and kg is not None:
        from .daily import kilogramme

        kilo = kilogramme()
        return kilo.convert_to(kg, target.uom) if kilo is not None else None
    return None


class _ShiftsTogether:
    """The targets of the shifts a machine's unplaced output could have been made on, added: one unit, or none."""

    def __init__(self, quantity, uom):
        self.quantity, self.uom = quantity, uom


def _together(targets):
    if not targets or len({target.uom_id for target in targets}) != 1:
        return None
    return _ShiftsTogether(sum((target.quantity for target in targets), ZERO), targets[0].uom)


def daily_against_target(day):
    """
    A row a machine and shift: what it made on `day` and who ran it, its waste against the specification's
    norm, and what it made against its target. Every active machine with a target in force has a row for
    every active shift, made or not. What was entered against a section without naming a machine is a row of
    the section's, with no machine and no target, rather than left out: a day's output the report cannot place
    is still output. What a machine booked naming no shift is its own row too, read against the targets of the
    shifts that booked nothing of their own, added (O816): those shifts are not listed apart at 0%.
    """
    from .machines import Machine
    from .shifts import Shift

    entries = _posted(day, day)
    who = attribution(entries)
    spec_of = _specifications()
    norms_of_run = _norms(spec_of)
    kg_of = _kilograms(entries, day)
    targets = list(ProductionTarget.objects.filter(valid_from__lte=day).select_related("uom"))

    cells = {}
    for entry in entries:
        shift, people = who[entry.pk]
        centre = entry.machine.work_centre if entry.machine_id else entry.work_centre
        # A machine's own row; else its section's, keyed apart from any machine's.
        where = entry.machine_id or f"section-{centre.pk if centre else 0}"
        key = (where, shift.pk if shift is not None else None, entry.uom.code)
        cell = cells.setdefault(key, {
            "machine": entry.machine, "centre": centre, "shift": shift, "unit": entry.uom.code,
            "made": ZERO, "scrapped": ZERO,
            "kg": ZERO, "scrapped_kg": ZERO, "weighed": True, "allowed_kg": ZERO, "normed_kg": ZERO,
            "people": {}, "runs": {}, "stages": set()})
        cell["made"] += entry.quantity_produced
        cell["scrapped"] += entry.quantity_scrapped
        made_kg = kg_of(entry, entry.quantity_produced) if entry.quantity_produced else ZERO
        lost_kg = kg_of(entry, entry.quantity_scrapped) if entry.quantity_scrapped else ZERO
        if made_kg is None or lost_kg is None:
            cell["weighed"] = False
        else:
            cell["kg"] += made_kg
            cell["scrapped_kg"] += lost_kg
            stage = stage_of(entry, spec_of(entry.work_order))
            norm = norm_for(stage, norms_of_run(entry.work_order))
            if stage:
                cell["stages"].add(stage)
            if norm is not None:
                cell["allowed_kg"] += (made_kg + lost_kg) * norm / HUNDRED
                cell["normed_kg"] += made_kg + lost_kg
        for person in people:
            name = person.party.name
            cell["people"][name] = cell["people"].get(name, ZERO) + entry.quantity_produced
        cell["runs"][entry.work_order_id] = entry.work_order

    shifts = list(Shift.objects.filter(is_active=True).order_by("starts_at", "code"))
    targeted = {t.work_centre_id for t in targets}
    # O816: what a machine booked naming no shift, and that nothing placed on one, was made on one of the shifts
    # that booked nothing of their own. It is read against their targets together; listed apart as well, each
    # read 0% beside a row holding the output with no target at all.
    unplaced = defaultdict(list)
    for cell in cells.values():
        if cell["machine"] is not None and cell["shift"] is None:
            unplaced[cell["machine"].pk].append(cell)
    for machine in Machine.objects.filter(is_active=True, work_centre_id__in=targeted).select_related(
            "work_centre"):
        for shift in shifts:
            target = ProductionTarget.answering(machine, shift, day, targets)
            if target is None:
                continue
            if not any(key[0] == machine.pk and key[1] == shift.pk for key in cells):
                if unplaced.get(machine.pk):
                    for cell in unplaced[machine.pk]:
                        cell.setdefault("shift_targets", []).append(target)
                    continue
                cells[(machine.pk, shift.pk, target.uom.code)] = {
                    "machine": machine, "centre": machine.work_centre, "shift": shift, "unit": target.uom.code,
                    "made": ZERO, "scrapped": ZERO,
                    "kg": ZERO, "scrapped_kg": ZERO, "weighed": True, "allowed_kg": ZERO, "normed_kg": ZERO,
                    "people": {}, "runs": {}, "stages": set()}

    rows = []
    for cell in cells.values():
        machine, centre, shift = cell["machine"], cell["centre"], cell["shift"]
        whole = cell["made"] + cell["scrapped"]
        through_kg = cell["kg"] + cell["scrapped_kg"]
        waste = (cell["scrapped"] / whole * HUNDRED).quantize(PERCENT) if whole else None
        norm = (cell["allowed_kg"] / cell["normed_kg"] * HUNDRED).quantize(PERCENT) \
            if cell["normed_kg"] and cell["normed_kg"] == through_kg else None
        # A target is a machine's: a section's output with no machine on it has none to be read against.
        target = ProductionTarget.answering(machine, shift, day, targets) \
            if shift is not None and machine is not None else _together(cell.get("shift_targets", []))
        against = _in_target_unit(target, cell["made"], cell["kg"] if cell["weighed"] else None, cell["unit"]) \
            if target is not None else None
        blend = {}
        for order in cell["runs"].values():
            blend.update(_blend(order, day, norms_of_run(order)))
        people = cell["people"]
        rows.append({
            "id": f"{machine.pk if machine else 's' + str(centre.pk if centre else 0)}-{shift.pk if shift else 0}"
                  f"-{cell['unit']}",
            "section": centre.code if centre else "", "machine": machine.code if machine else "",
            "stage": ", ".join(STAGE_NAMES.get(stage, stage) for stage in sorted(cell["stages"])),
            "shift": shift.code if shift is not None else "",
            "operators": ", ".join(
                f"{name} {format(quantity.normalize(), 'f')}" if len(people) > 1 else name
                for name, quantity in sorted(people.items())),
            "unit": cell["unit"], "made": cell["made"], "scrapped": cell["scrapped"],
            "kg": cell["kg"].quantize(THOUSANDTH) if cell["weighed"] else None,
            "waste_percent": waste, "norm_percent": norm,
            "over_norm": (waste - norm) if waste is not None and norm is not None else None,
            "target": target.quantity if target is not None else None,
            "target_unit": target.uom.code if target is not None else "",
            "attainment_percent": (against / target.quantity * HUNDRED).quantize(PERCENT)
            if against is not None else None,
            "masterbatch_percent": blend.get("masterbatch", (None, None))[0],
            "masterbatch_norm": blend.get("masterbatch", (None, None))[1],
            "regrind_percent": blend.get("regrind", (None, None))[0],
            "regrind_norm": blend.get("regrind", (None, None))[1],
        })
    return sorted(rows, key=lambda row: (row["section"], row["machine"], row["shift"] == "", row["shift"]))


def stage_wastage(start, end):
    """
    A row a stage and section over the window: what came off it, what it lost, what its specifications
    allowed, and the difference, in kilogrammes and in what the runs booked it at. The value lost is the
    scrap each entry posted (its frozen unit cost times what it spoiled); the difference is valued at what a
    kilogramme off that stage was booked at, total first and divided last.
    """
    from apps.inventory.costing import to_paisa

    if end < start:
        raise ValidationError(f"A window from {start} to {end} runs backwards; it would show no loss at all.")
    entries = _posted(start, end)
    spec_of = _specifications()
    norms_of_run = _norms(spec_of)
    cells = {}
    for entry in entries:
        kg_of = _kilograms([entry], entry.entry_date)
        made_kg = kg_of(entry, entry.quantity_produced) if entry.quantity_produced else ZERO
        lost_kg = kg_of(entry, entry.quantity_scrapped) if entry.quantity_scrapped else ZERO
        stage = stage_of(entry, spec_of(entry.work_order)) or ""
        centre = entry.work_centre or (entry.machine.work_centre if entry.machine_id else None)
        key = (stage, centre.pk if centre else None)
        cell = cells.setdefault(key, {"stage": stage, "centre": centre, "through_kg": ZERO, "lost_kg": ZERO,
                                      "allowed_kg": ZERO, "normed_kg": ZERO, "lost_value": ZERO,
                                      "through_value": ZERO, "unweighed": 0})
        if made_kg is None or lost_kg is None:
            cell["unweighed"] += 1
            continue
        if not (made_kg or lost_kg):
            continue  # waste collected or by-products alone: nothing came off the stage
        cell["through_kg"] += made_kg + lost_kg
        cell["lost_kg"] += lost_kg
        # What the entry booked, each side rounded as it was posted: the scrap at its frozen unit cost, the
        # output at its stock movement's value.
        lost_value = to_paisa((entry.unit_cost or ZERO) * entry.scrapped_stock_quantity())
        cell["lost_value"] += lost_value
        cell["through_value"] += lost_value + (entry.stock_movement.value if entry.stock_movement_id else ZERO)
        norm = norm_for(stage, norms_of_run(entry.work_order))
        if norm is not None:
            cell["allowed_kg"] += (made_kg + lost_kg) * norm / HUNDRED
            cell["normed_kg"] += made_kg + lost_kg

    rows = []
    for cell in cells.values():
        if not cell["through_kg"] and not cell["unweighed"]:
            continue
        through, lost = cell["through_kg"], cell["lost_kg"]
        normed = cell["normed_kg"] == through and through > 0
        allowed = cell["allowed_kg"] if normed else None
        over = (lost - allowed) if allowed is not None else None
        rows.append({
            "id": f"{cell['stage']}-{cell['centre'].pk if cell['centre'] else 0}",
            "stage": cell["stage"], "stage_name": STAGE_NAMES.get(cell["stage"], "Not said"),
            "section": cell["centre"].code if cell["centre"] else "",
            "through_kg": through.quantize(THOUSANDTH), "lost_kg": lost.quantize(THOUSANDTH),
            "lost_percent": (lost / through * HUNDRED).quantize(PERCENT) if through else None,
            "norm_percent": (cell["allowed_kg"] / through * HUNDRED).quantize(PERCENT) if normed else None,
            "allowed_kg": allowed.quantize(THOUSANDTH) if allowed is not None else None,
            "over_kg": over.quantize(THOUSANDTH) if over is not None else None,
            "lost_value": cell["lost_value"],
            "over_value": to_paisa(over * cell["through_value"] / through) if over is not None and through else None,
            "unweighed": cell["unweighed"],
        })
    return sorted(rows, key=lambda row: (row["stage"], row["section"]))
