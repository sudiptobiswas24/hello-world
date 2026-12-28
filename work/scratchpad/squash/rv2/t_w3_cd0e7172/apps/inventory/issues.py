"""
General store issues and the internal indents they fill (O735).

Until these, stock left stores for a work order, a maintenance job or a write-down only. Loom oil, thread,
spares with no job and stationery went out as write-downs: shrinkage, with no department, cost centre, machine
or person who took them, so a shed's consumption read as loss and a cost centre's spend never saw it.

Three documents:

- An indent is a department's request slip: what it wants from stores, approved before anything leaves. It is
  filled from stock in part or in full; what the shelf cannot cover is passed to a purchase requisition. That
  hand-off is purchasing's (purchasing may depend on inventory, never the other way round): the requisition
  line points at the indent line it covers, and this module knows nothing of it.
- An issue takes stock off the shelf at what the shelf holds it at (cost_of_removing) and books it to an
  expense account under the cost centre that consumed it: Dr expense [cost centre] / Cr inventory.
- A return reverses issue lines, never more than was issued less what has come back already, at the money the
  issue booked for them, not at today's average: the shelf gets back exactly what it gave up, and the cost
  centre is credited exactly what it was charged. It is the issue's reverse; a return made in error is
  corrected by issuing again.

What an indent has had issued is derived from the posted issues and returns, never stored.
"""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.accounting.models import AccountType, JournalEntry, JournalLine
from apps.core.models import (AuditModel, DocumentSequence, correction_date, lock_rows, serialised, takes_back,
                              to_date)

from .adjustments import ApprovedAboveALimit, withdraw_from
from .costing import to_paisa
from .locking import lock_positions
from .models import Item, MovementType, StockMovement, Warehouse
from .valuation import inventory_account_for

ZERO = Decimal("0")
RATE = Decimal("0.00000001")


def fmt(quantity):
    """A quantity as a sentence shows it: PostgreSQL sums at the column's scale (100.0000)."""
    return format((quantity + 0).normalize(), "f")


def refuse_unless_an_expense(account):
    """A store issue is consumption: its other side is an expense, never a control, money or income account."""
    if account is not None and account.account_type != AccountType.EXPENSE:
        raise ValidationError({"expense_account": (
            f"{account.code} is not an expense account. What a department consumes from stores is an expense "
            "of the cost centre that consumed it: choose an expense account.")})


def refuse_a_switched_off_centre(centre):
    if centre is not None and not centre.is_active:
        raise ValidationError({"cost_centre": f"{centre} is switched off; it takes no new issue."})


class IndentStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    APPROVED = "approved", "Approved"
    CLOSED = "closed", "Closed"
    CANCELLED = "cancelled", "Cancelled"


