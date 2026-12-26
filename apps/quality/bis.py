"""
The BIS licence, its scheme of testing and the ISI marking register (L29).

The plant holds a BIS licence (CM/L-...) to put the ISI mark on sacks made to
an Indian Standard (IS 14968 for cement sacks, IS 16187 and the like). The
licence comes with a scheme of testing and inspection: which tests, how often
(every lot, every so many bags, every so many days), and which of them must
pass before a lot is marked. A BIS inspection reads the marking register (each
lot marked, how many bags, under which licence) against the test records.

- **BisLicence**: the number, the standard, the products it covers and the
  days it is valid. A product is marked by the bag, so it must be stocked in a
  count. Its window and products are edited (a licence is renewed by moving
  its last day), never so that a standing marking falls outside them.
- **BisTest**: one row of the scheme: a characteristic (the same ones the
  inspections measure), for every product of the licence or one, how often,
  and whether it must pass before marking. Edited and deleted freely: a
  marking keeps what it was checked against.
- **IsiMarking**: a lot marked, on a day, with so many bags. Refused when the
  licence does not cover the product or the day, when the lot has fewer bags
  than all its markings, and when a test the scheme asks before marking is
  missing or failed:
    - every lot: the latest standing verdict on this lot must pass;
    - every N bags: the latest verdict on the product must pass, and a lot made
      on or before this one passed within N bags of it (counted through this
      lot);
    - every N days: the latest verdict on the product must pass, and one passed
      within N days of the marking.
  What it was checked against (each test, the inspection, the lot, the day) is
  kept on the marking, and the inspections it rests on cannot be voided while
  it stands. The reverse is void(reason): never edited, never deleted.

A verdict is a posted, standing inspection's judgement of a line, as kept at
posting (Inspection.line_verdicts). Bags in a lot are its receipts: what
production put on the shelf, less what a voided output took back off.
"""

import datetime
import math
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Sum
from django.utils import timezone

from apps.core.models import AuditModel, UnitOfMeasureCategory, lock_rows, serialised
from apps.inventory.models import Item, Lot


class Frequency(models.TextChoices):
    LOT = "lot", "Every lot"
    BAGS = "bags", "Every so many bags"
    DAYS = "days", "Every so many days"


class BisLicence(AuditModel):
    number = models.CharField(max_length=32, unique=True, help_text="The licence number, CM/L-...")
    standard = models.CharField(max_length=64, help_text="The Indian Standard it marks to, e.g. IS 14968:2015.")
    product = models.CharField(max_length=255, blank=True, help_text="What the licence says it covers, in its words.")
    valid_from = models.DateField()
    valid_to = models.DateField(help_text="The last day it is valid. A renewal moves this day on.")
    items = models.ManyToManyField(
        Item, blank=True, related_name="bis_licences",
        help_text="The plant's products marked under it. Each is stocked in a count: the mark goes on bags.")
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["number"]
        constraints = [
            models.CheckConstraint(check=models.Q(valid_to__gte=models.F("valid_from")),
                                   name="bis_licence_window_runs_forwards"),
        ]

    def __str__(self):
        return f"{self.number} ({self.standard})"

    def covers(self, day):
        return self.valid_from <= day <= self.valid_to

    @staticmethod
    def check_item(item):
        if item.uom.category != UnitOfMeasureCategory.COUNT:
            raise ValidationError(
                f"{item.sku} is stocked in {item.uom.code}. The ISI mark goes on bags, so a licensed product is "
                "stocked in a count (nos, pcs).")

    def check_keeps_its_markings(self, items=None, valid_from=None, valid_to=None):
        """
        The edit path: a new window or set of products may not leave a standing marking outside it. A renewal
        moves the last day on; narrowing it under a marking would rewrite what the register says was allowed.
        """
        if self.pk is None:
            return
        valid_from = valid_from or self.valid_from
        valid_to = valid_to or self.valid_to
        standing = self.markings.filter(voided_at__isnull=True).select_related("lot__item")
        outside = standing.exclude(marked_on__gte=valid_from, marked_on__lte=valid_to).order_by("marked_on").first()
        if outside is not None:
            raise ValidationError(
                f"{outside} was marked under this licence on {outside.marked_on:%d %b %Y}, outside "
                f"{valid_from:%d %b %Y} to {valid_to:%d %b %Y}. Void the marking first, if it was entered wrong.")
        if items is not None:
            kept = {item.pk for item in items}
            dropped = standing.exclude(lot__item__in=kept).first()
            if dropped is not None:
                raise ValidationError(
                    f"{dropped.lot.item.sku} has lots marked under this licence ({dropped}); it stays on it.")

    def save(self, *args, **kwargs):
        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            raise ValidationError({"valid_to": "A licence's last day comes after its first."})
        with transaction.atomic():
            if self.pk is not None:
                lock_rows(BisLicence(pk=self.pk), refresh=False)
                self.check_keeps_its_markings(valid_from=self.valid_from, valid_to=self.valid_to)
            super().save(*args, **kwargs)

    def set_items(self, items):
        """The products under it: each in a count, none dropped that has a standing marking."""
        for item in items:
            self.check_item(item)
        with transaction.atomic():
            lock_rows(self, refresh=False)
            self.check_keeps_its_markings(items=items)
            for test in self.tests.filter(item__isnull=False).exclude(item__in=items).select_related("item"):
                raise ValidationError(f"The scheme tests {test.item.sku} under this licence ({test}); "
                                      "take that row off the scheme first.")
            self.items.set(items)


