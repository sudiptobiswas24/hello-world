"""
Work orders: what a run consumed, what it produced, and the difference.

The bill of materials says what a sack ought to take. This says what it
took. In a woven sack plant those two numbers are the business —
material is three quarters of the cost, the regrind loop hides the
leak, and a plant that cannot put kilos in against kilos out per run
cannot tell a bad loom from a bad blend from a bad count.

The accounting is perpetual and ordinary:

    issue material      Dr Work in progress   Cr Inventory
    receive production  Dr Inventory          Cr Work in progress
    by-product          Dr Inventory          Cr Work in progress
    scrap               Dr Scrap              Cr Work in progress
    close the order     Dr/Cr Variance        Cr/Dr Work in progress

Two decisions in there are worth defending.

**Production is received at a planned cost, not at what the run
actually cost.** The actual cost is not known until the order closes,
and the lorry will not wait — a sack made on Tuesday ships on Tuesday
and has to be worth something when it does. So the BOM's cost is frozen
onto the order at release, every receipt goes in at that, and whatever
is left in work in progress when the order closes is a variance for
somebody to explain. The alternative, revaluing the output at close,
means restating stock that has already been sold.

**Work in progress is an account, not a warehouse.** The fabric rolls
waiting at the cutting table are not work in progress: fabric is a
stocked item with its own cost and its own work order, and it sits on a
shelf and is counted. What is in work in progress is the material
already fed into a run that has not yet been accounted for — which has
no location, because it is no longer anywhere.

The ledger entries here are written out rather than put through
`post_inventory_entry`. That helper's counterpart is goods received not
invoiced going in and cost of sales going out, and no argument to it
spells work in progress; this project has already posted one document
backwards by bending it.
"""

import datetime
from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounting.models import JournalEntry, JournalLine, round_money
from apps.core.models import (
    CONFIRMED,
    correction_date,
    AuditModel,
    DocumentSequence,
    UnitOfMeasure,
    lock_rows,
    refuse_changing_what_moved,
    serialised,
    the_one,
    to_date,
)
from apps.hr.calendars import WorkingCalendar, parse_working_days
from apps.inventory.availability import check_available
from apps.inventory.costing import cost_of_removing, to_paisa
from apps.inventory.locking import lock_positions
from apps.inventory.models import Item, MovementType, StockMovement, TrackingMode, Warehouse
from apps.inventory.valuation import inventory_account_for
from apps.quality.release import check_released

from .bom import (
    BillOfMaterials,
    ByproductValuation,
    byproduct_value,
    check_stand_ins,
    drawn,
    planned_cost,
)
from .quoting import STAGES
from .shifts import Shift
from .tooling import ToolUsage


from apps.core.models import takes_back  # noqa: E402  (O354: a correction step)

class ManufacturingSettings(AuditModel):
    """
    Where the manufacturing side of the ledger lands.

    On this side rather than on `Company`, which already carries the
    goods-received accrual and the purchase price variance. That was the
    pattern and it does not scale: by the tenth module the kernel holds
    thirty account fields and knows what every one of them is for. A
    module's settings belong to the module.
    """

    wip_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
        help_text="Holds what has been fed into open runs. An asset, and it "
                  "should be near zero once the orders that fed it are closed — "
                  "a work-in-progress balance that only grows is orders nobody "
                  "ever closed.",
    )
    variance_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
        help_text="Where a closed run's over- or under-consumption lands. This "
                  "is the number the plant manages: a run that ate more polymer "
                  "than the specification says shows up here and nowhere else.",
    )
    conversion_absorbed_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
        help_text="Credited when machine time is charged to a run. A contra "
                  "account against the power, wages and depreciation posted "
                  "elsewhere: its balance is what the plant over- or "
                  "under-absorbed, which is the question 'did the machines run "
                  "as many hours as we costed them at'.",
    )
    conversion_variance_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
        help_text="Where a run's time overrun lands at close, kept apart from "
                  "the material variance. A blend that ran heavy and a loom "
                  "that ran slow are different problems with different owners, "
                  "and one number for both names neither.",
    )
    revaluation_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
        help_text="Where a standard cost change lands. Stock valued at "
                  "standard is worth quantity times the standard, so "
                  "publishing a new one changes what every shelf is worth — "
                  "and that gain or loss has to go somewhere. An asset "
                  "account that quietly grows is the one place it must not.",
    )
    scrap_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
        help_text="Where production that failed is written off. Separate from "
                  "variance, because a thousand mis-stitched sacks and a blend "
                  "that ran heavy are different problems with different owners.",
    )
    scrap_needs_reason = models.BooleanField(
        default=False,
        help_text="Every sack written off says why: an entry whose scrap lines do not "
                  "account for all of its scrap is refused. Off, what no line explains "
                  "is reported as unexplained.",
    )
    spares_reason = models.ForeignKey(
        "inventory.AdjustmentReason", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
        help_text="What spare parts issued to a maintenance job are written off "
                  "under, and so which expense account they land in.",
    )
    packing_reason = models.ForeignKey(
        "inventory.AdjustmentReason", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
        help_text="What a bale's cover, straps and label are written off under when "
                  "it is pressed, and so which expense account they land in.",
    )

    class Meta:
        verbose_name_plural = "manufacturing settings"

    def __str__(self):
        return "Manufacturing settings"

    def save(self, *args, **kwargs):
        if self._state.adding and ManufacturingSettings.objects.exists():
            raise ValidationError("There is one set of manufacturing settings; change it rather than adding "
                                  "another.")
        if not self._state.adding:
            before = ManufacturingSettings.objects.get(pk=self.pk)
            # A released run's material sits on the old account, and its
            # close would clear the new one: the old balance would stay
            # for good.
            if before.wip_account_id and self.wip_account_id != before.wip_account_id \
                    and WorkOrder.objects.filter(status=WorkOrderStatus.RELEASED).exists():
                raise ValidationError({"wip_account": "Runs are open with material on the present work in "
                                                      "progress account; close them before moving it."})
        super().save(*args, **kwargs)

    @classmethod
    def get(cls):
        return the_one(cls)

    NAMES = {
        "wip": "work in progress",
        "variance": "material variance",
        "conversion_absorbed": "conversion absorbed",
        "conversion_variance": "conversion variance",
        "scrap": "production scrap",
        "revaluation": "stock revaluation",
    }

    @classmethod
    def account(cls, name, why):
        account = getattr(cls.get(), f"{name}_account")
        if account is None:
            raise ValidationError(
                f"Manufacturing has no {cls.NAMES[name]} account configured, "
                f"and {why}. It has to land somewhere, and an asset account "
                "that quietly grows is the one place it must not."
            )
        return account


class SpeedBasis(models.TextChoices):
    STATED = "stated", "Stated rate"
    TAPE_LINE = "tape_line", "Tape line"
    CIRCULAR_LOOM = "circular_loom", "Circular loom"
    WEB = "web", "Web speed (metres a minute)"


class WorkCentre(AuditModel):
    """
    A bank of machines, and what a routing names.

    One circular loom runs one fabric for days, and "which loom" is the
    identity of a run rather than a note on it: two looms set to the
    same mesh do not waste the same, and a plant that cannot say which
    one ate the polymer has a number it cannot act on. That sentence
    stood here for a while over a schema with nowhere to put the loom.
    `Machine` is where it goes; this is the bank the routing points at,
    because a routing is written once and cannot name loom seventeen.

    A centre with no machines listed is its own single machine, and
    every capacity figure here falls back to its own hours. A centre
    with machines takes its capacity from them and its own
    `available_hours_per_day` stops being read — the number that
    matters is what the machines can do between them, and a bank-level
    hours figure beside a machine-level one is two answers to one
    question.
    """

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    stage = models.CharField(
        max_length=16, blank=True, choices=STAGES,
        help_text="What this section does, for the waste its specifications allow there (O736): a "
                  "lamination or printing line says so. Blank: what its runs make says it, tape "
                  "extruded, fabric woven, a sack cut and stitched.")
    capacity_per_hour = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True,
        help_text="The nominal rate, in `capacity_uom`. A routing operation "
                  "that does not state its own rate for the product falls back "
                  "to this; one that runs slower than the line's nominal speed "
                  "says so on the operation.",
    )
    capacity_uom = models.ForeignKey(
        "core.UnitOfMeasure", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
    )
    available_hours_per_day = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("24"),
        help_text="Hours this machine can run on a day it runs at all. "
                  "Twenty-four for a continuous line; less where a shift "
                  "pattern or a maintenance window says so.",
    )
    working_days = models.CharField(
        max_length=7, default="1234567",
        help_text="Which days this machine runs, as ISO weekday numbers — "
                  "1 for Monday through 7 for Sunday. '1234567' is a "
                  "continuous line; '123456' is six days; '12345' is weekdays.",
    )
    holiday_region = models.CharField(
        max_length=32, blank=True,
        help_text="Which public holiday list applies here. Blank takes the "
                  "company-wide one only.",
    )
    machine_rate_per_hour = models.DecimalField(
        max_digits=18, decimal_places=4, default=Decimal("0"),
        help_text="Power and depreciation an hour. Twelve looms drawing three "
                  "phase all night is not a rounding error on a sack.",
    )
    labour_rate_per_hour = models.DecimalField(
        max_digits=18, decimal_places=4, default=Decimal("0"),
        help_text="The crew this machine needs, an hour. A rate rather than a "
                  "headcount: one operator minding four looms costs a quarter "
                  "of themselves to each.",
    )
    overhead_rate_per_hour = models.DecimalField(
        max_digits=18, decimal_places=4, default=Decimal("0"),
        help_text="Everything else the hour carries — supervision, the "
                  "building, maintenance. Three rates rather than one because "
                  "a plant manager argues about them separately.",
    )
    standard_kwh_per_hour = models.DecimalField(
        max_digits=10, decimal_places=3, null=True, blank=True,
        help_text="What an hour of this work centre should draw, for reading "
                  "the meters against. Blank where nobody has set one.",
    )
    is_active = models.BooleanField(default=True)
    operators_per_machine = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        help_text="People a machine here takes: 0.25 where a weaver minds four looms, "
                  "2 on a BCS. Given, the bank runs only as many machines as its crew "
                  "present can; blank, its crew is not a limit.")
    efficiency_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("100"),
        help_text="What the machine really achieves against its rated speed, over "
                  "a run: breaks, slow starts, speed held below maximum. 600 kg an "
                  "hour rated at 85 per cent is planned and costed at 510.",
    )
    speed_basis = models.CharField(
        max_length=16, choices=SpeedBasis.choices, default=SpeedBasis.STATED,
        help_text="Where its speed comes from: the rate stated here, or worked out "
                  "from the product and the machine's settings.",
    )
    tape_ends = models.PositiveIntegerField(
        null=True, blank=True,
        help_text="Tape line: tapes wound at once (the take-up's positions).",
    )
    line_speed_m_per_min = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True,
        help_text="Tape line: winding speed. Web: the speed the fabric, film or tube "
                  "runs through a laminator, press, BCS or blown-film haul-off. "
                  "Metres a minute, both.",
    )
    loom_rpm = models.DecimalField(
        max_digits=8, decimal_places=2, null=True, blank=True,
        help_text="Circular loom: revolutions a minute.",
    )
    shuttles = models.PositiveIntegerField(
        null=True, blank=True,
        help_text="Circular loom: shuttles, each laying one pick a revolution.",
    )

    class Meta:
        ordering = ["code"]
        constraints = [
            models.CheckConstraint(
                check=Q(efficiency_percent__gt=0) & Q(efficiency_percent__lte=100),
                name="work_centre_efficiency_a_percentage",
            ),
            models.CheckConstraint(
                check=Q(operators_per_machine__isnull=True) | Q(operators_per_machine__gt=0),
                name="work_centre_crew_per_machine_positive",
            ),
            models.CheckConstraint(
                check=Q(machine_rate_per_hour__gte=0)
                & Q(labour_rate_per_hour__gte=0)
                & Q(overhead_rate_per_hour__gte=0),
                name="work_centre_rates_not_negative",
            ),
            models.CheckConstraint(
                check=Q(available_hours_per_day__gt=0)
                & Q(available_hours_per_day__lte=24),
                name="work_centre_hours_in_a_day",
            ),
            models.CheckConstraint(
                check=~Q(working_days=""), name="work_centre_works_some_day",
            ),
            # O520: a bank at nought makes nothing an hour; a routing step
            # that falls back to it divided by it at release, and a
            # machine's speed against it is a ratio to nothing.
            models.CheckConstraint(
                check=Q(capacity_per_hour__isnull=True) | Q(capacity_per_hour__gt=0),
                name="work_centre_rate_positive",
            ),
        ]

    def __str__(self):
        return f"{self.code} - {self.name}"

    def clean(self):
        self._check_working_days()

    def _check_working_days(self):
        # Parsed at the point somebody types it, not at the point a plan
        # divides by it. A pattern nobody can read is a pattern that
        # silently schedules the wrong days.
        parse_working_days(self.working_days)

    def save(self, *args, **kwargs):
        # In save(): work centres come through the API's serializer too,
        # and a speed basis without its settings divides by nothing.
        self._check_working_days()
        if self.capacity_per_hour is not None and self.capacity_per_hour <= 0:
            raise ValidationError({"capacity_per_hour": (
                f"{self.code} would make {self.capacity_per_hour} an hour, and a line "
                "that makes nothing never finishes a run. Leave the rate blank where "
                "the operations state their own.")})
        needs = {
            SpeedBasis.TAPE_LINE: (("tape_ends", "tapes wound at once"),
                                   ("line_speed_m_per_min", "a line speed")),
            SpeedBasis.CIRCULAR_LOOM: (("loom_rpm", "revolutions a minute"),
                                       ("shuttles", "a number of shuttles")),
            SpeedBasis.WEB: (("line_speed_m_per_min", "a web speed"),),
        }.get(self.speed_basis, ())
        for field, words in needs:
            value = getattr(self, field)
            if value is None or value <= 0:
                raise ValidationError(f"{self.code} is timed as a "
                                      f"{self.get_speed_basis_display().lower()} and "
                                      f"needs {words}.")
        super().save(*args, **kwargs)

    def speed_for(self, bom=None):
        """
        (units an hour, their unit) for making what `bom` makes here, at
        full rated speed; efficiency is applied by whoever asks.

        A tape line winds tapes x denier x metres a minute, and cannot
        pass more than its extruder's rated output: the lower of the two.
        A circular loom lays shuttles x revolutions picks a minute; at the
        fabric's picks a metre that is metres an hour, at its grams a
        running metre, kilogrammes.
        """
        from .woven import (
            DENIER_LENGTH_M,
            INCHES_PER_METRE,
            FabricSpecification,
            TapeSpecification,
        )

        stated = (self.capacity_per_hour, self.capacity_uom)
        if bom is None or self.speed_basis == SpeedBasis.STATED:
            return stated
        if self.speed_basis == SpeedBasis.TAPE_LINE:
            spec = TapeSpecification.objects.filter(bom=bom).first()
            if spec is None:
                return stated
            unit = spec.tape_item.uom
            grams = (Decimal(self.tape_ends) * spec.denier * self.line_speed_m_per_min
                     * 60 / DENIER_LENGTH_M)
            wound = grams / 1000
            if self.capacity_per_hour is not None and self.capacity_uom is not None:
                rated = self.capacity_uom.convert_to(self.capacity_per_hour, unit)
                wound = min(wound, rated)
            return wound, unit
        if self.speed_basis == SpeedBasis.WEB:
            return self._web_speed(bom, stated)
        spec = FabricSpecification.objects.filter(bom=bom).first()
        if spec is None:
            return stated
        metres = (self.loom_rpm * Decimal(self.shuttles) * 60
                  / (spec.picks_per_inch * INCHES_PER_METRE))
        return metres * spec.grams_per_metre() / 1000, spec.fabric_item.uom

    def _web_speed(self, bom, stated):
        """
        A web through the machine at metres a minute: a sack or a liner is
        one cut length of it, and blown film is its weight a metre -
        held to the extruder's rated output where the centre states one,
        as a tape line is.
        """
        from .liners import FilmSpecification, LinerSpecification
        from .woven import CM_PER_M, BagSpecification

        metres = self.line_speed_m_per_min * 60
        sack = BagSpecification.objects.filter(bom=bom).first()
        if sack is not None:
            return metres / (sack.cut_length_cm() / CM_PER_M), bom.uom
        liner = LinerSpecification.objects.filter(bom=bom).first()
        if liner is not None:
            return metres / (liner.cut_length_cm / CM_PER_M), bom.uom
        film = FilmSpecification.objects.filter(bom=bom).first()
        if film is None:
            return stated
        unit = film.film_item.uom
        made = metres * film.grams_per_metre() / 1000
        if self.capacity_per_hour is not None and self.capacity_uom is not None:
            made = min(made, self.capacity_uom.convert_to(self.capacity_per_hour, unit))
        return made, unit

    def calendar(self):
        """
        Which days this machine runs, holidays included.

        A pattern rather than a count of days a week, which is what
        this used to be. Six-sevenths of a window is the right average
        and the wrong answer to every question actually asked of it: a
        three-day window over a weekend has no capacity at all, not
        three sevenths of a week's worth, and a plant shut for Diwali
        has none for a fortnight. The company-wide holiday list already
        existed in `hr`; this module declined to read it and computed
        an average instead.
        """
        return WorkingCalendar(self.working_days, self.holiday_region)

    def days_a_week(self):
        """Derived from the pattern, never stored beside it."""
        return self.calendar().days_a_week()

    def machine_list(self):
        """The machines that count towards capacity, or an empty list."""
        from .machines import machines_in

        return machines_in(self)

    def runs_on_machines(self):
        """
        Whether this bank is its machines rather than its own hours.

        A bank that lists machines and has every one out of service has
        no hours at all; falling back to its own figure, as a bank with
        none listed does, planned work onto a line that was stopped.
        """
        return self.machines.exists()

    def minutes_on(self, day):
        """
        Minutes this centre has on one day, before anything is booked.

        Summed over its machines where it has any, each on its own
        pattern and its own hours: a bank of eleven looms on a
        continuous pattern and one kept on days is not twelve
        continuous looms, and a plan that says it is will promise a
        date on the strength of a loom that is switched off.
        """
        from .manning import manned_minutes

        machines = self.machine_list()
        if machines or self.runs_on_machines():
            minutes = sum((m.capacity_on(day) for m in machines), Decimal("0"))
        elif not self.calendar().is_working(day):
            minutes = Decimal("0")
        else:
            minutes = Decimal(self.available_hours_per_day) * Decimal("60")
        # No more than the crew present can run.
        crewed = manned_minutes(self, day)
        return minutes if crewed is None else min(minutes, crewed)

    def minutes_available(self, start, end):
        """Minutes across a window, counting only the days it runs."""
        if end < start:
            raise ValidationError(
                f"A window from {start} to {end} runs backwards, and the "
                "hours it reports would too."
            )
        if self.operators_per_machine is not None:
            # Crewed day by day: who is on leave changes with the day.
            day, total = start, Decimal("0")
            while day <= end:
                total += self.minutes_on(day)
                day += datetime.timedelta(days=1)
            return total
        machines = self.machine_list()
        if machines or self.runs_on_machines():
            return sum(
                (m.capacity_available(start, end) for m in machines),
                Decimal("0"),
            )
        days = Decimal(self.calendar().count(start, end))
        return days * Decimal(self.available_hours_per_day) * Decimal("60")

    def conversion_rate_per_hour(self):
        """
        What an hour of this machine costs the run.

        Zero for a plant that has chosen not to absorb conversion into
        stock, which is a real choice and not an oversight: it then
        carries power and labour as period cost and its finished goods
        are worth their materials. Nothing here forces the other way —
        but a plant that leaves this at zero should know that a sack on
        its shelf is worth about three quarters of what it cost.
        """
        return (
            self.machine_rate_per_hour
            + self.labour_rate_per_hour
            + self.overhead_rate_per_hour
        )

    def capacity(self, start, end):
        """What this machine is being asked to do in a window, against what it can."""
        from .routing import capacity_report

        return capacity_report(self, start, end)


class WorkOrderStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    RELEASED = "released", "Released"
    CLOSED = "closed", "Closed"
    CANCELLED = "cancelled", "Cancelled"


class WorkOrder(AuditModel):
    """
    One run: make this much of this, to this bill of materials.

    Released is the moment the arithmetic stops being an opinion. The
    requirements are copied off the BOM and frozen, and the planned cost
    is frozen with them, because the BOM is computed from a
    specification and the specification will change — and when it does,
    a run already on the floor must still read against what it was
    actually started on.
    """

    number = models.CharField(max_length=32, blank=True)
    item = models.ForeignKey(
        Item, on_delete=models.PROTECT, related_name="work_orders"
    )
    bom = models.ForeignKey(
        BillOfMaterials, on_delete=models.PROTECT, related_name="work_orders"
    )
    quantity_ordered = models.DecimalField(
        max_digits=18, decimal_places=4,
        help_text="What this run is to DELIVER. Where the bill expects to "
                  "reject some of what it makes, more than this comes off "
                  "the machine — see `quantity_to_start`.",
    )
    quantity_to_start = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True, editable=False,
        help_text="What must come off the machine to deliver the order, "
                  "frozen at release in the order's own unit. Frozen, and "
                  "never recomputed from the bill: the expected reject rate "
                  "is a number a plant revises, and a run already on the "
                  "floor would otherwise have its material allowance, its "
                  "output ceiling and its earned time all move under it "
                  "after the fact.",
    )
    uom = models.ForeignKey(
        "core.UnitOfMeasure", on_delete=models.PROTECT, related_name="+"
    )
    warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, related_name="work_orders",
        help_text="Where the output lands and where the material is drawn from.",
    )
    work_centre = models.ForeignKey(
        WorkCentre, null=True, blank=True, on_delete=models.PROTECT,
        related_name="work_orders",
        help_text="The machine a single-operation run sits on. A run with a "
                  "routing spans several, and each operation names its own.",
    )
    routing = models.ForeignKey(
        "Routing", null=True, blank=True, on_delete=models.PROTECT,
        related_name="work_orders", editable=False,
        help_text="Copied off the bill of materials at release and frozen "
                  "there, like everything else about a released run.",
    )
    sales_order_line = models.ForeignKey(
        "sales.SalesOrderLine", null=True, blank=True, on_delete=models.PROTECT,
        related_name="work_orders",
        help_text="The customer order this run is for, when it is one. The "
                  "pointer is here rather than on the sales line because a "
                  "make-to-order run is meaningless without the order and the "
                  "order is perfectly meaningful without the run — and it "
                  "keeps sales from having to know that manufacturing exists.",
    )
    scheduled_start = models.DateField(null=True, blank=True)
    scheduled_end = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=16, choices=WorkOrderStatus.choices,
        default=WorkOrderStatus.DRAFT,
    )
    backflush = models.BooleanField(
        default=False,
        help_text="Frozen off the bill of materials at release. Whether output "
                  "draws its own components, or a storeman issues them.",
    )
    tools = models.ManyToManyField(
        "Tool", blank=True, related_name="work_orders",
        help_text="The cylinders, dies or reeds this run needs. Naming them "
                  "is what lets the run refuse to start on a worn one, and "
                  "what puts the wear against the right tool afterwards.",
    )
    rework_of = models.ForeignKey(
        "inventory.Lot", null=True, blank=True, on_delete=models.PROTECT,
        related_name="rework_orders",
        help_text="The batch this run is putting right. Required on a rework "
                  "recipe and refused on any other: rework is always of a "
                  "particular roll that a particular inspection failed, and a "
                  "rework order that does not say which is a licence to draw "
                  "good stock and call it salvage.",
    )
    time_allowance_percent = models.DecimalField(
        max_digits=6, decimal_places=3, default=Decimal("50"),
        help_text="How far past its planned time an operation may be booked. "
                  "Wide on purpose — a breakdown, a bad batch of polymer or a "
                  "new crew all cost real hours and none of them is an error. "
                  "Forty-two times the plan is a typed zero, and it had put "
                  "three hundred and sixty thousand rupees into work in "
                  "progress.",
    )
    over_production_percent = models.DecimalField(
        max_digits=6, decimal_places=3, default=Decimal("10"),
        help_text="How far past the ordered quantity this run may book output. "
                  "A loom runs long and a shift books what it made, so some "
                  "allowance is right; unlimited is how a mistyped 100,000 kg "
                  "takes a million off work in progress and puts it on a shelf.",
    )
    planned_unit_cost = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True, editable=False,
        help_text="What one unit was expected to cost, worked out from the BOM "
                  "and the shelf at the moment of release and frozen there. "
                  "Every receipt against this order goes in at it. Recomputing "
                  "it later would price Monday's sacks at Friday's polymer.",
    )
    planned_material_cost = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True, editable=False,
        help_text="The material side of that plan before the by-products are "
                  "credited back, frozen with it. A by-product valued at a share "
                  "of the run takes its share of this — a fixed number — rather "
                  "than of what has been issued so far, which would value the "
                  "same regrind differently on Tuesday and Thursday.",
    )
    planned_conversion_cost = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True, editable=False,
        help_text="The machine-time side of the plan, frozen. Kept apart so "
                  "the close can tell a blend that ran heavy from a loom that "
                  "ran slow.",
    )
    released_at = models.DateTimeField(null=True, blank=True, editable=False)
    closed_at = models.DateTimeField(null=True, blank=True, editable=False)
    cancelled_at = models.DateTimeField(
        null=True, blank=True, editable=False,
        help_text="When it was cancelled: on the floor until then, as a counter reading held through an outage "
                  "asks (review of O813).")
    reopened_at = models.DateTimeField(
        null=True, blank=True, editable=False,
        help_text="When it was last reopened: off the floor before then, whatever its release says, and a reopen "
                  "clears the moment it was closed.")
    close_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
        help_text="The entry that cleared work in progress to variance.",
    )
    wip_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
        help_text="The work-in-progress account this run's material is kept on, "
                  "frozen at release. Everything the run posts, its close and "
                  "its reopening land there, whatever the setting says later: "
                  "a run closed, reopened after the account moved and closed "
                  "again left 93,195.89 on the old account and the same "
                  "credit on the new one.",
    )
    reopened_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
        help_text="The reversal raised when a closed order was reopened, so a "
                  "reader sees what undid the close rather than inferring it.",
    )
    norms = models.JSONField(
        null=True, blank=True, editable=False,
        help_text="What its specification allowed when it was released (targets.norms_of): the waste per cent "
                  "at each stage and a tape's blend, read by the report against target and wastage by stage "
                  "(O736). A specification is edited in place and rewrites its bill; a past day stays read "
                  "against what its run was released to. Blank on a draft and on a run released before they "
                  "were kept, which read the specification as it stands.",
    )
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["number"], condition=~Q(number=""),
                name="work_order_number_unique",
            ),
            models.CheckConstraint(
                check=Q(quantity_ordered__gt=0),
                name="work_order_quantity_positive",
            ),
        ]

    def __str__(self):
        return self.number or f"Draft work order {self.pk}"

    # -- state ----------------------------------------------------------

    def is_open(self):
        return self.status == WorkOrderStatus.RELEASED

    def posted_issues(self):
        return self.issues.filter(posted=True, voided_at__isnull=True)

    def posted_entries(self):
        return self.entries.filter(posted=True, voided_at__isnull=True)

    def quantity_produced(self):
        return self._booked("quantity_produced")

    def quantity_scrapped(self):
        return self._booked("quantity_scrapped")

    def _booked(self, field):
        """
        What the standing entries booked, in this order's own unit, each
        entry restated from the unit it was booked in. Summed as written,
        half a tonne booked on a run kept in kilogrammes counted as half a
        kilogramme, and the run then took a further 1,000 kg against a
        ceiling of 1,100.
        """
        # Each at the factor that stood on its own day (O41): restated at
        # today's, a conversion that moved (a sack's weight respecified) made
        # the run count other than what went on the shelf.
        total = Decimal("0")
        for row in self.posted_entries().order_by().values("uom", "entry_date").annotate(
                booked=models.Sum(field)):
            booked = row["booked"] or Decimal("0")
            if row["uom"] != self.uom_id:
                day = row["entry_date"]
                booked = self.item.to_stock_quantity(
                    booked, UnitOfMeasure.objects.get(pk=row["uom"]), on_date=day,
                ) / self.item.unit_factor(self.uom, on_date=day)
            total += booked
        return total

    def planned_minutes(self):
        """How long this run was planned to hold machines, setup included."""
        total = self.operations.aggregate(
            total=models.Sum("planned_minutes")
        )["total"]
        return total or Decimal("0")

    def bottleneck(self):
        """The operation this run waits on, or None where it has no routing."""
        return self.operations.order_by("-planned_minutes", "sequence").first()

    def started_quantity(self):
        """
        What this run is expected to make, spoilage included, in the
        order's own unit.

        The order's quantity where nothing was ever frozen — a draft,
        or a run released before this plant admitted to a reject rate.
        Everything that used to divide by `quantity_ordered` divides
        by this instead, because a run that expects to reject three
        per cent books three per cent more output, draws material for
        it and occupies the loom for it.
        """
        if self.quantity_to_start is not None:
            return self.quantity_to_start
        return self.quantity_ordered

    def maximum_output(self):
        """
        The most this run may book, in the item's stocking unit.

        Off what it was planned to START, not what it was ordered to
        deliver. A run for a thousand sacks at three per cent reject
        must book a thousand and thirty — good and spoiled together —
        and a ceiling set at a thousand would refuse the last booking
        of a run that went exactly to plan.
        """
        ordered = self.item.to_stock_quantity(
            self.started_quantity(), self.uom
        )
        return ordered * (
            Decimal("1") + (self.over_production_percent or Decimal("0"))
            / Decimal("100")
        )

    def check_output(self, additional):
        """Refuse output past the allowance, counting what is already booked."""
        booked = self.item.to_stock_quantity(
            self.quantity_produced() + self.quantity_scrapped(), self.uom
        )
        allowed = self.maximum_output()
        if booked + additional > allowed:
            raise ValidationError(
                f"{self} is for {self.quantity_ordered} {self.uom} and allows "
                f"{self.over_production_percent}% over. Booking {additional} on "
                f"top of {booked} would take it past {allowed}. Raise the "
                "allowance on the order if the run really went that long."
            )

    def material_cost(self):
        """
        What has gone in, less what came back, at the values posted.

        Summed from what each document froze rather than recomputed from
        today's shelf. A run that drew polymer in March against a ledger
        that has since been corrected would otherwise cost a different
        amount every time somebody looked at it, and none of those
        amounts would be the one in the journal.
        """
        total = Decimal("0")
        for issue in self.posted_issues():
            total += issue.posted_value or Decimal("0")
        # What reached the material after it went in: freight landed on it.
        total += self.added_costs.aggregate(total=models.Sum("amount"))["total"] or Decimal("0")
        return total

    def posted_time(self):
        return self.time_bookings.filter(posted=True, voided_at__isnull=True)

    def conversion_cost(self):
        """Machine time charged to this run, at the values posted."""
        total = Decimal("0")
        for booking in self.posted_time():
            total += booking.posted_value or Decimal("0")
        return total

    def minutes_booked(self):
        total = self.posted_time().aggregate(total=models.Sum("minutes"))["total"]
        return total or Decimal("0")

    def outside_cost(self):
        """What vendors' work has put into this run, at the values posted."""
        return sum(
            (operation.outside_cost() for operation in self.operations.filter(
                is_outside=True
            )),
            Decimal("0"),
        )

    def planned_outside_cost(self):
        """The vendors' standard charges, as frozen onto the steps at release."""
        return sum(
            (operation.planned_outside_cost
             for operation in self.operations.filter(is_outside=True)),
            Decimal("0"),
        )

    def outside_earned(self):
        """
        What the output this run booked was worth in vendors' work.

        The same shape as `conversion_earned`, and for the same reason:
        a run that made half of what it was for has earned half the
        lamination, whatever the laminator has invoiced so far.
        """
        planned = self.planned_outside_cost()
        if not planned:
            return Decimal("0")
        started = self.item.to_stock_quantity(self.started_quantity(), self.uom)
        if not started:
            return Decimal("0")
        made = self.item.to_stock_quantity(
            self.quantity_produced() + self.quantity_scrapped(), self.uom
        )
        return planned / started * made

    def outside_variance(self):
        """Vendors' work charged against vendors' work earned."""
        return self.outside_cost() - self.outside_earned()

    def material_overrun(self):
        """
        What is left in work in progress once machine time and vendors'
        work have taken their overruns: the material's share, in money.

        The remainder a close sends to material variance, and the figure
        a measurement of the output can explain part of. Named once so
        the two cannot drift: an explanation measured against the whole
        of what was left counted a slow loom as polymer nobody could
        account for.
        """
        return self.unaccounted() - self.conversion_variance() - self.outside_variance()

    def output_value(self):
        """What has come out, at the values posted."""
        total = Decimal("0")
        for entry in self.posted_entries():
            total += entry.posted_value or Decimal("0")
        return total

    def last_posted_on(self):
        """
        The latest day an entry was posted against this run, its voids included: an issue, a return, output, time
        booked or a cost added (every document of the run that keeps a journal entry). None if nothing was.
        """
        from django.db.models import Max

        from apps.accounting.models import JournalEntry

        days = []
        for relation in self._meta.related_objects:
            model = relation.related_model
            if relation.field.name != "work_order":
                continue
            for field in model._meta.fields:
                if getattr(field, "related_model", None) is JournalEntry:
                    days.append(model.objects.filter(work_order=self, **{f"{field.name}__posted": True}).aggregate(
                        last=Max(f"{field.name}__date"))["last"])
        return max((to_date(day) for day in days if day), default=None)

    def unaccounted(self):
        """
        What went in and has not come back out as stock or scrap.

        Positive means the run is either unfinished or it ate more than
        the specification said — in polymer, in machine hours, or in
        both. This is the figure the close splits between the two and
        sends to variance, and it goes on reading the same after the
        close: the right number to explain a finished run by, and the
        wrong one to report as a balance.
        """
        return (
            self.material_cost() + self.conversion_cost()
            + self.outside_cost() - self.output_value()
        )

    def wip_balance(self):
        """
        What this run is actually still holding, which after a close is
        nothing.

        A closed order's work in progress was cleared to variance, and
        an order that says otherwise is telling a reader money is in an
        account it has left. `unaccounted()` is the figure behind the
        close; this is the one that has to agree with the ledger.
        """
        if self.status == WorkOrderStatus.CLOSED:
            return Decimal("0")
        return self.unaccounted()

    def conversion_earned(self):
        """
        What the output this run booked was worth in machine time.

        Per unit made rather than per unit ordered: a run that made half
        of what it was for has earned half the machine hours, and the
        rest is an overrun whether the loom was slow or simply stopped.
        Scrap counts — the machine ran to make it.
        """
        if self.planned_conversion_cost is None:
            return Decimal("0")
        # Against what it was planned to START. The planned conversion
        # covers the spoiled units too — the loom ran to make them —
        # so dividing it by the delivered quantity would earn more
        # time per unit than was ever planned, and every run that went
        # exactly to plan would report a favourable time variance.
        ordered = self.item.to_stock_quantity(
            self.started_quantity(), self.uom
        )
        if not ordered:
            return Decimal("0")
        made = self.item.to_stock_quantity(
            self.quantity_produced() + self.quantity_scrapped(), self.uom
        )
        return self.planned_conversion_cost / ordered * made

    def conversion_variance(self):
        """Machine time charged against machine time earned."""
        return self.conversion_cost() - self.conversion_earned()

    def time_variance_minutes(self):
        """
        The same question in hours, which is the one a shift manager can
        answer. Positive means the run took longer than it was planned
        at.
        """
        ordered = self.item.to_stock_quantity(
            self.started_quantity(), self.uom
        )
        if not ordered:
            return Decimal("0")
        made = self.item.to_stock_quantity(
            self.quantity_produced() + self.quantity_scrapped(), self.uom
        )
        # On the machines it was given, at their rates as recorded then (O522): a
        # run on a loom at three quarters of its bank's speed earns a third more.
        assigned = sum((operation.minutes_as_assigned() for operation in self.operations.all()),
                       Decimal("0"))
        earned = assigned * made / ordered  # total first, divide last
        return self.minutes_booked() - earned

    def material_variance(self):
        """
        Kilo for kilo, what the run took against what it should have.

        Returned per item as (item, expected, actual, difference), in
        the item's stocking unit — the number a plant manager reads
        before the money one, because it says which material moved.
        """
        expected = {}
        for component in self.components.select_related("item", "uom"):
            key = component.item_id
            expected[key] = [
                component.item,
                component.item.to_stock_quantity(
                    component.quantity_required, component.uom
                ),
                Decimal("0"),
            ]
        for issue in self.posted_issues():
            for line in issue.lines.select_related("item", "uom"):
                row = expected.setdefault(
                    line.item_id, [line.item, Decimal("0"), Decimal("0")]
                )
                row[2] += line.stock_quantity() * issue.sign()
        return [
            (item, want, got, got - want) for item, want, got in expected.values()
        ]

    # -- the forward path -----------------------------------------------

    @transaction.atomic
    def _check_routing(self, routing):
        from .routing import routings_for

        if routing not in routings_for(self.bom):
            raise ValidationError(
                f"{routing} is not a way {self.bom} is made: neither its own routing nor "
                "one of its alternates.")

    @serialised("status")
    def choose_routing(self, routing):
        """A draft run put on one of its bill's alternates, or back on its own."""
        if self.status != WorkOrderStatus.DRAFT:
            raise ValidationError(
                f"{self} is {self.get_status_display().lower()}; its routing was frozen "
                "at release. Cancel it and raise the run again to make it another way.")
        if not routing.is_active:
            raise ValidationError(f"{routing} has been retired.")
        self._check_routing(routing)
        self.routing = routing
        self.save(update_fields=["routing", "updated_at"])
        return self

    @serialised("status")
    def release(self, on_date=None):
        """
        Freeze the arithmetic and let material be drawn against it.

        Everything that could be wrong about this order is knowable now
        — before a loom runs for three days — so it is all asked now:
        whether the BOM makes what the order says, whether every
        by-product can be valued, whether the components convert into
        the units they are stocked in.
        """
        if self.status != WorkOrderStatus.DRAFT:
            raise ValidationError(
                f"{self} is {self.get_status_display().lower()}; only a draft "
                "order can be released."
            )
        if self.bom.item_id != self.item_id:
            raise ValidationError(
                f"{self.bom} makes {self.bom.item}, and this order is for "
                f"{self.item}."
            )
        if (
            self.sales_order_line_id is not None
            and self.sales_order_line.item_id != self.item_id
        ):
            raise ValidationError(
                f"This run makes {self.item} and is against a customer line "
                f"for {self.sales_order_line.item}. A run covers the line it "
                "is for, or it covers nothing."
            )
        # O821: a printed bag is made only to artwork its customer approved, the latest version they were sent
        # (sales.artwork, the one gate). Asked here, before a press is set up; a stock run names no customer and
        # asks every artwork standing for the bag.
        from apps.sales.artwork import refuse_unapproved_artwork

        refuse_unapproved_artwork(
            self.item, self.sales_order_line.order.customer if self.sales_order_line_id is not None else None)
        if not self.bom.is_active:
            raise ValidationError(f"{self.bom} is not active.")
        if self.bom.is_phantom:
            raise ValidationError(
                f"{self.bom} is a phantom: never made on its own or put on a "
                "shelf. A run that needs it draws its components directly."
            )
        # The recipe in force for output due when this run's output is
        # due — the planner's date where there is one, today otherwise.
        # Asked here, where the other recipe can still be chosen.
        due = self.scheduled_end or to_date(on_date) or timezone.localdate()
        if not self.bom.is_effective_on(due):
            raise ValidationError(
                f"{self.bom} is the recipe for output due "
                f"{self.bom.window_label()}, and this run's is due {due}. "
                "Release it against the recipe in force then."
            )
        self._check_rework()
        # What the run will actually put through the machines, which
        # is more than it delivers wherever the bill expects to reject
        # some of it. Everything below is planned off this rather than
        # off the order: the material, the machine time, the tool
        # life and the output ceiling.
        started = self.bom.start_for(self.quantity_ordered)
        for tool in self.tools.select_related("life_uom"):
            # Asked here, where a worn cylinder can still be swapped
            # for a fresh one. By the first shift the press is set up
            # and the changeover costs a run.
            tool.check_usable(f"go on {self.number or 'this run'}")
            tool.quantity_for(started, self.uom)
        if not self.bom.components.exists():
            raise ValidationError(
                f"{self.bom} has no components, so nothing would ever be issued "
                "against this order and its whole cost would fall to variance."
            )
        scale = self.bom.scale_for(started, self.uom)
        for byproduct in self.bom.byproducts.select_related("item"):
            # Asked here rather than at the first production entry: by
            # then the run is on the floor and the answer has not changed.
            byproduct_value(byproduct, byproduct.quantity * scale, Decimal("0"))

        batch_quantity = started
        if self.uom_id != self.bom.uom_id:
            batch_quantity = self.uom.convert_to(started, self.bom.uom)
        operations = []
        # The bill's own routing unless the planner chose one of its
        # alternates on the draft.
        routing = self.routing or self.bom.routing
        if routing is not None:
            if not routing.is_active:
                raise ValidationError(
                    f"{routing} has been retired. Releasing against it "
                    "would plan this run at times the plant no longer keeps."
                )
            self._check_routing(routing)
            operations = list(routing.operations.select_related("work_centre"))
        for operation in operations:
            if operation.is_outside:
                # No machine of ours to be out of service. The charge is
                # asked now for the same reason a rate is: one counted in
                # the wrong unit fails here rather than at close.
                operation.outside_charge_for(batch_quantity, self.bom.uom)
                continue
            # Asked here, where a rate that nobody has stated can still be
            # stated and a machine that has been taken out can still be
            # swapped. By the first shift the loom has been running a day.
            if not operation.work_centre.is_active:
                raise ValidationError(
                    f"{operation.work_centre} is not in service, and "
                    f"{operation} would put this run on it."
                )
            operation.minutes_for(batch_quantity, self.bom.uom, bom=self.bom)

        self.components.all().delete()
        # What the run draws, a phantom blown through to its own
        # materials, and merged by item: a phantom made of the same
        # polymer the parent also takes directly would otherwise freeze
        # two rows for one item, and `quantity_issued()` reads every
        # issue of the item against each of them — counting it twice.
        # By item alone, whatever unit each line lists it in (O7): keyed by
        # item and unit, polymer in kg and in grammes froze two rows that
        # each counted every issue of it. Lines in more than one unit are
        # merged in the item's stocking unit.
        merged, units = {}, defaultdict(set)
        drawn_rows = list(drawn(self.bom, self.quantity_ordered, self.uom, due))
        for component, _required in drawn_rows:
            units[component.item_id].add(component.uom_id)
        for component, required in drawn_rows:
            key = component.item_id
            if len(units[key]) > 1:
                required = component.item.to_stock_quantity(required, component.uom)
            if key not in merged:
                merged[key] = [component, Decimal("0"), []]
            merged[key][1] += required
            merged[key][2].append(component)
        # Asked of the run as it will be frozen: a phantom blown through can
        # bring a stand-in its own recipe never set beside the parent's.
        check_stand_ins(self, [
            (component.item, [row.item for line in lines
                              for row in line.substitutes.filter(is_active=True)])
            for component, _required, lines in merged.values()
        ])
        for index, (component, required, lines) in enumerate(
            merged.values(), start=1
        ):
            frozen = WorkOrderComponent.objects.create(
                work_order=self, item=component.item, quantity_required=required,
                uom=component.item.uom if len(units[component.item_id]) > 1 else component.uom,
                # For show: every quantity above already carries its
                # own line's waste, so a merged row's is the first line's.
                waste_percent=component.waste_percent,
                line_number=index,
            )
            substituted = set()
            for line in lines:
                for row in line.substitutes.filter(is_active=True):
                    if row.item_id in substituted:
                        continue
                    substituted.add(row.item_id)
                    # Frozen with everything else. A substitution
                    # approved after a run started must not
                    # retrospectively make that run read as issued.
                    WorkOrderSubstitute.objects.create(
                        component=frozen, item=row.item,
                        quantity_per=row.quantity_per, priority=row.priority,
                    )

        self.routing = routing
        # Frozen with everything else. A plant that turns backflushing
        # on halfway through a run would have the first half issued by
        # hand and the second half drawn automatically, and the two
        # would meet in the middle as a variance nobody can explain.
        self.backflush = self.bom.backflush
        self.operations.all().delete()
        for operation in operations:
            if operation.is_outside:
                WorkOrderOperation.objects.create(
                    work_order=self, sequence=operation.sequence,
                    name=operation.name, work_centre=None, is_outside=True,
                    outside_lead_days=operation.outside_lead_days,
                    planned_outside_cost=operation.outside_charge_for(
                        batch_quantity, self.bom.uom
                    ),
                    setup_minutes=Decimal("0"), units_per_hour=None,
                    planned_minutes=Decimal("0"), instructions=operation.instructions,
                )
                continue
            # L11: a station may have left the section since the step's checks were written; released on it, the
            # run could never be closed for want of photos nobody can take.
            from .photo_checks import check_photographable

            check_photographable(operation)
            WorkOrderOperation.objects.create(
                work_order=self, sequence=operation.sequence,
                name=operation.name, work_centre=operation.work_centre,
                setup_minutes=operation.setup_minutes,
                units_per_hour=operation.rate(self.bom.uom, self.bom, achieved=False),
                planned_minutes=operation.minutes_for(batch_quantity, self.bom.uom, bom=self.bom),
                instructions=operation.instructions, photo_checks=operation.photo_checks,
            )

        on_date = to_date(on_date) or timezone.localdate()
        if not self.number:
            self.number = DocumentSequence.next_for(
                "manufacturing.work_order", on_date,
                name="Work Orders", prefix="WO-",
            )
        plan = planned_cost(
            self.bom, self.quantity_ordered, self.warehouse, self.uom, due
        )
        # Divided by what comes OFF THE MACHINE, not by what is
        # delivered. Output is received at this and so is scrap, and
        # the two together are the started quantity: valuing them at a
        # per-delivered-unit cost would credit work in progress with
        # more than ever went into it and close every run on a
        # favourable variance it never earned.
        #
        # The consequence, said plainly: expected spoilage lands in
        # the scrap account like any other scrap rather than being
        # absorbed into the good units. A good sack is worth what a
        # sack costs to make, and the rejects are visible as their own
        # number instead of being buried in the price of the ones that
        # passed.
        stock_quantity = self.item.to_stock_quantity(started, self.uom)
        self.planned_material_cost = plan.materials
        self.planned_conversion_cost = plan.conversion
        self.planned_unit_cost = (
            (plan.net / stock_quantity).quantize(Decimal("0.000001"))
            if stock_quantity else Decimal("0")
        )
        self.quantity_to_start = Decimal(started).quantize(Decimal("0.0001"))
        self.wip_account = ManufacturingSettings.get().wip_account
        # The norms its output is read against, frozen with the recipe (O736).
        from .targets import norms_of
        from .traveller import specification_of

        self.norms = norms_of(specification_of(self))
        self.status = WorkOrderStatus.RELEASED
        self.released_at = timezone.now()
        super().save(update_fields=[
            "number", "planned_unit_cost", "planned_material_cost",
            "planned_conversion_cost", "routing", "backflush",
            "quantity_to_start", "wip_account", "norms", "status", "released_at", "updated_at",
        ])
        return self

    def is_rework(self):
        return self.rework_of_id is not None

    def wip(self, why):
        """
        The account this run's work in progress is on: the one frozen at
        release, or the setting for a run released before there was one.
        """
        if self.wip_account_id is not None:
            return self.wip_account
        return ManufacturingSettings.account("wip", why)

    def add_cost(self, amount, on_date, journal_entry, memo="", came_with=None):
        """
        Cost that reaches this run after the material it belongs to went in:
        freight landed on goods already issued to it is production cost, the
        owner's decision of 9 October (O48). Signed; a release takes it back.

        Open, it is work in progress the close will clear, since the run's
        material cost counts it. Closed, the close cleared the run, and what
        reaches it after is variance, where its material over- and under-use
        went. Returns the account the caller's entry debits; kept on the row.
        """
        if self.status == WorkOrderStatus.CLOSED:
            account = ManufacturingSettings.account("variance", f"cost is reaching {self}, which is closed")
        else:
            account = self.wip(f"cost is reaching {self}")
        AddedCost.objects.create(work_order=self, amount=amount, date=on_date, account=account,
                                 journal_entry=journal_entry, memo=memo[:255], came_with=came_with)
        return account

    def _check_rework(self):
        """
        A rework run names the batch it is putting right, and that
        batch is one an inspection actually failed.

        The second half is the one worth having. Rework consumes stock
        at full value and books it back as good, so a rework order
        pointed at a batch nothing is wrong with is a way of laundering
        a shortage: draw two tonnes of good fabric, book two tonnes of
        good fabric, and the difference disappears into the run.
        """
        from apps.quality.models import ReleaseStatus
        from apps.quality.release import release_status

        if self.bom.is_rework and self.rework_of_id is None:
            raise ValidationError(
                f"{self.bom} is a rework recipe and this run does not say "
                "which batch it is putting right."
            )
        if not self.bom.is_rework and self.rework_of_id is not None:
            raise ValidationError(
                f"This run names {self.rework_of} as the batch to put right, "
                f"but {self.bom} is not a rework recipe."
            )
        # The recipe's half (O275): a rework bill with no line for the failed
        # batch drew none of it and booked good stock from the polymer alone.
        # Asked here because its lines are added after it is saved.
        self.bom.check_rework()
        if self.rework_of_id is None:
            return
        if self.rework_of.item_id != self.item_id:
            raise ValidationError(
                f"{self.rework_of} is a batch of {self.rework_of.item} and "
                f"this run makes {self.item}."
            )
        # Rework is one of the Quality Manager's three choices on a failure that
        # waits for them (RISKS.md, decision 22): a run raised now would take it.
        # The gate's own sentence, so the two cannot word it apart.
        from apps.quality.release import awaiting_decision

        said = awaiting_decision(self.rework_of, "be reworked")
        if said:
            raise ValidationError(said)
        if release_status(self.rework_of) != ReleaseStatus.HELD:
            raise ValidationError(
                f"{self.rework_of} is not held — nothing has failed it. "
                "Reworking a batch that passed draws good stock and books it "
                "back as salvage, which is a shortage with a document over it."
            )

    def reworks(self, item):
        """
        The held batch of `item` this run may draw, or None: the one it was
        raised to put right, and only by a run that makes what it is.
        Asked by every door into the run, so the exemption is one batch
        wide at each of them.
        """
        if self.rework_of_id and item.pk == self.item_id:
            return self.rework_of
        return None

    def backflush_for(self, quantity):
        """
        What booking `quantity` of output draws from the shelf.

        **Scrap consumes material too.** A run that made six hundred
        good and spoiled fifty ate polymer for six hundred and fifty,
        and a backflush counting only the good output under-issues by
        the difference every single time. It then turns up at close as
        a favourable material variance, which reads as the blend
        running light when in fact the issue was never made. That is
        the whole reason this takes a quantity rather than reading the
        entry's good output itself.

        Scaled off the frozen requirement rather than recomputed from
        the bill of materials, because the specification will have
        moved by the time the last shift books its output and the run
        must draw against what it was released on.
        """
        started = self.started_quantity()
        if started <= 0:
            return []
        # Against the started quantity, because the frozen
        # requirements are for the started quantity. A run for a
        # thousand at three per cent reject holds material for a
        # thousand and thirty, and a share taken against the thousand
        # would draw all of it by the time the run had made a
        # thousand — over-issuing by three per cent on every run in
        # the plant.
        share = Decimal(quantity) / started
        rows = []
        for component in self.components.select_related("item", "uom").all():
            # Quantized to what an issue line actually stores, so that
            # what is computed is what is written. Six decimal places
            # rounded into four on save is a difference that turns up
            # at close as a variance with no cause.
            wanted = (component.quantity_required * share).quantize(
                Decimal("0.0001")
            )
            if wanted > 0:
                rows.append((component, wanted))
        return rows

    @serialised("status")
    def close(self, on_date=None, memo=""):
        """
        Stop the run and send what is left in work in progress to
        variance.

        A closed order holds nothing. Whatever went in and did not come
        out is over-consumption — or under, which is just as worth
        explaining — and it belongs in the profit and loss account
        rather than sitting in an asset nobody reconciles.
        """
        if self.status != WorkOrderStatus.RELEASED:
            raise ValidationError(
                f"{self} is {self.get_status_display().lower()}; only a released "
                "order can be closed."
            )
        self._check_no_clock_running("closed")
        # L11: the photographs its steps ask for are part of the run's record; closed without them, nothing asks again.
        # Only a step that ran owes them: a run abandoned before its photographed step is closed, its work in
        # progress to variance, rather than held for good for a photograph of work that never happened.
        from .photo_checks import checks_owed
        untaken = checks_owed(self)
        if untaken:
            raise ValidationError(
                f"{self} is not closed while its photo checks are not all taken: "
                + "; ".join(f"{operation.sequence} {operation.name}: {check}" for operation, check in untaken)
                # Both places a check is taken (O818): the run's own page takes one the station cannot.
                + ". Take them at the station that serves the machine, or on the run's page in the office.")
        # What it sends to variance is what the run holds after its last posting, so it is never dated before
        # that, nor on a day to come (O585): closed on 27 May, a run issued and produced on 1 June showed its
        # variance in May and its work in progress below nothing until June. The reopen asks the same of the close.
        on_date = correction_date(on_date, self.last_posted_on(), f"{self} is not closed on",
                                  "its last posting is dated")
        balance = round_money(self.unaccounted())
        time_overrun = round_money(self.conversion_variance())
        vendor_overrun = round_money(self.outside_variance())
        # Not only when something is left. A run that saved polymer and
        # lost loom time by the same amount leaves nothing in work in
        # progress and two variances that cancel; skipping the entry
        # then reported neither, and the slow loom went unexplained.
        if balance or time_overrun or vendor_overrun:
            label = memo or f"Closing variance on {self.number}"
            rows = [(
                self.wip("a run is being closed"),
                -balance,
            )]
            if time_overrun:
                rows.append((
                    ManufacturingSettings.account(
                        "conversion_variance",
                        "a run is being closed having taken more machine time "
                        "than it was planned at",
                    ),
                    time_overrun,
                ))
            # A vendor's overrun is conversion done by somebody else, and
            # it goes where conversion overruns go rather than into the
            # material remainder below — where somebody looking for
            # missing polymer would find a laminator's price rise.
            if vendor_overrun:
                rows.append((
                    ManufacturingSettings.account(
                        "conversion_variance",
                        "a run is being closed having cost more in vendors' "
                        "work than it was planned at",
                    ),
                    vendor_overrun,
                ))
            # Material takes the remainder rather than being computed in
            # its own right, so the two always come to exactly what was
            # left in work in progress. Scrap, by-product recovery and
            # the rounding on five materials all land here, which is
            # where somebody looking for missing polymer would look.
            self.close_entry, _ = _post_entry(
                on_date, self.number, label, rows,
                balance_to=ManufacturingSettings.account(
                    "variance",
                    "a run is being closed with material unaccounted for",
                ),
            )
        self.status = WorkOrderStatus.CLOSED
        self.closed_at = timezone.now()
        super().save(update_fields=[
            "status", "closed_at", "close_entry", "updated_at",
        ])
        return self.close_entry

    def _check_no_clock_running(self, becoming):
        """
        A machine's clock still running on this run holds it open. Closed
        or cancelled under it, the clock could not be stopped (its hours
        had no open run to go to) nor voided (it had never stopped), and
        the machine could start no other.
        """
        from .station_clock import MachineClock

        running = MachineClock.objects.filter(
            operation__work_order=self, stopped_at__isnull=True,
        ).select_related("machine", "operation").order_by("started_at").first()
        if running is not None:
            raise ValidationError(
                f"{running.machine.code}'s clock has been running on "
                f"{running.operation.name} since "
                f"{timezone.localtime(running.started_at):%d %b %H:%M}. Stop it at the "
                f"station before {self} is {becoming}."
            )

    # -- and back again --------------------------------------------------

    @serialised("status")
    @takes_back
    def cancel(self):
        """
        Abandon an order nothing has been drawn against.

        Once material has gone in there is nothing to cancel — the
        polymer is in a hopper. Such an order is closed, and what it ate
        becomes a variance, which is the honest record.
        """
        if self.status in (WorkOrderStatus.CLOSED, WorkOrderStatus.CANCELLED):
            raise ValidationError(
                f"{self} is already {self.get_status_display().lower()}."
            )
        self._check_no_clock_running("cancelled")
        # Material, machine time and vendors' work all put money into
        # work in progress, and a cancelled run is never closed, so any
        # of them left there stays for ever. Machine time was missing
        # from this check before vendors' work was added to it: a run
        # with only hours booked could be cancelled, and its hours sat
        # in work in progress against an order nobody would look at.
        consumed = (
            self.posted_issues().exists()
            or self.posted_entries().exists()
            or self.posted_time().exists()
            or self.operations.filter(
                outside_movements__posted=True,
                outside_movements__voided_at__isnull=True,
            ).exists()
        )
        if consumed:
            raise ValidationError(
                f"{self} has material, machine time or vendors' work against "
                "it. An order that has consumed something cannot be cancelled "
                "as though it never happened — close it, and what it consumed "
                "becomes a variance."
            )
        self.status = WorkOrderStatus.CANCELLED
        self.cancelled_at = timezone.now()
        super().save(update_fields=["status", "cancelled_at", "updated_at"])
        return self

    @serialised("status", "close_entry")
    def reopen(self, on_date=None, memo=""):
        """
        Undo a close, by reversing it rather than by editing it.

        Written in the same sitting as `close()`, because three of the
        last four defects found in this project were reverse paths that
        were never written at all.
        """
        if self.status != WorkOrderStatus.CLOSED:
            raise ValidationError(f"{self} is not closed.")
        if self.close_entry_id is not None:
            on_date = correction_date(on_date, self.close_entry.date, f"{self} is not reopened on", "it was closed")
            self.reopened_entry = self.close_entry.create_reversal(
                entry_date=on_date,
                memo=memo or f"Reopening {self.number}",
            )
        self.close_entry = None
        self.status = WorkOrderStatus.RELEASED
        self.closed_at = None
        self.reopened_at = timezone.now()
        super().save(update_fields=[
            "status", "closed_at", "reopened_at", "close_entry", "reopened_entry", "updated_at",
        ])
        return self.reopened_entry

    # What release decides on and freezes the cost against. Changed after,
    # a tape run booked its output as masterbatch at tape's cost, and a
    # rework run pointed at a batch that had passed drew it as salvage.
    # Shared rule A (refuse_changing_what_moved), as an order's lines keep theirs: one rule for
    # every record frozen once something has moved against it, not a copy of it here (O127).
    FROZEN_ONCE_MOVED = {name: CONFIRMED for name in ("item", "bom", "uom", "rework_of", "sales_order_line")}

    def what_moved_against_it(self, kind):
        stored = WorkOrder.objects.filter(pk=self.pk).values_list("status", flat=True).first()
        if stored in (None, WorkOrderStatus.DRAFT):
            return ""
        return "been released: raise another run for that, and close or cancel this one"

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            previous = WorkOrder.objects.filter(pk=self.pk).first()
            if previous is not None and previous.status in (
                WorkOrderStatus.CLOSED, WorkOrderStatus.CANCELLED
            ):
                raise ValidationError(
                    f"{self} is {previous.get_status_display().lower()} and "
                    "cannot be changed. Reopen it, or raise another."
                )
            refuse_changing_what_moved(self, lambda: lock_rows(self, refresh=False))
        self._check_not_reworking_a_decision()
        super().save(*args, **kwargs)

    def _check_not_reworking_a_decision(self):
        """
        Raised for, or re-pointed at, a batch waiting for the Quality Manager:
        refused, as release refuses it (`_check_rework`). Rework is one of
        their three choices (RISKS.md, decision 22); a supervisor's run would
        take it from them.
        """
        if self.rework_of_id is None:
            return
        if not self._state.adding and WorkOrder.objects.filter(
                pk=self.pk, rework_of_id=self.rework_of_id).exists():
            return
        from apps.quality.release import awaiting_decision

        said = awaiting_decision(self.rework_of, "be reworked")
        if said:
            raise ValidationError({"rework_of": [said]})