class Indent(AuditModel):
    """
    A department's request slip to stores. Its lines change only while it is a draft: what is approved is what
    may be issued (the approve-then-add-a-line hole, mistake 5). Approval is withdrawn back to a draft only while
    nothing has been issued against it; once something has, the rest is closed instead.
    """

    CLOSED_STATES = (IndentStatus.APPROVED, IndentStatus.CLOSED, IndentStatus.CANCELLED)

    number = models.CharField(max_length=32, blank=True, editable=False)
    indent_date = models.DateField()
    department = models.ForeignKey("hr.Department", on_delete=models.PROTECT, related_name="indents")
    cost_centre = models.ForeignKey(
        "accounting.CostCentre", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Who bears the cost. Blank takes the department's when saved, and the issue keeps its own.")
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="indents",
                                  help_text="The store asked.")
    expense_account = models.ForeignKey(
        "accounting.Account", on_delete=models.PROTECT, related_name="+",
        help_text="What the consumption is: stores and spares, lubricants, stationery. Carried to its issues.")
    requested_by = models.ForeignKey("hr.Employee", null=True, blank=True, on_delete=models.PROTECT,
                                     related_name="indents")
    machine = models.CharField(max_length=32, blank=True,
                               help_text="The machine it is for, by its code, where it is for one.")
    needed_by = models.DateField(null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=16, choices=IndentStatus.choices, default=IndentStatus.DRAFT,
                              editable=False)
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+", editable=False)
    approved_at = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        ordering = ["-indent_date", "-id"]
        constraints = [models.UniqueConstraint(fields=["number"], condition=~Q(number=""),
                                               name="indent_number_unique")]
        permissions = [("approve_indent", "Can approve a department's indent on stores")]

    def __str__(self):
        return self.number or f"Draft indent {self.pk}"

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding and "update_fields" not in kwargs:
            before = Indent.objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if before not in (None, IndentStatus.DRAFT):
                raise ValidationError(f"{self} is {before}; an indent changes only while it is a draft.")
        if self.cost_centre_id is None and self.department_id:
            self.cost_centre = self.department.centre
        refuse_unless_an_expense(self.expense_account if self.expense_account_id else None)
        refuse_a_switched_off_centre(self.cost_centre)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if Indent.objects.filter(pk=self.pk).exclude(status=IndentStatus.DRAFT).exists():
            raise ValidationError(f"{self} has been approved; cancel or close it instead.")
        super().delete(*args, **kwargs)

    def issued_anything(self):
        return StoreIssueLine.objects.filter(indent_line__indent=self, issue__posted=True).exists()

    def raised_by(self):
        """Who wrote it or its lines, and the person it asks for: nobody approves their own request (O754)."""
        from apps.core.approvals import authors

        found = authors(self, "lines")
        if self.requested_by_id and self.requested_by.user_id:
            found.add(self.requested_by.user_id)
        return found

    @serialised("status")
    def approve(self, by):
        from apps.core.approvals import check_not_raised_by

        if self.status != IndentStatus.DRAFT:
            raise ValidationError(f"{self} is {self.get_status_display().lower()}; only a draft is approved.")
        if by is None or not by.has_perm("inventory.approve_indent"):
            raise ValidationError("Approving an indent takes the right to approve indents.")
        # The one rule core keeps for every approval (apps/core/approvals.py), as purchasing's requisition asks it.
        check_not_raised_by(by, self.raised_by(), self)
        if not self.lines.exists():
            raise ValidationError("An indent with no lines asks for nothing.")
        if not self.number:
            self.number = DocumentSequence.next_for("inventory.indent", self.indent_date, name="Indents",
                                                    prefix="IND-")
        self.status, self.approved_by, self.approved_at = IndentStatus.APPROVED, by, timezone.now()
        super().save(update_fields=["number", "status", "approved_by", "approved_at", "updated_at"])

    @serialised("status")
    def withdraw(self):
        """Approval's reverse: back to a draft, while nothing has left stores against it."""
        if self.status != IndentStatus.APPROVED:
            raise ValidationError(f"{self} is not approved.")
        if self.issued_anything():
            raise ValidationError(f"Stock has been issued against {self}; close it instead of withdrawing it.")
        self.status, self.approved_by, self.approved_at = IndentStatus.DRAFT, None, None
        super().save(update_fields=["status", "approved_by", "approved_at", "updated_at"])

    @serialised("status")
    def close(self):
        """Nothing more is issued against it: what was issued stands, the rest is no longer wanted."""
        if self.status != IndentStatus.APPROVED:
            raise ValidationError(f"{self} is {self.get_status_display().lower()}; only an approved indent closes.")
        self.status = IndentStatus.CLOSED
        super().save(update_fields=["status", "updated_at"])

    @serialised("status")
    def cancel(self):
        if self.status not in (IndentStatus.DRAFT, IndentStatus.APPROVED):
            raise ValidationError(f"{self} is already {self.get_status_display().lower()}.")
        if self.issued_anything():
            raise ValidationError(f"Stock has been issued against {self}; close it instead, so what left "
                                  "stores stays answered for.")
        self.status = IndentStatus.CANCELLED
        super().save(update_fields=["status", "updated_at"])

    @serialised("status")
    def reopen(self):
        """Closing's reverse: issues may be made against it again."""
        if self.status != IndentStatus.CLOSED:
            raise ValidationError(f"{self} is not closed.")
        self.status = IndentStatus.APPROVED
        super().save(update_fields=["status", "updated_at"])


