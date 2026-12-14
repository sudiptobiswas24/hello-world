"""
Goods out to a job worker, on a challan: what was sent, what came back,
what is still out, and when it stops being job work.

The outside step on a routing already books the vendor's charge into
the run. What it did not do was let the goods leave the gate. Under
GST, inputs sent for job work go out on a delivery challan, not an
invoice; they have to come back within a year (three for capital
goods) or the sending is treated as a supply on the day it went; and
what went and what came back is reported on ITC-04. None of that could
be answered while the fabric at the laminator was a quantity nobody had
written down.

**A challan moves no stock.** The goods on it were issued to the run
and are in work in progress; the challan is the document that lets
them out of the building, not a transfer of stock. Their value on it
is the value the law asks for, a declared figure, and posting it writes
nothing to the ledger.

**What came back is allocated, not stored.** The vendor's returns are
the outside movements the goods receipt already posts. They are laid
against a step's challans oldest first, as the goods physically go, and
work sent back to the vendor for rework reopens the latest line it was
laid against. Recomputed each time from immutable records, so it gives
the same answer every time it is asked.

**Losses at the job worker are recorded, not assumed.** The trim a
laminator keeps is a quantity somebody states, with a date, and it is
what ITC-04 reports as losses and wastes.

**Once a step has challans, nothing comes back that was not sent.**
Checked when a vendor's work is booked. A step with no challan at all
is a plant that has not started using them, and is left as it was.
"""

import datetime
from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.core.api import plain
from apps.core.models import (
    AuditModel, DocumentSequence, answer_to_its_document, documents_it_answers_to, lock_rows, serialised, to_date,
)

ZERO = Decimal("0")
INPUTS_DAYS = 365
CAPITAL_GOODS_DAYS = 3 * 365


from apps.core.models import takes_back  # noqa: E402  (O354: a correction step)

def _refuse_closed(on_date, doing):
    """What ITC-04 reports, issued or withdrawn, asks the period as an entry would."""
    from apps.accounting.models import AccountingPeriod

    AccountingPeriod.refuse_closed(on_date, doing)


# Asked before a challan is voided, by modules that hold something against
# it (an e-way bill). Each raises to refuse.
CHALLAN_VOID_GUARDS = []


def register_challan_void_guard(guard):
    if guard not in CHALLAN_VOID_GUARDS:
        CHALLAN_VOID_GUARDS.append(guard)