class WorkOrderComponent(AuditModel):
    """
    What this run was expected to take, as at the day it was released.

    A copy, deliberately. The BOM under it is computed from a
    specification and the specification will move; a run already on the
    floor must go on reading against what it was started on.
    """

    work_order = models.ForeignKey(
        WorkOrder, on_delete=models.CASCADE, related_name="components"
    )
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="+")
    quantity_required = models.DecimalField(
        max_digits=18, decimal_places=6,
        help_text="Waste included — what should actually be drawn, not what "
                  "ends up in the product.",
    )
    uom = models.ForeignKey(
        "core.UnitOfMeasure", on_delete=models.PROTECT, related_name="+"
    )
    waste_percent = models.DecimalField(
        max_digits=6, decimal_places=3, default=Decimal("0"),
        help_text="Carried over from the BOM so the expectation can be read "
                  "back apart from the allowance built into it.",
    )
    line_number = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["work_order", "line_number", "id"]

    def __str__(self):
        return f"{self.quantity_required} {self.uom} {self.item.sku}"

    def save(self, *args, **kwargs):
        # Written at release and frozen there: the whole point of the
        # copy is that a run goes on reading against what it started on.
        # Release itself writes these while the order is still a draft.
        if self.work_order.status != WorkOrderStatus.DRAFT:
            raise ValidationError(
                f"{self.work_order} is "
                f"{self.work_order.get_status_display().lower()}; its "
                "requirements were frozen when it was released and a run must "
                "go on reading against what it was started on."
            )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.work_order.status != WorkOrderStatus.DRAFT:
            raise ValidationError(
                f"{self.work_order} is "
                f"{self.work_order.get_status_display().lower()}; its "
                "requirements cannot be removed after release."
            )
        return super().delete(*args, **kwargs)

    def substitute_ratios(self):
        """
        What may stand in for this component, and at what rate.

        Frozen off the bill of materials at release along with
        everything else, so that a substitution approved after a run
        started cannot retrospectively make that run look issued.
        """
        return {
            row.item_id: row.quantity_per
            for row in self.substitutes.select_related("item")
        }

    def quantity_issued(self):
        """
        Net of returns, in the item's stocking unit, stand-ins
        included at their stated rate.

        A run given the approved substitute is a run that got its
        material. Counting only the original would report it as short
        for ever, and the variance would say the blend ran light when
        in fact it ran on the other masterbatch.
        """
        ratios = self.substitute_ratios()
        wanted = {self.item_id: Decimal("1")}
        wanted.update(ratios)
        total = Decimal("0")
        for issue in self.work_order.posted_issues():
            for line in issue.lines.filter(
                item_id__in=wanted
            ).select_related("item", "uom"):
                # Divided, not multiplied: `quantity_per` says how much
                # of the stand-in replaces one of the original, so two
                # kilos of a half-strength grade is one kilo of
                # requirement met.
                total += (
                    line.stock_quantity() * issue.sign() / wanted[line.item_id]
                )
        return total


