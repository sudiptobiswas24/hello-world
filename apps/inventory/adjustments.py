"""
Stock adjustments and physical counts.

Everything that moved stock until now moved it as a side effect of
trading: a receipt, a delivery, a subcontract issue. Nothing could
record the difference between what the system says is on the shelf and
what is actually on it, which is the one stock document every warehouse
actually uses.

Two documents, one posting path. A count is a sheet of what was found;
posting it builds an adjustment from the variances and posts that. So
there is one place that writes movements, one place that writes the
ledger entry, and one reversal that undoes both — rather than two of
each, the second of which drifts from the first.

The ledger side is written here rather than through
`post_inventory_entry`, whose counterpart is GRNI going in and cost of
sales going out. An adjustment's counterpart is the reason it was made,
and no argument to that helper spells that.
"""

import contextvars
import datetime
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.accounting.models import AccountType, JournalEntry, JournalLine, round_money
from apps.core.approvals import ApprovableMixin, CostWords, PolicyRefusal, joined
from apps.core.models import AuditModel, DocumentSequence, correction_date, serialised, to_date

from .locking import lock_positions
from .costing import to_paisa
from .models import Item, MovementType, StockMovement, Warehouse, shown_quantity
from .valuation import inventory_account_for


from apps.core.models import takes_back  # noqa: E402  (O354: a correction step)

# The places a line's unit cost keeps, and the rate it freezes for reading: the stock movement's eight (O695).
RATE_PLACES = 8
RATE = Decimal(1).scaleb(-RATE_PLACES)


def _system_quantity(item, warehouse, lot=None, storage_bin=None, at=None):
    """
    What the books say is in the place a count line looked at, as they stood at the moment `at` it was looked at
    (O683): what moved after it was not on the shelf the counter saw, and what moved before it was.

    A sheet may count a whole warehouse, one batch, one shelf, or one
    batch on one shelf, and the comparison has to be against the same
    slice it counted — anything wider reads a legitimate elsewhere as a
    variance.
    """
    return _slice(item, warehouse, lot, storage_bin, until=at).aggregate(total=Sum("quantity"))["total"] \
        or Decimal("0")


def _slice(item, warehouse, lot=None, storage_bin=None, since=None, until=None):
    """The movements of the stock a count line looks at, those after `since` and up to `until` where given."""
    movements = item.movements.filter(warehouse=warehouse)
    if storage_bin is not None:
        movements = movements.filter(bin__in=storage_bin.descendants())
    if lot is not None:
        movements = movements.filter(lot=lot)
    if since is not None:
        movements = movements.filter(occurred_at__gt=since)
    if until is not None:
        movements = movements.filter(occurred_at__lte=until)
    return movements


# How far ahead of the server a device's clock may run before a scan it timed is refused as not yet made.
CLOCK_ALLOWANCE = datetime.timedelta(minutes=5)


def counted_when(count, at):
    """
    The moment a scan says it was made, as a count line keeps it: a device counting with no network sends each
    scan's own time, and the books are read as they stood then. Never after now, nor before the sheet it is on was
    made: either is the device's clock, and books read at a wrong moment write a wrong difference off.
    """
    now = timezone.now()
    if at is None:
        return now
    if at > now + CLOCK_ALLOWANCE:
        raise ValidationError(f"This scan is timed {timezone.localtime(at):%d %b %H:%M}, after now: the device's "
                              "clock is ahead. Set it right and scan again.")
    if at < count.created_at - CLOCK_ALLOWANCE:
        raise ValidationError(f"This scan is timed {timezone.localtime(at):%d %b %H:%M}, before {count} was made: "
                              "the device's clock is behind. Set it right and scan again.")
    # Within the allowance a device's clock reads as the nearer end: its milliseconds a hair before the sheet
    # was made, or a minute ahead of the server.
    return min(max(at, count.created_at), now)


def _same_stock(line, other):
    """
    Whether two lines of one count sheet look at any of the same stock:
    the same item, batches that meet (none named is every batch), places
    that meet (no bin is the whole warehouse, a bin everything inside it).
    """
    if line.item_id != other.item_id:
        return False
    if line.lot_id and other.lot_id and line.lot_id != other.lot_id:
        return False
    if line.bin_id and other.bin_id:
        return (line.bin_id in {place.pk for place in other.bin.descendants()}
                or other.bin_id in {place.pk for place in line.bin.descendants()})
    return True


def _refuse_counting_twice(line, others):
    for other in others:
        if other.pk == line.pk or (other.lot_id, other.bin_id) == (line.lot_id, line.bin_id):
            # The very same slice twice is the database's to refuse: the
            # sheet's constraints already say one line per place.
            continue
        if _same_stock(line, other):
            where = f" in {other.bin}" if other.bin_id else ""
            raise ValidationError(
                f"{other.item} is on this sheet already{where}, over some of the same "
                "stock. Each line's difference is written off on its own, so counting "
                "it twice writes the difference off twice: count each place once."
            )


# The count whose own differences are posting now: the one count a frozen warehouse lets move (O732).
_POSTING_COUNT = contextvars.ContextVar("posting_count", default=None)


def frozen_by(warehouse_id):
    """The draft count holding `warehouse_id` still while it is counted, if one is."""
    return StockCount.objects.filter(warehouse_id=warehouse_id, posted=False, frozen_at__isnull=False).first()


def refuse_while_frozen(movement):
    """
    Nothing moves in or out of a warehouse frozen for its count but the count's own differences (O732): what moved
    while the aisle was walked made the sheet's frozen books another shelf's, and the count could not post.
    """
    count = frozen_by(movement.warehouse_id)
    if count is not None and _POSTING_COUNT.get() != count.pk:
        raise ValidationError(
            f"{movement.warehouse} is frozen for {count}, counted since "
            f"{timezone.localtime(count.frozen_at):%d %b %H:%M}: nothing moves in or out of it until the count "
            "posts or the freeze is released.")


def stock_positions(warehouse, at=None):
    """
    Every place the books hold stock of something in `warehouse`: each item, batch and bin with a quantity, as at
    `at` (now when not given). What a whole-warehouse sheet has to count.
    """
    movements = StockMovement.objects.filter(warehouse=warehouse)
    if at is not None:
        movements = movements.filter(occurred_at__lte=at)
    rows = (movements.values("item", "lot", "bin").annotate(quantity=Sum("quantity"))
            .exclude(quantity=0).order_by("item__sku", "lot__code", "bin__code"))
    return [{**row, "quantity": (row["quantity"] + 0).quantize(Decimal("0.0001"))} for row in rows]


def _covers(line, position):
    """Whether a count line counted the stock at `position`: the same item, its batch or every batch, its bin or one
    holding it, or the whole warehouse."""
    if line.item_id != position["item"]:
        return False
    if line.lot_id and line.lot_id != position["lot"]:
        return False
    if line.bin_id:
        return position["bin"] is not None and position["bin"] in {place.pk for place in line.bin.descendants()}
    return True


class NoCostToTake(ValidationError):
    """A gain with no cost given, of something the warehouse holds none of (or holds at nothing)."""

    def __init__(self, message, item):
        super().__init__(message)
        self.item = item

class AdjustmentDirection(models.TextChoices):
    INCREASE = "increase", "Increase only"
    DECREASE = "decrease", "Decrease only"
    BOTH = "both", "Either"


# The other side of a stock adjustment is a gain, a loss or opening equity. A control or money account (payables,
# receivables, a bank, inventory itself) on a reason let a stores clerk credit the payables with no vendor (O324):
# the journal API refuses that, so the reason must too.
OFFSET_TYPES = (AccountType.INCOME, AccountType.EXPENSE, AccountType.EQUITY)


