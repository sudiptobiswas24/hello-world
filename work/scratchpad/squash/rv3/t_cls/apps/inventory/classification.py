"""
ABC and XYZ classification, and the cycle count it drives.

ABC ranks items by what the plant consumed of them, at cost, over a period: the few that carry most of the money
(A) are counted often, the many that carry little (C) seldom. XYZ says how steady that consumption was, month by
month: X steady, Y uneven, Z lumpy. A lumpy item's book figure drifts further between counts, so Z shortens its
interval.

A classification is a decision taken on a day from the consumption before it, so it is a run, kept with every
input it read (the period, the shares, the limits, each item's value and variation): read later, it says what
was decided and why, however the movements were corrected since (mistake 4). The run in force is the latest
applied one; withdrawing it (its reverse) puts the one before back in force.

Consumption is what left stock as an issue (production, a department's issue, a delivery), net of what came
back as one, at the cost it left at: StockMovement rows of type issue, booked in the period, less the receipts
that give one of those issues back (came_back()). A return is a correction of its issue, so it nets against that
issue alone: in the issue's month, and only when the issue is the period's. A return of an issue booked before
the period takes nothing off the period's use (inv4 review: 10 bearings out in August and back in September read
-6 used in a September-November run), and a month never uses less than nothing. Transfers move stock between our
own shelves and adjustments are losses, not use: neither counts.

What gives an issue back is booked as a receipt, which reads like any purchase on the ledger: only the document
that wrote it knows, and says so with StockMovement.gives_back. A return to stores does (O761, the 24 December
drive: a heater band returned in full still counted as used). A material return to production, a customer's
return and the components purchasing puts back when a subcontract receipt is returned do not yet; they are open
until their modules mark their movements so.

Goods sent back to the vendor they came from are an issue that is not use. Purchasing writes it naming nothing
it gives back, but it marks it, as it finds its own movements (SENT_BACK_TO_THE_VENDOR, review2 of O761: 4 sent
back of 10 bought read as 4 used).

The cycle count: an item is due in a warehouse when the books hold it there and no posted count there counted
it within its class's interval. start_cycle_count() raises a draft count sheet for what is due, which posts only
once every item it was raised for is counted (StockCount.cycle_items, the O732 rule for a whole warehouse).
Deleting the draft is its reverse: the items are due again, because due is worked out, never stored.
"""

from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Max, Q, Sum
from django.utils import timezone

from apps.core.models import AuditModel, DocumentSequence, numbered_in_one_transaction, serialised, takes_back, \
    to_date

from .models import Item, MovementType, StockMovement

CV_PLACES = Decimal("0.0001")
MONEY = Decimal("0.01")

# Purchasing's return to the vendor, as it notes the issue it posts: GoodsReceipt.post ("Return for <order>
# (<return>)") and GoodsReceipt._move_consignment for a consignment store ("Consignment returned for <order>").
# Nothing else writes an issue noted so. Read here because inventory may not import purchasing and the movement
# names nothing it gives back; purchasing finds its own movements by their notes the same way ("Consumed by
# subcontractor"). Its own test drives the real return (tests_classification.PurchasingsReturnToTheVendorIsNotUsed),
# so a change of wording there fails here.
SENT_BACK_TO_THE_VENDOR = Q(notes__startswith="Return for ") | Q(notes__startswith="Consignment returned for ")


def month_starts(start, end):
    """The first day of each calendar month the period touches, in order."""
    months, day = [], start.replace(day=1)
    while day <= end:
        months.append(day)
        day = (day.replace(day=28) + timedelta(days=4)).replace(day=1)
    return months


def coefficient_of_variation(values):
    """Population standard deviation over the mean, of monthly quantities; None when nothing was used."""
    n = len(values)
    mean = sum(values, Decimal("0")) / n
    if mean == 0:
        return None
    variance = sum(((value - mean) ** 2 for value in values), Decimal("0")) / n
    return (variance.sqrt() / mean).quantize(CV_PLACES)