class WorkOrderSubstitute(AuditModel):
    """What this run was allowed to stand in for a component, as at release."""

    component = models.ForeignKey(
        WorkOrderComponent, on_delete=models.CASCADE, related_name="substitutes"
    )
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="+")
    quantity_per = models.DecimalField(
        max_digits=18, decimal_places=6, default=Decimal("1")
    )
    priority = models.PositiveSmallIntegerField(default=1)

    class Meta:
        ordering = ["component", "priority", "id"]
        constraints = [
            models.CheckConstraint(
                check=Q(quantity_per__gt=0),
                name="work_order_substitute_ratio_positive",
            ),
            models.UniqueConstraint(
                fields=["component", "item"],
                name="one_work_order_substitute_per_component_item",
            ),
        ]

    def __str__(self):
        return f"{self.item.sku} for {self.component.item.sku}"


class WorkOrderOperation(AuditModel):
    """
    One machine's share of one run, as at the day it was released.

    A copy, for the reason every copy here is a copy: the routing under
    it will change — a line is re-rated, an operation is inserted — and
    a run already on the floor must go on reading against what it was
    started on, including how long it was supposed to take.
    """

    work_order = models.ForeignKey(
        WorkOrder, on_delete=models.CASCADE, related_name="operations"
    )
    sequence = models.PositiveIntegerField()
    name = models.CharField(max_length=255)
    work_centre = models.ForeignKey(
        WorkCentre, null=True, blank=True, on_delete=models.PROTECT,
        related_name="work_order_operations",
        help_text="Blank exactly when the step is done outside.",
    )
    is_outside = models.BooleanField(default=False)
    outside_lead_days = models.PositiveIntegerField(default=0)
    planned_outside_cost = models.DecimalField(
        max_digits=18, decimal_places=6, default=Decimal("0"),
        help_text="The vendor's standard charge for the whole run, frozen at "
                  "release. What the run is credited with as its output "
                  "comes off; what the vendor actually charged arrives "
                  "through the goods receipt.",
    )
    machine = models.ForeignKey(
        "manufacturing.Machine", null=True, blank=True,
        on_delete=models.PROTECT, related_name="work_order_operations",
        help_text="Which machine in the bank this run was put on, where the "
                  "planner said. Blank is the honest answer for a bank whose "
                  "machines are interchangeable and where the shift decides "
                  "on the day; the booking records what actually ran it.",
    )
    setup_minutes = models.DecimalField(
        max_digits=10, decimal_places=2, default=Decimal("0")
    )
    units_per_hour = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True,
        help_text="Blank for an outside step, which has no rate on our "
                  "machines. The machine's rated speed for this run, before its "
                  "efficiency, which `planned_minutes` allows for and overall "
                  "equipment effectiveness measures against, resolved at release — "
                  "the operation's own, or the machine's nominal one where the "
                  "operation did not say. Resolved rather than looked up "
                  "again, so a machine re-rated next month does not re-time a "
                  "run that has already happened.",
    )
    planned_start = models.DateTimeField(
        null=True, blank=True,
        help_text="When the committed schedule has it starting — a plan, "
                  "rewritten each time the dispatcher commits one.",
    )
    planned_finish = models.DateTimeField(null=True, blank=True)
    planned_minutes = models.DecimalField(
        max_digits=14, decimal_places=2,
        help_text="Setup plus run time for the whole order, frozen.",
    )
    # L11: the step's instructions and photo checks as they stood at release, set by release alone.
    instructions = models.TextField(blank=True, editable=False)
    photo_checks = models.TextField(blank=True, editable=False)
    machine_minutes = models.DecimalField(
        max_digits=14, decimal_places=2, null=True, blank=True, editable=False,
        help_text="Setup plus run time on the machine it was put on, at that machine's "
                  "rate when it was put there (O522). Blank on no machine, or on one "
                  "that runs at its bank's speed: the planned minutes stand. Recorded "
                  "rather than read from the machine later, so a loom re-rated next "
                  "month does not re-earn a run it has already made.",
    )

    class Meta:
        ordering = ["work_order", "sequence", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["work_order", "sequence"],
                name="one_work_order_operation_per_sequence",
            ),
            models.CheckConstraint(
                check=(
                    Q(is_outside=False) & Q(work_centre__isnull=False)
                    & Q(units_per_hour__isnull=False)
                ) | (
                    Q(is_outside=True) & Q(work_centre__isnull=True)
                    & Q(units_per_hour__isnull=True)
                    & Q(machine__isnull=True)
                ),
                name="work_order_operation_is_inside_or_outside",
            ),
        ]

    def __str__(self):
        return f"{self.work_order} · {self.sequence}. {self.name}"

    def clean(self):
        self._check_machine()

    def _check_machine(self):
        if self.machine_id is not None and self.is_outside:
            raise ValidationError(
                f"{self} is done by a vendor. There is no loom of ours to "
                "put it on."
            )
        if self.machine_id is not None and self.work_centre_id is not None:
            self.machine.check_in(self.work_centre)
            from .machines import refusal

            reason = refusal(self.machine, self.work_order.bom)
            if reason:
                raise ValidationError(f"{self.work_order} cannot go on it: {reason}.")

    # -- an outside step ------------------------------------------------

    def outside_receipts(self):
        return self.outside_movements.filter(
            posted=True, voided_at__isnull=True
        )

    def quantity_back(self):
        """
        What the vendor has sent back, net of anything returned to them,
        in the run's own unit.

        The outside step's progress, the way a booked quantity is an
        inside step's. A cutting table cannot cut fabric that is still
        at the laminator, and this is what lets the next operation say
        so.
        """
        total = Decimal("0")
        for row in self.outside_receipts():
            total += -row.quantity if row.is_return else row.quantity
        return total

    def outside_cost(self):
        """What the vendor's work has put into this run, at the values posted."""
        total = Decimal("0")
        for row in self.outside_receipts():
            total += row.posted_value or Decimal("0")
        return total

    def is_counted(self):
        """
        Whether anybody has said how much has come off this step.

        A booking with a quantity for our own machines; anything back
        from the vendor for an outside one.
        """
        if self.is_outside:
            return self.outside_receipts().exists()
        return self.counted_bookings().exists()

    def posted_bookings(self):
        return self.bookings.filter(posted=True, voided_at__isnull=True)

    def minutes_on(self, machine):
        """
        How long this operation takes on `machine`, setup included: its
        planned minutes where the machine is None (a bank with none
        listed) or runs at its bank's speed, its run time stretched or
        shortened by the machine's own rate where it states one (O481).
        """
        planned = self.planned_minutes or Decimal("0")
        if machine is None or self.is_outside:
            return planned
        setup = min(self.setup_minutes or Decimal("0"), planned)
        return setup + machine.run_minutes(planned - setup)

    def load_minutes(self):
        """
        What this operation holds its bank for, as a load report counts it,
        in minutes of the bank's work, the unit capacity is counted in
        (O521). On no machine yet, its planned minutes. Put on a machine,
        the minutes it holds that machine (minutes_on) read back at that
        machine's speed: a loom at three quarters of the bank holds 830
        minutes of its clock for a 600 kg run, which is 622.5 minutes of
        the bank's work against the 1,080 a day it offers. A rate that
        cannot be read against the bank's keeps the plan here: dispatch
        refuses that machine with the reason, and a load report does not
        stop for it.
        """
        machine = self.machine if self.machine_id else None
        try:
            if machine is None:
                return self.minutes_on(None)
            return machine.bank_minutes(self.minutes_on(machine))
        except ValidationError:
            return self.planned_minutes or Decimal("0")

    def minutes_booked(self):
        total = self.posted_bookings().aggregate(
            total=models.Sum("minutes")
        )["total"]
        return total or Decimal("0")

    def quantity_completed(self):
        """
        What has come off this operation, where the shift counted it.

        A run's progress through its routing: how many sacks have been
        cut against how many have been stitched. Bookings that did not
        count contribute nothing rather than zero, which is the same
        number and a different claim — so a caller wanting to know
        whether anybody counted asks `counted_bookings()`.
        """
        if self.is_outside:
            return self.quantity_back()
        total = self.posted_bookings().aggregate(
            total=models.Sum("quantity_completed")
        )["total"]
        return total or Decimal("0")

    def counted_bookings(self):
        return self.posted_bookings().filter(quantity_completed__isnull=False)

    def feeds(self):
        """The step after this one that somebody counted: the one it feeds."""
        for later in self.work_order.operations.filter(
            sequence__gt=self.sequence
        ).order_by("sequence"):
            if later.is_counted():
                return later
        return None

    def feeds_from(self):
        """
        The operation before this one that somebody actually counted.

        Walked back rather than taken as the immediately preceding
        sequence, because an operation nobody counted is not an
        operation that made nothing — and treating it as zero would
        refuse every booking after it.
        """
        for earlier in self.work_order.operations.filter(
            sequence__lt=self.sequence
        ).order_by("-sequence"):
            if earlier.is_counted():
                return earlier
        return None

    def check_booking(self, minutes, completed):
        """
        Whether this booking is physically possible.

        Three questions, all of which a shift can get wrong by typing:
        whether the machine can have run that long, whether the run can
        have made that much, and whether the operation before this one
        has fed it that much. The third is the one no general-purpose
        system asks, and the one that catches a shift booking against
        the wrong line: a sack cannot be stitched before it is cut.
        """
        order = self.work_order
        if self.planned_minutes > 0:
            allowed = self.planned_minutes * (
                Decimal("1") + (order.time_allowance_percent or Decimal("0"))
                / Decimal("100")
            )
            if self.minutes_booked() + minutes > allowed:
                raise ValidationError(
                    f"{self} was planned at {self.planned_minutes} minutes and "
                    f"allows {order.time_allowance_percent}% over. Booking "
                    f"{minutes} on top of {self.minutes_booked()} would take it "
                    f"past {allowed:.2f}. Raise the allowance on the order if "
                    "the machine really ran that long."
                )
        if completed is None:
            return
        made = order.item.to_stock_quantity(completed, order.uom)
        already = order.item.to_stock_quantity(
            self.quantity_completed(), order.uom
        )
        ceiling = order.maximum_output()
        if already + made > ceiling:
            raise ValidationError(
                f"{self} would have made {already + made} against a run for "
                f"{order.quantity_ordered} {order.uom}, which allows up to "
                f"{ceiling}."
            )
        # What the booked minutes could have made at this operation's own
        # rate. A line does run above its nominal speed — good polymer,
        # an experienced crew — so the same allowance the order gives to
        # time is given to speed, both being two sides of one rate being
        # approximate. Five times the rate is a typed figure, and it had
        # a line reading 556% performance.
        #
        # Setup produces nothing, which this is naturally tolerant of:
        # the minutes the output should have needed can only be smaller
        # than the minutes booked, so setup only widens the margin.
        rate = self.units_per_hour
        if rate:
            in_bom_units = order.uom.convert_to(
                already + made, order.bom.uom
            ) if order.uom_id != order.bom.uom_id else (already + made)
            should_have_taken = in_bom_units / rate * Decimal("60")
            allowed_minutes = (self.minutes_booked() + minutes) * (
                Decimal("1") + (order.time_allowance_percent or Decimal("0"))
                / Decimal("100")
            )
            if should_have_taken > allowed_minutes:
                raise ValidationError(
                    f"{self} runs at {rate} an hour, so "
                    f"{self.minutes_booked() + minutes} minutes could not have "
                    f"made {already + made}: that would have needed "
                    f"{should_have_taken:.1f} minutes. Either the quantity or "
                    "the time is mistyped, or the rate on the routing is wrong."
                )
        upstream = self.feeds_from()
        if upstream is not None:
            fed = order.item.to_stock_quantity(
                upstream.quantity_completed(), order.uom
            )
            if already + made > fed:
                raise ValidationError(
                    f"{self} would have made {already + made} from the "
                    f"{fed} that {upstream.name} has fed it. Nothing can leave "
                    "an operation that never went into it — check which "
                    "operation this shift was booked against."
                )

    FROZEN_AT_RELEASE = (
        "sequence", "name", "work_centre_id", "setup_minutes",
        "units_per_hour", "planned_minutes", "is_outside",
        "outside_lead_days", "planned_outside_cost",
    )

    @transaction.atomic
    def save(self, *args, **kwargs):
        # Its run held, and its status read as stored, before it decides anything (O254): read from the object
        # in hand, a run closed meanwhile still read released, and a loom change landed on a closed run. The
        # object is not read again: a release saving its operations holds changes of its own not yet saved.
        if self._stored_run_status() not in (None, WorkOrderStatus.DRAFT):
            self._check_only_the_assignment_moved()
        self._check_machine()
        update_fields = kwargs.get("update_fields")
        if update_fields is None or "machine" in update_fields:
            self._record_machine_minutes()
            if update_fields is not None and "machine_minutes" not in update_fields:
                kwargs["update_fields"] = [*update_fields, "machine_minutes"]
        super().save(*args, **kwargs)

    def _record_machine_minutes(self):
        """
        The minutes this operation takes on its machine, recorded when the
        machine is given (O522): by the dispatcher's commit or by hand.
        Kept while the machine stays the same, so a re-rating afterwards
        changes nothing already decided; worked again when it moves.
        """
        stored = (WorkOrderOperation.objects.filter(pk=self.pk)
                  .values_list("machine_id", "machine_minutes").first() if self.pk else None)
        if stored is not None and stored[0] == self.machine_id and self.machine_id is not None:
            self.machine_minutes = stored[1]
            return
        self.machine_minutes = None
        if self.machine_id is None or self.is_outside:
            return
        try:
            minutes = self.minutes_on(self.machine)
        except ValidationError:
            # The dispatcher refuses that machine with the reason; one put
            # there by hand earns the plan, as a machine with no rate does.
            return
        if minutes != (self.planned_minutes or Decimal("0")):
            self.machine_minutes = minutes.quantize(Decimal("0.01"))

    def minutes_as_assigned(self):
        """Minutes on the machine it was given, as recorded then; the planned ones otherwise."""
        if self.machine_minutes is not None:
            return self.machine_minutes
        return self.planned_minutes or Decimal("0")

    def _check_only_the_assignment_moved(self):
        """
        Which loom a released run is on may still change. What it is
        and how long it takes may not.

        This guard used to refuse every save on a released operation,
        with a message saying the routing was frozen — and the machine
        is not the routing. Choosing the loom is a scheduling
        decision, and a plant makes it on the morning of the run, well
        after release; a guard that reads "the routing is frozen" and
        means "nothing may be recorded here again" is the shape this
        project has paid for before.

        Closed and cancelled are another matter. Moving a finished run
        to a different loom rewrites which machine ate the polymer,
        and the by-loom reports are read back over history.
        """
        order = self.work_order
        status = self._stored_run_status()  # held already by save(); asked here, where the status decides
        previous = (
            WorkOrderOperation.objects.filter(pk=self.pk).first()
            if self.pk else None
        )
        moved_only_the_machine = (
            previous is not None
            and status == WorkOrderStatus.RELEASED
            and all(
                getattr(previous, field) == getattr(self, field)
                for field in self.FROZEN_AT_RELEASE
            )
        )
        if moved_only_the_machine:
            return
        raise ValidationError(
            f"{order} is {WorkOrderStatus(status).label.lower()}; its routing "
            "was frozen when it was released."
        )

    def _stored_run_status(self):
        """Its run held (lock_rows, not read again into the object in hand) and its status as stored."""
        if self.work_order_id is None:
            return None
        lock_rows(self.work_order, refresh=False)
        return WorkOrder.objects.filter(pk=self.work_order_id).values_list("status", flat=True).first()

    @transaction.atomic
    def delete(self, *args, **kwargs):
        status = self._stored_run_status()
        if status not in (None, WorkOrderStatus.DRAFT):
            raise ValidationError(
                f"{self.work_order} is "
                f"{WorkOrderStatus(status).label.lower()}; its routing "
                "cannot be changed after release."
            )
        return super().delete(*args, **kwargs)