def offset_account_refusal(account):
    """Why `account` cannot take an adjustment's other side, or "" when it can."""
    if account.account_type in OFFSET_TYPES:
        return ""
    kind = account.get_account_type_display().lower()
    return (f"{account.code} is {'an' if kind[0] in 'aeiou' else 'a'} {kind} account. A stock adjustment's "
            "other side is a gain, a loss or opening equity: an income, expense or equity account, never a "
            "control or money account.")


class AdjustmentReason(AuditModel):
    """
    Why stock was written up or down, and where the other side lands.

    An adjustment with no reason is a number nobody can explain later,
    and "stock is 4 units lower and cost of sales absorbed it" tells an
    auditor nothing about whether the company has a theft problem or a
    counting problem.
    """

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=255)
    account = models.ForeignKey(
        "accounting.Account", on_delete=models.PROTECT, related_name="+",
        help_text="Where the other side of the adjustment posts — a shrinkage "
                  "expense, a write-off, a revaluation gain.",
    )
    direction = models.CharField(
        max_length=16, choices=AdjustmentDirection.choices,
        default=AdjustmentDirection.BOTH,
        help_text="Which way this reason may move stock. Shrinkage that can "
                  "create stock is not shrinkage.",
    )
    is_active = models.BooleanField(default=True)
    follows_books_opening = models.BooleanField(
        "posts to the books' opening account", default=False,
        help_text="For opening stock: the other side is the account the books opened against (Settings, "
                  "Books opening), whichever that is, and follows it if it is changed before anything is posted.",
    )

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} - {self.name}"

    def follow_books_opening(self):
        """
        A reason that follows the books' opening posts to the account the books opened against (O542).

        setup_stores pointed OPENING at 3900 by code while the books' setting held whichever account
        the plant opened against, so a plant opened against 3100 was refused its opening stock until
        someone found the reason and changed it by hand. The setting is the one place the account is
        kept: ticked, or saved with the account as it stood, the reason takes the setting's; an
        account chosen here that is another one is refused, naming both. Until the books have an
        opening the reason keeps the account it was given, and takes the setting's when it is set
        (`books_opening_saved`, below).
        """
        if not self.follows_books_opening:
            return
        from apps.accounting.models import BooksOpening

        books = BooksOpening.get()
        if books is None or books.opening_account_id == self.account_id:
            return
        before = type(self).objects.filter(pk=self.pk).values_list("account_id", flat=True).first() \
            if self.pk else None
        if before is not None and before == self.account_id:
            self.account = books.opening_account
            return
        raise ValidationError({"account": (
            f"{self.code} posts to the books' opening account, which is {books.opening_account.code} "
            f"{books.opening_account.name} (Settings, Books opening), not {self.account.code}. Choose that "
            "account, or untick \"posts to the books' opening account\" to post this reason elsewhere.")})

    def check_account(self):
        refusal = offset_account_refusal(self.account)
        if refusal:
            raise ValidationError({"account": refusal})

    def check_account_if_chosen(self):
        """
        Asked when the account is chosen or changed: a reason left on a control account from before the rule
        can still be renamed or retired, and posting asks again, so it books nothing (the review). The admin's
        form and save() ask the one question, so neither is stricter than the other.
        """
        before = type(self).objects.filter(pk=self.pk).values_list("account_id", flat=True).first() \
            if self.pk else None
        if self.account_id and (before is None or before != self.account_id):
            self.check_account()

    def clean(self):
        # The admin's form asks here, so a control account is a field error there, not a 500 (the review).
        # Nothing above this class defines clean(); Model.clean() is empty.
        self.follow_books_opening()
        self.check_account_if_chosen()

    def save(self, *args, **kwargs):
        self.follow_books_opening()
        self.check_account_if_chosen()
        super().save(*args, **kwargs)

    def permits(self, quantity):
        if quantity > 0:
            return self.direction != AdjustmentDirection.DECREASE
        if quantity < 0:
            return self.direction != AdjustmentDirection.INCREASE
        return True


def books_opening_saved(sender, instance, **kwargs):
    """
    The books' opening set or changed: every reason that follows it posts to its account (O542).

    Accounting refuses the change once anything is posted on or before the opening day, so no opening
    stock stands against the account left behind. Accounting knows nothing of stock (it imports no
    module above it), so this listens for its save rather than being called by it; it runs inside
    that save's transaction, and a reason the new account refuses refuses the change.
    """
    for reason in AdjustmentReason.objects.filter(follows_books_opening=True).exclude(
            account_id=instance.opening_account_id).order_by("pk"):
        reason.account = instance.opening_account
        reason.save()

# Who approves stock moved past the company's limit, and who is told what it is worth (g105).
APPROVE_RIGHT = "inventory.approve_stockadjustment"
STOCK_VALUE_RIGHT = "inventory.view_stock_value"


class ApprovedAboveALimit(ApprovableMixin):
    """
    Stock moved worth more than the company's limit (Company.stock_adjustment_approval_above) is approved by
    somebody other than whoever wrote it, before it posts. The Stores Manager posted any count or write-off alone,
    of any value (the review panel's supply chain seat, g105).

    Worth is what posting would book, each line asked as post() prices it (StockAdjustmentLine.priced), write-ups
    and write-downs alike: stock found that was never there covers stock taken. Asked again as it posts, under
    the shelf's lock, so what is refused and what may be approved are one answer. An approval covers the lines
    and the warehouse and reason it read: any change to them takes it away, and a cost moving under an approval
    does not (the quantities were what was approved).
    """

    # The header fields an approval read: a change to any takes it away.
    APPROVED_AS = ("warehouse_id", "reason_id")

    class Meta:
        abstract = True

    def worth_now(self):
        """What posting it now would move, unsigned, summed over its lines."""
        raise NotImplementedError

    def follows_its_source(self):
        """Raised by a document whose own rules decide: asked nothing here."""
        return False

    def approval_reasons(self):
        from apps.core.models import Company

        limit = Company.get().stock_adjustment_approval_above
        if limit is None or self.posted or self.follows_its_source():
            return []
        worth = self.worth_now()
        if worth <= limit:
            return []
        return [CostWords(f"It moves stock worth {worth} at cost, more than the {limit} one person posts alone.",
                          "It moves stock worth more than one person posts alone.", STOCK_VALUE_RIGHT)]

    def can_be_approved(self):
        return not self.posted

    def approval_authors(self):
        # An adjustment's raised_by is the document that raised it, a field: the logins are asked of the history.
        from apps.core.approvals import authors

        return authors(self, *self.approval_parts)

    def check_approver(self, by):
        if by is None or not by.has_perm(APPROVE_RIGHT):
            raise ValidationError(
                f"Approving {self._meta.verbose_name_plural} above the limit is for someone who may.")

    def refuse_unapproved(self):
        """Asked as it posts, its shelves held: past the limit and not approved, it does not post."""
        reasons = [] if self.approved_at else self.approval_reasons()
        if reasons:
            raise PolicyRefusal(
                f"{self} needs approval before it posts: ", *joined(reasons),
                " Somebody who may approve it, other than whoever wrote it, approves it first.")

    def withdraw_if_changed(self, previous):
        """After a save: an approval of a warehouse or reason since changed is taken away."""
        if previous is not None and previous.approved_at and any(
                getattr(previous, name) != getattr(self, name) for name in self.APPROVED_AS):
            self.withdraw_approval()


def losses_raised():
    """The documents whose raised adjustment is a loss, asked the limit as any write-off is (the review of O730/O731)."""
    from .gate import GATE_PASS
    from .transfers import TRANSFER_SHORT

    return frozenset({GATE_PASS, TRANSFER_SHORT})


