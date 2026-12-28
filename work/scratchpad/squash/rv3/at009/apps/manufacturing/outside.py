"""
Work a vendor did on a run, and what it put into work in progress.

A laminated sack whose plant has no coating line goes out as woven
fabric and comes back coated, and nothing in between is an item: the
bag's routing is laminate, print, cut, stitch on one run. So the
vendor's charge cannot arrive as stock the way whole-item job work
does. It arrives as cost on the run.

The accounting:

    vendor's work comes back   Dr Work in progress   Cr GRNI
    sent back to the vendor    Dr GRNI               Cr Work in progress
    the vendor's bill          Dr GRNI               Cr Payables

The first two are here and the third is purchasing's, unchanged: the
bill clears the accrual at the agreed price and any difference goes to
purchase price variance, exactly as it does for polymer.

**Purchasing holds the pointer.** A purchase order line names the
operation it is for; the operation knows nothing of purchasing. The
line is the document that would be meaningless without the run, and
`manufacturing` may not import `purchasing`. The receipt therefore
calls in here, passing the account to credit, and this module owns the
posting — one place that writes work in progress for vendor work, and
one place that reverses it.

Without this a vendor's lamination was a service line on a purchase
order: it posted nothing when it came back and went straight to
expense when billed. The run's work in progress never saw it, its
planned cost never included it, and its variance at close was short by
the whole charge.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.api import plain
from apps.core.models import AuditModel, DocumentSequence, correction_date, serialised, to_date

from .orders import VoidedNotDeleted


from apps.core.models import takes_back  # noqa: E402  (O354: a correction step)

class OutsideMovement(VoidedNotDeleted, AuditModel):
    """
    Work coming back from a vendor against an outside step — or going
    back to them.

    A return is its own row, not a void of the receipt, for the reason
    every correction here is a reversal: the vendor may send back six
    hundred of a thousand and take four hundred back for rework, and a
    void can only undo the whole.
    """

    number = models.CharField(max_length=32, blank=True)
    operation = models.ForeignKey(
        "manufacturing.WorkOrderOperation", on_delete=models.PROTECT,
        related_name="outside_movements",
    )
    movement_date = models.DateField()
    is_return = models.BooleanField(
        default=False,
        help_text="Sent back to the vendor. Takes the value back out of the "
                  "run at what it went in at.",
    )
    quantity = models.DecimalField(
        max_digits=18, decimal_places=4,
        help_text="In the run's own unit. Always positive; `is_return` says "
                  "which way.",
    )
    value = models.DecimalField(
        max_digits=18, decimal_places=6,
        help_text="What this movement is worth — the agreed price times the "
                  "quantity, for a receipt.",
    )
    credit_account = models.ForeignKey(
        "accounting.Account", on_delete=models.PROTECT, related_name="+",
        help_text="The accrual the other side of the entry lands in. Passed "
                  "in by whoever raised the movement, because it is theirs: "
                  "goods received not invoiced, for a purchase order.",
    )
    reference = models.CharField(max_length=64, blank=True)
    posted = models.BooleanField(default=False)
    posted_at = models.DateTimeField(null=True, blank=True, editable=False)
    posted_value = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True, editable=False,
        help_text="Signed: what this put into work in progress, negative for "
                  "a return. Frozen as the journal has it.",
    )
    journal_entry = models.ForeignKey(
        "accounting.JournalEntry", null=True, blank=True,
        on_delete=models.PROTECT, related_name="+", editable=False,
    )
    voided_entry = models.ForeignKey(
        "accounting.JournalEntry", null=True, blank=True,
        on_delete=models.PROTECT, related_name="+", editable=False,
    )
    voided_at = models.DateTimeField(null=True, blank=True, editable=False)
    voided_on = models.DateField(
        null=True, blank=True, editable=False,
        help_text="The day the void is booked on: the period whose ITC-04 "
                  "reports the withdrawal. Kept, because a void at no value "
                  "writes no entry to read it from.",
    )

    class Meta:
        ordering = ["movement_date", "id"]
        constraints = [
            models.CheckConstraint(
                check=Q(quantity__gt=0), name="outside_movement_moves_something",
            ),
            models.CheckConstraint(
                check=Q(value__gte=0), name="outside_movement_value_not_negative",
            ),
            models.UniqueConstraint(
                fields=["number"], condition=~Q(number=""),
                name="outside_movement_number_unique",
            ),
        ]

    def __str__(self):
        return self.number or f"Draft outside movement {self.pk}"

    def save(self, *args, **kwargs):
        if self.pk and not self._state.adding:
            previous = OutsideMovement.objects.filter(pk=self.pk).first()
            if previous is not None and previous.posted:
                raise ValidationError(
                    f"Cannot modify {self} once it is posted. Void it or "
                    "return the work to the vendor."
                )
        if self.operation_id is not None and not self.operation.is_outside:
            # Refused where it is first knowable. Vendor cost on one of
            # our own machine's steps would sit beside the time booked
            # there and double what the step cost.
            raise ValidationError(
                f"{self.operation} is done on our own machines. A vendor's "
                "charge belongs on the step they did."
            )
        super().save(*args, **kwargs)

    @serialised("posted")
    def post(self, memo=""):
        from .orders import _check_order_is_open_for, _post_entry

        if self.posted:
            raise ValidationError(f"{self} is already posted.")
        operation = self.operation
        order = operation.work_order
        _check_order_is_open_for(
            order, "take vendor work back" if self.is_return
            else "book vendor work against it",
        )
        self.movement_date = to_date(self.movement_date)
        if self.is_return:
            from .jobwork import first_day_unaccounted

            back = operation.quantity_back()
            if self.quantity > back:
                raise ValidationError(
                    f"{operation} has had {back} back from the vendor, so "
                    f"{self.quantity} cannot go back to them. Nothing can be "
                    "returned that never came."
                )
            # And by the day (O659): work back on the 5th is not sent back for rework on the 3rd.
            unaccounted = first_day_unaccounted(operation, self.movement_date, back=-self.quantity,
                                                against_challans=False)
            if unaccounted is not None:
                day, _out, came = unaccounted
                raise ValidationError(
                    f"{operation} had {plain(came + self.quantity)} back from the vendor by {day}, so "
                    f"{plain(self.quantity)} cannot go back to them on {self.movement_date}. Nothing can be "
                    "returned that never came."
                )
        else:
            from .jobwork import check_back_was_sent

            # Once the step goes out on challans, nothing comes back that
            # was not sent, nor before it was. Here rather than in the goods
            # receipt, so every way of booking a vendor's work meets it.
            check_back_was_sent(operation, self.quantity, self.movement_date)
            # Against what the run was planned to start, with the same
            # allowance its output has: the vendor processes the spoiled
            # units too, and cannot have processed more than the run
            # ever held.
            ceiling = order.maximum_output()
            back = order.item.to_stock_quantity(
                operation.quantity_back(), order.uom
            )
            now = order.item.to_stock_quantity(self.quantity, order.uom)
            if back + now > ceiling:
                raise ValidationError(
                    f"{order} can make at most {ceiling}, and the vendor would "
                    f"have processed {back + now} of it."
                )
        # ITC-04 reports it by its date whether or not it posts an entry, and
        # at no value it posts none (`_post_entry` drops zero rows), so it
        # asks the period itself, as a challan does (O158).
        _refuse_closed(self.movement_date, f"vendor work is not booked on {self.movement_date}")
        if not self.number:
            self.number = DocumentSequence.next_for(
                "manufacturing.outside", self.movement_date,
                name="Outside Processing", prefix="OUT-",
            )
        label = memo or (
            f"{'Returned to vendor' if self.is_return else 'Back from vendor'}"
            f": {operation.name} on {order.number}, {self.number}"
        )
        wip = order.wip("a vendor's work is being booked to a run")
        sign = Decimal("-1") if self.is_return else Decimal("1")
        self.journal_entry, released = _post_entry(
            self.movement_date, self.reference or self.number, label,
            [(wip, sign * self.value)], balance_to=self.credit_account,
        )
        self.posted = True
        self.posted_at = timezone.now()
        # Work in progress took the opposite of what the accrual took.
        self.posted_value = -released
        super().save(update_fields=[
            "number", "movement_date", "posted", "posted_at",
            "posted_value", "journal_entry", "updated_at",
        ])
        return self.journal_entry

    @serialised("posted", "voided_at")
    @takes_back
    def void(self, on_date=None, memo=""):
        """
        Undo a movement entered in error. Written in the same sitting as
        `post()`, as every reverse here is.

        Not how work goes back to a vendor — that is a return, a
        movement of its own. This is for the receipt that should never
        have been keyed.
        """
        from .orders import _check_order_is_open_for

        if not self.posted:
            raise ValidationError(f"{self} was never posted.")
        if self.voided_at is not None:
            raise ValidationError(f"{self} is already void.")
        _check_order_is_open_for(self.operation.work_order, "void this movement")
        from .jobwork import _on_challans, first_day_unaccounted

        if not self.is_return:
            # Voiding a receipt that was later partly returned would
            # take back more than is left. The return has to go first.
            back = self.operation.quantity_back()
            if back - self.quantity < 0:
                raise ValidationError(
                    f"Some of {self} has already gone back to the vendor. "
                    "Void that return first."
                )
            # And by the day (O659): what went back on the 4th went back of what had come by then.
            unaccounted = first_day_unaccounted(self.operation, self.movement_date, without_movement=self,
                                                against_challans=False)
            if unaccounted is not None:
                raise ValidationError(
                    f"Some of {self} had gone back to the vendor by {unaccounted[0]}. Void that return first."
                )
        else:
            # Voided, a return puts back what it sent for rework, and asks what booking it back would have
            # (O659's reverse, which asked nothing): what came back again since may leave the step with more
            # back than its challans had out, or than the run could ever have held.
            order = self.operation.work_order
            sent, _lost = _on_challans(self.operation)
            unaccounted = first_day_unaccounted(self.operation, self.movement_date, without_movement=self,
                                                against_challans=bool(sent))
            if unaccounted is not None:
                day, out, back = unaccounted
                raise ValidationError(
                    f"Work came back again after {self} sent it: voided, {self.operation} would have had "
                    f"{plain(back)} back on {day} against {plain(out)} out on challans."
                )
            ceiling = order.maximum_output()
            back = order.item.to_stock_quantity(self.operation.quantity_back() + self.quantity, order.uom)
            if back > ceiling:
                raise ValidationError(
                    f"{order} can make at most {ceiling}, and voided, {self} would leave the vendor having "
                    f"processed {back} of it."
                )
        # Not before it was booked, nor a day to come (O165).
        on_date = correction_date(on_date, self.movement_date, f"{self} is not voided on", "it was booked")
        # Voided, it leaves the return for its own date's period; and with no
        # entry to reverse, nothing else asks the void's day (O158). One at a
        # value is reversed by an entry dated in an open month (O181).
        if not self.journal_entry_id:
            _refuse_closed(self.movement_date, f"{self}, booked on {self.movement_date}, is not voided")
        _refuse_closed(on_date, f"{self} is not voided on {on_date}")
        # A movement at no value writes no entry — `_post_entry` drops
        # zero rows — so there may be nothing to reverse, and the void
        # is still a real void of the quantity.
        if self.journal_entry_id:
            self.voided_entry = self.journal_entry.create_reversal(
                entry_date=on_date, memo=memo or f"Void of {self.number}"
            )
        self.voided_at = timezone.now()
        self.voided_on = on_date
        super().save(update_fields=["voided_entry", "voided_at", "voided_on", "updated_at"])
        return self.voided_entry

    def void_date(self):
        """
        The day the void was booked on, or None. A void from before the day
        was kept reads its reversal's date, or the day it was voided at.
        """
        if self.voided_at is None:
            return None
        if self.voided_on is not None:
            return self.voided_on
        if self.voided_entry_id:
            return self.voided_entry.date
        return to_date(self.voided_at)


def _refuse_closed(on_date, doing):
    from .jobwork import _refuse_closed as ask

    ask(on_date, doing)