def _post_entry(on_date, reference, memo, rows, balance_to=None):
    """
    Write one journal entry from signed amounts: positive is a debit.

    `balance_to` is the account that takes whatever the other rows come
    to, and it is not optional in spirit. Rounding a total and rounding
    its parts are different numbers: a blend of five materials whose
    values each carry a fraction of a paisa sums to one figure and
    rounds to another, and an entry built from both is out by a paisa
    and refused by the ledger — which is how this was found, on the
    first run with real prices in it. Giving the balancing side the sum
    of the rounded rows makes the entry balance by construction rather
    than by luck.

    Returns the entry and what the balancing account actually took, so
    the caller freezes the figure that is in the journal rather than
    the one it started with.

    Written out rather than put through `post_inventory_entry`, whose
    counterpart is goods received not invoiced going in and cost of
    sales going out. Neither is work in progress, and no argument to it
    spells one — this project has already posted a document backwards
    by bending that helper to a shape it did not have.
    """
    totals = {}
    for account, amount in rows:
        amount = round_money(amount)
        if not amount:
            continue
        totals[account] = totals.get(account, Decimal("0")) + amount
    balancing = Decimal("0")
    if balance_to is not None:
        balancing = -sum(totals.values(), Decimal("0"))
        if balancing:
            totals[balance_to] = totals.get(balance_to, Decimal("0")) + balancing
    rows = [(account, amount) for account, amount in totals.items() if amount]
    if not rows:
        return None, balancing
    entry = JournalEntry.objects.create(
        date=on_date, reference=reference or "", memo=memo[:255]
    )
    for account, amount in rows:
        if amount > 0:
            JournalLine.objects.create(
                entry=entry, account=account, debit=amount, description=memo[:255]
            )
        else:
            JournalLine.objects.create(
                entry=entry, account=account, credit=-amount, description=memo[:255]
            )
    entry.post()
    return entry, balancing


def output_into(lot):
    """
    What production put into `lot`, as the entries that did it say: one (day, quantity in the item's stocking unit,
    as it went on the shelf) per standing output. A voided entry is left out; a customer return or a return to
    stores is no output. Registered with quality (the ISI register counts a lot's bags by it).
    """
    return list(ProductionEntry.objects.filter(
        lot=lot, posted=True, voided_at__isnull=True, stock_movement__isnull=False,
    ).order_by("entry_date", "id").values_list("entry_date", "stock_movement__quantity"))


def _take_back_off(item, warehouse, moved, occurred_at, booked_on, reference, notes):
    """
    Goods a posting put on the shelf, taken back off by its void at what
    removing them takes off the shelf now, which is returned: what the
    stock ledger will take, whatever they went on at. Written at the
    posted figure instead, a void of 1,000 kg of tape put on at 91.71
    onto a shelf averaging 70.86 took 91,711.34 out of the ledger and
    70,855.67 off the shelf, and the two never met again.
    """
    from apps.inventory.tracking import refuse_drawing_what_is_promised

    quantity = moved.quantity
    # Output voided after another run's creels took it (O276): that run's roll would draw nothing.
    refuse_drawing_what_is_promised(moved.lot, warehouse, quantity, action="be taken back off")
    going = cost_of_removing(item, warehouse, quantity, lot=moved.lot)
    StockMovement.objects.create(
        item=item, warehouse=warehouse, movement_type=MovementType.ISSUE,
        uom=item.uom, quantity=-quantity,
        unit_cost=(going / quantity).quantize(RATE_PLACES) if quantity else Decimal("0"),
        value=-going, lot=moved.lot, bin=moved.bin, occurred_at=occurred_at, booked_on=booked_on,
        reference=reference, notes=notes[:255],
    )
    return going


def _rate_of(value, quantity):
    """A movement's rate, at its eight places, for reading: its money is its value (O269)."""
    if not quantity:
        return Decimal("0")
    return (value / quantity).quantize(RATE_PLACES)


def _post_void_variance(on_date, reference, memo, taken_back):
    """
    [(item, what its posting put on the shelf, what taking it back off
    removed)] -> the entry that books the difference to material
    variance, or None where there is none. The void's own reversal
    credits inventory with what went on; this brings the account to what
    left, so the account and the shelf agree.
    """
    put_on, taken_off = {}, {}
    for item, value, going in taken_back:
        put_on[item] = put_on.get(item, Decimal("0")) + value
        taken_off[item] = taken_off.get(item, Decimal("0")) + going
    rows = [(inventory_account_for(item), round_money(put_on[item]) - taken_off[item])
            for item in put_on]
    if not any(round_money(amount) for _account, amount in rows):
        return None
    entry, _ = _post_entry(on_date, reference, memo, rows, balance_to=ManufacturingSettings.account(
        "variance", "a void took goods back off the shelf at other than they went on at",
    ))
    return entry


def _check_order_is_open_for(order, what):
    """
    Refuse to move money on a run that has been closed.

    A close sends everything left in work in progress to variance and
    nobody looks at the order again. Voiding a document against it
    afterwards puts money back into an account that is supposed to be
    empty, where it stays — which is exactly the sort of balance this
    module exists to make impossible. Reopening reverses the close
    first, and reopening is a posting rather than an edit.

    Asked holding the run, as every posting asks: a void that read the
    run released while a close summed it, document and all, committed
    its reversal into the work in progress the close had just cleared.
    """
    lock_rows(order)
    if not order.is_open():
        raise ValidationError(
            f"{order} is {order.get_status_display().lower()}, so you cannot "
            f"{what}: the money would land in work in progress and stay there. "
            "Reopen the order first."
        )


# The places a stock movement's quantity is kept at, and its rate.
STOCK_PLACES = Decimal("0.0001")
RATE_PLACES = Decimal("0.00000001")


def check_drawn_on(step, following, taken, left):
    """
    A count the next step has already drawn on stands. `following` has
    taken `taken` from `step`, which without the count being withdrawn
    passed on `left`. Asked of a step's report and of a time booking's
    count alike: voiding one extruder count of two after the winder had
    wound both left 500 extruded and 1,000 wound.
    """
    if taken > left:
        raise ValidationError(
            f"{following.name} has already taken {_shown(taken)} from {step.name}; "
            f"without this count it passed on {_shown(left)}."
        )


def _shown(quantity):
    """A quantity as a sentence says it: 40, not 40.0000."""
    return format(Decimal(quantity).normalize(), "f")


class VoidedNotDeleted:
    """
    A posted floor document is corrected by voiding it, never by deleting
    it: its stock movements and its entry would stay with nothing left to
    say why, and its lines go with it by cascade, which never asks their
    own guard. A supervisor deleted a posted issue, entry and booking over
    the API, and work in progress held 10,000, -47,125.67 and 360 against
    runs that said nothing was left.
    """

    @serialised("posted")
    def delete(self, *args, **kwargs):
        if self.posted:
            raise ValidationError(f"Cannot delete {self} once it is posted. Void it instead.")
        return super().delete(*args, **kwargs)


def _give_back_added_cost(issue, lines, on_date, occurred_at, label):
    """
    A voided issue's goods go back to the shelf, and the freight that reached
    the run with them goes back with them (R4): off the run (its WIP, or the
    variance once it is closed), onto the shelf as a value-only movement, Dr
    inventory. Left on the run, the 48 of freight on 6 units stayed in WIP on
    a run with no material, and the 6 back on the shelf carried none of it.
    """
    entry, rows = None, []
    for line in lines:
        if line.stock_movement_id is None:
            continue
        owed = AddedCost.objects.filter(came_with_id=line.stock_movement_id).aggregate(
            total=models.Sum("amount"))["total"] or Decimal("0")
        if owed <= 0:
            continue
        if entry is None:
            entry = JournalEntry.objects.create(date=on_date, reference=issue.number,
                                                memo=f"{label}: landed cost back to the shelf"[:255])
        account = issue.work_order.add_cost(-owed, on_date, entry, label, came_with=line.stock_movement)
        StockMovement.objects.create(
            item=line.item, warehouse=issue.warehouse, movement_type=MovementType.ADJUSTMENT,
            uom=line.item.uom, lot=line.lot, bin=line.bin, quantity=Decimal("0"),
            value=owed, reference=issue.number, occurred_at=occurred_at, booked_on=on_date,
            notes=f"{label}: landed cost back with the goods",
        )
        rows += [(inventory_account_for(line.item), owed), (account, -owed)]
    if entry is None:
        return None
    for account, value in rows:
        JournalLine.objects.create(entry=entry, account=account, description=entry.memo,
                                   debit=value if value > 0 else Decimal("0"),
                                   credit=-value if value < 0 else Decimal("0"))
    entry.post()
    return entry