def raise_write_off(raised_by, warehouse, reason, day, memo, rows, by, waiting=None):
    """
    The write-off a document raises for what it lost (`rows`: [(line with item and lot, quantity)]): posted at once
    within the company's limit; above it, left a draft for somebody who may approve stock adjustments, other than
    `by`, to approve (g105), and returned unposted. The raiser keeps the draft (`waiting`) and asks again: a draft
    still saying what is to be written off now is posted once approved; one that no longer does (more arrived, the
    reason changed) is deleted and a fresh one raised, which needs approving again. The caller holds the shelves.
    """
    wanted = sorted((line.item_id, line.lot_id, -quantity) for line, quantity in rows)
    if waiting is not None:
        waiting = StockAdjustment.objects.filter(pk=waiting.pk, posted=False).first()
    if waiting is not None:
        have = sorted((line.item_id, line.lot_id, line.quantity) for line in waiting.lines.all())
        if waiting.raised_by != raised_by or waiting.warehouse_id != warehouse.pk or \
                waiting.reason_id != reason.pk or have != wanted:
            waiting.delete()
            waiting = None
    if waiting is None:
        adjustment = StockAdjustment.objects.create(adjustment_date=day, warehouse=warehouse, reason=reason,
                                                    memo=memo[:255], raised_by=raised_by, created_by=by)
        for line, quantity in rows:
            StockAdjustmentLine.objects.create(adjustment=adjustment, item=line.item, uom=line.item.uom,
                                               quantity=-quantity, lot=line.lot, created_by=by)
    else:
        adjustment = waiting
        adjustment.adjustment_date, adjustment.memo = day, memo[:255]
        adjustment.save(update_fields=["adjustment_date", "memo", "updated_at"])
    # Worth is read off the shelves: held first, as post() holds them (the callers hold them already).
    lock_positions((line.item, warehouse) for line, _quantity in rows)
    if adjustment.approved_at is None and adjustment.approval_reasons():
        return adjustment
    adjustment.post(through=raised_by)
    return adjustment


def withdraw_from(model, ids):
    """Each of these documents' approval taken away: a line it covered was added, changed or removed (g105)."""
    for document in model._base_manager.filter(pk__in=ids):
        document.withdraw_approval()