def came_back(period_from, period_to):
    """
    The receipts booked in the period that give back an issue booked in it (StockMovement.gives_back: a return to
    stores, or any other module's return of what it issued that names it), each at the money it booked, grouped
    by item and by the month of the issue they give back.
    """
    return (StockMovement.objects
            .filter(quantity__gt=0, gives_back__movement_type=MovementType.ISSUE,
                    booked_on__gte=period_from, booked_on__lte=period_to,
                    gives_back__booked_on__gte=period_from, gives_back__booked_on__lte=period_to)
            .values("item", year=models.F("gives_back__booked_on__year"),
                    month=models.F("gives_back__booked_on__month"))
            .annotate(quantity=Sum("quantity"), value=Sum("value")))


def consumption(period_from, period_to):
    """
    {item id: (quantity, value, [quantity per month])}: issues booked in the period, at cost, net of what came back
    against them in the period, each return in its issue's month (an issue's quantity is negative and a return's
    positive: one sum nets them). An issue that itself gives something back is not use (O761): one that names it
    (gives_back), and goods sent back to the vendor they came from (SENT_BACK_TO_THE_VENDOR).
    """
    months = month_starts(period_from, period_to)
    issued = (StockMovement.objects.filter(movement_type=MovementType.ISSUE, gives_back__isnull=True,
                                           booked_on__gte=period_from, booked_on__lte=period_to)
              .exclude(SENT_BACK_TO_THE_VENDOR)
              .values("item", year=models.F("booked_on__year"), month=models.F("booked_on__month"))
              .annotate(quantity=Sum("quantity"), value=Sum("value")))
    used = {}
    for row in [*issued, *came_back(period_from, period_to)]:
        entry = used.setdefault(row["item"], {"quantity": Decimal("0"), "value": Decimal("0"),
                                              "months": {month: Decimal("0") for month in months}})
        month = next(start for start in months if (start.year, start.month) == (row["year"], row["month"]))
        entry["quantity"] -= row["quantity"]
        entry["value"] -= row["value"]
        entry["months"][month] -= row["quantity"]
    return {item: (entry["quantity"], entry["value"], list(entry["months"].values())) for item, entry in used.items()}