class AddedCost(AuditModel):
    """
    Cost that reached a run after its material went in (WorkOrder.add_cost):
    the share of a freight bill on goods already issued to it. Booked by the
    entry that landed the freight, and counted in the run's material cost.
    """

    work_order = models.ForeignKey(WorkOrder, on_delete=models.PROTECT, related_name="added_costs")
    amount = models.DecimalField(max_digits=18, decimal_places=2, help_text="Signed: a release is negative.")
    date = models.DateField()
    account = models.ForeignKey(
        "accounting.Account", on_delete=models.PROTECT, related_name="+",
        help_text="What the entry debited: the run's work in progress, or the variance once it was closed.",
    )
    journal_entry = models.ForeignKey("accounting.JournalEntry", on_delete=models.PROTECT, related_name="+")
    memo = models.CharField(max_length=255, blank=True)
    came_with = models.ForeignKey(
        StockMovement, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="The issue movement the goods it reached the run on left the shelf by: voided, "
                  "the cost goes back to the shelf with them (R4).",
    )

    class Meta:
        ordering = ["date", "id"]
        constraints = [
            # Signed by design (a release is negative), never nothing.
            models.CheckConstraint(check=~Q(amount=0), name="added_cost_moves_something"),
        ]

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            raise ValidationError("A cost added to a run is posted; a release adds the opposite.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A cost added to a run is posted; a release adds the opposite.")


class IssueDirection(models.TextChoices):
    ISSUE = "issue", "Issued to the run"
    RETURN = "return", "Returned to the store"


def _check_whose(issue, line):
    """
    Stock that is not the company's goes only where its owner allows.

    A vendor's consignment is bought before it is used: drawn at nothing
    into a run, it would be consumed without ever being paid for. A
    customer's material goes into that customer's runs only, and comes
    back to the shelf it left: handed back into the company's own store,
    stock that cost nothing would sit in its average.
    """
    store = issue.warehouse
    if store.consignment_vendor_id and issue.direction == IssueDirection.ISSUE:
        raise ValidationError(
            f"{store} holds {store.consignment_vendor}'s stock; draw it into your own "
            "before it goes into a run."
        )
    if store.held_for_id and issue.direction == IssueDirection.ISSUE:
        order_line = issue.work_order.sales_order_line
        customer_id = order_line.order.customer_id if order_line is not None else None
        if customer_id != store.held_for_id:
            raise ValidationError(
                f"{store} holds {store.held_for}'s material, and {issue.work_order} is "
                + (f"for {order_line.order.customer}." if order_line is not None
                   else "not for any customer's order.")
                + " It goes into their work only."
            )
    if issue.direction == IssueDirection.RETURN and line.returns_line_id is not None:
        came_from = line.returns_line.issue.warehouse
        if came_from.pk != store.pk and (came_from.holds_others_goods()
                                          or store.holds_others_goods()):
            raise ValidationError(
                f"That material came from {came_from}; it goes back there, not to {store}."
            )


class MaterialIssue(VoidedNotDeleted, AuditModel):
    """
    Material drawn from the store against a run, or handed back.

    A return is this document the other way round rather than a
    negative issue, and each of its lines names the issue line it
    reverses. That is not tidiness: material goes out at what taking it
    off the shelf costs, and by the time any of it comes back the shelf
    has moved. Returning it at today's average would hand the run a
    credit it never received and leave the difference in work in
    progress with nothing to explain it.
    """

    number = models.CharField(max_length=32, blank=True)
    work_order = models.ForeignKey(
        WorkOrder, on_delete=models.PROTECT, related_name="issues"
    )
    direction = models.CharField(
        max_length=8, choices=IssueDirection.choices, default=IssueDirection.ISSUE
    )
    issue_date = models.DateField()
    contractor = models.ForeignKey(
        "core.Party", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
        help_text="Whose looms the material went to, where a contractor runs "
                  "them: the tape they are then accountable for.",
    )
    warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, related_name="material_issues"
    )
    memo = models.CharField(max_length=255, blank=True)
    posted = models.BooleanField(default=False)
    posted_at = models.DateTimeField(null=True, blank=True, editable=False)
    posted_value = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True, editable=False,
        help_text="What this document actually moved, frozen when it posted. "
                  "The work-in-progress balance is a sum of these rather than a "
                  "recomputation, so it cannot come to a different answer from "
                  "the journal it was posted to.",
    )
    journal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
    )
    voided_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
    )
    void_variance_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
        help_text="On the void of a return: what taking the material back off "
                  "the shelf removed, against what it came back at, booked to "
                  "material variance. The shelf may have moved in between.",
    )
    voided_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-issue_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["number"], condition=~Q(number=""),
                name="material_issue_number_unique",
            ),
        ]

    def __str__(self):
        return self.number or f"Draft material issue {self.pk}"

    def sign(self):
        """+1 when material went out to the run, -1 when it came back."""
        return Decimal("1") if self.direction == IssueDirection.ISSUE else Decimal("-1")

    def is_voided(self):
        return self.voided_at is not None

    @serialised("posted")
    def post(self, memo=""):
        # Whether the order is still open is decided on below; closing it
        # at the same moment must wait, or this lands in WIP after the close.
        lock_rows(self.work_order)
        if self.posted:
            raise ValidationError(f"{self} is already posted.")
        lines = list(self.lines.select_related("item", "uom", "lot"))
        if not lines:
            raise ValidationError("Cannot post a material issue with no lines.")
        if not self.work_order.is_open():
            raise ValidationError(
                f"{self.work_order} is "
                f"{self.work_order.get_status_display().lower()}; material can "
                "only move against a released order."
            )
        # Before anything reads the shelf: two issues can each find
        # enough polymer for a run and between them take more than there
        # is.
        lock_positions((line.item, self.warehouse) for line in lines)

        self.issue_date = to_date(self.issue_date)
        occurred_at = timezone.now()
        if not self.number:
            self.number = DocumentSequence.next_for(
                "manufacturing.material_issue", self.issue_date,
                name="Material Issues", prefix="MI-",
            )
        label = memo or self.memo or f"{self.get_direction_display()} {self.number}"

        total = Decimal("0")
        by_item = {}
        if self.direction == IssueDirection.ISSUE:
            from apps.inventory.tracking import refuse_drawing_what_is_promised

            # A named doff on another run's creels is that run's (review F3); this run's own are its own.
            for line in lines:
                refuse_drawing_what_is_promised(line.lot, self.warehouse, line.stock_quantity(),
                                                holder=self.work_order, action=f"go to {self.work_order}")
        for line in lines:
            value = line.post(self, occurred_at, label)
            total += value
            by_item[line.item] = by_item.get(line.item, Decimal("0")) + value

        wip = self.work_order.wip("material is being issued to a run")
        rows = [
            (inventory_account_for(item), -value * self.sign())
            for item, value in by_item.items()
        ]
        self.journal_entry, charged = _post_entry(
            self.issue_date, self.number, label, rows, balance_to=wip
        )
        self.posted = True
        self.posted_at = occurred_at
        # What work in progress actually took, to the paisa, rather than
        # the unrounded sum it was worked out from.
        self.posted_value = charged
        super().save(update_fields=[
            "number", "issue_date", "posted", "posted_at", "posted_value",
            "journal_entry", "updated_at",
        ])
        return self.journal_entry

    def raised_by(self):
        """
        The standing document that raised this issue and undoes it with
        itself, if any: output that backflushed it, a tape load, a roll
        mounted or taken off. None for an issue somebody raised by hand.
        """
        from .process_rolls import RollMount
        from .tape_loads import TapeLoad

        return (
            self.backflushed_by.filter(voided_at__isnull=True).first()
            or TapeLoad.objects.filter(issue=self, voided_at__isnull=True).first()
            or RollMount.objects.filter(
                Q(issue=self) | Q(returned=self), voided_at__isnull=True
            ).first()
        )

    @takes_back
    def void_with(self, owner, on_date=None, memo=""):
        """Void this as part of voiding `owner`, the document that raised it."""
        self._voided_with = owner
        try:
            return self.void(on_date=on_date, memo=memo)
        finally:
            # Left set, a later void of this object would pass the guard too.
            self._voided_with = None

    @serialised("posted", "voided_at")
    @takes_back
    def void(self, on_date=None, memo=""):
        """Undo a posting that should not have happened at all."""
        if not self.posted:
            raise ValidationError(f"{self} is not posted.")
        if self.is_voided():
            raise ValidationError(f"{self} is already voided.")
        _check_order_is_open_for(self.work_order, "void this issue")
        # Voided on its own, a backflush left 500 kg of tape on the shelf
        # made of no polymer at all, and a load or a mount went on naming
        # a doff or a roll that had gone back, and could never be undone.
        owner = self.raised_by()
        if owner is not None and owner != getattr(self, "_voided_with", None):
            raise ValidationError(
                f"{self} was raised by {owner._meta.verbose_name} {owner}, which "
                "stands. Void that, and this goes with it."
            )
        # The relation is line-to-line: a return line names the issue
        # line it hands back, so the question is asked of this
        # document's lines rather than of the document.
        if self.lines.filter(
            returned_by__issue__posted=True,
            returned_by__issue__voided_at__isnull=True,
        ).exists():
            raise ValidationError(
                f"{self} has material returned against it. Void the return "
                "first, or the store would be crediting stock back against an "
                "issue that no longer exists."
            )
        on_date = correction_date(on_date, getattr(self.journal_entry, "date", None),
                                  f"{self} is not voided on", "it was posted")
        occurred_at = timezone.now()
        label = memo or f"Void of {self.number}"
        lines = list(self.lines.select_related("item", "uom", "lot"))
        lock_positions((line.item, self.warehouse) for line in lines)
        taken_back = []
        for line in lines:
            going = line.reverse(self, occurred_at, label, on_date)
            if going is not None:
                taken_back.append((line.item, line.value_moved(), going))
        if self.journal_entry_id:
            self.voided_entry = self.journal_entry.create_reversal(
                entry_date=on_date, memo=label
            )
        self.void_variance_entry = _post_void_variance(on_date, self.number, label, taken_back)
        _give_back_added_cost(self, lines, on_date, occurred_at, label)
        self.voided_at = occurred_at
        super().save(update_fields=[
            "voided_entry", "void_variance_entry", "voided_at", "updated_at",
        ])
        return self.voided_entry

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            previous = MaterialIssue.objects.filter(pk=self.pk).first()
            if previous is not None and previous.posted:
                raise ValidationError(
                    f"Cannot modify {self} once it is posted. Void it and raise "
                    "another."
                )
        super().save(*args, **kwargs)