class BisTest(AuditModel):
    licence = models.ForeignKey(BisLicence, on_delete=models.CASCADE, related_name="tests")
    item = models.ForeignKey(
        Item, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="One product of the licence; blank for every one.")
    characteristic = models.ForeignKey(
        "quality.Characteristic", on_delete=models.PROTECT, related_name="bis_tests",
        help_text="What is measured: an inspection's line of this characteristic is the test.")
    clause = models.CharField(max_length=32, blank=True, help_text="The standard's clause, e.g. 9.2.")
    frequency = models.CharField(max_length=8, choices=Frequency.choices, default=Frequency.LOT)
    every = models.PositiveIntegerField(
        null=True, blank=True, help_text="How many bags, or days, one test answers for. Blank for every lot.")
    before_marking = models.BooleanField(
        default=True, help_text="A lot is not marked until this passed. Off for a periodic test that is "
                                "reported due and overdue but does not hold the mark.")
    is_active = models.BooleanField(default=True)
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["licence__number", "characteristic__code", "id"]

    def __str__(self):
        how = self.get_frequency_display() if self.frequency == Frequency.LOT else (
            f"every {self.every:,} {self.frequency}")
        return f"{self.characteristic.code} {how}"

    def save(self, *args, **kwargs):
        if self.frequency == Frequency.LOT:
            if self.every is not None:
                raise ValidationError({"every": "A test of every lot takes no count; leave it blank."})
        elif not self.every:
            raise ValidationError({"every": f"Say how many {self.frequency} one test answers for."})
        if self.item_id is not None and not self.licence.items.filter(pk=self.item_id).exists():
            raise ValidationError({"item": f"{self.item.sku} is not a product of {self.licence.number}."})
        twin = BisTest.objects.filter(licence=self.licence_id, characteristic=self.characteristic_id,
                                      item=self.item_id, is_active=True).exclude(pk=self.pk)
        if self.is_active and twin.exists():
            raise ValidationError(f"The scheme already tests {self.characteristic.code} for "
                                  f"{self.item.sku if self.item_id else 'every product'} under this licence.")
        super().save(*args, **kwargs)

    def applies_to(self, item):
        return self.item_id is None or self.item_id == item.pk

    def warning_from(self):
        """Due in the last tenth of its interval; overdue past it."""
        return self.every - math.ceil(self.every / 10)