class ClassificationRun(AuditModel):
    number = models.CharField(max_length=32, blank=True, editable=False)
    run_on = models.DateField(editable=False)
    period_from = models.DateField()
    period_to = models.DateField()
    a_share = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("80"),
                                  help_text="Per cent of consumption value the A items carry between them.")
    b_share = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("95"),
                                  help_text="Per cent carried by A and B together; the rest is C.")
    x_limit = models.DecimalField(max_digits=6, decimal_places=4, default=Decimal("0.5"),
                                  help_text="Monthly variation (standard deviation over mean) at or below which "
                                            "an item is X.")
    y_limit = models.DecimalField(max_digits=6, decimal_places=4, default=Decimal("1.0"),
                                  help_text="At or below which it is Y; above, Z.")
    days_a = models.PositiveIntegerField(default=30, help_text="An A item is counted at least this often, in days.")
    days_b = models.PositiveIntegerField(default=90)
    days_c = models.PositiveIntegerField(default=180)
    z_halves = models.BooleanField(default=True, help_text="A Z item is counted twice as often as its class says.")
    total_value = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"), editable=False)
    applied_at = models.DateTimeField(null=True, blank=True, editable=False)
    applied_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="+", editable=False)
    withdrawn_at = models.DateTimeField(null=True, blank=True, editable=False)
    withdrawn_reason = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ["-run_on", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["number"], condition=~Q(number=""),
                                    name="classification_run_number_unique"),
            models.CheckConstraint(check=Q(a_share__gt=0, b_share__gte=models.F("a_share"), b_share__lte=100),
                                   name="classification_shares_in_order"),
            models.CheckConstraint(check=Q(x_limit__gte=0, y_limit__gte=models.F("x_limit")),
                                   name="classification_limits_in_order"),
            models.CheckConstraint(check=Q(days_a__gt=0, days_b__gt=0, days_c__gt=0),
                                   name="classification_intervals_positive"),
        ]

    def __str__(self):
        return self.number or f"Classification {self.pk}"

    @numbered_in_one_transaction
    def save(self, *args, **kwargs):
        if not self._state.adding:
            fields = set(kwargs.get("update_fields") or ())
            if not fields or fields - {"applied_at", "applied_by", "withdrawn_at", "withdrawn_reason", "total_value",
                                       "updated_at"}:
                raise ValidationError("A classification stands as it was worked out; run another.")
            return super().save(*args, **kwargs)
        self.run_on = timezone.localdate()
        period_from, period_to = to_date(self.period_from), to_date(self.period_to)
        if period_from > period_to:
            raise ValidationError({"period_to": "The period ends after it starts."})
        if period_to > self.run_on:
            raise ValidationError({"period_to": "Consumption still to come is not known."})
        if not (0 < self.a_share <= self.b_share <= 100):
            raise ValidationError({"b_share": "The A share is above nothing, and A and B together at least A, at "
                                              "most 100."})
        if not (0 <= self.x_limit <= self.y_limit):
            raise ValidationError({"y_limit": "The Y limit is at least the X limit."})
        self.number = DocumentSequence.next_for("inventory.classification_run", self.run_on,
                                                name="ABC/XYZ classifications", prefix="ABC-")
        super().save(*args, **kwargs)
        self._work_out(period_from, period_to)

    def _work_out(self, period_from, period_to):
        """Every stocked item, ranked by consumption value and placed in its classes; written once, as run."""
        used = consumption(period_from, period_to)
        months = len(month_starts(period_from, period_to))
        items = list(Item.objects.filter(track_inventory=True).order_by("sku"))
        total = sum((max(used.get(item.pk, (0, Decimal("0"), []))[1], Decimal("0")) for item in items),
                    Decimal("0"))
        ranked = sorted(items, key=lambda item: (-max(used.get(item.pk, (0, Decimal("0"), []))[1], Decimal("0")),
                                                 item.sku))
        before = Decimal("0")
        rows = []
        for rank, item in enumerate(ranked, start=1):
            quantity, value, monthly = used.get(item.pk, (Decimal("0"), Decimal("0"), [Decimal("0")] * months))
            value = max(value, Decimal("0"))
            share_before = (before / total * 100) if total else Decimal("100")
            abc = ("A" if value > 0 and share_before < self.a_share else
                   "B" if value > 0 and share_before < self.b_share else "C")
            cv = coefficient_of_variation(monthly) if quantity > 0 else None
            xyz = ("Z" if cv is None or cv > self.y_limit else "Y" if cv > self.x_limit else "X")
            before += value
            rows.append(ItemClassification(
                run=self, item=item, rank=rank, consumption_quantity=quantity.quantize(Decimal("0.0001")),
                consumption_value=value.quantize(MONEY), months_used=sum(1 for month in monthly if month > 0),
                share=(value / total * 100).quantize(CV_PLACES) if total else Decimal("0"),
                cumulative_share=(before / total * 100).quantize(CV_PLACES) if total else Decimal("0"),
                variation=cv, abc=abc, xyz=xyz))
        ItemClassification.objects.bulk_create(rows)
        self.total_value = total.quantize(MONEY)
        super().save(update_fields=["total_value", "updated_at"])

    def interval(self, abc, xyz):
        """Days between counts for an item of these classes."""
        days = {"A": self.days_a, "B": self.days_b, "C": self.days_c}[abc]
        if xyz == "Z" and self.z_halves:
            days = max(1, days // 2)
        return days

    @serialised("applied_at", "withdrawn_at")
    def apply(self, by=None):
        """Put in force: the cycle count asks this run from now on."""
        if self.withdrawn_at is not None:
            raise ValidationError(f"{self} was withdrawn; run another.")
        if self.applied_at is not None:
            raise ValidationError(f"{self} is applied already.")
        self.applied_at, self.applied_by = timezone.now(), by
        self.save(update_fields=["applied_at", "applied_by", "updated_at"])
        return self

    @serialised("applied_at", "withdrawn_at")
    @takes_back
    def withdraw(self, reason=""):
        """apply()'s reverse: out of force, and the run applied before it is in force again."""
        if self.applied_at is None or self.withdrawn_at is not None:
            raise ValidationError(f"{self} is not in force.")
        if not (reason or "").strip():
            raise ValidationError({"reason": "Say why it is withdrawn."})
        self.withdrawn_at, self.withdrawn_reason = timezone.now(), reason.strip()[:255]
        self.save(update_fields=["withdrawn_at", "withdrawn_reason", "updated_at"])
        return self

    def delete(self, *args, **kwargs):
        raise ValidationError("A classification stands as it was worked out; withdraw it instead.")

    @classmethod
    def in_force(cls):
        return (cls.objects.filter(applied_at__isnull=False, withdrawn_at__isnull=True)
                .order_by("-applied_at", "-pk").first())


class ItemClassification(AuditModel):
    run = models.ForeignKey(ClassificationRun, on_delete=models.PROTECT, related_name="rows", editable=False)
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="classifications", editable=False)
    rank = models.PositiveIntegerField(editable=False)
    consumption_quantity = models.DecimalField(max_digits=18, decimal_places=4, editable=False)
    consumption_value = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    share = models.DecimalField(max_digits=9, decimal_places=4, editable=False)
    cumulative_share = models.DecimalField(max_digits=9, decimal_places=4, editable=False)
    months_used = models.PositiveIntegerField(editable=False)
    variation = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True, editable=False,
                                    help_text="Monthly standard deviation over mean; blank when nothing was used.")
    abc = models.CharField(max_length=1, editable=False)
    xyz = models.CharField(max_length=1, editable=False)

    class Meta:
        ordering = ["run", "rank"]
        constraints = [models.UniqueConstraint(fields=["run", "item"], name="one_classification_per_run_item")]

    def __str__(self):
        return f"{self.item.sku} {self.abc}{self.xyz}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("A classification stands as it was worked out; run another.")
        return super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A classification stands as it was worked out; withdraw it instead.")