class StockAdjustment(ApprovedAboveALimit, AuditModel):
    """
    A deliberate change to what the books say is on the shelf.

    Posted is immutable, as everywhere else here: a wrong adjustment is
    voided, which reverses both the ledger entry and the movements, and
    a fresh one is raised. Editing would leave the journal entry
    describing quantities that no longer exist.
    """

    number = models.CharField(max_length=32, blank=True)
    adjustment_date = models.DateField()
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="adjustments")
    reason = models.ForeignKey(AdjustmentReason, on_delete=models.PROTECT, related_name="adjustments")
    memo = models.CharField(max_length=255, blank=True)
    posted = models.BooleanField(default=False)
    posted_at = models.DateTimeField(null=True, blank=True, editable=False)
    journal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        editable=False,
    )
    voided_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        editable=False,
        help_text="The reversal raised when this was voided, so a reader can see "
                  "what undid it rather than inferring it.",
    )
    voided_at = models.DateTimeField(null=True, blank=True, editable=False)
    count = models.ForeignKey(
        "StockCount", null=True, blank=True, on_delete=models.PROTECT,
        related_name="adjustments", editable=False,
        help_text="Set when this adjustment was raised by posting a count sheet.",
    )
    raised_by = models.CharField(
        max_length=64, blank=True, editable=False,
        help_text="The document that raised this, when one did — spares issued to a "
                  "maintenance job. It is voided through that document, whose own "
                  "rules decide whether it may be.",
    )
    from_standard_change = models.BooleanField(
        default=False, editable=False,
        help_text="Set when a change of standard cost raised this. Such an "
                  "adjustment is a consequence of the standard rather than an "
                  "event of its own, so it cannot be voided on its own.",
    )

    class Meta:
        ordering = ["-adjustment_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["number"], condition=~Q(number=""), name="stock_adjustment_number_unique"
            ),
        ]
        permissions = [("approve_stockadjustment",
                        "Can approve a stock adjustment or count moving more than the company's limit")]

    def __str__(self):
        return self.number or f"Draft adjustment {self.pk}"

    def is_voided(self):
        return self.voided_at is not None

    def worth_now(self):
        return sum((line.would_book(self.warehouse) for line in self.lines.select_related("item", "uom", "lot")),
                   Decimal("0"))

    def follows_its_source(self):
        # A count's sheet is approved, a job's issue and a bale's packing answer to their own documents, and a
        # standard's change is the standard's consequence. A loss a document raises (a transfer closed short, a
        # pass lost, damaged goods written off) answers to the limit like any write-off: no document of its own
        # approved it.
        raised = bool(self.raised_by) and self.raised_by not in losses_raised()
        return bool(self.count_id or raised or self.from_standard_change)

    def total_value(self):
        """Signed: positive when the adjustment adds value to the shelf."""
        return sum(
            (line.value() for line in self.lines.all()), Decimal("0")
        ).quantize(Decimal("0.01"))

    @serialised("posted", "approved_at")
    def post(self, memo="", opening_stock=False, through=""):
        """
        `opening_stock`: the position brought in at cut-over (imports.importer.opening_stock), tied to the trial
        balance it opens; asked no approval. Only code says so: the API's post takes a memo alone.

        `through`: an adjustment a document raised posts only through that document, as it voids only through it.
        Posted on its own, a transfer's write-off waiting for approval would leave the transfer in transit with
        what it wrote off still outstanding, and the close would write it off again.
        """
        if self.posted:
            raise ValidationError("This adjustment is already posted.")
        if self.raised_by and through != self.raised_by:
            raise ValidationError(f"{self} was raised by a {self.raised_by}; it posts there, where the rules for "
                                  "posting it are.")
        lines = list(self.lines.select_related("item", "uom"))
        if not lines:
            raise ValidationError("Cannot post an adjustment with no lines.")
        # A reason saved before the rule, or whose account has since become a control account, is asked again
        # when it would book (O324). A void of an adjustment already posted on one is still allowed.
        self.reason.check_account()

        # Before anything reads the shelf: a write-off checks what is
        # there and then takes it, and two of them can both find enough.
        lock_positions((line.item, self.warehouse) for line in lines)
        # Each item read again now its shelf is held (the review of O323): read before the lock, a standard set
        # in between was not seen, and a write-up of 2 came on at the old standard of 3 where 4 stood.
        fresh = Item.objects.in_bulk({line.item_id for line in lines})
        for line in lines:
            line.item = fresh[line.item_id]
        # Worth asked as it would book, its shelves held (g105).
        if not opening_stock:
            self.refuse_unapproved()

        self.adjustment_date = to_date(self.adjustment_date)
        posted_at = timezone.now()
        # Opening stock moves its shelves on the day it stands for, as its entry does (O694); its shelves are
        # held above, so what it asks of them cannot change before it lands.
        occurred_at = self.opening_moment(lines, posted_at) if opening_stock else posted_at
        if not self.number:
            self.number = DocumentSequence.next_for(
                "inventory.adjustment", self.adjustment_date,
                name="Stock Adjustments", prefix="ADJ-",
            )

        label = memo or self.memo or f"Stock adjustment {self.number} ({self.reason})"
        total = Decimal("0")
        for line in lines:
            if line.revaluation is not None:
                line.post(self, occurred_at, label)
                total += line.value()
                continue
            if not self.reason.permits(line.quantity):
                raise ValidationError(
                    f"{self.reason} may not be used to "
                    f"{'increase' if line.quantity > 0 else 'decrease'} stock."
                )
            line.post(self, occurred_at, label)
            total += line.value()

        entry = self._post_ledger(lines, label)
        self.journal_entry = entry
        self.posted = True
        self.posted_at = posted_at
        super().save(update_fields=[
            "number", "adjustment_date", "journal_entry", "posted", "posted_at", "updated_at",
        ])
        return entry

    def opening_moment(self, lines, posted_at):
        """
        When opening stock is on its shelves: the start of the day it is dated, before anything else that day
        (O694). Its entry is dated that day; stamped with the clock instead, a stock-take brought in on 3 October
        for books opened on the 1st had the inventory account at 195.50 as at the 1st and the shelf at nothing.
        A day still to come is not reached early: the clock, as any other adjustment.

        Every movement carries the money its document booked (O269), so standing earlier changes no posted figure.
        What it would change is what was taken off the shelf after it: a withdrawal, a revaluation or a landed
        cost spread was priced on the shelf without this stock, and walked after it the layers it drew from are
        not the ones it booked. So opening stock is refused while anything has left those shelves, or their value
        moved without goods, since that moment. What arrived since keeps its place, after the opening stock, where
        it would have been had the stock-take come in on time; and the void of what stood there already (opening
        stock voided to bring a corrected figure in) was not priced without it: it takes back exactly what it
        reverses, which stands before this stock in the walk.
        Opening stock brings stock in: a line that takes some off would be priced on today's shelf and walked
        before what came since.
        """
        moment = timezone.make_aware(datetime.datetime.combine(self.adjustment_date, datetime.time.min))
        if moment > posted_at:
            return posted_at
        for line in lines:
            if line.quantity < 0:
                raise ValidationError(
                    f"Opening stock brings stock in; the line of {format(line.quantity.normalize(), 'f')} "
                    f"{line.item} takes it off. Post that as an adjustment of its own.")
        voids_of_what_stood = StockAdjustmentLine.objects.filter(
            reversal_movement__isnull=False, movement__occurred_at__lte=moment).values("reversal_movement")
        for item in {line.item for line in lines}:
            since = (StockMovement.objects.filter(item=item, warehouse=self.warehouse, occurred_at__gt=moment)
                     .exclude(quantity__gt=0).exclude(pk__in=voids_of_what_stood)
                     .order_by("occurred_at", "id").first())
            if since is not None:
                raise ValidationError(
                    f"Opening stock of {item} in {self.warehouse} stands at the start of "
                    f"{self.adjustment_date:%d-%m-%Y}, and {since.reference or since.movement_type} on "
                    f"{to_date(since.occurred_at):%d-%m-%Y} has taken stock off that shelf or changed its value "
                    "since, priced without it. Bring the opening stock in before anything leaves the shelf, or "
                    "post the difference as an adjustment dated today.")
        return moment

    def _post_ledger(self, lines, label):
        """
        Dr Inventory / Cr reason when stock is written up, and the other
        way round when it is written down.

        Each item's own inventory account is used, so an adjustment
        spanning two items with different accounts posts two pairs rather
        than netting them into one and losing which account moved.
        """
        by_account = {}
        for line in lines:
            account = inventory_account_for(line.item)
            by_account[account] = by_account.get(account, Decimal("0")) + line.value()

        rows = [
            (account, round_money(amount))
            for account, amount in by_account.items()
            if round_money(amount)
        ]
        if not rows:
            # A count that found exactly what the books said still posts
            # its movements-free self as a document; there is simply no
            # money to move, and an unbalanced empty entry is not a record.
            return None

        entry = JournalEntry.objects.create(
            date=self.adjustment_date, reference=self.number, memo=label[:255],
        )
        offset = Decimal("0")
        for account, amount in rows:
            if amount > 0:
                JournalLine.objects.create(
                    entry=entry, account=account, debit=amount, description=label[:255]
                )
            else:
                JournalLine.objects.create(
                    entry=entry, account=account, credit=-amount, description=label[:255]
                )
            offset += amount
        if offset > 0:
            JournalLine.objects.create(
                entry=entry, account=self.reason.account, credit=offset,
                description=label[:255],
            )
        else:
            JournalLine.objects.create(
                entry=entry, account=self.reason.account, debit=-offset,
                description=label[:255],
            )
        entry.post()
        return entry

    @serialised("posted", "voided_at")
    @takes_back
    def void(self, on_date=None, memo="", through=""):
        """
        Undo a posted adjustment: reverse the ledger entry and put the
        quantity back.

        Written in the same sitting as post(), because three of the last
        four defects found here were reverse paths that were never
        written.
        """
        if not self.posted:
            raise ValidationError("Only a posted adjustment can be voided.")
        if self.is_voided():
            raise ValidationError("This adjustment has already been voided.")
        if self.raised_by and through != self.raised_by:
            raise ValidationError(
                f"{self} was raised by a {self.raised_by}; undo it there, where the "
                "rules for undoing it are."
            )
        if self.from_standard_change:
            # Reversing the entry would put the ledger back and leave the
            # standard where it is, so the shelf would still be valued at
            # the new figure with no posting behind it. The way to undo a
            # standard is to set it back, which posts its own revaluation.
            raise ValidationError(
                "This adjustment records a change of standard cost, and the shelf is "
                "valued from the standard rather than from this entry. Set the "
                "standard back instead; that posts its own revaluation."
            )

        on_date = correction_date(on_date, getattr(self.journal_entry, "date", None),
                                  f"{self} is not voided on", "it was posted")
        occurred_at = timezone.now()
        label = memo or f"Void of stock adjustment {self.number}"
        lock_positions(
            (line.item, self.warehouse) for line in self.lines.select_related("item")
        )
        for line in self.lines.select_related("item", "uom"):
            line.reverse(self, occurred_at, label, on_date)
        if self.journal_entry_id:
            self.voided_entry = self.journal_entry.create_reversal(
                entry_date=on_date, memo=label
            )
        self.voided_at = occurred_at
        super().save(update_fields=["voided_entry", "voided_at", "updated_at"])
        return self.voided_entry

    def save(self, *args, **kwargs):
        previous = None
        if self.pk and not self._state.adding:
            previous = StockAdjustment.objects.filter(pk=self.pk).first()
            if previous is not None and previous.posted:
                raise ValidationError(
                    "Cannot modify a posted adjustment. Void it and raise another."
                )
        super().save(*args, **kwargs)
        self.withdraw_if_changed(previous)

    def delete(self, *args, **kwargs):
        # Posted, its movements and its entry stand; deleted, they stayed
        # with nothing left to say why (O205, the rest of O10).
        if self.pk and StockAdjustment.objects.filter(pk=self.pk, posted=True).exists():
            raise ValidationError("Cannot delete a posted adjustment. Void it and raise another.")
        super().delete(*args, **kwargs)


