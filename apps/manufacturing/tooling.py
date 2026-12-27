"""
The things a plant owns that wear out, and the artwork they carry.

A printing cylinder is not a machine and it is not a material. It is
engraved for one customer's design, it fits one press, it prints a
finite number of bags before the engraving goes and it has to be
re-chromed, and when a plant loses track of how much life is left in
one it finds out in the middle of a fifty-thousand-sack run. Cutting
dies, loom reeds and extruder screens are the same shape of thing.

**Life is derived from what was printed, never counted down.** A
stored remaining-impressions field is the classic drifting copy: it is
wrong the moment a run is voided, and nothing says so. Every use is a
row, the row hangs off the production booking that caused it, and
voiding that booking takes the wear back with it.

**A cylinder belongs to a design, and a design belongs to a
customer.** That is the whole reason the plant cannot simply buy more
printing capacity when a press is busy — the cylinders for Ultratech's
artwork do not print Ambuja's sacks. Modelling the design separately
from the cylinder is what lets a planner see that four of the six
cylinders for one customer are nearly worn while the press itself is
half idle.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.core.models import AuditModel, day_that_has_come, lock_rows, serialised, takes_back, to_date

ZERO = Decimal("0")
ONE_HUNDRED = Decimal("100")


class PrintDesign(AuditModel):
    """
    One customer's artwork, as the press prints it: its colours and its cylinders.

    Whether the customer approved it is read off the artwork in sales (O822): the latest version they were sent,
    with who approved it and when, because "who signed off the artwork" is the first question asked when fifty
    thousand sacks come back with the wrong shade of blue on them. Kept once, there, the release gate
    (sales.artwork.refuse_unapproved_artwork) and the planner's readiness read the same answer: a design approved
    here while the customer's v2 still waited in sales read as ready to print.
    """

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=255)
    customer = models.ForeignKey(
        "core.Party", on_delete=models.PROTECT, related_name="print_designs",
        help_text="Whose artwork it is. A design nobody owns is a design "
                  "nobody can approve.",
    )
    colours = models.PositiveSmallIntegerField(
        default=1,
        help_text="How many colours it prints in. One cylinder a colour, so "
                  "this is also how many cylinders a full set is.",
    )
    artwork_reference = models.CharField(
        max_length=255, blank=True,
        help_text="Where the approved file lives. A reference rather than the "
                  "file: this module has no business being a document store.",
    )
    engraving_lead_days = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text="Days from ordering a cylinder to having it at the press. What a "
                  "run waits for when its set is short and nothing is on order.")
    artwork = models.ForeignKey(
        "sales.Artwork", null=True, blank=True, on_delete=models.PROTECT, related_name="print_designs",
        help_text="The customer's artwork in sales: its latest version sent to them, approved, is what lets this "
                  "design be printed.")
    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["customer", "code"]

    def __str__(self):
        return f"{self.code} - {self.name}"

    def save(self, *args, **kwargs):
        if self.artwork_id is not None and self.artwork.customer_id != self.customer_id:
            raise ValidationError({"artwork": [
                f"{self.artwork.title} is {self.artwork.customer.name}'s artwork, and this design is "
                f"{self.customer.name}'s."]})
        if self.pk is not None:
            self.refuse_another_bags_artwork(
                self.bag_specifications.select_related("bag_item").order_by("pk"), "artwork")
        super().save(*args, **kwargs)

    def refuse_another_bags_artwork(self, specifications, field):
        """
        A design is approved by the artwork of the bag it prints, not another bag's of the same customer: named on
        the laminated sack's design, the 25 kg sack's approved v1 read approved and ready while the laminated sack's
        own v2 waited on the customer (review of O822). One rule, asked from both sides: the design naming an
        artwork (every specification printed with it), and a specification naming the design (that one). A design
        printing no bag yet may name any of its customer's artworks; the first specification to name it is asked.
        """
        if self.artwork_id is None:
            return
        for spec in specifications:
            if spec.bag_item_id != self.artwork.item_id:
                raise ValidationError({field: [
                    f"{self.code} names {self.artwork.title}, the artwork of {self.artwork.item.sku}, and "
                    f"{spec.code} is {spec.bag_item.sku}: a design is approved by the artwork of the bag it prints, "
                    "not another bag's."]})

    def approval(self):
        """The version of its artwork the customer approved, as the release gate reads it, or None."""
        from apps.sales.artwork import VersionStatus

        if self.artwork_id is None or not self.artwork.is_active:
            return None
        shown = self.artwork.latest_shown()
        return shown if shown is not None and shown.status == VersionStatus.APPROVED else None

    def is_approved(self):
        return self.approval() is not None

    def cylinder_set(self):
        """
        The cylinders that print this design, and whether it is a full
        set.

        A four-colour design with three usable cylinders cannot be
        printed at all, and the plant that finds that out at the press
        has already changed over.
        """
        usable = tools_for(self)
        return {
            "design": self,
            "colours": self.colours,
            "tools": usable,
            "complete": len(usable) >= self.colours,
            "short_by": max(self.colours - len(usable), 0),
        }

    def readiness(self, on_date):
        """
        (the first day a full set can be at the press, why not sooner).

        Today where the set is there; the day the last cylinder it
        needs arrives where they are on order; engraving's lead time
        from today for any still to be ordered. None where nobody can
        say: artwork not approved, or cylinders to order and no lead
        time given.
        """
        import datetime

        if self.artwork_id is None:
            return None, f"{self.code} names no artwork of the customer's in sales, so nothing says it is approved"
        if not self.is_approved():
            return None, f"{self.code}'s artwork is not approved"
        short = self.colours - len(tools_for(self))
        if short <= 0:
            return on_date, ""
        coming = sorted(tool.expected_on for tool in self.tools.filter(
            status=ToolStatus.ORDERED, expected_on__isnull=False))[:short]
        dates = list(coming)
        missing = short - len(coming)
        if missing:
            if self.engraving_lead_days is None:
                return None, (f"{self.code} is {missing} cylinder(s) short with none on "
                              "order and no engraving lead time")
            dates.append(on_date + datetime.timedelta(days=self.engraving_lead_days))
        ready = max([on_date, *dates])
        return ready, (f"{self.code} has {self.colours - short} of {self.colours} cylinders; "
                       f"the set is at the press on {ready}")


class ToolKind(models.TextChoices):
    CYLINDER = "cylinder", "Printing cylinder"
    DIE = "die", "Cutting die"
    REED = "reed", "Loom reed"
    SCREEN = "screen", "Extruder screen"
    OTHER = "other", "Other"


class ToolStatus(models.TextChoices):
    AVAILABLE = "available", "Available"
    WORN = "worn", "Worn out"
    SERVICE = "service", "Away for service"
    ORDERED = "ordered", "On order"
    RETIRED = "retired", "Retired"


class Tool(AuditModel):
    """
    Something that wears out, with a life measured in what it makes.
    """

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=255)
    kind = models.CharField(max_length=12, choices=ToolKind.choices)
    design = models.ForeignKey(
        PrintDesign, null=True, blank=True, on_delete=models.PROTECT,
        related_name="tools",
        help_text="The artwork this cylinder carries. Required on a cylinder "
                  "and refused on anything else: a cylinder with no design is "
                  "a cylinder nobody can find when that customer orders, which "
                  "is the same as not having it.",
    )
    work_centre = models.ForeignKey(
        "WorkCentre", null=True, blank=True, on_delete=models.PROTECT,
        related_name="tools",
        help_text="The machine it fits, where it only fits one.",
    )
    life_limit = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True,
        help_text="How much it is good for before it has to be re-engraved or "
                  "replaced, in `life_uom`. Empty means nobody has said, which "
                  "is reported rather than treated as unlimited.",
    )
    life_uom = models.ForeignKey(
        "core.UnitOfMeasure", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
        help_text="What the life is counted in — bags for a cylinder or a die, "
                  "metres or hours for a reed. Output is converted into this "
                  "unit, and refused rather than guessed when it will not "
                  "convert.",
    )
    status = models.CharField(
        max_length=12, choices=ToolStatus.choices, default=ToolStatus.AVAILABLE
    )
    acquired_on = models.DateField(null=True, blank=True)
    expected_on = models.DateField(
        null=True, blank=True, help_text="On order: the day it is due at the press.")
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["kind", "code"]
        constraints = [
            models.CheckConstraint(
                check=Q(life_limit__isnull=True) | Q(life_limit__gt=0),
                name="tool_life_limit_positive",
            ),
            # A life with no unit is a number nobody can read output
            # against, and a unit with no life is a unit for nothing.
            models.CheckConstraint(
                check=Q(life_limit__isnull=True, life_uom__isnull=True)
                | Q(life_limit__isnull=False, life_uom__isnull=False),
                name="tool_life_needs_a_unit",
            ),
            # On order without a date is a cylinder nobody can plan around.
            models.CheckConstraint(
                check=~Q(status="ordered") | Q(expected_on__isnull=False),
                name="tool_on_order_says_when",
            ),
        ]

    def __str__(self):
        return f"{self.code} - {self.name}"

    def clean(self):
        self._check_design()

    def save(self, *args, **kwargs):
        self._check_design()
        super().save(*args, **kwargs)

    def _check_design(self):
        if self.kind == ToolKind.CYLINDER and self.design_id is None:
            raise ValidationError(
                f"{self.code} is a printing cylinder and carries no design. A "
                "cylinder nobody can match to a customer's artwork is a "
                "cylinder nobody finds when that customer orders."
            )
        if self.kind != ToolKind.CYLINDER and self.design_id is not None:
            raise ValidationError(
                f"{self.code} is a {self.get_kind_display().lower()} and names "
                f"{self.design}. Only a cylinder carries artwork."
            )

    # -- life, derived ---------------------------------------------------

    def used(self):
        """
        What this tool has made on its present engraving, summed off its
        usage rows: everything booked on or after the day of its last
        standing re-engraving (O724), or everything, if it has none.

        Derived rather than counted down. A stored remaining figure is
        wrong the moment a run is voided and nothing says so; these
        rows hang off the booking that caused them and go back with it.
        A re-engraving rewrites none of them: it only says from which
        day they count, and voiding it counts them all again.
        """
        rows = self.usages.filter(entry__posted=True, entry__voided_at__isnull=True)
        since = self.life_since()
        if since is not None:
            rows = rows.filter(entry__entry_date__gte=since)
        return rows.aggregate(total=Sum("quantity"))["total"] or ZERO

    def used_ever(self):
        """Everything it has made, every engraving together: its whole history, which no re-engraving rewrites."""
        total = self.usages.filter(
            entry__posted=True, entry__voided_at__isnull=True
        ).aggregate(total=Sum("quantity"))["total"]
        return total or ZERO

    def last_renewal(self):
        """Its latest re-engraving still standing, or None."""
        if self.pk is None:
            return None
        return self.renewals.filter(voided_at__isnull=True).order_by("-renewed_on", "-pk").first()

    def life_since(self):
        """The day its present engraving's life is counted from, or None where it was never re-engraved."""
        last = self.last_renewal()
        return last.renewed_on if last is not None else None

    def engravings(self):
        """
        Its life engraving by engraving, oldest first: from when, which
        re-engraving began it (None for the first), and what it printed.
        The history a re-engraving keeps rather than rewrites.
        """
        if self.pk is None:
            return []
        starts = [None] + list(
            self.renewals.filter(voided_at__isnull=True).order_by("renewed_on", "pk")
            .values_list("renewed_on", "pk"))
        booked = list(self.usages.filter(entry__posted=True, entry__voided_at__isnull=True)
                      .values_list("entry__entry_date", "quantity"))
        rows = []
        for index, start in enumerate(starts):
            begins = start[0] if start else None
            ends = starts[index + 1][0] if index + 1 < len(starts) else None
            printed = sum((quantity for day, quantity in booked
                           if (begins is None or day >= begins) and (ends is None or day < ends)), ZERO)
            rows.append({"id": index + 1, "from": begins or self.acquired_on,
                         "renewal": start[1] if start else None, "printed": printed})
        return rows

    def remaining(self):
        """What is left, or None when nobody has said what it is good for."""
        if self.life_limit is None:
            return None
        return self.life_limit - self.used()

    def used_percent(self):
        if not self.life_limit:
            return None
        return (self.used() / self.life_limit * ONE_HUNDRED).quantize(
            Decimal("0.01")
        )

    def is_worn(self):
        """
        Whether it has run past its life.

        None when no life is stated. Deliberately not False: an unknown
        life is not an unlimited one, and answering no would let a
        cylinder nobody has rated run for ever.
        """
        remaining = self.remaining()
        if remaining is None:
            return None
        return remaining <= 0

    def is_usable(self):
        """Fit to go on a press today."""
        if self.status != ToolStatus.AVAILABLE:
            return False
        return self.is_worn() is not True

    def check_usable(self, what="go on a run"):
        if self.status != ToolStatus.AVAILABLE:
            raise ValidationError(
                f"{self} is {self.get_status_display().lower()} and cannot "
                f"{what}."
            )
        if self.is_worn():
            raise ValidationError(
                f"{self} has run {self.used()} of its {self.life_limit} "
                f"{self.life_uom}{self._since_words()}, so it is worn out and "
                f"cannot {what}. Send it for re-engraving and record the "
                "re-engraving when it is back."
            )

    def _since_words(self):
        since = self.life_since()
        return f" since it was re-engraved on {since}" if since is not None else ""

    def quantity_for(self, produced, uom):
        """
        `produced` restated in the unit this tool's life is counted in.

        Refused rather than converted when the two do not measure the
        same kind of thing. A cylinder rated in bags, asked how much
        life a tonne of tape took out of it, has no answer — and the
        plausible wrong one is a cylinder that reads half worn and is
        not.
        """
        if self.life_uom_id is None:
            return None
        if uom is None or uom.pk == self.life_uom_id:
            return Decimal(produced)
        try:
            return uom.convert_to(Decimal(produced), self.life_uom)
        except ValidationError:
            raise ValidationError(
                f"{self} is rated in {self.life_uom} and this run is counted "
                f"in {uom}, which is not the same kind of thing. Wear read "
                "against the wrong unit gives a tool that looks fresh and is "
                "finished."
            )