class MaterialIssueLine(AuditModel):
    issue = models.ForeignKey(
        MaterialIssue, on_delete=models.CASCADE, related_name="lines"
    )
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(
        max_digits=18, decimal_places=4,
        help_text="Always positive. Which way it moves is the document's "
                  "direction, not the line's sign.",
    )
    uom = models.ForeignKey(
        "core.UnitOfMeasure", on_delete=models.PROTECT, related_name="+"
    )
    lot = models.ForeignKey(
        "inventory.Lot", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
    )
    bin = models.ForeignKey(
        "inventory.StorageBin", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
    )
    returns_line = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT,
        related_name="returned_by",
        help_text="On a return, the issue line this hands back. Required, "
                  "because the value coming back is the value that went out and "
                  "the shelf has moved since.",
    )
    unit_cost = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True, editable=False,
        help_text="What a unit was worth when it moved, frozen here, to read. "
                  "Nothing is worked out from it: see `posted_value`.",
    )
    posted_value = models.DecimalField(
        max_digits=24, decimal_places=8, null=True, blank=True, editable=False,
        help_text="What this line moved, the total, frozen when it posted: what "
                  "the issue took off the shelf, or what a return put back. A "
                  "return and a void work from it rather than from the rate: "
                  "30,000 kg taken at 2,125,670.33 came back at a six-place rate "
                  "as 2,125,670.34, and work in progress was left at -0.01.",
    )
    stock_movement = models.ForeignKey(
        StockMovement, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
        help_text="The movement this wrote, so the reversal knows what to undo "
                  "rather than reconstructing it.",
    )
    line_number = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["issue", "line_number", "id"]
        constraints = [
            models.CheckConstraint(
                check=Q(quantity__gt=0), name="material_issue_quantity_positive"
            ),
        ]

    def __str__(self):
        return f"{self.quantity} {self.uom} {self.item.sku}"

    def stock_quantity(self):
        return self.item.to_stock_quantity(self.quantity, self.uom)

    def _check_may_be_drawn(self, issue):
        """
        A held batch does not go into a run — except into the run that
        exists to put it right.

        The exemption is exactly one batch wide. Without it a rework
        order cannot consume the roll it was raised for, which makes
        the whole disposition useless; widened by one inch it becomes
        the way every held batch gets used, because a rework order is
        easy to raise and quality holds are inconvenient. So the line
        must name the failed batch itself: a rework run drawing good
        stock of the same item is salvage on paper and a shortage in
        fact.
        """
        order = issue.work_order
        if order.rework_of_id and self.item_id == order.item_id:
            if self.lot_id != order.rework_of_id:
                raise ValidationError(
                    f"{order} is reworking {order.rework_of}, and this line "
                    f"draws {self.item} from "
                    f"{self.lot or 'no batch in particular'}. A rework run "
                    "consumes the batch it was raised for and no other — "
                    "drawing good stock instead books salvage the plant never "
                    "made."
                )
        # The warehouse too: a quarantine bay holds goods nobody has
        # accepted, and a run drew 40 kg out of one that a delivery and a
        # transfer both refused.
        check_released(self.item, self.lot, action="go into a run",
                       warehouse=issue.warehouse, reworking=order.reworks(self.item))

    def _check_return(self, issue):
        """
        A return hands back what the issue line it names drew and has not
        had back yet: the same material, out of the same batch, off an
        issue that stands.

        The mirror of `MaterialIssue.void`, which refuses while returns
        stand against the issue. Asked with the named line locked, so two
        returns of the same kilos cannot both find them still out.
        """
        if self.returns_line_id is None:
            raise ValidationError(
                f"{self}: a return must name the issue line it hands back. "
                "Material comes back at what it went out at, and the shelf "
                "has moved since."
            )
        line = self.returns_line
        lock_rows(line)
        drawn = line.issue
        if drawn.work_order_id != issue.work_order_id:
            raise ValidationError(
                f"{self}: that issue line belongs to {drawn.work_order}, not to "
                f"{issue.work_order}."
            )
        if drawn.direction != IssueDirection.ISSUE:
            raise ValidationError(
                f"{self}: {line} on {drawn} is itself a return. A return names the "
                "issue line the material went out on."
            )
        if not drawn.posted or drawn.is_voided():
            raise ValidationError(
                f"{self}: {drawn} {'was voided' if drawn.posted else 'is not posted'}, "
                "so nothing went out on it to come back."
            )
        # Dated as a correction of the issue it hands back (O656): never before the material went out, nor on a
        # day still to come. A return dated before its issue credited the run's work in progress before it had
        # been debited, and one dated forty days on was numbered in a year still to come.
        correction_date(issue.issue_date, drawn.issue_date, f"{drawn.number} is not returned on", "it was issued")
        if line.item_id != self.item_id or line.lot_id != self.lot_id:
            raise ValidationError(
                f"{self}: that line drew {line.item}"
                + (f" from {line.lot}" if line.lot_id else "")
                + ". A return hands back what its line drew, out of the batch it "
                "drew it from."
            )
        back = sum((
            row.stock_quantity() for row in line.returned_by.filter(
                issue__posted=True, issue__voided_at__isnull=True,
            ).select_related("item", "uom")
        ), Decimal("0"))
        # This return's other lines on the same issue line count too: the
        # document is not posted yet, so the filter above cannot see them,
        # and two lines of 60 handed back 120 of 100 drawn.
        here = sum((
            row.stock_quantity() for row in issue.lines.filter(
                returns_line=line,
            ).exclude(pk=self.pk).select_related("item", "uom")
        ), Decimal("0"))
        out = line.stock_quantity() - back - here
        if self.stock_quantity() > out:
            raise ValidationError(
                f"{self}: that line drew {_shown(line.stock_quantity())} {self.item.uom} "
                f"and {_shown(back)} has come back against it"
                + (f", with {_shown(here)} more on this return's other lines" if here else "")
                + f", so {_shown(out)} can come back, not {_shown(self.stock_quantity())}."
            )

    def post(self, issue, occurred_at, label):
        """Write the movement and return what it was worth, unsigned."""
        # In the stocking unit, at the places the ledger keeps: the rate
        # below is per stocking unit, and a movement written in the line's
        # own unit would be restated as if the rate were per that unit.
        quantity = self.stock_quantity().quantize(STOCK_PLACES)
        _check_whose(issue, self)
        if issue.direction == IssueDirection.ISSUE:
            check_available(
                self.item, issue.warehouse, quantity, lot=self.lot,
                action="issue",
            )
            self._check_may_be_drawn(issue)
            value = cost_of_removing(
                self.item, issue.warehouse, quantity, lot=self.lot
            )
            movement_quantity = -quantity
            movement_type = MovementType.ISSUE
        else:
            self._check_return(issue)
            value = self._value_coming_back(issue, quantity)
            movement_quantity = quantity
            movement_type = MovementType.RECEIPT
        # The total is the fact, to the paisa the journal books (O269); a
        # return and a void work from this figure, and the shelf moves by it.
        value = to_paisa(value)
        self.posted_value = value
        self.unit_cost = (
            (value / quantity).quantize(Decimal("0.000001"))
            if quantity else Decimal("0")
        )
        self.stock_movement = StockMovement.objects.create(
            item=self.item, warehouse=issue.warehouse,
            movement_type=movement_type, uom=self.item.uom,
            quantity=movement_quantity, unit_cost=_rate_of(value, quantity),
            value=value if movement_quantity > 0 else -value,
            lot=self.lot, bin=self.bin, occurred_at=occurred_at, booked_on=issue.issue_date,
            reference=issue.number, notes=label[:255],
        )
        super().save(update_fields=["unit_cost", "posted_value", "stock_movement", "updated_at"])
        return value

    def value_moved(self):
        """
        What this line moved, unsigned: the total it froze, or for a line
        posted before the total was kept, its rate times its quantity, which
        is what it booked then.
        """
        if self.posted_value is not None:
            return self.posted_value
        return (self.unit_cost or Decimal("0")) * abs(self.stock_movement.quantity)

    def _value_coming_back(self, issue, quantity):
        """
        What this return hands back, worked from totals: what its issue line
        took less what has come back against it already, shared by
        quantity, and all of what is left when the rest of it comes back.
        Asked after `_check_return`, which holds the issue line. Earlier
        lines of this same return count as come back once written.
        """
        line = self.returns_line
        back_quantity, back_value = Decimal("0"), Decimal("0")
        for row in line.returned_by.filter(
            Q(issue__posted=True, issue__voided_at__isnull=True)
            | Q(issue=issue, stock_movement__isnull=False)
        ).exclude(pk=self.pk).select_related("stock_movement"):
            back_quantity += row.stock_movement.quantity
            back_value += row.value_moved()
        left = -line.stock_movement.quantity - back_quantity
        value_left = line.value_moved() - back_value
        if quantity == left:
            return value_left
        return to_paisa(value_left * quantity / left)

    @takes_back
    def reverse(self, issue, occurred_at, label, booked_on):
        """
        Put the movement back. What went out to the run comes back in at
        what it went out at. What came back to the store goes out again at
        what removing it takes off the shelf now, which is returned.
        """
        movement = self.stock_movement
        if movement is None:
            return None
        if movement.quantity > 0:
            return _take_back_off(
                self.item, issue.warehouse, movement, occurred_at, booked_on, issue.number, label
            )
        # Back on carrying exactly what went out, as the entry's reversal
        # does: at the six-place rate multiplied back up, 30,000 kg came
        # back 0.01 above what left, and the shelf parted from the ledger.
        StockMovement.objects.create(
            item=self.item, warehouse=issue.warehouse,
            movement_type=MovementType.RECEIPT,
            uom=self.item.uom, quantity=-movement.quantity,
            unit_cost=_rate_of(-movement.value, -movement.quantity), value=-movement.value,
            lot=self.lot, bin=self.bin,
            occurred_at=occurred_at, booked_on=booked_on, reference=issue.number, notes=label[:255],
        )
        return None

    def locked_before_it(self):
        """The issues it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        from apps.core.models import documents_it_answers_to

        return documents_it_answers_to(self, "issue")

    @transaction.atomic
    def save(self, *args, **kwargs):
        # The document refuses to be edited once posted and its lines
        # have to refuse with it. Guarding only the header is the shape
        # this project keeps copying: the quantity moves, the ledger
        # does not, and the two disagree for ever. `post()` writes
        # through `super().save()` and so is not caught by this.
        # Shared rule B (O124): the issue it leaves and the one it joins, both held.
        from apps.core.models import answer_to_its_document

        answer_to_its_document(self, "issue", lambda issue: (
            f"Cannot modify a line on {issue}, which is posted. Void it and raise another."))
        self.item.check_uom(self.uom)
        # A held batch is refused as the line is written, by the same release gate the post asks (O430): the
        # answer is known now, and asked only at Post the line stood on the draft without a word.
        if self.issue.direction == IssueDirection.ISSUE:
            self._check_may_be_drawn(self.issue)
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        answer_to_its_document(self, "issue", lambda issue: (
            f"Cannot delete a line on {issue}, which is posted. Void it and raise another."))
        return super().delete(*args, **kwargs)


class ProductionEntry(VoidedNotDeleted, AuditModel):
    """
    Output booked off a run: good sacks, by-products, and failures.

    Booked at the planned cost frozen on the order, not at what the run
    has cost so far. A run is not finished when the first pallet comes
    off it, and pricing that pallet at the material issued to date would
    make the first sack of a run cost several times the last.

    Scrap is separate from by-product on purpose. A by-product is worth
    something and goes on a shelf; scrap is a thousand mis-stitched
    sacks that go in a skip. Both consume the run, and only one of them
    leaves anything behind.
    """

    number = models.CharField(max_length=32, blank=True)
    work_order = models.ForeignKey(
        WorkOrder, on_delete=models.PROTECT, related_name="entries"
    )
    entry_date = models.DateField()
    warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, related_name="production_entries"
    )
    quantity_produced = models.DecimalField(max_digits=18, decimal_places=4)
    quantity_scrapped = models.DecimalField(
        max_digits=18, decimal_places=4, default=Decimal("0"),
        help_text="Output that failed. It consumed the run and left nothing, so "
                  "it is written off rather than valued.",
    )
    uom = models.ForeignKey(
        "core.UnitOfMeasure", on_delete=models.PROTECT, related_name="+"
    )
    lot = models.ForeignKey(
        "inventory.Lot", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
        help_text="The batch this output is. Required when the item is tracked.",
    )
    bin = models.ForeignKey(
        "inventory.StorageBin", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
    )
    work_centre = models.ForeignKey(
        WorkCentre, null=True, blank=True, on_delete=models.PROTECT,
        related_name="production_entries",
        help_text="Which bank this came off, when a run spans more than one.",
    )
    machine = models.ForeignKey(
        "manufacturing.Machine", null=True, blank=True,
        on_delete=models.PROTECT, related_name="production_entries",
        help_text="Which machine in that bank made it. Blank where the shed "
                  "does not book output per machine — the effect is that the "
                  "bank has a quality figure and its machines do not, which "
                  "is the truth rather than a gap to be filled in with an "
                  "average.",
    )
    shift = models.ForeignKey(
        "manufacturing.Shift", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Which crew's slot made it, for the report against target (O736). A station's "
                  "booking says it of itself; blank where nobody said.")
    operator = models.ForeignKey(
        "hr.Employee", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Who ran the machine. For attribution, not for pay: the weaver paid by the "
                  "metre is paid off the rolls.")
    memo = models.CharField(max_length=255, blank=True)
    posted = models.BooleanField(default=False)
    posted_at = models.DateTimeField(null=True, blank=True, editable=False)
    posted_value = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True, editable=False,
        help_text="What this took out of work in progress, frozen when it "
                  "posted — output, by-products and scrap together.",
    )
    unit_cost = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True, editable=False,
        help_text="The order's planned cost, copied here when this posted. A "
                  "reader of this entry should not have to go and ask the order "
                  "what it was at the time.",
    )
    stock_movement = models.ForeignKey(
        StockMovement, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
    )
    journal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
    )
    voided_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
    )
    void_variance_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
        help_text="On the void: what taking the output and by-products back "
                  "off the shelf removed, against what they went on at, booked "
                  "to material variance. The shelf may have moved in between.",
    )
    voided_at = models.DateTimeField(null=True, blank=True, editable=False)
    backflush_issue = models.ForeignKey(
        "MaterialIssue", null=True, blank=True, on_delete=models.PROTECT,
        related_name="backflushed_by", editable=False,
        help_text="The issue this entry drew for itself, on a run that "
                  "backflushes. Recorded rather than recomputed, because "
                  "voiding this entry has to put back exactly what it took "
                  "and the requirement will have moved by then.",
    )

    class Meta:
        ordering = ["-entry_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["number"], condition=~Q(number=""),
                name="production_entry_number_unique",
            ),
            models.CheckConstraint(
                check=Q(quantity_produced__gte=0) & Q(quantity_scrapped__gte=0),
                name="production_quantities_not_negative",
            ),
        ]

    def __str__(self):
        return self.number or f"Draft production entry {self.pk}"

    def is_voided(self):
        return self.voided_at is not None

    # At the factor that stood on the entry's own day, as the run's count
    # reads it (WorkOrder._booked, O41), so the shelf and the count agree
    # whenever either is asked.
    def stock_quantity(self):
        return self.work_order.item.to_stock_quantity(
            self.quantity_produced, self.uom, on_date=self.entry_date
        )

    def scrapped_stock_quantity(self):
        return self.work_order.item.to_stock_quantity(
            self.quantity_scrapped, self.uom, on_date=self.entry_date
        )

    def consumed_output(self):
        """
        Output this entry ate material for: the good and the spoiled
        alike.

        A run that made six hundred good and spoiled fifty ate polymer
        for six hundred and fifty. Backflushing the good output alone
        under-issues by the difference and then reports it at close as
        a favourable material variance — the blend reading light when
        in fact the issue was never made.
        """
        return self.quantity_produced + self.quantity_scrapped

    def _wear_tools(self):
        """
        Put this booking's output against every tool the run names.

        Recorded as rows against the booking rather than counted down
        on the tool, so that voiding the booking takes the wear back
        with it and nothing has to remember to.
        """
        for tool in self.work_order.tools.select_related("life_uom"):
            quantity = tool.quantity_for(self.consumed_output(), self.uom)
            if quantity is None or quantity <= 0:
                continue
            ToolUsage.objects.create(tool=tool, entry=self, quantity=quantity)

    def _backflush(self, label):
        """
        Draw what this output consumed, as its own issue.

        Its own document rather than movements written here, so that
        everything downstream — the work-in-progress balance, the
        material variance, `quantity_issued`, the void path — reads a
        backflushed run and a hand-issued one through exactly the same
        rows. A second way of getting material out of a store is a
        second set of bugs.
        """
        quantity = self.work_order.item.to_stock_quantity(
            self.consumed_output(), self.uom
        )
        rows = self.work_order.backflush_for(quantity)
        if not rows:
            return None
        from .tape_loads import on_the_creels

        lines, taken = [], {}
        for component, wanted in rows:
            item = component.item
            if item.tracking != TrackingMode.LOT:
                lines.append((item, wanted, component.uom, None))
                continue
            # A batch-kept component is drawn from the batches loaded on
            # the run's creels, as a load on a run that does not backflush
            # is issued: drawn as no batch, the output could not be booked
            # at all, and a recall of the doff would not find the roll.
            needed = item.to_stock_quantity(wanted, component.uom)
            # Off this output's own shelf, the one it draws from (O492).
            for lot, kg in on_the_creels(self.work_order, item, self.warehouse):
                take = min(kg - taken.get(lot, Decimal("0")), needed).quantize(STOCK_PLACES)
                if take <= 0:
                    continue
                lines.append((item, take, item.uom, lot))
                taken[lot] = taken.get(lot, Decimal("0")) + take
                needed -= take
                if needed <= 0:
                    break
            if needed > 0:
                raise ValidationError(
                    f"{item} is kept by batch, and {self.work_order}'s creels hold "
                    f"{_shown(item.to_stock_quantity(wanted, component.uom) - needed)} "
                    f"{item.uom} of it not yet drawn; this output takes "
                    f"{_shown(item.to_stock_quantity(wanted, component.uom))}. Load what "
                    "it was made from first."
                )
        issue = MaterialIssue.objects.create(
            work_order=self.work_order, direction=IssueDirection.ISSUE,
            issue_date=self.entry_date, warehouse=self.warehouse,
            memo=f"Backflushed by {self.number}"[:255],
        )
        for index, (item, quantity, uom, lot) in enumerate(lines, start=1):
            MaterialIssueLine.objects.create(
                issue=issue, item=item, quantity=quantity, uom=uom, lot=lot,
                line_number=index,
            )
        issue.post(memo=label)
        return issue

    @serialised("posted")
    def post(self, memo=""):
        # Whether the order is still open is decided on below; closing it
        # at the same moment must wait, or this lands in WIP after the close.
        lock_rows(self.work_order)
        if self.posted:
            raise ValidationError(f"{self} is already posted.")
        order = self.work_order
        if not order.is_open():
            raise ValidationError(
                f"{order} is {order.get_status_display().lower()}; output can "
                "only be booked against a released order."
            )
        if order.bom.is_rework:
            # Asked again here, not only at release (O275 review): the bill is
            # live, and a line moved off it after release left the run booking
            # good output with nothing of the failed batch drawn.
            order.bom.check_rework()
        if order.planned_unit_cost is None:
            raise ValidationError(
                f"{order} has no planned cost, so there is nothing to value this "
                "output at. Release it first."
            )
        if self.warehouse.holds_others_goods():
            raise ValidationError(
                f"{self.warehouse} holds {self.warehouse.owner()}'s stock. Output is "
                "valued into the company's own."
            )
        byproducts = list(self.byproducts.select_related("item", "uom"))
        # An entry that made nothing, scrapped nothing and gave nothing
        # back is a document saying nothing happened. Waste alone is
        # something: the shift's sweepings off a loom, weighed and taken
        # into stock against the run that made them.
        if not (self.quantity_produced > 0 or self.quantity_scrapped > 0 or byproducts):
            raise ValidationError(f"{self} books nothing: no output, no scrap, no waste.")
        lock_positions(
            [(order.item, self.warehouse)]
            + [(row.item, self.warehouse) for row in byproducts]
        )
        order.check_output(
            self.stock_quantity() + self.scrapped_stock_quantity()
        )
        from .scrap import check_entry

        check_entry(self)

        self.entry_date = to_date(self.entry_date)
        occurred_at = timezone.now()
        if not self.number:
            self.number = DocumentSequence.next_for(
                "manufacturing.production", self.entry_date,
                name="Production Entries", prefix="PR-",
            )
        label = memo or self.memo or f"Production {self.number} on {order.number}"
        self.unit_cost = order.planned_unit_cost

        rows = []
        taken = Decimal("0")
        # In the stocking unit: the planned cost is per stocking unit, and
        # half a tonne written as 0.5 at 91.71 went on the shelf at 45.86.
        made = self.stock_quantity().quantize(STOCK_PLACES)
        if made:
            # The paisa the entry books, and the shelf takes the same (O269):
            # two doffs at 95.83505100 a kilo put 10,733.525712 on the shelf
            # and 10,733.52 in the books.
            value = to_paisa(self.unit_cost * made)
            self.stock_movement = StockMovement.objects.create(
                item=order.item, warehouse=self.warehouse,
                movement_type=MovementType.RECEIPT, uom=order.item.uom,
                quantity=made, unit_cost=self.unit_cost, value=value,
                lot=self.lot, bin=self.bin, occurred_at=occurred_at, booked_on=self.entry_date,
                reference=self.number, notes=label[:255],
            )
            rows.append((inventory_account_for(order.item), value))
            taken += value

        for row in byproducts:
            value = row.post(self, occurred_at, label)
            rows.append((inventory_account_for(row.item), value))
            taken += value

        scrapped = self.scrapped_stock_quantity()
        if scrapped:
            value = to_paisa(self.unit_cost * scrapped)
            rows.append((
                ManufacturingSettings.account(
                    "scrap", "a run has booked output that failed"
                ),
                value,
            ))
            taken += value

        wip = order.wip("output is being booked off a run")
        self.journal_entry, released = _post_entry(
            self.entry_date, self.number, label, rows, balance_to=wip
        )
        self.posted = True
        self.posted_at = occurred_at
        # Work in progress was credited, so what came out of it is the
        # other sign of what the balancing row took.
        self.posted_value = -released
        # After the output, deliberately. The issue it raises posts
        # against this same run and reads the shelf, and a backflush
        # that fails for want of polymer must take the output booking
        # down with it rather than leaving a run that made something
        # out of nothing.
        if order.backflush:
            self.backflush_issue = self._backflush(label)
        self._wear_tools()
        super().save(update_fields=[
            "number", "entry_date", "posted", "posted_at", "posted_value",
            "unit_cost", "stock_movement", "journal_entry", "backflush_issue",
            "updated_at",
        ])
        return self.journal_entry

    @serialised("posted", "voided_at")
    @takes_back
    def void(self, on_date=None, memo=""):
        """
        Take the output back off the shelf and put the cost back into
        the run.

        Written in the same sitting as `post()`. The sacks may already
        have shipped, in which case this drives the shelf negative and
        the warehouse's own rule on that decides whether it is allowed —
        which is the right place for that argument, not here.
        """
        if not self.posted:
            raise ValidationError(f"{self} is not posted.")
        if self.is_voided():
            raise ValidationError(f"{self} is already voided.")
        _check_order_is_open_for(self.work_order, "void this entry")
        from .bales import check_not_baled

        on_date = correction_date(on_date, getattr(self.journal_entry, "date", None),
                                  f"{self} is not voided on", "it was posted")
        occurred_at = timezone.now()
        label = memo or f"Void of {self.number}"
        byproducts = list(self.byproducts.select_related("item", "uom"))
        lock_positions(
            [(self.work_order.item, self.warehouse)]
            + [(row.item, self.warehouse) for row in byproducts]
        )
        # After the shelf is held, as packing holds it before it reads what
        # is baled: asked before, a bale sealed meanwhile over these bags
        # was not seen, and the void took them out from under it.
        check_not_baled(self.lot, f"{self} is voided")
        # The ISI register's marking check, asked on its reverse path: marked bags are bags the lot must still hold.
        from apps.quality.bis import check_marked_within

        if self.stock_movement_id is not None:
            check_marked_within(self.lot, self.stock_movement.quantity, f"voiding {self}")
        taken_back = []
        if self.stock_movement_id is not None:
            item = self.work_order.item
            taken_back.append((
                item, self.stock_movement.value,
                _take_back_off(item, self.warehouse, self.stock_movement, occurred_at, on_date,
                               self.number, label),
            ))
        for row in byproducts:
            going = row.reverse(self, occurred_at, label, on_date)
            if going is not None:
                taken_back.append(
                    (row.item, row.stock_movement.value, going)
                )
        # The reverse of the backflush, written in the same sitting as
        # the backflush itself. Voiding output that drew its own
        # material and leaving the material drawn would put the run's
        # whole consumption into variance for output that no longer
        # exists.
        # The entries it reverses held in key order first (O257): the backflush's, posted after this
        # entry's own, is reversed first, a later row before an earlier one.
        backflushed = self.backflush_issue_id and not self.backflush_issue.is_voided()
        lock_rows(self.journal_entry if self.journal_entry_id else None,
                  self.backflush_issue.journal_entry if backflushed and self.backflush_issue.journal_entry_id else None,
                  refresh=False)
        if backflushed:
            self.backflush_issue.void_with(self, on_date=on_date, memo=label)
        if self.journal_entry_id:
            self.voided_entry = self.journal_entry.create_reversal(
                entry_date=on_date, memo=label
            )
        self.void_variance_entry = _post_void_variance(on_date, self.number, label, taken_back)
        self.voided_at = occurred_at
        super().save(update_fields=[
            "voided_entry", "void_variance_entry", "voided_at", "updated_at",
        ])
        return self.voided_entry

    def save(self, *args, **kwargs):
        previous = None
        if self.pk and not self._state.adding:
            previous = ProductionEntry.objects.filter(pk=self.pk).first()
            if previous is not None and previous.posted:
                raise ValidationError(
                    f"Cannot modify {self} once it is posted. Void it and raise "
                    "another."
                )
        # Who ran it, asked when it is said (O736): employed on the entry's day, read off the dates of
        # employment rather than today's status, so a draft saved again after its operator has left, for
        # a day the operator worked, still stands.
        day = to_date(self.entry_date)
        if self.operator_id is not None and (
                previous is None or previous.operator_id != self.operator_id or previous.entry_date != day):
            if not self.operator.is_employed_on(day):
                raise ValidationError(
                    f"{self.operator} was not employed here on {day}, so did not run the machine that day.")
        if self.machine_id is not None:
            # Against the bank the entry names where it names one, and
            # against the run's routing otherwise: an entry that says
            # loom seventeen made it, on a run that never went near
            # weaving, is a quality figure on the wrong machine.
            if self.work_centre_id is not None:
                self.machine.check_in(self.work_centre)
            elif self.work_order_id is not None:
                centres = set(
                    self.work_order.operations.values_list(
                        "work_centre_id", flat=True
                    )
                )
                if centres and self.machine.work_centre_id not in centres:
                    raise ValidationError(
                        f"{self.machine} is in "
                        f"{self.machine.work_centre.code} and "
                        f"{self.work_order} never goes near it."
                    )
        super().save(*args, **kwargs)


class ProductionByproduct(AuditModel):
    """
    Regrind, trim and loom waste actually collected off a run.

    Not the BOM's expectation — what the shift supervisor weighed. The
    gap between the two is half of where the polymer went.
    """

    entry = models.ForeignKey(
        ProductionEntry, on_delete=models.CASCADE, related_name="byproducts"
    )
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=18, decimal_places=4)
    uom = models.ForeignKey(
        "core.UnitOfMeasure", on_delete=models.PROTECT, related_name="+"
    )
    lot = models.ForeignKey(
        "inventory.Lot", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
    )
    bin = models.ForeignKey(
        "inventory.StorageBin", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
    )
    unit_value = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True, editable=False,
        help_text="What this was taken into stock at, frozen when it posted.",
    )
    stock_movement = models.ForeignKey(
        StockMovement, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
    )
    line_number = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["entry", "line_number", "id"]
        constraints = [
            models.CheckConstraint(
                check=Q(quantity__gt=0), name="production_byproduct_positive"
            ),
        ]

    def __str__(self):
        return f"{self.quantity} {self.uom} {self.item.sku}"

    def _valuation(self):
        """
        What a kilo of this is worth, from the BOM that named it.

        Read off the order's BOM rather than typed on the line, so two
        entries against one run cannot value the same regrind
        differently.
        """
        bom = self.entry.work_order.bom
        row = bom.byproducts.filter(item=self.item).first()
        if row is None:
            raise ValidationError(
                f"{self.item} is not a by-product of {bom}. A run can only give "
                "back what its bill of materials says it gives back — anything "
                "else is stock appearing from nowhere with a value nobody chose."
            )
        quantity = self.item.to_stock_quantity(self.quantity, self.uom).quantize(STOCK_PLACES)
        if quantity <= 0:
            return Decimal("0"), Decimal("0")
        if row.valuation == ByproductValuation.SHARE:
            # A share of what the run was planned to cost in materials,
            # frozen at release — not of what has been issued so far.
            # The running figure grows through the run, and the same
            # regrind would come back at one price on Tuesday and twice
            # that on Thursday.
            order = self.entry.work_order
            expected = row.quantity * order.bom.scale_for(
                order.started_quantity(), order.uom
            )
            expected = self.item.to_stock_quantity(expected, row.uom)
            share = (order.planned_material_cost or Decimal("0")) * (
                row.cost_share_percent or Decimal("0")
            ) / Decimal("100")
            rate = share / expected if expected else Decimal("0")
            value = rate * quantity
        else:
            # The quantity weighed is in this line's unit; the bill's row
            # may be written in another. 20 kg weighed as 0.02 t, read as
            # 0.02 kg, came in at 1.20 where 1,200 was due.
            value = byproduct_value(row, quantity, None, uom=self.item.uom)
        return value, quantity

    def post(self, entry, occurred_at, label):
        value, quantity = self._valuation()
        # The rate the bill of materials says; its money to the paisa,
        # booked and shelved alike (O269).
        self.unit_value = (
            (value / quantity).quantize(Decimal("0.000001"))
            if quantity else Decimal("0")
        )
        value = to_paisa(value)
        self.stock_movement = StockMovement.objects.create(
            item=self.item, warehouse=entry.warehouse,
            movement_type=MovementType.RECEIPT, uom=self.item.uom,
            quantity=quantity, unit_cost=_rate_of(value, quantity), value=value,
            lot=self.lot, bin=self.bin, occurred_at=occurred_at, booked_on=entry.entry_date,
            reference=entry.number, notes=label[:255],
        )
        super().save(update_fields=["unit_value", "stock_movement", "updated_at"])
        return value

    @takes_back
    def reverse(self, entry, occurred_at, label, booked_on):
        """Off the shelf again at what removing it takes off now; returns that."""
        if self.stock_movement_id is None:
            return None
        return _take_back_off(
            self.item, entry.warehouse, self.stock_movement, occurred_at, booked_on, entry.number, label
        )

    def locked_before_it(self):
        """The entries it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        from apps.core.models import documents_it_answers_to

        return documents_it_answers_to(self, "entry")

    @transaction.atomic
    def save(self, *args, **kwargs):
        # Shared rule B (O124): the entry it leaves and the one it joins, both held.
        from apps.core.models import answer_to_its_document

        answer_to_its_document(self, "entry", lambda entry: (
            f"Cannot modify a by-product on {entry}, which is posted. Void it and raise another."))
        self.item.check_uom(self.uom)
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        answer_to_its_document(self, "entry", lambda entry: (
            f"Cannot delete a by-product on {entry}, which is posted. Void it and raise another."))
        return super().delete(*args, **kwargs)