class StockAdjustmentLine(AuditModel):
    adjustment = models.ForeignKey(
        StockAdjustment, related_name="lines", on_delete=models.CASCADE
    )
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="adjustment_lines")
    uom = models.ForeignKey(
        "core.UnitOfMeasure", on_delete=models.PROTECT, related_name="+",
        help_text="The unit the quantity below is written in.",
    )
    quantity = models.DecimalField(
        max_digits=18, decimal_places=4,
        help_text="Signed: positive writes stock up, negative writes it down. "
                  "Zero on a line that only changes what the stock is worth.",
    )
    revaluation = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True,
        help_text="Value added to (or taken off) stock without moving any of it — "
                  "a change of standard cost, a write-down to net realisable "
                  "value. A line carries this or a quantity, not both.",
    )
    lot = models.ForeignKey(
        "Lot", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Which batch is being written up or down. Required when the item "
                  "is tracked.",
    )
    bin = models.ForeignKey(
        "StorageBin", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Which shelf the difference is on.",
    )
    # Eight places, as the movement it writes keeps (O695). At four, opening stock of 45 kg worth 195.50 could
    # not be brought in at what it is worth, 4.34444444 a kilo, and 1,000 kg worth 3,333.33 came in at 3.3333,
    # 3,333.30 on the shelf and in the books: the import read eight places and the line refused all past four.
    unit_cost = models.DecimalField(
        max_digits=24, decimal_places=RATE_PLACES, null=True, blank=True,
        help_text="What a stocking unit is worth for this adjustment. Left blank "
                  "it is taken from the weighted average when the line posts, and "
                  "frozen there.",
    )
    posted_value = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True, editable=False,
        help_text="Signed value this line moved, frozen when it posted: on a "
                  "write-down, exactly what the shelf gave up. The entry books it "
                  "to the cent and a void puts it back, rather than a four-place "
                  "rate multiplied by the quantity. Blank on lines posted before it "
                  "was kept, which read their rate.",
    )
    movement = models.ForeignKey(
        StockMovement, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        editable=False,
        help_text="The movement this line wrote, so voiding reverses exactly what "
                  "was written rather than recomputing it.",
    )
    reversal_movement = models.ForeignKey(
        StockMovement, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        editable=False,
    )
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            # A line does something or it is not a line: it moves
            # quantity, or it moves value, and a line carrying both would
            # be two adjustments wearing one row.
            models.CheckConstraint(
                check=(Q(quantity=0) & Q(revaluation__isnull=False) & ~Q(revaluation=0))
                | (~Q(quantity=0) & Q(revaluation__isnull=True)),
                name="adjustment_line_moves_quantity_or_value",
            ),
        ]

    def __str__(self):
        return f"{self.quantity} {self.uom} {self.item.sku}"

    def stock_quantity(self):
        """The signed quantity in the item's stocking unit."""
        return self.item.to_stock_quantity(self.quantity, self.uom)

    def value(self):
        """
        Signed value this line moves, at the cost frozen when it posted.

        Recomputing from today's average would give a different answer
        every time the average moved, and the ledger entry it is supposed
        to explain was written once.
        """
        if self.posted_value is not None:
            return self.posted_value.quantize(Decimal("0.01"))
        if self.revaluation is not None:
            return self.revaluation.quantize(Decimal("0.01"))
        if self.unit_cost is None:
            return Decimal("0")
        return (self.stock_quantity() * self.unit_cost).quantize(Decimal("0.01"))

    def priced(self, warehouse, quantity):
        """
        The rate this line moves `quantity` (in the stocking unit) at, and the money it books, as post() freezes
        them; refused as post() refuses them. Asked on its own too, by the approval of what an adjustment or a
        count is worth (g105), so the figure approved is the figure that would book, not a second sum of it.
        """
        item, unit_cost = self.item, self.unit_cost
        if quantity < 0:
            # An outbound movement is valued by the replay, so the ledger
            # entry has to use the same number or the two records of what
            # left the shelf disagree. Freezing it is what makes the entry
            # explainable a year later. What the replay will actually take
            # off, asked of the one place that knows: under FIFO the units
            # leaving may span layers bought at different prices, and an
            # average is then the wrong number in both directions.
            #
            # A total, kept as it is. A four-place rate multiplied back up
            # wrote 1,000 of 3,000 worth 10,000 off the books at 3,333.30
            # while the shelf gave up 3,333.33; the rate is for reading.
            taking = item.cost_of_removing(warehouse, -quantity, lot=self.lot)
            rate = (taking / -quantity).quantize(RATE)
            # Given a cost of its own, a write-down booked that while the
            # shelf gave up what it held them at, and the two parted (O3).
            # A different value is a revaluation, not a write-down. The rate
            # as it was given, at four places at least: the screens show four
            # (the stock valuation's Cost each), the line keeps eight (O695).
            if unit_cost is not None and unit_cost != rate.quantize(
                    Decimal(1).scaleb(min(-4, unit_cost.normalize().as_tuple().exponent))):
                raise ValidationError(
                    f"{-quantity} {item.uom} of {item} leave {warehouse} at what the shelf "
                    f"holds them at, {round_money(taking)} ({rate} each), not at {unit_cost}. Leave the "
                    "cost blank, or revalue the stock with a line of no quantity.")
            return rate, -taking
        standard_item = item.costing_method == "standard"
        if unit_cost is None and standard_item and quantity > 0:
            # A standard item is found at its standard, an empty shelf too: one answer, not "give a cost"
            # here and "leave it blank" there (the review of O323).
            unit_cost = item.standard_cost or Decimal("0")
            if not unit_cost:
                raise ValidationError(f"{item} is costed at standard and has none; set its standard first.")
            return unit_cost, to_paisa(quantity * unit_cost)
        if unit_cost is None:
            # At the shelf's average, as a total: what is held, shared over what is found, rounded once.
            # The four-place 3.3333 multiplied back up booked 3,000 found at 9,999.90 where the shelf's
            # 9,000 worth 30,000.00 says 10,000.00 (O328).
            held, worth = item._replay_valuation(warehouse)
            if quantity > 0 and (held <= 0 or worth <= 0):
                raise NoCostToTake(
                    f"There is no {item} at {warehouse} to take a cost from. "
                    "Give the line an explicit unit cost (Cost each, on the adjustment's line).",
                    item=item,
                )
            # The rate is for reading, at the places the line keeps.
            return ((worth / held).quantize(RATE) if held > 0 else Decimal("0"),
                    to_paisa(worth * quantity / held) if held > 0 else Decimal("0"))
        # A standard shelf reads quantity x standard: stock found at another cost would put that cost
        # on it (O323). As a write-down leaves at what the shelf holds, a write-up comes at the standard.
        standard = item.standard_cost or Decimal("0")
        if quantity > 0 and item.costing_method == "standard" and unit_cost != standard:
            raise ValidationError(
                f"{item} is costed at standard, so {quantity} {item.uom} found are worth its standard, "
                f"{standard} each, not {unit_cost}. Leave the cost blank, or give {standard}.")
        return unit_cost, to_paisa(quantity * unit_cost)

    def would_book(self, warehouse):
        """
        What posting this line at `warehouse` now would move, unsigned, for an approval to weigh (g105). A line
        post() would refuse weighs nothing here: post() refuses it there, approved or not.
        """
        if self.revaluation is not None:
            return abs(to_paisa(self.revaluation))
        try:
            return abs(self.priced(warehouse, self.stock_quantity())[1])
        except ValidationError:
            return Decimal("0")

    def post(self, adjustment, occurred_at, label):
        item = self.item
        if not item.track_inventory:
            raise ValidationError(
                f"{item} is not stocked, so there is no quantity to adjust."
            )
        item.check_uom(self.uom)

        if self.revaluation is not None:
            # A shelf holding stock is worth something (the review of O327): taken below nothing, 10 kg worth
            # -10.00 could not then give any of it up, every way out being refused for adding money.
            held, worth = item._replay_valuation(adjustment.warehouse)
            if held > 0 and worth + to_paisa(self.revaluation) < 0:
                raise ValidationError(
                    f"{format(held.normalize(), 'f')} {item.uom} of {item} at {adjustment.warehouse} are worth "
                    f"{round_money(worth)}; a revaluation of {to_paisa(self.revaluation)} would leave them worth "
                    "less than nothing. Write them off, or revalue them to nothing at most.")
            # Value with no quantity behind it, which is what
            # value_adjustment already means in the stock ledger.
            self.movement = StockMovement.objects.create(
                item=item, warehouse=adjustment.warehouse,
                movement_type=MovementType.ADJUSTMENT,
                uom=item.uom, lot=self.lot, bin=self.bin,
                quantity=Decimal("0"), value=to_paisa(self.revaluation),
                reference=adjustment.number, occurred_at=occurred_at, booked_on=adjustment.adjustment_date,
                notes=label,
            )
            self.posted_value = self.movement.value
            super().save(update_fields=["movement", "posted_value", "updated_at"])
            return self.movement

        quantity = self.stock_quantity()
        if quantity < 0:
            from .tracking import refuse_drawing_what_is_promised

            # What a backflushed run's creels hold is not written off from under it (O276).
            refuse_drawing_what_is_promised(self.lot, adjustment.warehouse, -quantity, action="be written off")
        self.unit_cost, self.posted_value = self.priced(adjustment.warehouse, quantity)
        on_hand = item.on_hand_at(adjustment.warehouse)
        if quantity < 0 and -quantity > on_hand and not adjustment.warehouse.allow_negative_stock:
            raise ValidationError(
                f"Only {shown_quantity(on_hand)} {item.uom} of {item} on hand at {adjustment.warehouse}; "
                f"cannot write off {shown_quantity(-quantity)}."
            )

        self.movement = StockMovement.objects.create(
            item=item,
            warehouse=adjustment.warehouse,
            movement_type=MovementType.ADJUSTMENT,
            uom=item.uom,
            lot=self.lot,
            bin=self.bin,
            quantity=quantity,
            # Both numbers are per stocking unit: the cost above came from
            # this ledger's own average, so the quantity has to match it.
            unit_cost=self.unit_cost,
            # The money the entry books for this line, to the paisa (O269).
            value=self.posted_value,
            reference=adjustment.number,
            occurred_at=occurred_at,
            booked_on=adjustment.adjustment_date,
            notes=label,
        )
        super().save(update_fields=["unit_cost", "posted_value", "movement", "updated_at"])
        return self.movement

    @takes_back
    def reverse(self, adjustment, occurred_at, label, booked_on):
        """
        Put back exactly what this line took, in quantity and in value.

        Quantity is the easy half. Value is not: the replay prices an
        outbound movement at the running weighted average, ignoring
        unit_cost, so undoing a write-up of 10 at 8 after the average has
        moved to 5.27 would take 52.73 off the shelf while the ledger
        reversal credits 80. The difference never clears.

        So the reversal moves the money the line moved, to the paisa: a
        movement's value is what the shelf sums, whatever the average says
        today, and it is what the reversed entry took (O269).
        """
        if self.movement_id is None:
            return None
        original = self.movement
        if original.quantity == 0:
            # A value-only line has no quantity to send back, so the whole
            # of it is the value. Falling through to the quantity path
            # negates a zero and writes a movement carrying nothing: the
            # ledger reversal lands, the shelf keeps the revaluation, and
            # the two disagree for good.
            self.reversal_movement = StockMovement.objects.create(
                item=self.item,
                warehouse=adjustment.warehouse,
                movement_type=MovementType.ADJUSTMENT,
                uom=self.item.uom, lot=self.lot, bin=self.bin,
                quantity=Decimal("0"),
                value=-original.value,
                adjusts=original.adjusts,
                reference=adjustment.number,
                occurred_at=occurred_at,
                booked_on=booked_on,
                notes=label,
            )
            super().save(update_fields=["reversal_movement", "updated_at"])
            return self.reversal_movement

        # What the line moved, as it was booked: its movement's money, which
        # is what the entry this void reverses took (O269). The reversal
        # moves exactly that back, so the shelf and the ledger come back
        # together whatever the average has done since; there is no residue
        # left to carry.
        moved_value = original.value
        quantity = -original.quantity
        unit_cost = (-moved_value / quantity).quantize(Decimal("0.00000001"))
        if quantity < 0:
            on_hand = self.item.on_hand_at(adjustment.warehouse)
            if -quantity > on_hand and not adjustment.warehouse.allow_negative_stock:
                raise ValidationError(
                    f"Only {shown_quantity(on_hand)} {self.item.uom} of {self.item} remains at "
                    f"{adjustment.warehouse}; voiding this adjustment would take "
                    f"back {shown_quantity(-quantity)}."
                )
            from .tracking import refuse_drawing_what_is_promised

            # Taking back what it put on: not from under a run's creels (O276).
            refuse_drawing_what_is_promised(self.lot, adjustment.warehouse, -quantity, action="be taken back")

        self.reversal_movement = StockMovement.objects.create(
            item=self.item,
            warehouse=adjustment.warehouse,
            movement_type=MovementType.ADJUSTMENT,
            uom=self.item.uom,
            lot=self.lot,
            bin=self.bin,
            quantity=quantity,
            unit_cost=unit_cost,
            value=-moved_value,
            reference=adjustment.number,
            occurred_at=occurred_at,
            booked_on=booked_on,
            notes=label,
        )
        super().save(update_fields=["reversal_movement", "updated_at"])
        return self.reversal_movement

    def locked_before_it(self):
        """The adjustments it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        from apps.core.models import documents_it_answers_to

        return documents_it_answers_to(self, "adjustment")

    @transaction.atomic
    def save(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        # Shared rule B (O124): the adjustment it leaves and the one it joins, both held.
        answer_to_its_document(
            self, "adjustment", "Cannot modify a line on a posted adjustment. Void it and raise another.")
        if self.uom_id is None and self.item_id:
            self.uom = self.item.uom
        if self.item_id and self.uom_id:
            self.item.check_uom(self.uom)
        held = [document.pk for document in self.locked_before_it()]
        super().save(*args, **kwargs)
        withdraw_from(StockAdjustment, held)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        answer_to_its_document(
            self, "adjustment", "Cannot delete a line on a posted adjustment. Void it and raise another.")
        held = [document.pk for document in self.locked_before_it()]
        super().delete(*args, **kwargs)
        withdraw_from(StockAdjustment, held)


class StockCount(ApprovedAboveALimit, AuditModel):
    """
    A sheet of what was actually found on the shelf.

    Counting and adjusting are deliberately separate. A count is
    evidence — somebody walked the aisle on a date and wrote numbers
    down — and the adjustment is the accounting consequence of it. Fold
    them into one document and the evidence is lost the moment the
    consequence is voided.

    The system quantity is frozen onto each line when the line is
    written, not read again at posting time. If something shipped
    between the walk and the posting, the variance on the sheet is no
    longer the variance in the system, and writing the shelf down by it
    would write off stock that legitimately left.
    """

    number = models.CharField(max_length=32, blank=True)
    count_date = models.DateField()
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="counts")
    reason = models.ForeignKey(
        AdjustmentReason, on_delete=models.PROTECT, related_name="counts",
        help_text="Where the variance posts. A count that finds less than the books "
                  "said is normally shrinkage.",
    )
    memo = models.CharField(max_length=255, blank=True)
    counted_by = models.CharField(max_length=255, blank=True)
    whole_warehouse = models.BooleanField(
        default=False,
        help_text="A sheet of everything the warehouse holds: it posts only once every place the books hold "
                  "stock is on it, or with what nobody counted taken as found nil (O732). Unticked, it counts "
                  "only what is on it.")
    frozen_at = models.DateTimeField(
        null=True, blank=True, editable=False,
        help_text="Set while the warehouse is frozen for this count: nothing moves in or out of it until the "
                  "count posts or the freeze is released.")
    cycle_items = models.ManyToManyField(
        Item, blank=True, related_name="+", editable=False,
        help_text="A cycle count: the items it was raised for, due under the classification in force "
                  "(classification.start_cycle_count). Like a whole-warehouse sheet, it posts only once each is "
                  "counted, or with what nobody counted taken as found nil.")
    posted = models.BooleanField(default=False)
    posted_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-count_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["number"], condition=~Q(number=""), name="stock_count_number_unique"
            ),
        ]

    def __str__(self):
        return self.number or f"Draft count {self.pk}"

    def worth_now(self):
        """Each difference as the adjustment posting would book it (post() raises exactly these lines)."""
        worth = Decimal("0")
        for line in self.lines.select_related("item__uom", "lot", "bin"):
            variance = line.variance()
            if variance:
                worth += StockAdjustmentLine(item=line.item, uom=line.item.uom, lot=line.lot, bin=line.bin,
                                             quantity=variance).would_book(self.warehouse)
        return worth

    def adjustment(self):
        """The adjustment this count raised, if it raised one."""
        return self.adjustments.first()

    def raised_for(self):
        """A cycle count's items, by key; empty for any other sheet."""
        if self.pk is None or self.whole_warehouse:
            return set()
        return set(self.cycle_items.values_list("pk", flat=True))

    def must_count_all(self):
        """Posts only once all it covers is counted: a whole warehouse, or the items a cycle count was raised for."""
        return self.whole_warehouse or bool(self.raised_for())

    def sheet(self):
        """
        Every place the books hold stock in the warehouse, each saying whether a line of this sheet counts it; a
        cycle count's, only the items it was raised for.
        """
        lines = list(self.lines.select_related("bin"))
        positions = stock_positions(self.warehouse)
        wanted = self.raised_for()
        if wanted:
            positions = [position for position in positions if position["item"] in wanted]
        return [{**position, "counted": any(_covers(line, position) for line in lines)} for position in positions]

    def uncounted(self):
        """What the books hold in the warehouse that no line of this sheet counted (O732)."""
        return [row for row in self.sheet() if not row["counted"]]

    @serialised("posted", "frozen_at")
    def freeze(self):
        """
        Hold the warehouse still while it is counted: nothing moves in or out but this count's own differences.
        Its reverse is release(); posting ends it, and so does deleting the draft.
        """
        if self.posted:
            raise ValidationError("A posted count holds nothing.")
        if self.frozen_at is not None:
            raise ValidationError(f"{self.warehouse} is already frozen for {self}.")
        other = frozen_by(self.warehouse_id)
        if other is not None:
            raise ValidationError(f"{self.warehouse} is already frozen for {other}; post or release that first.")
        # Every shelf of the warehouse held as the freeze lands: a writer already past its question waits, and
        # one after it reads the freeze (each writer holds its shelf before it writes, lock_positions).
        items = Item.objects.filter(pk__in=StockMovement.objects.filter(warehouse=self.warehouse)
                                    .values("item")).order_by("pk")
        lock_positions((item, self.warehouse) for item in items)
        self.frozen_at = timezone.now()
        super().save(update_fields=["frozen_at", "updated_at"])

    @serialised("posted", "frozen_at")
    def release(self):
        """The freeze's reverse: stock moves again, and the count carries on unfrozen."""
        if self.frozen_at is None:
            raise ValidationError(f"{self} holds no freeze.")
        if self.posted:
            raise ValidationError("A posted count holds nothing.")
        self.frozen_at = None
        super().save(update_fields=["frozen_at", "updated_at"])

    def count_the_rest_as_nil(self):
        """What nobody counted on a whole-warehouse sheet, put on it as found nil, its books read now."""
        moment = timezone.now()
        for row in self.uncounted():
            item = Item.objects.get(pk=row["item"])
            lot = item.lots.get(pk=row["lot"]) if row["lot"] else None
            storage_bin = self.warehouse.bins.get(pk=row["bin"]) if row["bin"] else None
            StockCountLine.objects.create(
                count=self, item=item, uom=item.uom, lot=lot, bin=storage_bin, counted_quantity=Decimal("0"),
                counted_at=moment, notes="Not counted: posted as found nil",
                system_quantity=_system_quantity(item, self.warehouse, lot, storage_bin, at=moment))

    @serialised("posted")
    def add(self, item, counted, uom=None, lot=None, storage_bin=None, at=None):
        """
        Put an item on the sheet, freezing what the system said at the
        moment it was counted: now, or `at`, a scan's own time when it was
        made with no network and sent later (O683).

        Freezing here rather than at posting time is the whole point of
        the document: the sheet records a moment, and the moment is when
        somebody looked.
        """
        if self.posted:
            raise ValidationError("Cannot add to a posted count.")
        uom = uom or item.uom
        item.check_uom(uom)
        if item.tracking != "none" and lot is None:
            raise ValidationError(
                f"{item} is tracked; say which batch was counted."
            )
        moment = counted_when(self, at)
        return StockCountLine.objects.create(
            count=self, item=item, uom=uom, lot=lot, bin=storage_bin,
            counted_quantity=Decimal(counted), counted_at=moment,
            system_quantity=_system_quantity(item, self.warehouse, lot, storage_bin, at=moment),
        )

    @serialised("posted", "approved_at", "frozen_at")
    def post(self, memo="", uncounted_as_nil=False):
        """
        Turn the variances into one adjustment and post it.

        A count that agrees with the books posts nothing and is still a
        posted count: the evidence that somebody looked and found no
        difference is worth as much as the evidence that they did.

        A whole-warehouse sheet posts only once everything the books hold there is on it (O732): an item nobody
        counted was never listed or adjusted, and the books kept stock the shelf had lost. `uncounted_as_nil`
        says what was not counted was not found, and writes it off.
        """
        if self.posted:
            raise ValidationError("This count is already posted.")
        if self.must_count_all():
            if self.frozen_at is None:
                # Read with the shelves still, or what moves between this question and the post is not asked.
                held = Item.objects.filter(pk__in=StockMovement.objects.filter(warehouse=self.warehouse).values("item"))
                if not self.whole_warehouse:
                    held = held.filter(pk__in=self.raised_for())
                lock_positions((item, self.warehouse) for item in held.order_by("pk"))
            missing = self.uncounted()
            if missing and not uncounted_as_nil:
                items = Item.objects.in_bulk({row["item"] for row in missing})
                names = ", ".join(str(items[row["item"]]) for row in missing[:3])
                raise ValidationError(
                    f"{len(missing)} place{'s' if len(missing) != 1 else ''} the books hold stock in "
                    f"{self.warehouse} {'are' if len(missing) != 1 else 'is'} not on this sheet ({names}"
                    f"{', ...' if len(missing) > 3 else ''}). Count {'them' if len(missing) != 1 else 'it'}, or post "
                    "with what was not counted taken as found nil.")
            if missing:
                self.count_the_rest_as_nil()
        token = _POSTING_COUNT.set(self.pk)
        try:
            return self._post(memo)
        finally:
            _POSTING_COUNT.reset(token)

    def _post(self, memo):
        lines = list(self.lines.select_related("item", "uom"))
        if not lines:
            raise ValidationError("Cannot post a count with no lines.")

        self.count_date = to_date(self.count_date)
        if not self.number:
            self.number = DocumentSequence.next_for(
                "inventory.count", self.count_date,
                name="Stock Counts", prefix="CNT-",
            )

        # Asked again here for a sheet written before it was asked as lines
        # were added: the whole warehouse at eight and its only bin at eight
        # wrote the two short off twice, and the books read six.
        for line in lines:
            _refuse_counting_twice(line, lines)

        # The shelves held before they are read: asked first, a movement landing between the question and
        # adjustment.post()'s lock passed the stale check and the count posted over it (O252).
        lock_positions((line.item, self.warehouse) for line in lines)
        # Asked of the moment each line was counted (O683): stock moved since was not on the shelf the counter saw,
        # and the difference found then is the difference now, so a polymer count posts while production draws on
        # it. What changes the books as they stood at that moment, recorded since, makes the difference another.
        stale = [
            line for line in lines if line.current_system_quantity() != line.system_quantity
        ]
        if stale:
            names = ", ".join(str(line.item) for line in stale[:3])
            raise ValidationError(
                f"Stock was recorded as moving before these lines were counted, after they were written ({names}). "
                "The difference on them is no longer the difference in the system; recount those lines."
            )
        # The sheet is approved, not the adjustment it raises (g105): asked as it posts, its shelves held.
        self.refuse_unapproved()

        variances = [line for line in lines if line.variance()]
        adjustment = None
        if variances:
            adjustment = StockAdjustment.objects.create(
                adjustment_date=self.count_date,
                warehouse=self.warehouse,
                reason=self.reason,
                memo=memo or self.memo or f"Stock count {self.number}",
                count=self,
            )
            for line in variances:
                StockAdjustmentLine.objects.create(
                    adjustment=adjustment,
                    item=line.item,
                    uom=line.item.uom,
                    lot=line.lot,
                    bin=line.bin,
                    quantity=line.variance(),
                    notes=(
                        f"Counted {line.counted_quantity} {line.uom}, "
                        f"books said {line.system_quantity} {line.item.uom}"
                    ),
                )
            try:
                adjustment.post()
            except NoCostToTake as refused:
                # O268: a count carries no cost, so the adjustment's own words ("Cost each, on the adjustment's
                # line") pointed at a line nobody can reach from the sheet.
                raise ValidationError(
                    f"The count found {refused.item} at {self.warehouse}, where there is none to take a cost from, "
                    "and a count carries no cost. Take that line off this sheet and count it in on a stock "
                    "adjustment, giving its cost each there.") from refused

        self.posted = True
        self.posted_at = timezone.now()
        # Posted, it holds the warehouse no longer: frozen_at stays, the record of when it was held from.
        super().save(update_fields=["number", "count_date", "posted", "posted_at", "updated_at"])
        return adjustment

    def save(self, *args, **kwargs):
        previous = None
        if self.pk and not self._state.adding:
            previous = StockCount.objects.filter(pk=self.pk).first()
            if previous is not None and previous.posted:
                raise ValidationError(
                    "Cannot modify a posted count. The sheet is the evidence; void the "
                    "adjustment it raised if the numbers were wrong."
                )
            if (previous is not None and previous.frozen_at is not None
                    and previous.warehouse_id != self.warehouse_id):
                raise ValidationError({"warehouse": f"{previous.warehouse} is frozen for this count; release the "
                                                    "freeze before counting another warehouse."})
        super().save(*args, **kwargs)
        self.withdraw_if_changed(previous)

    def delete(self, *args, **kwargs):
        # A posted sheet is the evidence of what was on the shelf, even with
        # no difference to adjust (O205).
        if self.pk and StockCount.objects.filter(pk=self.pk, posted=True).exists():
            raise ValidationError(
                "Cannot delete a posted count. The sheet is the evidence; void the "
                "adjustment it raised if the numbers were wrong.")
        super().delete(*args, **kwargs)