# -- what the inspections said ---------------------------------------------------------------------------------


def verdicts(item, characteristic, until, lot=None):
    """
    Every standing verdict on `characteristic` for lots of `item` (or one lot), inspected on or before `until`,
    oldest first: (inspection, passed).
    """
    from .models import Inspection

    found = []
    inspections = Inspection.objects.filter(
        posted=True, voided_at__isnull=True, lot__item=item, inspected_on__lte=until,
        readings__plan_line__characteristic=characteristic,
    ).select_related("lot").distinct().order_by("inspected_on", "id")
    if lot is not None:
        inspections = inspections.filter(lot=lot)
    for inspection in inspections:
        passed = inspection.line_verdicts().get(characteristic.pk)
        if passed is not None:
            found.append((inspection, passed))
    return found


# What production put into a lot, net of voids, as the documents that did it say. Manufacturing registers its
# output when the app loads (quality imports no manufacturing). Counted off the shelf's receipts instead, a voided
# output still counted (its take-back is an issue, not a negative receipt) and a customer return counted its bags as
# made a second time, so the register let bags be marked that the lot did not hold, or marked twice.
LOT_OUTPUT = []


def register_lot_output(provider):
    """`provider(lot)`: [(day, bags in the item's stocking unit)], one row per standing output into `lot`."""
    if provider not in LOT_OUTPUT:
        LOT_OUTPUT.append(provider)


def _output(lot):
    return [row for provider in LOT_OUTPUT for row in provider(lot)]


def made(lot):
    """Bags made into a lot, in the item's stocking unit: its standing production output, net of voids."""
    return sum((bags for _, bags in _output(lot)), Decimal("0"))


def made_on(lot):
    """The day its first standing output was made, or None."""
    days = [day for day, bags in _output(lot) if bags > 0]
    return min(days) if days else None


def marked(lot, exclude=None):
    """Bags of `lot` the register holds marked, voided markings left out."""
    rows = IsiMarking.objects.filter(lot=lot, voided_at__isnull=True)
    if exclude is not None:
        rows = rows.exclude(pk=exclude)
    return rows.aggregate(total=Sum("bags"))["total"] or 0


def _too_many_words(lot, already, marking, bags):
    return (f"Lot {lot.code} has {bags.normalize():,f} bags and {already:,} are marked already; "
            f"{marking:,} more is {(already + marking - bags).normalize():,f} too many.")


def check_marked_within(lot, taking, what):
    """
    The marking check's reverse path: refuse `what`, which takes `taking` bags of output back off `lot`, while the
    register would then hold more of it marked than were made. Voided under a marking, the output left the register
    reading bags marked that the lot never held. The lot is held first, as a marking holds it.
    """
    if lot is None:
        return
    with transaction.atomic():
        lock_rows(lot, refresh=False)
        held, left = marked(lot), made(lot) - taking
        if held > left:
            raise ValidationError(
                f"{held:,} bags of lot {lot.code} are ISI-marked and {what} would leave {left.normalize():,f} made "
                "in it. Void the marking first, saying why.")


def lots_in_order(item, upto=None):
    """The item's lots that have bags, in the order they were made (day, then key): [(lot, made_on, bags)]."""
    rows = []
    for lot in Lot.objects.filter(item=item).order_by("pk"):
        day = made_on(lot)
        if day is None:
            continue
        rows.append((lot, day, made(lot)))
    rows.sort(key=lambda row: (row[1], row[0].pk))
    if upto is not None:
        keys = [row[0].pk for row in rows]
        rows = rows[:keys.index(upto.pk) + 1] if upto.pk in keys else rows
    return rows


def bags_since(order, tested_lot):
    """Bags in the lots after `tested_lot` in `order` (lots_in_order), through the end of it."""
    keys = [row[0].pk for row in order]
    start = keys.index(tested_lot.pk) + 1 if tested_lot.pk in keys else 0
    return sum((row[2] for row in order[start:]), Decimal("0"))