class TimeBooking(VoidedNotDeleted, AuditModel):
    """
    A machine ran for a while against a run, and what that cost.

    Charged at the work centre's own rate and credited to conversion
    absorbed, which is a contra account against the power, wages and
    depreciation posted elsewhere. Its balance is the plant's
    over- or under-absorption — whether the machines ran as many hours
    as the standard costed them at.

    A booking with a quantity on it is also the run's progress through
    its routing: how many sacks have been cut against how many have been
    stitched. Optional, because a shift that books four hours on a loom
    and cannot say how many metres came off it has still told the truth
    about the four hours.
    """

    number = models.CharField(max_length=32, blank=True)
    work_order = models.ForeignKey(
        WorkOrder, on_delete=models.PROTECT, related_name="time_bookings"
    )
    operation = models.ForeignKey(
        WorkOrderOperation, on_delete=models.PROTECT, related_name="bookings",
        help_text="Which of the run's operations ran. Its work centre is what "
                  "sets the rate, so a booking cannot be made against a "
                  "machine this run never went near.",
    )
    booking_date = models.DateField(
        help_text="The day the shift is NAMED for, not the day the clock said. "
                  "A night shift running to six in the morning books all its "
                  "hours to the day before, or half a crew's work lands on the "
                  "wrong day and two shifts both look wrong. Derived from "
                  "`started_at` when that is given."
    )
    started_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Wall clock when the machine started. Given, it decides both "
                  "which shift this was and which day that shift belongs to, so "
                  "nobody has to work out the night shift's date by hand.",
    )
    shift = models.ForeignKey(
        "Shift", null=True, blank=True, on_delete=models.PROTECT,
        related_name="time_bookings",
        help_text="Which crew's slot. A plant that does not run shifts leaves "
                  "it empty and loses nothing but the by-shift reports.",
    )
    machine = models.ForeignKey(
        "manufacturing.Machine", null=True, blank=True,
        on_delete=models.PROTECT, related_name="time_bookings",
        help_text="Which machine in the bank actually ran it. Taken from the "
                  "operation's assignment when the booking does not say, and "
                  "recorded on the booking rather than read back through the "
                  "operation because a run moved to another loom mid-way is a "
                  "run whose first shift still happened on the first loom.",
    )
    operators = models.ManyToManyField(
        "hr.Employee", blank=True, related_name="time_bookings",
        help_text="Who was on the machine. For attribution, not for costing: "
                  "the labour in the cost comes from the work centre's rate, "
                  "and adding these people's wages on top would charge the run "
                  "twice for the same crew.",
    )
    minutes = models.DecimalField(
        max_digits=12, decimal_places=2,
        help_text="Time on the machine, setup included. Always positive: a "
                  "booking made in error is voided, not negated.",
    )
    quantity_completed = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True,
        help_text="What came off this operation in that time, in the run's "
                  "own unit. Blank where the shift did not count it.",
    )
    memo = models.CharField(max_length=255, blank=True)
    hourly_rate = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True, editable=False,
        help_text="What the machine cost an hour when this posted, frozen "
                  "here. A work centre re-rated in April must not re-price a "
                  "shift that ran in March.",
    )
    ideal_minutes = models.DecimalField(
        max_digits=14, decimal_places=4, null=True, blank=True, editable=False,
        help_text="What the quantity counted would have taken at the rated speed of "
                  "the machine it ran on, when this posted (O523): what overall "
                  "equipment effectiveness measures this booking's performance "
                  "against. Blank where nothing was counted or no rate is known.",
    )
    posted = models.BooleanField(default=False)
    posted_at = models.DateTimeField(null=True, blank=True, editable=False)
    posted_value = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True, editable=False,
        help_text="What this put into work in progress, frozen when it posted.",
    )
    journal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
    )
    voided_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
    )
    voided_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-booking_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["number"], condition=~Q(number=""),
                name="time_booking_number_unique",
            ),
            models.CheckConstraint(
                check=Q(minutes__gt=0), name="time_booking_minutes_positive"
            ),
            models.CheckConstraint(
                check=Q(quantity_completed__isnull=True)
                | Q(quantity_completed__gte=0),
                name="time_booking_quantity_not_negative",
            ),
        ]

    def __str__(self):
        return self.number or f"Draft time booking {self.pk}"

    def is_voided(self):
        return self.voided_at is not None

    def hours(self):
        return self.minutes / Decimal("60")

    def resolve_shift(self):
        """
        Work out which shift this was, and which day it belongs to.

        The docstring on `booking_date` says a night shift books to the
        day before; this is the code that makes it true rather than a
        comment that hopes so.
        """
        if self.started_at is None:
            return
        if self.shift_id is None:
            self.shift = Shift.covering(self.started_at)
            if self.shift is None:
                raise ValidationError(
                    f"No active shift covers {timezone.localtime(self.started_at)}. "
                    "Either the shifts do not cover the whole day or this "
                    "booking's clock time is wrong."
                )
        elif not self.shift.covers(self.started_at):
            raise ValidationError(
                f"{self.shift} does not run at "
                f"{timezone.localtime(self.started_at).time()}."
            )
        self.booking_date = self.shift.shift_date_for(self.started_at)

    def check_crew(self):
        """
        Everybody named was employed here on the day.

        A shift booked against somebody who left in March is a typed
        employee number, and the yield-by-crew report it feeds is worse
        than no report: it is a report somebody will act on.
        """
        on_date = to_date(self.booking_date)
        for operator in self.operators.all():
            # `is_employed_on` is HR's own answer to this and already
            # knows about hire dates, terminations and the order of the
            # two. A second copy here would be one to keep in step.
            if not operator.is_employed_on(on_date):
                raise ValidationError(
                    f"{operator} was not employed here on {on_date}, and a "
                    "shift booked against somebody who was not there is a "
                    "typed employee number."
                )

    @serialised("posted")
    def post(self, memo=""):
        # Whether the order is still open is decided on below; closing it
        # at the same moment must wait, or this lands in WIP after the close.
        lock_rows(self.work_order)
        if self.posted:
            raise ValidationError(f"{self} is already posted.")
        if self.operation.work_order_id != self.work_order_id:
            raise ValidationError(
                f"{self.operation} belongs to {self.operation.work_order}, not "
                f"to {self.work_order}."
            )
        if not self.work_order.is_open():
            raise ValidationError(
                f"{self.work_order} is "
                f"{self.work_order.get_status_display().lower()}; time can only "
                "be booked against a released order."
            )
        self.operation.check_booking(self.minutes, self.quantity_completed)
        self.resolve_shift()
        self.check_crew()
        self.booking_date = to_date(self.booking_date)
        if not self.number:
            self.number = DocumentSequence.next_for(
                "manufacturing.time_booking", self.booking_date,
                name="Time Bookings", prefix="TB-",
            )
        label = memo or self.memo or (
            f"{self.operation.name} on {self.operation.work_centre.code}, "
            f"{self.number}"
        )
        self.hourly_rate = self.operation.work_centre.conversion_rate_per_hour()
        from .oee import ideal_minutes_when_posted

        self.ideal_minutes = ideal_minutes_when_posted(self)
        value = self.hours() * self.hourly_rate
        if value:
            self.journal_entry, charged = _post_entry(
                self.booking_date, self.number, label,
                [(
                    ManufacturingSettings.account(
                        "conversion_absorbed", "machine time is being charged to a run"
                    ),
                    -value,
                )],
                balance_to=self.work_order.wip("machine time is being charged to a run"),
            )
            self.posted_value = charged
        else:
            # A plant that has chosen not to absorb conversion books the
            # hours and posts nothing. The hours are still worth having:
            # they are what the time variance is measured from.
            self.posted_value = Decimal("0")
        self.posted = True
        self.posted_at = timezone.now()
        super().save(update_fields=[
            "number", "booking_date", "shift", "hourly_rate", "ideal_minutes", "posted",
            "posted_at", "posted_value", "journal_entry", "updated_at",
        ])
        return self.journal_entry

    @serialised("posted", "voided_at")
    @takes_back
    def void(self, on_date=None, memo=""):
        """Take the hours and their cost back off the run."""
        if not self.posted:
            raise ValidationError(f"{self} is not posted.")
        if self.is_voided():
            raise ValidationError(f"{self} is already voided.")
        _check_order_is_open_for(self.work_order, "void this booking")
        # The mirror of the check its post made against the step before.
        following = self.operation.feeds() if self.quantity_completed is not None else None
        if following is not None:
            order = self.work_order
            check_drawn_on(
                self.operation, following,
                order.item.to_stock_quantity(following.quantity_completed(), order.uom),
                order.item.to_stock_quantity(
                    self.operation.quantity_completed() - self.quantity_completed, order.uom
                ),
            )
        on_date = correction_date(on_date, getattr(self.journal_entry, "date", None),
                                  f"{self} is not voided on", "it was posted")
        if self.journal_entry_id:
            self.voided_entry = self.journal_entry.create_reversal(
                entry_date=on_date, memo=memo or f"Void of {self.number}"
            )
        self.voided_at = timezone.now()
        super().save(update_fields=["voided_entry", "voided_at", "updated_at"])
        return self.voided_entry

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            previous = TimeBooking.objects.filter(pk=self.pk).first()
            if previous is not None and previous.posted:
                raise ValidationError(
                    f"Cannot modify {self} once it is posted. Void it and book "
                    "again."
                )
        if (self.operation_id is not None and self.work_order_id is not None
                and self.operation.work_order_id != self.work_order_id):
            raise ValidationError(
                f"{self.operation} belongs to {self.operation.work_order}, not "
                f"to {self.work_order}."
            )
        if self.operation_id is not None and self.operation.is_outside:
            # Refused where it is first knowable, which is here and not
            # at posting: a draft booking of our hours against a step a
            # vendor is doing is already wrong, and would sit on a
            # shift's list looking like work somebody still had to post.
            raise ValidationError(
                f"{self.operation} is done by a vendor. Their time is what "
                "their bill charges for; booking our machine hours against it "
                "would charge the run twice."
            )
        self.resolve_machine()
        super().save(*args, **kwargs)

    def resolve_machine(self):
        """
        Which machine this was, taken from the operation where the
        booking did not say.

        Frozen onto the booking rather than followed through to the
        operation every time it is read. Reassigning a half-finished
        run to a second loom is ordinary, and a booking that reads
        back through the operation would then claim the first shift
        ran on a machine it never touched — which is the shape of
        defect this project has already paid for four times.
        """
        if self.machine_id is None:
            operation = self.operation if self.operation_id else None
            if operation is not None and operation.machine_id is not None:
                self.machine_id = operation.machine_id
                return
        if self.machine_id is not None and self.operation_id is not None:
            self.machine.check_in(self.operation.work_centre)