class JobWorkChallan(AuditModel):
    number = models.CharField(max_length=32, blank=True)
    job_worker = models.ForeignKey("core.Party", on_delete=models.PROTECT,
                                   related_name="job_work_challans")
    challan_date = models.DateField()
    vehicle = models.CharField(max_length=32, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    job_worker_gstin = models.CharField(
        max_length=15, blank=True, editable=False,
        help_text="As it stood when the challan was issued.",
    )
    job_worker_state = models.CharField(max_length=2, blank=True, editable=False)
    posted = models.BooleanField(default=False)
    posted_at = models.DateTimeField(null=True, blank=True, editable=False)
    voided_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["challan_date", "id"]
        constraints = [
            models.UniqueConstraint(fields=["number"], condition=~Q(number=""),
                                    name="job_work_challan_number_unique"),
        ]

    def __str__(self):
        return self.number or f"Draft challan {self.pk}"

    def render_pdf(self):
        from .documents import render_challan_pdf

        return render_challan_pdf(self)

    def email_to_job_worker(self, to=None, subject=None, body=None, user=None):
        """The challan to the job worker, once issued and while it stands. Returns the address used."""
        from apps.core.mail import send_document

        if not self.posted or self.voided_at:
            raise ValidationError("Only an issued challan that stands is sent.")
        return send_document(self, self.job_worker, "Job-work challan", to=to, subject=subject, body=body, user=user)

    def save(self, *args, **kwargs):
        # Issuing and voiding write through the base save; anything else
        # touching an issued challan is an edit, and a challan is paper
        # that has already left the gate.
        if self.pk and JobWorkChallan.objects.filter(pk=self.pk, posted=True).exists():
            raise ValidationError(f"{self} is issued. Void it and issue another.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        # The mirror of save(): an issued challan left the gate and is on
        # ITC-04. Voiding withdraws it and keeps the record.
        if JobWorkChallan.objects.filter(pk=self.pk, posted=True).exists():
            raise ValidationError(f"{self} is issued. Void it; it cannot be deleted.")
        return super().delete(*args, **kwargs)

    @serialised("posted")
    def post(self):
        """Issue the challan: numbered, the job worker's registration frozen."""
        from .orders import WorkOrderStatus

        if self.posted:
            raise ValidationError(f"{self} is already issued.")
        lines = list(self.lines.select_related("operation__work_order__item"))
        if not lines:
            raise ValidationError("A challan with nothing on it sends nothing.")
        self.challan_date = to_date(self.challan_date)
        # It posts no entry, so nothing else asks: issued into a closed month,
        # the half-year's ITC-04 already signed off grows a challan.
        _refuse_closed(self.challan_date, f"{self} is not issued on {self.challan_date}")
        # Each run held before its status and its other challans are read:
        # two challans of 600 issued at once each found the other unissued.
        runs = {line.operation.work_order_id: line.operation.work_order for line in lines}
        lock_rows(*runs.values())
        # This challan's own lines count too: two of 600 on one challan for
        # a run that holds 1,100 each found only the other challans.
        going = {}
        for line in lines:
            order = runs[line.operation.work_order_id]
            if order.status != WorkOrderStatus.RELEASED:
                raise ValidationError(f"{order} is not running; nothing of it can go out.")
            going[line.operation_id] = going.get(line.operation_id, ZERO) + line.quantity
            sent, _lost = _on_challans(line.operation)
            # A line is in the run's own unit and the ceiling in the item's
            # stocking unit, as the vendor's receipt compares them: 5 t out
            # on a run of 1.1 t passed as 5 against 1,100 kg.
            out = order.item.to_stock_quantity(sent + going[line.operation_id], order.uom)
            ceiling = order.maximum_output()
            if out > ceiling:
                raise ValidationError(
                    f"{order} holds at most {ceiling} {order.item.uom}, and {out} "
                    "of it would be out on challans."
                )
        from apps.accounting.models import PartyTaxProfile

        # Read afresh rather than through the party's cached relation: a
        # challan freezes the registration as it stands now, and a party
        # object that has been asked before remembers what it was.
        profile = PartyTaxProfile.objects.filter(party_id=self.job_worker_id).first()
        self.job_worker_gstin = profile.gstin if profile else ""
        self.job_worker_state = (profile.gst_state or "") if profile else ""
        self.number = DocumentSequence.next_for(
            "manufacturing.job_work_challan", self.challan_date,
            name="Job Work Challans", prefix="JWC-",
        )
        self.posted = True
        self.posted_at = timezone.now()
        super().save(update_fields=[
            "number", "challan_date", "job_worker_gstin", "job_worker_state",
            "posted", "posted_at", "updated_at",
        ])

    @serialised("posted", "voided_at")
    @takes_back
    def void(self):
        """
        Withdraw a challan issued in error. Only while what is still out
        on the step covers what has come back without it: a challan the
        returns were laid against cannot be taken away from under them.
        """
        if not self.posted or self.voided_at is not None:
            raise ValidationError(f"{self} is not an issued challan.")
        # Withdrawn, it leaves the return of the month it went out in: a
        # closed month's ITC-04 would lose it as surely as issuing grew it.
        _refuse_closed(self.challan_date, f"{self}, issued on {self.challan_date}, is not withdrawn")
        lines = list(self.lines.select_related("operation__work_order"))
        # Held before what came back is read: a withdrawal read nothing back
        # while the vendor's receipt, counting this challan as sent, booked
        # 700 against the 600 the other challan then had out.
        lock_rows(*{line.operation.work_order_id: line.operation.work_order
                    for line in lines}.values())
        for guard in CHALLAN_VOID_GUARDS:
            guard(self)
        for line in lines:
            if line.losses.filter(voided_at__isnull=True).exists():
                raise ValidationError(f"Losses are recorded against {line}.")
            # What the other challans can still account for is what they
            # sent less what the job worker lost of it: 550 back against
            # 600 sent and 100 lost laid 50 kg against nothing.
            sent, lost = _on_challans(line.operation, excluding=self)
            if line.operation.quantity_back() > sent - lost:
                raise ValidationError(
                    f"Work has come back against {self}; it cannot be withdrawn."
                )
            # And by the day (O659): another challan issued after the work came back explains nothing of it.
            unaccounted = first_day_unaccounted(line.operation, self.challan_date, without_challan=self)
            if unaccounted is not None:
                day, out, back = unaccounted
                raise ValidationError(
                    f"Work has come back against {self} by {day}: without it {line.operation} had {plain(out)} "
                    f"out on challans that day and {plain(back)} back. It cannot be withdrawn."
                )
        self.voided_at = timezone.now()
        super().save(update_fields=["voided_at", "updated_at"])


class JobWorkLine(AuditModel):
    challan = models.ForeignKey(JobWorkChallan, on_delete=models.CASCADE, related_name="lines")
    operation = models.ForeignKey(
        "manufacturing.WorkOrderOperation", on_delete=models.PROTECT,
        related_name="challan_lines",
        help_text="The outside step the goods go out for.",
    )
    description = models.CharField(max_length=255)
    hsn_code = models.CharField(max_length=8)
    quantity = models.DecimalField(
        max_digits=18, decimal_places=4,
        help_text="In the run's own unit, the unit the vendor's returns are counted in.",
    )
    value = models.DecimalField(
        max_digits=18, decimal_places=2,
        help_text="The taxable value the challan declares. Not posted anywhere: "
                  "the goods are in work in progress already.",
    )
    tax_rate = models.DecimalField(
        max_digits=5, decimal_places=2,
        help_text="The GST rate the goods would bear if supplied — reported on "
                  "ITC-04, though none is charged.",
    )
    is_capital_goods = models.BooleanField(
        default=False,
        help_text="Capital goods have three years to come back; inputs have one.",
    )

    class Meta:
        ordering = ["challan", "id"]
        constraints = [
            models.CheckConstraint(check=Q(quantity__gt=0) & Q(value__gte=0)
                                   & Q(tax_rate__gte=0), name="job_work_line_sensible"),
        ]

    def __str__(self):
        return f"{self.challan}: {self.description}"

    def locked_before_it(self):
        """The challans it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        return documents_it_answers_to(self, "challan")

    @transaction.atomic
    def save(self, *args, **kwargs):
        from apps.accounting.gst import validate_hsn

        # Shared rule B: the challan it leaves and the one it joins, both held.
        answer_to_its_document(self, "challan", lambda challan: f"{challan} is issued; its lines are fixed.")
        if not self.operation.is_outside:
            raise ValidationError(
                f"{self.operation} is done on our own machines; nothing goes out for it."
            )
        self.hsn_code = validate_hsn(self.hsn_code)
        if not self.hsn_code:
            raise ValidationError("A challan line needs its HSN code.")
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        answer_to_its_document(self, "challan", lambda challan: f"{challan} is issued; its lines are fixed.")
        return super().delete(*args, **kwargs)

    def due_back_by(self):
        days = CAPITAL_GOODS_DAYS if self.is_capital_goods else INPUTS_DAYS
        return self.challan.challan_date + datetime.timedelta(days=days)


class JobWorkLoss(AuditModel):
    """Material the job worker kept as trim or waste, as stated on a date."""

    line = models.ForeignKey(JobWorkLine, on_delete=models.PROTECT, related_name="losses")
    loss_date = models.DateField()
    quantity = models.DecimalField(max_digits=18, decimal_places=4)
    note = models.CharField(max_length=255, blank=True)
    voided_at = models.DateTimeField(
        null=True, blank=True, editable=False,
        help_text="Withdrawn as recorded in error. Kept, and counted nowhere.",
    )

    class Meta:
        ordering = ["loss_date", "id"]
        constraints = [
            models.CheckConstraint(check=Q(quantity__gt=0), name="job_work_loss_positive"),
        ]

    @transaction.atomic
    def save(self, *args, **kwargs):
        if not self._state.adding and not getattr(self, "_voiding", False):
            raise ValidationError("A recorded loss is a fact; void it and record the right one.")
        if not self._state.adding:
            super().save(*args, **kwargs)
            return
        line = self.line
        # The challan and its run held, and so re-read, before either is asked (O662), as the challan's withdrawal
        # holds them before it asks whether losses stand on it. Read before, a challan withdrawn at the same moment
        # passed as issued, and the loss then failed on its line's absence from the allocation, a KeyError.
        lock_rows(line.challan, line.operation.work_order)
        if not line.challan.posted or line.challan.voided_at is not None:
            raise ValidationError(f"{line.challan} is not an issued challan.")
        # Reported on ITC-04 by its own date, and posting no entry.
        _refuse_closed(self.loss_date, f"a loss is not recorded on {to_date(self.loss_date)}")
        day = to_date(self.loss_date)
        if day < line.challan.challan_date:
            raise ValidationError(
                f"{line.challan} went out on {line.challan.challan_date}; nothing on "
                f"it was lost at the job worker on {self.loss_date}."
            )
        state = allocation(line.operation)[line.pk]
        if self.quantity > state["outstanding"]:
            raise ValidationError(
                f"Only {plain(state['outstanding'])} of {line} is still out; {plain(self.quantity)} "
                "cannot have been lost there."
            )
        # And by the day (O661): what is out now says nothing of the day it was lost. 600 out on 1 June, all back
        # on the 3rd and 100 sent back for rework on the 10th has 100 out, and none of it was there on the 5th.
        unaccounted = first_day_unaccounted(line.operation, day, lost=self.quantity)
        if unaccounted is not None:
            when, out, back = unaccounted
            raise ValidationError(
                f"{line.operation} had {plain(out + self.quantity - back)} at the job worker on {when}, so "
                f"{plain(self.quantity)} cannot have been lost there on {day}."
            )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A recorded loss is a fact; void it rather than delete it.")

    @serialised("voided_at")
    @takes_back
    def void(self):
        """
        Withdraw a loss recorded in error; the goods count as still out again. It only adds to what is out, on
        every day from its date, so it asks neither the day nor the run: nothing can come back that this leaves
        unaccounted for.
        """
        if self.voided_at is not None:
            raise ValidationError("This loss is already withdrawn.")
        _refuse_closed(self.loss_date, f"the loss recorded on {self.loss_date} is not withdrawn")
        self.voided_at = timezone.now()
        self.write_past_its_guard(["voided_at"], flag="_voiding")


# -- what came back against what -----------------------------------------


def live_lines(operation, as_of=None):
    lines = JobWorkLine.objects.filter(
        operation=operation, challan__posted=True, challan__voided_at__isnull=True,
    )
    if as_of is not None:
        lines = lines.filter(challan__challan_date__lte=as_of)
    return list(lines.select_related("challan").order_by("challan__challan_date", "challan_id", "id"))


def live_losses(line, as_of=None, standing_on=None):
    """
    The line's losses that stand, by `as_of` if given. `standing_on` takes a loss withdrawn after that day as
    standing, as allocation() takes a movement (O663): what a return for a period ending then reported.
    """
    if standing_on is None:
        losses = line.losses.filter(voided_at__isnull=True)
    else:
        losses = line.losses.all()
    if as_of is not None:
        losses = losses.filter(loss_date__lte=as_of)
    if standing_on is not None:
        losses = [loss for loss in losses if loss.voided_at is None or to_date(loss.voided_at) > standing_on]
    return losses


def allocation(operation, as_of=None, standing_on=None):
    """
    {line id: {sent, back, lost, outstanding, events}} for a step.

    The vendor's movements, in the order they happened, laid against the
    step's challan lines: work back fills the oldest line with something
    still out; work sent back for rework reopens the latest line that
    was filled. `events` is [(movement, quantity)] per line, negative
    for rework sent back. As of a day, only what had happened by then.

    `standing_on` takes a movement voided after that day as standing:
    what a return for a period ending then reported, and keeps reporting
    whenever the void comes (O187). The void is the later period's. A
    loss withdrawn after it stands the same way.

    A loss is laid on its own day, after that day's movements, and that
    day's work back does not fill what it lost (O663).
    Counted from before everything, it took room on its line from work
    that came back before it: 600 out on 1 June, all back on the 3rd, 100
    sent back for rework on the 10th and lost there that day left the line
    reading 100 still out, 100 of the 3rd's laid against no challan; and a
    loss recorded in July moved what June's return had laid.
    """
    lines = live_lines(operation, as_of)
    state = {
        line.pk: {"line": line, "sent": line.quantity, "back": ZERO, "lost": ZERO, "events": []}
        for line in lines
    }
    losses = sorted((loss.loss_date, loss.pk, line.pk, loss.quantity)
                    for line in lines for loss in live_losses(line, as_of, standing_on))
    next_loss = 0  # not `laid`: the loop below unpacks that name from `filled`

    def lose_before(day):
        """Lay every loss dated before `day` (all that are left, for None)."""
        nonlocal next_loss
        while next_loss < len(losses) and (day is None or losses[next_loss][0] < day):
            _when, _pk, line_id, quantity = losses[next_loss]
            state[line_id]["lost"] += quantity
            next_loss += 1

    def lost_on(line_id, day):
        """
        What `line_id` loses on `day` and is not laid yet: that day's work back cannot fill it, as
        first_day_unaccounted counts the day's end. 12 lost on a line of 600 the day 700 came back leaves 588
        of it back, not 600 back and 12 lost besides; work sent back for rework that day still reopens it first.
        """
        return sum((quantity for when, _pk, lost_line, quantity in losses[next_loss:]
                    if when == day and lost_line == line_id), ZERO)
    filled = []  # (line id, quantity) in the order it was laid
    if standing_on is None:
        movements = operation.outside_receipts()
    else:
        movements = operation.outside_movements.filter(posted=True).select_related("voided_entry")
    if as_of is not None:
        movements = movements.filter(movement_date__lte=as_of)
    movements = movements.order_by("movement_date", "id")
    if standing_on is not None:
        movements = [movement for movement in movements
                     if movement.voided_at is None or movement.void_date() > standing_on]
    for movement in movements:
        day = to_date(movement.movement_date)
        lose_before(day)
        quantity = movement.quantity
        if movement.is_return:
            while quantity > 0 and filled:
                line_id, laid = filled.pop()
                take = min(laid, quantity)
                state[line_id]["back"] -= take
                state[line_id]["events"].append((movement, -take))
                quantity -= take
                if laid > take:
                    filled.append((line_id, laid - take))
            continue
        for line in lines:
            row = state[line.pk]
            room = row["sent"] - row["back"] - row["lost"] - lost_on(line.pk, day)
            if room <= 0:
                continue
            take = min(room, quantity)
            row["back"] += take
            row["events"].append((movement, take))
            filled.append((line.pk, take))
            quantity -= take
            if quantity <= 0:
                break
    lose_before(None)
    for row in state.values():
        row["outstanding"] = row["sent"] - row["back"] - row["lost"]
    return state


def _on_challans(operation, excluding=None):
    """
    (sent, lost) on the step's issued challans that stand, leaving out
    `excluding`: what they can account for coming back is the difference.
    Asked by the receipt, the challan's issue and its void alike.
    """
    lines = JobWorkLine.objects.filter(
        operation=operation, challan__posted=True, challan__voided_at__isnull=True,
    )
    if excluding is not None:
        lines = lines.exclude(challan=excluding)
    lines = list(lines)
    sent = sum((line.quantity for line in lines), ZERO)
    lost = sum((loss.quantity for line in lines for loss in live_losses(line)), ZERO)
    return sent, lost


def check_back_was_sent(operation, quantity, on_date):
    """
    Refuse work back that was never sent, once a step uses challans: in all, and by the day it came
    (first_day_unaccounted).

    Called by the goods receipt before it books the vendor's work.
    """
    sent, lost = _on_challans(operation)
    if not sent:
        return
    back = operation.quantity_back()
    if back + Decimal(quantity) > sent - lost:
        raise ValidationError(
            f"{operation} has {plain(sent - lost - back)} still out on challans, so "
            f"{plain(quantity)} cannot have come back. Issue a challan for what was sent."
        )
    on_date = to_date(on_date)
    unaccounted = first_day_unaccounted(operation, on_date, back=Decimal(quantity))
    if unaccounted is not None:
        day, out, came = unaccounted
        raise ValidationError(
            f"{operation} had {plain(out)} out on challans on {day}, and with {plain(quantity)} back on {on_date} "
            f"would have had {plain(came)} back by then. A challan is dated the day its goods went out, and "
            "nothing comes back before it."
        )


def first_day_unaccounted(operation, since, *, back=ZERO, lost=ZERO, without_challan=None,
                          without_movement=None, against_challans=True):
    """
    The step replayed by the day (O659): the first day from `since` on which, at the day's end, more had
    come back than its challans then had out, less what the job worker lost of it, or less than nothing
    was back. `back` is booked on `since` (negative for work sent back for rework) and `lost` is lost at the
    job worker on it; `without_challan` is withdrawn and `without_movement` voided. (day, out, back) as
    changed, or None.

    Everything that moves either side asks it: work booked back, work sent back for rework, a challan
    withdrawn, a movement voided, a loss recorded (O661); a loss withdrawn only adds to what is out. Each
    asked its totals before, and totals are only the last day's answer: 600 back on 22 May against a
    challan of 1 June passed, as it was no more than the challan sent, and ITC-04 laid it against a
    challan that went out ten days later. One day's change moves every day after it, so every day from
    `since` is asked. A step booked back before its first challan (one that began using challans in the
    middle of a run) reads so on those days, as in all it always has.
    `against_challans` is False for what only takes work back, which cannot leave more back than went out.
    """
    days = defaultdict(lambda: [ZERO, ZERO])  # [out, back] moved that day
    lines = JobWorkLine.objects.filter(operation=operation, challan__posted=True, challan__voided_at__isnull=True)
    if without_challan is not None:
        lines = lines.exclude(challan=without_challan)
    for line in lines.select_related("challan"):
        days[line.challan.challan_date][0] += line.quantity
        for loss in live_losses(line):
            days[to_date(loss.loss_date)][0] -= loss.quantity
    movements = operation.outside_receipts()
    if without_movement is not None:
        movements = movements.exclude(pk=without_movement.pk)
    for movement in movements:
        days[movement.movement_date][1] += -movement.quantity if movement.is_return else movement.quantity
    days[since][1] += back
    days[since][0] -= lost
    out = came = ZERO
    for day in sorted(days):
        out += days[day][0]
        came += days[day][1]
        if day >= since and (came < 0 or (against_challans and came > out)):
            return day, out, came
    return None


def still_out(as_of=None, within_days=30):
    """
    Every challan line with goods still out, with the day they must be
    back by, soonest first — and whether that day has passed, when the
    sending is treated as a supply on the day the goods left.
    """
    as_of = to_date(as_of) or timezone.localdate()
    operations = {
        line.operation_id: line.operation
        for line in JobWorkLine.objects.filter(
            challan__posted=True, challan__voided_at__isnull=True,
        ).select_related("operation")
    }
    rows = []
    for operation in operations.values():
        for row in allocation(operation, as_of).values():
            if row["outstanding"] <= 0:
                continue
            line = row["line"]
            due = line.due_back_by()
            rows.append({
                "line": line, "challan": line.challan, "outstanding": row["outstanding"],
                "due_back_by": due, "overdue": due < as_of,
                "due_soon": as_of <= due <= as_of + datetime.timedelta(days=within_days),
            })
    return sorted(rows, key=lambda row: (row["due_back_by"], row["challan"].number))