def _seen(inspection, passed):
    return {"inspection": inspection.pk, "number": inspection.number, "lot": inspection.lot.code,
            "inspected_on": inspection.inspected_on.isoformat(), "passed": passed}


def judge(test, item, lot, day):
    """
    What the scheme's row says of marking `lot` on `day`: {"state": "passed" | "missing" | "failed", "says",
    "rests_on": inspection or None, ...}. The rule every marking and the due list share.
    """
    code = test.characteristic.code
    row = {"test": test.pk, "characteristic": code, "name": test.characteristic.name, "clause": test.clause,
           "frequency": test.frequency, "every": test.every, "before_marking": test.before_marking}
    if test.frequency == Frequency.LOT:
        seen = verdicts(item, test.characteristic, day, lot=lot)
        if not seen:
            return {**row, "state": "missing", "says": f"{code} has not been tested on lot {lot.code}."}
        inspection, passed = seen[-1]
        if not passed:
            return {**row, "state": "failed", "rests_on": inspection, **_seen(inspection, passed),
                    "says": f"{code} failed on lot {lot.code} ({inspection.number}, "
                            f"{inspection.inspected_on:%d %b %Y})."}
        return {**row, "state": "passed", "rests_on": inspection, **_seen(inspection, passed),
                "says": f"{code} passed on lot {lot.code} ({inspection.number})."}
    seen = verdicts(item, test.characteristic, day)
    if seen and not seen[-1][1]:
        inspection = seen[-1][0]
        return {**row, "state": "failed", "rests_on": inspection, **_seen(inspection, False),
                "says": f"{code} failed on lot {inspection.lot.code} ({inspection.number}, "
                        f"{inspection.inspected_on:%d %b %Y}); nothing of {item.sku} is marked until it passes."}
    passes = [inspection for inspection, passed in seen if passed]
    if test.frequency == Frequency.BAGS:
        order = lots_in_order(item, upto=lot)
        place = {row_[0].pk: n for n, row_ in enumerate(order)}
        before = [inspection for inspection in passes if inspection.lot_id in place]
        if not before:
            return {**row, "state": "missing", "since": None,
                    "says": f"{code} is tested every {test.every:,} bags and has not passed on a lot of "
                            f"{item.sku} made by lot {lot.code}."}
        last = max(before, key=lambda inspection: (place[inspection.lot_id], inspection.inspected_on,
                                                    inspection.pk))
        since = bags_since(order, last.lot)
        if since > test.every:
            return {**row, "state": "missing", "since": str(since),
                    "says": f"{code} is tested every {test.every:,} bags; {since.normalize():,f} have been made "
                            f"since lot {last.lot.code} passed ({last.number}), through lot {lot.code}."}
        return {**row, "state": "passed", "since": str(since), "rests_on": last, **_seen(last, True),
                "says": f"{code} passed on lot {last.lot.code} ({last.number}), {since.normalize():,f} bags before."}
    last = passes[-1] if passes else None
    if last is None or (day - last.inspected_on).days > test.every:
        when = f"; it last passed on {last.inspected_on:%d %b %Y}" if last else ""
        return {**row, "state": "missing",
                "says": f"{code} is tested every {test.every:,} days{when}."}
    return {**row, "state": "passed", "rests_on": last, **_seen(last, True),
            "says": f"{code} passed on {last.inspected_on:%d %b %Y} ({last.number})."}


def check_no_marking_rests_on(inspection):
    """An inspection a standing marking rests on is not voided: the marking is voided first (L29)."""
    standing = inspection.isi_markings.filter(voided_at__isnull=True).select_related("lot").first()
    if standing is not None:
        raise ValidationError(
            f"{standing} rests on {inspection.number}. Void the marking first: the register would otherwise say "
            "the lot was tested when the test it names no longer stands.")