class IndentLine(AuditModel):
    indent = models.ForeignKey(Indent, related_name="lines", on_delete=models.CASCADE)
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="indent_lines")
    uom = models.ForeignKey("core.UnitOfMeasure", on_delete=models.PROTECT, related_name="+",
                            help_text="The unit the quantity is asked in. Blank takes the item's.")
    quantity = models.DecimalField(max_digits=18, decimal_places=4)
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [models.CheckConstraint(check=Q(quantity__gt=0), name="indent_line_quantity_positive")]

    def __str__(self):
        return f"{fmt(self.quantity)} {self.uom} {self.item.sku}"

    def asked(self):
        """What was asked, in the item's stocking unit."""
        return self.item.to_stock_quantity(self.quantity, self.uom)

    def issued(self):
        """What has left stores against it, less what has come back: posted issues and returns, replayed."""
        out = StoreIssueLine.objects.filter(indent_line=self, issue__posted=True).aggregate(
            total=Sum("stock_quantity"))["total"] or ZERO
        back = StoreReturnLine.objects.filter(issue_line__indent_line=self, store_return__posted=True).aggregate(
            total=Sum("quantity"))["total"] or ZERO
        # At the column's four places, whichever database summed it (SQLite sums 7.0000 to 7).
        return (out - back).quantize(Decimal("0.0001"))

    def outstanding(self):
        return max(self.asked() - self.issued(), ZERO)

    def locked_before_it(self):
        from apps.core.models import documents_it_answers_to

        return documents_it_answers_to(self, "indent")

    @transaction.atomic
    def save(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        answer_to_its_document(self, "indent", "An indent's lines change only while it is a draft.")
        if self.uom_id is None and self.item_id:
            self.uom = self.item.uom
        if not self.item.track_inventory:
            raise ValidationError({"item": f"{self.item} is not stocked; stores cannot issue it."})
        self.item.check_uom(self.uom)
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        answer_to_its_document(self, "indent", "An indent's lines change only while it is a draft.")
        super().delete(*args, **kwargs)


class StoreIssue(ApprovedAboveALimit, AuditModel):
    """
    Stock handed over the counter to a department, for consumption. Posted is immutable; what comes back is a
    return against it (StoreReturn), at what this booked.

    An issue filling an approved indent answers to the indent: somebody else approved what it takes. One with no
    indent takes stock off the books on the issuer's word alone, to an expense account of their choosing, so it
    is held to what a write-off is held to (the review of O735): posted only by somebody who may write stock off,
    and above the company's limit approved first by somebody other than whoever wrote it (g105).
    """

    # The header fields an approval read: a change to any takes it away.
    APPROVED_AS = ("warehouse_id", "expense_account_id", "cost_centre_id", "indent_id")

    number = models.CharField(max_length=32, blank=True, editable=False)
    issue_date = models.DateField()
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="store_issues")
    indent = models.ForeignKey(Indent, null=True, blank=True, on_delete=models.PROTECT, related_name="issues",
                               help_text="The approved indent it fills, where it fills one.")
    department = models.ForeignKey("hr.Department", on_delete=models.PROTECT, related_name="store_issues")
    cost_centre = models.ForeignKey("accounting.CostCentre", null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="+",
                                    help_text="Filling an indent, the indent's, blank included; on an issue of "
                                              "its own, blank takes the department's.")
    expense_account = models.ForeignKey("accounting.Account", on_delete=models.PROTECT, related_name="+")
    machine = models.CharField(max_length=32, blank=True)
    receiver = models.ForeignKey("hr.Employee", on_delete=models.PROTECT, related_name="store_issues",
                                 help_text="Who took it over the counter.")
    memo = models.CharField(max_length=255, blank=True)
    posted = models.BooleanField(default=False, editable=False)
    posted_at = models.DateTimeField(null=True, blank=True, editable=False)
    journal_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
                                      related_name="+", editable=False)

    class Meta:
        ordering = ["-issue_date", "-id"]
        constraints = [models.UniqueConstraint(fields=["number"], condition=~Q(number=""),
                                               name="store_issue_number_unique")]

    def __str__(self):
        return self.number or f"Draft issue {self.pk}"

    def follows_its_source(self):
        # An approved indent is its approval, and it is held to what that approved (held_to_its_indent).
        return bool(self.indent_id)

    # What an indent's approver read of the header, and what an issue filling it is therefore held to.
    HELD_TO_THE_INDENT = (("warehouse", "store"), ("department", "department"), ("cost_centre", "cost centre"),
                          ("expense_account", "expense account"))

    def held_to_its_indent(self, indent):
        """
        An issue filling an indent posts on the indent's approval (follows_its_source), so it takes what the
        indent approved, no more: its store, department, cost centre and expense account. Asked when it is saved,
        beside the field, and again when it posts, against the indent as it then stands: an indent withdrawn,
        changed and approved again since leaves an earlier draft charging what nobody approved (the review of
        the 24 December drive: an issue recharged from 5400 to 5300 and a line added posted with no approval).
        """
        wrong = {}
        for field, label in self.HELD_TO_THE_INDENT:
            if getattr(self, f"{field}_id") != getattr(indent, f"{field}_id"):
                approved = getattr(indent, field)
                wrong[field] = (f"{indent} approved {approved if approved is not None else 'none'} as its {label}; "
                                "an issue filling it takes that. Anything else is an issue of its own.")
        if wrong:
            raise ValidationError(wrong)

    def worth_now(self):
        """What posting it now would take off the shelf, as post() books it (StoreIssueLine.taking)."""
        total = ZERO
        for line in self.lines.select_related("item", "uom", "lot"):
            try:
                total += line.taking(self)[1]
            except ValidationError:
                pass  # post() refuses the line there, approved or not
        return total

    def save(self, *args, **kwargs):
        previous = None
        if self.pk and not self._state.adding:
            previous = StoreIssue.objects.filter(pk=self.pk).first()
        if previous is not None and "update_fields" not in kwargs:
            if previous.posted:
                raise ValidationError("A posted issue does not change; return what came back against it.")
        if self.indent_id:
            for field in ("department_id", "expense_account_id", "cost_centre_id", "warehouse_id"):
                if getattr(self, field) is None:
                    setattr(self, field, getattr(self.indent, field))
            if not self.machine:
                self.machine = self.indent.machine
        # The department's centre only with no indent: one filling an indent takes the indent's, blank included.
        if self.cost_centre_id is None and self.department_id and not self.indent_id:
            self.cost_centre = self.department.centre
        if self.indent_id and "update_fields" not in kwargs:
            self.held_to_its_indent(Indent.objects.get(pk=self.indent_id))
        refuse_unless_an_expense(self.expense_account if self.expense_account_id else None)
        refuse_a_switched_off_centre(self.cost_centre)
        super().save(*args, **kwargs)
        if "update_fields" not in kwargs:
            self.withdraw_if_changed(previous)

    def delete(self, *args, **kwargs):
        if StoreIssue.objects.filter(pk=self.pk, posted=True).exists():
            raise ValidationError("A posted issue is not deleted; return what came back against it.")
        super().delete(*args, **kwargs)

    @classmethod
    @transaction.atomic
    def from_indent(cls, indent, receiver, issue_date=None):
        """
        A draft issue for what is still wanted on an approved indent, as far as the shelf covers it: each line
        at the lesser of what is outstanding and what is on hand. What the shelf cannot cover is purchasing's
        to pass on to a requisition. Posting asks the shelf again.
        """
        lock_rows(indent)
        if indent.status != IndentStatus.APPROVED:
            raise ValidationError(f"{indent} is {indent.get_status_display().lower()}; stores fill an approved "
                                  "indent.")
        lines = []
        for line in indent.lines.select_related("item"):
            on_hand = line.item.on_hand_at(indent.warehouse)
            wanted = min(line.outstanding(), max(on_hand, ZERO))
            if wanted > 0:
                lines.append((line, wanted))
        if not lines:
            raise ValidationError(f"Nothing on {indent} can be filled from {indent.warehouse}: either all of it "
                                  "is issued or none of it is on the shelf.")
        issue = cls.objects.create(issue_date=to_date(issue_date or timezone.localdate()), indent=indent,
                                   receiver=receiver, warehouse=indent.warehouse, department=indent.department,
                                   cost_centre=indent.cost_centre, expense_account=indent.expense_account,
                                   machine=indent.machine, memo=f"For {indent}")
        for line, wanted in lines:
            StoreIssueLine.objects.create(issue=issue, indent_line=line, item=line.item, uom=line.item.uom,
                                          quantity=wanted)
        return issue

    @serialised("posted", "approved_at")
    def post(self, by=None):
        """`by`: who posts it. An issue with no indent is posted only by somebody who may write stock off."""
        if self.posted:
            raise ValidationError(f"{self} is already posted.")
        lines = list(self.lines.select_related("item", "uom", "lot", "indent_line__indent"))
        if not lines:
            raise ValidationError("An issue with no lines issues nothing.")
        if self.indent_id:
            lock_rows(self.indent)
            if self.indent.status != IndentStatus.APPROVED:
                raise ValidationError(f"{self.indent} is {self.indent.get_status_display().lower()}; nothing more "
                                      "is issued against it.")
            self.held_to_its_indent(self.indent)
        elif by is None or not by.has_perm("inventory.add_stockadjustment"):
            raise ValidationError("An issue with no approved indent takes stock off the books on one person's word: "
                                  "it is posted by somebody who may write stock off. Fill an approved indent "
                                  "instead.")
        lock_positions((line.item, self.warehouse) for line in lines)
        # Worth asked as it would book, its shelves held (g105): an approved indent is its own approval.
        self.refuse_unapproved()
        self.issue_date = to_date(self.issue_date)
        if not self.number:
            self.number = DocumentSequence.next_for("inventory.store_issue", self.issue_date,
                                                    name="Store issues", prefix="SIS-")
        occurred_at = timezone.now()
        label = self.memo or f"Store issue {self.number} to {self.department}"
        by_account, drawn = {}, {}
        for line in lines:
            money = line.post(self, occurred_at, label, drawn)
            account = inventory_account_for(line.item)
            by_account[account] = by_account.get(account, ZERO) + money
        self.journal_entry = book(self, self.issue_date, self.number, label, by_account, issuing=True)
        self.posted, self.posted_at = True, occurred_at
        super().save(update_fields=["number", "issue_date", "journal_entry", "posted", "posted_at", "updated_at"])
        return self.journal_entry