class ToolUsage(AuditModel):
    """
    What one production booking took out of one tool.

    Hangs off the booking rather than off the work order, so that
    voiding the booking takes the wear back with it and `used()` needs
    no correction of its own.
    """

    tool = models.ForeignKey(Tool, on_delete=models.CASCADE, related_name="usages")
    entry = models.ForeignKey(
        "ProductionEntry", on_delete=models.CASCADE, related_name="tool_usages"
    )
    quantity = models.DecimalField(
        max_digits=18, decimal_places=4,
        help_text="In the tool's own life unit, converted on the way in.",
    )

    class Meta:
        ordering = ["entry", "tool"]
        constraints = [
            models.CheckConstraint(
                check=Q(quantity__gt=0), name="tool_usage_quantity_positive"
            ),
            models.UniqueConstraint(
                fields=["tool", "entry"], name="one_tool_usage_per_entry"
            ),
        ]

    def __str__(self):
        return f"{self.quantity} {self.tool.life_uom} on {self.tool}"


class ToolRenewal(AuditModel):
    """
    A cylinder back from re-engraving, or any tool renewed: a die
    re-sharpened, a screen pack changed (O724).

    Its life starts again from the day it came back, and nothing else
    changes. The usage rows stay as they were, so what it printed on the
    old engraving is still what it printed; only `Tool.used()` counts from
    this day. Raising the life limit instead, the only way out before,
    rewrote what every earlier engraving was rated at.

    A re-engraving entered by mistake is voided, never edited or deleted:
    the life counts from the one before again, and the tool goes back to
    the status it had when this was recorded, if nobody has changed it
    since. The later of two is voided first.
    """

    tool = models.ForeignKey(Tool, on_delete=models.PROTECT, related_name="renewals")
    renewed_on = models.DateField(
        help_text="The day it came back re-engraved. Everything booked from this day on counts "
                  "against the new engraving; everything before it, against the old.")
    reference = models.CharField(max_length=64, blank=True,
                                 help_text="The engraver's challan or job number.")
    notes = models.CharField(max_length=255, blank=True)
    status_before = models.CharField(
        max_length=12, choices=ToolStatus.choices, editable=False,
        help_text="The tool's status when this was recorded, which a void puts back.")
    voided_at = models.DateTimeField(null=True, blank=True, editable=False)
    voided_reason = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ["tool", "-renewed_on", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["tool", "renewed_on"], condition=Q(voided_at__isnull=True),
                name="one_standing_renewal_a_day",
            ),
        ]

    def __str__(self):
        return f"{self.tool.code} re-engraved {self.renewed_on}"

    def locked_before_it(self):
        """The tool, as recording one takes it: the tool, then the re-engraving."""
        return [self.tool]

    def save(self, *args, **kwargs):
        if self.pk is not None:
            stored = ToolRenewal.objects.filter(pk=self.pk).values(
                "tool_id", "renewed_on", "voided_at").first()
            if stored is not None:
                if stored["voided_at"] is not None:
                    raise ValidationError(f"{self} was voided; record the re-engraving again.")
                if stored["tool_id"] != self.tool_id or stored["renewed_on"] != to_date(self.renewed_on):
                    raise ValidationError(
                        f"{self.tool.code} was recorded re-engraved on {stored['renewed_on']}. Its "
                        "life is counted from that day; void it and record the right one rather "
                        "than move it.")
                return super().save(*args, **kwargs)
        with transaction.atomic():
            # The tool first, re-read: two re-engravings recorded at once each
            # read "none since" and both stood, and a void as this is recorded
            # would read a later one that is not yet there.
            lock_rows(self.tool)
            tool = self.tool
            self.renewed_on = day_that_has_come(
                to_date(self.renewed_on), f"{tool.code} cannot be recorded re-engraved on")
            if tool.status in (ToolStatus.RETIRED, ToolStatus.ORDERED):
                raise ValidationError(
                    f"{tool} is {tool.get_status_display().lower()}; only a tool in use is "
                    "re-engraved.")
            if tool.acquired_on is not None and self.renewed_on < tool.acquired_on:
                raise ValidationError(
                    f"{tool.code} cannot be recorded re-engraved on {self.renewed_on}: it was "
                    f"acquired on {tool.acquired_on}.")
            last = tool.last_renewal()
            if last is not None and self.renewed_on <= last.renewed_on:
                raise ValidationError(
                    f"{tool.code} was last re-engraved on {last.renewed_on}, and its life is "
                    f"counted from then; a re-engraving on {self.renewed_on} cannot come before "
                    "it. Void that one first if it was entered wrong.")
            self.status_before = tool.status
            super().save(*args, **kwargs)
            if tool.status != ToolStatus.AVAILABLE:
                tool.status = ToolStatus.AVAILABLE
                tool.save(update_fields=["status", "updated_at"])

    @serialised("voided_at", held_first=True)
    @takes_back
    def void(self, reason):
        """A re-engraving entered by mistake: kept, and its life counted from the one before again."""
        if self.voided_at is not None:
            raise ValidationError(f"{self} is already voided.")
        if not (reason or "").strip():
            raise ValidationError("Say why the re-engraving is voided.")
        tool = self.tool
        tool.refresh_from_db()
        later = tool.renewals.filter(voided_at__isnull=True, renewed_on__gt=self.renewed_on).order_by(
            "renewed_on").first()
        if later is not None:
            raise ValidationError(f"{later} came after it and counts from then; void that first.")
        self.voided_at, self.voided_reason = timezone.now(), reason.strip()
        super().save(update_fields=["voided_at", "voided_reason", "updated_at"])
        # Back to how it stood, unless somebody has moved it on since.
        if tool.status == ToolStatus.AVAILABLE and self.status_before != ToolStatus.AVAILABLE:
            tool.status = self.status_before
            tool.save(update_fields=["status", "updated_at"])

    def delete(self, *args, **kwargs):
        raise ValidationError(f"{self} is a record of what happened to {self.tool.code}; void it instead.")