class StockCountLine(AuditModel):
    count = models.ForeignKey(StockCount, related_name="lines", on_delete=models.CASCADE)
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="count_lines")
    uom = models.ForeignKey(
        "core.UnitOfMeasure", on_delete=models.PROTECT, related_name="+",
        help_text="The unit the counter counted in — cases on the pallet, "
                  "eaches on the shelf.",
    )
    lot = models.ForeignKey(
        "Lot", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Which batch was counted. Required when the item is tracked: a "
                  "shortfall that cannot say which batch is missing is not a "
                  "traceable count.",
    )
    bin = models.ForeignKey(
        "StorageBin", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Which shelf was counted. A sheet that counts a whole warehouse "
                  "names no bin; one that counts an aisle names each.",
    )
    counted_quantity = models.DecimalField(
        max_digits=18, decimal_places=4, help_text="What was found, in `uom`."
    )
    system_quantity = models.DecimalField(
        max_digits=18, decimal_places=4, editable=False,
        help_text="What the books said when this line was written, in the item's "
                  "stocking unit. Frozen: re-reading it at posting time would hide "
                  "anything that moved in between.",
    )
    counted_at = models.DateTimeField(
        null=True, blank=True, editable=False,
        help_text="When the place was looked at: the books are read as they stood then (O683). A scan made with no "
                  "network keeps its own time. Empty on a line written before it was kept, read as when it was "
                  "written.")
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            # Two constraints, because a NULL lot is distinct from every
            # other NULL as far as an index is concerned: one line per
            # item for untracked stock, one per batch for tracked.
            # A NULL is distinct from every other NULL as far as an index
            # is concerned, so each combination of what may be absent needs
            # its own partial constraint.
            models.UniqueConstraint(
                fields=["count", "item"],
                condition=Q(lot__isnull=True, bin__isnull=True),
                name="one_count_line_per_untracked_item",
            ),
            models.UniqueConstraint(
                fields=["count", "item", "lot"],
                condition=Q(lot__isnull=False, bin__isnull=True),
                name="one_count_line_per_item_lot",
            ),
            models.UniqueConstraint(
                fields=["count", "item", "bin"],
                condition=Q(lot__isnull=True, bin__isnull=False),
                name="one_count_line_per_item_bin",
            ),
            models.UniqueConstraint(
                fields=["count", "item", "lot", "bin"],
                condition=Q(lot__isnull=False, bin__isnull=False),
                name="one_count_line_per_item_lot_bin",
            ),
            models.CheckConstraint(
                check=Q(counted_quantity__gte=0), name="count_line_quantity_not_negative"
            ),
        ]

    def __str__(self):
        return f"{self.item.sku}: counted {self.counted_quantity} {self.uom}"

    def counted_in_stock_units(self):
        return self.item.to_stock_quantity(self.counted_quantity, self.uom)

    def moment(self):
        """When this line's place was looked at."""
        return self.counted_at or self.created_at

    def current_system_quantity(self):
        """What the books now say stood, at the moment it was counted, in whatever this line counted."""
        return _system_quantity(self.item, self.count.warehouse, self.lot, self.bin, at=self.moment())

    def refuse_a_later_look(self, at):
        """
        A second scan of the same place at `at` adds to what the first one found only if nothing moved there in
        between: a bin counted to ten, five issued out of it, and five more scanned there counted fifteen against
        books read before the issue.
        """
        first, then = sorted((self.moment(), at))
        if _slice(self.item, self.count.warehouse, self.lot, self.bin, since=first, until=then).exists():
            where = f" in {self.bin}" if self.bin_id else ""
            raise ValidationError(
                f"{self.item} moved{where} between two scans of it ({timezone.localtime(first):%H:%M} and "
                f"{timezone.localtime(then):%H:%M}): what each found was a different shelf. Take the line off and "
                "count the place again from the start.")

    def variance(self):
        """
        Found minus expected, in the item's stocking unit.

        Positive means the shelf holds more than the books do.
        """
        return self.counted_in_stock_units() - self.system_quantity

    def locked_before_it(self):
        """The counts it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        from apps.core.models import documents_it_answers_to

        return documents_it_answers_to(self, "count")

    @transaction.atomic
    def save(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        # Shared rule B (O124): the count it leaves and the one it joins, both held.
        answer_to_its_document(self, "count", "Cannot modify a line on a posted count.")
        if self.count_id and self.item_id:
            _refuse_counting_twice(self, StockCountLine.objects.filter(
                count_id=self.count_id, item_id=self.item_id).select_related("bin", "item"))
        if self.uom_id is None and self.item_id:
            self.uom = self.item.uom
        if self.item_id and self.uom_id:
            self.item.check_uom(self.uom)
        held = [document.pk for document in self.locked_before_it()]
        super().save(*args, **kwargs)
        withdraw_from(StockCount, held)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        answer_to_its_document(self, "count", "Cannot delete a line on a posted count.")
        held = [document.pk for document in self.locked_before_it()]
        super().delete(*args, **kwargs)
        withdraw_from(StockCount, held)