def book(document, on_date, reference, label, by_account, issuing):
    """
    Issuing: Dr the expense under its cost centre / Cr each item's inventory account. Returning: the other way
    round. Written here rather than through post_inventory_entry, whose counterparts are GRNI and cost of sales:
    no argument of it spells an expense under a cost centre (mistake 6).
    """
    rows = [(account, to_paisa(amount)) for account, amount in sorted(by_account.items(), key=lambda p: p[0].pk)
            if to_paisa(amount)]
    if not rows:
        return None
    entry = JournalEntry.objects.create(date=on_date, reference=reference, memo=label[:255])
    total = ZERO
    for account, amount in rows:
        JournalLine.objects.create(entry=entry, account=account, description=label[:255],
                                   **({"credit": amount} if issuing else {"debit": amount}))
        total += amount
    JournalLine.objects.create(entry=entry, account=document.expense_account, cost_centre=document.cost_centre,
                               description=label[:255], **({"debit": total} if issuing else {"credit": total}))
    entry.post()
    return entry


class StoreIssueLine(AuditModel):
    issue = models.ForeignKey(StoreIssue, related_name="lines", on_delete=models.CASCADE)
    indent_line = models.ForeignKey(IndentLine, null=True, blank=True, on_delete=models.PROTECT,
                                    related_name="issue_lines")
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="store_issue_lines")
    uom = models.ForeignKey("core.UnitOfMeasure", on_delete=models.PROTECT, related_name="+",
                            help_text="The unit the quantity is given in. Blank takes the item's.")
    quantity = models.DecimalField(max_digits=18, decimal_places=4)
    lot = models.ForeignKey("Lot", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    bin = models.ForeignKey("StorageBin", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    notes = models.CharField(max_length=255, blank=True)
    stock_quantity = models.DecimalField(max_digits=18, decimal_places=4, null=True, blank=True, editable=False,
                                         help_text="What left the shelf, in the item's stocking unit, as posted.")
    unit_cost = models.DecimalField(max_digits=24, decimal_places=8, null=True, blank=True, editable=False,
                                    help_text="For reading: what it booked over what left.")
    posted_value = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True, editable=False,
                                       help_text="What the shelf gave up and the cost centre was charged, to the "
                                                 "paisa. A return gives back its share of this.")
    movement = models.ForeignKey(StockMovement, null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="+", editable=False)

    class Meta:
        ordering = ["id"]
        constraints = [models.CheckConstraint(check=Q(quantity__gt=0), name="store_issue_line_quantity_positive")]

    def __str__(self):
        return f"{fmt(self.quantity)} {self.uom} {self.item.sku}"

    def returned(self):
        """What has come back against this line: posted returns."""
        return StoreReturnLine.objects.filter(issue_line=self, store_return__posted=True).aggregate(
            total=Sum("quantity"))["total"] or ZERO

    def returned_value(self):
        return StoreReturnLine.objects.filter(issue_line=self, store_return__posted=True).aggregate(
            total=Sum("posted_value"))["total"] or ZERO

    def taking(self, issue):
        """
        What this line takes off `issue`'s shelf, in the stocking unit, and the money the shelf holds it at, as
        post() books it; asked on its own by the approval of what an issue with no indent is worth (g105), so the
        figure approved is the figure that books.
        """
        from .tracking import refuse_drawing_what_is_promised

        quantity = self.item.to_stock_quantity(self.quantity, self.uom).quantize(Decimal("0.0001"))
        refuse_drawing_what_is_promised(self.lot, issue.warehouse, quantity)
        # What the shelf holds them at, asked of the one place that knows, as a total (never a rate back up).
        return quantity, to_paisa(self.item.cost_of_removing(issue.warehouse, quantity, lot=self.lot))

    def answers_to_the_indent(self, issue):
        """
        A line of an issue filling an indent issues what one of the indent's lines asked for: its approval covers
        nothing else (the approve-then-add-a-line hole). Saved with no indent line, it takes the indent's line for
        its item where there is one; posted, a line with none is refused.
        """
        if self.indent_line_id:
            # Asked when it is added, beside the line chosen, as post() asks it again.
            if self.indent_line.indent_id != issue.indent_id:
                raise ValidationError({"indent_line": f"That line is {self.indent_line.indent}'s, not the line of "
                                                      f"an indent this issue fills."})
            if self.indent_line.item_id != self.item_id:
                raise ValidationError({"indent_line": f"{self.indent_line.indent} asked for "
                                                      f"{self.indent_line.item} on that line, not {self.item}."})
            return
        if not issue.indent_id:
            return
        asked = list(IndentLine.objects.filter(indent_id=issue.indent_id, item_id=self.item_id)[:2])
        if not asked:
            raise ValidationError({"item": f"{issue.indent} did not ask for {self.item}: an issue filling an "
                                           "indent issues only what it approved. Issue it on an issue of its own."})
        if len(asked) > 1:
            raise ValidationError({"indent_line": f"{issue.indent} asks for {self.item} on more than one line; "
                                                  "say which this fills."})
        self.indent_line = asked[0]

    def post(self, issue, occurred_at, label, drawn):
        """`drawn`: what this issue's earlier lines took against each indent line, not yet posted to read."""
        item = self.item
        if not item.track_inventory:
            raise ValidationError(f"{item} is not stocked, so stores cannot issue it.")
        if issue.indent_id and not self.indent_line_id:
            raise ValidationError(f"{issue.indent} did not ask for the line of {item}: an issue filling an indent "
                                  "issues only what it approved. Take the line off and issue it on its own.")
        if self.indent_line_id and self.indent_line.indent_id != issue.indent_id:
            raise ValidationError(f"The line for {item} answers to {self.indent_line.indent}, not to the indent "
                                  "this issue fills.")
        if self.indent_line_id and self.indent_line.item_id != item.pk:
            raise ValidationError(f"{self.indent_line.indent} asked for {self.indent_line.item}, not {item}.")
        quantity = item.to_stock_quantity(self.quantity, self.uom).quantize(Decimal("0.0001"))
        if self.indent_line_id:
            outstanding = self.indent_line.outstanding() - drawn.get(self.indent_line_id, ZERO)
            drawn[self.indent_line_id] = drawn.get(self.indent_line_id, ZERO) + quantity
            if quantity > outstanding:
                raise ValidationError(
                    f"{self.indent_line.indent} has {fmt(outstanding)} {item.uom} of {item} still to issue; "
                    f"{fmt(quantity)} is more than was approved.")
        on_hand = item.on_hand_at(issue.warehouse)
        if quantity > on_hand and not issue.warehouse.allow_negative_stock:
            raise ValidationError(f"Only {fmt(on_hand)} {item.uom} of {item} on hand at {issue.warehouse}; "
                                  f"cannot issue {fmt(quantity)}.")
        from .tracking import refuse_drawing_what_is_promised

        # As taking() weighs it for an approval; asked here in full, where the audit reads each removal's checks.
        refuse_drawing_what_is_promised(self.lot, issue.warehouse, quantity)
        # What the shelf holds them at, asked of the one place that knows, as a total (never a rate back up).
        money = to_paisa(item.cost_of_removing(issue.warehouse, quantity, lot=self.lot))
        self.stock_quantity = quantity
        self.posted_value = money
        self.unit_cost = (money / quantity).quantize(RATE)
        self.movement = StockMovement.objects.create(
            item=item, warehouse=issue.warehouse, movement_type=MovementType.ISSUE, uom=item.uom, lot=self.lot,
            bin=self.bin, quantity=-quantity, unit_cost=self.unit_cost, value=-money, reference=issue.number,
            occurred_at=occurred_at, booked_on=issue.issue_date, notes=label)
        super().save(update_fields=["stock_quantity", "unit_cost", "posted_value", "movement", "updated_at"])
        return money

    def locked_before_it(self):
        from apps.core.models import documents_it_answers_to

        return documents_it_answers_to(self, "issue")

    @transaction.atomic
    def save(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        answer_to_its_document(self, "issue", "A posted issue's lines do not change; return what came back.")
        if self.item_id is None and self.indent_line_id:
            # Added by the indent line it fills, the line says what it is (inv0): two lines of one item on an
            # indent are told apart only so.
            self.item_id = self.indent_line.item_id
        if self.item_id is None:
            raise ValidationError({"item": "Say what is issued, or on an issue filling an indent which of its lines "
                                           "this fills."})
        if self.uom_id is None:
            self.uom = self.item.uom
        self.item.check_uom(self.uom)
        self.answers_to_the_indent(self.issue)
        if self.item.tracking != "none" and self.lot_id is None:
            raise ValidationError({"lot": f"{self.item} is tracked; say which batch is issued."})
        held = [document.pk for document in self.locked_before_it()]
        super().save(*args, **kwargs)
        # An approval covered the lines it read (g105).
        withdraw_from(StoreIssue, held)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        answer_to_its_document(self, "issue", "A posted issue's lines do not change; return what came back.")
        held = [document.pk for document in self.locked_before_it()]
        super().delete(*args, **kwargs)
        withdraw_from(StoreIssue, held)


class StoreReturn(AuditModel):
    """What came back to stores from an issue: unused oil, a spare not fitted. The issue's reverse."""

    number = models.CharField(max_length=32, blank=True, editable=False)
    return_date = models.DateField(null=True, blank=True, help_text="Blank is today when it posts.")
    issue = models.ForeignKey(StoreIssue, on_delete=models.PROTECT, related_name="returns")
    memo = models.CharField(max_length=255, blank=True)
    posted = models.BooleanField(default=False, editable=False)
    posted_at = models.DateTimeField(null=True, blank=True, editable=False)
    journal_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
                                      related_name="+", editable=False)

    class Meta:
        ordering = ["-id"]
        constraints = [models.UniqueConstraint(fields=["number"], condition=~Q(number=""),
                                               name="store_return_number_unique")]

    def __str__(self):
        return self.number or f"Draft return {self.pk}"

    # Read by book(): a return credits the expense and centre its issue charged, as the issue kept them.
    @property
    def expense_account(self):
        return self.issue.expense_account

    @property
    def cost_centre(self):
        return self.issue.cost_centre

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding and "update_fields" not in kwargs:
            if StoreReturn.objects.filter(pk=self.pk, posted=True).exists():
                raise ValidationError("A posted return does not change; issue again what went back by mistake.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if StoreReturn.objects.filter(pk=self.pk, posted=True).exists():
            raise ValidationError("A posted return is not deleted; issue again what went back by mistake.")
        super().delete(*args, **kwargs)

    @serialised("posted")
    @takes_back
    def post(self):
        if self.posted:
            raise ValidationError(f"{self} is already posted.")
        issue = self.issue
        if not issue.posted:
            raise ValidationError(f"{issue} is not posted; nothing has left stores to come back.")
        lines = list(self.lines.select_related("issue_line__item", "issue_line__lot", "issue_line__bin"))
        if not lines:
            raise ValidationError("A return with no lines returns nothing.")
        # One issue line held while what is left on it is read: two returns at once each found 7 to take back.
        lock_rows(*sorted({line.issue_line for line in lines}, key=lambda line: line.pk))
        lock_positions((line.issue_line.item, issue.warehouse) for line in lines)
        self.return_date = correction_date(self.return_date, issue.journal_entry.date if issue.journal_entry_id
                                           else issue.issue_date, f"{self} is not dated", "its issue was posted")
        if not self.number:
            self.number = DocumentSequence.next_for("inventory.store_return", self.return_date,
                                                    name="Store returns", prefix="SRN-")
        occurred_at = timezone.now()
        label = self.memo or f"Return {self.number} of store issue {issue.number}"
        by_account = {}
        for line in lines:
            money = line.post(self, occurred_at, label)
            account = inventory_account_for(line.issue_line.item)
            by_account[account] = by_account.get(account, ZERO) + money
        self.journal_entry = book(self, self.return_date, self.number, label, by_account, issuing=False)
        self.posted, self.posted_at = True, occurred_at
        super().save(update_fields=["number", "return_date", "journal_entry", "posted", "posted_at", "updated_at"])
        return self.journal_entry


class StoreReturnLine(AuditModel):
    store_return = models.ForeignKey(StoreReturn, related_name="lines", on_delete=models.CASCADE)
    issue_line = models.ForeignKey(StoreIssueLine, on_delete=models.PROTECT, related_name="return_lines")
    quantity = models.DecimalField(max_digits=18, decimal_places=4,
                                   help_text="In the item's stocking unit, as the issue line left the shelf.")
    notes = models.CharField(max_length=255, blank=True)
    posted_value = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True, editable=False,
                                       help_text="Its share of what the issue line booked, to the paisa.")
    movement = models.ForeignKey(StockMovement, null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="+", editable=False)

    class Meta:
        ordering = ["id"]
        constraints = [models.CheckConstraint(check=Q(quantity__gt=0), name="store_return_line_quantity_positive")]

    def __str__(self):
        return f"{fmt(self.quantity)} back of {self.issue_line}"

    def post(self, store_return, occurred_at, label):
        line = self.issue_line
        if line.issue_id != store_return.issue_id:
            raise ValidationError(f"{line.item} came off {line.issue}, not {store_return.issue}; return it there.")
        issued = line.stock_quantity
        back, back_value = line.returned(), line.returned_value()
        left = issued - back
        if self.quantity > left:
            # "left on" read as what remained when it meant what was issued (the 24 December drive, inv8).
            if left <= 0:
                raise ValidationError(f"{line.issue} issued {fmt(issued)} {line.item.uom} of {line.item} and all of "
                                      "it has come back; nothing is left to return.")
            raise ValidationError(f"{line.issue} issued {fmt(issued)} {line.item.uom} of {line.item} and "
                                  f"{fmt(back)} has come back: no more than {fmt(left)} can be returned.")
        # The issue's money, shared by quantity, the last of it taking what is left so the returns foot to the
        # issue exactly: never today's average, which would leave the cost centre charged for a difference.
        if self.quantity == left:
            money = line.posted_value - back_value
        else:
            money = to_paisa(line.posted_value * self.quantity / issued)
        self.posted_value = money
        self.movement = StockMovement.objects.create(
            item=line.item, warehouse=store_return.issue.warehouse, movement_type=MovementType.RECEIPT,
            uom=line.item.uom, lot=line.lot, bin=line.bin, quantity=self.quantity,
            unit_cost=(money / self.quantity).quantize(RATE), value=money, reference=store_return.number,
            occurred_at=occurred_at, booked_on=store_return.return_date, notes=label, gives_back=line.movement)
        super().save(update_fields=["posted_value", "movement", "updated_at"])
        return money

    def locked_before_it(self):
        from apps.core.models import documents_it_answers_to

        return documents_it_answers_to(self, "store_return")

    @transaction.atomic
    def save(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        answer_to_its_document(self, "store_return", "A posted return's lines do not change.")
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        from apps.core.models import answer_to_its_document

        answer_to_its_document(self, "store_return", "A posted return's lines do not change.")
        super().delete(*args, **kwargs)