def tooling_ready(bom, on_date):
    """
    (the first day a run of what `bom` makes can be printed, why), for a
    sack printed to a design; (on_date, '') for anything else.
    """
    from .woven import BagSpecification

    sack = BagSpecification.objects.filter(bom=bom).select_related("print_design").first()
    if sack is None or sack.print_design is None:
        return on_date, ""
    return sack.print_design.readiness(on_date)


def tools_for(design):
    """Usable cylinders carrying this artwork."""
    return [tool for tool in design.tools.all() if tool.is_usable()]


def wearing_out(threshold=Decimal("90"), kind=None):
    """
    Tools past a stated share of their life, worst first.

    The report that stops a changeover happening mid-run. A threshold
    rather than a flag, because how close to the end a plant is willing
    to start a fifty-thousand-sack run is a judgement it makes for
    itself.
    """
    rows = Tool.objects.exclude(status=ToolStatus.RETIRED).filter(
        life_limit__isnull=False
    )
    if kind is not None:
        rows = rows.filter(kind=kind)
    found = []
    for tool in rows.select_related("design", "life_uom", "work_centre"):
        share = tool.used_percent()
        if share is not None and share >= threshold:
            found.append((tool, share, tool.remaining()))
    return sorted(found, key=lambda row: row[1], reverse=True)