class IsiMarking(AuditModel):
    licence = models.ForeignKey(BisLicence, on_delete=models.PROTECT, related_name="markings")
    lot = models.ForeignKey(Lot, on_delete=models.PROTECT, related_name="isi_markings")
    marked_on = models.DateField()
    bags = models.PositiveIntegerField()
    marked_by = models.ForeignKey(
        "core.Party", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Who saw the mark put on.")
    notes = models.CharField(max_length=255, blank=True)
    checks = models.JSONField(
        default=list, editable=False,
        help_text="What it was checked against when it was made: each test of the scheme, the inspection, the "
                  "lot and the day. Kept, because the scheme and the inspections move on.")
    inspections = models.ManyToManyField(
        "quality.Inspection", blank=True, related_name="isi_markings", editable=False,
        help_text="The verdicts it rests on: none of them is voided while it stands.")
    voided_at = models.DateTimeField(null=True, blank=True, editable=False)
    voided_reason = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ["-marked_on", "-id"]
        constraints = [models.CheckConstraint(check=models.Q(bags__gt=0), name="isi_marking_marks_some_bags")]

    def __str__(self):
        return f"ISI marking of {self.lot.code}, {self.bags:,} bags"

    def check_and_freeze(self):
        """Every refusal at once, in the order a reader fixes them; returns (checks, inspections)."""
        today = timezone.localdate()
        problems = []
        licence, lot, day = self.licence, self.lot, self.marked_on
        if day > today:
            raise ValidationError({"marked_on": "A lot is marked on a day that has come."})
        if not licence.covers(day):
            problems.append(f"{licence.number} is valid from {licence.valid_from:%d %b %Y} to "
                            f"{licence.valid_to:%d %b %Y}, not on {day:%d %b %Y}.")
        if not licence.items.filter(pk=lot.item_id).exists():
            problems.append(f"{lot.item.sku} is not a product of {licence.number}.")
        first = made_on(lot)
        if first is None:
            raise ValidationError(f"Lot {lot.code} has nothing made in it to mark.")
        if day < first:
            problems.append(f"Lot {lot.code} was made on {first:%d %b %Y}, after {day:%d %b %Y}.")
        bags, already = made(lot), marked(lot, exclude=self.pk)
        if already + self.bags > bags:
            problems.append(_too_many_words(lot, already, self.bags, bags))
        checks, rests_on = [], []
        for test in licence.tests.filter(is_active=True).select_related("characteristic", "item"):
            if not test.applies_to(lot.item):
                continue
            row = judge(test, lot.item, lot, day)
            inspection = row.pop("rests_on", None)
            if test.before_marking and row["state"] != "passed":
                problems.append(row["says"])
            if inspection is not None and test.before_marking:
                rests_on.append(inspection)
            checks.append(row)
        if problems:
            raise ValidationError(problems)
        return checks, rests_on

    def save(self, *args, **kwargs):
        if self.pk is not None and not self._state.adding:
            raise ValidationError("A marking is not edited. Void it, saying why, and record the right one.")
        with transaction.atomic():
            # The lot first: two markings of one lot at once would each see the other's bags unmarked.
            lock_rows(self.lot, refresh=False)
            self.checks, rests_on = self.check_and_freeze()
            super().save(*args, **kwargs)
            self.inspections.set(rests_on)

    def delete(self, *args, **kwargs):
        raise ValidationError("A marking is not deleted: it is the register a BIS inspection reads. Void it.")

    @serialised("voided_at")
    def void(self, reason):
        reason = (reason or "").strip()
        if self.voided_at is not None:
            raise ValidationError(f"{self} is already voided.")
        if not reason:
            raise ValidationError({"reason": "Say why: the register keeps a voided marking and its reason."})
        self.voided_at = timezone.now()
        self.voided_reason = reason[:255]
        super().save(update_fields=["voided_at", "voided_reason", "updated_at"])
        return self


# -- what is due ------------------------------------------------------------------------------------------------


def due(day, licence=None):
    """
    The scheme on `day`: a row for each test and product of each licence in force. A test of every lot lists the
    lots with bags not yet marked that have not passed it; the others count bags or days since the last pass:
    due in the last tenth of the interval, overdue past it, and failed when the latest verdict failed.
    """
    licences = BisLicence.objects.filter(valid_from__lte=day, valid_to__gte=day).prefetch_related("items")
    if licence is not None:
        licences = licences.filter(pk=licence.pk)
    rows = []
    for each in licences:
        for test in each.tests.filter(is_active=True).select_related("characteristic", "item"):
            for item in each.items.order_by("sku"):
                if not test.applies_to(item):
                    continue
                rows.append(_due_row(each, test, item, day))
    return rows


def _due_row(licence, test, item, day):
    base = {"licence": licence.pk, "licence_number": licence.number, "item": item.pk, "sku": item.sku,
            "test": test.pk, "characteristic": test.characteristic.code, "name": test.characteristic.name,
            "frequency": test.frequency, "frequency_label": test.get_frequency_display(), "every": test.every,
            "before_marking": test.before_marking, "last_passed_on": None, "last_lot": "", "since": None,
            "left": None, "lots": [], "state": "ok"}
    if test.frequency == Frequency.LOT:
        waiting = []
        for lot, made_day, bags in lots_in_order(item):
            if made_day < licence.valid_from or made_day > day:
                continue
            marked = IsiMarking.objects.filter(lot=lot, voided_at__isnull=True).aggregate(
                total=Sum("bags"))["total"] or 0
            if marked >= bags:
                continue
            seen = verdicts(item, test.characteristic, day, lot=lot)
            if seen and seen[-1][1]:
                continue
            waiting.append({"lot": lot.pk, "code": lot.code, "made_on": made_day.isoformat(),
                            "failed": bool(seen)})
        state = "failed" if any(row["failed"] for row in waiting) else ("due" if waiting else "ok")
        return {**base, "lots": waiting, "state": state}
    seen = verdicts(item, test.characteristic, day)
    passes = [inspection for inspection, passed in seen if passed]
    if test.frequency == Frequency.BAGS:
        order = [row for row in lots_in_order(item) if row[1] <= day]
        place = {row[0].pk: n for n, row in enumerate(order)}
        tested = [inspection for inspection in passes if inspection.lot_id in place]
        last = max(tested, key=lambda i: (place[i.lot_id], i.inspected_on, i.pk)) if tested else None
        since = bags_since(order, last.lot) if last else sum((row[2] for row in order
                                                              if row[1] >= licence.valid_from), Decimal("0"))
    else:
        last = passes[-1] if passes else None
        since = Decimal((day - (last.inspected_on if last else licence.valid_from)).days)
    every = Decimal(test.every)
    state = ("overdue" if since > every else "due" if since >= test.warning_from() else "ok")
    if seen and not seen[-1][1]:
        state = "failed"
    row = {**base, "since": str(since), "left": str(every - since), "state": state}
    if last is not None:
        row.update(last_passed_on=last.inspected_on.isoformat(), last_lot=last.lot.code,
                   last_inspection=last.number)
    if test.frequency == Frequency.DAYS:
        start = last.inspected_on if last else licence.valid_from
        row["due_on"] = (start + datetime.timedelta(days=test.every)).isoformat()
    return row


# -- what a BIS inspection reads --------------------------------------------------------------------------------


def records(licence, start, end):
    """
    The register and its tests for a window: each marking (voided ones with their reason), what it was checked
    against, whether an inspection it named was voided since, and the bags marked a month (the marking fee).
    """
    if end < start:
        raise ValidationError("The window ends before it starts.")
    from .models import Inspection

    markings = licence.markings.filter(marked_on__gte=start, marked_on__lte=end).select_related(
        "lot", "lot__item", "marked_by").order_by("marked_on", "id")
    named = {check.get("inspection") for marking in markings for check in marking.checks if check.get("inspection")}
    voided = set(Inspection.objects.filter(pk__in=named, voided_at__isnull=False).values_list("pk", flat=True))
    rows, months = [], {}
    for marking in markings:
        standing = marking.voided_at is None
        if standing:
            key = marking.marked_on.strftime("%Y-%m")
            months[key] = months.get(key, 0) + marking.bags
        rows.append({
            "id": marking.pk, "marked_on": marking.marked_on, "lot": marking.lot.code, "sku": marking.lot.item.sku,
            "bags": marking.bags, "marked_by": marking.marked_by.name if marking.marked_by_id else "",
            "voided": not standing, "voided_reason": marking.voided_reason,
            "checks": [{**check, "since_voided": check.get("inspection") in voided} for check in marking.checks],
        })
    characteristics = licence.tests.values_list("characteristic", flat=True)
    tests = []
    for inspection in Inspection.objects.filter(
            posted=True, lot__item__in=licence.items.all(), inspected_on__gte=start, inspected_on__lte=end,
            readings__plan_line__characteristic__in=characteristics).select_related("lot", "lot__item").distinct(
            ).order_by("inspected_on", "id"):
        found = inspection.line_verdicts()
        for test in licence.tests.select_related("characteristic").order_by("characteristic__code"):
            if test.characteristic_id in found and test.applies_to(inspection.lot.item):
                tests.append({"inspection": inspection.pk, "number": inspection.number,
                              "inspected_on": inspection.inspected_on, "lot": inspection.lot.code,
                              "sku": inspection.lot.item.sku, "characteristic": test.characteristic.code,
                              "passed": found[test.characteristic_id], "voided": inspection.voided_at is not None})
    return {"licence_id": licence.pk, "licence": licence.number, "standard": licence.standard, "start": start,
            "end": end,
            "markings": rows, "tests": tests,
            "bags_marked": sum(row["bags"] for row in rows if not row["voided"]),
            "months": [{"month": key, "bags": bags} for key, bags in sorted(months.items())]}


def records_workbook(report):
    """The same records as an Excel workbook, for the BIS inspecting officer."""
    from apps.accounting.xlsx import Bold, response

    rows = [[Bold(f"ISI marking register: {report['licence']}"), report["standard"]],
            [f"{report['start']:%d-%m-%Y} to {report['end']:%d-%m-%Y}"], [],
            [Bold("Marked on"), Bold("Lot"), Bold("Product"), Bold("Bags"), Bold("Marked by"), Bold("Tested"),
             Bold("Voided")]]
    for row in report["markings"]:
        tested = "; ".join(
            f"{check['characteristic']} {check['state']}"
            + (f" {check.get('number', '')} on {check.get('inspected_on', '')}" if check.get("number") else "")
            + (" (inspection since voided)" if check.get("since_voided") else "")
            for check in row["checks"])
        rows.append([row["marked_on"], row["lot"], row["sku"], row["bags"], row["marked_by"], tested,
                     row["voided_reason"] if row["voided"] else ""])
    rows += [[Bold("Bags marked"), "", "", Bold(report["bags_marked"])], [], [Bold("Bags marked a month")]]
    rows += [[row["month"], "", "", row["bags"]] for row in report["months"]]
    rows += [[], [Bold("Tests"), ], [Bold("Inspected on"), Bold("Inspection"), Bold("Lot"), Bold("Product"),
                                     Bold("Test"), Bold("Result"), Bold("Voided")]]
    for row in report["tests"]:
        rows.append([row["inspected_on"], row["number"], row["lot"], row["sku"], row["characteristic"],
                     "Pass" if row["passed"] else "Fail", "Voided" if row["voided"] else ""])
    name = f"isi-register-{report['licence'].replace('/', '-')}-{report['start']}-{report['end']}.xlsx"
    return response(name, "ISI register", rows, [12, 14, 14, 10, 18, 60, 30])