def due_for_count(warehouse, on=None):
    """
    What the books hold in `warehouse` that is due to be counted on `on` (today), under the run in force: never
    counted there, or last counted longer ago than its class's interval. An item the run did not classify (new
    since) is due at the C interval, Z. Most overdue first.
    """
    from .adjustments import StockCountLine

    on = to_date(on or timezone.localdate())
    run = ClassificationRun.in_force()
    if run is None:
        raise ValidationError("No classification is in force: run one and apply it.")
    held = (StockMovement.objects.filter(warehouse=warehouse).values("item").annotate(quantity=Sum("quantity"))
            .exclude(quantity=0))
    item_ids = sorted({row["item"] for row in held})
    classes = {row.item_id: row for row in run.rows.filter(item_id__in=item_ids)}
    counted = dict(StockCountLine.objects.filter(count__warehouse=warehouse, count__posted=True, item_id__in=item_ids)
                   .values("item").annotate(last=Max("count__count_date")).values_list("item", "last"))
    items = Item.objects.in_bulk(item_ids)
    rows = []
    for item_id in item_ids:
        row = classes.get(item_id)
        abc, xyz = (row.abc, row.xyz) if row else ("C", "Z")
        days = run.interval(abc, xyz)
        last = counted.get(item_id)
        next_due = (last + timedelta(days=days)) if last else None
        if next_due is not None and next_due > on:
            continue
        rows.append({"item": item_id, "item_label": f"{items[item_id].sku} · {items[item_id].name}", "abc": abc,
                     "xyz": xyz, "interval_days": days, "last_counted": last, "due_on": next_due,
                     "days_overdue": (on - next_due).days if next_due else None})
    rows.sort(key=lambda row: (row["due_on"] is not None, row["due_on"] or on, row["abc"], row["item_label"]))
    return rows


def start_cycle_count(warehouse, reason, count_date=None, classes=None, counted_by=""):
    """
    A draft count sheet for what is due in `warehouse` (only `classes`, e.g. "A", when given): it posts only once
    every item it was raised for is counted. Its reverse is deleting the draft.
    """
    from .adjustments import StockCount

    rows = [row for row in due_for_count(warehouse, count_date) if not classes or row["abc"] in classes]
    if not rows:
        raise ValidationError(f"Nothing in {warehouse} is due to be counted.")
    with transaction.atomic():
        count = StockCount.objects.create(
            count_date=to_date(count_date or timezone.localdate()), warehouse=warehouse, reason=reason,
            counted_by=counted_by, memo=f"Cycle count: {len(rows)} item{'s' if len(rows) != 1 else ''} due under "
                                        f"{ClassificationRun.in_force()}")
        count.cycle_items.set([row["item"] for row in rows])
    return count
