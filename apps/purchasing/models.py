import copy
import datetime
from collections import defaultdict
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models, transaction
from django.utils import timezone

from django.db.models import Q

from apps.accounting.defaults import default_account
from apps.accounting.restatement import AsksTheRestatement
from apps.accounting.money import refuse_money_kept_as
from apps.accounting.mixins import (
    PostedLineMixin,
    SettlementDiscountTaken,
    PostedTaxDocumentMixin,
    RecordedLineTax,
    TaxedDocumentMixin,
    TaxedLineMixin,
    TaxesTakenUnder,
    nothing_left_to_give_back,
    priced_within,
    refuse_correcting_a_note,
    refuse_correcting_another_line,
    refuse_correcting_past_what_it_holds,
    given_back_or_waiting,
    refuse_holding_past_what_is_left,
    refuse_a_line_past_the_document,
    refuse_a_note_off_its_original,
    refuse_giving_back_past_the_document,
    refuse_naming_another_order_line,
    left_to_take_back,
    refuse_taking_back_past_what_came,
)
from apps.accounting.models import (
    Account,
    AccountType,
    ChargeType,
    JournalEntry,
    JournalLine,
    Payment,
    PaymentDirection,
    Tax,
    round_money,
)
from apps.accounting.trade_terms import FreightTerms, Incoterm
from apps.core.approvals import (
    ApprovableMixin, ApprovalStatus, ChangesWithinItsApproval, asks_its_policy_when_taxes_change, authors,
    check_not_raised_by,
)
from apps.core.models import (
    names_another,
    require_role,
    update_or_create_held,
    check_login_acts,
    BILLED,
    CONFIRMED,
    MOVED,
    Extensible,
    answer_to_its_document,
    correction_date,
    documents_it_answers_to,
    hold_with_what_they_draw,
    refuse_changing_what_moved,
    AuditModel,
    Company,
    Currency,
    DocumentSequence,
    Party,
    PartyRole,
    PaymentTerms,
    UnitOfMeasure,
    lock_in_turn,
    lock_rows,
    only_one,
    prefetched,
    serialised,
    to_date,
)
from apps.inventory.models import (
    Item,
    MovementType,
    StockMovement,
    Warehouse,
    lock_positions,
    move_stock,
    plan_issue,
    plan_putaway,
)
from apps.accounting.settlement import (
    entries_booked,
    undo_discounts,
    allocated_on,
    base_or_none,
    in_base,
    in_the_base,
    no_rate,
    LateByItsInstallments,
    installment_schedule,
    owed_beyond,
    give_back_what_is_held,
    held_base_left,
    entries_that_settled,
    discount_history,
    discount_left,
    take_settlement_discount as settle_discount,
    withdraw_unearned,
    spent_undoing,
    booked_by,
    post_drawdown,
    standing_paid,
    RealisedOnItsOwnDay,
    refuse_other_control_account,
    undone_by_note,
)
from apps.inventory.availability import check_available
from apps.assets.models import UNDOING_CAPITALISATION
from apps.inventory.costing import CostingMethod, follow_value, goods_held, where_value_is
from apps.inventory.valuation import (
    cogs_account_for,
    grni_account,
    inventory_account_for,
    post_inventory_entry,
)

from .pricing import preferred_vendor, resolve_lead_time, resolve_purchase_price
from apps.accounting.mixins import MetWithinItsTolerance


from apps.core.models import takes_back  # noqa: E402  (O354: a correction step)

def net_unit_price(line):
    """What one unit costs on an order or bill line after its discount, unrounded."""
    return (line.unit_price or Decimal("0")) * (1 - (line.discount_percent or 0) / Decimal("100"))


def priced(line):
    """A line's price in words, its discount with it: "100 less 10% (90 a unit)"."""
    price = format((line.unit_price or Decimal("0")).normalize(), "f")
    if not line.discount_percent:
        return price
    return (f"{price} less {format(line.discount_percent.normalize(), 'f')}% "
            f"({format(round_money(net_unit_price(line)).normalize(), 'f')} a unit)")


def _while(document, statuses, change):
    """
    Refuse `change` unless the document stands in one of `statuses`, said
    in words. Asked of the stored status, not the one in hand: a line
    holds its parent as it was read, and two people's screens are not
    each other's.
    """
    if document.pk is None:
        return
    status = type(document)._base_manager.filter(pk=document.pk).values_list("status", flat=True).first()
    if status is not None and status not in statuses:
        label = dict(type(document)._meta.get_field("status").choices).get(status, status)
        raise ValidationError(f"{document} is {str(label).lower()}: {change}")


def _only_in(statuses, change):
    """
    Shared rule B (apps.core.models.answer_to_its_document) for a line of a document known by its status, as its
    arguments: the document it leaves and the one it joins, both held and both read from the database, each in one
    of `statuses`, or `change` is refused in words (O458). _while asked only the document in hand: a line moved off
    a confirmed agreement, an approved requisition or a request out with vendors onto a draft went through, and the
    first was left short of what it had committed to.

        answer_to_its_document(self, "rfq", **_only_in([RfqStatus.DRAFT], self.LINES_FIXED))
    """
    def said(document):
        label = dict(type(document)._meta.get_field("status").choices).get(document.status, document.status)
        return f"{document} is {str(label).lower()}: {change}"

    return {"refused": said, "fixed": lambda document: document.status not in statuses}

def _whole_save(kwargs):
    """A save of every field, which a document's own steps never make: they name theirs."""
    return kwargs.get("update_fields") is None


class VendorStanding(models.TextChoices):
    APPROVED = "approved", "Approved"
    TRIAL = "trial", "On trial: an order to them is approved first"
    BLOCKED = "blocked", "Blocked: no new order"


class VendorProfile(AuditModel):
    """
    Purchasing's settings for a vendor, the mirror of the customer's
    profile in sales: whether we buy from them at all, whether their
    money is held, how their goods travel to us, how long they take.
    A vendor with no profile is approved, holds nothing and states none.
    """

    party = models.OneToOneField(Party, on_delete=models.CASCADE, related_name="vendor_profile")
    standing = models.CharField(max_length=16, choices=VendorStanding.choices, default=VendorStanding.APPROVED)
    standing_reason = models.CharField(max_length=255, blank=True,
                                       help_text="Why they are on trial or blocked; whoever meets it is told.")
    payment_hold = models.BooleanField(
        default=False, help_text="Nothing is paid to them until it is lifted: a dispute, a quality claim.")
    payment_hold_reason = models.CharField(max_length=255, blank=True)
    lead_time_days = models.PositiveIntegerField(
        null=True, blank=True,
        help_text="How long they usually take, where no agreed price for the item says: planning reads it.")
    # How their goods travel to us. A new order records them as they are that day, and its paper prints them.
    freight_terms = models.CharField(max_length=16, choices=FreightTerms.choices, blank=True)
    incoterm = models.CharField(max_length=3, choices=Incoterm.choices, blank=True, help_text="For an import.")
    port_of_loading = models.CharField(max_length=64, blank=True, help_text="For an import: Shanghai.")
    our_account_number = models.CharField(max_length=64, blank=True,
                                          help_text="What they call us: printed on our orders to them.")

    class Meta:
        permissions = [
            ("set_vendor_standing", "Can approve, put on trial or block a vendor"),
            ("hold_vendor_payments", "Can hold or release a vendor's payments"),
        ]

    def __str__(self):
        return f"Purchasing profile for {self.party}"

    def save(self, *args, **kwargs):
        self.standing_reason = self.standing_reason.strip()
        self.payment_hold_reason = self.payment_hold_reason.strip()
        if self.standing != VendorStanding.APPROVED and not self.standing_reason:
            raise ValidationError({"standing_reason": ["Say why they are on trial or blocked."]})
        if self.payment_hold and not self.payment_hold_reason:
            raise ValidationError({"payment_hold_reason": ["Say why their payments are held."]})
        super().save(*args, **kwargs)


def vendor_profile(party_id):
    return VendorProfile.objects.filter(party_id=party_id).first()


def refuse_held_payment(payment):
    """A payment out to a vendor whose payments are held: why it is refused, or None. Money in is taken."""
    if payment.direction != PaymentDirection.DISBURSEMENT:
        return None
    reason = VendorProfile.objects.filter(party_id=payment.party_id, payment_hold=True).values_list(
        "payment_hold_reason", flat=True).first()
    if reason is None:
        return None
    return f"{payment.party}'s payments are held ({reason}): nothing is paid to them until purchasing lifts it."


class ReceivingTolerance(AuditModel):
    """
    How far over or short of the quantity ordered an item may arrive, in per cent either way (O733): polymer
    by weight arrives within half a per cent. Over it, within the tolerance, is received and billed; short of
    it, within the tolerance, the line is met and nothing more is awaited. Beyond it either way stands as
    before: refused over, still awaited short. One row an item, and one for an item from a vendor, which
    overrides it; an order line overrides both.

    Read once, as an order line is saved, and written down on the line: a term of that order, which a row
    edited or deleted later does not re-open or re-close.
    """

    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="receiving_tolerances")
    vendor = models.ForeignKey(
        Party, null=True, blank=True, on_delete=models.CASCADE, related_name="receiving_tolerances",
        help_text="Blank for every vendor of the item; named, this vendor's goods only, over the item's.")
    percent = models.DecimalField(
        max_digits=5, decimal_places=2,
        help_text="In per cent of the quantity ordered, over or short: 0.50 for polymer by weight.")
    note = models.CharField(max_length=255, blank=True, help_text="Where it was agreed, if anywhere.")

    class Meta:
        ordering = ["item__sku", "vendor__name", "id"]
        constraints = [
            models.CheckConstraint(check=Q(percent__gte=0) & Q(percent__lt=100), name="receiving_tolerance_sensible"),
            models.UniqueConstraint(fields=["item"], condition=Q(vendor__isnull=True),
                                    name="one_receiving_tolerance_per_item"),
            models.UniqueConstraint(fields=["item", "vendor"], condition=Q(vendor__isnull=False),
                                    name="one_receiving_tolerance_per_item_and_vendor"),
        ]

    def __str__(self):
        return f"{self.item} within {self.percent}%" + (f" from {self.vendor}" if self.vendor_id else "")

    def save(self, *args, **kwargs):
        if self.percent is not None and not (Decimal("0") <= Decimal(self.percent) < Decimal("100")):
            raise ValidationError({"percent": ["A tolerance is from nothing to less than a hundred per cent."]})
        if names_another(self, "vendor"):
            require_role(self.vendor, PartyRole.VENDOR)
        super().save(*args, **kwargs)


def tolerance_for(item, vendor):
    """The receiving tolerance an order for `item` from `vendor` takes: the vendor's for it, the item's, or none."""
    if item is None:
        return Decimal("0")
    rows = dict(ReceivingTolerance.objects.filter(item=item).filter(Q(vendor=vendor) | Q(vendor__isnull=True))
                .values_list("vendor_id", "percent"))
    vendor_id = getattr(vendor, "pk", vendor)
    if vendor_id in rows:
        return rows[vendor_id]
    return rows.get(None, Decimal("0"))


class VendorPrice(AuditModel):
    """
    A price this vendor has agreed for this item — the purchase-side
    mirror of a sales price list.

    Quantity breaks and validity dates are the point. Without them
    "agreed price" means whatever was typed on the last order, which is
    exactly what the three-way match is supposed to be checking against.
    """

    vendor = models.ForeignKey(Party, on_delete=models.CASCADE, related_name="vendor_prices")
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="vendor_prices")
    currency = models.ForeignKey(
        Currency, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    unit_price = models.DecimalField(max_digits=18, decimal_places=2)
    uom = models.ForeignKey(
        UnitOfMeasure, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="What the price and its break are per; blank for the item's own unit (O98).",
    )
    min_quantity = models.DecimalField(
        max_digits=18, decimal_places=4, default=Decimal("0"),
        help_text="Smallest order this price applies to — the quantity break.",
    )
    vendor_item_code = models.CharField(
        max_length=64, blank=True,
        help_text="The vendor's own part number, which is what their invoice will quote.",
    )
    lead_time_days = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Days from order to delivery, as agreed."
    )
    valid_from = models.DateField(null=True, blank=True)
    valid_to = models.DateField(null=True, blank=True)
    is_preferred = models.BooleanField(
        default=False, help_text="Buy this item from this vendor by default."
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["item", "vendor", "-min_quantity"]
        constraints = [
            models.CheckConstraint(check=Q(unit_price__gte=0), name="vendor_price_not_negative"),
            models.CheckConstraint(
                check=Q(min_quantity__gte=0), name="vendor_price_min_quantity_not_negative"
            ),
        ]

    def __str__(self):
        return f"{self.item} from {self.vendor} @ {self.unit_price}"

    def clean(self):
        self._check_terms()

    def save(self, *args, **kwargs):
        # In save() as well: ModelSerializer never calls clean(), and the
        # office writes through the API. Only the admin ever asked this.
        self._check_terms()
        with transaction.atomic():
            if self.is_preferred:
                # One vendor is preferred for an item: preferring another
                # hands it over, or preferred_vendor() picks between them by
                # the order the rows happen to come in. The same vendor's
                # other quantity breaks keep theirs.
                VendorPrice.objects.filter(item_id=self.item_id, is_preferred=True).exclude(
                    vendor_id=self.vendor_id).update(is_preferred=False, updated_at=timezone.now())
            super().save(*args, **kwargs)

    def _check_terms(self):
        if names_another(self, "vendor"):
            require_role(self.vendor, PartyRole.VENDOR)
        if self.valid_from and self.valid_to and self.valid_to < self.valid_from:
            raise ValidationError("valid_to cannot be before valid_from.")
        if self.uom_id and self.item_id:
            # Asked when the price is typed, not when an order is priced from it.
            self.item.check_uom(self.uom)

    def covers(self, on_date=None):
        on_date = to_date(on_date) or timezone.localdate()
        if self.valid_from and on_date < self.valid_from:
            return False
        if self.valid_to and on_date > self.valid_to:
            return False
        return True

    def covers_quantity(self, quantity):
        if quantity is None:
            return self.min_quantity <= 0
        return Decimal(quantity) >= self.min_quantity


class RfqStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    SENT = "sent", "Sent"
    AWARDED = "awarded", "Awarded"
    CANCELLED = "cancelled", "Cancelled"


class RequestForQuotation(AuditModel):
    """
    The same requirement put to several vendors, so their answers can be
    compared before anyone commits.

    Not a purchase order in a different state, which is how Odoo models
    it. An RFQ goes to *many* vendors at once, collects prices that are
    not agreements, and ends in one of them being awarded while the rest
    are declined. Folding that into a purchase order would mean either a
    fake order per vendor — every one of which pollutes the open-order
    reports — or a single order whose vendor keeps changing, which loses
    the comparison that was the point.
    """

    # The states in which its lines take no change (audit_invariants, O442): an award is made from the lines
    # as they stood.
    CLOSED_STATES = ("awarded", "cancelled")

    number = models.CharField(max_length=32, blank=True, editable=False)
    requisition = models.ForeignKey(
        "PurchaseRequisition", null=True, blank=True, on_delete=models.PROTECT,
        related_name="rfqs",
    )
    issue_date = models.DateField()
    response_due = models.DateField(null=True, blank=True)
    currency = models.ForeignKey(
        Currency, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    description = models.TextField(blank=True)
    status = models.CharField(max_length=16, choices=RfqStatus.choices, default=RfqStatus.DRAFT)

    class Meta:
        ordering = ["-issue_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["number"], condition=~Q(number=""), name="unique_rfq_number"
            )
        ]

    def __str__(self):
        return self.number or f"RFQ-draft-{self.pk}"

    def save(self, *args, **kwargs):
        if _whole_save(kwargs):
            _while(self, [RfqStatus.DRAFT], "a request is changed while it is a draft. Cancel it and ask again.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        _while(self, [RfqStatus.DRAFT], "only a draft is deleted; an issued request is cancelled.")
        return super().delete(*args, **kwargs)

    @serialised("status")
    def issue(self):
        if self.status != RfqStatus.DRAFT:
            raise ValidationError(f"This RFQ is already {self.get_status_display().lower()}.")
        if not self.lines.exists():
            raise ValidationError("Cannot issue an RFQ with no lines.")
        if not self.invited.exists():
            raise ValidationError("Cannot issue an RFQ with no vendors invited.")
        if not self.number:
            self.number = DocumentSequence.next_for(
                "purchasing.rfq", self.issue_date,
                name="Requests for Quotation", prefix="RFQ-",
            )
        self.status = RfqStatus.SENT
        self.save(update_fields=["number", "status", "updated_at"])

    @serialised("status")
    @takes_back
    def cancel(self):
        if self.status == RfqStatus.AWARDED:
            raise ValidationError("This RFQ has been awarded; cancel the purchase order.")
        if self.status == RfqStatus.CANCELLED:
            raise ValidationError("This RFQ is already cancelled.")
        self.status = RfqStatus.CANCELLED
        self.save(update_fields=["status", "updated_at"])

    def comparison(self):
        """
        The quotes side by side, per line, cheapest flagged.

        Cheapest is flagged rather than chosen. Lead time, quality and
        who answers the phone are not in this table, and a system that
        picked for you would be pretending otherwise.
        """
        invited = list(self.invited.select_related("vendor"))
        rows = []
        for line in self.lines.all():
            quotes = {
                quote.invitation_id: quote
                for quote in line.quotes.select_related("invitation__vendor")
            }
            priced = [
                (invitation, quotes[invitation.pk])
                for invitation in invited if invitation.pk in quotes
            ]
            best = min(
                (quote.unit_price for _, quote in priced), default=None
            )
            rows.append({
                "line": line,
                "item": line.item,
                "quantity": line.quantity,
                "quotes": [
                    {
                        "vendor": invitation.vendor,
                        "invitation": invitation,
                        "unit_price": quote.unit_price,
                        "total": round_money(quote.unit_price * line.quantity),
                        "lead_time_days": quote.lead_time_days,
                        "is_cheapest": quote.unit_price == best,
                    }
                    for invitation, quote in priced
                ],
                "missing": [
                    invitation.vendor for invitation in invited
                    if invitation.pk not in quotes
                ],
            })
        return rows

    def vendor_totals(self):
        """
        What each vendor would cost for the whole requirement.

        Only vendors who quoted *every* line get a total. A part-quote
        compared against a full one is not a comparison, and showing it
        as a smaller number is actively misleading.
        """
        totals = {}
        for invitation in self.invited.select_related("vendor"):
            quotes = {quote.line_id: quote for quote in invitation.quotes.all()}
            lines = list(self.lines.all())
            if len(quotes) != len(lines):
                totals[invitation] = None
                continue
            totals[invitation] = sum(
                (round_money(quotes[line.pk].unit_price * line.quantity) for line in lines),
                Decimal("0"),
            )
        return totals

    @serialised("status")
    def award(self, invitation, order_date=None, record_prices=False):
        """
        Give the business to one vendor, at the prices they quoted.

        Quoted prices are optionally written back as agreed vendor prices,
        because a price won in competition is exactly the kind that should
        be checked against next time — but only on request, since a quote
        for one order is not always an ongoing agreement.
        """
        if self.status != RfqStatus.SENT:
            raise ValidationError("Only an issued RFQ can be awarded.")
        if invitation.rfq_id != self.pk:
            raise ValidationError("That vendor was not invited to this RFQ.")
        quotes = {quote.line_id: quote for quote in invitation.quotes.all()}
        lines = list(self.lines.all())
        missing = [line for line in lines if line.pk not in quotes]
        if missing:
            raise ValidationError(
                f"{invitation.vendor} did not quote for {missing[0].item}; award a vendor "
                "who quoted the whole requirement, or split the RFQ."
            )

        hold_requisition_lines([line.requisition_line for line in lines if line.requisition_line_id])
        for line in lines:
            asked = line.requisition_line
            if asked is not None and line.quantity > asked.quantity - asked.quantity_ordered():
                raise ValidationError(
                    f"{asked.item} on {asked.requisition} was ordered in the meantime; "
                    "cancel that order, or cancel this request.")

        order_date = to_date(order_date) or timezone.localdate()
        order = PurchaseOrder.objects.create(
            vendor=invitation.vendor, order_date=order_date,
            reference=self.number, currency=self.currency,
        )
        for line in lines:
            quote = quotes[line.pk]
            PurchaseOrderLine.objects.create(
                order=order, item=line.item, uom=line.uom,
                requisition_line=line.requisition_line,
                warehouse=line.requisition_line.warehouse if line.requisition_line_id else None,
                quantity=line.quantity, unit_price=quote.unit_price,
                expected_date=(
                    order_date + datetime.timedelta(days=quote.lead_time_days)
                    if quote.lead_time_days else None
                ),
            )
            if record_prices:
                VendorPrice.objects.create(
                    vendor=invitation.vendor, item=line.item, currency=self.currency,
                    unit_price=quote.unit_price, min_quantity=line.quantity,
                    lead_time_days=quote.lead_time_days, valid_from=order_date,
                )

        for requisition in {line.requisition_line.requisition for line in lines if line.requisition_line_id}:
            requisition.reconsider_ordered()

        invitation.awarded = True
        invitation.save(update_fields=["awarded", "updated_at"])
        self.status = RfqStatus.AWARDED
        self.save(update_fields=["status", "updated_at"])
        return order


class RfqLine(AuditModel):
    rfq = models.ForeignKey(RequestForQuotation, related_name="lines", on_delete=models.CASCADE)
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="rfq_lines")
    uom = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=18, decimal_places=4)
    requisition_line = models.ForeignKey(
        "PurchaseRequisitionLine", null=True, blank=True, on_delete=models.PROTECT,
        related_name="rfq_lines",
    )
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(check=Q(quantity__gt=0), name="rfq_line_quantity_positive"),
        ]

    def __str__(self):
        return f"{self.item} x{self.quantity}"

    # Vendors quote on these lines and the award orders them: changed after
    # the request goes out, the quotes and the order read different things.
    LINES_FIXED = "its lines change while it is a draft, before anyone quotes on them."

    def locked_before_it(self):
        """The requests it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        return documents_it_answers_to(self, "rfq")

    @transaction.atomic
    def save(self, *args, **kwargs):
        answer_to_its_document(self, "rfq", **_only_in([RfqStatus.DRAFT], self.LINES_FIXED))
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        answer_to_its_document(self, "rfq", **_only_in([RfqStatus.DRAFT], self.LINES_FIXED))
        return super().delete(*args, **kwargs)


class RfqInvitation(AuditModel):
    """One vendor's involvement in an RFQ."""

    rfq = models.ForeignKey(RequestForQuotation, related_name="invited", on_delete=models.CASCADE)
    vendor = models.ForeignKey(Party, on_delete=models.PROTECT, related_name="rfq_invitations")
    sent_at = models.DateTimeField(null=True, blank=True)
    responded_at = models.DateTimeField(null=True, blank=True)
    declined = models.BooleanField(default=False)
    awarded = models.BooleanField(default=False)
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["vendor__name"]
        constraints = [
            models.UniqueConstraint(fields=["rfq", "vendor"], name="one_invitation_per_vendor"),
        ]

    def __str__(self):
        return f"{self.vendor} on {self.rfq}"

    def clean(self):
        self._check_vendor()

    TAKEN_OFF = "a vendor asked is an answer owed; take them off only a draft."

    def locked_before_it(self):
        """The requests it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        return documents_it_answers_to(self, "rfq")

    @transaction.atomic
    def save(self, *args, **kwargs):
        # In save() as well: ModelSerializer never calls clean(), and the
        # office writes through the API. Only the admin ever asked this.
        self._check_vendor()
        stored = None if self._state.adding else RfqInvitation.objects.filter(pk=self.pk).values_list(
            "rfq", flat=True).first()
        if self._state.adding:
            # A vendor may be asked late, while answers are still coming in.
            answer_to_its_document(self, "rfq", **_only_in([RfqStatus.DRAFT, RfqStatus.SENT],
                                                           "vendors are asked before it is awarded or cancelled."))
        elif stored != self.rfq_id:
            # Moved, it is taken off the one it leaves: a draft's alone, as a delete is (O458).
            answer_to_its_document(self, "rfq", **_only_in([RfqStatus.DRAFT], self.TAKEN_OFF))
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        answer_to_its_document(self, "rfq", **_only_in([RfqStatus.DRAFT], self.TAKEN_OFF))
        return super().delete(*args, **kwargs)

    def _check_vendor(self):
        if names_another(self, "vendor"):
            require_role(self.vendor, PartyRole.VENDOR)

    @serialised("declined")
    def decline(self, note=""):
        """A vendor saying no is an answer, and worth keeping."""
        _while(self.rfq, [RfqStatus.SENT], "a vendor declines while the request is out.")
        if self.quotes.exists():
            raise ValidationError("This vendor has already quoted.")
        self.declined = True
        self.responded_at = timezone.now()
        self.notes = note[:255] or self.notes
        self.save(update_fields=["declined", "responded_at", "notes", "updated_at"])

    @serialised("declined", "responded_at")
    def quote(self, line, unit_price, lead_time_days=None, notes=""):
        if self.declined:
            raise ValidationError("This vendor declined to quote.")
        if line.rfq_id != self.rfq_id:
            raise ValidationError("That line belongs to a different RFQ.")
        quote, _ = update_or_create_held(
            RfqQuote,
            invitation=self, line=line,
            defaults={
                "unit_price": Decimal(unit_price),
                "lead_time_days": lead_time_days,
                "notes": notes,
            },
        )
        if not self.responded_at:
            self.responded_at = timezone.now()
            self.save(update_fields=["responded_at", "updated_at"])
        return quote


class RfqQuote(AuditModel):
    """What one vendor said one line would cost."""

    invitation = models.ForeignKey(
        RfqInvitation, related_name="quotes", on_delete=models.CASCADE
    )
    line = models.ForeignKey(RfqLine, related_name="quotes", on_delete=models.CASCADE)
    unit_price = models.DecimalField(max_digits=18, decimal_places=2)
    lead_time_days = models.PositiveSmallIntegerField(null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["line", "unit_price"]
        constraints = [
            models.CheckConstraint(check=Q(unit_price__gte=0), name="rfq_quote_not_negative"),
            models.UniqueConstraint(
                fields=["invitation", "line"], name="one_quote_per_vendor_and_line"
            ),
        ]

    def __str__(self):
        return f"{self.invitation.vendor} @ {self.unit_price}"

    def locked_before_it(self):
        """The invitation, as save() takes it before the quote: an edit through the API holds it first (O37)."""
        return [self.invitation] if self.invitation_id else []

    def save(self, *args, **kwargs):
        # A quote given while the request was out; after the award it is the
        # record of how the vendor was chosen, and moves no more.
        _while(self.invitation.rfq, [RfqStatus.SENT], "quotes are given while the request is out.")
        with transaction.atomic():
            # The mirror of decline(), which refuses once there is a quote: under the invitation's lock,
            # so a decline and a quote arriving together cannot both stand.
            lock_rows(self.invitation)
            if self.invitation.declined:
                raise ValidationError(f"{self.invitation.vendor} declined this request; a quote from them is not "
                                      "taken on it.")
            super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        _while(self.invitation.rfq, [RfqStatus.SENT], "quotes are given while the request is out.")
        return super().delete(*args, **kwargs)


class RequisitionStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    SUBMITTED = "submitted", "Submitted"
    APPROVED = "approved", "Approved"
    REJECTED = "rejected", "Rejected"
    ORDERED = "ordered", "Ordered"
    CANCELLED = "cancelled", "Cancelled"


class PurchaseRequisition(AuditModel):
    """
    Someone asking for something, before there is a purchase order.

    The gap this fills is a control one, not a convenience one. Approval
    on the purchase order asks "may we commit this money" at the moment
    the buyer is already negotiating with a vendor. The question that
    actually needs answering first is "does the company want this at
    all", and it needs answering by the person who owns the budget, not
    by the person who found the supplier.

    It is deliberately not a purchase order in a different state: a
    requisition names no vendor, carries no agreed price and no
    commitment, and the answer to it may be "buy it from someone else"
    or "no".
    """

    # The states in which its lines take no change (audit_invariants, O442): decided against, or taken over
    # by an order.
    CLOSED_STATES = ("rejected", "ordered", "cancelled")

    number = models.CharField(max_length=32, blank=True, editable=False)
    requested_by = models.ForeignKey(
        Party, on_delete=models.PROTECT, related_name="requisitions",
        help_text="The employee asking.",
    )
    request_date = models.DateField()
    needed_by = models.DateField(null=True, blank=True)
    status = models.CharField(
        max_length=16, choices=RequisitionStatus.choices, default=RequisitionStatus.DRAFT
    )
    justification = models.TextField(blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
    )
    decided_at = models.DateTimeField(null=True, blank=True, editable=False)
    decision_note = models.CharField(max_length=255, blank=True, editable=False)

    class Meta:
        ordering = ["-request_date", "-id"]
        permissions = [("decide_purchaserequisition", "Can approve or reject requisitions")]
        constraints = [
            models.UniqueConstraint(
                fields=["number"], condition=~Q(number=""), name="unique_requisition_number"
            )
        ]

    def __str__(self):
        return f"{self.number or f'REQ-draft-{self.pk}'} for {self.requested_by}"

    def clean(self):
        self._check_requester()

    def save(self, *args, **kwargs):
        # In save() as well: ModelSerializer never calls clean(), and the
        # office writes through the API. Only the admin ever asked this.
        self._check_requester()
        if _whole_save(kwargs):
            # What was approved is what gets ordered: the approval-withdrawal
            # hole orders had, here before anyone could reach it.
            _while(self, [RequisitionStatus.DRAFT],
                   "a requisition is changed while it is a draft. Cancel it and ask again.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        _while(self, [RequisitionStatus.DRAFT], "only a draft is deleted; a submitted one is cancelled.")
        return super().delete(*args, **kwargs)

    def _check_requester(self):
        if names_another(self, "requested_by"):
            require_role(self.requested_by, PartyRole.EMPLOYEE)

    def estimated_total(self):
        return sum((line.estimated_value() for line in self.lines.all()), Decimal("0"))

    @serialised("status")
    def submit(self):
        if self.status != RequisitionStatus.DRAFT:
            raise ValidationError(
                f"This requisition is already {self.get_status_display().lower()}."
            )
        if not self.lines.exists():
            raise ValidationError("Cannot submit a requisition with no lines.")
        if not self.number:
            self.number = DocumentSequence.next_for(
                "purchasing.requisition", self.request_date,
                name="Purchase Requisitions", prefix="REQ-",
            )
        self.status = RequisitionStatus.SUBMITTED
        self.save(update_fields=["number", "status", "updated_at"])

    @serialised("status")
    def _decide(self, status, by, note):
        if self.status != RequisitionStatus.SUBMITTED:
            raise ValidationError("Only a submitted requisition can be decided.")
        check_login_acts(by)  # nobody who has left decides (O300)
        self.status = status
        self.decided_by = by
        self.decided_at = timezone.now()
        self.decision_note = note[:255]
        self.save(update_fields=[
            "status", "decided_by", "decided_at", "decision_note", "updated_at",
        ])

    def raised_by(self):
        """Who made or changed it, and the person it asks for: nobody approves their own request."""
        found = authors(self, "lines")
        requester = getattr(self.requested_by, "employee_profile", None) if self.requested_by_id else None
        if requester is not None and requester.user_id:
            found.add(requester.user_id)
        return found

    def approve(self, by=None, note=""):
        check_not_raised_by(by, self.raised_by(), self)
        self._decide(RequisitionStatus.APPROVED, by, note)

    def reject(self, by=None, note=""):
        """
        Rejecting needs a reason. A requisition that comes back with no
        explanation gets resubmitted unchanged, which wastes everyone's
        time twice.
        """
        if not note:
            raise ValidationError("Say why the requisition was rejected.")
        self._decide(RequisitionStatus.REJECTED, by, note)

    def check_canceller(self, by, may_decide=False):
        """
        Who calls a request off: the person who asked for it, or whoever
        decides requisitions (`may_decide`, the view's
        purchasing.decide_purchaserequisition). Cancel asked only the right
        to change one, which Self Service holds: a colleague cancelled
        someone else's approved request.
        """
        if may_decide:
            return
        requester = getattr(self.requested_by, "employee_profile", None) if self.requested_by_id else None
        if by is not None and requester is not None and requester.user_id == by.pk:
            return
        raise PermissionDenied(
            f"{self} is called off by {self.requested_by}, who asked for it, or by whoever decides requisitions.")

    @serialised("status")
    @takes_back
    def cancel(self, by=None, may_decide=False):
        """Call the request off, as `by` (check_canceller)."""
        self.check_canceller(by, may_decide)
        if self.status == RequisitionStatus.ORDERED:
            raise ValidationError(
                "This requisition has been ordered. Cancel the purchase order instead."
            )
        if self.status == RequisitionStatus.CANCELLED:
            raise ValidationError("This requisition is already cancelled.")
        self.status = RequisitionStatus.CANCELLED
        self.save(update_fields=["status", "updated_at"])

    def suggested_vendors(self):
        """Who each line could be bought from, from the agreed prices."""
        return {
            line: line.suggested_vendor or preferred_vendor(line.item, self.request_date)
            for line in self.lines.all()
        }

    @serialised("status")
    def create_order(self, vendor, order_date=None, lines=None):
        """
        Turn the approved request into an order with a chosen vendor.

        Only approved requisitions convert, and only lines not already
        ordered: a requisition may legitimately be split across vendors,
        which is exactly why the vendor is not chosen when the request is
        made.
        """
        if self.status not in (RequisitionStatus.APPROVED, RequisitionStatus.ORDERED):
            raise ValidationError("Only an approved requisition can be ordered.")
        require_role(vendor, PartyRole.VENDOR)

        candidates = list(lines if lines is not None else self.lines.all())
        hold_requisition_lines(candidates)
        selected = [line for line in candidates if line.quantity_ordered() < line.quantity]
        if not selected:
            raise ValidationError("Every line on this requisition has already been ordered.")

        order = PurchaseOrder.objects.create(
            vendor=vendor,
            order_date=to_date(order_date) or timezone.localdate(),
            reference=self.number,
        )
        for line in selected:
            remaining = line.quantity - line.quantity_ordered()
            PurchaseOrderLine.objects.create(
                order=order, requisition_line=line, item=line.item, uom=line.uom,
                expense_account=line.expense_account, warehouse=line.warehouse,
                quantity=remaining,
                unit_price=resolve_purchase_price(
                    line.item, vendor, quantity=remaining,
                    currency=order.currency, on_date=order.order_date, uom=line.uom,
                ) or line.estimated_price,
                expected_date=self.needed_by,
            )

        self.reconsider_ordered()
        return order

    def reconsider_ordered(self):
        """
        Ordered once every line is on an order that stands, by an order made
        from it or a request awarded on it; approved again the moment one is
        not. "Ordered" is a stored fact, and a line taken off its draft order,
        cut down, or its order cancelled each unmakes it: left standing, the
        request dropped off the open list with nothing on order for it.
        """
        full = all(line.quantity_ordered() >= line.quantity for line in self.lines.all())
        if self.status == RequisitionStatus.APPROVED and full:
            self.status = RequisitionStatus.ORDERED
        elif self.status == RequisitionStatus.ORDERED and not full:
            self.status = RequisitionStatus.APPROVED
        else:
            return
        self.save(update_fields=["status", "updated_at"])

    @serialised("status")
    def create_rfq(self, lines=None, issue_date=None, response_due=None):
        """What is left of the approved request, out for quotes on one request for quotation."""
        return request_quotes(lines if lines is not None else self.lines.all(),
                              issue_date=issue_date, response_due=response_due)


# A requisition still asking: what an indent has passed to purchasing counts these (O735).
LIVE_REQUISITION = ~Q(requisition__status__in=[RequisitionStatus.REJECTED, RequisitionStatus.CANCELLED])


def passed_to_purchase(indent_line):
    """What of an indent line stores have passed to requisitions still asking, in the stocking unit."""
    total = Decimal("0")
    for line in indent_line.requisition_lines.filter(LIVE_REQUISITION).select_related("item", "uom"):
        total += line.item.to_stock_quantity(line.quantity, line.uom)
    return total


@transaction.atomic
def requisition_from_indent(indent, requested_by=None, request_date=None):
    """
    What an approved indent still wants and its store cannot cover, as a draft requisition (O735): each line's
    outstanding quantity less what is on the shelf and less what is already passed to a requisition still
    asking. Its reverse is the requisition's own: cancelled or rejected, its lines stop counting as passed and
    the shortfall can be passed again.
    """
    from apps.core.models import lock_rows
    from apps.inventory.models import IndentStatus

    lock_rows(indent)
    if indent.status != IndentStatus.APPROVED:
        raise ValidationError(f"{indent} is {indent.get_status_display().lower()}; only an approved indent's "
                              "shortfall is passed to purchasing.")
    requester = requested_by or (indent.requested_by.party if indent.requested_by_id else None)
    if requester is None:
        raise ValidationError(f"{indent} names nobody who asked; say who the requisition is from.")
    short = []
    for line in indent.lines.select_related("item"):
        on_hand = max(line.item.on_hand_at(indent.warehouse), Decimal("0"))
        wanted = line.outstanding() - on_hand - passed_to_purchase(line)
        if wanted > 0:
            short.append((line, wanted))
    if not short:
        raise ValidationError(f"Nothing on {indent} is short: the shelf at {indent.warehouse} and the "
                              "requisitions already raised cover what is still wanted.")
    requisition = PurchaseRequisition.objects.create(
        requested_by=requester, request_date=request_date or timezone.localdate(), needed_by=indent.needed_by,
        justification=f"Short on {indent} for {indent.department}")
    for line, wanted in short:
        PurchaseRequisitionLine.objects.create(
            requisition=requisition, item=line.item, uom=line.item.uom, quantity=wanted,
            expense_account=indent.expense_account, warehouse=indent.warehouse, indent_line=line,
            notes=f"{indent}: {line.notes}"[:255] if line.notes else str(indent))
    return requisition


class PurchaseRequisitionLine(AuditModel):
    requisition = models.ForeignKey(
        PurchaseRequisition, related_name="lines", on_delete=models.CASCADE
    )
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="requisition_lines")
    uom = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=18, decimal_places=4)
    estimated_price = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True,
        help_text="What the requester thinks it costs — an estimate, not an agreed price.",
    )
    expense_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Which budget this is asking to spend. Carried to the order line.",
    )
    suggested_vendor = models.ForeignKey(
        Party, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Who the requester had in mind, if anyone. Not binding.",
    )
    notes = models.CharField(max_length=255, blank=True)
    warehouse = models.ForeignKey(
        Warehouse, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Where it is wanted. Carried to the order line, and what planning "
                  "counts it as coming to.",
    )
    reorder_rule = models.ForeignKey(
        "ReorderRule", null=True, blank=True, on_delete=models.SET_NULL, related_name="requisition_lines",
        editable=False,
        help_text="The reorder rule whose shortfall this asks to buy, where a rule raised it: what the reorder "
                  "screen lists as already asked for. Kept as a trail only; what counts as asked for is any live "
                  "line for the item and warehouse (ReorderRule.requisitioned).",
    )
    indent_line = models.ForeignKey(
        "inventory.IndentLine", null=True, blank=True, on_delete=models.PROTECT, related_name="requisition_lines",
        editable=False,
        help_text="The indent line whose shortfall this asks to buy, where stores passed one on (O735). Held "
                  "here, on the dependent side: an indent knows nothing of purchasing.",
    )

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                check=Q(quantity__gt=0), name="requisition_line_quantity_positive"
            ),
        ]

    def __str__(self):
        return f"{self.item} x{self.quantity}"

    LINES_FIXED = "its lines change while it is a draft; what is approved is what is ordered."

    def locked_before_it(self):
        """The requisitions it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        return documents_it_answers_to(self, "requisition")

    @transaction.atomic
    def save(self, *args, **kwargs):
        answer_to_its_document(self, "requisition", **_only_in([RequisitionStatus.DRAFT], self.LINES_FIXED))
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        answer_to_its_document(self, "requisition", **_only_in([RequisitionStatus.DRAFT], self.LINES_FIXED))
        return super().delete(*args, **kwargs)

    def estimated_value(self):
        price = self.estimated_price
        if price is None and self.suggested_vendor_id:
            price = resolve_purchase_price(
                self.item, self.suggested_vendor, quantity=self.quantity, uom=self.uom,
            )
        return round_money(self.quantity * (price or Decimal("0")))

    def quantity_ordered(self):
        """How much of this request has become a real order, net of cancellations."""
        return self.order_lines.exclude(
            order__status=OrderStatus.CANCELLED
        ).aggregate(total=models.Sum("quantity"))["total"] or Decimal("0")

    def quantity_unconfirmed(self):
        """
        How much of this request, in its own unit, no confirmed order has taken over yet (O453): what
        planning counts as requisition supply and a budget as requested. Each side is taken to the item's
        stocking unit before they are subtracted; a line with no item is ordered in its own unit.
        """
        placed = list(on_confirmed_orders(self.order_lines.all()).select_related("uom"))
        if self.item_id is None:
            return max(self.quantity - sum((row.quantity for row in placed), Decimal("0")), Decimal("0"))
        asked = self.item.to_stock_quantity(self.quantity, self.uom or self.item.uom)
        ordered = sum((self.item.to_stock_quantity(row.quantity, row.uom or self.item.uom) for row in placed),
                      Decimal("0"))
        if asked <= 0 or ordered >= asked:
            return Decimal("0")
        if not ordered:
            return self.quantity
        return self.quantity * (asked - ordered) / asked

    def quantity_quoting(self):
        """How much of this request is out for quotes on a request not yet awarded or cancelled."""
        return self.rfq_lines.filter(rfq__status__in=[RfqStatus.DRAFT, RfqStatus.SENT]).aggregate(
            total=models.Sum("quantity"))["total"] or Decimal("0")

    def quantity_open(self):
        """What is left to order or to ask about: nothing or more."""
        return max(self.quantity - self.quantity_ordered() - self.quantity_quoting(), Decimal("0"))


def on_confirmed_orders(order_lines):
    """
    The order lines that have taken over from a requisition: those on a confirmed order.

    One definition for every reader of "what is still only asked for" (O315 in planning, O453 in the
    budget), because the readers used to disagree: the requisition stopped counting a line once it was on
    any order not cancelled, a draft included, while the order side began only at confirmation, so between
    "convert to order" and "confirm" the quantity was in neither. Planning bought it again; a budget read
    90,000 available that a draft order was about to spend. A requisition counts until its order is
    confirmed and the order from then on (received or not), never twice; a draft deleted or an order
    cancelled hands the quantity back to the requisition.

    Handed back whole, because nothing is in hand by then: PurchaseOrder.cancel() refuses while any line
    holds goods net of returns, and a receipt is refused on an order not confirmed, so a cancelled order
    has received nothing (O455). Part received and no more coming is close_short(), which keeps the
    order confirmed. Goods returned on a confirmed order are awaited on it again (quantity_open()).
    """
    return order_lines.filter(order__status=OrderStatus.CONFIRMED)


def hold_requisition_lines(lines):
    """
    Hold the request lines an order is about to be made against, each
    request before its lines, and re-read them, so that what is already on
    order is read after the lock. An award held its RFQ and an order made
    straight from the request held the request: each read nothing ordered,
    and both ordered 10 against a request for 10 (O108). Every path that
    orders a request line takes them here.
    """
    lines = [line for line in lines if line is not None]
    if not transaction.get_connection().in_atomic_block:
        raise RuntimeError("hold_requisition_lines() outside a transaction holds nothing.")
    lock_in_turn([PurchaseRequisition(pk=pk) for pk in sorted({line.requisition_id for line in lines})])
    lock_rows(*lines)


def request_quotes(lines, issue_date=None, response_due=None):
    """
    One request for quotation for what is left of the approved
    requisition lines given: not ordered yet, not already out for
    quotes. The vendor each line had in mind, else the one with the
    agreed price, is invited; the buyer asks others on the request.
    Lines from several requisitions make one request, which then names
    none of them as its own; each line still names its own.
    """
    lines = list(lines)
    with transaction.atomic():
        if lines:
            lock_rows(*lines)
        wanted = []
        for line in lines:
            requisition = line.requisition
            if requisition.status != RequisitionStatus.APPROVED:
                raise ValidationError(
                    f"{requisition} is {requisition.get_status_display().lower()}; "
                    "only an approved requisition is put out for quotes.")
            left = line.quantity_open()
            if left > 0:
                wanted.append((line, left))
        if not wanted:
            raise ValidationError("Every line given is ordered already or out for quotes.")
        requisitions = []
        for line, _ in wanted:
            if line.requisition not in requisitions:
                requisitions.append(line.requisition)
        rfq = RequestForQuotation.objects.create(
            requisition=requisitions[0] if len(requisitions) == 1 else None,
            issue_date=to_date(issue_date) or timezone.localdate(),
            response_due=to_date(response_due),
            currency=Currency.objects.filter(is_base=True).first(),
            description="For " + ", ".join(requisition.number for requisition in requisitions),
        )
        vendors = []
        for line, left in wanted:
            RfqLine.objects.create(rfq=rfq, item=line.item, uom=line.uom, quantity=left,
                                   requisition_line=line, notes=line.notes)
            vendor = line.suggested_vendor or preferred_vendor(line.item, line.requisition.request_date)
            if vendor is not None and vendor not in vendors:
                vendors.append(vendor)
        for vendor in vendors:
            RfqInvitation.objects.create(rfq=rfq, vendor=vendor)
    return rfq


def open_requisition_lines():
    """
    Approved requisition lines with something left to order or to ask
    about, soonest needed first: [{line, ordered, quoting, open, vendor}],
    the vendor being the one the line had in mind or the agreed price's.
    """
    rows = []
    lines = PurchaseRequisitionLine.objects.filter(
        requisition__status=RequisitionStatus.APPROVED,
    ).select_related("requisition__requested_by", "item", "uom", "suggested_vendor").order_by(
        models.F("requisition__needed_by").asc(nulls_last=True), "requisition__number", "id")
    for line in lines:
        ordered, quoting = line.quantity_ordered(), line.quantity_quoting()
        left = line.quantity - ordered - quoting
        if left <= 0:
            continue
        rows.append({
            "line": line, "ordered": ordered, "quoting": quoting, "open": left,
            "vendor": line.suggested_vendor or preferred_vendor(line.item, line.requisition.request_date),
        })
    return rows


class SubcontractComponent(AuditModel):
    """
    A component the company supplies so the vendor can make the line's
    item.

    What this covers is the part that touches purchasing and the ledger:
    components leaving, a finished item arriving, and its cost being
    what the components cost plus what the vendor charged. The routing —
    which machine, for how long — stays with the job worker, and is
    theirs to run; their charge is what it cost.

    These rows used to be typed. That was right while there was no
    manufacturing module and wrong the day there was one: a bill of
    materials already says exactly what goes into a printed fabric, and
    a second hand-written copy of it on a purchase order is a stored
    derived fact that goes stale the first time the specification moves.
    A line that names a bill of materials gets these rows computed from
    it, and they then refuse to be edited by hand.
    """

    order_line = models.ForeignKey(
        "PurchaseOrderLine", related_name="components", on_delete=models.CASCADE
    )
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="supplied_to")
    quantity_per = models.DecimalField(
        max_digits=18, decimal_places=6,
        help_text="How many of this component go into one of the finished item, "
                  "in the component's own stocking unit. Six places, not four: "
                  "a sack's sewing thread is about 0.0012 kg a bag, and four "
                  "places lose a fortieth of it on every sack.",
    )
    is_computed = models.BooleanField(
        default=False, editable=False,
        help_text="Set when a bill of materials works this row out. Such a row "
                  "refuses to be edited by hand: the edit would survive until "
                  "the next rebuild and no longer.",
    )

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                check=Q(quantity_per__gt=0), name="component_quantity_positive"
            ),
            models.UniqueConstraint(
                fields=["order_line", "item"], name="one_component_row_per_item"
            ),
        ]

    def __str__(self):
        return f"{self.quantity_per} x {self.item}"

    # Shared rule B (O623): the issue sends these rows, a receipt consumes them and a return puts back what they
    # say, each reading them as they stand. Changeable once the order was confirmed, a row taken off after a
    # receipt left its motors consumed when the assemblies came back, and one added after it was put back as
    # though it had been used.
    AS_SENT = ("its components are what the job worker is sent, what a receipt consumes and what a return puts "
               "back; they change while the order is still a draft.")

    def locked_before_it(self):
        """
        The orders of the lines it leaves and joins, then those lines, as save() and delete() hold them
        (apps.core.models.answer_to_its_document): the order's status is what is asked.
        """
        lines = documents_it_answers_to(self, "order_line")
        orders = PurchaseOrder._base_manager.filter(lines__in=[line.pk for line in lines]).distinct().order_by("pk")
        return list(orders) + lines

    def _answer_to_its_order(self):
        lock_rows(*self.locked_before_it(), refresh=False)
        answer_to_its_document(
            self, "order_line",
            refused=lambda line: f"{line.order} is {line.order.get_status_display().lower()}: {self.AS_SENT}",
            fixed=lambda line: line.order.status != OrderStatus.DRAFT)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        self._answer_to_its_order()
        if self.is_computed and not getattr(self, "_rebuilding", False):
            raise ValidationError(
                f"{self} is computed from {self.order_line.bom} and cannot be "
                "taken off on its own."
            )
        return super().delete(*args, **kwargs)

    @transaction.atomic
    def save(self, *args, **kwargs):
        """
        A component is specified against one of the finished item, which
        means one of its stocking units. An order line written in another
        unit would multiply every component by a factor nobody wrote down.

        The question belongs here and not on the order line: a line is
        created before its components are attached, so at line-save time
        there is nothing yet to say the line is subcontracted.
        """
        self._answer_to_its_order()
        if self.is_computed and not getattr(self, "_rebuilding", False):
            raise ValidationError(
                f"{self} is computed from {self.order_line.bom}. Change the "
                "bill of materials, or take it off the line."
            )
        line = self.order_line
        if line.item_id and line.uom_id and line.uom_id != line.item.uom_id:
            raise ValidationError(
                f"{line.item} is ordered in {line.uom} on this line but its components "
                f"are specified per {line.item.uom}. Order it in {line.item.uom}."
            )
        super().save(*args, **kwargs)


class BlanketStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    CONFIRMED = "confirmed", "Confirmed"
    CLOSED = "closed", "Closed"


class BlanketOrder(TaxesTakenUnder, AuditModel):
    """
    A negotiated commitment — an agreed price and volume over a period,
    drawn down by releases rather than delivered in one go.

    Standard in distribution and manufacturing procurement, and until now
    inexpressible: the commitment either lived in somebody's filing
    cabinet or was faked as a purchase order that never fully received.
    Faking it is worse than it sounds, because a purchase order that
    stays open forever silently skews every receipt and billing report
    that reads open orders.
    """

    # The states in which its lines take no change (audit_invariants, O442): a closed agreement calls off
    # nothing more.
    CLOSED_STATES = ("closed",)

    number = models.CharField(max_length=32, blank=True, editable=False)
    vendor = models.ForeignKey(Party, on_delete=models.PROTECT, related_name="blanket_orders")
    reference = models.CharField(max_length=64, blank=True)
    start_date = models.DateField()
    end_date = models.DateField()
    currency = models.ForeignKey(
        Currency, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    status = models.CharField(
        max_length=16, choices=BlanketStatus.choices, default=BlanketStatus.DRAFT
    )

    class Meta:
        ordering = ["-start_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["number"], condition=~Q(number=""), name="unique_blanket_order_number"
            )
        ]

    def __str__(self):
        return f"{self.number or f'BPO-draft-{self.pk}'} {self.vendor}"

    def clean(self):
        self._check_terms()

    def _check_terms(self):
        if names_another(self, "vendor"):
            require_role(self.vendor, PartyRole.VENDOR)
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError("A blanket order cannot end before it starts.")

    def save(self, *args, **kwargs):
        self._check_terms()
        if self._state.adding and self.vendor_id and not self.currency_id:
            self.currency = self.vendor.default_currency
        if _whole_save(kwargs):
            # The vendor and terms agreed are what releases are made under.
            _while(self, [BlanketStatus.DRAFT],
                   "an agreement is changed while it is a draft. Close it and agree another.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        _while(self, [BlanketStatus.DRAFT], "only a draft is deleted; a confirmed agreement is closed.")
        return super().delete(*args, **kwargs)

    def total(self):
        return sum((line.committed_value() for line in self.lines.all()), Decimal("0"))

    def covers(self, on_date):
        on_date = to_date(on_date)
        return self.start_date <= on_date <= self.end_date

    def refuse_a_call_off(self, line, vendor, item, order_date, more=True):
        """
        What every call-off of `line` must be, asked by release() of each line it releases, by a purchase order
        line's save() of the agreement line it names, made or moved, and by an order whose vendor or date changes
        (O581): one function, so the paths cannot drift apart again. Calling off more, the agreement is
        confirmed; always, the order is dated within the agreement, to its vendor, and the line is of its item.
        """
        if more:
            self.refuse_calling_off_more()
        order_date = to_date(order_date)
        if not self.covers(order_date):
            raise ValidationError(
                f"This agreement runs {self.start_date:%d %b %Y} to {self.end_date:%d %b %Y}; "
                f"{order_date:%d %b %Y} is outside it."
            )
        if getattr(vendor, "pk", vendor) != self.vendor_id:
            raise ValidationError(f"{self.number or self} is an agreement with {self.vendor}; an order to {vendor} "
                                  "does not call it off.")
        if getattr(item, "pk", item) != line.item_id:
            raise ValidationError(f"{self.number or self} agrees {line.item} on this line; a line of {item} does "
                                  "not call it off.")

    def refuse_calling_off_more(self):
        """
        Asked by release(), and by a release raised or reopened, which call off more just the
        same: raised after the agreement closed, a release took 150 at the price it fixed.
        """
        if self.status != BlanketStatus.CONFIRMED:
            raise ValidationError(
                f"Only a confirmed agreement can be released against; {self.number or self} is "
                f"{self.get_status_display().lower()}.")

    @serialised("status")
    def confirm(self):
        if self.status != BlanketStatus.DRAFT:
            raise ValidationError(f"This agreement is already {self.get_status_display().lower()}.")
        if not self.lines.exists():
            raise ValidationError("Cannot confirm an agreement with no lines.")
        if not self.number:
            self.number = DocumentSequence.next_for(
                "purchasing.blanket", self.start_date,
                name="Blanket Orders", prefix="BPO-",
            )
        self.status = BlanketStatus.CONFIRMED
        self.save(update_fields=["number", "status", "updated_at"])

    @serialised("status")
    def close(self):
        """
        End the agreement early. Releases already made stand — they are
        purchase orders in their own right, and the vendor has committed
        against them.
        """
        if self.status == BlanketStatus.CLOSED:
            raise ValidationError("This agreement is already closed.")
        self.status = BlanketStatus.CLOSED
        self.save(update_fields=["status", "updated_at"])

    @serialised("status")
    def release(self, quantities, order_date=None, expected_date=None):
        """
        Call off part of the commitment as a real purchase order.

        `quantities` is {blanket_line: quantity}. The price comes from the
        agreement, not from today's vendor price: the whole point of
        committing to a volume is that the price is fixed for it.
        """
        order_date = to_date(order_date) or timezone.localdate()
        selected = [(line, Decimal(quantity)) for line, quantity in quantities.items()
                    if Decimal(quantity) > 0]
        if not selected:
            raise ValidationError("Nothing to release.")
        for line, quantity in selected:
            if line.blanket_id != self.pk:
                raise ValidationError("That line belongs to a different agreement.")
            # What any call-off asks, the one function a purchase order line's save() asks too (O581).
            self.refuse_a_call_off(line, self.vendor, line.item, order_date)
            if quantity > line.quantity_remaining():
                raise ValidationError(
                    f"Only {line.quantity_remaining()} of {line.item} is left on this "
                    f"agreement; cannot release {quantity}."
                )

        order = PurchaseOrder.objects.create(
            vendor=self.vendor,
            order_date=order_date,
            reference=self.reference,
            currency=self.currency,
            taxes_taken_under=self.taxes_taken_under,  # its lines' taxes are the agreement's (O446)
        )
        for line, quantity in selected:
            PurchaseOrderLine.objects.create(
                order=order, blanket_line=line, item=line.item, uom=line.uom,
                # At the discount agreed with the price (O97): dropped, 10 @ 100
                # less 5% was released at 1,000.00, not 950.00.
                quantity=quantity, unit_price=line.unit_price, discount_percent=line.discount_percent,
                expected_date=expected_date, given_taxes=line.taxes.all(),
            )
        return order


class BlanketOrderLine(TaxedLineMixin, AuditModel):
    TAX_SIDE = "purchase"  # which of an item's default taxes it takes (O395)
    blanket = models.ForeignKey(BlanketOrder, related_name="lines", on_delete=models.CASCADE)
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="blanket_lines")
    uom = models.ForeignKey(UnitOfMeasure, on_delete=models.PROTECT, related_name="+")
    taxes = models.ManyToManyField(Tax, blank=True, related_name="blanket_lines")

    def party_for_tax(self):
        return self.blanket.vendor

    def __str__(self):
        return f"{self.item} x{self.quantity}"

    # The price and volume agreed: releases already made were priced from
    # these, and the agreement is the record of what was committed.
    LINES_FIXED = "its lines change while it is a draft; releases are priced from them."

    def locked_before_it(self):
        """The agreements it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        return documents_it_answers_to(self, "blanket")

    @transaction.atomic
    def save(self, *args, **kwargs):
        answer_to_its_document(self, "blanket", **_only_in([BlanketStatus.DRAFT], self.LINES_FIXED))
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        answer_to_its_document(self, "blanket", **_only_in([BlanketStatus.DRAFT], self.LINES_FIXED))
        return super().delete(*args, **kwargs)

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=Q(quantity__gt=0), name="blanket_line_quantity_positive"
            ),
        ]

    def committed_value(self):
        return self.net_amount()

    def quantity_released(self):
        """
        Committed volume already called off, net of cancelled releases and
        of what a release closed short never brought.

        A cancelled release gives its volume back: the agreement is a
        commitment to buy, and an order that was called off and then
        called back off again was never bought. Nor was the rest of one
        the vendor closed short: 60 of 100 came, and the agreement went on
        counting all 100, so the 40 could never be called off again.
        """
        return sum((line.volume_called_off() for line in self.order_lines.exclude(
            order__status=OrderStatus.CANCELLED)), Decimal("0"))

    def quantity_remaining(self):
        return self.quantity - self.quantity_released()


class PurchaseApprovalPolicy(AuditModel):
    """
    The thresholds beyond which committing money needs a second pair of
    eyes.

    The mirror of the sales discount policy, and the more important half:
    a sales order gives away margin, a purchase order spends cash. A
    clerk who may raise an order may raise it for any amount, and no role
    check anywhere notices.

    Every threshold is optional, so switching this on does not
    retroactively block every order in the system.
    """

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=128)
    max_order_value = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True,
        help_text="Orders above this total need approval.",
    )
    max_line_value = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True,
        help_text="Catches one very large line inside an otherwise ordinary order.",
    )
    require_approval_without_vendor_price = models.BooleanField(
        default=False,
        help_text="Need approval when a line's price was typed in rather than taken "
                  "from an agreed vendor price.",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]
        verbose_name_plural = "purchase approval policies"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        # One policy is in force: active() reads the first.
        with transaction.atomic():
            only_one(self, "is_active")
            super().save(*args, **kwargs)

    @classmethod
    def active(cls):
        return cls.objects.filter(is_active=True).first()

    def authorised_groups(self, amount):
        """The groups whose limit reaches this amount."""
        return [tier.group for tier in self.tiers.all() if tier.covers(amount)]


class Budget(AuditModel):
    """
    What may be spent on an account over a period, and what is already
    spoken for.

    The point is commitment, not the limit. A ledger tells you what has
    been spent; by then the money is gone. A budget that only counts
    posted bills reports a department as healthy right up to the month a
    year of purchase orders lands on it at once.
    """

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=128)
    account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name="budgets",
        help_text="The expense account this budget governs.",
    )
    start_date = models.DateField()
    end_date = models.DateField()
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-start_date", "code"]
        constraints = [
            models.CheckConstraint(check=Q(amount__gt=0), name="budget_amount_positive"),
        ]

    def __str__(self):
        return f"{self.code} {self.name}"

    def clean(self):
        self._check_span()

    def save(self, *args, **kwargs):
        # In save() as well: ModelSerializer never calls clean(), and the
        # office writes through the API. Only the admin ever asked this.
        self._check_span()
        super().save(*args, **kwargs)

    def _check_span(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError("A budget cannot end before it starts.")

    def covers(self, on_date):
        on_date = to_date(on_date)
        return self.start_date <= on_date <= self.end_date

    @classmethod
    def for_account(cls, account, on_date):
        if account is None:
            return None
        on_date = to_date(on_date) or timezone.localdate()
        return cls.objects.filter(
            account=account, is_active=True,
            start_date__lte=on_date, end_date__gte=on_date,
        ).first()

    def spent(self):
        """
        Posted bills coded to this budget, less debit notes.

        Read from the bills rather than from the ledger account, because
        the ledger is the wrong place to ask. Stocked goods post to
        inventory and GRNI and only reach an expense account when they
        are sold, so a budget watching the account would report every
        stock purchase as free — which is precisely the spend a
        purchasing budget exists to govern. The same reason revenue is
        reported from invoices rather than from the revenue account.
        """
        lines = BillLine.objects.filter(
            bill__posted=True,
            bill__bill_date__gte=self.start_date,
            bill__bill_date__lte=self.end_date,
        ).select_related("bill", "charge")
        total = Decimal("0")
        for line in lines:
            if self._account_for(line) != self.account:
                continue
            # A debit note gives the money back to the budget it came from.
            sign = Decimal("-1") if line.bill.is_debit_note() else Decimal("1")
            # In the base currency, at the rate the bill posted at, as the budget is (O293).
            total += sign * in_base(line.net_amount(), line.bill.currency, line.bill.bill_date,
                                    rate=line.bill.exchange_rate)
        return total

    def committed(self):
        """
        Confirmed orders not yet billed — agreed, and not yet in the
        ledger.

        Counted from the order rather than the bill because that is the
        moment the company loses the ability to change its mind for free.
        """
        lines = PurchaseOrderLine.objects.filter(
            order__status=OrderStatus.CONFIRMED,
            order__order_date__gte=self.start_date,
            order__order_date__lte=self.end_date,
        ).select_related("order", "item")
        total = Decimal("0")
        for line in lines:
            if self._account_for(line) != self.account:
                continue
            unbilled = max(line.quantity_unbilled(), Decimal("0"))
            if unbilled <= 0:
                continue
            share = unbilled / line.quantity if line.quantity else Decimal("0")
            value = line.order.in_base(line.net_amount() * share)
            if value is not None:  # an order with no rate on its date is named by unweighed(), not counted
                total += value
        return total

    def unweighed(self):
        """
        The confirmed orders committed() leaves out, each in words: a foreign order with no exchange
        rate on its date has no base figure, and one such order must not make every budget read fail
        (review of O293). Said wherever the budget's figures are shown or weighed.
        """
        lines = PurchaseOrderLine.objects.filter(
            order__status=OrderStatus.CONFIRMED,
            order__order_date__gte=self.start_date,
            order__order_date__lte=self.end_date,
        ).select_related("order", "order__currency", "item").order_by("order_id", "pk")
        said = {}
        for line in lines:
            if line.order_id in said or self._account_for(line) != self.account:
                continue
            gap = line.order.unweighed()
            if gap:
                said[line.order_id] = gap
        return list(said.values())

    def requested(self):
        """
        Approved requisitions not yet on a confirmed order — asked for, not yet agreed: what committed()
        does not count yet (on_confirmed_orders). Netted by every order not cancelled, a draft order took
        the request out of here a step before committed() took it in (O453).
        """
        # Ordered too: a requisition reads "ordered" as soon as a draft order takes all of it.
        lines = PurchaseRequisitionLine.objects.filter(
            requisition__status__in=(RequisitionStatus.APPROVED, RequisitionStatus.ORDERED),
            requisition__request_date__gte=self.start_date,
            requisition__request_date__lte=self.end_date,
        ).select_related("requisition", "item")
        total = Decimal("0")
        for line in lines:
            if self._requisition_account(line) != self.account:
                continue
            outstanding = line.quantity_unconfirmed()
            if outstanding <= 0 or line.estimated_price is None:
                continue
            total += round_money(outstanding * line.estimated_price)
        return total

    def available(self):
        return self.amount - self.spent() - self.committed() - self.requested()

    def _account_for(self, line):
        if line.expense_account_id:
            return line.expense_account
        if line.is_charge():
            return line.charge.expense_account
        return None

    def _requisition_account(self, line):
        # The requester codes the line to an account, the same way the
        # order line is coded. Without one it belongs to no budget rather
        # than silently to all of them.
        return line.expense_account


class ReorderRule(AuditModel):
    """
    When to buy more of something, and how much.

    This is the loop that connects purchasing to the rest of the system.
    Without it, `preferred_vendor()` and the agreed `lead_time_days` were
    each read in exactly one place and did nothing the rest of the time —
    configuration that looked like a feature.
    """

    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name="reorder_rules")
    warehouse = models.ForeignKey(
        Warehouse, on_delete=models.CASCADE, related_name="reorder_rules"
    )
    minimum = models.DecimalField(
        max_digits=18, decimal_places=4,
        help_text="Order when projected stock falls to or below this.",
    )
    target = models.DecimalField(
        max_digits=18, decimal_places=4,
        help_text="Order enough to bring projected stock back up to this.",
    )
    multiple_of = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True,
        help_text="Round the order up to a whole case, pallet or bag size.",
    )
    minimum_order_quantity = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True,
        help_text="The least anybody will sell, or the least worth making. "
                  "Read by the plan: a vendor with a one-tonne minimum does "
                  "not deliver two hundred kilos because that is what the "
                  "arithmetic asked for.",
    )
    maximum_order_quantity = models.DecimalField(
        max_digits=18, decimal_places=4, null=True, blank=True,
        help_text="The most that goes into one order — a silo, a mixer or a "
                  "lorry. A requirement larger than this is split into several "
                  "orders for the same date rather than one nobody can take.",
    )
    order_period_days = models.PositiveIntegerField(
        default=0,
        help_text="Order once for this many days of demand instead of once per "
                  "shortage. Nought is lot for lot, which is exact and raises "
                  "twelve orders for twelve daily call-offs; a week turns those "
                  "into two and carries a little stock for the privilege.",
    )
    vendor = models.ForeignKey(
        Party, null=True, blank=True, on_delete=models.PROTECT, related_name="reorder_rules",
        help_text="Buy from this vendor. Left empty, the preferred or cheapest agreed "
                  "price decides.",
    )
    requested_by = models.ForeignKey(
        Party, null=True, blank=True, on_delete=models.PROTECT, related_name="reorder_rules_asked",
        help_text="The employee the night's requisition for this rule comes from (manage.py reorder_nightly). "
                  "Blank on a new rule, the employee whose login makes it. Left blank, the night drafts nothing "
                  "for it and fails saying so.",
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["item", "warehouse"]
        constraints = [
            models.CheckConstraint(check=Q(minimum__gte=0), name="reorder_minimum_not_negative"),
            models.CheckConstraint(
                check=Q(minimum_order_quantity__isnull=True)
                | Q(minimum_order_quantity__gt=0),
                name="reorder_minimum_order_quantity_positive",
            ),
            models.CheckConstraint(
                check=Q(maximum_order_quantity__isnull=True)
                | Q(maximum_order_quantity__gt=0),
                name="reorder_maximum_order_quantity_positive",
            ),
            models.UniqueConstraint(
                fields=["item", "warehouse"], name="one_reorder_rule_per_item_and_warehouse"
            ),
        ]

    def __str__(self):
        return f"{self.item} at {self.warehouse}: {self.minimum} / {self.target}"

    def clean(self):
        self._check_levels()

    def save(self, *args, **kwargs):
        # In save() as well: ModelSerializer never calls clean(), and the
        # office writes through the API. Only the admin ever asked this.
        if self._state.adding and not self.requested_by_id and self.created_by_id:
            from apps.core.scoping import party_of

            party = party_of(self.created_by)
            if party is not None and party.role_assignments.filter(role=PartyRole.EMPLOYEE).exists():
                self.requested_by = party
        self._check_levels()
        super().save(*args, **kwargs)

    def _check_levels(self):
        if self.requested_by_id and names_another(self, "requested_by"):
            require_role(self.requested_by, PartyRole.EMPLOYEE)
        if self.target is not None and self.minimum is not None and self.target < self.minimum:
            raise ValidationError("The target cannot be below the minimum.")
        least, most = self.minimum_order_quantity, self.maximum_order_quantity
        if least is not None and most is not None and most < least:
            raise ValidationError(
                f"The most that goes into one order ({most}) is less than the "
                f"least anybody will supply ({least}), so no order is possible."
            )
        if most is not None and self.multiple_of and most < self.multiple_of:
            raise ValidationError(
                f"One order holds at most {most} and the smallest whole unit "
                f"is {self.multiple_of}, so every order would be refused by "
                "one rule or the other."
            )
        if self.vendor_id and names_another(self, "vendor"):
            require_role(self.vendor, PartyRole.VENDOR)

    def on_order(self):
        """
        Confirmed purchases not yet received, into this warehouse, or naming
        none where this is the default receiving warehouse (O415).

        Counted because ordering again for stock already on its way is
        how a reorder rule turns one shortage into two months of excess.
        """
        lines = PurchaseOrderLine.objects.filter(
            item=self.item, order__status=OrderStatus.CONFIRMED, charge__isnull=True,
            # A drop-ship goes to the customer, never onto this shelf.
            order__drop_ship_for__isnull=True,
        ).filter(Warehouse.named_or_defaulted(self.warehouse)).select_related("uom")
        # In the stocking unit, as requisitioned() counts: a requisition for 0.085 t ordered as 0.085 t moved 85 kg
        # out of requisitioned() and 0.085 into this, and the night asked for 84.915 kg a second time.
        return sum((self.item.to_stock_quantity(line.quantity_open(), line.uom or self.item.uom) for line in lines),
                   Decimal("0"))

    def requisitioned(self):
        """
        Asked for on requisitions still asking (not rejected or cancelled) that no confirmed order has taken over
        yet, into this warehouse or naming none where this is the default receiving one, in the stocking unit.

        quantity_unconfirmed(), purchasing's one reading of "still only asked for" (on_confirmed_orders), which
        planning and a budget read too: a requisition counts until its order is confirmed and on_order() from then
        on, never both and never neither. Counted because a rule that cannot see the requisition it drafted last
        night drafts it again tonight (audit shape 5): the same night run twice, or a hand raise after it, asked
        for the same 85 twice.
        """
        lines = PurchaseRequisitionLine.objects.filter(item=self.item).filter(LIVE_REQUISITION).filter(
            Warehouse.named_or_defaulted(self.warehouse)).select_related("uom")
        return sum((self.item.to_stock_quantity(line.quantity_unconfirmed(), line.uom or self.item.uom)
                    for line in lines), Decimal("0"))

    def committed(self):
        """Confirmed sales still to ship from this warehouse: not what a vendor drop-ships."""
        from apps.sales.models import OrderStatus as SalesOrderStatus
        from apps.sales.models import SalesOrderLine, quantities_awaited

        lines = list(SalesOrderLine.objects.filter(
            item=self.item, order__status=SalesOrderStatus.CONFIRMED, charge__isnull=True
        ).filter(Warehouse.named_or_defaulted(self.warehouse)).select_related("uom"))
        awaited = quantities_awaited(lines)
        # In the stocking unit, as the shelf and on_order() count: a line sold in tonnes is a thousand kilos each.
        return sum(
            (self.item.to_stock_quantity(line.quantity_to_ship(awaited[line.pk]), line.uom or self.item.uom)
             for line in lines),
            Decimal("0"),
        )

    def projected(self):
        """
        What will be on hand once everything already agreed or asked for has happened: on hand, plus what is on
        order and what is already asked for on a requisition (requisitioned()), less the confirmed sales still to
        ship.

        On hand, not available: a reservation is held for a confirmed sale that committed() already takes off,
        and netting both ordered the same stock twice (O687), the double count planning avoids by reading on
        hand too (apps/planning/mrp.py). A shelf nobody may pick from holds nothing here, as available_at says.
        """
        return self.on_hand() + self.on_order() + self.requisitioned() - self.committed()

    def on_hand(self):
        """
        The shelf projected() starts from, and what the reorder screen and the night's requisition note show
        beside it (O830): on hand, not available. Shown net of reservations beside Committed, reserved stock was
        taken off twice on the screen, and On hand + On order + Requisitioned - Committed did not come to the
        Projected shown.
        """
        if self.warehouse.nobody_picks_from():
            return Decimal("0")
        return Decimal(self.item.on_hand_at(self.warehouse))

    def shortfall(self):
        projected = self.projected()
        if projected > self.minimum:
            return Decimal("0")
        return self.target - projected

    def suggested_quantity(self):
        shortfall = self.shortfall()
        if shortfall <= 0:
            return Decimal("0")
        if not self.multiple_of:
            return shortfall
        multiples = (shortfall / self.multiple_of).to_integral_value(rounding=ROUND_CEILING)
        return multiples * self.multiple_of

    def suggested_vendor(self, on_date=None):
        return self.vendor or preferred_vendor(self.item, on_date)


class ApprovalTier(AuditModel):
    """
    Who may sign off up to what.

    A policy with thresholds but no tiers asks "does this need approval"
    and never "from whom", so one approve() served a team leader and the
    board alike. The amount that triggers a second pair of eyes and the
    seniority of that pair are different questions, and only the first
    was being asked.
    """

    policy = models.ForeignKey(
        "PurchaseApprovalPolicy", on_delete=models.CASCADE, related_name="tiers"
    )
    group = models.ForeignKey(
        "auth.Group", on_delete=models.PROTECT, related_name="+",
        help_text="Members of this group may approve up to the limit.",
    )
    up_to_amount = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True,
        help_text="Leave empty for no ceiling — the final tier.",
    )

    class Meta:
        ordering = ["up_to_amount", "id"]
        constraints = [
            models.CheckConstraint(
                check=Q(up_to_amount__isnull=True) | Q(up_to_amount__gt=0),
                name="approval_tier_limit_positive",
            ),
            models.UniqueConstraint(
                fields=["policy", "group"], name="one_tier_per_group_and_policy"
            ),
        ]

    def __str__(self):
        ceiling = self.up_to_amount if self.up_to_amount is not None else "unlimited"
        return f"{self.group} up to {ceiling}"

    def covers(self, amount):
        return self.up_to_amount is None or amount <= self.up_to_amount


class FulfilmentStatus(models.TextChoices):
    NONE = "none", "None"
    PARTIAL = "partial", "Partial"
    FULL = "full", "Full"


class SettlementStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    UNPAID = "unpaid", "Unpaid"
    PARTIAL = "partial", "Partially paid"
    PAID = "paid", "Paid"


class BillPolicy(models.TextChoices):
    RECEIVED = "received", "Bill what has been received"
    ORDERED = "ordered", "Bill the whole order"


class OrderStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    CONFIRMED = "confirmed", "Confirmed"
    CANCELLED = "cancelled", "Cancelled"


class PurchaseOrder(Extensible, TaxesTakenUnder, TaxedDocumentMixin, ChangesWithinItsApproval, ApprovableMixin, AuditModel):
    # The states in which its lines take no change (audit_invariants, O442): a confirmed order changes
    # within its approval; a cancelled one does not.
    CLOSED_STATES = ("cancelled",)

    number = models.CharField(max_length=32, blank=True, editable=False)
    vendor = models.ForeignKey(Party, on_delete=models.PROTECT, related_name="purchase_orders")
    order_date = models.DateField()
    reference = models.CharField(
        max_length=64, blank=True, help_text="The vendor's own quote or reference, if any."
    )
    # The order's number in the books it came from, when it came in with the order book at go-live (O713), kept
    # apart from `reference`, the vendor's own. Blank for an order raised here; written by the import alone.
    old_number = models.CharField(max_length=64, blank=True, default="",
                                  help_text="The order's number in the old books, when it came in at go-live.")
    status = models.CharField(max_length=16, choices=OrderStatus.choices, default=OrderStatus.DRAFT)
    currency = models.ForeignKey(Currency, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    exchange_rate = models.DecimalField(
        max_digits=18, decimal_places=8, null=True, blank=True, editable=False,
        help_text="The rate to the base currency on the order's day, as the rate table stood when it was "
                  "confirmed (O825): a fact of the order, which its later readers (the scorecard) take, so a "
                  "rate corrected afterwards does not re-value it. 1 in the base currency; blank on a draft.",
    )
    shipping_note = models.CharField(
        max_length=255, blank=True,
        help_text="Where the vendor should deliver, when it is not to the company.",
    )
    drop_ship_for = models.ForeignKey(
        "sales.SalesOrder", null=True, blank=True, on_delete=models.PROTECT,
        related_name="drop_ship_orders",
        help_text="Set when this order exists only to ship a sales order direct from "
                  "the vendor.",
    )
    subcontract_warehouse = models.ForeignKey(
        Warehouse, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Where components sit while the subcontractor holds them. Still the "
                  "company's stock — it has only moved, not been sold.",
    )
    drawn_from = models.ForeignKey(
        Warehouse, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="The vendor's consignment bay this order drew its goods from, when it is a consignment draw "
                  "(draw_consignment): where put_back_on_consignment returns them. Set by the draw alone.",
    )
    bill_policy = models.CharField(
        max_length=16, choices=BillPolicy.choices, default=BillPolicy.RECEIVED,
        help_text="Accept a bill for the whole order, or only for what has actually arrived.",
    )
    buyer = models.ForeignKey(
        Party, null=True, blank=True, on_delete=models.PROTECT, related_name="purchase_orders_bought",
        help_text="The employee who chases this order with the vendor: whose lines the pending-lines report "
                  "lists under them. Blank on a new order, the employee whose login raises it. Changed at any "
                  "time: who chases an order is not a term of it.",
    )
    # The terms the order was placed on, as the vendor's stood that day: facts of the order, printed on it,
    # and what its bills take, never re-read from the vendor afterwards.
    payment_terms = models.ForeignKey(PaymentTerms, null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    freight_terms = models.CharField(max_length=16, choices=FreightTerms.choices, blank=True)
    incoterm = models.CharField(max_length=3, choices=Incoterm.choices, blank=True)
    port_of_loading = models.CharField(max_length=64, blank=True)
    approved_figures = models.JSONField(
        null=True, blank=True, editable=False,
        help_text="What the approval covered, as the order stood when it was given: the total, each line's "
                  "value and its price a unit. A confirmed order changes within it; past it, it is refused "
                  "(apps.core.approvals.ChangesWithinItsApproval).",
    )

    class Meta:
        ordering = ["-order_date", "-id"]
        indexes = [models.Index(fields=["order_date", "id"], name="purchase_order_by_date")]
        permissions = [
            ("approve_purchaseorder", "Can approve orders that breach the spend policy"),
        ]
        constraints = [
            # Drafts all carry an empty number until confirmed, so uniqueness
            # can only apply once one has been assigned.
            models.UniqueConstraint(
                fields=["number"], condition=~Q(number=""), name="unique_purchase_order_number"
            )
        ]

    def render_pdf(self):
        from .documents import render_purchase_order_pdf

        return render_purchase_order_pdf(self)

    def email_to_vendor(self, to=None, subject=None, body=None, user=None):
        """The order to the vendor, once confirmed. Returns the address used."""
        from apps.core.mail import send_document

        if self.status != OrderStatus.CONFIRMED:
            raise ValidationError("Only a confirmed order is sent to the vendor.")
        return send_document(self, self.vendor, "Purchase order", to=to, subject=subject, body=body, user=user)

    def __str__(self):
        return f"{self.number or f'PO-draft-{self.pk}'} {self.vendor}"

    def clean(self):
        self._check_vendor()

    def _check_vendor(self):
        if names_another(self, "vendor"):
            require_role(self.vendor, PartyRole.VENDOR)
        if self.buyer_id and names_another(self, "buyer"):
            require_role(self.buyer, PartyRole.EMPLOYEE)

    def _default_buyer(self):
        """Blank on a new order, whoever's login raises it, where that login is an employee's."""
        from apps.core.scoping import party_of

        if self.buyer_id or not self.created_by_id:
            return
        party = party_of(self.created_by)
        if party is not None and party.role_assignments.filter(role=PartyRole.EMPLOYEE).exists():
            self.buyer = party

    # Shared rule A (apps.core.models.refuse_changing_what_moved), the mirror
    # of the sales order's: confirmed with one vendor in one currency, with
    # its standing and budgets asked, it is not moved to another unasked.
    # And the customer's order it delivers to (O173): re-pointed after the
    # receipt, the return looked for its delivery on the other order, found
    # none, and left the customer's line shipped.
    FROZEN_ONCE_MOVED = {"vendor": CONFIRMED, "currency": CONFIRMED, "drop_ship_for": CONFIRMED}

    def what_moved_against_it(self, kind):
        if kind == CONFIRMED:
            stored = PurchaseOrder.objects.filter(pk=self.pk).values_list("status", flat=True).first()
            return "" if stored in (None, OrderStatus.DRAFT) else f"been {OrderStatus(stored).label.lower()}"
        received = self.goods_receipts.filter(posted=True).first()
        if received is not None:
            return f"received goods on {received.number}"
        billed = Bill.objects.filter(posted=True).filter(
            Q(purchase_order=self) | Q(lines__order_line__order=self)).first()
        if billed is not None:
            return f"been billed on {billed.number}"
        return ""

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self._state.adding:
            self._default_buyer()
        self._check_vendor()
        before = None
        if self._state.adding and self.vendor_id:
            if not self.currency_id:
                self.currency = self.vendor.default_currency
            self.payment_terms = self.payment_terms or self.vendor.payment_terms
            profile = vendor_profile(self.vendor_id)
            if profile:
                self.freight_terms = self.freight_terms or profile.freight_terms
                self.incoterm = self.incoterm or profile.incoterm
                self.port_of_loading = self.port_of_loading or profile.port_of_loading
        elif self.pk:
            # Under its own lock: receipts and bills post under it.
            refuse_changing_what_moved(self, lambda: lock_rows(self, refresh=False))
            before = PurchaseOrder.objects.filter(pk=self.pk).values(
                "freight_terms", "incoterm", "vendor_id", "order_date").first()
            if before and (before["vendor_id"], before["order_date"]) != (self.vendor_id, to_date(self.order_date)):
                # Its call-offs, to another vendor or on another day: what release() asks of each (O581).
                for line in self.lines.filter(blanket_line__isnull=False).select_related(
                        "blanket_line__blanket__vendor", "blanket_line__item", "item"):
                    line.blanket_line.blanket.refuse_a_call_off(line.blanket_line, self.vendor, line.item,
                                                                self.order_date, more=False)
            if (before and (before["freight_terms"], before["incoterm"]) != (self.freight_terms, self.incoterm)
                    and GoodsReceipt.objects.filter(purchase_order=self, posted=True).exists()):
                # Goods have travelled, and been paid for in the freight, on the terms the order printed.
                raise ValidationError(f"{self} has goods in; its freight terms and Incoterm cannot change now.")
        super().save(*args, **kwargs)
        if before and before["vendor_id"] != self.vendor_id:
            self._retake_the_tolerances(before["vendor_id"])

    def _retake_the_tolerances(self, old_vendor_id):
        """
        A draft moved to another vendor (O826): each line whose tolerance is the one the old vendor's terms gave
        takes the new vendor's, as a line moved to another item takes that item's. A term agreed with one supplier
        is not a term of an order with another: 10,000 kg at a 2% agreed with A was receivable to 10,200 from B,
        who agreed 0.5%. A tolerance that differs from the old vendor's was typed on the line, and stays.
        Only a draft changes vendor (FROZEN_ONCE_MOVED), so no receipt has read the old figure.
        """
        for line in self.lines.select_related("item", "charge").order_by("pk"):
            if line.item_id is None or line.takes_no_tolerance():
                continue
            if line.receiving_tolerance_percent != tolerance_for(line.item, old_vendor_id):
                continue
            agreed = tolerance_for(line.item, self.vendor_id)
            if agreed != line.receiving_tolerance_percent:
                line.receiving_tolerance_percent = agreed
                line.save(update_fields=["receiving_tolerance_percent", "updated_at"])

    def approval_reasons(self):
        reasons = []
        profile = vendor_profile(self.vendor_id)
        if profile and profile.standing == VendorStanding.TRIAL:
            reasons.append(f"{self.vendor} is on trial ({profile.standing_reason}): an order to them is approved first.")
        if PurchaseApprovalPolicy.active() is None:
            return reasons
        reasons += [words for _path, _value, _low, words in self.policy_breaches()]
        gap = self.unweighed()
        if gap:
            reasons.append(gap)
        for line in self.lines.all():
            account = line.expense_account or (
                line.charge.expense_account if line.is_charge() else None
            )
            budget = Budget.for_account(account, self.order_date)
            if budget is None:
                continue
            value = self.in_base(line.net_amount())  # a budget is a base figure (O293)
            if value is not None and value > budget.available():
                reasons.append(
                    f"'{line.label()}' is {value}{in_the_base(self)} against {budget.available()} "
                    f"left on budget {budget.code}."
                    + "".join(f" It leaves out {words}." for words in budget.unweighed())
                )
        return reasons

    def policy_figures(self):
        """
        What the policy weighs, as the order stands: the total and each line's value at the most they may come to
        with each line's receiving tolerance (O733), and each line's price a unit.
        """
        lines = list(self.lines.all())
        return {"total": self.in_base(self.total_at_its_most(lines)),
                "lines": {line.pk: self.in_base(line.at_its_most().total()) for line in lines},
                "prices": {line.pk: net_unit_price(line) for line in lines}}

    def total_at_its_most(self, lines=None):
        """
        What this order may come to: its total, and on each line what its receiving tolerance lets be received and
        billed over its quantity (O733), its taxes with it. What the approval policy and its tiers weigh: an approver
        is shown what may be billed, not only what was typed.
        """
        def owed(line):  # as the document's total counts a line: tax the company pays itself left out
            return line.net_amount() + sum((amount for tax, amount in line.tax_amounts() if not tax.reverse_charge),
                                           Decimal("0"))

        lines = list(self.lines.all()) if lines is None else lines
        return self.total() + sum((owed(line.at_its_most()) - owed(line) for line in lines
                                   if line.at_its_most() is not line), Decimal("0"))

    def in_base(self, amount):
        """
        A figure of this order in the base currency, at its own date's rate, as limits and budgets are
        (O293); None where no rate stands that day (confirming it is refused; readers name the gap).
        """
        return base_or_none(amount, self.currency, self.order_date)

    def unweighed(self):
        """Why the policy and budgets cannot weigh this order in the base currency, or None."""
        if self.currency_id and not self.currency.is_base and self.total_in_base() is None:
            return no_rate(self.currency, self.order_date) + f": {self} is not weighed against the policy or budgets"
        return None

    def total_in_base(self):
        return self.in_base(self.total())

    def policy_breaches(self):
        """
        Each figure past the policy, as confirming asks it and as a confirmed
        order's change is weighed (ChangesWithinItsApproval). The budget is
        asked on its own, under its lock (PurchaseOrderLine.save).
        """
        policy = PurchaseApprovalPolicy.active()
        if policy is None:
            return []
        from apps.core.api import plain

        breaches = []
        lines = list(self.lines.all())
        # At the most each line may come to with its receiving tolerance (O733), said so where it is more.
        total = self.in_base(self.total_at_its_most(lines))
        widened = " with its receiving tolerance" if total != self.total_in_base() else ""
        if policy.max_order_value is not None and total is not None and total > policy.max_order_value:
            breaches.append((("total",), total, False,
                             f"The order {'may come to' if widened else 'is'} {total}{in_the_base(self)}{widened}, "
                             f"above the {policy.max_order_value} limit."))
        if policy.max_line_value is not None:
            for line in lines:
                most = line.at_its_most()
                value = self.in_base(most.total())
                if value is not None and value > policy.max_line_value:
                    breaches.append((("lines", line.pk), value, False,
                                     f"'{line.label()}' " + (f"may come to {value}{in_the_base(self)} with its "
                                                             f"{plain(line.receiving_tolerance())}% receiving "
                                                             "tolerance" if most is not line
                                                             else f"is {value}{in_the_base(self)}")
                                     + f", above the {policy.max_line_value} line limit."))
        if policy.require_approval_without_vendor_price:
            for line in lines:
                if line.is_charge():
                    continue
                # An agreed price excuses only a line priced within it: agreed 5.00 and
                # typed 50.00 was priced by hand all the same (O99).
                over = line.price_against_agreement()
                if over is None:
                    words = f"'{line.label()}' was priced by hand, not from an agreed vendor price."
                elif over > 0:
                    words = (f"'{line.label()}' is priced at {priced(line)}, above the "
                             f"{format(line.agreed_price().normalize(), 'f')} agreed with {self.vendor}.")
                else:
                    continue
                breaches.append((("prices", line.pk), net_unit_price(line), False, words))
        return breaches

    def can_be_approved(self):
        if self.status == OrderStatus.CANCELLED:
            raise ValidationError("A cancelled order cannot be approved.")
        return True

    def check_approver(self, by):
        """
        Refuse an approver whose authority does not reach this order.

        A policy with no tiers authorises anyone, so switching tiers on is
        a deliberate act rather than something that silently locks every
        buyer out on the day someone saves a policy.
        """
        policy = PurchaseApprovalPolicy.active()
        if policy is None or not policy.tiers.exists():
            return
        # The tiers' limits are base figures (O293), weighed at what the order may come to with its tolerances (O733).
        total = in_base(self.total_at_its_most(), self.currency, self.order_date)
        groups = policy.authorised_groups(total)
        if by is None:
            raise ValidationError(
                f"An order of {total}{in_the_base(self)} needs a named approver from "
                + ", ".join(str(group) for group in groups) + "."
            )
        if by.is_superuser:
            return
        if not by.groups.filter(pk__in=[group.pk for group in groups]).exists():
            raise ValidationError(
                f"{by} cannot approve {total}{in_the_base(self)}. That needs "
                + (", ".join(str(group) for group in groups) or "a higher limit than any "
                   "tier grants") + "."
            )

    @serialised("status")
    def confirm(self):
        """
        Commit to the order. Until this happens it is a shopping list, and
        goods arriving against a shopping list are goods nobody agreed to
        buy — the purchasing mirror of confirming a sales order, and like it
        one at a time: two clicks confirmed twice and spent two numbers.
        """
        profile = vendor_profile(self.vendor_id)
        if profile and profile.standing == VendorStanding.BLOCKED:
            raise ValidationError(f"{self.vendor} is blocked ({profile.standing_reason}): no new order is "
                                  "placed with them until purchasing lifts it.")
        if self.status == OrderStatus.CONFIRMED:
            raise ValidationError("This order is already confirmed.")
        if self.status == OrderStatus.CANCELLED:
            raise ValidationError("A cancelled order cannot be confirmed.")
        if not self.lines.exists():
            raise ValidationError("Cannot confirm an order with no lines.")
        # Weighed in the base currency at its own date's rate, or not confirmed (review of O293).
        in_base(self.total(), self.currency, self.order_date)
        from apps.accounting.gst import refuse_untaxed_lines

        refuse_untaxed_lines(self.lines.all(), self.vendor, f"{self.number or 'This order'} is not confirmed",
                             purchase=True)
        if PurchaseApprovalPolicy.active() is not None:
            # What is left on a budget weighs every confirmed order on it: two
            # confirmed at once each found it all there.
            lock_rows(*{line.budget() for line in self.lines.all()} - {None}, refresh=False)
        if self.approval_status() == ApprovalStatus.PENDING:
            raise ValidationError(
                "This order needs approval before it can be confirmed: "
                + " ".join(self.approval_reasons())
            )
        if not self.number:
            self.number = DocumentSequence.next_for(
                "purchasing.order", self.order_date, name="Purchase Orders", prefix="PO-"
            )
        self.status = OrderStatus.CONFIRMED
        # The rate it was weighed at, kept (O825): asked above, so a foreign order has one by here.
        self.exchange_rate = (Decimal("1") if not self.currency_id or self.currency.is_base
                              else self.currency.rate_on(self.order_date))
        self.save(update_fields=["number", "status", "exchange_rate", "updated_at"])

    def delete(self, *args, **kwargs):
        """
        Takes the order before the cascade reaches its lines, in a transaction of its own (O456). The API
        holds the order first; a management command or a shell did not, and the lock-order sentinel
        refused the line deleted before its order.
        """
        with transaction.atomic():
            lock_rows(self, deleting=True)
            return super().delete(*args, **kwargs)

    def refused_cancelling(self):
        """
        Why this order cannot be cancelled, or "". cancel() refuses for exactly these and the screen offers no
        Cancel while one stands (O681, as SalesOrder.refused_cancelling).
        """
        if self.status == OrderStatus.CANCELLED:
            return "This order is already cancelled."
        # A draft receipt sharing a truck with another order's (O827): once any receipt on the truck posts, the net
        # is split counting this one, which then can neither leave the truck nor be deleted, and on a cancelled
        # order cannot post either. Cancelled first, it was stuck for good.
        for receipt in (self.goods_receipts.filter(posted=False, reverses__isnull=True, weighing__isnull=False)
                        .select_related("weighing").order_by("pk")):
            others = list(GoodsReceipt.objects.filter(weighing_id=receipt.weighing_id, reverses__isnull=True)
                          .exclude(pk=receipt.pk).order_by("pk"))
            if not others:
                continue
            name = receipt.number or "The draft receipt"
            if any(other.posted for other in others):
                return (f"{name} sits on {receipt.weighing.number}, whose net was split counting it when "
                        f"{next(other.number for other in others if other.posted)} posted: post it as it stands "
                        "and return what did not come, then cancel this order.")
            return (f"{name} shares {receipt.weighing.number} with "
                    f"{', '.join(other.number or 'a draft' for other in others)}: take it off the truck or delete "
                    "it before cancelling this order.")
        for line in self.lines.all():
            if line.quantity_received():
                return ("Goods have been received against this order and it cannot be cancelled. "
                        "Return them instead.")
            # Billed before anything came (an order billed as ordered, a freight charge): the bill
            # is owed whatever the order says. Sales refuses an invoiced order the same way; this
            # side asked only about goods, and a blanket agreement got back volume it had billed.
            if line.quantity_billed():
                return (f"{line.label()} has been billed and the order cannot be cancelled. Raise a debit "
                        "note on the bill first.")
        # Paid up front is billed, as sales asks of a deposit: cancelled, nothing would draw
        # the prepayment down, and the vendor would hold it with nobody asking for it back.
        held = [prepayment for prepayment in self.prepayments() if prepayment.prepayment_unapplied() > 0]
        if held:
            return (f"Prepayment {', '.join(prepayment.number for prepayment in held)} still holds "
                    f"{sum(prepayment.prepayment_unapplied() for prepayment in held)} on this order. "
                    "Raise a debit note for it before cancelling.")
        return ""

    @serialised("status")
    @takes_back
    def cancel(self):
        refused = self.refused_cancelling()
        if refused:
            raise ValidationError(refused)
        self.status = OrderStatus.CANCELLED
        self.save(update_fields=["status", "updated_at"])
        # What a requisition asked for is no longer on order, so it is open
        # to order again: "ordered" was a stored fact this cancel unmade.
        for requisition in PurchaseRequisition.objects.filter(lines__order_lines__order=self).distinct():
            requisition.reconsider_ordered()
        # A drop-ship called off: the customer's goods are this plant's to
        # send again, and its shelf's to hold for them.
        for line in self.lines.filter(sales_order_line__isnull=False).select_related("sales_order_line"):
            line.sales_order_line.reclaim_stock()

    def receipt_status(self):
        # Charge lines never arrive, so counting them would pin an
        # otherwise complete order at PARTIAL forever.
        lines = [line for line in self.lines.all() if not line.is_charge()]
        if not lines:
            return FulfilmentStatus.FULL
        if all(line.quantity_received() <= 0 for line in lines):
            return FulfilmentStatus.NONE
        if all(line.is_fully_received() for line in lines):
            return FulfilmentStatus.FULL
        return FulfilmentStatus.PARTIAL

    def bill_status(self):
        lines = list(self.lines.all())
        if not lines or all(line.quantity_billed() <= 0 for line in lines):
            return FulfilmentStatus.NONE
        if all(line.is_fully_billed() for line in lines):
            return FulfilmentStatus.FULL
        return FulfilmentStatus.PARTIAL

    @transaction.atomic
    def create_receipt(self, receipt_date=None, warehouse=None):
        """
        What is still to come on this order, as a draft receipt to cut down
        to what is on the lorry, name the batches of, and post. The mirror
        of sales' SalesOrder.create_delivery(): one waiting at a time, as a
        second draft for the same goods would receive them twice on paper.

        Each line arrives at the warehouse it names, else `warehouse`; a
        line with neither is refused by name rather than guessed at.
        """
        lock_rows(self)
        if self.status != OrderStatus.CONFIRMED:
            raise ValidationError("Only a confirmed order can be received against.")
        waiting = self.goods_receipts.filter(posted=False, reverses__isnull=True).first()
        if waiting is not None:
            raise ValidationError(
                f"Receipt {waiting.number or 'draft'} for this order is already waiting. "
                "Post it, or delete it, first.")
        owed = [(line, line.quantity_open()) for line in self.lines.select_related("item")]
        owed = [(line, quantity) for line, quantity in owed if quantity > 0]
        if not owed:
            raise ValidationError("Nothing is left to receive on this order.")
        for line, _ in owed:
            if not line.warehouse_id and warehouse is None:
                raise ValidationError({"warehouse": [
                    f"Say which warehouse {line.label()} arrives at: the line names none."]})
        receipt = GoodsReceipt.objects.create(
            purchase_order=self, receipt_date=to_date(receipt_date) or timezone.localdate())
        for line, quantity in owed:
            GoodsReceiptLine.objects.create(receipt=receipt, order_line=line,
                                            warehouse=line.warehouse or warehouse,
                                            quantity_received=quantity)
        return receipt

    @serialised("status")
    def create_bill(self, payable_account, bill_date=None, reference=""):
        """
        Draft a bill for whatever this order still owes the vendor,
        carrying prices, discounts and taxes across.

        Calling it twice bills the remainder, not the whole order again —
        the same drawdown Sales needed after an order was billed three
        times for one delivery. Twice at once, the second waits for the
        first and bills what is left after it.
        """
        if self.status != OrderStatus.CONFIRMED:
            raise ValidationError("Only a confirmed order can be billed.")

        outstanding = [
            (line, line.quantity_billable())
            for line in self.lines.all()
            if line.quantity_billable() > 0
        ]
        if not outstanding:
            if self.bill_policy == BillPolicy.RECEIVED and any(
                line.quantity_unbilled() > 0 for line in self.lines.all()
            ):
                raise ValidationError(
                    "Nothing has been received that isn't already billed. This order is "
                    "billed on receipt, so book the goods in first."
                )
            consigned = [line for line in self.lines.all() if line.quantity_on_consignment() > 0]
            if consigned:
                raise ValidationError(
                    f"What came on this order is on consignment ({', '.join(line.label() for line in consigned)}): "
                    "the vendor's until it is drawn, and billed as it is drawn, not here (O612).")
            raise ValidationError("This order is already fully billed.")

        bill = Bill.objects.create(
            vendor=self.vendor,
            bill_date=bill_date or timezone.localdate(),
            reference=reference,
            purchase_order=self,
            taxes_taken_under=self.taxes_taken_under,  # its lines' taxes are the order's (O446)
            payable_account=payable_account,
            currency=self.currency,
            # As the order agreed them, not as the vendor's stand today.
            payment_terms=self.payment_terms,
        )
        for line, remaining in outstanding:
            BillLine.objects.create(
                bill=bill,
                order_line=line,
                item=line.item,
                charge=line.charge,
                description=line.description or line.label(),
                quantity=remaining,
                unit_price=line.unit_price,
                discount_percent=line.discount_percent,
                expense_account=line.expense_account,
                given_taxes=line.taxes.all(),
            )
        return bill

    def is_drop_ship(self):
        return self.drop_ship_for_id is not None

    @classmethod
    @transaction.atomic
    def create_for_drop_ship(cls, sales_order, vendor, order_date=None, lines=None):
        """
        Raise a purchase order that ships straight from the vendor to the
        customer.

        This is the one place the two trading modules touch, and the
        direction is deliberate: the purchase order exists *because of*
        the sales order and would be meaningless without it, so
        Purchasing holds the pointer. Sales still knows nothing about
        Purchasing, so the dependency stays acyclic and the rule that
        neither module reaches sideways into the other's internals
        survives — this reaches into its documents, by reference, only.
        """
        from apps.sales.models import OrderStatus as SalesOrderStatus

        # What is left to drop-ship is read below; two at once must not
        # both order the same remainder.
        lock_rows(sales_order)
        if sales_order.status != SalesOrderStatus.CONFIRMED:
            raise ValidationError("Only a confirmed sales order can be drop-shipped.")
        require_role(vendor, PartyRole.VENDOR)

        # What is not already coming from a vendor: drop-shipping the same
        # remainder twice ordered it twice, and the second lorry was the
        # customer's to refuse and this company's to pay for.
        selected = [
            line for line in (lines if lines is not None else sales_order.lines.all())
            if not line.is_charge() and line.quantity_to_ship() > 0
        ]
        if not selected:
            raise ValidationError(
                "There is nothing left on this order to drop-ship: what is still owed "
                "is already on a drop-ship order.")

        order_date = to_date(order_date) or timezone.localdate()
        order = cls.objects.create(
            vendor=vendor, order_date=order_date,
            reference=sales_order.number, drop_ship_for=sales_order,
            shipping_note=f"Deliver direct to {sales_order.customer}",
        )
        for line in selected:
            remaining = line.quantity_to_ship()
            PurchaseOrderLine.objects.create(
                order=order, sales_order_line=line, item=line.item, uom=line.uom,
                quantity=remaining,
                unit_price=resolve_purchase_price(
                    line.item, vendor, quantity=remaining,
                    currency=order.currency, on_date=order_date, uom=line.uom,
                ) or line.item.average_cost() or Decimal("0"),
            )
        return order

    @transaction.atomic
    def issue_components(self, from_warehouse, occurred_at=None, quantities=None):
        """
        Send the components out to the subcontractor.

        They move warehouse; they do not leave the company. Stock at a
        subcontractor is still stock you own and still stock you can lose,
        and writing it off on despatch would hide both facts. A transfer
        keeps the value on the books where it belongs.

        By default, what the order still needs that has not gone yet: all
        of it the first time, the difference after the order grows, and
        nothing on a second click. `quantities` ({item: quantity}) sends
        exactly that instead, on top of what went: the top-up when the
        subcontractor scrapped some, which the receipt otherwise refuses as
        short and a plain re-issue would have called already sent.
        """
        lock_rows(self)
        if self.status != OrderStatus.CONFIRMED:
            raise ValidationError("Only a confirmed order can issue components.")
        if self.subcontract_warehouse_id is None:
            raise ValidationError(
                "Set a subcontract warehouse before issuing components; the stock has to "
                "sit somewhere it can still be counted."
            )
        occurred_at = occurred_at or timezone.now()

        required = {}
        for line in self.lines.filter(charge__isnull=True):
            for component in line.components.select_related("item"):
                if component.item.track_inventory:
                    required[component.item] = required.get(component.item, Decimal("0")) + round_money(
                        component.quantity_per * line.quantity)
        sent = dict(StockMovement.objects.filter(
            reference=self.number, movement_type=MovementType.TRANSFER_IN,
            warehouse=self.subcontract_warehouse_id,
        ).values_list("item").annotate(total=models.Sum("quantity")).values_list("item", "total"))
        if quantities is None:
            # What is still to go. Sent already counts whether or not it
            # was used: a second call sends nothing rather than all of it again.
            plan = {item: need - (sent.get(item.pk) or Decimal("0")) for item, need in required.items()}
        else:
            plan = {}
            for item, quantity in quantities.items():
                if item not in required:
                    raise ValidationError(f"{item} is not a component of {self}.")
                if quantity <= 0:
                    raise ValidationError(f"Send a quantity of {item} above nothing.")
                plan[item] = quantity
        plan = {item: quantity for item, quantity in plan.items() if quantity > 0}
        if not required:
            raise ValidationError("This order has no components to issue.")
        if not plan:
            raise ValidationError(f"The components for {self} have already been issued.")

        lock_positions(
            pair for item in plan for pair in ((item, from_warehouse), (item, self.subcontract_warehouse))
        )
        moved = []
        for item, quantity in plan.items():
            # Batch by batch, as a delivery picks for a line naming none:
            # the soonest to expire that the release gate lets go
            # (plan_issue). Moved as no batch, a component kept by batch was
            # refused outright, and everything a mandatory inspection plan
            # covers is kept by batch.
            for lot, from_bin, part in plan_issue(item, from_warehouse, quantity,
                                                  on_date=to_date(occurred_at)):
                # The value the shelf gives up arrives with the vendor, as any
                # move between the company's shelves: a per-unit rate with no
                # remainder lost a little on every issue.
                move_stock(
                    item, from_warehouse, self.subcontract_warehouse, part, lot=lot,
                    from_bin=from_bin, to_bin=plan_putaway(item, self.subcontract_warehouse),
                    reference=self.number, occurred_at=occurred_at,
                    notes=f"Components to subcontractor for {self.number}",
                )
            moved.append((item, quantity))
        return moved

    def prepayments(self):
        """Posted prepayment bills raised against this order."""
        return self.bills.filter(is_prepayment=True, posted=True)

    def prepayment_total(self):
        """Paid up front and not since debited back."""
        return sum(
            (bill.total() - bill.amount_debited() for bill in self.prepayments()),
            Decimal("0"),
        )

    def worth_at_most(self):
        """What this order can still come to: a line closed short counts at what came."""
        return self.worth_within(lambda line: line.ordered_limit())

    def total_words(self, worth):
        """The order total a refusal states: what the order can still come to, and why if less."""
        return f"{worth}" + ("" if worth == self.total() else ", once what was closed short is taken off")

    def refuse_coming_to_less_than_its_prepayments(self):
        """
        Sales' deposits, mirrored: prepayments on an order cannot exceed what it can still come
        to, asked when one is paid and here after anything that leaves the order worth less,
        inside that change's transaction, with the order held.
        """
        paid = self.prepayment_total()
        if not paid:
            return
        worth = self.worth_at_most()
        if paid > worth:
            raise ValidationError(
                f"{self} would come to {self.total_words(worth)}: less than the {paid} paid on it "
                f"up front. Raise a debit note for {paid - worth} of its prepayments first.")

    @transaction.atomic
    def create_prepayment_bill(
        self, payable_account, amount=None, percent=None, bill_date=None, description=""
    ):
        """
        Record a vendor's request for money up front, before anything
        arrives.

        The line debits the vendor-prepayment *asset*, not an expense:
        handing money over does not consume it, and expensing goods still
        sitting on the vendor's dock understates assets and overstates
        costs for as long as the order stays open. The cost lands later,
        on the real bill, and the prepayment is drawn down against it.

        It is also the only honest way to pay ahead on an order that bills
        on receipt — the mirror of the customer deposit on the sales side,
        and for the same reason.
        """
        lock_rows(self)  # what is already prepaid is read below, and another prepayment could be adding to it
        if self.status != OrderStatus.CONFIRMED:
            raise ValidationError("Only a confirmed order can take a prepayment.")
        if (amount is None) == (percent is None):
            raise ValidationError("Give a prepayment either an amount or a percent, not both.")

        order_total = self.total()
        if percent is not None:
            percent = Decimal(percent)
            if percent <= 0 or percent > 100:
                raise ValidationError("A prepayment percent must be between 0 and 100.")
            amount = round_money(order_total * percent / Decimal("100"))
        amount = round_money(Decimal(amount))
        if amount <= 0:
            raise ValidationError("A prepayment must be for a positive amount.")

        already, worth = self.prepayment_total(), self.worth_at_most()
        if already + amount > worth:
            raise ValidationError(
                f"Prepayments of {already} are already on this order; taking {amount} more "
                f"would exceed the order total of {self.total_words(worth)}."
            )

        account = Company.get().vendor_prepayment_account
        if account is None:
            raise ValidationError("The company has no vendor prepayment account configured.")

        bill = Bill.objects.create(
            vendor=self.vendor,
            bill_date=bill_date or timezone.localdate(),
            purchase_order=self,
            payable_account=payable_account,
            currency=self.currency,
            is_prepayment=True,
        )
        BillLine.objects.create(
            bill=bill,
            description=description or f"Prepayment on order {self.number or self.pk}",
            quantity=Decimal("1"),
            unit_price=amount,
            expense_account=account,
        )
        return bill

class PurchaseOrderLine(MetWithinItsTolerance, TaxedLineMixin, AuditModel):
    TAX_SIDE = "purchase"  # which of an item's default taxes it takes (O395)
    order = models.ForeignKey(PurchaseOrder, related_name="lines", on_delete=models.CASCADE)
    item = models.ForeignKey(
        Item, null=True, blank=True, on_delete=models.PROTECT,
        related_name="purchase_order_lines",
    )
    bom = models.ForeignKey(
        "manufacturing.BillOfMaterials", null=True, blank=True,
        on_delete=models.PROTECT, related_name="subcontract_lines",
        help_text="What goes into the item, when this line is job work. The "
                  "components are computed from it rather than typed, so a "
                  "specification that moves does not leave a stale copy of "
                  "itself on an open order. Rebuilt only while the order is a "
                  "draft: the job worker was sent what the order said at the "
                  "time.",
    )
    charge = models.ForeignKey(
        ChargeType, null=True, blank=True, on_delete=models.PROTECT, related_name="%(class)ss",
        help_text="Set instead of an item when this line is freight, handling or similar.",
    )
    description = models.CharField(max_length=255, blank=True)
    uom = models.ForeignKey(
        UnitOfMeasure, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    requisition_line = models.ForeignKey(
        "PurchaseRequisitionLine", null=True, blank=True, on_delete=models.PROTECT,
        related_name="order_lines",
        help_text="Set when this line fulfils a requisition, so the request can be "
                  "traced from ask to receipt.",
    )
    sales_order_line = models.ForeignKey(
        "sales.SalesOrderLine", null=True, blank=True, on_delete=models.PROTECT,
        related_name="drop_ship_lines",
        help_text="The customer line this drop-ship fulfils.",
    )
    closed_short_at = models.DateTimeField(null=True, blank=True, editable=False)
    closed_short_reason = models.CharField(max_length=255, blank=True, editable=False)
    work_order_operation = models.ForeignKey(
        "manufacturing.WorkOrderOperation", null=True, blank=True,
        on_delete=models.PROTECT, related_name="purchase_lines",
        help_text="The outside step of a run this line pays a vendor for — "
                  "lamination sent out mid-routing, say. Its receipt puts the "
                  "vendor's charge into the run's work in progress through "
                  "the goods-received accrual, rather than posting nothing "
                  "and expensing the bill as an ordinary service would.",
    )
    blanket_line = models.ForeignKey(
        "BlanketOrderLine", null=True, blank=True, on_delete=models.PROTECT,
        related_name="order_lines",
        help_text="Set when this line calls off part of a blanket agreement.",
    )
    expected_date = models.DateField(
        null=True, blank=True,
        help_text="When the vendor said it would arrive — what on-time is measured against.",
    )
    warehouse = models.ForeignKey(
        Warehouse, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Where it is to be received. Planning counts it as coming there; "
                  "blank, it is counted as coming to whichever warehouse is planned, "
                  "which is right only on one site. A receipt line that names no "
                  "warehouse takes this one.",
    )
    inspect_on_receipt = models.BooleanField(
        default=False,
        help_text="Land these goods in quarantine until someone accepts them.",
    )
    expense_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Where a non-stocked line lands when this order is billed.",
    )
    taxes = models.ManyToManyField(Tax, blank=True, related_name="purchase_order_lines")
    # Polymer bought on a circular (L16): the contract it is priced on, and the index it took.
    rate_contract = models.ForeignKey(
        "purchasing.PurchaseRateContract", null=True, blank=True, on_delete=models.PROTECT,
        related_name="order_lines",
        help_text="Priced on this contract: its index on the order's date, less the agreed discount a kg.")
    contract_index_value = models.DecimalField(
        max_digits=12, decimal_places=4, null=True, blank=True, editable=False,
        help_text="The index value the line was priced at, kept: a circular revised later is a rate "
                  "difference against this, never a new price.")
    # O733: how far over or short the goods may come, in per cent either way, a term of this order.
    receiving_tolerance_percent = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        help_text="How far over or short of the quantity the vendor may deliver, in per cent either way: over it "
                  "within this is received and billed, short of it within this the line is met. Blank takes the "
                  "item's for this vendor, written down then.")

    def party_for_tax(self):
        return self.order.vendor

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=Q(item__isnull=False, charge__isnull=True)
                | Q(item__isnull=True, charge__isnull=False),
                name="po_line_is_item_or_charge",
            ),
            models.CheckConstraint(
                check=Q(quantity__gt=0), name="po_line_quantity_positive"
            ),
            models.CheckConstraint(
                check=Q(receiving_tolerance_percent__isnull=True)
                | (Q(receiving_tolerance_percent__gte=0) & Q(receiving_tolerance_percent__lt=100)),
                name="po_line_receiving_tolerance_sensible",
            ),
        ]

    def __str__(self):
        return f"{self.label()} x{self.quantity}"

    # -- the receiving tolerance (O733) ---------------------------------

    def takes_no_tolerance(self):
        """
        Why this line is received to its quantity exactly, or "": a charge never arrives; a drop-ship delivers
        what the customer ordered; job work and an outside step come back as made from what was sent.
        """
        if self.is_charge():
            return "a charge is not received"
        if self.sales_order_line_id:
            return "a drop-ship delivers what the customer ordered"
        if self.bom_id:
            return "job work comes back as made from the components sent"
        if self.work_order_operation_id:
            return "an outside step comes back as the run sent it"
        return ""

    def receiving_tolerance(self):
        """In per cent either way: the line's own, written down as it was saved, or the item's for this vendor."""
        if self.takes_no_tolerance():
            return Decimal("0")
        if self.receiving_tolerance_percent is not None:
            return self.receiving_tolerance_percent
        return tolerance_for(self.item, self.order.vendor_id if self.order_id else None)

    def most_receivable(self):
        """
        The most this line may receive: its quantity and the tolerance over it, cut to the quantity's four places.
        The one answer a receipt posting and an edit of the line ask (O733), so neither can be met without the other.
        """
        over = self.quantity * (Decimal("100") + self.receiving_tolerance()) / Decimal("100")
        return over.quantize(Decimal("0.0001"), rounding=ROUND_FLOOR)

    def at_its_most(self):
        """
        This line as it may come to: its quantity raised to most_receivable(), for figures only, never saved. What
        the approval policy weighs (O733): a tolerance raised to 50% let half as much again be received and billed
        past the limit that refused the same spend typed as a quantity.
        """
        most = self.most_receivable()
        if most == self.quantity:
            return self
        raised = copy.copy(self)
        raised.quantity = most
        return raised

    def least_accepted(self):
        """Received this far, the line is met: its quantity less the tolerance short of it."""
        return self.quantity * (Decimal("100") - self.receiving_tolerance()) / Decimal("100")

    def _check_outside_step(self):
        """
        A line paying for a run's outside step is exactly that and
        nothing else.

        Each refusal is a line whose receipt could not honestly post
        through the run: a stocked item would want to go on a shelf
        rather than into work in progress; whole-item job work already
        has its own receipt path and would be booked twice; a drop-ship
        never touches this plant; and a step that is ours would get a
        vendor's charge beside our own machine time. The unit has to be
        the run's own because what comes back is counted against what
        the run was planned to make.
        """
        if self.work_order_operation_id is None:
            return
        operation = self.work_order_operation
        order = operation.work_order
        if not operation.is_outside:
            raise ValidationError(
                f"{operation} is done on our own machines; a vendor has "
                "nothing to charge it for."
            )
        if self.item_id is None or self.item.track_inventory:
            raise ValidationError(
                "A line paying for an outside step is for the vendor's "
                "service, not a stocked item — nothing comes back to a shelf."
            )
        if self.bom_id is not None:
            raise ValidationError(
                "This line is whole-item job work already. Paying for a run's "
                "outside step as well would book the vendor's work twice."
            )
        if self.order_id and self.order.is_drop_ship():
            raise ValidationError(
                "A drop-ship never passes through this plant, so it cannot "
                "pay for a step of one of its runs."
            )
        if self.uom_id != order.uom_id:
            raise ValidationError(
                f"{order} is counted in {order.uom} and this line in "
                f"{self.uom}. What comes back from the vendor is counted "
                "against what the run was planned to make, so the two have "
                "to count the same thing."
            )

    def _worth_less_than_stored(self):
        """An edit of a line on a confirmed order that leaves it worth less: cut, repriced, discounted."""
        if not self.pk:
            return False
        # The order as stored, not as this line last saw it: a line read through a draft that
        # has since been confirmed would pass by.
        stored = PurchaseOrderLine.objects.select_related("order").filter(pk=self.pk).first()
        return (stored is not None and stored.order.status == OrderStatus.CONFIRMED
                and self.unit_price is not None and self.net_amount() < stored.net_amount())

    def _worth_more_than_stored(self):
        """A line added to a confirmed order, or one raised on it: more committed than its budget was asked."""
        stored = PurchaseOrderLine.objects.select_related("order").filter(pk=self.pk).first() if self.pk else None
        if stored is None:
            return bool(self.order_id) and PurchaseOrder.objects.filter(
                pk=self.order_id, status=OrderStatus.CONFIRMED).exists()
        return (stored.order.status == OrderStatus.CONFIRMED and self.unit_price is not None
                and self.net_amount() > stored.net_amount())

    def budget(self):
        """The budget this line is coded to on its order's date, as approval reads it."""
        account = self.expense_account or (self.charge.expense_account if self.is_charge() else None)
        return Budget.for_account(account, self.order.order_date)

    def locked_before_it(self):
        """
        The order it is on and any it would move to, then the customer's order a drop-ship line
        delivers: held before the line, by the lock order (apps.core.models). Reopened, the line
        weighed the customer's order while it held the line (the lock-order sentinel).
        """
        from apps.sales.models import SalesOrder

        sold = SalesOrder.objects.filter(lines=self.sales_order_line_id).order_by("pk") if self.sales_order_line_id else []
        return documents_it_answers_to(self, "order") + list(sold)

    def _hold_for_prepayments(self):
        """Its order, then the line, as close_short() takes them: what the order holds up front is weighed next."""
        self._hold_with_its_orders()

    # Shared rule A (apps.core.models.refuse_changing_what_moved), the mirror
    # of the sales line's: a receipt line reads its item and unit from here,
    # and the match reads its price and discount. Received as one widget and
    # changed to another, the shelf held the first and the order the second.
    # Its order from confirmation, as the sales line's; and the customer's line a drop-ship delivers:
    # re-pointed after its receipt, the return took back nothing from the line it had shipped.
    FROZEN_ONCE_MOVED = {
        "order": CONFIRMED, "sales_order_line": CONFIRMED, "item": MOVED, "charge": MOVED, "uom": MOVED,
        "unit_price": BILLED, "discount_percent": BILLED,
    }

    @staticmethod
    def ORDER_CLOSED(order):
        """What answer_to_its_document refuses with on an order in its CLOSED_STATES (cancelled)."""
        return f"{order} is {order.get_status_display().lower()}: its lines take no change."

    def what_moved_against_it(self, kind):
        if kind == CONFIRMED:
            stored = PurchaseOrderLine.objects.filter(pk=self.pk).values_list("order", flat=True).first()
            leaving = PurchaseOrder.objects.filter(pk=stored).exclude(status=OrderStatus.DRAFT).first()
            if leaving is not None:
                return f"been confirmed on {leaving}"
            joining = PurchaseOrder.objects.filter(pk=self.order_id).exclude(status=OrderStatus.DRAFT).first()
            return f"to be made afresh on {joining}, which is confirmed" if joining is not None else ""
        if kind == BILLED:
            billed = self.quantity_billed()
            return f"been billed for {format(billed.normalize(), 'f')}" if billed > 0 else ""
        received = self.receipt_lines.filter(receipt__posted=True).select_related("receipt").first()
        if received is not None:
            return f"been received on {received.receipt.number}"
        billed = self.bill_lines.filter(bill__posted=True).select_related("bill").first()
        if billed is not None:
            return f"been billed on {billed.bill.number}"
        return ""

    def _hold_with_its_orders(self):
        """The order it is on and any it would move to, then the line: receipts and bills post under those."""
        lock_rows(*self.locked_before_it(), refresh=False)
        if self.pk is not None:
            lock_rows(self, refresh=False)

    def _policy_before(self):
        """
        A confirmed order's figures before this line changes, held as its
        lines are (the order, then the line), or None for an order not
        confirmed: what refuse_going_past_the_policy() weighs the change by.
        """
        if not self.order_id or not PurchaseOrder.objects.filter(
                pk=self.order_id, status=OrderStatus.CONFIRMED).exists():
            return None
        self._hold_with_its_orders()
        return PurchaseOrder.objects.get(pk=self.order_id).policy_figures()

    def _call_off_within_the_agreement(self, previous=None):
        """
        What this line calls off its agreement's line, made (`previous` None) or edited: more called off is
        asked under the agreement's lock, as a release asks it, and only while the agreement stands; and never
        past what it commits. One check for both paths (O249).
        """
        same = previous is not None and previous.blanket_line_id == self.blanket_line_id
        before = previous.volume_called_off() if same else Decimal("0")
        more = self.volume_called_off() > before
        blanket = self.blanket_line.blanket
        if more:
            lock_rows(blanket)
        # Made, or moved to another agreement line, item or order: what release() asks of a call-off (O581). Only
        # calling off more asks that the agreement still stands.
        moved = not same or previous.item_id != self.item_id or previous.order_id != self.order_id
        if more or moved:
            blanket.refuse_a_call_off(self.blanket_line, self.order.vendor, self.item, self.order.order_date,
                                      more=more)
        # quantity_released() counts this line as stored, so it is weighed net of what it called off before.
        others = self.blanket_line.quantity_released() - before
        if others + self.volume_called_off() > self.blanket_line.quantity:
            from apps.core.api import plain

            raise ValidationError(
                f"The agreement commits {plain(self.blanket_line.quantity)} of {self.item}; releasing "
                f"{plain(others + self.volume_called_off())} would exceed it.")

    @transaction.atomic
    def save(self, *args, **kwargs):
        # A line naming an item and no unit is in the item's own unit, said here as it is saved: left empty, it
        # was accepted, confirmed and received, and refused only when its receipt posted (seen on a first
        # installation: a line made through the API, which the screens' adder never leaves out).
        if self.item_id and not self.uom_id:
            self.uom = self.item.uom
        # Shared rule B (O458): the order it leaves and the one it joins, both held, neither cancelled.
        answer_to_its_document(self, "order", self.ORDER_CLOSED)
        refuse_changing_what_moved(self, self._hold_with_its_orders)
        policy_before = self._policy_before()
        shrinking = self._worth_less_than_stored()
        if shrinking:
            self._hold_for_prepayments()
        self._check_outside_step()
        self.take_its_charges_account()  # shared with every charge line (O496)
        if self.item_id and self.uom_id:
            # Refuse a unit the item cannot be counted in now, while the
            # line is still a draft, rather than when the goods are on the
            # dock and the order is confirmed.
            self.item.check_uom(self.uom)
        from .rate_contracts import contract_for, price_on_contract

        if not self.rate_contract_id and self.unit_price is None and self.item_id and not self.is_charge():
            # No price typed, and the supplier holds a rate contract for the item on the order's day:
            # it is priced there, before any price list (L16).
            self.rate_contract = contract_for(self.order, self.item)
        if self.rate_contract_id:
            price_on_contract(self)
        if self.unit_price is None and not self.is_charge() and self.item_id:
            self.unit_price = resolve_purchase_price(
                self.item, self.order.vendor, quantity=self.quantity,
                currency=self.order.currency, on_date=self.order.order_date, uom=self.uom,
            )
        if self.unit_price is None:
            raise ValidationError(
                f"No agreed price for {self.label()} from {self.order.vendor}: add a "
                "vendor price, or give the line an explicit unit price."
            )
        self._write_down_the_tolerance()
        # A confirmed line could be edited below what had already been
        # received or billed, silently breaking every drawdown guard that
        # reads it. Sales has had this since its own audit; the purchase
        # side went without.
        if self.pk:
            previous = PurchaseOrderLine.objects.filter(pk=self.pk).first()
            if previous is not None:
                if self.blanket_line_id:
                    self._call_off_within_the_agreement(previous)
                committed = max(self.quantity_received(), self.quantity_billed())
                # Measured against what the line may receive, its tolerance with it (O733): the same answer a
                # receipt posting asks, so an overrun inside the tolerance is not an edit below it, and an edit
                # of the tolerance below what came is refused as an edit of the quantity is.
                if self.most_receivable() < committed:
                    from apps.core.api import plain

                    tolerance = self.receiving_tolerance()
                    raise ValidationError(
                        f"{plain(committed)} of this line has already been received or billed; "
                        + (f"the quantity, with its {plain(tolerance)}% tolerance, cannot drop below that."
                           if tolerance else "the quantity cannot drop below that."))
                repriced = (
                    self.unit_price != previous.unit_price
                    or self.quantity != previous.quantity
                    or self.discount_percent != previous.discount_percent
                    # What may be received and billed: a term the approval looked at as much as the price.
                    or self.receiving_tolerance_percent != previous.receiving_tolerance_percent
                )
                # An approval covers the order someone looked at: re-price a draft afterwards
                # and it is for something else. A confirmed order keeps it: a change within what
                # it covered stands, and one past it is refused below (O167).
                if repriced and self.order.approved_at and policy_before is None:
                    self.order.withdraw_approval()
                # Its price and discount once billed: rule A, asked first thing above. The agreed
                # price is what the three-way match checks against, so moving it would
                # retrospectively approve whatever was billed.
        elif self.blanket_line_id:
            # Made naming an agreement's line, by release() or in code on an order that exists: the same
            # check as an edit (O249). Only the edit asked it, and a line made in code took 1,100 of 1,000.
            self._call_off_within_the_agreement()
        # A line added to an approved draft changes the thing that was
        # approved just as surely as re-pricing one. Nothing caught this
        # because a new line has no previous version to compare against.
        if self._state.adding and self.order_id and self.order.approved_at and policy_before is None:
            self.order.withdraw_approval()
        self._check_bom()
        self._check_drop_ship_quantity()
        before = (PurchaseOrderLine.objects.filter(pk=self.pk).values_list("requisition_line_id", flat=True).first()
                  if self.pk else None)
        # What confirming asks under an approval policy, asked again of a
        # confirmed order that grows: raised afterwards, a line spent budget
        # nobody had looked at. Under the budget's lock, as confirming takes it.
        budget = (self.budget() if not shrinking and PurchaseApprovalPolicy.active() is not None
                  and self._worth_more_than_stored() else None)
        if budget is not None:
            self._hold_with_its_orders()  # the order and the line before the budget, as confirming takes it
            lock_rows(budget, refresh=False)
        super().save(*args, **kwargs)
        if budget is not None and budget.available() < 0:
            from apps.core.documents import in_words_of_money

            (over,) = in_words_of_money(-budget.available())
            raise ValidationError(
                f"Budget {budget.code} would be {over} over. A confirmed order is not "
                "raised past it; order the rest separately, which asks for approval.")
        if policy_before is not None:
            PurchaseOrder.objects.get(pk=self.order_id).refuse_going_past_the_policy(policy_before)
        self._reconsider_requisitions(before)
        if shrinking:
            self.order.refuse_coming_to_less_than_its_prepayments()
        if self.sales_order_line_id is not None:
            self.sales_order_line.reclaim_stock()
        if self.bom_id is not None:
            if self.order.status == OrderStatus.DRAFT:
                self.rebuild_components()
        else:
            # A line that no longer names a bill of materials must not
            # keep the rows it computed from one: they refuse to be
            # edited or deleted, so they would sit there for ever being
            # sent to a job worker with nothing behind them.
            for row in list(self.components.filter(is_computed=True)):
                row._rebuilding = True
                row.delete()

    def _write_down_the_tolerance(self):
        """
        The tolerance is a term of this order, written down as the line is saved (O733): the item's or the
        vendor's changing later does not re-open or re-close lines already agreed. Given on a line that
        takes none, refused in words; a line moved to another item takes that item's, unless one was typed.
        """
        why = self.takes_no_tolerance()
        given = self.receiving_tolerance_percent
        if why:
            if given:
                raise ValidationError({"receiving_tolerance_percent": [
                    f"{self.label()} is received to its quantity exactly: {why}."]})
            self.receiving_tolerance_percent = None if self.is_charge() else Decimal("0")
            return
        if given is not None and not (Decimal("0") <= Decimal(given) < Decimal("100")):
            raise ValidationError({"receiving_tolerance_percent": [
                "A tolerance is from nothing to less than a hundred per cent."]})
        if self.pk and given is not None:
            stored = PurchaseOrderLine.objects.filter(pk=self.pk).values_list("item_id", "receiving_tolerance_percent").first()
            if stored and stored[0] != self.item_id and stored[1] == given:
                given = None  # the item changed and the tolerance was the old item's, not typed
        self.receiving_tolerance_percent = (
            given if given is not None else tolerance_for(self.item, self.order.vendor_id))

    def _check_bom(self):
        """
        Everything that could be wrong about the bill of materials on a
        job-work line, asked while the line is still a draft rather than
        when the fabric is already on the job worker's floor.

        Named, swapped or taken off (O623): taking it off deletes the rows
        it computed, and a return then put back none of what the receipt
        had consumed. The order's status as stored, which save() holds.
        """
        stored = PurchaseOrderLine._base_manager.filter(pk=self.pk).values_list("bom_id", flat=True).first() if (
            self.pk) else None
        order = PurchaseOrder._base_manager.filter(pk=self.order_id).first()
        if stored != self.bom_id and order is not None and order.status != OrderStatus.DRAFT:
            raise ValidationError(
                f"{order} is {order.get_status_display().lower()}; a bill of materials is named, changed or "
                "taken off while the order is still a draft. The job worker was sent what the order said at "
                "the time, and the components here are what a receipt consumes and a return puts back.")
        if self.bom_id is None:
            return
        if self.item_id is None:
            raise ValidationError(
                "A line that names a bill of materials must name the item it "
                "makes."
            )
        if self.bom.item_id != self.item_id:
            raise ValidationError(
                f"{self.bom} makes {self.bom.item}, and this line is for "
                f"{self.item}."
            )
        if not self.bom.is_active:
            raise ValidationError(f"{self.bom} is not active.")
        if not self.bom.components.exists():
            raise ValidationError(
                f"{self.bom} has no components, so nothing would be sent to the "
                "job worker and the finished item would be worth only what they "
                "charged."
            )

    @serialised()
    def rebuild_components(self):
        """
        Make the component rows say what the bill of materials says.

        Per ONE stocking unit of the finished item, which is the unit
        `quantity_per` has always been in — so a bill written per
        thousand sacks is divided down once here rather than multiplied
        out at every receipt.

        Replaced rather than diffed: a component the product stopped
        using has to disappear, and a diff that forgets to delete is how
        a job worker ends up being sent a masterbatch nobody has used
        for two years.
        """
        batch = self.item.to_stock_quantity(
            self.bom.quantity_produced, self.bom.uom
        )
        if not batch:
            raise ValidationError(f"{self.bom} says it makes nothing.")
        for row in list(self.components.all()):
            row._rebuilding = True
            row.delete()
        for component in self.bom.components.select_related("item", "uom"):
            gross = component.item.to_stock_quantity(
                component.gross_quantity(), component.uom
            )
            per_unit = (gross / batch).quantize(Decimal("0.000001"))
            if not per_unit:
                raise ValidationError(
                    f"{component.item} works out at less than a millionth of "
                    f"{self.item.uom} per {self.item}, which rounds to nothing. "
                    "Write the bill of materials for a larger batch, or take "
                    "the component off it."
                )
            row = SubcontractComponent(
                order_line=self, item=component.item,
                quantity_per=per_unit, is_computed=True,
            )
            row._rebuilding = True
            row.save()

    @transaction.atomic
    def delete(self, *args, **kwargs):
        answer_to_its_document(self, "order", self.ORDER_CLOSED)
        if self.quantity_received() or self.quantity_billed():
            raise ValidationError(
                "This line has been received or billed and can no longer be removed."
            )
        policy_before = self._policy_before()
        # Refused first: a refusal after it left the approval withdrawn for a line still there.
        # A confirmed order keeps its approval; what the removal leaves is weighed below.
        if self.order_id and self.order.approved_at and policy_before is None:
            self.order.withdraw_approval()
        order = PurchaseOrder.objects.filter(pk=self.order_id, status=OrderStatus.CONFIRMED).first()
        if order is not None:
            self._hold_for_prepayments()
        sales_line = self.sales_order_line
        asked = self.requisition_line_id
        result = super().delete(*args, **kwargs)
        self._reconsider_requisitions(asked)
        if order is not None:
            order.refuse_coming_to_less_than_its_prepayments()
            PurchaseOrder.objects.get(pk=order.pk).refuse_going_past_the_policy(policy_before)
        if sales_line is not None:
            sales_line.reclaim_stock()
        return result

    def _reconsider_requisitions(self, also=None):
        """The requests this line orders, and the one it ordered before, asked again whether they are on order."""
        for line_id in {self.requisition_line_id if self.pk else None, also} - {None}:
            line = PurchaseRequisitionLine.objects.filter(pk=line_id).select_related("requisition").first()
            if line is not None:
                line.requisition.reconsider_ordered()

    def _check_drop_ship_quantity(self, reopening=False):
        """
        A drop-ship line delivers its customer's line, and may still bring no more than the customer is
        still owed, less what other drop-ship lines are bringing. Checked
        on every save, so an edited quantity orders no more twice than a
        second create_for_drop_ship() may.
        """
        if self.sales_order_line_id is None:
            return
        sales_line = self.sales_order_line
        # Its receipt posts a delivery of the customer's line, so it must
        # be for that line, on that order's drop-ship, in its unit: one
        # pointed anywhere else shipped the customer goods nobody sent.
        if self.order.drop_ship_for_id != sales_line.order_id:
            raise ValidationError({"sales_order_line": [
                f"{sales_line.label()} is on {sales_line.order}; only a drop-ship order raised "
                "for it may deliver it."]})
        unit = self.uom_id or (self.item.uom_id if self.item_id else None)
        if self.is_charge() or self.item_id != sales_line.item_id or \
                unit != (sales_line.uom_id or sales_line.item.uom_id):
            raise ValidationError({"sales_order_line": [
                f"A drop-ship line delivers {sales_line.label()} itself: the same item, counted "
                f"in {sales_line.uom or sales_line.item.uom}."]})
        if self.order.status == OrderStatus.CANCELLED or (self.is_closed_short() and not reopening):
            return
        # What the other drop-ships bring is read next; two edits at once
        # must not both fit the same room. The sales order, as
        # create_for_drop_ship() takes it, so the two queue in one order.
        lock_rows(sales_line.order, refresh=False)
        others = drop_ship_awaited([self.sales_order_line_id], excluding=self.pk)
        room = self.sales_order_line.quantity_open() - others[self.sales_order_line_id]
        coming = self.quantity - (self.quantity_received() if self.pk else Decimal("0"))
        if coming > room:
            def shown(value):
                return format(value.normalize(), "f")
            raise ValidationError({"quantity": [
                f"{self.sales_order_line.label()} is owed {shown(max(room, Decimal('0')))} more "
                f"than other drop-ships bring; this line would bring {shown(coming)}."]})

    def requires_inspection(self):
        """
        Whether goods on this line must be inspected before they are
        available.

        Set per line so a vendor on probation, or one troublesome part,
        can be inspected without quarantining everything the company
        buys.
        """
        return self.inspect_on_receipt

    def is_subcontract(self):
        return self.components.exists()

    def agreed_price(self):
        """What the vendor has agreed for this line, if anything."""
        if self.is_charge() or not self.item_id:
            return None
        return resolve_purchase_price(
            self.item, self.order.vendor, quantity=self.quantity,
            currency=self.order.currency, on_date=self.order.order_date, uom=self.uom,
        )

    def price_against_agreement(self):
        """
        How far this line's price sits above what was agreed.

        Positive means the order is being placed for more than the vendor
        committed to — usually because nobody checked, occasionally
        because the agreement has lapsed.
        """
        agreed = self.agreed_price()
        if agreed is None or self.unit_price is None:
            return None
        # What a unit costs after the line's discount: 5.50 less 10% is within 5.00 agreed.
        return net_unit_price(self) - agreed

    def quantity_received(self):
        """Net quantity received so far: posted receipts minus posted returns."""
        if prefetched(self, "receipt_lines"):
            return sum(
                (row.quantity_received if row.receipt.reverses_id is None
                 else -row.quantity_received
                 for row in self.receipt_lines.all() if row.receipt.posted),
                Decimal("0"),
            )
        received = self.receipt_lines.filter(
            receipt__posted=True, receipt__reverses__isnull=True
        ).aggregate(total=models.Sum("quantity_received"))["total"] or Decimal("0")
        returned = self.receipt_lines.filter(
            receipt__posted=True, receipt__reverses__isnull=False
        ).aggregate(total=models.Sum("quantity_received"))["total"] or Decimal("0")
        return received - returned

    def is_fully_received(self):
        """Everything came, within its tolerance short of it (O733), or the rest never will (closed short)."""
        return self.is_closed_short() or self.is_met(self.quantity_received())

    def is_closed_short(self):
        return self.closed_short_at is not None

    def volume_called_off(self):
        """What this line takes from its blanket agreement: all of it, or once closed short what came."""
        return self.quantity_received() if self.is_closed_short() else self.quantity

    def quantity_open(self):
        """What is still to come from the vendor: nothing for a charge or once closed short."""
        if self.charge_id is not None:
            return Decimal("0")
        # Met within its tolerance (O733): the last half per cent of a polymer order is not awaited for ever. The rule
        # a sales line keeps too (MetWithinItsTolerance, O834).
        return self.owed_after(self.quantity_received())

    @serialised("closed_short_at", held_first=True)
    def close_short(self, reason):
        """
        The vendor will send no more: nothing further is expected,
        planned as supply, or awaited by a customer on a drop-ship. The
        mirror of a sales line's close_short(); without it a short
        delivery was supply for ever, and a drop-ship sent back to the
        vendor left its customer's line owed by nobody.
        """
        if self.is_charge():
            raise ValidationError("A charge is not received; there is nothing to close.")
        if self.is_closed_short():
            raise ValidationError(f"{self.label()} is already closed short.")
        if self.quantity_open() <= 0:
            raise ValidationError(f"{self.label()} is already received in full; there is nothing to close.")
        received, billed = self.quantity_received(), self.quantity_billed()
        if billed > received:
            raise ValidationError(
                f"{self.label()} is billed for {billed} and {received} received. Raise a debit "
                "note for the difference first: closed short, it may bill only what came.")
        reason = " ".join((reason or "").split())
        if not reason:
            raise ValidationError("Say why the rest will not come.")
        # What the order holds up front is weighed against it once closed: the order, as a
        # prepayment posting takes it.
        lock_rows(self.order, refresh=False)
        self.closed_short_at, self.closed_short_reason = timezone.now(), reason[:255]
        super().save(update_fields=["closed_short_at", "closed_short_reason", "updated_at"])
        self.order.refuse_coming_to_less_than_its_prepayments()
        if self.sales_order_line_id is not None:
            # No longer coming from the vendor: the shelf's to send, and hold.
            self.sales_order_line.reclaim_stock()

    @serialised("closed_short_at", held_first=True)
    def reopen(self):
        """Expected again after all."""
        if not self.is_closed_short():
            raise ValidationError(f"{self.label()} is not closed short.")
        if self.order.status != OrderStatus.CONFIRMED:
            raise ValidationError(f"{self.order} is {self.order.status}; nothing on it can be expected.")
        if self.sales_order_line_id is not None:
            # Reopened, it is awaited again: refused where the customer's
            # line is already being met another way.
            self._check_drop_ship_quantity(reopening=True)
        if self.blanket_line_id is not None:
            # Reopened, the rest is called off its agreement again: refused where the agreement has
            # since called it off on another order. Under the agreement's lock, as a release is.
            from apps.core.api import plain

            blanket = self.blanket_line.blanket
            lock_rows(blanket)
            blanket.refuse_calling_off_more()
            back, left = self.quantity - self.quantity_received(), self.blanket_line.quantity_remaining()
            if back > left:
                raise ValidationError(
                    f"{blanket.number} has {plain(left)} of {self.item} left to call off; reopened, this "
                    f"line would call off {plain(back)} more.")
        self.closed_short_at, self.closed_short_reason = None, ""
        super().save(update_fields=["closed_short_at", "closed_short_reason", "updated_at"])
        if self.sales_order_line_id is not None:
            self.sales_order_line.reclaim_stock()

    def quantity_billed(self):
        """Net quantity billed: posted bills minus posted debit notes."""
        if prefetched(self, "bill_lines"):
            return sum(
                (row.quantity if row.bill.debits_id is None else -row.quantity
                 for row in self.bill_lines.all() if row.bill.posted),
                Decimal("0"),
            )
        billed = self.bill_lines.filter(
            bill__posted=True, bill__debits__isnull=True
        ).aggregate(total=models.Sum("quantity"))["total"] or Decimal("0")
        debited = self.bill_lines.filter(
            bill__posted=True, bill__debits__isnull=False
        ).aggregate(total=models.Sum("quantity"))["total"] or Decimal("0")
        return billed - debited

    def ordered_limit(self):
        """
        What this line comes to: what came, once closed short, and otherwise what was ordered.
        Sales' invoice_limit(); closing short promised it and nothing held to it, so a line billed
        as ordered went on billing goods that would never come.
        """
        # Met short within its tolerance, the rest is no more awaited than once closed short (O733), so it is not
        # billed either: 9,960 of 10,000 at 0.5% met the line, and a bill for 10,000 left 3,800.00 in GRNI for 40 kg
        # nothing awaits. A bill posted for the whole before the goods came stands, and billed_not_held() asks
        # for the debit note. What came over the quantity, within the tolerance the receipt held it to, is billed.
        # The rule a sales line's invoice_limit() keeps too (MetWithinItsTolerance, O834).
        return self.comes_to(self.quantity_received())

    def bill_limit(self):
        """
        The most this line may bill: ordered_limit() less what came in on consignment, which is the vendor's
        until drawn, and drawing raises its own order and bill (draw_consignment). Billed here as well, the same
        goods were billed twice, the first time while the company did not own them (O612).
        """
        return self.ordered_limit() - self.quantity_on_consignment()

    def quantity_unbilled(self):
        return self.bill_limit() - self.quantity_billed()

    def accrual_layers(self):
        """
        What each posted receipt of this line put into the accrual and
        still has there, oldest first: [(quantity, price, base cost)].

        Net of returns against each receipt line, and at the figures the
        receipt froze — the price agreed then, at the rate on the day it
        arrived. A receipt from before those figures were frozen booked
        the order's price as base currency, so it reads back that way.
        """
        rows = []
        lines = self.receipt_lines.filter(
            receipt__posted=True, receipt__reverses__isnull=True,
        ).select_related("receipt").order_by(
            "receipt__receipt_date", "receipt_id", "id"
        )
        for line in lines:
            returned = line.return_lines.filter(
                receipt__posted=True
            ).aggregate(total=models.Sum("quantity_received"))["total"]
            net = line.quantity_received - (returned or Decimal("0"))
            if net <= 0:
                continue
            price = (
                line.accrued_unit_price if line.accrued_unit_price is not None
                else self.unit_price
            )
            cost = (
                line.accrued_unit_cost if line.accrued_unit_cost is not None
                else self.unit_price * (line.receipt.exchange_rate or Decimal("1"))
            )
            rows.append((net, price, cost))
        return rows

    def quantity_billable(self):
        """
        What may be billed right now — the third leg of the three-way
        match.

        Under a 'received' policy this is capped by what actually arrived.
        Paying for goods that have not turned up is the company's own
        money going out for something it does not have, which is why this
        defaults to the careful side where Sales defaults to the
        convenient one.
        """
        unbilled = self.quantity_unbilled()
        # A charge never arrives in a warehouse, so waiting for a receipt
        # that will never come would strand the freight on the order.
        if self.order.bill_policy != BillPolicy.RECEIVED or self.is_charge():
            return unbilled
        # What came in on consignment is not the company's to be billed for here (bill_limit).
        return min(unbilled, self.quantity_received() - self.quantity_on_consignment() - self.quantity_billed())

    def quantity_on_consignment(self):
        """Net quantity received into a consignment store, its vendor's until drawn: receipts less returns."""
        if prefetched(self, "receipt_lines"):
            # A list reads it for every line from what with_line_figures() fetched once.
            return sum((row.quantity_received if row.receipt.reverses_id is None else -row.quantity_received
                        for row in self.receipt_lines.all()
                        if row.receipt.posted and row.warehouse.consignment_vendor_id), Decimal("0"))
        rows = self.receipt_lines.filter(receipt__posted=True, warehouse__consignment_vendor__isnull=False)
        received = rows.filter(receipt__reverses__isnull=True).aggregate(
            total=models.Sum("quantity_received"))["total"] or Decimal("0")
        returned = rows.filter(receipt__reverses__isnull=False).aggregate(
            total=models.Sum("quantity_received"))["total"] or Decimal("0")
        return received - returned

    def is_fully_billed(self):
        return self.quantity_billed() >= self.bill_limit()

    def quantity_billed_not_held(self):
        """
        Quantity billed that the company no longer has — goods sent back
        after they were billed for.

        Returning billed goods is legitimate: that is what you do with
        faulty stock. What is not legitimate is leaving it invisible. The
        return cannot be blocked (the goods physically went), so the gap
        is reported instead, and clearing it means raising a debit note.
        """
        return max(self.quantity_billed() - self.quantity_received(), Decimal("0"))


# Asked before a debit note's recorded supplier credit-note number is changed,
# by modules that pair against it (GSTR-2B). Each raises to refuse.
SUPPLIER_NOTE_GUARDS = []


def register_supplier_note_guard(guard):
    if guard not in SUPPLIER_NOTE_GUARDS:
        SUPPLIER_NOTE_GUARDS.append(guard)


def supplier_note_key(number, day):
    """
    One supplier credit note: its number as accounting.gst.document_number
    writes it (case, whitespace, Unicode forms and dashes folded; "CN-9" and
    "cn-9" are one), within the supplier's financial year, since a supplier
    may begin its numbering again each April (O159). Separators are not
    folded (O178): joining digit runs made "X/1/12" and "X/11/2", two notes,
    one, and refused the second. Migration 0079 keeps a frozen copy.
    """
    from apps.accounting.tds import financial_year

    from apps.accounting.gst import document_number

    key = document_number(number)
    if not key:
        return ""
    start = financial_year(to_date(day))[0] if day else None
    return f"{start.year if start else ''}:{key}"


# The longest vendor invoice number compared, as document_number() writes it: the key's column holds it with
# its year, and a longer one is refused in words (review F6).
INVOICE_NUMBER_LONGEST = 64


def vendor_invoice_key(number, day):
    """
    One vendor invoice: its number as accounting.gst.document_number writes
    it (case, whitespace, Unicode forms and dashes folded; separators kept as
    written), within the vendor's financial year, since a GST invoice number
    is unique per supplier per year and a supplier begins again each April.
    "INV-77", "inv-77" and "INV‐77" are one invoice; "INV-77", "INV/77" and
    "INV77" three (O95, the g22 decision). Migration 0079 keeps a frozen copy.
    """
    from apps.accounting.gst import document_number
    from apps.accounting.tds import financial_year

    key = document_number(number)
    if not key:
        return ""
    start = financial_year(to_date(day))[0] if day else None
    return f"{start.year if start else ''}:{key}"


# What else a posted debit note takes back, registered by the module that knows (purchasing imports
# neither gst nor anything after it): gst cancels the self-invoice of a supply wholly debited back.
DEBIT_NOTE_FOLLOW_UPS = []
# What a posted bill sets going elsewhere, each fn(bill) inside its transaction: a rate-difference
# note lands its value on the goods once its supplementary bill or debit note posts (L16).
AFTER_BILL_POSTED = []


def register_debit_note_follow_up(follow_up):
    if follow_up not in DEBIT_NOTE_FOLLOW_UPS:
        DEBIT_NOTE_FOLLOW_UPS.append(follow_up)


class Bill(Extensible, PostedTaxDocumentMixin, TaxesTakenUnder, TaxedDocumentMixin, LateByItsInstallments,
           AuditModel):
    """
    Vendor bill — the Purchasing mirror of Sales' Invoice. Posting builds
    a balanced JournalEntry (Dr Expense per line / Cr Accounts Payable)
    via Accounting; Purchasing never writes ledger rows itself. A posted
    bill is immutable; the only correction path is a debit note
    (create_debit_note), which — exactly like Invoice.create_credit_note —
    delegates to JournalEntry.create_reversal() instead of a bespoke
    correction mechanism.
    """

    number = models.CharField(max_length=32, blank=True, editable=False)
    vendor = models.ForeignKey(Party, on_delete=models.PROTECT, related_name="bills")
    bill_date = models.DateField()
    # The day it must be paid by (O498): the terms' day, or the MSMED Act's when a micro or small vendor's
    # bill falls due sooner. Every list, sort, aging and run reads this one day; msme.keep_due_dates writes
    # it again whenever what the Act counts from moves (a delivery, an objection).
    due_date = models.DateField(null=True, blank=True, editable=False)
    terms_due_date = models.DateField(
        null=True, blank=True, editable=False,
        help_text="The day its payment terms gave as it posted (the bill's own date with none): the period "
                  "agreed, which the Act caps.",
    )
    # The day of acceptance the MSMED Act counts a micro or small vendor's bill from (s.2(b), s.15): the
    # delivery's, the later of them where the bill takes several, the bill's own date where it takes none (a
    # service). A fact as the bill posts, written again by msme.keep_due_dates with due_date whenever what
    # it counts from moves: a later bill taking the delivery (O499), an objection made or removed.
    accepted_on = models.DateField(
        null=True, blank=True, editable=False,
        help_text="The day the goods or services were accepted, for a micro or small vendor's bill: empty "
                  "while a written objection to a delivery stands.",
    )
    reference = models.CharField(
        max_length=64, blank=True,
        help_text="The vendor's own invoice number — what they will quote when chasing payment.",
    )
    reference_key = models.CharField(
        max_length=80, blank=True, editable=False,
        help_text="The vendor's invoice number as one invoice is told from another, within the vendor's "
                  "financial year (vendor_invoice_key): what makes it one invoice.",
    )
    supplier_note_number = models.CharField(
        max_length=64, blank=True,
        help_text="On a debit note: the number of the credit note the supplier issued for it, which "
                  "its GSTR-1 and so the company's GSTR-2B carry. Given when the note is made, or "
                  "recorded on it when it arrives (record_supplier_note).",
    )
    supplier_note_date = models.DateField(
        null=True, blank=True,
        help_text="On a debit note: the date of the supplier's credit note.",
    )
    supplier_note_key = models.CharField(
        max_length=80, blank=True, editable=False,
        help_text="The supplier's credit-note number as GSTR-2B pairs it, within the supplier's "
                  "financial year: what makes it one note.",
    )
    # TCS the supplier collected from the plant (section 206C, e.g. a vehicle over ten lakh): owed to the
    # supplier with the bill, and a credit the plant claims in its own return (O234).
    tcs_amount = models.DecimalField(
        max_digits=18, decimal_places=2, default=Decimal("0"),
        help_text="Tax the supplier collected at source on this bill, as its invoice shows it. Part of what the "
                  "supplier is owed; claimed by the plant in its own return.")
    tcs_section = models.CharField(
        max_length=16, blank=True, help_text="The section the supplier's invoice collects under: 206C(1F).")
    tcs_account = models.ForeignKey(
        "accounting.Account", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="The TCS receivable account the collection waits in until the plant claims it. A debit note "
                  "takes it back from its bill's.")
    currency = models.ForeignKey(
        Currency, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    exchange_rate = models.DecimalField(
        max_digits=18, decimal_places=8, null=True, blank=True, editable=False,
        help_text="Rate to the base currency captured at posting time.",
    )
    payment_terms = models.ForeignKey(
        PaymentTerms, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    purchase_order = models.ForeignKey(
        PurchaseOrder, null=True, blank=True, on_delete=models.PROTECT, related_name="bills"
    )
    payable_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="+")
    debits = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="debit_notes",
        help_text="Set when this bill is a debit note correcting another bill.",
    )
    journal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False
    )
    posted = models.BooleanField(default=False)
    posted_at = models.DateTimeField(null=True, blank=True)
    posted_total = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True, editable=False,
        help_text="The total when it posted, in its own currency. A fact of the "
                  "posting, which cannot change; reports use it to pass over what "
                  "is already settled without working every total out again.",
    )
    is_prepayment = models.BooleanField(
        default=False, editable=False,
        help_text="Money paid to the vendor up front, held as an asset until the "
                  "goods arrive.",
    )
    corrects_old_supply = models.BooleanField(
        default=False, editable=False,
        help_text="A debit note with its own GST on a bill the old system booked: "
                  "it takes back input tax this month.",
    )
    old_bill_value = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True, editable=False,
        help_text="On such a note, what the old bill was for in all: no more is "
                  "debited against it.",
    )
    is_opening_balance = models.BooleanField(
        default=False, editable=False,
        help_text="Brought in at go-live (import_csv open_bills): what the old "
                  "system's bill still had owing. Its credit was claimed there; no "
                  "return here counts it.",
    )
    settlement_discount_amount = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True, editable=False,
        help_text="Early-settlement discount taken against this bill: its discounts' total (BillDiscount, a row "
                  "each).",
    )
    settlement_discount_withdrawn = models.DecimalField(
        max_digits=18, decimal_places=2, default=Decimal("0"), editable=False,
        help_text="Of the discount for paying early, what was taken back when the payment that earned it "
                  "was returned: its discounts' withdrawals in total.",
    )
    # On a debit note: the settlement discount on its bill it undid, rather than claim it back from
    # the vendor as cash we never paid. Facts of the note's posting.
    reversed_discount = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"), editable=False)
    settlement_reversal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
    )
    msme_category = models.CharField(
        max_length=8, blank=True, editable=False,
        choices=[("micro", "Micro"), ("small", "Small"), ("medium", "Medium")],
        help_text="The vendor's MSME category as its Udyam registration said when the bill posted: whether "
                  "the Act's 45 days bind it, and section 43B(h) with them. A vendor reclassified later "
                  "moves no bill.",
    )

    # What a bill keeps of its vendor's profile when it posts, and reads from itself after
    # (audit_invariants, kept_settings_read_live).
    KEPT_FROM = {"tax_profile": ("msme_category",)}

    class Meta:
        ordering = ["-bill_date", "-id"]
        indexes = [models.Index(fields=["bill_date", "id"], name="bill_by_date")]
        permissions = [("post_bill", "Can post bills and issue debit notes")]
        constraints = [
            models.UniqueConstraint(
                fields=["number"], condition=~Q(number=""), name="unique_bill_number"
            ),
            # The vendor's own invoice number, once, per vendor. Paying the
            # same invoice twice because it arrived by post and by email is
            # the single commonest way money leaves an AP department by
            # accident, and nothing else here would have caught it. Debit
            # notes are excluded: they deliberately carry their bill's
            # reference.
            # One vendor invoice is billed once: its number in any case and spacing, within its year (O95).
            models.UniqueConstraint(
                fields=["vendor", "reference_key"],
                condition=Q(debits__isnull=True) & ~Q(reference_key=""),
                name="one_bill_per_vendor_invoice_in_its_year",
            ),
            # A supplier's credit note is answered by one debit note: two would
            # each take the credit back.
            models.UniqueConstraint(
                fields=["vendor", "supplier_note_key"],
                condition=Q(debits__isnull=False) & ~Q(supplier_note_key=""),
                name="one_debit_note_per_supplier_credit_note",
            ),
        ]

    def __str__(self):
        if self.number:
            return f"{self.number} {self.vendor}"
        kind = "DN" if self.debits_id else "BILL"
        return f"{kind}-draft-{self.pk} {self.vendor}"

    def is_debit_note(self):
        return bool(self.debits_id)

    def tax_party(self):
        return self.vendor

    return_date_field = "bill_date"
    posts_late = True

    def corrected_document(self):
        return self.debits

    def _rate_for_posting(self):
        """
        The rate this bill converts at, frozen when it posts.

        A bill in a foreign currency that is revalued later would change
        what was already reported; freezing it is what makes the ledger
        reproducible.
        """
        if self.currency_id is None or self.currency.is_base:
            return Decimal("1")
        return self.currency.rate_on(self.bill_date)

    def clean(self):
        self._check_kind()

    def _check_kind(self):
        if names_another(self, "vendor"):
            require_role(self.vendor, PartyRole.VENDOR)
        if self.is_prepayment and not self.purchase_order_id:
            raise ValidationError("A prepayment must be against a purchase order.")
        if self.is_prepayment and self.debits_id:
            raise ValidationError("A debit note cannot also be a prepayment.")
        if self.debits_id and self.debits.vendor_id != self.vendor_id:
            raise ValidationError("A debit note must be for the same vendor as the bill it corrects.")
        self._check_supplier_note()
        refuse_correcting_a_note(self, "debits")

    @serialised("supplier_note_number", "supplier_note_date", "supplier_note_key")
    def record_supplier_note(self, number, day=None, by=None, reason=""):
        """
        Record the supplier's credit note on this debit note, posted or not
        (O159). It usually arrives a week after the goods went back and the
        note posted, and a receipt return's note posts as the goods go (O154).
        A reference, not money: nothing is re-posted. On a posted note it is
        given once, by whoever may post bills, and never changed after; on a
        draft it is put right by giving it again, until a GSTR-2B line of the
        supplier carries the number standing (the guards registered here).
        """
        if not self.debits_id:
            raise ValidationError({"supplier_note_number": [
                "Only a debit note records a supplier's credit note; a bill's own number is its reference."]})
        # Given once after posting (O154): what the supplier filed is what the company's GSTR-2B pairs,
        # and a posted note's reference is a fact, not a draft. Recorded wrongly (a typo, a date left
        # off), it is corrected by whoever may post bills, with a reason the history keeps; never
        # cleared (the integrator's decision, g22, review Q1).
        correcting = self.supplier_note_number and Bill._base_manager.filter(pk=self.pk, posted=True).exists()
        if correcting:
            dated = f" dated {self.supplier_note_date}" if self.supplier_note_date else ""
            if not str(reason or "").strip():
                raise ValidationError({"supplier_note_number": [
                    f"{self} is posted and records {self.vendor}'s credit note {self.supplier_note_number}{dated}; "
                    "a supplier's credit note is recorded once, and corrected only with a reason."]})
            if by is None or not by.has_perm("purchasing.post_bill"):
                raise PermissionDenied("Only whoever may post bills corrects a posted note's supplier credit note.")
            was = f"{self.supplier_note_number}{dated}"
        if not isinstance(number, str):
            raise ValidationError({"supplier_note_number": ["The supplier's credit note number is text."]})
        number = number.strip()
        if not number:
            raise ValidationError({"supplier_note_number": ["Give the number on the supplier's credit note."]})
        longest = Bill._meta.get_field("supplier_note_number").max_length
        if len(number) > longest:
            raise ValidationError({"supplier_note_number": [
                f"The supplier's credit note number is at most {longest} characters, not {len(number)}."]})
        if self.supplier_note_number:
            for guard in SUPPLIER_NOTE_GUARDS:
                guard(self, self.supplier_note_number)
        self.supplier_note_number, self.supplier_note_date = number, to_date(day)
        self._check_supplier_note()
        self.save(update_fields=sorted(self.SUPPLIER_NOTE_FIELDS))
        if correcting:
            from apps.core.history import EventKind, record

            now = f"{number}" + (f" dated {self.supplier_note_date}" if self.supplier_note_date else "")
            record(self, by, EventKind.ACTION, action="correct supplier note",
                   summary=f"Supplier credit note {was} corrected to {now}: {str(reason).strip()}")
        return self

    def _check_supplier_note(self):
        """
        The supplier's credit note a debit note records: only on a debit note,
        not dated before the bill it corrects nor on a day to come.
        """
        self.supplier_note_number = (self.supplier_note_number or "").strip()
        self.supplier_note_date = to_date(self.supplier_note_date)
        self.supplier_note_key = supplier_note_key(
            self.supplier_note_number, self.supplier_note_date or self.bill_date)
        if not (self.supplier_note_number or self.supplier_note_date):
            return
        if not self.debits_id:
            raise ValidationError({"supplier_note_number": [
                "Only a debit note records a supplier's credit note; a bill's own number is its reference."]})
        # Asked wherever the key is made, clean() included: a note migration 0063 left unkeyed,
        # edited as a draft, was re-keyed here and refused by the constraint in no words (O190).
        clash = (Bill.objects.filter(vendor_id=self.vendor_id, debits__isnull=False,
                                     supplier_note_key=self.supplier_note_key).exclude(pk=self.pk).first()
                 if self.supplier_note_key else None)
        if clash is not None:
            raise ValidationError({"supplier_note_number": [
                f"{clash} already answers {self.vendor}'s credit note {clash.supplier_note_number}; one "
                "credit note is answered by one debit note."]})
        day = self.supplier_note_date
        if day is not None and day < to_date(self.debits.bill_date):
            raise ValidationError({"supplier_note_date": [
                f"{self.debits} is dated {to_date(self.debits.bill_date)}; the supplier's credit note on it "
                f"is not dated {day}."]})
        if day is not None and day > timezone.localdate():
            raise ValidationError({"supplier_note_date": [f"The supplier's credit note is not dated {day}: "
                                                          "that day has not come."]})

    def total(self):
        """What the supplier is owed for it: its lines and their tax, and the TCS it collected (O234)."""
        return super().total() + (self.tcs_amount or Decimal("0"))

    def tcs_taken_back(self, excluding=None):
        """TCS this bill's posted debit notes have taken back."""
        notes = self.debit_notes.filter(posted=True)
        if excluding is not None and excluding.pk:
            notes = notes.exclude(pk=excluding.pk)
        return sum((note.tcs_amount for note in notes), Decimal("0"))

    def _check_tcs(self):
        """
        The TCS a supplier collected: never negative, in rupees, into a TCS
        receivable account the bill names; a debit note's back out of its
        bill's account, and no more than the bill collected and has not had
        back. Not on money paid ahead, which is not built.
        """
        amount = self.tcs_amount or Decimal("0")
        if amount < 0:
            raise ValidationError({"tcs_amount": ["TCS collected is not negative; a debit note takes it back."]})
        if self.debits_id and self.debits.tcs_account_id:
            self.tcs_account_id = self.debits.tcs_account_id
            self.tcs_section = self.tcs_section or self.debits.tcs_section
        if not amount:
            return
        if self.is_prepayment:
            raise ValidationError({"tcs_amount": ["TCS on money paid ahead is not built; record it on the bill."]})
        if self.currency_id not in (None, Company.get().base_currency_id):
            raise ValidationError({"tcs_amount": ["TCS is collected in rupees; this bill is in another currency."]})
        if self.tcs_account_id is None:
            raise ValidationError({"tcs_account": [
                "Name the TCS receivable account the supplier's collection waits in until it is claimed."]})
        refuse_money_kept_as(self, "tcs_account")
        if self.tcs_account.account_type != AccountType.ASSET:
            raise ValidationError({"tcs_account": [
                f"{self.tcs_account} is not an asset account: TCS collected is a credit the plant claims."]})
        if self.debits_id:
            left = self.debits.tcs_amount - self.debits.tcs_taken_back(excluding=self)
            if amount > left:
                raise ValidationError({"tcs_amount": [
                    f"{self.debits} collected {self.debits.tcs_amount} of TCS and {left} is not yet taken back; "
                    f"a debit note does not take back {amount}."]})

    def amount_paid(self):
        # What still stands of the money applied to it (settlement.standing_paid).
        return standing_paid(self)

    def amount_debited(self):
        """Value of posted debit notes issued against this bill."""
        # Filtered here rather than in the query, so a caller's prefetch of
        # debit_notes is used instead of bypassed.
        return sum(
            (note.total() for note in self.debit_notes.all() if note.posted), Decimal("0")
        )

    def amount_prepaid(self):
        """Prepayments drawn down against this bill."""
        return sum(
            (application.amount for application in self.prepayment_applications.all()),
            Decimal("0"),
        )

    def prepayment_applied(self):
        """On a prepayment bill, how much of it has been drawn down."""
        return sum(
            (application.amount for application in self.applications.all()), Decimal("0")
        )

    def prepayment_unapplied(self):
        """
        What is still held. Less what was debited back, or a prepayment
        the vendor returned was drawn down again on the bill and the
        vendor was short-paid by it — the mirror of sales' deposits,
        where the same hole was found first.
        """
        if not self.is_prepayment:
            return Decimal("0")
        return self.total() - self.prepayment_applied() - self.amount_debited()

    def prepayment_base_left(self, account):
        """What is still held, in base, as the prepayment, its drawdowns and its notes booked it."""
        return held_base_left(
            account,
            [self.journal_entry]
            + [application.journal_entry for application in self.applications.all()]
            + [note.journal_entry for note in self.debit_notes.all() if note.posted],
            is_receivable=False,
        )

    @transaction.atomic
    def apply_prepayment(self, prepayment, amount=None, on_date=None):
        """
        Draw a prepayment down against this bill.

        Dr accounts payable / Cr vendor prepayments: the asset is consumed
        because the goods have now arrived, and only the difference is
        still owed.

        Deliberately independent of whether the prepayment bill was
        actually *paid*. Unpaid, the two payables simply sit side by side
        and still add up to what is owed; requiring payment first would
        block the real bill on the company's own slow payment run.
        """
        on_date = correction_date(on_date, max(to_date(self.bill_date), to_date(prepayment.bill_date)),
                                  f"{prepayment.number} is not applied to {self.number} on",
                                  "the later of the two is dated")
        # What is left on the prepayment and due on the bill are each read
        # here, and another drawdown could spend either.
        lock_rows(self, prepayment)
        if not self.posted:
            raise ValidationError("Only a posted bill can draw down a prepayment.")
        if self.is_prepayment or self.is_debit_note():
            raise ValidationError("A prepayment or debit note cannot draw down a prepayment.")
        if not prepayment.is_prepayment or not prepayment.posted:
            raise ValidationError("Only a posted prepayment bill can be drawn down.")
        if prepayment.vendor_id != self.vendor_id:
            raise ValidationError("That prepayment belongs to a different vendor.")
        if prepayment.currency_id != self.currency_id:
            raise ValidationError(
                "The prepayment and the bill are in different currencies; drawing one "
                "down against the other would silently write off the difference."
            )

        left = prepayment.prepayment_unapplied()
        available = min(left, self.amount_due())
        amount = round_money(Decimal(amount)) if amount is not None else available
        if amount <= 0:
            raise ValidationError("There is nothing left to draw down.")
        if amount > available:
            raise ValidationError(
                f"Only {available} can be drawn down here "
                f"({left} left on the prepayment, "
                f"{self.amount_due()} due on the bill)."
            )

        # Taken off the account the prepayment was held in, as its line booked
        # it, not today's setting (O105), as sales draws a deposit down.
        account = prepayment.lines.get().expense_account

        entry, fx_entry = post_drawdown(
            party=self.vendor, held_account=account,
            control_account=self.payable_account, amount=amount,
            held_rate=prepayment.exchange_rate, document_rate=self.exchange_rate,
            date=on_date, reference=self.number,
            memo=f"Prepayment {prepayment.number} applied to {self.number}",
            is_receivable=False,
            held_left=(left, prepayment.prepayment_base_left(account)),
            document_slice=(booked_by(self, self.payable_account), self.total(),
                            self.total() - self.amount_due()),
        )
        return PrepaymentApplication.objects.create(
            bill=self, prepayment=prepayment, amount=amount, date=on_date,
            journal_entry=entry, fx_entry=fx_entry,
        )

    def apply_available_prepayments(self, on_date=None):
        """Draw down every prepayment still outstanding on this bill's order."""
        if not self.purchase_order_id or self.is_prepayment or self.is_debit_note():
            return []
        applied = []
        prepayments = list(self.purchase_order.prepayments().order_by("bill_date", "pk"))
        lock_rows(*prepayments, refresh=False)  # in key order, the ones made after it too, before any is drawn
        for prepayment in prepayments:
            if self.amount_due() <= 0:
                break
            if prepayment.prepayment_unapplied() <= 0:
                continue
            # Drawn down on the later of this bill's day and the prepayment's: never before
            # the prepayment was booked (correction_date, O163).
            day = max(to_date(on_date), to_date(prepayment.bill_date)) if on_date else None
            applied.append(self.apply_prepayment(prepayment, on_date=day))
        return applied

    def discount_due_date(self):
        """The last day an early-settlement discount can be taken."""
        if not self.payment_terms_id or not self.bill_date:
            return None
        return self.payment_terms.discount_due_date(to_date(self.bill_date))

    def settlement_discount(self):
        """What the company saves by paying early, if the terms offer it."""
        if not self.payment_terms_id:
            return Decimal("0")
        return self.payment_terms.discount_amount(self.total())

    def discount_is_available(self, as_of=None):
        deadline = self.discount_due_date()
        if not self.posted or self.is_debit_note() or not deadline:
            return False
        if discount_left(self) <= 0:
            return False
        return (to_date(as_of) or timezone.localdate()) <= deadline

    def settlement_discount_standing(self):
        """The discount for paying early, less what notes undid of it and what was withdrawn."""
        undone = sum((note.reversed_discount for note in self.debit_notes.filter(posted=True)), Decimal("0"))
        return (self.settlement_discount_amount or Decimal("0")) - undone - self.settlement_discount_withdrawn

    @serialised("settlement_discount_withdrawn")
    @takes_back
    def withdraw_unearned_discount(self, on_date=None, payment=None, its_own_only=False,
                                   why="its payment was returned"):
        """
        `payment` returned: take back the discount it earned, and one taken with no payment named once
        the bill owes again (settlement.withdraw_unearned). The entries, none where nothing stands or
        other payments still settle it. Asked under the lock: two returns at once take it back once.
        """
        entries = withdraw_unearned(self, payment, self.payable_account, self.vendor,
                                    to_date(on_date) or timezone.localdate(), its_own_only, why)
        if entries:
            super(Bill, self).save(update_fields=["settlement_discount_withdrawn", "updated_at"])
        return entries

    @serialised("settlement_discount_amount")
    def take_settlement_discount(self, on_date=None, force=False, payment=None):
        """
        Take the early-payment discount the vendor's terms offer, on the
        payment that earned it (`payment`) when one is named. The mirror of
        Invoice.apply_settlement_discount through the one function both call
        (settlement.take_settlement_discount, O109).

        Dr Accounts payable / Cr settlement discount received.
        """
        if on_date is not None or payment is None:
            on_date = correction_date(on_date, self.bill_date, f"{self.number} takes no settlement discount on",
                                      "it was billed")
        entry = settle_discount(
            self, control_account=self.payable_account, party=self.vendor,
            discount_account=Company.get().settlement_discount_received_account,
            account_label="settlement discount received", is_receivable=False, on_date=on_date, payment=payment, force=force)
        super(Bill, self).save(update_fields=["settlement_discount_amount", "updated_at"])
        return entry

    def date_for_discount(self):
        return to_date(self.bill_date)

    def absorbed_into(self):
        """On a debit note: (its document, the part of it absorbed there), for settlement.absorbed_part (O261)."""
        if not self.is_debit_note():
            return None
        return self.debits, self.amount_absorbed()

    def restatement_item(self, day):
        """
        What of it was open on `day` for a restatement at the closing rate (accounting.restatement), or None.
        A prepayment is an advance, a non-monetary item, and is never restated (AS 11 para 11(b)).
        """
        from apps.accounting.restatement import document_item

        if self.is_prepayment:
            return None
        return document_item(self, day, party=self.vendor, account=self.payable_account,
                             side=1 if self.is_debit_note() else -1, later=self.settled_otherwise_on())

    def settled_otherwise_on(self):
        """
        [(day, amount, entries, words)]: everything but a payment that settled it, signed (what took it back is
        negative), with the day of each and the entries that moved its control account for it (None where they
        are not its alone; for a note's part absorbed, the base it cleared). The restatement replays what is
        dated after its day (accounting.restatement).
        """
        from apps.accounting.restatement import absorbed_cleared, absorbed_on_the_note

        if self.is_debit_note():
            return absorbed_on_the_note(self, self.bill_date, self.payable_account)
        rows = []
        for note in self.debit_notes.all():
            if not note.posted:
                continue
            absorbed = note.amount_absorbed()
            whole = absorbed == note.total() and not note.reversed_discount
            # A part absorbed at the base it cleared, the figure the note's own side counts (O388).
            rows.append((note.bill_date, absorbed,
                         entries_booked(note) if whole else absorbed_cleared(note, self.payable_account),
                         f"debit note {note.number}"))
            if note.reversed_discount and note.settlement_reversal_entry_id:
                rows.append((note.settlement_reversal_entry.date, -note.reversed_discount,
                             [note.settlement_reversal_entry], f"discount undone by {note.number}"))
        for row in self.prepayment_applications.all():
            rows.append((row.date, row.amount, [row.journal_entry, row.fx_entry],
                         f"prepayment {row.prepayment.number} drawn"))
        for row in self.tds_deductions.all():
            if row.journal_entry_id is None:
                continue  # at a certificate's nil rate: nothing deducted, nothing posted (O618)
            rows.append((row.date, row.amount, [row.journal_entry], "TDS deducted"))
            if row.reversed_entry_id:
                rows.append((row.reversed_entry.date, -row.amount, [row.reversed_entry], "TDS reversed"))
        for row in self.scrip_payments.all():
            use = row.use
            rows.append((row.date, row.amount, [use.journal_entry], "duty paid by scrip"))
            if use.reversed_entry_id:
                rows.append((use.reversed_entry.date, -row.amount, [use.reversed_entry], "scrip's payment reversed"))
        rows += discount_history(self)
        return rows

    def settled_by_entries(self):
        """Its debit notes and prepayment drawdowns, for a payment to count at what they booked (O209, review F1)."""
        return entries_that_settled(self.debit_notes.all(), self.prepayment_applications.all())

    def amount_absorbed(self):
        """
        On a debit note: how much of it went to reducing its bill's balance
        rather than becoming cash the vendor owes back.

        Notes are absorbed oldest-first, because that is the order they
        were agreed in and a later note cannot retroactively take the
        earlier one's place against the bill.
        """
        if not self.is_debit_note():
            return Decimal("0")
        bill = self.debits
        # Against what the bill still had after everything that settled
        # it, as sales absorbs credit notes: counting payments alone let a
        # note absorb the tax deducted, and the vendor's refund vanished.
        capacity = max(bill.total() - bill._settled_otherwise(), Decimal("0"))
        used = Decimal("0")
        for note in bill.debit_notes.filter(posted=True).order_by("bill_date", "pk"):
            # Less what it recorded undoing: that part cleared nothing owed (settlement.spent_undoing).
            share = min(note.total() - spent_undoing(note), max(capacity - used, Decimal("0")))
            if note.pk == self.pk:
                return share
            used += share
        return Decimal("0")

    def refund_due(self):
        """
        On a debit note: cash the vendor owes back, over and above clearing
        the bill.

        Debit-noting a bill that has already been paid is normal — you pay,
        then find the goods were faulty. The money has left, so the vendor
        owes it back; that is a balance on the note, not a negative one on
        the bill.
        """
        if not self.is_debit_note():
            return Decimal("0")
        # Only a refund that stands: one bounced is owed again (O53), as sales' mirror reads it.
        return self.total() - self.amount_absorbed() - self.reversed_discount - self.amount_paid()

    def amount_due(self):
        if self.is_debit_note():
            return self.refund_due()
        # Debit notes can take a bill to zero but never below it. Beyond
        # that the money has already gone out, so what is left is cash owed
        # back, which lives on the note — a bill reading minus fifty says
        # the company owes a negative amount, which is not a thing.
        paid = self._settled_otherwise()
        # What its debit notes spent undoing a discount is not also debit against it (review F3).
        spent = sum((spent_undoing(note) for note in self.debit_notes.all() if note.posted), Decimal("0"))
        offset = min(self.amount_debited() - spent, max(self.total() - paid, Decimal("0")))
        return self.total() - paid - offset

    @takes_back
    def _undo_settlements_without_money(self):
        """
        Past what it clears of its bill, a debit note undoes the settlement
        discount still standing on it before the vendor owes anything back:
        the discount was never paid, so it is not claimed back as cash.
        The mirror of the credit note's. Dr where each discount was booked /
        Cr payables, at the bill's rate.
        """
        bill = self.debits
        lock_rows(bill)
        earlier = list(bill.debit_notes.filter(posted=True).exclude(pk=self.pk))
        taken = bill.settlement_discount_amount or Decimal("0")
        standing = taken - bill.settlement_discount_withdrawn - sum((note.reversed_discount for note in earlier),
                                                                     Decimal("0"))
        _, discount = undone_by_note(
            self.total(), self.amount_absorbed(), write_off=Decimal("0"), discount=standing,
            discount_taken=taken, document_total=bill.total(),
            whole=sum((note.total() for note in earlier), self.total()) >= bill.total())
        if not discount:
            return
        memo = f"{self.number} undoes the discount taken on {bill.number}"
        entry = JournalEntry.objects.create(date=self.bill_date, reference=self.number, memo=memo)
        # Each discount on the account it was booked to, newest first, at the step in the rounded base of what
        # stands (settlement.undo_discounts, shared with the credit note: O600).
        undo_discounts(bill, discount, standing, bill.payable_account, self.vendor, entry, memo)
        entry.post()
        self.reversed_discount = discount
        self.settlement_reversal_entry = entry
        super(Bill, self).save(update_fields=["reversed_discount", "settlement_reversal_entry", "updated_at"])

    def _settled_otherwise(self):
        """Paid, discounted, met from a prepayment or deducted as tax: not debited."""
        return (
            self.amount_paid()
            + (self.settlement_discount_amount or Decimal("0")) - self.settlement_discount_withdrawn
            + self.amount_prepaid()
            + self.amount_tds()
            + self.amount_paid_by_scrip()
        )

    def amount_paid_by_scrip(self):
        """Basic customs duty on a bill of entry's duty bill paid from a RoDTEP scrip, its use not reversed (L37)."""
        return sum((row.amount for row in self.scrip_payments.all() if row.use.reversed_entry_id is None),
                   Decimal("0"))

    def amount_tds(self):
        """Tax deducted from this bill and not taken back."""
        return sum((row.amount for row in self.tds_deductions.all() if row.reversed_entry_id is None),
                   Decimal("0"))

    def deduct_tds(self, section=None, on_date=None):
        from .tds import deduct

        return deduct(self, section=section, on_date=on_date)

    def settlement_status(self):
        if not self.posted:
            return SettlementStatus.DRAFT
        if self.amount_due() <= 0:
            return SettlementStatus.PAID
        if self.amount_paid() or self.amount_debited() or self.amount_tds() or self.amount_paid_by_scrip():
            return SettlementStatus.PARTIAL
        return SettlementStatus.UNPAID

    def installments(self):
        """
        What falls due when, with money already received applied to the
        earliest installment first.

        A term with no installment lines gives a single row, so a plain
        net-30 document behaves exactly as it always did.

        A micro or small vendor's bill falls due no later than the MSME Act
        says (msme.msme_due), whatever the terms: on net 60 a micro vendor
        is owed on day 45, and the payment run, the aging and dunning all
        read their days from here.
        """
        rows = installment_schedule(
            terms=self.payment_terms if self.payment_terms_id else None,
            document_date=self.bill_date,
            total=self.total(),
            settled=self.total() - self.amount_due(),
        )
        act = self.act_schedule()
        if act is None:
            return rows
        from .msme import earlier_of

        # Each delivery's part by its own day (O160), the terms' where they come first. With no terms
        # nothing was agreed, and the Act's 15 days stand alone (O498): not the bill's own date.
        return earlier_of(rows, act, settled=self.total() - self.amount_due(), agreed=bool(self.payment_terms_id))

    def act_pay_by(self):
        """
        The day the MSME Act says it is paid by, for a micro or small vendor's
        posted bill; else None. Not a debit note's refund, nor money paid up
        front: the Act times payment for what was supplied.
        """
        from .msme import msme_due

        schedule = self.act_schedule()  # once: each reading asks the order line's bills and receipts
        return msme_due(self, schedule) if schedule is not None else None

    def act_schedule(self):
        """[(due or None, amount)]: each delivery's part of a micro or small vendor's posted bill, by the Act's day."""
        from .msme import COVERED, msme_schedule

        if not self.posted or self.msme_category not in COVERED or self.is_debit_note() or self.is_prepayment:
            return None
        return msme_schedule(self)

    def pay_by(self, by=None):
        """
        The day it is due in full: its terms', or the MSME Act's when that
        comes first, delivery by delivery. Given `by`, the earliest day of
        what is still owed and falls due by then: the date beside the amount
        the payment run lists.

        Both read installments(), the one schedule the payment run pays
        from. Read from the whole bill instead, one delivery objected to
        left the run showing 24 Aug beside 600 due on 16 Jul (O189).
        """
        if not self.posted:
            return to_date(self.due_date)
        rows = [row for row in self.installments() if row["due_date"] is not None]
        if by is not None:
            days = [row["due_date"] for row in rows if row["outstanding"] > 0 and row["due_date"] <= to_date(by)]
            return min(days) if days else None
        days = [row["due_date"] for row in rows]
        return max(days) if days else to_date(self.due_date)

    def _was_posted_in_db(self):
        if not self.pk:
            return False
        return Bill.objects.filter(pk=self.pk, posted=True).exists()

    # What a posted debit note may still take: the supplier's credit note it
    # answers, which arrives after the note posts. References, not money.
    SUPPLIER_NOTE_FIELDS = {"supplier_note_number", "supplier_note_date", "supplier_note_key", "updated_at"}

    def locked_before_it(self):
        """
        Its order and every order its lines bill, then the bill a debit note debits: held before
        the bill, in that order (apps.core.models, the lock order). A return to the vendor holds
        the order before it debits the bill.
        """
        billed = self.lines.exclude(order_line=None).values("order_line__order") if self.pk else []
        orders = list(PurchaseOrder.objects.filter(Q(pk=self.purchase_order_id) | Q(pk__in=billed)).order_by("pk"))
        # The prepayments it draws down as it posts, made before it: rows of one model are taken in
        # key order, and apply_prepayment() takes the pair that way (O175, the sales mirror).
        drawn = list(PurchaseOrder(pk=self.purchase_order_id).prepayments().filter(pk__lt=self.pk).order_by("pk")) if (
            self.pk and self.purchase_order_id and not self.is_prepayment and not self.debits_id) else []
        return orders + ([Bill(pk=self.debits_id)] if self.debits_id else []) + drawn

    def locked_before_posting(self):
        """
        What locked_before_it names, and the other bills on its order lines made before it (O499):
        posting may move their split across deliveries, and with it their due day, which is written
        again under their lock. Bills are taken in key order; those made after it, once it is held.
        """
        from .msme import billed_alongside

        named = self.locked_before_it()
        bills = {row.pk: row for row in named if isinstance(row, Bill)}
        bills.update({row.pk: row for row in billed_alongside(self) if row.pk < self.pk})
        return [row for row in named if not isinstance(row, Bill)] + [bills[pk] for pk in sorted(bills)]

    def save(self, *args, **kwargs):
        updating = set(kwargs.get("update_fields") or ())
        if self._was_posted_in_db() and not (updating and updating <= self.SUPPLIER_NOTE_FIELDS):
            raise ValidationError("This bill is posted and immutable. Issue a debit note instead.")
        self._check_kind()
        if self._state.adding and self.vendor_id:
            self.currency = self.currency or self.vendor.default_currency
            self.payment_terms = self.payment_terms or self.vendor.payment_terms
        if self._state.adding and not self.payable_account_id:
            self.payable_account = default_account("payable", "payable_account")
        refuse_money_kept_as(self, "payable_account")
        if not (updating and updating <= self.SUPPLIER_NOTE_FIELDS):
            self._check_tcs()
            self._check_against_its_bill()
        self._key_the_reference(kwargs)
        super().save(*args, **kwargs)

    def _check_against_its_bill(self):
        """A note on its bill's payable account, dated by correction_date (O298); asked at save and post."""
        refuse_a_note_off_its_original(self, "debits", "payable_account", "bill_date",
                                       f"A debit note on {self.debits} is not dated", "it is dated")

    # What the vendor-invoice key is made of: a save naming none of them leaves it as stored.
    REFERENCE_KEYED_BY = {"reference", "bill_date", "vendor", "debits"}

    def _key_the_reference(self, kwargs):
        """
        Key the vendor's invoice number (vendor_invoice_key) as it is written,
        and refuse in words one already on file, in front of the database
        constraint. The constraint is the real control, whatever route the
        row arrives by, but an IntegrityError tells an AP clerk nothing.
        A save naming its fields and none of the key's leaves the key as
        stored: a bill migration 0076 left unkeyed still posts and pays.
        """
        fields = kwargs.get("update_fields")
        if fields is not None and not (self.REFERENCE_KEYED_BY & set(fields)):
            return
        self.reference_key = "" if self.debits_id else vendor_invoice_key(self.reference, self.bill_date)
        if self.reference_key:
            from apps.accounting.gst import document_number

            compared = document_number(self.reference)
            if not any(ch.isalnum() for ch in compared):
                # A placeholder is no number: two "-" of one vendor stood side by side (review F7).
                raise ValidationError({"reference": [
                    f"'{self.reference}' has no letter or digit: it is not the vendor's invoice number. Give the "
                    "number on the invoice, or leave it blank if the vendor gave none."]})
            if len(compared) > INVOICE_NUMBER_LONGEST:
                raise ValidationError({"reference": [
                    f"The vendor's invoice number is {len(compared)} characters as compared; at most "
                    f"{INVOICE_NUMBER_LONGEST}. Give it as the vendor's invoice prints it."]})
        if fields is not None:
            kwargs["update_fields"] = sorted(set(fields) | {"reference_key"})
        if not self.reference_key or not self.vendor_id:
            return
        clash = Bill.objects.filter(
            vendor_id=self.vendor_id, reference_key=self.reference_key, debits__isnull=True
        ).exclude(pk=self.pk).first()
        if clash is not None:
            same = "" if clash.reference == self.reference else f" as '{clash.reference}'"
            raise ValidationError({"reference": [
                f"{self.vendor} invoice '{self.reference}' is already on file{same} as "
                f"{clash}, dated {to_date(clash.bill_date)}: one invoice number in one financial year. "
                "Paying the same invoice twice is what this prevents; if it really is a second invoice, "
                "give it the vendor's own distinct number."]})

    @serialised("posted", held_first=True)
    def delete(self, *args, **kwargs):
        if self.posted:
            raise ValidationError("Posted bills cannot be deleted. Issue a debit note instead.")
        super().delete(*args, **kwargs)

    def _build_journal_entry(self, rate, reverse=False):
        """
        Build the ledger entry in base currency.

        The debits are computed first and the payable is set to their exact
        sum: converting each line independently and rounding can leave the
        two sides a cent apart, which would make a legitimate bill
        unpostable.
        """
        lines = list(self.lines.all())
        if not lines:
            raise ValidationError("Cannot post a bill with no lines.")
        entry = JournalEntry.objects.create(
            date=self.bill_date,
            reference=self.reference or self.number,
            memo=f"{'Debit note' if reverse else 'Bill'} {self.number} "
                 f"{'for' if reverse else 'from'} {self.vendor}",
        )

        # A capitalised charge debits the inventory the goods landed in,
        # not an expense: the freight is part of what the stock cost to get
        # here, and cost of sales is wrong by that amount if it is not.
        landed = defaultdict(Decimal)
        for charge_line, item, _warehouse, base in self.landed_in_base(rate):
            landed[(charge_line.pk, item.pk)] += base
        # A bill's own charge lands where its goods are now, as one from
        # another bill does (land_on_goods): on the shelves they are on, in
        # the runs they went into, and in cost of sales for what was sold.
        # Debited to the destination's inventory, freight on goods gone
        # stayed in stock (O2). A debit note gives back what its bill landed.
        placed = defaultdict(list)
        if not reverse:
            from apps.manufacturing.orders import AddedCost

            for charge_line, receipt_line, amount in self._landed_on_receipt_lines():
                base = round_money(amount * (rate or Decimal("1")))
                item = receipt_line.order_line.item
                memo = f"Landed cost from {self.number}: {charge_line.label()}"
                before = set(AddedCost.objects.filter(journal_entry=entry).values_list("pk", flat=True))
                movements, elsewhere, went = land_on_goods(receipt_line, base, self.number, memo, entry,
                                                           self.bill_date)
                # Kept, so a debit note gives it back off where it went (O2's reverse).
                landing = LandedByItsBill.objects.create(charge_line=charge_line, receipt_line=receipt_line,
                                                         amount=base, went=went)
                landing.movements.set(movements)
                landing.added_costs.set(AddedCost.objects.filter(journal_entry=entry).exclude(pk__in=before))
                on_shelf = sum((movement.value_adjustment for movement in movements), Decimal("0"))
                to_runs = sum((value for _account, value in elsewhere), Decimal("0"))
                for account, value in ([(inventory_account_for, on_shelf)]
                                       + [((lambda _item, a=a: a), v) for a, v in elsewhere]
                                       + [(cogs_account_for, base - on_shelf - to_runs)]):
                    if value:
                        placed[charge_line.pk].append((account(item), value))

        debits = []
        variance_total = Decimal("0")
        exchange_total = Decimal("0")
        consumed = {}
        for line in lines:
            label = line.description or str(line.item)
            net = line.net_amount()
            account = line.posting_account()
            if line.posted_account_id != account.pk:
                line.posted_account = account
                super(BillLine, line).save(update_fields=["posted_account", "updated_at"])
            if line.held_base is not None:
                # The last of a prepayment debited back: the base left on it (last_of_held).
                debits.append((account, line.held_base, label, line.cost_centre))
            elif line.clears_grni():
                # Clear the accrual at exactly what the receipts booked —
                # at their agreed price and at THEIR rate, not this
                # bill's. Clearing it at the billed price instead leaves
                # GRNI holding the difference forever, which is how a
                # supposedly self-clearing account silently accumulates a
                # balance nobody can explain; clearing it at the bill's
                # rate did exactly that for every foreign purchase.
                # What the receipts accrued, discount and all: the
                # receipt accrued the net price, so applying this line's
                # discount again would clear less than went in — which is
                # exactly how a discount used to be left in the accrual.
                # A price the vendor bills differently is variance.
                doc, base = line.accrual(consumed, rate)
                if line.accrued_doc is None:
                    line.accrued_doc = doc.quantize(Decimal("0.000001"))
                    line.accrued_base = base.quantize(Decimal("0.000001"))
                    super(BillLine, line).save(update_fields=[
                        "accrued_doc", "accrued_base", "updated_at",
                    ])
                debits.append((account, round_money(base), label, None))
                variance_total += net - round_money(doc)
                # What the accrual is worth at this bill's rate, against
                # what it was booked at: the rate moved between the goods
                # arriving and the bill, and that is an exchange
                # difference, not a price.
                exchange_total += round_money(doc * rate) - round_money(base)
            elif line.is_charge() and line.charge.capitalise_into_inventory:
                shares = {
                    item_pk: amount for (charge_pk, item_pk), amount in landed.items()
                    if charge_pk == line.pk
                }
                if not shares:
                    # Nothing on this bill to absorb it — a freight-only
                    # bill, say. Expense it rather than refuse.
                    debits.append((account, round_money(net * rate), label, line.cost_centre))
                elif not reverse:
                    for account, base in placed[line.pk]:
                        debits.append((account, base, f"{label} (landed)", None))
                elif line.debits_line_id and line.debits_line.landings.exists():
                    for account, base in self._give_back_landing(line, entry):
                        debits.append((account, base, f"{label} (landed)", None))
                else:
                    for item_pk, base in shares.items():
                        account = inventory_account_for(Item.objects.get(pk=item_pk))
                        debits.append((account, base, f"{label} (landed)", None))
            else:
                debits.append((account, round_money(net * rate), label, line.cost_centre))

        if variance_total:
            # Purchase price variance goes to the P&L rather than revaluing
            # stock: by the time the bill arrives the goods may already have
            # been sold, and chasing the difference through a weighted
            # average that has since moved on costs more than it is worth.
            account = Company.get().purchase_price_variance_account
            if account is None:
                raise ValidationError(
                    f"This bill differs from the agreed price by {variance_total} and the "
                    "company has no purchase price variance account configured."
                )
            debits.append((account, round_money(variance_total * rate), "Price variance", None))

        if exchange_total:
            company = Company.get()
            account = (
                company.fx_loss_account if exchange_total > 0
                else company.fx_gain_account
            )
            if account is None:
                raise ValidationError(
                    f"The rate moved between these goods arriving and this "
                    f"bill, by {exchange_total} in base currency, and the "
                    "company has no exchange "
                    f"{'loss' if exchange_total > 0 else 'gain'} account "
                    "configured to put it in."
                )
            debits.append((account, exchange_total, "Exchange difference", None))

        # Input tax is an asset, not a cost: VAT paid to a vendor is
        # reclaimable, so it is debited to the tax's paid_account rather
        # than buried in the expense. A vendor the fiscal position
        # zero-rates or reverse-charges contributes nothing here, which is
        # the whole point of running the taxes through effective_taxes().
        tax_totals, reverse_totals = defaultdict(Decimal), defaultdict(Decimal)
        line_taxes = self.line_tax_amounts()
        for line in lines:
            for tax, amount in line_taxes.get(line, ()):
                if not amount:
                    continue
                if not tax.applies_to_purchases():
                    raise ValidationError(f"Tax {tax.code} is not configured for purchases.")
                account = tax.account_for(is_sale=False)
                if account is None:
                    raise ValidationError(f"Tax {tax.code} has no paid account.")
                if tax.reverse_charge:
                    # Claimed as credit like any input tax, and owed by the company rather than the vendor:
                    # the two net to nothing on what the vendor is paid. Each tax in base on its own, rounded,
                    # as the return and the GST cash payment read the row it records: summed in the bill's
                    # currency and rounded once, 0.37 + 0.37 USD at 83.3367 booked 61.67 owed against two rows of
                    # 30.83, and the challan left a paisa on the payable for good. Owed into the account the
                    # line's tax is kept at (reverse_charge_accounts_at_posting): a debit note gives back into its bill's,
                    # never into the tax's account as it stands now (mistake 4).
                    # The credit waits until the tax is paid in cash and its document stands (gst.reverse_charge:
                    # Rule 36(1)(b), s.16(2)(a)); it is claimed in the paid account then, not as the bill posts.
                    base = round_money(amount * rate)
                    owed, waiting, _ = reverse_charge_accounts_at_posting(line, tax)
                    if waiting is None:
                        raise ValidationError(
                            f"Tax {tax.code} names no account its reverse-charge credit waits in until the tax is "
                            "paid in cash, so this bill cannot post. The Controller sets it in accounting setup "
                            "(Settings > Taxes: \"Reverse charge credit waits in\").")
                    reverse_totals[waiting] += base
                    reverse_totals[owed] -= base
                    continue
                tax_totals[account] += amount
        for account, amount in tax_totals.items():
            debits.append((account, round_money(amount * rate), "Tax", None))
        for account, amount in reverse_totals.items():
            debits.append((account, amount, "Tax under reverse charge", None))
        if self.tcs_amount:
            # What the supplier collected is owed to it with the bill and claimed back by the plant:
            # Dr TCS receivable / Cr Payables, and a debit note the reverse (O234). In rupees (_check_tcs).
            debits.append((self.tcs_account, round_money(self.tcs_amount * rate),
                           f"TCS {self.tcs_section or ''} collected by {self.vendor}".replace("  ", " "), None))

        payable_total = sum(amount for _, amount, _, _ in debits)
        JournalLine.objects.create(
            entry=entry,
            account=self.payable_account,
            party=self.vendor,
            debit=payable_total if reverse else Decimal("0"),
            credit=Decimal("0") if reverse else payable_total,
            description=f"{'Debit note' if reverse else 'Bill'} {self.number}",
        )
        for account, amount, description, centre in debits:
            if not amount:
                continue
            # A favourable variance — the vendor billed less than agreed —
            # is a negative debit, which a journal line cannot hold. It is
            # the same fact written on the other side.
            positive = amount if amount > 0 else Decimal("0")
            negative = -amount if amount < 0 else Decimal("0")
            JournalLine.objects.create(
                entry=entry, account=account, party=self.vendor,
                debit=negative if reverse else positive,
                credit=positive if reverse else negative,
                description=description, cost_centre=centre,
            )
        return entry

    @serialised("posted", held_first="locked_before_posting")
    @takes_back(when=lambda self: self.is_debit_note())
    def post(self, memo=None, apply_prepayments=True, late=False):
        if self.posted:
            raise ValidationError("This bill is already posted.")
        if self.is_debit_note():
            # Each freight charge it takes back is on the bill it corrects (its edit path).
            from .freight import refuse_releases_off_their_bill, take_back_the_rest_of_a_bill_debited_whole

            refuse_releases_off_their_bill(self)
            take_back_the_rest_of_a_bill_debited_whole(self)
        # Into a day a standing restatement valued, it would be open there at its own rate (g24 review).
        from apps.accounting.restatement import refuse_behind_a_restatement

        refuse_behind_a_restatement([self], self.bill_date, f"{self.number or 'This bill'} is not posted on "
                                                            f"{to_date(self.bill_date)}")
        # Asked again as it posts: the account may have been made a bank's since the draft named it.
        refuse_money_kept_as(self, "payable_account", changed_only=False)
        # What the order has been billed, and paid up front, is decided on
        # below; two bills for one order must not both see the same room.
        # Every order a line bills too, whether or not the bill names it:
        # two typed bills naming no order each found the last 10 of a line
        # unbilled, and both posted.
        lock_rows(self.purchase_order, *PurchaseOrder.objects.filter(
            pk__in=self.lines.exclude(order_line=None).values("order_line__order")))
        order = self.purchase_order
        if order is not None and not self.is_debit_note() and order.status != OrderStatus.CONFIRMED:
            # Asked as a receipt asks, under the same lock: a draft made before the order was
            # cancelled was owed to the vendor for goods that could never come.
            what = "take a prepayment" if self.is_prepayment else "be billed"
            raise ValidationError(f"Only a confirmed order can {what}; {order} is {order.get_status_display().lower()}.")
        if self.is_prepayment:
            self._check_prepayment_shape()
            self._check_prepayment_room()

        self.bill_date = to_date(self.bill_date)
        if not self.is_debit_note() and self.total() <= 0:
            raise ValidationError(
                "This bill has no value to post. Give its lines a quantity and price."
            )
        if not self.is_debit_note():
            self._check_against_order()
            from .tds import refuse_posting_without_a_rate

            refuse_posting_without_a_rate(self)
        if not (self.is_debit_note() or self.is_prepayment or self.is_opening_balance):
            # The input credit is claimed against the vendor's invoice number, and the check that refuses
            # one invoice billed twice keys on it: a blank one passed both (O396). A note carries the
            # supplier's credit note under its own rule; an advance has no invoice yet.
            from apps.accounting.gst import GstSettings, charges_gst, refuse_untaxed_lines

            # Under GST, from a vendor whose invoice carries the tax the credit is claimed on: the plant is
            # registered, so every real bill from a regular registrant.
            if GstSettings.active() is not None and charges_gst(self.vendor) and not self.reference.strip():
                raise ValidationError({"reference": [
                    f"{self.number or 'This bill'} is not posted without the vendor's invoice number: the "
                    "input credit is claimed against it, and it is what tells this invoice from one billed "
                    "twice."]})
            refuse_untaxed_lines(self.lines.all(), self.vendor, f"{self.number or 'This bill'} is not posted",
                                 purchase=True)
            self.refuse_taxes_taken_under_another_position()
        elif self.is_debit_note():
            from apps.accounting.gst import refuse_untaxed_lines

            # A fall in the circular met by a debit note takes back the goods' price as the supplier's note says,
            # taxed as its order line: asked of what it varies (O617).
            refuse_untaxed_lines(self.lines.filter(varies__isnull=False), self.vendor,
                                 f"{self.number or 'This debit note'} is not posted", purchase=True)
        # Its return month before its number: a bill dated in a filed month is refused as the draft it is,
        # and the refusal takes no number from the series (gst1). record_taxes() asks again as it writes.
        self.month_to_report_in(late)
        if not self.number:
            if self.is_debit_note():
                self.number = DocumentSequence.next_for(
                    "purchasing.debit_note", self.bill_date, name="Debit Notes", prefix="DN-"
                )
            else:
                self.number = DocumentSequence.next_for(
                    "purchasing.bill", self.bill_date, name="Vendor Bills", prefix="BILL-"
                )

        self.exchange_rate = self._rate_for_posting()
        self.terms_due_date = self.due_date = (
            self.payment_terms.due_date(self.bill_date)
            if self.payment_terms_id else self.bill_date
        )
        # Whether the MSME Act binds it is a fact of the day it was booked: read
        # live, a micro vendor's unpaid bill left the 43B(h) list once the vendor
        # was reclassified. A debit note is its bill's.
        if self.is_debit_note():
            self.msme_category = self.debits.msme_category
        else:
            from apps.accounting.models import PartyTaxProfile

            profile = PartyTaxProfile.objects.filter(party_id=self.vendor_id).first()
            self.msme_category = profile.msme_category if profile else ""

        # Its lines, and the lines a note gives back, in one call in key order, before the shelves a
        # charge lands on: each line is written again as the entry is built, and a document's lines
        # are taken before the stock (O182).
        # The bills on its order lines made after it, after it and before the lines, by the lock order:
        # their due day may move once this one takes its deliveries (O499). Those made before it are held
        # already (locked_before_posting); no other bill posts on these lines while the orders are held.
        from .msme import billed_alongside

        alongside = billed_alongside(self)
        lock_rows(*(row for row in alongside if row.pk > self.pk))
        held = list(self.lines.select_related("debits_line"))
        lock_rows(*held, *(line.debits_line for line in held if line.debits_line_id), refresh=False)
        if self.is_debit_note():
            original = self.debits
            if not original.posted or not original.journal_entry_id:
                raise ValidationError("Cannot post a debit note against an unposted bill.")
            original.refuse_debiting_what_another_owns(note=self)
            # Asked again as the note posts, under the lines' locks: a note drafted before the
            # charge was landed or capitalised was refused nowhere, being saved before either.
            given_back = list(self.lines.filter(debits_line__isnull=False).select_related("debits_line"))
            lock_rows(*(line.debits_line for line in given_back))
            for line in given_back:
                line.refuse_giving_back_what_moved()
            # Rule B's correcting half, asked again under the debited bill's lock (held first): a note
            # gives back only lines of the bill it debits, and no more of each than is left.
            for line in self.lines.select_related("debits_line__bill"):
                refuse_correcting_another_line(line, self, "debits_line", "debits")
            self._check_against_its_bill()
            if not original.is_prepayment and not self.corrects_old_supply:
                refuse_correcting_past_what_it_holds(given_back, "debits_line", BillLine.quantity_debited, on="bill")
                # A line typed in naming none of the bill's: the note as a whole, within the bill (O298).
                refuse_giving_back_past_the_document(self, "debits", "debits_line", "bill")
            elif original.is_prepayment:
                # A prepayment is held by value: no more than is left of it, however the note was made (O644).
                give_back_what_is_held(
                    self, original, list(self.lines.all()), line_field="debits_line", value=self.total(),
                    left=original.prepayment_unapplied(),
                    base_left=original.prepayment_base_left(original.lines.get().expense_account))
            # Debit at the rate the bill was booked at, never today's, so
            # correcting an old foreign-currency bill can't book an FX gain.
            self.exchange_rate = original.exchange_rate or Decimal("1")
            entry = self._build_journal_entry(self.exchange_rate, reverse=True)
            # A note that happens to give back every line in full is
            # additionally linked as a reversal, exactly as Sales does, so
            # the common case still reads as one entry undoing another.
            if self._is_full_debit_of(original):
                entry.reverses = original.journal_entry
                entry.save(update_fields=["reverses"])
            entry.post(correcting=True)
        else:
            entry = self._build_journal_entry(self.exchange_rate)
            entry.post(opening_balance=self.is_opening_balance)

        # `late`: a supplier's invoice received after its month's GSTR-3B was filed (O727, record_taxes).
        self.record_taxes(late=late)
        self.journal_entry = entry
        self.posted = True
        self.posted_at = timezone.now()
        self.posted_total = self.total()
        super(Bill, self).save(update_fields=[
            "number", "bill_date", "due_date", "terms_due_date", "exchange_rate", "journal_entry",
            "posted", "posted_at", "taxes_recorded", "party_gstin", "party_registration",
            "place_of_supply", "posted_total", "msme_category", "updated_at",
        ])
        # The day it is due is the Act's when that comes first (O498): written now the bill is posted
        # and its parts can be read.
        from .msme import keep_due_dates

        keep_due_dates([self])
        # Dated before a bill already posted on the same order line, it takes the deliveries that bill was
        # read against, and that bill falls due by the later ones (O499): each written again, held above.
        from .msme import COVERED

        keep_due_dates(list(Bill.objects.filter(pk__in=[row.pk for row in alongside], posted=True,
                                                msme_category__in=COVERED).order_by("pk")))

        self._record_landed_cost()
        if self.is_debit_note():
            self._undo_settlements_without_money()
            # What a note takes back elsewhere, asked of the module that knows (gst: the self-invoice of a
            # reverse-charge supply wholly taken back is cancelled with it). Inside the note's transaction.
            for follow_up in DEBIT_NOTE_FOLLOW_UPS:
                follow_up(self)

        # Draw down the order's prepayments automatically. Leaving it to
        # the caller means the day someone forgets, the vendor is paid the
        # full amount on top of money already sent, and the prepayment sits
        # as an asset nobody ever clears.
        if apply_prepayments:
            self.apply_available_prepayments(on_date=self.bill_date)
        for follow_up in AFTER_BILL_POSTED:
            follow_up(self)

    def _record_landed_cost(self):
        """
        Write the allocation into the stock ledger as value-only movements.

        Without this the GL says the stock is worth more and
        average_cost() does not, which is the exact drift this codebase
        derives valuation to avoid — and the next sale would post a COGS
        that disagrees with the inventory it relieved.
        """
        # A debit note takes off the goods what it gives back: skipped for
        # notes, the ledger lost the freight and the shelf kept it. A bill
        # put its own on the goods as it posted (land_on_goods).
        if not self.is_debit_note():
            return
        sign = Decimal("-1")
        for charge_line, item, warehouse, base in self.landed_in_base(self.exchange_rate):
            if charge_line.debits_line_id and charge_line.debits_line.landings.exists():
                continue  # given back off where it is now, as the note posted (_give_back_landing)
            StockMovement.objects.create(
                item=item,
                warehouse=warehouse,
                movement_type=MovementType.ADJUSTMENT,
                uom=item.uom,
                quantity=Decimal("0"),
                value=sign * base,
                reference=self.number,
                occurred_at=timezone.now(),
                booked_on=self.bill_date,
                notes=f"Landed cost from {self.number}: {charge_line.label()}",
            )

    def _give_back_landing(self, line, entry):
        """
        [(account, value)]: what a note's charge line gives back of what its
        bill landed on the goods, taken off where the goods are now by the
        rule the release follows (take_back_landed): the shelves the value
        is on, the runs it went into, cost of sales for the rest. Off the
        warehouse the receipt was bound for, a refund after a put-away left
        the stock room at -80. Total first across notes: what this one and
        those before it give back, less what those before it gave.
        """
        original = line.debits_line
        landings = list(original.landings.select_related("receipt_line__order_line__item").order_by("id"))
        whole = original.net_amount()
        total = sum((landing.amount for landing in landings), Decimal("0"))
        before = sum((note.net_amount() for note in original.debit_lines.filter(bill__posted=True)
                      .exclude(pk=line.pk)), Decimal("0"))
        given = min(line.net_amount(), whole - before)
        back = round_money(total * (before + given) / whole) - round_money(total * before / whole) \
            if whole else Decimal("0")
        rows, remaining = [], back
        memo = f"Landed cost given back on {self.number}"
        for index, landing in enumerate(landings):
            part = remaining if index == len(landings) - 1 else round_money(back * landing.amount / total)
            remaining -= part
            if not part:
                continue
            item = landing.receipt_line.order_line.item
            off_shelf, elsewhere = take_back_landed(
                item, list(landing.movements.select_related("warehouse", "adjusts", "lot", "bin").order_by("id")),
                list(landing.added_costs.select_related("work_order")), landing.amount, part, entry,
                self.bill_date, memo, self.number, went=landing.went)
            to_runs = sum((value for _account, value in elsewhere), Decimal("0"))
            for account, value in ([(inventory_account_for(item), off_shelf)] + list(elsewhere)):
                if value:
                    rows.append((account, value))
            if part - off_shelf - to_runs:
                rows.append((cogs_account_for(item), part - off_shelf - to_runs))
        return rows

    def _landed_cost_given_back(self, charges):
        """
        A debit note follows what its original lines did: a charge the
        bill landed on its goods comes back off those goods, in the shares
        it went on, as much of it as the note gives back. Spread afresh
        over the note's own lines, a freight refund with no goods on the
        note fell back to the freight account, which the landing had left
        empty, and the stock kept the freight.
        """
        original = [row for row in self.debits.landed_cost_allocations()] if charges else []
        rows = []
        for line in charges:
            mine = [row for row in original if row[0].pk == line.debits_line_id]
            whole, given = line.debits_line.net_amount() if line.debits_line_id else Decimal("0"), line.net_amount()
            remaining = given
            for index, (_charge, item, warehouse, amount) in enumerate(mine):
                share = remaining if index == len(mine) - 1 else round_money(given * amount / whole)
                remaining -= share
                if share:
                    rows.append((line, item, warehouse, share))
        return rows

    def landed_in_base(self, rate):
        """
        The landed shares at the rate the bill is booked at, each rounded
        once, for the ledger and the shelf alike. The shelf took the bill's
        own figures: a euro bill's landed freight put 88.00 in the
        inventory account and 80.00 on the stock.
        """
        rate = rate or Decimal("1")
        return [(line, item, warehouse, round_money(amount * rate))
                for line, item, warehouse, amount in self.landed_cost_allocations()]

    def landed_cost_lines(self):
        """Charge lines on this bill that capitalise into stock value."""
        return [
            line for line in self.lines.all()
            if line.is_charge() and line.charge.capitalise_into_inventory
        ]

    def landed_cost_allocations(self):
        """
        [(bill_line, item, warehouse, amount)] spreading capitalised
        charges over the goods they brought in.

        Allocated by value across the stocked lines of the same bill, then
        across the receipts those lines drew on, in proportion to the
        quantity each warehouse took. Splitting by warehouse matters
        because per-warehouse valuation is a real number here, not a
        rollup — dumping the whole charge on one site would skew it.

        A capitalised charge with nothing on the bill to absorb it falls
        back to being expensed. Refusing would block a legitimate
        freight-only bill, and inventing an allocation across goods this
        bill says nothing about would be worse.
        """
        charges = self.landed_cost_lines()
        if self.is_debit_note():
            return self._landed_cost_given_back(charges)
        if not charges:
            return []

        absorbers = [
            (line, line.net_amount()) for line in self.lines.all()
            if not line.is_charge() and line.clears_grni() and line.net_amount() > 0
        ]
        absorbable = sum((amount for _, amount in absorbers), Decimal("0"))
        if absorbable <= 0:
            return []

        allocations = []
        for charge_line in charges:
            remaining = charge_line.net_amount()
            for index, (line, amount) in enumerate(absorbers):
                is_last = index == len(absorbers) - 1
                share = remaining if is_last else round_money(
                    charge_line.net_amount() * amount / absorbable
                )
                remaining -= share
                if share <= 0:
                    continue
                allocations.extend(
                    self._split_across_warehouses(charge_line, line, share)
                )
        return allocations

    def _landed_on_receipt_lines(self):
        """
        [(charge_line, receipt_line, amount)]: landed_cost_allocations, by
        the receipt line that brought the goods in rather than by the
        warehouse it was bound for, so each share can follow its goods.
        """
        rows = []
        for charge_line, goods_line, share in self._landed_on_goods_lines():
            weighed = self._receipts_this_line_pays_for(goods_line)
            total = sum((weight for _line, weight in weighed), Decimal("0"))
            remaining = share
            for index, (receipt_line, weight) in enumerate(weighed):
                part = remaining if index == len(weighed) - 1 else round_money(share * weight / total)
                remaining -= part
                if part:
                    rows.append((charge_line, receipt_line, part))
        return rows

    def _receipts_this_line_pays_for(self, goods_line):
        """
        [(receipt line, quantity)]: the receipts a bill's goods line pays for
        (R2). Bills clear receipts in the order they came, each after those
        posted before it (the rule O94's returns read), so the line's place
        among the order line's bills says which receipts its freight landed
        on. Spread over every receipt, a second bill's 60 put 30 on goods the
        first bill paid for, long written off. With no receipt in its range
        yet (billed ahead), every receipt of the line, by quantity.
        """
        if not goods_line.order_line_id:
            return []
        receipts = list(goods_line.order_line.receipt_lines.filter(
            receipt__posted=True, receipt__reverses__isnull=True,
        ).order_by("receipt__receipt_date", "receipt_id", "id"))
        start = sum((line.quantity for line in BillLine.objects.filter(
            order_line_id=goods_line.order_line_id, bill__posted=True, bill__debits__isnull=True,
        ).exclude(bill=self)), Decimal("0"))
        end, at, found = start + goods_line.quantity, Decimal("0"), []
        for line in receipts:
            low, at = at, at + line.quantity_received
            overlap = min(at, end) - max(low, start)
            if overlap > 0:
                found.append((line, overlap))
        return found or [(line, line.quantity_received) for line in receipts]

    def _landed_on_goods_lines(self):
        """[(charge_line, goods_line, share)]: each capitalised charge by the value of the bill's goods."""
        charges = self.landed_cost_lines()
        absorbers = [
            (line, line.net_amount()) for line in self.lines.all()
            if not line.is_charge() and line.clears_grni() and line.net_amount() > 0
        ]
        absorbable = sum((amount for _, amount in absorbers), Decimal("0"))
        if not charges or absorbable <= 0:
            return []
        rows = []
        for charge_line in charges:
            remaining = charge_line.net_amount()
            for index, (line, amount) in enumerate(absorbers):
                share = remaining if index == len(absorbers) - 1 else round_money(
                    charge_line.net_amount() * amount / absorbable)
                remaining -= share
                if share > 0:
                    rows.append((charge_line, line, share))
        return rows

    def _split_across_warehouses(self, charge_line, goods_line, amount):
        receipts = []
        if goods_line.order_line_id:
            receipts = [
                (receipt_line.warehouse, receipt_line.quantity_received)
                for receipt_line in goods_line.order_line.receipt_lines.filter(
                    receipt__posted=True, receipt__reverses__isnull=True
                )
            ]
        if not receipts:
            return []

        total = sum((quantity for _, quantity in receipts), Decimal("0"))
        rows, remaining = [], amount
        for index, (warehouse, quantity) in enumerate(receipts):
            is_last = index == len(receipts) - 1
            share = remaining if is_last else round_money(amount * quantity / total)
            remaining -= share
            if share:
                rows.append((charge_line, goods_line.item, warehouse, share))
        return rows

    def _check_against_order(self):
        """
        The match itself: quantity against the order and the receipt,
        price against the order.

        Without the order_line link a vendor could bill the same delivery
        three times and nothing would notice — the identical defect that
        turned up in Sales, where one 1,000 order was invoiced for 3,000.
        """
        from apps.core.api import plain

        tolerance = Company.get().purchase_price_tolerance_percent or Decimal("0")
        going = defaultdict(Decimal)
        for line in self.lines.select_related("order_line__order"):
            if not line.order_line_id:
                self._refuse_paying_for_goods_on_order(line)
                continue
            # Rule B, asked again under the orders' locks: the bill's vendor, currency or order may
            # have changed since the line was saved, and the line's order been cancelled.
            refuse_naming_another_order_line(line, self, "vendor", "purchase_order")
            order_line = line.order_line
            if order_line.order.status != OrderStatus.CONFIRMED:
                raise ValidationError(
                    f"{order_line.label()} is on {order_line.order}, which is "
                    f"{order_line.order.get_status_display().lower()}; only a confirmed order is billed.")
            already = order_line.quantity_billed()
            # Two lines of one bill on one order line count together.
            going[order_line.pk] += line.quantity
            limit = order_line.bill_limit()
            if already + going[order_line.pk] > limit:
                what = ("received quantity of a line closed short" if order_line.is_closed_short()
                        else "received quantity of a line met within its tolerance"
                        if order_line.is_met_short(order_line.quantity_received()) else "ordered quantity")
                if order_line.quantity_on_consignment():
                    what += f" less the {plain(order_line.quantity_on_consignment())} that came on consignment"
                raise ValidationError(
                    f"Billing {plain(going[order_line.pk])} of {order_line.item} would exceed the {what} "
                    f"({plain(limit)}; {plain(already)} already billed)."
                )
            # A charge never arrives, so the receipt leg of the match does
            # not apply to it — the quantity and price legs still do.
            if order_line.order.bill_policy == BillPolicy.RECEIVED and not order_line.is_charge():
                received = order_line.quantity_received()
                if already + going[order_line.pk] > received:
                    raise ValidationError(
                        f"Only {received} of {order_line.item} has been received and "
                        f"{already} is already billed; this order is billed on receipt, "
                        f"so {going[order_line.pk]} cannot be billed yet."
                    )
            # The price leg compares what each side charges a unit after its
            # discount: agreed 100 less 10% is 90 a unit, so a bill at 100
            # with no discount is 10 a unit over, not on the price (O91).
            ordered_net = net_unit_price(order_line)
            billed_net = net_unit_price(line)
            allowed = round_money(ordered_net * (Decimal("100") + tolerance) / Decimal("100"))
            if billed_net > ordered_net and billed_net > allowed:
                raise ValidationError(
                    f"{order_line.item} was ordered at {priced(order_line)} but billed at "
                    f"{priced(line)}, beyond the {tolerance}% tolerance. Agree a "
                    "revised price on the order, or query the bill."
                )

    def _refuse_paying_for_goods_on_order(self, line):
        """
        A line naming no order line, for stocked goods this vendor has
        delivered on an order and not yet been billed for, is refused: it
        names the order line it pays.

        Nothing counts a line without the link against any order, so the
        order still owed the whole bill: 10 @ 5 received, a typed bill for
        the item cleared the 50 of accrual, the order's own bill then paid
        the same 50 again, and payables stood at -100 for 50 received.
        """
        if not (line.item_id and line.item.track_inventory):
            return
        lines = PurchaseOrderLine.objects.filter(item_id=line.item_id, order__vendor_id=self.vendor_id)
        if self.purchase_order_id:
            lines = lines.filter(order_id=self.purchase_order_id)
        waiting = [(order_line, order_line.quantity_received() - order_line.quantity_billed())
                   for order_line in lines.select_related("order")]
        waiting = [f"{order_line.order} ({format(left.normalize(), 'f')})"
                   for order_line, left in waiting if left > 0]
        if waiting:
            raise ValidationError({"order_line": [
                f"{line.item} has come in from {self.vendor} and is not billed on {', '.join(waiting)}. "
                "Name the order line this bill pays, or the order's own bill would pay for it again."]})

    def match_report(self):
        """Ordered / received / billed per line, for anyone checking a bill."""
        rows = []
        for line in self.lines.all():
            order_line = line.order_line
            rows.append({
                "line": line,
                "item": line.item,
                "quantity_billed": line.quantity,
                "quantity_ordered": order_line.quantity if order_line else None,
                "quantity_received": order_line.quantity_received() if order_line else None,
                "price_ordered": order_line.unit_price if order_line else None,
                "price_billed": line.unit_price,
                "price_variance": (
                    net_unit_price(line) - net_unit_price(order_line) if order_line else None
                ),
                "matched": bool(order_line),
                "billed_not_held": (
                    order_line.quantity_billed_not_held() if order_line else None
                ),
            })
        return rows

    def _is_full_debit_of(self, original):
        """True when this note gives back every line of `original` in full."""
        debited = defaultdict(Decimal)
        for line in self.lines.all():
            if not line.debits_line_id:
                return False
            debited[line.debits_line_id] += line.quantity
        if original.is_prepayment:
            # Debited by amount, one line of one at what is left: in full
            # only when nothing had been drawn down.
            return self.total() == original.total()
        original_lines = list(original.lines.all())
        if len(debited) != len(original_lines):
            return False
        return all(debited.get(line.pk) == line.quantity for line in original_lines)

    @serialised("posted", held_first=True)
    @takes_back
    def create_debit_note(self, memo="", quantities=None, accruals=None, amount=None,
                          supplier_note_number="", supplier_note_date=None, on_date=None, post=True,
                          by_its_owner=False, after_goodwill=False):
        """
        Debit this bill. By default the whole thing; pass `quantities` as
        {bill_line: quantity} to give back part of it, which is what a
        partial goods return needs. `supplier_note_number` and
        `supplier_note_date` record the supplier's credit note for it, which
        GSTR-2B pairs the note with.

        Sales has had partial credit notes since its first pass. The
        purchase side could only ever reverse a bill in full, so a vendor
        who short-shipped one line of ten had to have the entire bill
        cancelled and re-entered.

        A prepayment is debited by `amount`: part of what is left of it,
        or by default all.

        `after_goodwill`: a goods return, priced to its share of what is left after a debit typed on no line (a
        goodwill debit of part, O448, the sales mirror). The accrual it puts back is what the returned receipt lines
        booked, whatever it is priced at: the difference is the price variance the posting books.
        """
        if not self.posted:
            raise ValidationError("Only a posted bill can be corrected with a debit note.")
        if self.debits_id:
            raise ValidationError("Cannot issue a debit note against a debit note.")
        self.refuse_debiting_what_another_owns(by_its_owner=by_its_owner)
        supplier_note = {"supplier_note_number": supplier_note_number or "",
                         "supplier_note_date": to_date(supplier_note_date)}
        if self.is_prepayment:
            return self._debit_prepayment(memo, quantities, amount, supplier_note)
        if amount is not None:
            raise ValidationError("A bill is debited by the quantities of its lines, not by an amount.")

        if quantities is None:
            selected = [(line, line.quantity_debitable()) for line in self.lines.all()]
            selected = [(line, quantity) for line, quantity in selected if quantity > 0]
        else:
            selected = [(line, quantity) for line, quantity in quantities.items() if quantity > 0]
            for line, quantity in selected:
                if line.bill_id != self.pk:
                    raise ValidationError("That line belongs to a different bill.")
                if quantity > line.quantity_debitable():
                    raise ValidationError(
                        f"Only {line.quantity_debitable()} of '{line}' is left to debit; "
                        f"cannot debit {quantity}."
                    )
        if not selected:
            raise ValidationError("Nothing to debit.")

        # Dated on `on_date` (a return's day), never before the bill it debits nor on a day to come.
        # A January return's note fell in October, in the wrong period and GST month. A note made by
        # hand is dated by correction_date too, as sales' credit notes are: today, or the bill's own
        # day when the bill is dated later (O297; it was today, before the bill).
        day = correction_date(on_date, self.bill_date, f"{self.number} is not debited on", "it is dated")
        debit_note = Bill.objects.create(
            vendor=self.vendor,
            bill_date=day,
            reference=self.reference,
            currency=self.currency,
            payment_terms=self.payment_terms,
            payable_account=self.payable_account,
            debits=self,
            **supplier_note,
        )
        planned = [(line, quantity, line.unit_price, line.discount_percent) for line, quantity in selected]
        if after_goodwill:
            planned = priced_within(planned, self, "debits", "bill", BillLine, BillLine.quantity_debited)
        # A line priced to the paisa as two (priced_within) puts back its accrual in its quantity's share, the last
        # part taking what is left, so the line's accrual comes back whole.
        accrued_left = {line: accruals[line] for line, _ in selected if accruals and line in accruals}
        quantity_left = {line: quantity for line, quantity in selected}
        for line, quantity, price, discount in planned:
            note_line = BillLine.objects.create(
                bill=debit_note,
                order_line=line.order_line,
                debits_line=line,
                item=line.item,
                charge=line.charge,
                description=line.description,
                quantity=quantity,
                unit_price=price,
                discount_percent=discount,
                expense_account=line.expense_account,
                given_taxes=line.taxes.all(),
            )
            if line in accrued_left:
                # What the returned receipt lines accrued, net of the
                # order's discount as they booked it.
                doc, base = accrued_left[line]
                if quantity < quantity_left[line]:
                    share = quantity / quantity_left[line]
                    part = ((doc * share).quantize(Decimal("0.000001")), (base * share).quantize(Decimal("0.000001")))
                    accrued_left[line] = (doc - part[0], base - part[1])
                    doc, base = part
                quantity_left[line] -= quantity
                note_line.accrued_doc = doc
                note_line.accrued_base = base
                super(BillLine, note_line).save(update_fields=[
                    "accrued_doc", "accrued_base", "updated_at",
                ])
        self._take_back_tcs(debit_note)
        # `post=False`: raised by someone who may not post bills (a goods return), it waits as a draft,
        # its TCS with it, for the AP side to post (review F8).
        if post:
            debit_note.post(memo=memo)
        return debit_note

    def _take_back_tcs(self, note):
        """
        A debit note takes back the TCS its bill collected on what it gives
        back, at the bill's share: all that is left when it gives back the
        rest of the bill, else its subtotal's part, rounded (O234).
        """
        if not self.tcs_amount:
            return
        left = self.tcs_amount - self.tcs_taken_back()
        whole = self.subtotal()
        given = note.subtotal() + sum((other.subtotal() for other in self.debit_notes.filter(posted=True)),
                                      Decimal("0"))
        share = (left if (whole <= 0 or given >= whole)
                 else min(left, round_money(self.tcs_amount * note.subtotal() / whole)))
        if share > 0:
            note.tcs_amount = share
            note.save()

    def refuse_debiting_what_another_owns(self, note=None, by_its_owner=False):
        """
        A bill another document owns is corrected through that document, which gives back what it landed on the
        goods as well: debited here, the payable fell while the duty or the price change stayed on the shelves and
        its account kept the difference for good. Asked by create_debit_note before a note is made
        (`by_its_owner` when its bill of entry voids it) and by post() of every note (`note`), so one typed in
        by hand, which never passed create_debit_note, is asked too (O640): the owner's own is the one its bill
        of entry recorded as its void note.
        """
        from .imports import BillOfEntry
        from .rate_contracts import RateDifferenceNote

        entry = BillOfEntry.objects.filter(duty_bill=self).first()
        if entry is not None and not by_its_owner and (note is None or entry.void_note_id != note.pk):
            raise ValidationError(f"{self.number} is the duty of {entry}: void the bill of entry, or re-assess it, "
                                  "which gives the duty back off the goods.")
        owner = RateDifferenceNote.objects.filter(bill=self).first()
        if owner is not None:
            raise ValidationError(f"{self.number} is {owner}'s supplementary bill: a fall in the circular is a new "
                                  "rate-difference note, which lands on the goods as well.")

    @takes_back
    def debit_old_supply(self, lines, memo="", on_date=None, old_value=None,
                         supplier_note_number="", supplier_note_date=None):
        """
        A debit note with GST on a bill the old system booked: the mirror
        of Invoice.credit_old_supply (apps/accounting/old_supply.py).
        """
        from apps.accounting.old_supply import check_room, checked_lines

        if not self.is_opening_balance or self.is_debit_note():
            raise ValidationError(
                f"{self} is not a bill from the old system; debit it the ordinary way.")
        if not self.posted:
            raise ValidationError("Only a posted bill can be corrected with a debit note.")
        checked = checked_lines(lines, "expense_account", "debit")
        with transaction.atomic():
            lock_rows(self)
            earlier = list(self.debit_notes.filter(posted=True, corrects_old_supply=True))
            if old_value is None:
                old_value = next((note.old_bill_value for note in earlier
                                  if note.old_bill_value is not None), None)
            note = Bill.objects.create(
                vendor=self.vendor, bill_date=correction_date(on_date, self.bill_date,
                                                              f"{self.number} is not debited on", "it was billed"),
                reference=self.reference, currency=self.currency,
                payment_terms=self.payment_terms, payable_account=self.payable_account,
                debits=self, corrects_old_supply=True, old_bill_value=old_value,
                supplier_note_number=supplier_note_number or "", supplier_note_date=to_date(supplier_note_date),
            )
            for fields, taxes in checked:
                BillLine.objects.create(bill=note, given_taxes=taxes, **fields)
            check_room(old_value, sum((n.total() for n in earlier), Decimal("0")),
                       note.total(), "bill", "debited")
            note.post(memo=memo or None)
        return note

    def _check_prepayment_shape(self):
        """
        A prepayment is one line of money held on the vendor prepayment
        account, and nothing else. Asked at posting, as sales asks of a
        down payment, for the same reasons.
        """
        lines = list(self.lines.all())
        if len(lines) != 1:
            raise ValidationError(
                f"A prepayment is a single line of money held; this one has {len(lines)}. "
                "Bill anything else on its own bill."
            )
        (line,) = lines
        if line.item_id or line.charge_id or line.order_line_id:
            raise ValidationError("A prepayment line is money held, not goods or a charge.")
        if line.quantity != 1 or line.discount_percent:
            raise ValidationError("A prepayment line is one of its amount, with no discount.")
        if line.taxes.exists():
            raise ValidationError("Tax on a prepayment is not supported; post it without tax.")
        account = Company.get().vendor_prepayment_account
        if account is None or line.expense_account_id != account.pk:
            raise ValidationError(
                "A prepayment is debited to the vendor prepayment account, which is what "
                "the bill draws it down from."
            )

    def _check_prepayment_room(self):
        """Prepayments cannot exceed the order, asked at posting as sales asks of deposits."""
        order = self.purchase_order
        if order is None:
            return
        taken, worth = order.prepayment_total(), order.worth_at_most()
        if taken + self.total() > worth:
            raise ValidationError(
                f"Prepayments of {taken} are already on {order}; paying {self.total()} more "
                f"would exceed the order total of {order.total_words(worth)}."
            )

    def _debit_prepayment(self, memo, quantities, amount=None, supplier_note=None):
        """
        Take back what is left of a prepayment, or `amount` of it. The mirror of
        sales' `_credit_deposit`, and for the same reason: part of it may
        already have been drawn down against a bill.
        """
        if quantities is not None:
            raise ValidationError(
                "A prepayment is debited by amount: whatever is left of it once the "
                "bills have drawn it down."
            )
        left = self.prepayment_unapplied()
        if left <= 0:
            drawn = ", ".join(a.bill.number for a in self.applications.all())
            if not drawn:
                raise ValidationError(f"{self.number} has already been debited back in full.")
            raise ValidationError(
                f"{self.number} has already been drawn down in full against {drawn}; "
                "debit those bills instead."
            )
        if amount is not None:
            if amount <= 0 or amount != round_money(amount):
                raise ValidationError("Take back an amount above nothing, to the paisa.")
            if amount > left:
                raise ValidationError(
                    f"Only {left} of {self.number} is left to take back; cannot take back {amount}.")
            left = amount
        line = self.lines.get()  # One, by _check_prepayment_shape().
        debit_note = Bill.objects.create(
            vendor=self.vendor,
            bill_date=timezone.localdate(),
            reference=self.reference,
            currency=self.currency,
            payment_terms=self.payment_terms,
            payable_account=self.payable_account,
            debits=self,
            **(supplier_note or {}),
        )
        BillLine.objects.create(
            bill=debit_note,
            debits_line=line,
            description=f"Prepayment {self.number} returned",
            quantity=Decimal("1"),
            unit_price=left,
            expense_account=line.expense_account,
            # The last of it comes back at the base left (O51), which posting records on every note
            # taken back from an advance, however it was made (give_back_what_is_held, O644).
        )
        debit_note.post(memo=memo)
        return debit_note


# Everything a bill's own figures read — total, tax, paid, debited,
# prepaid, voided payments, due dates — so a report walking a year of
# bills asks once per kind, not once per bill. The payment run took 68
# seconds and 44,872 queries without it.
BILL_FIGURES = (
    "lines__taxes",
    "lines__recorded_taxes__tax",
    "payment_allocations__payment__journal_entry__reversed_by",
    "debit_notes__lines__taxes",
    "debit_notes__lines__recorded_taxes__tax",
    "prepayment_applications",
    "tds_deductions",
    "scrip_payments__use",
    "payment_terms__lines",
)


class BillLine(PostedLineMixin, TaxedLineMixin, AuditModel):
    TAX_SIDE = "purchase"  # which of an item's default taxes it takes (O395)
    bill = models.ForeignKey(Bill, related_name="lines", on_delete=models.CASCADE)
    held_base = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True, editable=False,
        help_text="On the line that gives back the last of a deposit or prepayment: the base left on the "
                  "account that held it, which it books instead of its amount at the rate (O51).",
    )
    debits_line = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="debit_lines",
        help_text="On a debit note line, the bill line being given back.",
    )
    order_line = models.ForeignKey(
        PurchaseOrderLine, null=True, blank=True, on_delete=models.PROTECT,
        related_name="bill_lines",
        help_text="Set when this line bills a purchase order line, so the order "
                  "cannot be billed twice for the same goods.",
    )
    item = models.ForeignKey(Item, null=True, blank=True, on_delete=models.PROTECT, related_name="bill_lines")
    varies = models.ForeignKey(
        PurchaseOrderLine, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="The order line whose price this rate-difference line varies (O617): taxed as it is.")
    charge = models.ForeignKey(
        ChargeType, null=True, blank=True, on_delete=models.PROTECT, related_name="%(class)ss",
        help_text="Set instead of an item when this line is freight, handling or similar.",
    )
    description = models.CharField(max_length=255, blank=True)
    expense_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Where a line lands when it expenses. A stocked line that a "
                  "receipt accrued for clears GRNI instead and needs none.",
    )
    cost_centre = models.ForeignKey(
        "accounting.CostCentre", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="The centre this expense is for; carried onto the ledger line when the bill posts.",
    )
    posted_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        editable=False,
        help_text="Where this line actually landed when the bill posted, frozen so a "
                  "debit note gives it back to the same place.",
    )
    accrued_doc = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True, editable=False,
        help_text="What the receipts this line clears accrued, in the bill's "
                  "currency, frozen when it posted.",
    )
    accrued_base = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True, editable=False,
        help_text="The same in base currency, at the receipts' own rates — "
                  "exactly what this line took out of goods received not "
                  "invoiced. A debit note puts back the same, and the gap "
                  "between this and the bill's own rate is an exchange "
                  "difference.",
    )
    taxes = models.ManyToManyField(Tax, blank=True, related_name="bill_lines")

    def party_for_tax(self):
        return self.bill.vendor

    def __str__(self):
        return f"{self.label()} x{self.quantity}"

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=Q(quantity__gt=0), name="bill_line_quantity_positive"
            ),
        ]

    def landed_cost_allocated(self):
        return sum(
            (application.amount
             for application in self.landed_cost_applications.all()
             if not application.is_released()),
            Decimal("0"),
        )

    def landed_cost_unallocated(self):
        """What is left of the charge to land on other goods: see amount_in_its_account()."""
        return self.amount_in_its_account()

    def landed_by_its_bill(self):
        """
        Whether posting its bill landed this charge on the goods the bill
        brought in. Asked of what the posting recorded: once a bill has
        posted, which of its lines cleared receipts is read from their
        posted_account, so the bill spreads its charges now as it did then.
        """
        if not (self.bill.posted and not self.bill.is_debit_note() and self.is_charge()
                and self.charge.capitalise_into_inventory):
            return False
        return any(charge_line.pk == self.pk for charge_line, *_ in self.bill.landed_cost_allocations())

    def booked_amount(self):
        """What posting this line put in its account, in base: at the rate its bill was booked at."""
        return round_money(self.net_amount() * (self.bill.exchange_rate or Decimal("1")))

    def amount_given_back(self):
        """What posted debit notes have given back of this line, in base, each at its own booked rate."""
        return sum((line.booked_amount() for line in self.debit_lines.filter(bill__posted=True).select_related("bill")),
                   Decimal("0"))

    def amount_waiting_to_be_given_back(self, but=None):
        """
        What draft debit notes waiting on this line will give back of it, in base: at the rate its bill was
        booked at, which a debit note posts at (Bill.post). Capitalising leaves it in the line's account.
        `but`, a draft line left out: the one being saved.
        """
        rate = self.bill.exchange_rate or Decimal("1")
        drafts = self.debit_lines.filter(bill__posted=False)
        if but is not None and but.pk:
            drafts = drafts.exclude(pk=but.pk)
        return sum((round_money(line.net_amount() * rate) for line in drafts), Decimal("0"))

    def amount_in_its_account(self):
        """
        What of this line's cost still sits in the account it posted to, in
        base currency: all that landing it on goods, or capitalising it, may
        take out. Nothing if its own bill landed it on the goods; otherwise
        what the bill put there, less what debit notes have given back, what
        stands landed on other goods, and what stands capitalised.

        Each of those used to measure the line for itself: a refunded charge
        still landed on stock, a charge billed with its goods landed twice,
        and a euro charge landed its euro figure as if it were base.
        """
        from apps.assets.models import AssetStatus

        if self.landed_by_its_bill():
            return Decimal("0")
        capitalised = sum((asset.cost for asset in self.assets.exclude(status=AssetStatus.CANCELLED)), Decimal("0"))
        return self.booked_amount() - self.amount_given_back() - self.landed_cost_allocated() - capitalised

    @transaction.atomic
    def allocate_landed_cost(self, receipt_lines, on_date=None, basis="value"):
        """
        Spread this charge over goods received on *other* bills.

        Split by `basis` (LandedBasis, L23): the value of what was received,
        the default, since a container's freight follows the value it
        carried when nothing better is known; the quantity in the stocking
        unit; or the weight in kilogrammes, which is what freight on
        polymer follows. land_on_receipts is the one way it lands, shared
        with the bill of entry's duty and a rate-difference note.

        The charge already expensed when its own bill posted, since there
        was nothing on that bill to absorb it, so this moves it: Dr
        inventory / Cr the expense it landed in, or Dr cost of sales for
        goods no longer on the shelf to carry it.
        """
        # One allocation at a time per charge, each reading what the last left: two at once both
        # read the whole charge as unallocated and put it into stock twice.
        lock_rows(self)
        if not self.bill.posted:
            raise ValidationError("Only a posted bill can be allocated.")
        if not (self.is_charge() and self.charge.capitalise_into_inventory):
            raise ValidationError(
                f"'{self.label()}' is not a charge that capitalises into stock."
            )
        from apps.assets.models import AssetStatus

        # The same cost cannot sit on a machine and on the goods: both credit the expense the
        # bill put it in, and an 80.00 freight bill landed 80.00 on stock and 80.00 on an asset.
        if self.assets.exclude(status=AssetStatus.CANCELLED).exists():
            raise ValidationError(
                f"'{self.label()}' is capitalised as a fixed asset; un-capitalise it before "
                "landing its cost on stock."
            )
        if self.landed_by_its_bill():
            raise ValidationError(
                f"'{self.label()}' was landed on the goods on {self.bill.number} when it posted; "
                "it is in their cost already."
            )

        receipt_lines = goods_to_land_on(receipt_lines)
        # Never before the goods it lands on arrived, nor before its own bill brought the cost in, nor on a day to
        # come (O583): landed on 1 December on goods received on 5 January, by a bill of 1 February, the shelf
        # carried freight for a month before the goods or the charge existed. The release asks the same rule of
        # the allocation's day.
        arrived = max(to_date(line.receipt.receipt_date) for line in receipt_lines)
        on_date = correction_date(on_date, max(arrived, to_date(self.bill.bill_date)),
                                  f"'{self.label()}' is not landed on",
                                  "the last of its goods arrived or its bill is dated")
        # In base, and net of what debit notes gave back: what the freight account still holds.
        total = self.landed_cost_unallocated()
        if total <= 0:
            raise ValidationError("This charge has already been allocated in full, or given back.")
        return land_on_receipts(
            receipt_lines, total, basis, on_date, reference=self.bill.number,
            account=self.posted_account or self.expense_account, source={"charge_line": self})

    @transaction.atomic
    def capitalise_as_asset(self, category, name="", in_service_date=None,
                            life_months=None, salvage_value=None, on_date=None):
        """
        Turn this purchase into a fixed asset.

        A residual not typed (None) is each unit's category's (FixedAsset fills it: under Schedule II 5% of that
        unit's cost). Taken as 0 here, a machine of 1,20,000 capitalised into a Schedule II category stood on no
        residual and depreciated 6,000.00 more than the schedule allows (O902). One typed, 0 included, is kept.

        A machine is neither stock nor an expense: valuing it as stock
        would relieve it on a sale that never comes, and expensing it puts
        a decade of value into one month's profit. Capitalising moves the
        cost off wherever the bill put it and onto the asset account.

        One asset per unit, because assets are tracked, disposed of and
        depreciated individually — a line for three machines is three
        assets, not one worth three times as much.

        The first capitalisation stands on the bill's date, where the bill
        put the cost. One made again after an undo is dated when it is
        done, `on_date` or today, and never before the undo: dated on the
        bill's, a lathe undone on 31 March and capitalised again into
        vehicles stood on both plant and vehicles from January to March,
        with purchases at -12,000.
        """
        from apps.assets.models import AssetStatus, FixedAsset

        # One at a time per line, reading what the last did: two at once both found no asset.
        lock_rows(self)
        if not self.bill.posted:
            raise ValidationError("Only a posted bill can be capitalised.")
        # One un-capitalised stands for nothing: its entry was reversed and the cost is back in the
        # line's account. Counted, it refused the undo's own way forward, capitalising again.
        # Those standing count against the units: a draft counted when they were made and since deleted or
        # cut gave its share back to the line's account, and that unit can be capitalised now (O353).
        # The units: a part split off one of them stands on that unit's capitalisation and bill line
        # (FixedAsset.stands_on_its_machine) and is a piece of it, not a unit of its own. Counted, a machine with a
        # part split off counted twice, and the other unit of a two-unit line, once undone, could not be
        # capitalised again: "already capitalised" with one unit free (O903).
        standing = self.assets.exclude(status=AssetStatus.CANCELLED).exclude(
            parent__isnull=False, capitalisation_entry=models.F("parent__capitalisation_entry")).count()
        if standing and self.quantity - given_back_or_waiting(self, "debits_line") - standing <= 0:
            raise ValidationError("This line has already been capitalised.")
        undone_on = JournalEntry.objects.filter(
            reverses__in=self.assets.filter(status=AssetStatus.CANCELLED).values("capitalisation_entry"),
        ).aggregate(day=models.Max("date"))["day"]
        if undone_on is None:
            if on_date is not None and to_date(on_date) != to_date(self.bill.bill_date):
                raise ValidationError(
                    f"'{self.label()}' is capitalised on {self.bill.bill_date}, the day its bill put the "
                    "cost where this takes it from; only capitalising it again after an undo takes a day.")
            posted_on = self.bill.bill_date
        else:
            posted_on = correction_date(on_date, undone_on, f"'{self.label()}' is not capitalised again on",
                                        "its capitalisation was undone")
        if any(not application.is_released() for application in self.landed_cost_applications.all()):
            raise ValidationError(
                f"'{self.label()}' has been landed on stock; release that before capitalising "
                "it, or its cost is counted twice."
            )
        if self.landed_by_its_bill():
            raise ValidationError(
                f"'{self.label()}' was landed on the goods on {self.bill.number} when it posted; "
                "its cost is in their stock value, not on a machine."
            )
        # What debit notes gave back is not capitalised: a refunded line made an asset of nothing. Nor
        # what a draft waiting will give back (O353, given_back_or_waiting): counted once posted, a draft
        # of one of three machines saw all three capitalised, and could then never post.
        units = self.quantity - given_back_or_waiting(self, "debits_line") - standing
        if units <= 0:
            raise ValidationError("This line has been given back in full, or a draft debit note waiting gives "
                                  "back the rest; there is nothing to capitalise.")
        if units != units.to_integral_value():
            raise ValidationError(
                "Capitalise whole units; a fraction of an asset cannot be disposed of."
            )

        # In base currency, at the rate the bill posted at — which is
        # what the bill put in the account this takes it out of. At the
        # bill's own figures a foreign machine went onto the asset
        # account at its euro price and left the difference behind.
        # A draft waiting leaves its share where the bill put it, for it to take back as it posts.
        # What is still in the line's account (less what stands capitalised), less the drafts' share.
        total = self.amount_in_its_account() - self.amount_waiting_to_be_given_back()
        unit_cost = round_money(total / units)
        memo = f"Capitalised from {self.bill.number}"
        source = self.posted_account or self.expense_account
        # Goods received into stock: the bill cleared the accrual, and the
        # machine is on a shelf. It comes off the shelf at what the shelf
        # gives up, and the difference from what the bill paid is a price
        # variance (O101). Credited to GRNI, the capitalisation left GRNI at
        # -12,000 and the machine in stock and on plant at once.
        from_stock = self.clears_grni() and self.order_line_id and self.order_line.item.track_inventory
        shelves = self._shelves_holding(units) if from_stock else []

        created = []
        remaining = total
        count = int(units)
        for index in range(count):
            cost = remaining if index == count - 1 else unit_cost
            remaining -= cost
            asset = FixedAsset.objects.create(
                name=name or self.label(),
                category=category,
                vendor=self.bill.vendor,
                bill_line=self,
                acquisition_date=self.bill.bill_date,
                in_service_date=to_date(in_service_date),
                cost=cost,
                salvage_value=None if salvage_value is None else Decimal(salvage_value),
                life_months=life_months or category.default_life_months,
                # Kept on the asset: its disposal takes the cost off where this put it.
                asset_account=category.asset_account,
            )
            entry = JournalEntry.objects.create(
                date=posted_on, reference=self.bill.number, memo=memo
            )
            JournalLine.objects.create(
                entry=entry, account=asset.asset_account,
                debit=cost, description=memo[:255],
            )
            if from_stock:
                self._take_off_the_shelf(asset, shelves[index], cost, entry, memo)
            else:
                JournalLine.objects.create(
                    entry=entry, account=source, credit=cost, description=memo[:255],
                )
            entry.post()
            asset.capitalisation_entry = entry
            asset.save(update_fields=["capitalisation_entry", "updated_at"])
            created.append(asset)
        return created

    def _shelves_holding(self, units):
        """One (receipt line, warehouse) per unit capitalised: where each of the machines is."""
        found = []
        for receipt_line in self.order_line.receipt_lines.filter(
                receipt__posted=True, receipt__reverses__isnull=True).order_by("id"):
            for place, held in receipt_line.positions():
                while held >= 1 and len(found) < units:
                    found.append((receipt_line, place))
                    held -= 1
        if len(found) < units:
            raise ValidationError(
                f"'{self.label()}' went into stock when it was received, and {units} of it is no longer "
                "on the shelves it was received to. Capitalise what is still there.")
        return found

    def _take_off_the_shelf(self, asset, shelf, cost, entry, memo):
        from apps.inventory.costing import cost_of_removing

        receipt_line, place = shelf
        item, uom = self.order_line.item, self.order_line.uom
        quantity = item.to_stock_quantity(Decimal("1"), uom)
        lock_positions([(item, place)])
        from apps.inventory.tracking import refuse_drawing_what_is_promised

        refuse_drawing_what_is_promised(receipt_line.lot, place, quantity, action="be capitalised")  # O276
        value = round_money(cost_of_removing(item, place, quantity, lot=receipt_line.lot))
        movement = StockMovement.objects.create(
            item=item, warehouse=place, movement_type=MovementType.ISSUE, uom=item.uom,
            lot=receipt_line.lot, bin=receipt_line.bin_at(place), quantity=-quantity,
            unit_cost=value / quantity, value=-value, reference=self.bill.number,
            occurred_at=timezone.now(), booked_on=entry.date, notes=f"Capitalised as {asset}",
        )
        CapitalisedFromStock.objects.create(asset=asset, movement=movement, value=value)
        JournalLine.objects.create(entry=entry, account=inventory_account_for(item), credit=value,
                                   description=memo[:255])
        if cost != value:
            variance = Company.get().purchase_price_variance_account
            if variance is None:
                raise ValidationError(
                    f"{asset} costs {cost} and the shelf gives it up at {value}; the company has no "
                    "purchase price variance account to take the difference.")
            JournalLine.objects.create(
                entry=entry, account=variance, description=memo[:255],
                debit=value - cost if value > cost else Decimal("0"),
                credit=cost - value if cost > value else Decimal("0"),
            )

    def quantity_debited(self):
        """How much of this line posted debit notes have already given back."""
        return self.debit_lines.filter(bill__posted=True).aggregate(
            total=models.Sum("quantity")
        )["total"] or Decimal("0")

    def quantity_debitable(self):
        """What is left to debit: less what posted notes gave back and what drafts waiting will (O336, O335)."""
        return self.quantity - given_back_or_waiting(self, "debits_line")

    def document(self):
        return self.bill

    def corrected_line(self):
        return self.debits_line

    def corrections(self):
        return self.debit_lines.filter(bill__posted=True)

    def unbilled_receipt_quantity(self):
        """
        How much of this item has been received but not yet billed — the
        accrual this line could be clearing.

        Tied as precisely as the bill allows: to the order line when it
        names one, else to the bill's order, else to the item across every
        order. The loose ends matter because a bill entered by hand
        against goods that genuinely arrived still has to clear their
        accrual; only a bill with no receipt behind it anywhere should
        expense.
        """
        # A line paying for a run's outside step accrued when the work
        # came back, though its item is a service — that is the whole
        # difference between it and an ordinary service line, which
        # accrues nothing and expenses on the bill.
        outside = bool(
            self.order_line_id and self.order_line.work_order_operation_id
        )
        if not outside and not (self.item_id and self.item.track_inventory):
            return Decimal("0")

        if self.order_line_id:
            candidates = [self.order_line]
        else:
            # This vendor's goods only: another vendor's accrual is theirs to bill. And a bill
            # posts a line like this only when nothing of the vendor's is waiting
            # (Bill._refuse_paying_for_goods_on_order), so posting finds nothing here to clear.
            lines = PurchaseOrderLine.objects.filter(item_id=self.item_id, order__vendor_id=self.bill.vendor_id)
            if self.bill.purchase_order_id:
                lines = lines.filter(order_id=self.bill.purchase_order_id)
            candidates = list(lines)

        return sum(
            (max(line.quantity_received() - line.quantity_billed(), Decimal("0"))
             for line in candidates),
            Decimal("0"),
        )

    def accrual(self, consumed, rate):
        """
        (doc, base): what the receipts this line clears accrued, for its
        quantity.

        Oldest receipt first, after whatever earlier bills and earlier
        lines of this bill have already cleared — `consumed` carries the
        latter, keyed by order line, because this bill is not yet posted
        and so does not count itself as billed. Taken in that order,
        every receipt is cleared exactly once over the life of the line,
        so the accrual ends at nothing whatever the rates did.

        A debit note does not walk the receipts: it puts back what the
        line it debits took, or — raised by a return — what the returned
        receipt line booked, which the return has already frozen onto it.

        A bill line that names no order line is cleared at its own price
        and at this bill's rate, as it always was. Without the link there
        is no agreed price and no particular receipt to clear, and an
        earlier version that walked every order for the item cleared a
        receipt an earlier unlinked bill had already paid for — nothing
        counts an unlinked bill against any order line. Exact clearing in
        a foreign currency needs the link.
        """
        if self.accrued_base is not None and self.accrued_doc is not None:
            return self.accrued_doc, self.accrued_base
        # What this line's own discount leaves, for the two cases below
        # that clear at the line's own figures rather than a receipt's.
        keep = Decimal("1") - self.discount_percent / Decimal("100")
        if self.debits_line_id:
            original = self.debits_line
            if original.accrued_base is not None and original.quantity:
                share = self.quantity / original.quantity
                return original.accrued_doc * share, original.accrued_base * share
            doc = self.quantity * self.accrued_unit_cost() * keep
            return doc, doc * rate
        # A line naming no order line never clears an accrual, so nothing asks this of one: the bill
        # refuses it while the vendor's goods wait unbilled (_refuse_paying_for_goods_on_order), and
        # then clears_grni() is false and posting expenses it (O127). Its old pricing branch here was
        # never reached; asked anyway, it is refused rather than priced.
        if not self.order_line_id:
            raise ValidationError(f"'{self.label()}' names no order line, so it clears no receipt's accrual.")
        candidates = [self.order_line]
        remaining = self.quantity
        doc = base = Decimal("0")
        for order_line in candidates:
            skip = order_line.quantity_billed() + consumed.get(
                order_line.pk, Decimal("0")
            )
            for quantity, price, cost in order_line.accrual_layers():
                if remaining <= 0:
                    break
                if skip >= quantity:
                    skip -= quantity
                    continue
                available = quantity - skip
                start, skip = skip, Decimal("0")
                taken = min(available, remaining)
                doc += taken * price
                # Total first (O93): what the receipt booked for the units
                # up to the end of this take, less what it booked up to its
                # start. Rounded per bill, three bills of one at 9.8475
                # cleared 29.55 of the 29.54 the receipt accrued.
                base += round_money(cost * (start + taken)) - round_money(cost * start)
                remaining -= taken
                consumed[order_line.pk] = (
                    consumed.get(order_line.pk, Decimal("0")) + taken
                )
        if remaining > 0:
            # More billed than there is accrual left to clear — the rest
            # was received before anything was frozen, or billed ahead
            # of its receipt. At the order's price and the bill's own
            # figures, total first by the units' place among the line's
            # (R6): three bills of one ahead at 9.8475 cleared 9.85 each,
            # 29.55, and the receipt credited 29.54. The receipt that brings
            # them clears the same figures (GoodsReceipt._clear_what_was_billed_ahead).
            order_line = self.order_line
            unit = order_line.unit_price * (
                Decimal("1") - order_line.discount_percent / Decimal("100")
            )
            received = sum((quantity for quantity, _price, _cost in order_line.accrual_layers()), Decimal("0"))
            start = max(order_line.quantity_billed() + consumed.get(order_line.pk, Decimal("0")) - (
                self.quantity - remaining), received)
            doc += remaining * unit
            base += round_money(unit * rate * (start + remaining)) - round_money(unit * rate * start)
            consumed[order_line.pk] = consumed.get(order_line.pk, Decimal("0")) + remaining
        return doc, base

    def clears_grni(self):
        """
        True when this line clears an accrual a goods receipt actually made.

        A bill for stocked goods that never came through a receipt has
        nothing to clear, and debiting GRNI anyway leaves a balance that
        nothing will ever offset — stock is created by receiving it, never
        by being billed for it.

        A debit note follows whatever its original line did. Recomputing
        would give the wrong answer: the original bill still counts as
        billed at the moment the note posts, so the accrual looks used up
        and the note would hand the money back to a different account than
        it took it from.
        """
        if self.debits_line_id:
            grni = Company.get().grni_account
            return bool(grni and self.debits_line.posted_account_id == grni.pk)
        # Once the line has posted, where it went is a fact, not something
        # to recompute: by then its own bill counts as billed, so the
        # accrual it cleared looks used up and every later reader — landed
        # cost, a debit note, a report — would get the opposite answer.
        if self.posted_account_id:
            grni = Company.get().grni_account
            return bool(grni and self.posted_account_id == grni.pk)
        if self.unbilled_receipt_quantity() > 0:
            return True
        # Billed ahead of its goods (O89): the receipt that follows credits
        # the accrual, so the bill debits it, and it clears once they come.
        # Expensed, ten billed at 5 and then received left GRNI at -50 and
        # purchases at 50 for good. Only on an order line for stocked goods:
        # nothing else will ever be received against it.
        item = self.order_line.item if self.order_line_id else None
        return bool(item is not None and item.track_inventory and not self.is_charge())

    def accrued_unit_cost(self):
        """
        The price the receipt accrued at — the order price, not the bill's.

        Only knowable when the line names an order line. Without that link
        there is no agreed price to compare against, so the accrual is
        cleared at the billed amount and no variance is computed; tying
        bills to orders is what makes the variance visible.
        """
        if self.debits_line_id:
            return self.debits_line.accrued_unit_cost()
        return self.order_line.unit_price if self.order_line_id else self.unit_price

    def posting_account(self):
        """
        Stocked goods were already capitalised into Inventory when they were
        received, so the bill clears that accrual rather than expensing the
        cost a second time. Services and non-stocked lines expense directly.
        """
        if self.debits_line_id and self.debits_line.posted_account_id:
            return self.debits_line.posted_account
        if self.clears_grni():
            grni = Company.get().grni_account
            if grni is not None:
                return grni
        if self.expense_account_id:
            return self.expense_account
        # Only a line that actually expenses needs an expense account, and
        # this is the first point that is known: until clears_grni() has
        # been asked, a stocked line looks like it needs one and does not.
        # Demanding it when the bill is built makes a company that buys
        # nothing but stock configure an account it never posts to.
        account = Company.get().default_purchase_expense_account
        if account is None:
            # Said with who mends it and where (gst8): the line editor offers no account, so the company's
            # default is the one place a person can give it one.
            raise ValidationError(
                f"{self.label()} is an expense, not stock received, and names no account to book it to; the "
                "company has no default for purchases either. Whoever keeps the company's settings sets its "
                "Default purchase expense account in Settings > Company, and the bill then posts."
            )
        return account

    def locked_before_it(self):
        """The bills it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        return documents_it_answers_to(self, "bill")

    @transaction.atomic
    def save(self, *args, **kwargs):
        # Shared rule B: the bill it leaves and the one it joins, both held. A line added as the
        # bill posted showed 100.00 on a bill whose payable held 50.00.
        answer_to_its_document(self, "bill", "Cannot modify a line on a posted bill. Issue a debit note instead.")
        refuse_naming_another_order_line(self, self.bill, "vendor", "purchase_order")
        # Freight typed on a bill booked to the default purchase expense, not its charge's (O496); before the
        # note's checks, so a typed note line's charge account is asked against its original's.
        self.take_its_charges_account()
        refuse_correcting_another_line(self, self.bill, "debits_line", "debits", fill=True)
        if self.debits_line_id:
            self.refuse_giving_back_what_moved()
            if not self.debits_line.bill.is_prepayment:
                # Goods given back, drafts waiting counted (O336); a prepayment is held by value.
                refuse_holding_past_what_is_left(self, "debits_line")
            # A note gives back off the centre that bore the cost (O56): with
            # none of its own, a loom shed's 1,000 less 300 read LOOM 1,000
            # and unallocated -300. Every way a note line is made comes here.
            if self.cost_centre_id is None and self.debits_line.cost_centre_id is not None:
                self.cost_centre_id = self.debits_line.cost_centre_id
        note = self.bill
        if note.debits_id and not note.corrects_old_supply and not note.debits.is_prepayment:
            # A line typed in naming none of the bill's: the note as a whole, within the bill (O298).
            refuse_a_line_past_the_document(self, note, "debits", "debits_line", "bill")
        super().save(*args, **kwargs)

    def refuse_giving_back_what_moved(self):
        """
        A debit note line takes its cost back out of the account its
        original put it in, so that cost must still be there.
        """
        original = self.debits_line
        # A draft counted when the line was capitalised (O353) left its share in the account: it takes that.
        takes = round_money(self.net_amount() * (original.bill.exchange_rate or Decimal("1")))
        # Less what the other drafts waiting hold there: edited up, one took another's share (O353).
        held = original.amount_in_its_account() - original.amount_waiting_to_be_given_back(but=self)
        if original.assets.exclude(status="cancelled").exists() and held < takes:
            # The line's cost has moved onto the asset account, so a
            # debit note crediting the line's own account would take it
            # out of an account that no longer holds it — below nothing —
            # while the asset stayed on the books at full cost.
            # Not even once disposed of: the disposal took the cost off the asset account into the
            # loss, and the line's own account is as empty as it was.
            raise ValidationError(
                f"{original.label()} was capitalised as fixed assets, so its cost is no longer "
                "in the account a debit note gives it back from. Un-capitalise them while they "
                "are drafts, and the bill can then be debited; one that has been in service "
                "keeps its cost, disposed of or not, and the bill cannot be debited for it."
            )
        if any(not application.is_released() for application in original.landed_cost_applications.all()):
            # The same, landed on other goods: the freight account it would credit is empty.
            raise ValidationError(
                f"{original.label()} has been landed on stock. Release that first, then the bill "
                "can be debited."
            )

    @transaction.atomic
    def delete(self, *args, **kwargs):
        answer_to_its_document(self, "bill", "Cannot delete a line on a posted bill. Issue a debit note instead.")
        super().delete(*args, **kwargs)


class BillLineTax(RecordedLineTax):
    line = models.ForeignKey(BillLine, on_delete=models.CASCADE, related_name="recorded_taxes")
    owed_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="Reverse charge: the account the company's tax was owed into when the line posted, kept with it. A "
                  "GST cash payment clears this account, never the tax's account as it stands now (mistake 4).")
    waiting_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="Reverse charge: where the credit waited from the posting, kept with it, until the tax is paid "
                  "in cash and its document stands.")
    credit_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="Reverse charge: where the credit is claimed then, kept with it: the tax's paid account as it "
                  "posted.")

    # Kept from the tax as the line posts; read through the tax only by the posting itself
    # (audit_invariants, kept_settings_read_live).
    KEPT_FROM = {"tax": ("reverse_charge_account", "reverse_charge_waiting_account")}
    KEPT_BY = ("reverse_charge_accounts_at_posting",)

    def save(self, *args, **kwargs):
        if self._state.adding and self.reverse_charge and self.owed_account_id is None:
            self.owed_account, self.waiting_account, self.credit_account = \
                reverse_charge_accounts_at_posting(self.line, self.tax)
        super().save(*args, **kwargs)


def reverse_charge_accounts_at_posting(line, tax):
    """
    (owed, waiting, credit): where a line's reverse-charge tax is owed, where its credit waits, and where it is
    claimed. On a debit note, the accounts its bill's line kept; on a bill, the tax's as the bill posts, which the
    line then keeps (BillLineTax). The entry and the kept row both ask here, so they cannot disagree.
    """
    original = getattr(line, "debits_line", None)
    if original is not None:
        kept = original.recorded_taxes.filter(tax_id=tax.pk).values_list(
            "owed_account", "waiting_account", "credit_account").first()
        if kept is not None and all(kept):
            found = Account.objects.in_bulk(kept)
            return tuple(found[pk] for pk in kept)
    return tax.reverse_charge_account, tax.reverse_charge_waiting_account, tax.account_for(is_sale=False)


class PrepaymentApplication(AsksTheRestatement, AuditModel):
    RESTATES = ("bill",)
    """
    One drawdown of a prepayment bill against a real bill.

    Modelled like BillPayment rather than as a negative line: the bill
    total should say what was bought, not what is left to pay after
    netting, or every cost report has to unpick the difference.
    """

    bill = models.ForeignKey(
        Bill, on_delete=models.PROTECT, related_name="prepayment_applications"
    )
    prepayment = models.ForeignKey(Bill, on_delete=models.PROTECT, related_name="applications")
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    date = models.DateField()
    journal_entry = models.ForeignKey(
        JournalEntry, on_delete=models.PROTECT, related_name="+", editable=False
    )
    fx_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
        help_text="Realised exchange difference posted when the prepayment, made at one "
                  "rate, was drawn down against a bill at another.",
    )

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [
            models.CheckConstraint(check=Q(amount__gt=0), name="prepayment_application_positive"),
            models.UniqueConstraint(
                fields=["bill", "prepayment"], name="one_application_per_bill_and_prepayment"
            ),
        ]

    def __str__(self):
        return f"{self.prepayment} -> {self.bill} ({self.amount})"


class BillDiscount(AsksTheRestatement, SettlementDiscountTaken, AuditModel):
    """A discount for paying early taken on a bill (accounting.mixins.SettlementDiscountTaken, O250)."""
    RESTATES = ("bill",)

    bill = models.ForeignKey(Bill, on_delete=models.PROTECT, related_name="discounts", editable=False)

    class Meta(SettlementDiscountTaken.Meta):
        constraints = [
            *SettlementDiscountTaken.Meta.constraints,
            models.UniqueConstraint(fields=["bill", "payment"],
                                        condition=Q(payment__isnull=False, withdrawal_entry__isnull=True),
                                        name="purchasing_billdiscount_one_standing_a_payment"),
        ]

    def __str__(self):
        return f"Settlement discount {self.amount} on {self.bill}"


class BillPayment(RealisedOnItsOwnDay, AuditModel):
    """
    Applies part (or all) of a Payment to a Bill — the mirror of Sales'
    InvoicePayment.

    The ledger entry was already made when the payment posted; this
    records *which* bills that money settles, which is what makes an AP
    aging report and a payment run possible. Accounting owns Payment and
    may not import Purchasing, so the allocation lives on this side
    pointing back.
    """
    document_field = "bill"  # what it settles (RealisedOnItsOwnDay.locked_before_it)
    discount_taker = "take_settlement_discount"  # RealisedOnItsOwnDay.restate_discount (O599)

    bill = models.ForeignKey(Bill, on_delete=models.CASCADE, related_name="payment_allocations")
    payment = models.ForeignKey(Payment, on_delete=models.CASCADE, related_name="bill_allocations")
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    date = models.DateField(
        blank=True,
        help_text="The day the payment was applied: the exchange difference is realised that day. "
                  "Left out, today; never before the payment or the document, nor a day to come.",
    )
    fx_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
        help_text="Realised exchange difference posted when this allocation was made.",
    )
    fx_released_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="Its payment returned: the exchange difference it realised, reversed on that day.",
    )
    document_base = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True, editable=False,
        help_text="The base this allocation cleared off its document, as it was applied (O209).",
    )
    payment_base = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True, editable=False,
        help_text="The base this allocation took of its payment, as it was applied (O209).",
    )

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["bill", "payment"], name="one_allocation_per_bill_and_payment"
            ),
            models.CheckConstraint(
                check=Q(amount__gt=0), name="bill_allocation_amount_positive"
            ),
        ]

    def __str__(self):
        return f"{self.payment} -> {self.bill} ({self.amount})"

    def clean(self):
        if not self.payment_id or not self.bill_id:
            return
        if not self.payment.posted:
            raise ValidationError("Only a posted payment can be allocated.")
        if self.payment.is_voided():
            raise ValidationError("This payment has been voided and cannot be allocated.")
        if not self.bill.posted:
            raise ValidationError("Only a posted bill can be settled.")
        # A debit note is money owed back *to* the company, so it is
        # settled by the vendor paying up — a receipt, never another
        # disbursement.
        if self.bill.is_debit_note():
            if self.payment.direction != PaymentDirection.RECEIPT:
                raise ValidationError(
                    "A debit note is refunded by the vendor with a receipt, not a payment."
                )
        elif self.payment.direction != PaymentDirection.DISBURSEMENT:
            raise ValidationError("Only a disbursement can settle a vendor bill.")
        if self.payment.party_id != self.bill.vendor_id:
            raise ValidationError("The payment and the bill belong to different parties.")
        # Settling across currencies would need FX gain/loss postings that
        # don't exist yet; treating 100 USD as 100 EUR silently writes off
        # the difference, so refuse rather than guess.
        if self.payment.currency_id != self.bill.currency_id:
            raise ValidationError(
                f"The payment is in {self.payment.currency or 'no currency'} but the bill "
                f"is in {self.bill.currency or 'no currency'}; cross-currency settlement "
                "is not supported."
            )

        refuse_other_control_account(self.payment, self.bill.payable_account, self.bill)
        # Applied anywhere, not only to bills: see allocated_on().
        available = self.payment.amount - allocated_on(self.payment, excluding=self)
        if self.amount > available:
            raise ValidationError(
                f"Only {available} of this payment is unallocated; cannot apply {self.amount}."
            )

        # amount_due() already means "refund still owed" on a debit note,
        # so one ceiling serves both directions.
        outstanding = self.outstanding_for_it()
        if self.amount > outstanding:
            raise ValidationError(
                f"The bill only has {outstanding} outstanding; cannot apply {self.amount}."
            )

    def settles(self):
        document = self.bill
        # A debit note sits on the other side of the payable, settled by money
        # the vendor returns: its exchange difference reads the other way (O70).
        return (document, document.bill_date, document.vendor, document.payable_account,
                document.is_debit_note())


@transaction.atomic
def draw_consignment(item, from_warehouse, to_warehouse, quantity, payable_account,
                     unit_price=None, on_date=None):
    """
    Take consigned stock into ownership and raise the bill for it.

    Drawing is the moment of purchase. Until then the goods are the
    vendor's, sitting on the company's floor; afterwards they are stock
    the company owns and owes for. Both facts have to land together, or
    the stock appears without a liability or the liability without the
    stock.
    """
    on_date = to_date(on_date) or timezone.localdate()
    vendor = from_warehouse.consignment_vendor
    if vendor is None:
        raise ValidationError(f"{from_warehouse} does not hold consignment stock.")
    if to_warehouse.holds_others_goods():
        raise ValidationError(
            f"{to_warehouse} holds {to_warehouse.owner()}'s stock; drawing into it owns nothing."
        )

    quantity = Decimal(quantity)
    lock_positions(((item, from_warehouse), (item, to_warehouse)))
    on_hand = Decimal(item.on_hand_at(from_warehouse))
    if quantity <= 0:
        raise ValidationError("Draw a positive quantity.")
    if quantity > on_hand:
        raise ValidationError(
            f"Only {on_hand} of {item} is on consignment at {from_warehouse}."
        )

    price = unit_price
    if price is None:
        price = resolve_purchase_price(item, vendor, quantity=quantity, on_date=on_date)
    if price is None:
        raise ValidationError(
            f"No agreed price for {item} from {vendor}; consignment cannot be drawn at "
            "a price nobody has stated."
        )
    price = Decimal(price)

    order = PurchaseOrder.objects.create(
        vendor=vendor, order_date=on_date,
        reference=f"Consignment draw from {from_warehouse.code}",
        drawn_from=from_warehouse,
    )
    order_line = PurchaseOrderLine.objects.create(
        order=order, item=item, uom=item.uom, quantity=quantity, unit_price=price,
    )
    order.confirm()

    receipt = GoodsReceipt.objects.create(purchase_order=order, receipt_date=on_date)
    GoodsReceiptLine.objects.create(
        receipt=receipt, order_line=order_line, warehouse=to_warehouse,
        quantity_received=quantity,
    )
    receipt.post()

    # The goods were already standing here, so the consignment warehouse
    # gives them up rather than the vendor shipping them again.
    StockMovement.objects.create(
        item=item, warehouse=from_warehouse, movement_type=MovementType.ISSUE,
        uom=order_line.uom, quantity=-quantity, unit_cost=Decimal("0"),
        # Off the books while it stood here, so nothing is booked for it.
        value=Decimal("0"),
        reference=order.number,
        occurred_at=timezone.now(),
        booked_on=on_date,
        notes=f"Drawn into ownership on {order.number}",
    )

    bill = order.create_bill(payable_account, bill_date=on_date)
    bill.post()
    return order, bill


@transaction.atomic
def put_back_on_consignment(order, quantity=None, on_date=None):
    """
    The reverse of draw_consignment (O828): goods drawn in error go back on consignment in the vendor's bay they still
    stand in, and the bill for them is debited. Drawing 500 kg in error from a vendor's bay left only a receipt return
    and a debit note, which sent the goods to the vendor instead of putting them back where they sat.

    Each step is the draw's own reverse, so each asks what it asks: the receipt is returned (the goods leave our
    warehouse at what removing them costs, cost_of_removing, the difference to price variance, and the bill is
    debited for them by the return's own debit note), and the bay takes them back off the books, as the draw took
    them off at nothing. `quantity` is the stocking unit, all of what is still held unless given; dated
    `on_date` (correction_date: not before the draw, nor a day still to come).

    A part may go back, and the rest later. What is drawn again afterwards is a new draw.
    """
    bay = order.drawn_from
    if bay is None:
        raise ValidationError(f"{order.number or order} did not draw goods from a vendor's consignment bay.")
    if bay.consignment_vendor_id != order.vendor_id:
        raise ValidationError(f"{bay} no longer holds {order.vendor}'s consignment stock: the goods cannot go back "
                              "on consignment there.")
    receipt = order.goods_receipts.filter(posted=True, reverses__isnull=True).order_by("pk").first()
    if receipt is None:
        raise ValidationError(f"{order.number} received nothing to put back.")
    line = receipt.lines.select_related("order_line__item").get()
    held = line.quantity_returnable()
    quantity = held if quantity in (None, "") else Decimal(quantity)
    if quantity <= 0:
        raise ValidationError("Put back a positive quantity.")
    if quantity > held:
        raise ValidationError(f"Only {format(held.normalize(), 'f')} of {line.order_line.item} drawn on {order.number} "
                              f"is still held; {format(quantity.normalize(), 'f')} cannot go back.")
    item = line.order_line.item
    # The bay's position held with the return's own shelves, in the one order the draw took them in: taken after
    # them, the bay's row could come before one already held (apps.core.lock_order).
    returned = receipt.create_return(quantities={line: quantity}, on_date=on_date, also_holding=((item, bay),))
    # Back on the vendor's shelf, off the books as it stood before the draw: nothing is booked for it.
    StockMovement.objects.create(
        item=item, warehouse=bay, movement_type=MovementType.RECEIPT,
        uom=item.uom, quantity=quantity, unit_cost=Decimal("0"), value=Decimal("0"),
        reference=returned.number, occurred_at=timezone.now(), booked_on=returned.receipt_date,
        notes=f"Put back on consignment from {order.number}",
    )
    return returned


def consignment_on_hand(warehouse=None, vendor=None):
    """What the company is holding that it does not own."""
    warehouses = Warehouse.objects.exclude(consignment_vendor__isnull=True)
    if warehouse is not None:
        warehouses = warehouses.filter(pk=warehouse.pk)
    if vendor is not None:
        warehouses = warehouses.filter(consignment_vendor=vendor)

    rows = []
    for store in warehouses.select_related("consignment_vendor"):
        for item in Item.objects.filter(movements__warehouse=store).distinct():
            quantity = Decimal(item.on_hand_at(store))
            if quantity <= 0:
                continue
            rows.append({
                "warehouse": store,
                "vendor": store.consignment_vendor,
                "item": item,
                "quantity": quantity,
            })
    return sorted(rows, key=lambda row: -row["quantity"])


def reorder_suggestions(warehouse=None, on_date=None, rules=None):
    """
    Everything that has fallen to its reorder point, net of what is on order and already asked for, with what to
    buy and from whom. `rules`, where given, are the rules to read (held by the caller); else every active one.
    """
    on_date = to_date(on_date) or timezone.localdate()
    if rules is None:
        rules = ReorderRule.objects.filter(is_active=True).select_related("item", "warehouse", "requested_by")
        if warehouse is not None:
            rules = rules.filter(warehouse=warehouse)

    rows = []
    for rule in rules:
        projected = rule.projected()
        quantity = rule.suggested_quantity()
        if quantity <= 0:
            continue
        vendor = rule.suggested_vendor(on_date)
        rows.append({
            "rule": rule,
            "item": rule.item,
            "warehouse": rule.warehouse,
            "on_hand": rule.on_hand(),
            "on_order": rule.on_order(),
            "requisitioned": rule.requisitioned(),
            "committed": rule.committed(),
            "projected": projected,
            "shortfall": rule.shortfall(),
            "quantity": quantity,
            "vendor": vendor,
            "unit_price": (
                resolve_purchase_price(rule.item, vendor, quantity=quantity, on_date=on_date)
                if vendor else None
            ),
            "lead_time_days": (
                resolve_lead_time(rule.item, vendor, quantity=quantity, on_date=on_date)
                if vendor else None
            ),
        })
    return sorted(rows, key=lambda row: row["projected"])


NOTHING_TO_REORDER = "Nothing has fallen to its reorder point, net of what is on order or asked for."


def _held_reorder_rows(warehouse, on_date):
    """
    The suggestions, read after the rules are held. Two raises at once (the night's and a hand's, or the scheduler
    started twice) each read the need before the other's requisition was made and both asked for it (audit shape 9):
    held, the second waits for the first to commit and then reads its requisition as asked for.
    """
    rules = ReorderRule.objects.filter(is_active=True)
    if warehouse is not None:
        rules = rules.filter(warehouse=warehouse)
    rules = list(rules.order_by("pk"))
    if rules:
        lock_rows(*rules)
    held = list(ReorderRule.objects.filter(pk__in=[rule.pk for rule in rules]).select_related(
        "item", "warehouse", "requested_by").order_by("pk"))
    return reorder_suggestions(on_date=on_date, rules=held)


def _requisition_for(requested_by, rows, on_date, justification):
    from apps.core.api import plain

    requisition = PurchaseRequisition.objects.create(
        requested_by=requested_by, request_date=on_date, justification=justification,
    )
    for row in rows:
        PurchaseRequisitionLine.objects.create(
            requisition=requisition, item=row["item"], uom=row["item"].uom,
            quantity=row["quantity"], estimated_price=row["unit_price"],
            suggested_vendor=row["vendor"], warehouse=row["rule"].warehouse, reorder_rule=row["rule"],
            notes=(f"Projected {plain(row['projected'])} against a minimum of {plain(row['rule'].minimum)} "
                   f"(on hand {plain(row['on_hand'])}, on order {plain(row['on_order'])}, asked for "
                   f"{plain(row['requisitioned'])}, to ship {plain(row['committed'])})")[:255],
        )
    return requisition


@transaction.atomic
def raise_reorder_requisition(requested_by, warehouse=None, on_date=None):
    """
    Turn the suggestions into a requisition somebody has to approve, asked for by `requested_by` (an employee).

    A requisition rather than a purchase order on purpose. A rule that
    fires on stale data, or a min/max nobody has revisited since the
    product changed, should cost a conversation and not a delivery — and
    the approval step already exists.
    """
    on_date = to_date(on_date) or timezone.localdate()
    rows = _held_reorder_rows(warehouse, on_date)
    if not rows:
        raise ValidationError(NOTHING_TO_REORDER)
    return _requisition_for(requested_by, rows, on_date, "Raised from reorder rules.")


@transaction.atomic
def raise_nightly_reorder(on_date=None):
    """
    The night's run (manage.py reorder_nightly): a draft requisition for each employee the short rules name as
    asking, with a line for each of their rules. {"raised": [requisitions], "unasked": [suggestion rows whose rule
    names nobody]}: those are returned, never passed over (audit shape 7), and the command fails naming them.

    Never twice for one need: what an earlier run drafted is asked for (requisitioned()) and the rule is no
    longer short, so the same night run again raises nothing.
    """
    on_date = to_date(on_date) or timezone.localdate()
    by_asker, unasked = {}, []
    for row in _held_reorder_rows(None, on_date):
        asker = row["rule"].requested_by
        if asker is None:
            unasked.append(row)
        else:
            by_asker.setdefault(asker.pk, (asker, []))[1].append(row)
    raised = [_requisition_for(asker, rows, on_date, f"Raised by the reorder rules on the night of {on_date:%d-%m-%Y}.")
              for asker, rows in sorted(by_asker.values(), key=lambda pair: pair[0].pk)]
    return {"raised": raised, "unasked": unasked}


def reorder_raised():
    """
    Requisition lines a reorder rule raised, on a requisition still asking, that no confirmed order has fully taken
    over: [{line, still_asked}], still_asked in the line's unit (quantity_unconfirmed()). What the reorder screen
    lists as already asked for, so nobody raises it again by hand.
    """
    rows = []
    lines = PurchaseRequisitionLine.objects.filter(reorder_rule__isnull=False).filter(LIVE_REQUISITION).select_related(
        "requisition__requested_by", "item", "uom", "warehouse").order_by("-requisition__request_date", "id")
    for line in lines:
        still = line.quantity_unconfirmed()
        if still > 0:
            rows.append({"line": line, "still_asked": still})
    return rows


def not_paid_in_full(bills):
    """
    `bills` less those payments that still stand have already covered.

    Asked in the database so that a report over a year passes over the
    settled majority without building them: what is due is the total less
    payments and every other reduction, all of them non-negative, so a
    bill whose standing payments reach its posted total cannot be due.
    Bills posted before totals were recorded are kept and worked out.
    """
    from django.db.models import DecimalField, Exists, OuterRef, Subquery, Value
    from django.db.models.functions import Coalesce

    standing = BillPayment.objects.filter(
        bill=OuterRef("pk"), payment__voided_entry__isnull=True
    ).exclude(Exists(JournalEntry.objects.filter(reverses=OuterRef("payment__journal_entry"))))
    paid = standing.values("bill").annotate(total=models.Sum("amount")).values("total")
    return bills.annotate(
        standing_paid=Coalesce(Subquery(paid), Value(Decimal("0")),
                               output_field=DecimalField(max_digits=18, decimal_places=2))
    ).exclude(posted_total__isnull=False, standing_paid__gte=models.F("posted_total"))


def bills_still_owed(bills):
    """
    The `bills` that still owe the vendor money: posted bills, not
    debit notes, whose amount_due() is above nothing. The mirror of sales'
    still_owed(), decided by the same owed_beyond(); tests_screens_api
    holds it to amount_due().
    """
    owed = owed_beyond(
        not_paid_in_full(bills.filter(posted=True, debits__isnull=True)),
        notes=(Bill.objects.filter(posted=True), "debits", "reversed_discount"),
        drawdowns=[(PrepaymentApplication.objects.all(), "bill"),
                   (TdsDeduction.objects.filter(reversed_entry__isnull=True), "bill"),
                   (BillScripPayment.objects.filter(use__reversed_entry__isnull=True), "bill")],
        reductions=("settlement_discount_amount", "-settlement_discount_withdrawn"),
    )
    unrecorded = bills.filter(posted=True, debits__isnull=True, posted_total__isnull=True)
    asked = [bill.pk for bill in unrecorded.prefetch_related(*BILL_FIGURES) if bill.amount_due() > 0]
    # A subquery, not a list of pks, as still_owed() says.
    return bills.filter(models.Q(pk__in=owed.values("pk")) | models.Q(pk__in=asked))


def not_received_in_full(lines):
    """
    Order lines that may still owe goods: not charges, and less received
    (posted receipts, less posted returns) than ordered. Narrows what the
    database hands back; quantity_open() decides each.
    """
    from django.db.models import DecimalField, OuterRef, Subquery, Value
    from django.db.models.functions import Coalesce

    def received(returns):
        moved = GoodsReceiptLine.objects.filter(
            order_line=OuterRef("pk"), receipt__posted=True,
            receipt__reverses__isnull=not returns,
        ).values("order_line").annotate(total=models.Sum("quantity_received")).values("total")
        return Coalesce(Subquery(moved), Value(Decimal("0")),
                        output_field=DecimalField(max_digits=18, decimal_places=4))

    return lines.filter(charge__isnull=True, closed_short_at__isnull=True).annotate(
        net_received=received(False) - received(True)
    ).exclude(net_received__gte=models.F("quantity"))


def orders_to_receive(orders):
    """The pks of confirmed `orders` with goods still to come (quantity_open)."""
    lines = not_received_in_full(PurchaseOrderLine.objects.filter(
        order__in=orders.filter(status=OrderStatus.CONFIRMED)))
    return sorted({line.order_id for line in lines.prefetch_related(
        models.Prefetch("receipt_lines", queryset=GoodsReceiptLine.objects.select_related("receipt")))
        if line.quantity_open() > 0})


def _drop_ship_cost_by_delivery(parts):
    """
    {sales delivery: {cost of sales account: amount}}: what a drop-ship receipt's return took back from cost of sales
    for the goods each sales delivery gives back (O845). `parts` is {receipt line: [(sales delivery, quantity)]}, its
    cost split by what each delivery takes: each part at the line's frozen unit cost, the last taking what is left
    of drop_ship_cost(), so the parts add to the paisa the receipt's entry booked.
    """
    split = defaultdict(lambda: defaultdict(Decimal))
    for line, given in parts.items():
        item = line.order_line.item
        if not item.track_inventory:
            continue
        whole, used = line.drop_ship_cost(), Decimal("0")
        for index, (delivery, taken) in enumerate(given):
            share = whole - used if index == len(given) - 1 else round_money(taken * line.accrued_unit_cost)
            used += share
            split[delivery][cogs_account_for(item)] += share
    return {delivery: dict(accounts) for delivery, accounts in split.items()}


def drop_ship_awaited(sales_line_ids, excluding=None):
    """
    {sales order line pk: what open drop-ship lines are still to deliver
    for it}, in the sales line's unit, which a drop-ship line is raised
    in. Registered with sales (apps.py) as what its shelves need not send.
    Cancelled orders bring nothing; drafts are counted, as a second
    drop-ship raised beside a draft is the same goods ordered twice.
    """
    lines = not_received_in_full(PurchaseOrderLine.objects.filter(
        sales_order_line_id__in=sales_line_ids, order__drop_ship_for__isnull=False,
    ).exclude(order__status=OrderStatus.CANCELLED))
    if excluding is not None:
        lines = lines.exclude(pk=excluding)
    awaited = defaultdict(Decimal)
    for sales_line_id, quantity, received in lines.values_list(
            "sales_order_line_id", "quantity", "net_received"):
        awaited[sales_line_id] += max(quantity - received, Decimal("0"))
    return awaited


def _billed_beyond_received(lines, vendor=None):
    """
    Only the lines billed for more than they now hold.

    Net billed and net received are each summed in one grouped pass, the
    way quantity_billed() and quantity_received() sum them, and compared
    here. A correlated sum per line took 1.2 seconds over a year's lines
    with every index in use: the cost was asking 6,000 times, not how.
    With a `vendor`, only that vendor's lines are summed.
    """
    def net(model, document, quantity, reversal):
        signed = models.Case(
            models.When(**{f"{document}__{reversal}__isnull": True}, then=models.F(quantity)),
            default=-models.F(quantity),
        )
        rows = model.objects.filter(**{f"{document}__posted": True})
        if vendor is not None:
            rows = rows.filter(order_line__order__vendor=vendor)
        rows = rows.values(
            "order_line").annotate(total=models.Sum(signed))
        return {row["order_line"]: row["total"] for row in rows}

    billed = net(BillLine, "bill", "quantity", "debits")
    received = net(GoodsReceiptLine, "receipt", "quantity_received", "reverses")
    over = [line for line, quantity in billed.items()
            if line is not None and quantity > received.get(line, Decimal("0"))]
    return lines.filter(pk__in=over)


def with_line_figures(lines):
    """
    Order lines with the receipts and bills their figures read, so a
    report over a year of lines asks once rather than four times a line:
    billed-not-held took 44 seconds and 24,001 queries without it.
    """
    from django.db.models import Prefetch

    return lines.prefetch_related(
        # The warehouse too: what came on consignment is read from it (quantity_on_consignment, O612).
        Prefetch("receipt_lines", queryset=GoodsReceiptLine.objects.select_related("receipt", "warehouse")),
        Prefetch("bill_lines", queryset=BillLine.objects.select_related("bill")),
    )


def _receipt_dates(order_line):
    """[(receipt_date, quantity)] for real receipts, returns excluded."""
    if prefetched(order_line, "receipt_lines"):
        return [(to_date(line.receipt.receipt_date), line.quantity_received)
                for line in order_line.receipt_lines.all()
                if line.receipt.posted and line.receipt.reverses_id is None]
    return [
        (to_date(line.receipt.receipt_date), line.quantity_received)
        for line in order_line.receipt_lines.filter(
            receipt__posted=True, receipt__reverses__isnull=True
        ).select_related("receipt")
    ]


def _line_worth(line_values, rates):
    """What one unit of an order line is worth in base currency: its price after discount, at the order's rate."""
    price = (line_values["unit_price"] or Decimal("0")) * (1 - (line_values["discount_percent"] or 0) / Decimal("100"))
    return price * rates.get(line_values["pk"], Decimal("1"))


def _scorecard(start=None, end=None, vendor=None, keep=False):
    """
    Every figure of the vendor scorecard and, with `keep`, the records behind each (O725).

    Weighted by value, never by quantity: a line of 16 MT and one of 16,000 kg are the same polymer, and added as
    16 beside 16,000 the kg line decided every rate. Each quantity is worth what a unit of its line cost after its
    discount, in base currency at the order's rate on its day (the first receipt's, where no rate stood then).
    """
    from apps.quality.certificates import CertificateResult, SupplierCertificate

    from .weight_claims import ClaimAgainst, ClaimStatus, WeightClaim

    start, end = to_date(start), to_date(end)
    # Orders placed with the vendor: a draft is not yet sent, and counted it read as goods ordered and never come,
    # under an order with no number (seen driving the demo plant); a cancelled one was never owed.
    lines = PurchaseOrderLine.objects.filter(order__status=OrderStatus.CONFIRMED, charge__isnull=True)
    if vendor is not None:
        lines = lines.filter(order__vendor=vendor)
    if start:
        lines = lines.filter(order__order_date__gte=start)
    if end:
        lines = lines.filter(order__order_date__lte=end)

    facts = list(lines.order_by("pk").values(
        "pk", "order", "order__number", "order__vendor", "order__order_date", "order__currency",
        "order__exchange_rate", "item__sku",
        "item__name", "uom__code", "quantity", "unit_price", "discount_percent", "expected_date",
        "receiving_tolerance_percent", "closed_short_at"))
    by_pk = {row["pk"]: row for row in facts}
    receipts = defaultdict(list)
    first_rate = {}
    for row in GoodsReceiptLine.objects.filter(order_line__in=lines, receipt__posted=True).order_by(
            "receipt__receipt_date", "pk").values(
            "pk", "order_line", "receipt", "receipt__number", "receipt__receipt_date", "receipt__reverses",
            "receipt__exchange_rate", "quantity_received"):
        receipts[row["order_line"]].append(row)
        if row["receipt__reverses"] is None and row["receipt__exchange_rate"]:
            first_rate.setdefault(row["order_line"], row["receipt__exchange_rate"])
    currencies = {pk: currency for pk, currency in
                  Currency.objects.in_bulk({row["order__currency"] for row in facts if row["order__currency"]}).items()}
    rates, asked = {}, {}
    for row in facts:
        currency = currencies.get(row["order__currency"])
        if currency is None or currency.is_base:
            rates[row["pk"]] = Decimal("1")
            continue
        if row["order__exchange_rate"]:
            # The rate the order kept when it was confirmed (O825), not the table as it stands now.
            rates[row["pk"]] = row["order__exchange_rate"]
            continue
        key = (currency.pk, row["order__order_date"])
        if key not in asked:
            try:
                asked[key] = currency.rate_on(row["order__order_date"])
            except ValidationError:
                asked[key] = None
        rates[row["pk"]] = asked[key] or first_rate.get(row["pk"]) or Decimal("1")

    vendors = Party.objects.in_bulk({row["order__vendor"] for row in facts})
    rows, kept = {}, {}

    def row_for(vendor_id):
        if vendor_id not in rows:
            rows[vendor_id] = {
                "vendor": vendors[vendor_id], "order_lines": 0, "open_lines": 0,
                "value_ordered": Decimal("0"), "value_received": Decimal("0"), "value_returned": Decimal("0"),
                "dated_value": Decimal("0"), "on_time_value": Decimal("0"), "late_days_weighted": Decimal("0"),
                "lead_value": Decimal("0"), "lead_days_weighted": Decimal("0"), "price_variance": Decimal("0"),
                "rejected_inspections": 0, "value_rejected": Decimal("0"), "failed_certificates": 0,
                "weight_claims": 0, "value_claimed": Decimal("0"),
            }
            kept[vendor_id] = {"lines": [], "receipts": [], "inspections": [], "certificates": [], "claims": [],
                               "prices": []}
        return rows[vendor_id], kept[vendor_id]

    def item_of(fact):
        return f"{fact['item__sku']} - {fact['item__name']}" if fact["item__sku"] else ""

    for fact in facts:
        row, records = row_for(fact["order__vendor"])
        worth = _line_worth(fact, rates)
        row["order_lines"] += 1
        row["value_ordered"] += fact["quantity"] * worth
        received = sum((-moved["quantity_received"] if moved["receipt__reverses"] else moved["quantity_received"]
                        for moved in receipts[fact["pk"]]), Decimal("0"))
        row["value_received"] += received * worth
        tolerance = fact["receiving_tolerance_percent"] or Decimal("0")
        is_open = fact["closed_short_at"] is None and received < fact["quantity"] * (100 - tolerance) / 100
        row["open_lines"] += 1 if is_open else 0
        if keep:
            records["lines"].append({
                "line": fact["pk"], "order": fact["order__number"], "order_id": fact["order"], "item": item_of(fact),
                "uom": fact["uom__code"] or "", "quantity": fact["quantity"], "received": received,
                "value_ordered": round_money(fact["quantity"] * worth), "value_received": round_money(received * worth),
                "expected_date": fact["expected_date"], "open": is_open})
        for moved in receipts[fact["pk"]]:
            value = moved["quantity_received"] * worth
            day = to_date(moved["receipt__receipt_date"])
            late = None
            if moved["receipt__reverses"]:
                row["value_returned"] += value
            else:
                row["lead_value"] += value
                row["lead_days_weighted"] += Decimal((day - to_date(fact["order__order_date"])).days) * value
                if fact["expected_date"]:
                    late = (day - to_date(fact["expected_date"])).days
                    row["dated_value"] += value
                    if late <= 0:
                        row["on_time_value"] += value
                    else:
                        row["late_days_weighted"] += Decimal(late) * value
            if keep:
                records["receipts"].append({
                    "receipt": moved["receipt"], "number": moved["receipt__number"], "date": day,
                    "order": fact["order__number"], "order_id": fact["order"], "item": item_of(fact),
                    "uom": fact["uom__code"] or "", "quantity": moved["quantity_received"],
                    "value": round_money(value), "returned": bool(moved["receipt__reverses"]),
                    "expected_date": fact["expected_date"], "days_late": max(late, 0) if late is not None else None})

    for bill_line in BillLine.objects.filter(order_line__in=lines, bill__posted=True, bill__debits__isnull=True) \
            .order_by("bill__bill_date", "pk").values("order_line", "bill", "bill__number", "bill__exchange_rate",
                                                      "unit_price", "discount_percent", "quantity"):
        fact = by_pk[bill_line["order_line"]]
        row, records = row_for(fact["order__vendor"])
        ordered = (fact["unit_price"] or Decimal("0")) * (1 - (fact["discount_percent"] or 0) / Decimal("100"))
        billed = (bill_line["unit_price"] or Decimal("0")) * (1 - (bill_line["discount_percent"] or 0) / Decimal("100"))
        variance = round_money((billed - ordered) * bill_line["quantity"] * (bill_line["bill__exchange_rate"] or 1))
        row["price_variance"] += variance
        if keep and variance:
            records["prices"].append({
                "bill": bill_line["bill"], "number": bill_line["bill__number"], "order": fact["order__number"],
                "item": item_of(fact), "quantity": bill_line["quantity"], "ordered": round_money(ordered),
                "billed": round_money(billed), "variance": variance})

    for inspection in ReceiptInspection.objects.filter(receipt_line__order_line__in=lines, accepted=False).order_by(
            "inspected_on", "pk").values("pk", "receipt_line__order_line", "receipt_line__receipt",
                                          "receipt_line__receipt__number", "quantity", "inspected_on", "note"):
        fact = by_pk[inspection["receipt_line__order_line"]]
        row, records = row_for(fact["order__vendor"])
        value = inspection["quantity"] * _line_worth(fact, rates)
        row["rejected_inspections"] += 1
        row["value_rejected"] += value
        if keep:
            records["inspections"].append({
                "inspection": inspection["pk"], "receipt": inspection["receipt_line__receipt"],
                "number": inspection["receipt_line__receipt__number"], "item": item_of(fact),
                "uom": fact["uom__code"] or "", "quantity": inspection["quantity"], "value": round_money(value),
                "inspected_on": inspection["inspected_on"], "note": inspection["note"]})

    # A certificate of analysis outside specification, for a batch these lines brought in, that stands (not voided).
    received_lots = GoodsReceiptLine.objects.filter(order_line__in=lines, receipt__posted=True,
                                                    receipt__reverses__isnull=True, lot__isnull=False)
    lot_vendor = dict(received_lots.values_list("lot", "order_line__order__vendor"))
    for certificate in SupplierCertificate.objects.filter(
            lot__in=list(lot_vendor), posted=True, voided_at__isnull=True,
            result=CertificateResult.OUTSIDE).select_related("lot").order_by("issued_on", "pk"):
        vendor_id = lot_vendor[certificate.lot_id]
        if certificate.vendor_id != vendor_id:
            continue
        row, records = row_for(vendor_id)
        row["failed_certificates"] += 1
        if keep:
            records["certificates"].append({
                "certificate": certificate.pk, "number": certificate.number, "lot": certificate.lot.code,
                "issued_on": certificate.issued_on, "supplier_number": certificate.supplier_number,
                "verdict": certificate.verdict_words()})

    # A claim against the supplier only: one against the transporter says the lorry lost the goods, not the vendor.
    claimed = WeightClaim.objects.filter(receipt__lines__order_line__in=lines, against=ClaimAgainst.SUPPLIER).exclude(
        status=ClaimStatus.WITHDRAWN).distinct().select_related("receipt__purchase_order").order_by("raised_on", "pk")
    for claim in claimed:
        row, records = row_for(claim.receipt.purchase_order.vendor_id)
        row["weight_claims"] += 1
        row["value_claimed"] += claim.value
        if keep:
            records["claims"].append({
                "claim": claim.pk, "number": claim.number, "receipt": claim.receipt_id,
                "receipt_number": claim.receipt.number, "against": claim.get_against_display(),
                "quantity": claim.quantity, "value": claim.value, "status": claim.get_status_display(),
                "raised_on": claim.raised_on})

    def rate(part, whole):
        return round_money(part / whole * Decimal("100")) if whole else None

    results = []
    for vendor_id, row in rows.items():
        dated, on_time = row.pop("dated_value"), row.pop("on_time_value")
        late_weighted, lead_value, lead_weighted = (row.pop("late_days_weighted"), row.pop("lead_value"),
                                                    row.pop("lead_days_weighted"))
        delivered = row["value_received"] + row["value_returned"]
        summary = {
            **row,
            "vendor_id": vendor_id,
            # None rather than 100%: a vendor never given a date cannot be late, and scoring them punctual
            # would flatter them.
            "on_time_rate": rate(on_time, dated),
            "average_days_late": round_money(late_weighted / (dated - on_time)) if dated - on_time > 0 else Decimal("0"),
            "fill_rate": rate(row["value_received"], row["value_ordered"]),
            "return_rate": rate(row["value_returned"], delivered),
            "rejected_rate": rate(row["value_rejected"], delivered),
            "average_lead_days": round_money(lead_weighted / lead_value) if lead_value else None,
        }
        for key in ("value_ordered", "value_received", "value_returned", "value_rejected", "value_claimed"):
            summary[key] = round_money(summary[key])
        if keep:
            summary["records"] = kept[vendor_id]
        results.append(summary)
    return sorted(results, key=lambda row: (-row["value_ordered"], row["vendor"].name))


def vendor_performance(start=None, end=None, vendor=None):
    """
    How each vendor actually behaved: on time, in full, at the agreed price, and what quality found (O725).

    Every input already existed: receipt dates against expected dates, received against ordered, billed price
    against ordered price, inspections rejected, certificates of analysis outside specification, weight claims.

    On-time is measured per receipt against the line's expected date, weighted by value, so one late pallet out of
    ten does not read the same as ten late pallets, and a line in tonnes counts as much as the same goods in kg.
    Lines with no expected date are left out of the on-time figure rather than counted as on time: a vendor who was
    never given a date cannot be late, and scoring them as punctual would flatter them.
    """
    return _scorecard(start=start, end=end, vendor=vendor)


def vendor_performance_records(vendor, start=None, end=None):
    """One vendor's scorecard with the records behind each figure: its lines, receipts and returns, the bills priced
    over the order, the inspections rejected, the certificates outside specification and the weight claims."""
    found = _scorecard(start=start, end=end, vendor=vendor, keep=True)
    return found[0] if found else None


def billed_not_held(vendor=None):
    """
    Every order line billed for goods the company no longer holds.

    The AP control question after a return: what have we paid for, or
    agreed to pay for, that went back to the vendor and was never
    credited? Each row is a debit note waiting to be raised.
    """
    lines = PurchaseOrderLine.objects.select_related("order__vendor", "item")
    if vendor is not None:
        lines = lines.filter(order__vendor=vendor)
    lines = with_line_figures(_billed_beyond_received(lines, vendor))

    rows = []
    for line in lines:
        gap = line.quantity_billed_not_held()
        if gap <= 0:
            continue
        rows.append({
            "order": line.order,
            "vendor": line.order.vendor,
            "line": line,
            "item": line.item,
            "quantity": gap,
            "value": round_money(gap * (line.unit_price or Decimal("0"))),
        })
    return sorted(rows, key=lambda row: -row["value"])


def vendor_balance(vendor):
    """
    Net position with this vendor: what is owed on bills, less cash they
    owe back on debit notes, less what we paid ahead that no bill has
    taken, in the base currency: each at the rate it posted at, as the
    payable holds it (O416, accounting.balances, which sales'
    outstanding_balance asks too). An unpaid USD 50,000 bill counted
    50,000 beside rupees where the payable held 41,62,500.00.

    Signed, so a vendor who has been overpaid reads negative rather than
    silently as zero.
    """
    from apps.accounting.balances import party_balance, side

    return party_balance(side("payable"), vendor)


@takes_back
def undo_what_it_settled(payment, on_date):
    """
    Our payment returned (Payment.void asks), on the void's day: the exchange difference each
    allocation realised is released, and a bill it settled with a discount for paying early, owing
    again, loses the discount. The mirror of sales'.
    """
    for allocation in payment.bill_allocations.select_related("bill", "fx_entry"):
        allocation.release_exchange_difference(on_date)
        if allocation.bill.discounts.exists():
            allocation.bill.withdraw_unearned_discount(on_date=on_date, payment=payment)


def payable_accounts():
    """Where what is owed to vendors is: every account a posted bill is payable on, and the company's default."""
    accounts = Account.objects.filter(models.Exists(
        Bill.objects.filter(posted=True, payable_account=models.OuterRef("pk"))))
    default = Company.get().default_payable_account_id
    return accounts | Account.objects.filter(pk=default) if default else accounts


def ap_aging(as_of=None):
    """
    What is owed to vendors, by how late it is: the mirror of ar_aging(), and
    the thing a company looks at before deciding what it can afford to pay
    this week. In the base currency with each row's own currency beside it,
    through the one accounting.balances.aging both sides ask (O416).
    """
    from apps.accounting.balances import aging, side

    return aging(side("payable"), as_of=as_of)


def receipts_billed_by(order_line, excluding=None):
    """
    {receipt line pk: {bill line pk: quantity}}: which bills hold each
    receipt's goods, replayed in posting order (O211). A receipt adds its
    goods, unbilled; a bill takes the oldest unbilled goods in the order
    they were received, and what it bills ahead of its goods waits for the
    next receipt; a return takes back the receipt's billed goods first, bill
    by bill, as its debit notes do (_bill_lines_that_paid_for), then its
    unbilled; a debit note line takes back first what its return already
    took of that bill, and frees the rest, its latest goods first, to be
    billed again. `excluding`: a return being debited now, not yet counted.
    """
    events = []
    for row in order_line.receipt_lines.filter(receipt__posted=True).select_related("receipt"):
        if excluding is not None and row.receipt_id == excluding.pk:
            continue
        kind = "in" if row.receipt.reverses_id is None else "back"
        events.append((row.receipt.posted_at, 0 if kind == "in" else 2, row.receipt_id, row.pk, kind, row))
    for row in BillLine.objects.filter(order_line=order_line, bill__posted=True,
                                       bill__is_prepayment=False).select_related("bill"):
        if row.bill.debits_id is None:
            events.append((row.bill.posted_at, 1, row.bill_id, row.pk, "bill", row))
        elif row.debits_line_id:
            events.append((row.bill.posted_at, 3, row.bill_id, row.pk, "note", row))
    events.sort(key=lambda event: (event[0] is not None, event[0].timestamp() if event[0] else 0, *event[1:4]))

    slots, ahead, taken = {}, {}, defaultdict(Decimal)

    def in_receipt_order():
        return sorted(slots.values(), key=lambda slot: slot["order"])

    def move(slot, bill_line, quantity):
        slot["billed"][bill_line] = slot["billed"].get(bill_line, Decimal("0")) + quantity
        slot["unbilled"] -= quantity

    for _, _, _, _, kind, row in events:
        if kind == "in":
            slot = slots[row.pk] = {"order": (to_date(row.receipt.receipt_date), row.receipt_id, row.pk),
                                    "unbilled": row.quantity_received, "billed": {}}
            for bill_line in list(ahead):
                quantity = min(ahead[bill_line], slot["unbilled"])
                if quantity > 0:
                    move(slot, bill_line, quantity)
                    ahead[bill_line] -= quantity
                if ahead[bill_line] <= 0:
                    del ahead[bill_line]
        elif kind == "bill":
            left = row.quantity
            for slot in in_receipt_order():
                quantity = min(left, slot["unbilled"])
                if quantity > 0:
                    move(slot, row.pk, quantity)
                    left -= quantity
            if left > 0:
                ahead[row.pk] = ahead.get(row.pk, Decimal("0")) + left
        elif kind == "back":
            slot = slots.get(row.reverses_line_id)
            if slot is None:
                continue
            left = row.quantity_received
            for bill_line in list(slot["billed"]):
                quantity = min(left, slot["billed"][bill_line])
                slot["billed"][bill_line] -= quantity
                taken[bill_line] += quantity
                left -= quantity
            slot["unbilled"] -= min(left, slot["unbilled"])
        else:
            bill_line, left = row.debits_line_id, row.quantity
            already = min(left, taken[bill_line])
            taken[bill_line] -= already
            left -= already
            if left > 0 and ahead.get(bill_line):
                quantity = min(left, ahead[bill_line])
                ahead[bill_line] -= quantity
                left -= quantity
            for slot in reversed(in_receipt_order()):
                quantity = min(left, slot["billed"].get(bill_line, Decimal("0")))
                if quantity > 0:
                    slot["billed"][bill_line] -= quantity
                    slot["unbilled"] += quantity
                    left -= quantity
    return {pk: {line: quantity for line, quantity in slot["billed"].items() if quantity > 0}
            for pk, slot in slots.items()}


def payment_run(due_by=None, vendor=None):
    """
    What is payable by a date, grouped by vendor.

    The AP counterpart of dunning: rather than chasing money in, it says
    what has to go out and by when, so a payment batch is a decision
    someone makes from a list rather than from whichever bill happens to
    be on top of the pile.
    """
    due_by = to_date(due_by) or timezone.localdate()
    bills = not_paid_in_full(Bill.objects.filter(posted=True, debits__isnull=True)).select_related(
        "vendor", "currency"
    ).prefetch_related(*BILL_FIGURES)
    if vendor is not None:
        bills = bills.filter(vendor=vendor)

    rows = {}
    for bill in bills:
        if bill.amount_due() <= 0:
            continue
        # What falls due by the date, not the whole bill: an installment
        # term means part of a bill can be payable now and the rest not
        # for another month, and paying it all early is the company's
        # cash, given away for nothing.
        due = sum(
            (row["outstanding"] for row in bill.installments() if row["due_date"] <= due_by),
            Decimal("0"),
        )
        if due <= 0:
            continue
        # Bills in different currencies cannot be added together, so a
        # vendor billed in two currencies gets a row for each.
        key = (bill.vendor_id, bill.currency_id)
        row = rows.setdefault(key, {
            "vendor": bill.vendor, "currency": bill.currency,
            "total": Decimal("0"), "bills": [],
        })
        row["total"] += due
        row["bills"].append({
            "bill": bill, "due_date": bill.pay_by(by=due_by), "amount_due": due,
            "days_overdue": bill.days_overdue(due_by),
        })
    return sorted(rows.values(), key=lambda row: -row["total"])


def held_by_quality(item, lot):
    """
    Whether quality holds this batch: rejected, held for rework, or re-made
    from one that is. The one hold a subcontractor's consumption takes
    anyway (owner's decision, item 22, O135/O148): the batch went before
    the verdict, the vendor used it, and the charge is owed either way.
    Not yet inspected is not this; nor is expiry, nor a quarantine bay.
    """
    from apps.quality.models import ReleaseStatus
    from apps.quality.release import release_status

    return lot is not None and release_status(lot) == ReleaseStatus.HELD


def consumed_batches(line):
    """The component batches a subcontract receipt line consumed, as its consumption named them."""
    from apps.inventory.models import Lot

    ids = StockMovement.objects.filter(
        reference=line.receipt.number, movement_type=MovementType.ISSUE,
        notes=_consumed_note(line.receipt, line), lot__isnull=False,
    ).values_list("lot", flat=True)
    return list(Lot.objects.filter(pk__in=ids).select_related("item").order_by("id"))


def held_sources(line):
    """The batches a subcontract receipt line consumed that quality holds now."""
    return [lot for lot in consumed_batches(line) if held_by_quality(lot.item, lot)]


def assembled_from(lot):
    """
    The lineage quality asks (`apps.quality.release.register_lot_sources`):
    the batches a subcontractor's assemblies of this batch were made from
    that quality holds. So a component held after it was sent holds the
    assemblies too, until they are inspected themselves, at every door that
    asks the gate.

    Only the held ones. Quality reads a batch whose sources all passed as
    passed, which is right for a split or a join of one item and wrong for
    an assembly: frames passed are not an assembly inspected, and an
    assembly under its own mandatory plan would have gone out unmeasured.
    """
    lines = GoodsReceiptLine.objects.filter(
        lot=lot, receipt__posted=True, receipt__reverses__isnull=True,
        order_line__components__isnull=False,
    ).distinct().select_related("receipt")
    return [source for line in lines for source in held_sources(line)]


def _assembled_from_for_page(lots):
    """`assembled_from` for a page of batches (O231): asked only of those a subcontractor's receipt brought in."""
    received = set(GoodsReceiptLine.objects.filter(
        lot__in=lots, receipt__posted=True, receipt__reverses__isnull=True,
        order_line__components__isnull=False).values_list("lot_id", flat=True))
    return {lot.pk: assembled_from(lot) for lot in lots if lot.pk in received}


assembled_from.for_page = _assembled_from_for_page


def assemblies_made_from(lot):
    """
    `assembled_from` the other way (O207): the assemblies a subcontractor
    made of this batch and sent back on a standing receipt, every one
    whatever quality says of them, so a recall of the batch finds them.
    """
    from apps.inventory.models import Lot

    found = set()
    for movement in StockMovement.objects.filter(
            lot=lot, movement_type=MovementType.ISSUE, notes__startswith="Consumed by subcontractor"):
        for line in GoodsReceiptLine.objects.filter(
                receipt__number=movement.reference, receipt__posted=True,
                receipt__reverses__isnull=True, order_line__components__isnull=False,
                lot__isnull=False).distinct().select_related("receipt"):
            if movement.notes == _consumed_note(line.receipt, line):
                found.add(line.lot_id)
    return list(Lot.objects.filter(pk__in=found).order_by("pk"))


def received_from(lot):
    """
    Registered with quality (`register_lot_supplier`, L28): the vendor and
    day of the first standing receipt that brought `lot` in, or None (made
    here, or a customer's return). A return to the vendor is a receipt that
    reverses another and is never this one: the batch was still bought from
    them, and its certificate stays a record.
    """
    from apps.quality.release import Supply

    line = (GoodsReceiptLine.objects.filter(lot=lot, receipt__posted=True, receipt__reverses__isnull=True)
            .select_related("receipt__purchase_order__vendor")
            .order_by("receipt__receipt_date", "receipt_id", "pk").first())
    if line is None:
        return None
    receipt = line.receipt
    return Supply(receipt.purchase_order.vendor, receipt.receipt_date, receipt.number)


def _received_from_for_page(lots):
    """`received_from` for a page of batches (O231): one read of their first standing receipts."""
    from apps.quality.release import Supply

    found = {}
    for line in (GoodsReceiptLine.objects.filter(lot__in=lots, receipt__posted=True, receipt__reverses__isnull=True)
                 .select_related("receipt__purchase_order__vendor")
                 .order_by("lot_id", "receipt__receipt_date", "receipt_id", "pk")):
        if line.lot_id not in found:
            receipt = line.receipt
            found[line.lot_id] = Supply(receipt.purchase_order.vendor, receipt.receipt_date, receipt.number)
    return found


received_from.for_page = _received_from_for_page


def receipts_quality_released(lot, by=None):
    """
    Registered with quality (`register_lot_decided`): `lot` was inspected or
    decided, so every receipt with a to-do still open whose assemblies are
    this lot, or were made from it, closes its to-dos if nothing on it is
    held any more (review F4). Quality asks without importing purchasing.
    """
    from django.contrib.contenttypes.models import ContentType

    from apps.core.chatter import FollowUp

    open_on = FollowUp.objects.filter(content_type=ContentType.objects.get_for_model(GoodsReceipt),
                                      done_on__isnull=True).values("object_id")
    made_from = StockMovement.objects.filter(
        lot=lot, movement_type=MovementType.ISSUE, notes__startswith="Consumed by subcontractor",
    ).values("reference")
    receipts = GoodsReceipt.objects.filter(
        Q(lines__lot=lot) | Q(number__in=made_from), pk__in=open_on, posted=True, reverses__isnull=True,
    ).distinct().order_by("pk")
    for receipt in receipts:
        receipt.close_when_nothing_is_held(by, f"Nothing on {receipt.number} is held any more: "
                                               f"quality decided {lot}.")


def _returned_note(receipt, line):
    """What a return writes on the components it puts back for one of its lines."""
    return f"Components returned with {receipt.number} for line {line.reverses_line_id}, {line.pk}"


def _share_put_back(movement, put_back, quantity):
    """
    What putting back `quantity` of a consumed batch restores: its share of
    the money the consumption took, total first, so the return that puts
    back the last of it restores exactly what is left (O38, O269).
    """
    same = put_back.filter(lot=movement.lot, bin=movement.bin)
    had = same.aggregate(total=models.Sum("quantity"))["total"] or Decimal("0")
    took, whole = -movement.value, -movement.quantity

    def through(part):
        return took if part >= whole else round_money(took * part / whole)

    return through(had + quantity) - through(had)


def _apportion(remaining, total):
    """
    `total` shared out in proportion to `remaining`, none above its own,
    the shares summing to `total`: whole units when every figure is whole
    (a frame is not returned in fifths), else to the paisa; what rounding
    leaves goes to the largest remainders, the earliest on a tie.
    """
    whole = all(value == value.to_integral_value() for value in [*remaining, total])
    step = Decimal("1") if whole else Decimal("0.01")
    base = sum(remaining, Decimal("0"))
    if base <= 0 or total >= base:
        return list(remaining)
    exact = [value * total / base for value in remaining]
    shares = [(value / step).to_integral_value(rounding=ROUND_FLOOR) * step for value in exact]
    left = int(((total - sum(shares, Decimal("0"))) / step).to_integral_value())
    for index in sorted(range(len(exact)), key=lambda i: (shares[i] - exact[i], i))[:left]:
        shares[index] += step
    return shares


def split_by_weight(net, weights):
    """
    `net` kilogrammes split in proportion to `weights`, to the gramme, summing to `net` exactly: what rounding
    leaves goes to the largest remainders, the earliest on a tie (O733, one truck's net over its receipts).
    """
    step = Decimal("0.001")
    base = sum(weights, Decimal("0"))
    if base <= 0:
        raise ValidationError("A truck's net is split by the weight each invoice or challan says: they say none.")
    exact = [net * weight / base for weight in weights]
    shares = [(value / step).to_integral_value(rounding=ROUND_FLOOR) * step for value in exact]
    left = int(((net - sum(shares, Decimal("0"))) / step).to_integral_value())
    for index in sorted(range(len(exact)), key=lambda i: (shares[i] - exact[i], i))[:left]:
        shares[index] += step
    return shares


def _consumed_note(receipt, line):
    """
    What a subcontract receipt writes on the components it consumes for
    `line`, so that its return finds that line's batches and no other
    line's: one component may go into two lines, and by batch one line
    consumes it in several movements.
    """
    return f"Consumed by subcontractor for {receipt.number}, line {line.pk}"


def _last_arrival_rate(item, warehouse, before=None):
    """
    What `item` last came onto `warehouse` at: its arrival's money over its quantity, eight places. `before`, a
    movement, asks as it stood then, so a return's own put-back does not become the next one's rate.
    """
    arrivals = item.movements.filter(warehouse=warehouse, quantity__gt=0)
    if before is not None:
        arrivals = arrivals.filter(id__lt=before.pk)
    arrival = arrivals.order_by("-occurred_at", "-id").first()
    if arrival is None:
        return Decimal("0")
    return (arrival.value / arrival.quantity).quantize(Decimal("0.00000001"))


def _average_with_its_places(item, warehouse):
    """The item's average where it stands, total first, divided last, at the eight places StockMovement keeps."""
    quantity, value = item._replay_valuation(warehouse)
    return (value / quantity).quantize(Decimal("0.00000001")) if quantity > 0 else Decimal("0")


class GoodsReceipt(AuditModel):
    """
    Closes the loop between Purchasing and Inventory: posting a receipt
    creates real StockMovement rows. Same posted/immutable/reversal
    pattern as JournalEntry/Invoice/Bill — a mistaken receipt is corrected
    with create_return(), which sends back all of it or part (same lines,
    opposite stock effect), never by editing a posted receipt.
    """

    number = models.CharField(max_length=32, blank=True, editable=False)
    purchase_order = models.ForeignKey(PurchaseOrder, on_delete=models.PROTECT, related_name="goods_receipts")
    receipt_date = models.DateField()
    exchange_rate = models.DecimalField(
        max_digits=18, decimal_places=8, null=True, blank=True, editable=False,
        help_text="What one unit of the order's currency was worth in base "
                  "currency when this receipt posted, frozen. The stock and "
                  "the accrual are booked at it, and the bill clears the "
                  "accrual at exactly what this booked — any movement in the "
                  "rate before the bill is an exchange difference, not a "
                  "change in what the goods cost. Blank on receipts posted "
                  "before this was recorded, which booked the order's figures "
                  "as base currency: read as one, because that is what they "
                  "did.",
    )
    reference = models.CharField(max_length=64, blank=True)
    # The weighbridge (L17): the truck's weighing, and what the supplier's invoice or challan says it carried.
    weighing = models.ForeignKey(
        "inventory.Weighing", null=True, blank=True, on_delete=models.PROTECT, related_name="goods_receipts",
        help_text="The weighbridge slip of the vehicle that brought it.")
    documented_weight_kg = models.DecimalField(
        max_digits=12, decimal_places=3, null=True, blank=True,
        help_text="The weight the supplier's invoice or challan says, in kilogrammes.")
    # O733: one truck may bring several orders' goods. Its net is split over their receipts by the weight each
    # invoice or challan says, and each receipt keeps its share as it posts: the comparison, a claim and a cost
    # landed by weight read it, never the truck's whole net nor a split worked again later.
    weighed_net_kg = models.DecimalField(
        max_digits=12, decimal_places=3, null=True, blank=True, editable=False,
        help_text="What the weighbridge's net came to for this receipt, in kilogrammes, kept as it posted: the "
                  "whole net, or its share of a truck that brought several orders' goods.")
    # MSMED Act s.2(b): an objection in writing within 15 days of delivery
    # moves acceptance to the day it is removed. A routine inspection is
    # not one (O160). Recorded on the posted receipt by record_objection().
    objected_on = models.DateField(
        null=True, blank=True, editable=False,
        help_text="The day the company objected to these goods in writing (MSMED Act s.2(b)).")
    objection = models.CharField(
        max_length=255, blank=True, editable=False, help_text="What the written objection said, or its reference.")
    objection_removed_on = models.DateField(
        null=True, blank=True, editable=False, help_text="The day the supplier removed the objection.")
    reverses = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by"
    )
    posted = models.BooleanField(default=False)
    posted_at = models.DateTimeField(null=True, blank=True)
    posted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        editable=False,
        help_text="Who posted it, which is who received the goods as much as whoever keyed it: "
                  "neither decides a concession on them. Blank on receipts posted before it was kept.",
    )
    # Kept, as every document keeps what it posted: corrected by a return, never by reversing its
    # entries from the journal (JournalEntry.recorded_by).
    journal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="What receiving it posted: stock in, or out on a return; cost of sales on a drop-ship.",
    )
    price_difference_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="On a return at a price other than the shelf's: the difference, to price variance.",
    )
    is_opening_balance = models.BooleanField(
        default=False, editable=False,
        help_text="Goods the old system had received and not been billed for when the books opened (O696): the "
                  "goods came in as opening stock, so posting it moves none, and books the accrual against the "
                  "opening-balance account for the bill to clear. Set by the open_receipts import, never after.")

    class Meta:
        ordering = ["-receipt_date", "-id"]
        indexes = [models.Index(fields=["receipt_date", "id"], name="receipt_by_date")]
        permissions = [("post_goodsreceipt", "Can post goods receipts and returns"),
                       ("object_goodsreceipt", "Can record an objection to goods received and its removal")]
        constraints = [
            models.UniqueConstraint(
                fields=["number"], condition=~Q(number=""), name="unique_goods_receipt_number"
            ),
        ]

    def __str__(self):
        if self.number:
            return f"{self.number} for {self.purchase_order}"
        kind = "RETURN" if self.reverses_id else "GR"
        return f"{kind}-draft-{self.pk} for {self.purchase_order}"

    def is_return(self):
        return bool(self.reverses_id)

    def _was_posted_in_db(self):
        if not self.pk:
            return False
        return GoodsReceipt.objects.filter(pk=self.pk, posted=True).exists()

    # What a posted receipt may still take: the written objection to it and
    # its removal, facts about the supplier's goods, not stock or money.
    # Who keyed each is the receipt's updated_by and a line in its history
    # (the view's summary says what was keyed), since the dates are the
    # letter's and can be keyed after the event (O179).
    OBJECTION_FIELDS = {"objected_on", "objection", "objection_removed_on", "updated_at", "updated_by"}

    def locked_before_it(self):
        """
        Its order, then the customer's order a drop-ship delivers to, held before the receipt by the
        lock order (apps.core.models): posting a drop-ship ships that order, and took it after the
        receipt (the lock-order sentinel).
        """
        from apps.sales.models import SalesOrder

        sold = PurchaseOrder.objects.filter(pk=self.purchase_order_id).values_list("drop_ship_for", flat=True).first() \
            if self.purchase_order_id else None
        return [PurchaseOrder(pk=self.purchase_order_id) if self.purchase_order_id else None,
                SalesOrder(pk=sold) if sold else None]

    def save(self, *args, **kwargs):
        updating = set(kwargs.get("update_fields") or ())
        if self._was_posted_in_db() and not (updating and updating <= self.OBJECTION_FIELDS):
            raise ValidationError(
                "This goods receipt is posted and immutable. Create a return instead."
            )
        with transaction.atomic():
            if not self.reverses_id and not (updating and "weighing" not in updating
                                             and "documented_weight_kg" not in updating):
                self._keep_the_trucks_split()
            super().save(*args, **kwargs)

    # -- one truck, several orders (O733) -------------------------------

    def _posted_on_the_truck(self, weighing_id):
        return (GoodsReceipt.objects.filter(weighing_id=weighing_id, reverses__isnull=True, posted=True)
                .exclude(pk=self.pk).order_by("pk").first())

    def _keep_the_trucks_split(self, deleting=False):
        """
        The truck's net is split once, over the receipts that name its weighing, when the first of them posts:
        after that none joins it, none leaves it, and none changes the weight its invoice says, or the share
        each posted receipt kept would no longer be its part of the net. Asked of the edit and the delete of
        a draft alike, under the visit's lock, which posting takes too (check_weighing_for).
        """
        from apps.inventory.gate import GateVisit

        stored = (GoodsReceipt.objects.filter(pk=self.pk).values_list("weighing_id", "documented_weight_kg").first()
                  if self.pk else None)
        before_weighing, before_documented = stored if stored else (None, None)
        if deleting:
            touched = [before_weighing]
        elif before_weighing == self.weighing_id and (
                self.weighing_id is None or before_documented == self.documented_weight_kg):
            return
        else:
            touched = [before_weighing, self.weighing_id]
        for weighing_id in [pk for pk in dict.fromkeys(touched) if pk]:
            from apps.inventory.gate import Weighing

            weighing = Weighing.objects.get(pk=weighing_id)
            lock_rows(GateVisit(pk=weighing.visit_id), refresh=False)
            posted = self._posted_on_the_truck(weighing_id)
            if posted is None:
                continue
            if weighing_id != before_weighing:
                raise ValidationError({"weighing": [
                    f"{weighing.number}'s net was split over its receipts when {posted.number} posted: a receipt "
                    "joins the truck before the first of its receipts posts."]})
            raise ValidationError(
                f"{posted.number} kept its share of {weighing.number} counting this receipt's "
                f"{format((before_documented or Decimal('0')).normalize(), 'f')} kg: post this receipt as it "
                "stands, and return what did not come.")

    def trucks_receipts(self):
        """The receipts, not returns, that name this receipt's weighing, by key: what one truck brought."""
        if not self.weighing_id:
            return []
        return list(GoodsReceipt.objects.filter(weighing_id=self.weighing_id, reverses__isnull=True).order_by("pk"))

    def share_of_the_weighing(self, check=False):
        """
        The weighbridge's net this receipt answers for, in kilogrammes (O733). Kept as it posted; before that, the
        net less what the truck's posted receipts kept, split over the rest by the weight each invoice or challan
        says, to the gramme, what rounding leaves to the largest remainders (split_by_weight). The whole net when the
        truck brought this receipt alone. None without a complete weighing, or (unchecked) while a receipt on the
        truck says no weight. Posted before the share was kept: the whole net, one receipt a weighing as it was.
        """
        if self.posted and self.weighed_net_kg is not None:
            return self.weighed_net_kg
        if not self.weighing_id:
            return None
        net = self.weighing.net_kg()
        if net is None:
            return None
        if self.posted:
            return net
        receipts = self.trucks_receipts()
        if len(receipts) <= 1:
            return net
        kept = sum((row.weighed_net_kg or Decimal("0") for row in receipts if row.posted), Decimal("0"))
        drafts = [row for row in receipts if not row.posted]
        for row in drafts:
            if row.pk == self.pk:
                row.documented_weight_kg = self.documented_weight_kg
            if row.documented_weight_kg is None:
                if check:
                    raise ValidationError(
                        f"{row} came on the same truck and says no invoice or challan weight: the net of "
                        f"{self.weighing.number} is split by what each says.")
                return None
        shares = split_by_weight(net - kept, [row.documented_weight_kg for row in drafts])
        return next(share for row, share in zip(drafts, shares) if row.pk == self.pk)

    def _keep_bills_due(self):
        """
        An objection moves the day these goods were accepted, and with it the
        day a micro or small vendor's bill for them is due (O498): the bills
        are held after this receipt, by the lock order, and written again.
        """
        from .msme import held_by_the_act, keep_due_dates

        bills = held_by_the_act(self.lines.values_list("order_line_id", flat=True))
        lock_rows(*bills)
        keep_due_dates(bills)

    def _objectable(self):
        if not self.posted or self.reverses_id:
            raise ValidationError("An objection is made to goods received: a posted receipt, not a return.")

    @serialised("objected_on", "objection", "objection_removed_on")
    def record_objection(self, day, text, by=None):
        """
        The company's objection in writing to these goods (MSMED Act s.2(b)):
        made within 15 days of delivery, it moves the day of acceptance, and
        so a micro or small supplier's due date, to the day it is removed.
        Made later, the goods were accepted on delivery and it moves nothing.
        """
        from .msme import TO_OBJECT

        self._objectable()
        if text is not None and not isinstance(text, str):
            raise ValidationError({"objection": ["An objection is made in writing: give what it said as text."]})
        day, text = to_date(day), (text or "").strip()
        longest = GoodsReceipt._meta.get_field("objection").max_length
        if len(text) > longest:
            raise ValidationError({"objection": [
                f"Say what the objection said in at most {longest} characters, not {len(text)}; "
                "the letter itself is filed with its number."]})
        if self.objected_on is not None:
            raise ValidationError(f"{self} was objected to on {self.objected_on}; one objection stands for it.")
        if not text:
            raise ValidationError({"objection": ["An objection is made in writing: say what it said."]})
        received = to_date(self.receipt_date)
        if day is None or day < received or day > received + datetime.timedelta(days=TO_OBJECT):
            raise ValidationError({"objected_on": [
                f"{self} was delivered on {received}; an objection moves acceptance only when made in writing "
                f"by {received + datetime.timedelta(days=TO_OBJECT)}, and not before the goods came."]})
        if day > timezone.localdate():
            raise ValidationError({"objected_on": [f"An objection is not made on {day}: that day has not come."]})
        self.objected_on, self.objection = day, text
        self.updated_by = by or self.updated_by
        self.save(update_fields=sorted(self.OBJECTION_FIELDS))
        self._keep_bills_due()
        return self

    @serialised("objected_on", "objection_removed_on")
    def remove_objection(self, day, by=None):
        """The day the supplier removed the objection: the goods are accepted on it."""
        self._objectable()
        day = to_date(day)
        if self.objected_on is None:
            raise ValidationError(f"{self} has no objection to remove.")
        if self.objection_removed_on is not None:
            raise ValidationError(f"The objection to {self} was removed on {self.objection_removed_on}.")
        if day is None or day < self.objected_on or day > timezone.localdate():
            raise ValidationError({"objection_removed_on": [
                f"The objection was made on {self.objected_on}; it is removed on a day from then to today."]})
        self.objection_removed_on = day
        self.updated_by = by or self.updated_by
        self.save(update_fields=sorted(self.OBJECTION_FIELDS))
        self._keep_bills_due()
        return self

    @serialised("objected_on", "objection", "objection_removed_on")
    def withdraw_objection(self, by=None):
        """An objection keyed in error: none was made, so the goods were accepted on delivery."""
        self._objectable()
        if self.objected_on is None:
            raise ValidationError(f"{self} has no objection to withdraw.")
        self.objected_on, self.objection, self.objection_removed_on = None, "", None
        self.updated_by = by or self.updated_by
        self.save(update_fields=sorted(self.OBJECTION_FIELDS))
        self._keep_bills_due()
        return self

    @serialised("posted", held_first=True)
    def delete(self, *args, **kwargs):
        if self.posted:
            raise ValidationError("Posted goods receipts cannot be deleted. Create a return instead.")
        if not self.reverses_id:
            self._keep_the_trucks_split(deleting=True)
        super().delete(*args, **kwargs)

    def weight_comparison(self, lines=None, check=False):
        """
        The weighbridge's net beside the invoice or challan weight and what was received, all in the
        item's stocking unit through its own unit conversion (L17). None without a weighing.

        `check` (as it posts, under the visit's lock): the weighing is usable, the receipt carries one
        item, and it receives no more than was weighed, give or take the item's tolerance: stock booked
        beyond what the truck held is stock that never came.
        """
        from apps.inventory.gate import check_weighing_for
        from apps.manufacturing.daily import kilogramme

        if not self.weighing_id:
            return None
        weighing = check_weighing_for(self.weighing, inward=True) if check else self.weighing
        lines = list(self.lines.select_related("order_line__item", "order_line__uom")) if lines is None else lines
        items = {line.order_line.item_id for line in lines}
        if len(items) != 1:
            if check:
                raise ValidationError("A receipt weighed on the weighbridge carries one item: weigh each apart.")
            return None
        item = lines[0].order_line.item
        kg = kilogramme()
        if kg is None:
            raise ValidationError("There is no kilogramme unit to weigh in.")
        truck_net_kg = weighing.net_kg()
        # Its own part of the truck's net (O733): the whole of it when the truck brought this receipt alone.
        net_kg = self.share_of_the_weighing(check=check)
        received = sum((item.to_stock_quantity(line.quantity_received, line.order_line.uom) for line in lines),
                       Decimal("0"))
        if net_kg is None:
            return None
        net = item.to_stock_quantity(net_kg, kg)
        documented = (item.to_stock_quantity(self.documented_weight_kg, kg)
                      if self.documented_weight_kg is not None else None)
        tolerance = item.weight_tolerance_percent
        allowance = (documented if documented is not None else net) * tolerance / 100
        shortage = documented - net if documented is not None else None
        if check:
            if self.documented_weight_kg is None:
                raise ValidationError({"documented_weight_kg": "Write the weight the invoice or challan says."})
            if received > net + allowance:
                shared = f" for this receipt, its share of the truck's {format(truck_net_kg.normalize(), 'f')} kg" \
                    if truck_net_kg != net_kg else ""
                raise ValidationError(
                    f"{weighing.number} weighed {format(net.normalize(), 'f')} {item.uom} net{shared}; "
                    f"{format(received.normalize(), 'f')} {item.uom} cannot be received on it.")
        truck = [str(row) for row in self.trucks_receipts() if row.pk != self.pk]
        return {
            "weighing": weighing.number, "typed": weighing.typed(), "unit": str(item.uom),
            "truck_net_kg": truck_net_kg, "shared_with": truck,
            "net_kg": net_kg, "net": net, "documented_kg": self.documented_weight_kg, "documented": documented,
            "received": received, "shortage": shortage, "tolerance_percent": tolerance, "allowance": allowance,
            "beyond_tolerance": shortage is not None and shortage > allowance,
        }

    def received_by(self):
        """
        The logins that received these goods: whoever keyed the receipt or
        its lines, and whoever posted it. None of them decides a concession
        on what came in, nor is told to (review F2): posting stamps no
        author, so the person who posted it was told to decide it.
        """
        return authors(self, "lines") | ({self.posted_by_id} if self.posted_by_id else set())

    @serialised("posted", held_first=True)
    @takes_back(when=lambda self: self.is_return())
    def post(self, by=None):
        if self.posted:
            raise ValidationError("This goods receipt is already posted.")
        self.posted_by = by
        # What each line has received is read and decided on; two receipts
        # against one order must not both see the same room.
        lock_rows(self.purchase_order)
        # In key order: a return's line puts back what its line's earlier
        # siblings have not (_restore_components).
        lines = list(self.lines.order_by("pk"))
        # A micro or small vendor's bills for these goods, billed ahead of them, fall due 45 days from
        # this delivery at most, not from the bill (O498): held now, by the lock order before the lines
        # and the shelves, and written once the receipt is posted. A return moves no acceptance.
        from .msme import held_by_the_act, keep_due_dates

        billed_ahead = [] if self.reverses_id else held_by_the_act(line.order_line_id for line in lines)
        lock_rows(*billed_ahead)
        # Its lines before the shelves, by the lock order: each is written again once its stock has
        # moved (O182).
        lock_in_turn(lines)
        if not lines:
            raise ValidationError("Cannot post a goods receipt with no lines.")
        for line in lines:
            # Rule B, asked again as it posts: the receipt's order may have changed since the line was saved.
            line._check_line()

        is_return = bool(self.reverses_id)
        if is_return and not self.reverses.posted:
            raise ValidationError("Cannot return an unposted goods receipt.")
        if is_return:
            # What create_return offers, asked of every return however it was made, a customer's return of
            # a delivery alike (O645): no more of a line, nor of its order line on that receipt. Only the
            # shelf's on-hand stood between: with other goods on it, 20 went back off a receipt of 10.
            refuse_taking_back_past_what_came(self, original="reverses", corrects="reverses_line",
                                              quantity="quantity_received", on="receipt")
            # Dated as create_return dates it (O647): never before the goods came in, nor on a day still to come.
            # Typed in, a return posted on any day, its entry before its receipt's or in a year to come.
            self.receipt_date = correction_date(self.receipt_date, self.reverses.receipt_date,
                                                f"{self.reverses.number} is not returned on", "the goods came in")
            self._refuse_sending_back_another_batch(lines)
            for line in lines:
                # What of the components comes back is read off the line it returns (_restore_components): naming
                # none, 4 of 10 assemblies sent back put all 10 frames and 20 motors back with the vendor (O652).
                if line.reverses_line_id is None and line.order_line.is_subcontract():
                    raise ValidationError(
                        f"{line.order_line.label()} is made from components the vendor holds: a return of it names "
                        f"the line of {self.reverses.number} it came in on, which says what of them comes back.")

        self.receipt_date = to_date(self.receipt_date)
        # Frozen before anything is valued. A return goes back at the
        # rate its receipt came in at: it undoes what that receipt
        # booked, and at today's rate it would leave the difference
        # sitting in the accrual.
        if is_return:
            self.exchange_rate = self.reverses.exchange_rate or Decimal("1")
        else:
            currency = self.purchase_order.currency
            self.exchange_rate = (
                Decimal("1") if currency is None or currency.is_base
                else currency.rate_on(self.receipt_date)
            )
        if not is_return and self.purchase_order.status != OrderStatus.CONFIRMED:
            # Receiving against a draft order books stock and a GRNI
            # liability for goods nobody agreed to buy; against a cancelled
            # one, for goods that were called off.
            raise ValidationError(
                f"{self.purchase_order} is {self.purchase_order.get_status_display().lower()}; "
                "confirm it before receiving goods against it."
            )
        if not self.number:
            self.number = (
                DocumentSequence.next_for(
                    "purchasing.receipt_return", self.receipt_date,
                    name="Purchase Returns", prefix="PRTN-",
                )
                if is_return
                else DocumentSequence.next_for(
                    "purchasing.receipt", self.receipt_date,
                    name="Goods Receipts", prefix="GRN-",
                )
            )

        if not is_return:
            # Its lines on one order line together, as a bill adds them (O646): each held alone against
            # what had posted before it, two typed lines of 6 on an order of 10 received 12.
            going = defaultdict(Decimal)
            for line in lines:
                going[line.order_line_id] += line.quantity_received
            for line in lines:
                already_received = line.order_line.quantity_received()
                if line.order_line.is_closed_short():
                    raise ValidationError(
                        f"{line.order_line.label()} was closed short: "
                        f"{line.order_line.closed_short_reason}. Reopen it to receive more.")
                # Up to the quantity and its tolerance over it (O733), the answer an edit of the line asks too.
                most = line.order_line.most_receivable()
                if already_received + going[line.order_line_id] > most:
                    from apps.core.api import plain

                    tolerance = line.order_line.receiving_tolerance()
                    within = (f", and {plain(tolerance)}% over it accepted: at most {plain(most)}" if tolerance
                              else "")
                    raise ValidationError(
                        f"Receiving {plain(going[line.order_line_id])} of {line.order_line.item} would "
                        f"exceed the ordered quantity ({plain(line.order_line.quantity)}{within}; "
                        f"{plain(already_received)} already received)."
                    )

        if not is_return and self.weighing_id:
            compared = self.weight_comparison(lines, check=True)
            # Its part of the truck's net, kept (O733): a sibling posted later, a claim or a landed cost reads this.
            self.weighed_net_kg = compared["net_kg"] if compared else None

        if self.is_opening_balance:
            return self._post_opening(lines)

        if self.purchase_order.is_drop_ship():
            posted = self._post_drop_ship(lines, is_return=is_return)
            keep_due_dates(billed_ahead)
            return posted

        lock_positions(self._shelves((line.order_line, line.warehouse, line.arrived_at()) for line in lines))

        valued = []
        received = {}
        shelf = {}
        price_differences = {}
        for line in lines:
            if line.order_line.work_order_operation_id:
                self._post_outside_step(line, is_return)
                continue
            # Services and non-stocked items must never touch stock levels.
            if not line.order_line.item.track_inventory:
                continue
            # Consignment stock is on the premises and not on the books.
            # It moves, so the quantity is recorded; it is not owned, so
            # no value and no liability are. Booking it would put the
            # vendor's inventory on the company's balance sheet and accrue
            # a bill nobody owes yet.
            if line.warehouse.held_for_id:
                raise ValidationError(
                    f"{line.warehouse} holds {line.warehouse.held_for}'s material. What "
                    "the company buys goes into its own stock."
                )
            # A consignment store holds its own vendor's goods: another vendor's arriving there went in at no value
            # as the store's vendor's, and the order then billed what was never accrued (O612). Asked of a return
            # too, as the same loop serves both.
            if line.warehouse.consignment_vendor_id and \
                    line.warehouse.consignment_vendor_id != self.purchase_order.vendor_id:
                raise ValidationError(
                    f"{line.warehouse} holds {line.warehouse.consignment_vendor}'s stock on consignment. What "
                    f"{self.purchase_order.vendor} sends goes into the company's own stock."
                )
            if is_return:
                # Only what is still on the shelf can go back, as a delivery
                # has always asked. Ten sent back after eight had shipped
                # left the shelf at minus eight, in a warehouse that refuses
                # to go below nothing. Asked under the position lock above.
                check_available(
                    line.order_line.item,
                    line.warehouse if line.warehouse.consignment_vendor_id else line.arrived_at(),
                    line.order_line.item.to_stock_quantity(
                        line.quantity_received, line.order_line.uom),
                    lot=line.lot, action="send back",
                )
            if line.warehouse.consignment_vendor_id:
                self._move_consignment(line, is_return)
                continue
            movement_type = MovementType.ISSUE if is_return else MovementType.RECEIPT
            quantity = -line.quantity_received if is_return else line.quantity_received
            self._freeze_accrual(line)
            # In base currency, at the receipt's rate. Booked at the
            # order's figure as though it were base currency, a euro
            # purchase went on the shelf at the euro number, and the bill
            # — which does convert — cleared a different amount from the
            # accrual than the receipt had put in it, for ever.
            unit_cost = line.accrued_unit_cost
            # Where the goods land. suggest_putaway() existed and nothing
            # called it, so a binned warehouse refused every receipt that
            # did not name a shelf by hand. The answer is written back to
            # the line, because a line that does not record where its
            # goods went cannot send them back from there — which is how
            # auto-put-away silently broke the return to vendor.
            landed_in = plan_putaway(
                line.order_line.item,
                line.arrived_at() if is_return else line.warehouse.first_receipt_step(),
                line.bin,
            )
            if line.bin_id != getattr(landed_in, "pk", None):
                line.bin = landed_in
            # A subcontracted item is worth what the components cost plus
            # what the vendor charged to assemble them. Valuing it at the
            # vendor's charge alone would report a part built from 100 of
            # components as worth the 5 of labour.
            component_cost = component_money = Decimal("0")
            accrued = unit_cost
            if line.order_line.is_subcontract():
                if is_return:
                    # Sending the assemblies back sends their inputs back
                    # too. Reversing only the finished item would destroy
                    # the components, which the vendor still has.
                    component_money = self._restore_components(line)
                else:
                    component_money = self._consume_components(line)
                # The money the components' movements moved, a total; the
                # rate is for reading (O269). Each component's share rounded
                # and multiplied back up, 1,000 sacks came in 2.90 short.
                component_cost = component_money / line.quantity_received
                unit_cost = unit_cost + component_cost
            # Where the goods actually land: the first step of the
            # destination's receipt route, which for most warehouses is
            # the destination itself. A return takes them back off
            # whichever shelf they are really on, so the answer is frozen
            # onto the line.
            landed = (
                line.arrived_at() if is_return
                else line.warehouse.first_receipt_step()
            )
            if not is_return and line.landed_warehouse_id != landed.pk:
                line.landed_warehouse = landed
            item = line.order_line.item
            stock_quantity = item.to_stock_quantity(line.quantity_received, line.order_line.uom)
            if is_return and item.track_inventory:
                from apps.inventory.tracking import refuse_drawing_what_is_promised

                # Not sent back while a backflushed run's creels hold it (O276).
                refuse_drawing_what_is_promised(line.lot, landed, stock_quantity, action="go back to the vendor")
            # What the vendor's goods put into the accrual, to the paisa, as
            # the entry books it (O269): rounded once per line, so the shelf
            # takes the same figure the inventory account does.
            charged = (self._accrual_given_back(line, accrued) if is_return
                       else round_money(line.quantity_received * accrued))
            if item.costing_method == "standard":
                # The standard and nothing else; the rest is price variance.
                money = (-item.cost_of_removing(landed, stock_quantity, lot=line.lot) if is_return
                         else round_money(stock_quantity * (item.standard_cost or Decimal("0"))))
            elif is_return:
                money = None  # what leaving takes, asked below
            else:
                money = charged + component_money
            if is_return and item.track_inventory and item.costing_method != "standard":
                # What leaving takes off the shelf, asked before the
                # movement is written, as every outbound path asks. The
                # ledger is credited at what the goods cost; when the shelf
                # averages something else the difference is a gain or a
                # loss on the price, and booking it keeps the two equal.
                removing = item.cost_of_removing(landed, stock_quantity, lot=line.lot)
                money = -removing
                # Total first (O206): the inventory account moves by what the
                # shelf has moved over this receipt line's returns so far,
                # rounded once, less what the returns before this one booked.
                # Each rounded on its own, six fractional returns of
                # assemblies left the account 0.01 off a shelf back at 0.00.
                line.shelf_change = component_money - removing
                line.shelf_booked = self._booked_so_far(line)
                price_differences[item] = (price_differences.get(item, Decimal("0")) + line.shelf_booked
                                           + charged)
            movement = StockMovement.objects.create(
                item=line.order_line.item,
                warehouse=landed,
                movement_type=movement_type,
                # Both numbers are per order-line unit — the received
                # quantity and the agreed price — so the movement restates
                # them together and the total stays the total.
                uom=line.order_line.uom,
                lot=line.lot,
                bin=landed_in,
                quantity=quantity,
                unit_cost=unit_cost,
                value=money,
                reference=self.reference or self.number,
                occurred_at=timezone.now(),
                booked_on=self.receipt_date,
                notes=(
                    f"{'Return for' if is_return else 'Receipt for'} "
                    f"{self.purchase_order} ({self.number})"
                ),
            )
            line.stock_movement = movement
            super(GoodsReceiptLine, line).save(
                update_fields=[
                    "stock_movement", "bin", "landed_warehouse",
                    "accrued_unit_price", "accrued_unit_cost", "shelf_change", "shelf_booked", "updated_at",
                ]
            )
            # Only the vendor's charge hits the ledger: the component
            # value has merely moved from one item to another inside the
            # same inventory account, so posting it again would double it.
            valued.append((line.order_line.item, charged))
            # Under the standard the inventory account moves by what the shelf moved over the whole line: the
            # assembly in at the standard, its components' money off the subcontract shelf (O322). Booked at
            # the standard alone, components 100, standard 110 and charge 5 moved the shelf +10 and the books
            # +110, with 100 of variance nobody earned; now the books move +10 and the variance is the 5 by
            # which 105 of actual cost falls short of the standard.
            through = component_money if item.costing_method == "standard" else Decimal("0")
            shelf[line.order_line.item] = shelf.get(line.order_line.item, Decimal("0")) + abs(money) - through
            # An item costed at standard books the standard and throws the
            # difference to variance, which needs the quantity in stocking
            # units — the value alone cannot say how many arrived.
            received[line.order_line.item] = received.get(
                line.order_line.item, Decimal("0")
            ) + line.order_line.item.to_stock_quantity(
                line.quantity_received, line.order_line.uom
            )

        self.journal_entry = post_inventory_entry(
            valued,
            date=self.receipt_date,
            reference=self.reference or self.number,
            memo=f"{'Return to vendor for' if is_return else 'Goods received for'} {self.purchase_order}",
            direction="in",
            reverse=is_return,
            quantities=received,
            shelf=shelf,
        )
        if price_differences:
            self.price_difference_entry = self._post_return_price_difference(price_differences)
        if not is_return:
            self._clear_what_was_billed_ahead(lines)

        self.posted = True
        self.posted_at = timezone.now()
        super(GoodsReceipt, self).save(
            update_fields=[
                "number", "receipt_date", "exchange_rate", "posted", "weighed_net_kg",
                "posted_at", "posted_by", "journal_entry", "price_difference_entry", "updated_at",
            ]
        )
        keep_due_dates(billed_ahead)
        if is_return:
            # However the return was made (O653): typed in the admin, 10 held assemblies went back and the Quality
            # Manager's to-do stood with nothing held, since only create_return closed it.
            self.reverses.close_when_nothing_is_held(
                None, f"Sent back to {self.purchase_order.vendor} with {self.number}: nothing on "
                      f"{self.reverses.number} is held any more.")
        # Received and held, the Quality Manager decides (decision 22): a
        # to-do each now, the mail once this commits. Whoever received the
        # goods is not told to decide; `quality_told` says who was.
        held = self.held_assemblies()
        if held:
            from apps.quality.decisions import tell_the_quality_manager

            self.quality_told = tell_the_quality_manager(
                self, f"Decide {self.number}: {len(held)} line(s) of assemblies made from a batch "
                      f"quality holds, from {self.purchase_order.vendor}",
                link=f"/purchasing/goods-in/{self.pk}", barred=self.received_by(),
                body="\n".join(row["why"] for row in held))

    def _post_opening(self, lines):
        """
        Goods received not billed as the books opened (O696), after every check a receipt asks of its order: the
        accrual each line puts in, frozen as any receipt freezes it, credited to GRNI against the opening-balance
        account, so the bill that follows clears it as it clears any receipt (BillLine.accrual). No stock moves:
        the goods are on the shelf as opening stock already, and a second movement would count them twice.
        """
        from apps.accounting.models import BooksOpening

        books = BooksOpening.get()
        grni = Company.get().grni_account
        if books is None or grni is None:
            raise ValidationError("An opening receipt stands against the opening-balance account and GRNI: set the "
                                  "day the books opened and the company's GRNI account first.")
        if self.receipt_date > books.opened_on:
            raise ValidationError(f"{self.receipt_date} is after the day the books opened ({books.opened_on}): goods "
                                  "received since are received in the new books, not brought in.")
        if self.purchase_order.is_drop_ship():
            raise ValidationError(f"{self.purchase_order} is a drop-ship: its goods never stood on a shelf here.")
        total = Decimal("0")
        for line in lines:
            order_line, item = line.order_line, line.order_line.item
            if (item is None or not item.track_inventory or order_line.work_order_operation_id
                    or order_line.is_subcontract() or line.warehouse.consignment_vendor_id
                    or line.warehouse.held_for_id):
                raise ValidationError(f"{order_line.label()}: an opening receipt carries stocked goods bought "
                                      "outright into the company's own stock, which opening stock put on the shelf.")
            self._freeze_accrual(line)
            line.landed_warehouse = line.warehouse
            super(GoodsReceiptLine, line).save(update_fields=[
                "accrued_unit_price", "accrued_unit_cost", "landed_warehouse", "updated_at"])
            # Each line to the paisa, as a receipt books it.
            total += round_money(line.quantity_received * line.accrued_unit_cost)
        if total:
            memo = f"Opening balance: goods received not billed for {self.purchase_order}"[:255]
            # On the day the books opened, as the opening stock that holds the goods is: the receipt keeps the day
            # they came (what the MSMED Act counts from), the entry the day the books took the accrual on.
            entry = JournalEntry.objects.create(date=books.opened_on, reference=(self.reference or self.number)[:64],
                                                memo=memo)
            JournalLine.objects.create(entry=entry, account=books.opening_account, debit=total, description=memo)
            JournalLine.objects.create(entry=entry, account=grni, credit=total, description=memo)
            entry.post()
            self.journal_entry = entry
        self.posted = True
        self.posted_at = timezone.now()
        super(GoodsReceipt, self).save(update_fields=[
            "number", "receipt_date", "exchange_rate", "posted", "posted_at", "posted_by", "journal_entry",
            "weighed_net_kg", "updated_at"])

    def _freeze_accrual(self, line):
        """
        What this line puts into the accrual per unit, in the order's
        currency and in base, written onto the line.

        A return takes back what its receipt line booked, not today's
        price at today's rate: the order may have been re-priced since,
        and either difference would be left in the accrual.
        """
        original = line.reverses_line
        if original is not None and original.accrued_unit_cost is not None:
            line.accrued_unit_price = original.accrued_unit_price
            line.accrued_unit_cost = original.accrued_unit_cost
            return
        rate = self.exchange_rate or Decimal("1")
        # Net of the order line's discount, which is what the goods
        # cost. Accrued at the gross price, a ten per cent discount left
        # its ten per cent in the accrual when the bill cleared the net
        # figure, and the stock stayed overstated by it.
        order_line = line.order_line
        price = order_line.unit_price * (
            Decimal("1") - order_line.discount_percent / Decimal("100")
        )
        line.accrued_unit_price = price.quantize(Decimal("0.000001"))
        line.accrued_unit_cost = (price * rate).quantize(Decimal("0.000001"))

    def _post_outside_step(self, line, is_return):
        """
        A vendor's work on a run, coming back or going back.

        Through the run rather than onto a shelf: there is no item to
        receive, only work done on one that never left work in
        progress. Valued at the agreed price exactly as a stocked
        receipt is, so the bill clears the accrual the same way and any
        difference lands in purchase price variance, not on the run.
        The run's own module does the posting — it is the one place that
        writes work in progress — and this passes it the accrual to
        credit.
        """
        from apps.manufacturing.outside import OutsideMovement

        self._freeze_accrual(line)
        movement = OutsideMovement.objects.create(
            operation=line.order_line.work_order_operation,
            movement_date=self.receipt_date,
            is_return=is_return,
            quantity=line.quantity_received,
            value=round_money(line.quantity_received * line.accrued_unit_cost),
            credit_account=grni_account(),
            reference=self.reference or self.number,
        )
        movement.post()
        line.outside_movement = movement
        super(GoodsReceiptLine, line).save(update_fields=[
            "outside_movement", "accrued_unit_price", "accrued_unit_cost",
            "updated_at",
        ])

    @transaction.atomic
    def _post_drop_ship(self, lines, is_return=False):
        """
        The goods went from the vendor straight to the customer and never
        touched a warehouse.

        So there is no stock movement to make — inventing one would
        create quantity the company never held and then relieve it again
        — and the cost goes straight to cost of sales rather than being
        capitalised and immediately released. The matching sales delivery
        is raised here too, because the customer has been shipped whether
        or not anyone in this company noticed.
        """
        from apps.sales.models import Delivery, DeliveryLine

        # Dr cost of sales / Cr goods received not invoiced. Neither
        # direction post_inventory_entry offers is this one: a drop-ship
        # skips the inventory account entirely, which is the whole point,
        # so the entry is built here rather than bent out of a helper
        # that assumes stock was held.
        memo = (
            f"Drop-ship {'returned' if is_return else 'to customer'} for "
            f"{self.purchase_order}"
        )
        totals = defaultdict(Decimal)
        for line in lines:
            item = line.order_line.item
            if not item.track_inventory:
                continue
            self._freeze_accrual(line)
            super(GoodsReceiptLine, line).save(update_fields=[
                "accrued_unit_price", "accrued_unit_cost", "updated_at",
            ])
            value = line.drop_ship_cost()
            if value:
                totals[cogs_account_for(item)] += value

        if totals:
            accrual = grni_account()
            entry = JournalEntry.objects.create(
                date=self.receipt_date, reference=self.reference or self.number, memo=memo
            )
            for account, value in totals.items():
                JournalLine.objects.create(
                    entry=entry, account=account,
                    debit=Decimal("0") if is_return else value,
                    credit=value if is_return else Decimal("0"),
                    description=memo[:255],
                )
            JournalLine.objects.create(
                entry=entry, account=accrual,
                debit=sum(totals.values()) if is_return else Decimal("0"),
                credit=Decimal("0") if is_return else sum(totals.values()),
                description=memo[:255],
            )
            entry.post()
            self.journal_entry = entry

        sales_lines = [line for line in lines if line.order_line.sales_order_line_id]
        if sales_lines and is_return:
            # The customer sent it back to the vendor, so the sales
            # delivery is reversed on the sales side, where returns belong:
            # by what came back, line by line, off the delivery this
            # receipt made. The whole delivery went back on the first
            # return, so three of ten left the sale reading nothing
            # shipped, and the next return found it reversed and took back
            # nothing at all.
            made_by = self.reverses.number
            taking = defaultdict(dict)
            parts = defaultdict(list)  # each receipt line's (delivery, quantity) it gives back: its cost follows (O845)
            for line in sales_lines:
                remaining = line.quantity_received
                shipped = DeliveryLine.objects.filter(
                    order_line=line.order_line.sales_order_line,
                    delivery__sales_order=self.purchase_order.drop_ship_for,
                    delivery__is_drop_ship=True, delivery__posted=True,
                    delivery__reverses__isnull=True,
                ).select_related("delivery")
                for row in sorted(shipped, key=lambda row: (
                        row.delivery.reference != made_by, -row.delivery_id, -row.pk)):
                    if remaining <= 0:
                        break
                    left = row.quantity_returnable() - taking[row.delivery].get(row, Decimal("0"))
                    if left <= 0:
                        continue
                    taken = min(left, remaining)
                    taking[row.delivery][row] = taking[row.delivery].get(row, Decimal("0")) + taken
                    parts[line].append((row.delivery, taken))
                    remaining -= taken
            cost = _drop_ship_cost_by_delivery(parts)
            for delivery, quantities in taking.items():
                delivery.create_return(credit_invoices=False, quantities=quantities, drop_ship_cost=cost.get(delivery))
        elif sales_lines:
            delivery = Delivery.objects.create(
                sales_order=self.purchase_order.drop_ship_for,
                delivery_date=self.receipt_date,
                reference=self.number,
                is_drop_ship=True,
            )
            for line in sales_lines:
                DeliveryLine.objects.create(
                    delivery=delivery, order_line=line.order_line.sales_order_line,
                    warehouse=line.warehouse, quantity_shipped=line.quantity_received,
                )
            # What this receipt booked to cost of sales for the goods, which a sample's cost moves from (O845): the
            # delivery's own entry books nothing for a drop-ship.
            cost = defaultdict(Decimal)
            for line in sales_lines:
                if line.order_line.item.track_inventory:
                    cost[cogs_account_for(line.order_line.item)] += line.drop_ship_cost()
            delivery.post(drop_ship_cost=dict(cost))

        self.posted = True
        self.posted_at = timezone.now()
        super(GoodsReceipt, self).save(
            update_fields=[
                "number", "receipt_date", "exchange_rate", "posted", "weighed_net_kg",
                "posted_at", "journal_entry", "updated_at",
            ]
        )

    def held_assemblies(self):
        """
        What this receipt brought in that quality holds for what it was
        made from: a subcontractor's assemblies of a batch held since it was
        sent (O135, O148), while they still wait. Kept by batch, until the
        assemblies' batch is inspected itself; kept by none, while any is
        still in quarantine. Worked out each time it is asked: an inspection
        or a clearance answers it, and a stored flag would not hear either.
        """
        from apps.quality.release import why_held

        if not self.posted or self.reverses_id:
            return []
        rows = []
        # Only lines made from components can be held for them: a plain
        # 15-line receipt paid 61 queries at every posting to say nothing
        # (review F7). Then what is still held, at what is still here
        # (review F5): a lot sent back in full, or the part of a bay
        # already conceded, is not waiting for anyone.
        lines = self.lines.filter(order_line__components__isnull=False).distinct().select_related(
            "order_line__item", "order_line__uom", "lot", "receipt", "landed_warehouse", "warehouse")
        for line in lines.order_by("pk"):
            item = line.order_line.item
            sources = held_sources(line)
            if not sources:
                continue
            if line.lot_id is not None:
                if not held_by_quality(item, line.lot):
                    continue
                per = item.to_stock_quantity(Decimal("1"), line.order_line.uom) or Decimal("1")
                still = min(line.quantity_received - line.quantity_returned(), line.lot.on_hand_at(None) / per)
            else:
                still = line.quarantined_quantity()
            if still <= 0:
                continue
            words = " ".join(
                why_held(lot.item, lot, warehouse=self.purchase_order.subcontract_warehouse,
                         action="go into anything more")
                for lot in sources)
            rows.append({
                "line": line.pk, "item": str(item), "lot": line.lot.code if line.lot_id else None,
                "quantity": still, "warehouse": str(line.landed_warehouse or line.warehouse),
                "why": (f"Held: made by {self.purchase_order.vendor} from a batch quality held after it "
                        f"was sent. {words} Nothing issues or ships them until quality decides."),
            })
        return rows

    def quarantined_lines(self):
        # Where the goods are, not where they are going: a route that
        # sends them through inspection puts them in quarantine while the
        # line still names the shelf they are destined for.
        return [line for line in self.lines.all() if line.quarantined_quantity() > 0]

    def awaiting_inspection(self):
        """{receipt_line: quantity} still sitting in quarantine."""
        return {
            line: line.quantity_uninspected()
            for line in self.quarantined_lines()
            if line.quantity_uninspected() > 0
        }

    @serialised("posted", held_first=True)
    def accept(self, warehouse, quantities=None, occurred_at=None, by=None, reason=""):
        """
        Clear inspected goods into a warehouse they can be shipped from.

        A transfer, not a receipt: the goods were already received, owned
        and valued when they arrived. Receiving them again would book the
        purchase twice, which is what happens if quarantine is modelled
        as "not yet received" rather than "not yet cleared".

        Assemblies held in the bay because the batch they were made from is
        held (O135) are a concession when accepted: quality rejected what
        went into them. As a concession on an inspection, it names who
        decides (`by`) and why (`reason`), and whoever received the goods
        does not decide it. Goods held for nothing but inspection clear as
        they always have.
        """
        if not self.posted:
            raise ValidationError("Only a posted receipt has goods to accept.")
        if warehouse.is_quarantine:
            raise ValidationError("Accepting goods into quarantine clears nothing.")
        occurred_at = occurred_at or timezone.now()

        selected = self._inspection_selection(quantities)
        # Accepted is cleared: a batch quality holds (rejected, held for
        # rework, awaiting its decision, recalled) does not go onto a shelf
        # it can be picked from as accepted (O123). The gate says why; the
        # batch goes back to the vendor (reject), or quality decides it first.
        from apps.quality.release import why_held

        # The batches held first, in key order, then asked: an inspection
        # rejecting one takes the same row before it posts (Inspection.post),
        # so the two are one after the other and never both on what each
        # read before the other wrote.
        lock_rows(*{line.lot_id: line.lot for line, _quantity in selected if line.lot_id}.values(),
                  refresh=False)
        for line, _quantity in selected:
            if line.lot_id is not None and held_by_quality(line.order_line.item, line.lot):
                said = why_held(line.order_line.item, line.lot, warehouse=warehouse,
                                action="be cleared onto a shelf")
                raise ValidationError(
                    f"{said} Send it back to the vendor (reject), or the Quality Manager decides it "
                    "first; then it can be accepted.")
        reason = str(reason or "").strip()
        conceded = sorted({lot.code for line, _quantity in selected if line.lot_id is None
                           for lot in held_sources(line)})
        if conceded:
            if by is None or not reason:
                raise ValidationError(
                    f"These assemblies are held because {', '.join(conceded)}, which they were made "
                    "from, is held by quality. Accepting them is a concession: it needs the name of "
                    "whoever decides it and a reason."
                )
            check_not_raised_by(by, self.received_by(), self)
            # The Quality Manager's, as any decision on a batch quality
            # rejected is (decision 22), not every holder of the receipt
            # inspection's right.
            if not by.has_perm("quality.decide_inspection"):
                raise ValidationError(
                    f"Accepting assemblies made from {', '.join(conceded)}, which quality holds, is the "
                    f"Quality Manager's decision; {by.get_username()} may not take it.")
        limit = ReceiptInspection._meta.get_field("note").max_length
        if len(reason) > limit:
            raise ValidationError(f"Say why in {limit} characters or fewer; this is {len(reason)}.")
        lock_positions(
            pair
            for line, _quantity in selected
            for pair in (
                (line.order_line.item, line.inspection_step()),
                (line.order_line.item, warehouse),
            )
        )
        moved = []
        for line, quantity in selected:
            item = line.order_line.item
            # Out of the place they wait to be looked at, which on a
            # routed receipt is the inspection step and not the shelf the
            # line names: forty cleared from an empty stock room left the
            # forty in inspection and the stock room at nothing.
            source = line.inspection_step()
            # In stocking units, priced as every outbound path is: the
            # total this batch's withdrawal takes off, not a rate for the
            # document quantity. Three cases priced as three eaches put
            # 840 back of the 960 taken, and specific identification
            # could not be cleared at all without its batch.
            moving = item.to_stock_quantity(quantity, line.order_line.uom)
            check_available(item, source, moving, lot=line.lot, action="clear")
            _out, into = move_stock(
                item, source, warehouse, moving, lot=line.lot,
                from_bin=line.bin_at(source),
                # Somewhere on the shelf it clears to, as a receipt chooses.
                to_bin=plan_putaway(item, warehouse),
                reference=self.number, occurred_at=occurred_at,
                notes=f"Accepted from inspection on {self.number}",
            )
            ReceiptInspection.objects.create(
                receipt_line=line, quantity=quantity, accepted=True,
                inspected_on=to_date(occurred_at), warehouse=warehouse, movement=into,
                decided_by=by, note=reason,
            )
            moved.append((item, quantity))
        if conceded:
            self.close_when_nothing_is_held(by, f"Accepted on concession by {by.get_username()}: {reason}")
        return moved

    def _refuse_sending_back_another_batch(self, lines):
        """
        O648. Each line of a return sends back the batch its goods came in as on the receipt it returns, or a
        batch re-made from that one since, followed as far as re-batching took it: the batch of the line it
        names, or, naming none, of any line of that receipt on its order line. create_return copies the line's
        batch; a return typed in moved its own, so 4 of PL-2 went back under PL-1's line, PL-1 kept all 10 on
        the shelf while its line said 6 were left, and the vendor's record said PL-1 went back. A re-made batch
        is the same goods under a new code: L-1 re-sorted into L-2 and L-3 goes back as L-3.
        """
        from apps.manufacturing.rebatch import followed

        def remade(lot):
            return [None] if lot is None else followed(lot)

        def said(lot):
            if lot is None:
                return "no batch"
            since = [batch.code for batch in remade(lot)[1:]]
            return f"batch {lot.code}" + (f", re-made since as {', '.join(since)}" if since else "")

        came = defaultdict(list)
        for line in self.reverses.lines.select_related("lot").order_by("pk"):
            came[line.order_line_id].append(line.lot)
        for line in lines:
            sources = [line.reverses_line.lot] if line.reverses_line_id else came[line.order_line_id]
            sources = list(dict.fromkeys(sources))
            if line.lot_id not in {batch.pk if batch else None for lot in sources for batch in remade(lot)}:
                raise ValidationError(
                    f"{line.order_line.label()} came in on {self.reverses.number} as "
                    f"{' and '.join(said(lot) for lot in sources)}; this return sends back "
                    f"{f'batch {line.lot.code}' if line.lot else 'no batch'}.")

    def close_when_nothing_is_held(self, by, outcome):
        """
        Close the Quality Manager's to-dos on this receipt once nothing on it
        is held any more (review F4): accepted, sent back, or released by
        quality, whichever happened last. Returns how many closed.
        """
        if self.held_assemblies():
            return 0
        from apps.quality.decisions import close_to_dos

        return close_to_dos(self, by, outcome)

    @serialised("posted", held_first=True)
    def reject(self, quantities=None, note="", debit_bills=True, post_notes=True, on_date=None):
        """
        Send failed goods back to the vendor.

        Recorded as an inspection *and* a return, because those are two
        facts: that the goods failed, which is vendor performance, and
        that they left, which is stock and money.
        """
        if not self.posted:
            raise ValidationError("Only a posted receipt has goods to reject.")
        selected = self._inspection_selection(quantities)
        for line, quantity in selected:
            ReceiptInspection.objects.create(
                receipt_line=line, quantity=quantity, accepted=False,
                inspected_on=timezone.localdate(), note=note,
            )
        return self.create_return(
            quantities={line: quantity for line, quantity in selected},
            debit_bills=debit_bills, from_inspection=True, post_notes=post_notes, on_date=on_date,
        )

    def _inspection_selection(self, quantities):
        if quantities is None:
            selected = [
                (line, line.quantity_uninspected()) for line in self.quarantined_lines()
            ]
            selected = [(line, quantity) for line, quantity in selected if quantity > 0]
        else:
            selected = [(line, Decimal(quantity)) for line, quantity in quantities.items()
                        if Decimal(quantity) > 0]
            for line, quantity in selected:
                if line.receipt_id != self.pk:
                    raise ValidationError("That line belongs to a different receipt.")
                if quantity > line.quantity_uninspected():
                    raise ValidationError(
                        f"Only {line.quantity_uninspected()} of {line.order_line.item} is "
                        f"awaiting inspection; cannot decide {quantity}."
                    )
        if not selected:
            raise ValidationError("There is nothing awaiting inspection on this receipt.")
        return selected

    def _move_consignment(self, line, is_return):
        quantity = -line.quantity_received if is_return else line.quantity_received
        StockMovement.objects.create(
            item=line.order_line.item, warehouse=line.warehouse,
            movement_type=MovementType.ISSUE if is_return else MovementType.RECEIPT,
            uom=line.order_line.uom, lot=line.lot, bin=line.bin, quantity=quantity,
            unit_cost=Decimal("0"), value=Decimal("0"),
            reference=self.reference or self.number,
            occurred_at=timezone.now(),
            booked_on=self.receipt_date,
            notes=(
                f"{'Consignment returned' if is_return else 'Consignment delivered'} "
                f"for {self.purchase_order}"
            ),
        )

    def _restore_components(self, line):
        """
        Put the components back where they were when a return reverses
        a subcontract receipt, and return what they put back, a total.

        At what they were consumed at, which the receipt recorded: putting
        them back at whatever they average today restored a different
        value from the one that went into the assembly (CLAUDE.md,
        mistake 4).
        """
        order = self.purchase_order
        warehouse = order.subcontract_warehouse
        original = line.reverses_line
        # What of the original line came back before this line: posted
        # returns, and this return's own lines already put back (post()
        # walks them in key order).
        earlier = [
            back for back in GoodsReceiptLine.objects.filter(reverses_line=original).exclude(
                pk=line.pk).select_related("receipt")
            if back.receipt.posted or (back.receipt_id == self.pk and back.pk < line.pk)
        ] if original is not None else []
        left = (original.quantity_received - sum((back.quantity_received for back in earlier), Decimal("0"))
                if original is not None else line.quantity_received)
        restored = Decimal("0")
        legacy = None
        for component in line.order_line.components.select_related("item"):
            if not component.item.track_inventory:
                continue
            consumed = StockMovement.objects.filter(
                item=component.item, warehouse=warehouse,
                movement_type=MovementType.ISSUE,
                reference=self.reverses.number,
                notes__startswith="Consumed by subcontractor",
            )
            # Each batch the line consumed, as its consumption named it; a
            # receipt from before then wrote one movement, found as it was.
            taken = list(consumed.filter(
                notes=_consumed_note(self.reverses, original)).order_by("id")) if original else []
            if not taken:
                taken = [movement for movement in [consumed.first()] if movement is not None]
            if taken:
                # Each batch what it gave less what it has had back, shared
                # in proportion to that: total first, divide last. Each
                # return's share rounded on its own gave F-2 back 2.01 of
                # the 2 it gave, three returns of one (O149); the last
                # return now puts back exactly what is left.
                # A return from before this wrote no line on its rows; found as it was.
                put_back = StockMovement.objects.filter(
                    item=component.item, warehouse=warehouse, movement_type=MovementType.RECEIPT,
                    notes__in=[note for back in earlier for note in (
                        _returned_note(back.receipt, back), f"Components returned with {back.receipt.number}")],
                )
                remaining = []
                for movement in taken:
                    had = put_back.filter(lot=movement.lot, bin=movement.bin).aggregate(
                        total=models.Sum("quantity"))["total"] or Decimal("0")
                    remaining.append(-movement.quantity - had)
                owed = sum(remaining, Decimal("0"))
                total = owed if line.quantity_received >= left else round_money(
                    owed * line.quantity_received / left)
                rows = [(movement.lot, movement.bin, quantity, movement.unit_cost or Decimal("0"),
                         _share_put_back(movement, put_back, quantity))
                        for movement, quantity in zip(taken, _apportion(remaining, total))]
            else:
                # A receipt from before consumption was recorded this way (O253). What went in is
                # still on record: the assembly's own receipt movement, less the vendor's charge
                # (O325). Put back at the last arrival rate instead, frames that arrived at 5 then 8
                # came home at 8 and booked 2,999 of price variance nobody paid.
                quantity = round_money(component.quantity_per * line.quantity_received)
                if legacy is None:
                    legacy = self._legacy_consumption(line, original, warehouse, left)
                if component.pk in legacy:
                    money = legacy[component.pk]
                    cost = (money / quantity).quantize(Decimal("0.00000001")) if quantity else Decimal("0")
                else:
                    # Nothing to read it from (a standard-costed receipt whose entry cannot say,
                    # _standard_went_in): what the component last came in at there, rounded once.
                    cost = _last_arrival_rate(component.item, warehouse) or _average_with_its_places(
                        component.item, warehouse) or (
                        _average_with_its_places(component.item, None)
                    ) or (component.item.standard_cost or Decimal("0"))
                    money = round_money(quantity * cost)
                rows = [(None, None, quantity, cost, money)]
            for lot, storage_bin, quantity, cost, money in rows:
                if quantity <= 0:
                    continue
                StockMovement.objects.create(
                    item=component.item, warehouse=warehouse,
                    movement_type=MovementType.RECEIPT, uom=component.item.uom,
                    lot=lot, bin=storage_bin, quantity=quantity, unit_cost=cost,
                    value=money,
                    reference=self.number,
                    occurred_at=timezone.now(),
                    booked_on=self.receipt_date,
                    notes=_returned_note(self, line),
                )
                restored += money
        return restored

    def _legacy_consumption(self, line, original, warehouse, left):
        """
        {component pk: money this return line puts back} for the components whose consumption the original
        receipt did not record (O325). What they took together is the assembly's receipt movement less the
        vendor's charge, less what the recorded components took; shared between them by what they last came
        in at (their need at the last arrival rate), total first, the last taking the rest; and of each
        share, this return's part of what is still out, so the last return puts back exactly what is left.
        Empty when the receipt cannot say (no original line; a standard-costed assembly whose receipt's
        entry cannot say, _standard_went_in).
        """
        movement = getattr(original, "stock_movement", None)
        if movement is None:
            return {}
        charge = round_money(original.quantity_received * original.accrued_unit_cost)
        if original.order_line.item.costing_method == "standard":
            # The shelf took the standard; what went in is that and the variance the receipt booked (O349).
            went_in = self._standard_went_in(original, movement)
            if went_in is None:
                return {}
            pool = went_in - charge
        else:
            pool = movement.value - charge
        legacy, weights = [], []
        for component in original.order_line.components.select_related("item"):
            if not component.item.track_inventory:
                continue
            recorded = StockMovement.objects.filter(
                item=component.item, warehouse=warehouse, movement_type=MovementType.ISSUE,
                reference=self.reverses.number, notes=_consumed_note(self.reverses, original))
            if recorded.exists():
                pool += sum((m.value for m in recorded), Decimal("0"))
                continue
            need = component.quantity_per * original.quantity_received
            legacy.append(component)
            weights.append(need * _last_arrival_rate(component.item, warehouse, before=movement))
        if not legacy or pool <= 0 or sum(weights, Decimal("0")) <= 0:
            return {}
        base, shares, given, running = sum(weights, Decimal("0")), {}, Decimal("0"), Decimal("0")
        for index, (component, weight) in enumerate(zip(legacy, weights)):
            running += weight
            through = pool if index == len(legacy) - 1 else round_money(pool * running / base)
            shares[component.pk] = through - given
            given = through
        whole = original.quantity_received
        back_before = whole - left

        def part(share, quantity):
            return share if quantity >= whole else round_money(share * quantity / whole)

        return {pk: part(share, back_before + line.quantity_received) - part(share, back_before)
                for pk, share in shares.items()}

    def _standard_went_in(self, original, movement):
        """
        What went into a standard-costed assembly's receipt line: the standard its shelf took and the price
        variance its receipt's entry booked, read off that entry (O349). Under the standard the entry books
        Dr inventory (the standard less the components' money, O322) and Cr the accrual (the vendor's
        charge), the rest to variance, so the standard plus that variance is the charge and the components.
        The variance is the entry's lines that are neither stock nor the accrual (not an asset, not a
        liability). The entry posts one figure an item, so it says this only when the original is the
        receipt's one standard-costed line; otherwise None, and the components come back at the rate they
        last came in at, as before. A receipt from before O322 booked the standard alone, which reads as
        nothing gone in, and keeps that fallback too.

        Put back at the last arrival rate, 7 frames consumed at their average (25.62 of 39.67 with the
        motors) came back at 4.1119 and left 3.17 of price variance nobody paid; average and FIFO, which
        read what went in off the assembly's own movement, netted to 0.
        """
        receipt = original.receipt
        entry = receipt.journal_entry
        standard = [line for line in receipt.lines.select_related("order_line__item")
                    if line.order_line.item.costing_method == "standard"]
        if entry is None or [line.pk for line in standard] != [original.pk]:
            return None
        variance = sum((line.debit - line.credit for line in entry.lines.select_related("account")
                        if line.account.account_type not in (AccountType.ASSET, AccountType.LIABILITY)),
                       Decimal("0"))
        went_in = movement.value + variance
        return went_in if went_in > round_money(original.quantity_received * original.accrued_unit_cost) else None

    def _sent_on_the_order(self, item, warehouse):
        """
        {lot pk: quantity} of `item` sent to the subcontractor on this
        receipt's order and not yet used by it: what went out under the
        order's number, less what its receipts consumed (this one's earlier
        lines too), plus what its returns put back. Consumed first, so each
        order's assemblies are made from its own batches (see `allocate`).
        """
        order = self.purchase_order
        numbers = [*GoodsReceipt.objects.filter(purchase_order=order, posted=True).exclude(
            pk=self.pk).values_list("number", flat=True), self.number]
        rows = StockMovement.objects.filter(item=item, warehouse=warehouse, lot__isnull=False).filter(
            Q(movement_type__in=[MovementType.TRANSFER_IN, MovementType.TRANSFER_OUT], reference=order.number)
            | Q(movement_type=MovementType.ISSUE, reference__in=numbers,
                notes__startswith="Consumed by subcontractor")
            | Q(movement_type=MovementType.RECEIPT, reference__in=numbers,
                notes__startswith="Components returned with")
        ).values("lot").annotate(total=models.Sum("quantity"))
        return {row["lot"]: row["total"] for row in rows if row["total"] > 0}

    def _consume_components(self, line):
        """
        Take the components the subcontractor used out of their warehouse,
        and return what they cost, a total: the money their movements took.
        """
        order = self.purchase_order
        if order.subcontract_warehouse_id is None:
            raise ValidationError(
                f"{order} has subcontracted lines but no subcontract warehouse; the "
                "components have nowhere to be consumed from."
            )
        warehouse = order.subcontract_warehouse
        consumed = Decimal("0")
        planned = []
        for component in line.order_line.components.select_related("item"):
            if not component.item.track_inventory:
                continue
            used = round_money(component.quantity_per * line.quantity_received)
            on_hand = component.item.on_hand_at(warehouse)
            if used > on_hand:
                raise ValidationError(
                    f"The subcontractor is short {used - on_hand} of {component.item}; "
                    "issue the components before receiving the finished item."
                )
            if used <= 0:
                continue
            # Batch by batch, as they were sent and as a delivery picks:
            # the soonest to expire at the subcontractor's that the release
            # gate lets go. Expiry is no bar here: what the vendor used it
            # used before this receipt says so. Nor is a batch quality held
            # after it was sent: it is consumed where it lies and the
            # assemblies take its hold (O135, O148). The receipt refused,
            # with no way out short of moving the batch.
            planned.append((component, plan_issue(
                component.item, warehouse, used, on_date=self.receipt_date, allow_expired=True,
                holds_let_through=held_by_quality,
                preferring=self._sent_on_the_order(component.item, warehouse))))
        held = sorted({lot.code for component, plan in planned for lot, _bin, _part in plan
                       if held_by_quality(component.item, lot)})
        landed = line.warehouse.first_receipt_step()
        if held and line.lot_id is None and not landed.is_quarantine:
            # Kept by batch, the assemblies carry the hold through their
            # lineage (assembled_from). Kept by none, only the place can.
            raise ValidationError(
                f"{line.order_line.item} is made from {', '.join(held)}, which quality has held "
                f"since it went to {warehouse}. {line.order_line.item} is not kept by batch, so "
                f"nothing at {landed} would carry that hold: receive them into a quarantine "
                "warehouse, where nothing draws on them until quality decides."
            )
        if held and line.lot_id is not None:
            from apps.quality.release import latest_inspection

            # The lineage holds a lot only while it stands on no inspection
            # of its own (release_status). Five made from F-1 joined A-1,
            # passed on 15 January before F-1 was rejected, and read as
            # released: the lot's own pass spoke for assemblies it never saw.
            standing = latest_inspection(line.lot)
            if standing is not None:
                raise ValidationError(
                    f"{line.lot} stands on its own inspection ({standing.number}, "
                    f"{standing.inspected_on}). These {line.order_line.item} are made from "
                    f"{', '.join(held)}, which quality holds, and in {line.lot} they would be read "
                    "by that inspection, not held: receive them into a lot of their own."
                )
        for component, plan in planned:
            for lot, storage_bin, part in plan:
                # What the replay will take off, exactly: the rule every
                # outbound path follows (inventory/costing.py), asked of each
                # batch as the one before it is written.
                from apps.inventory.tracking import refuse_drawing_what_is_promised

                refuse_drawing_what_is_promised(lot, warehouse, part, action="be consumed")  # O276
                taking = component.item.cost_of_removing(warehouse, part, lot=lot)
                cost = (taking / part).quantize(Decimal("0.00000001"))
                StockMovement.objects.create(
                    item=component.item, warehouse=warehouse,
                    movement_type=MovementType.ISSUE, uom=component.item.uom,
                    lot=lot, bin=storage_bin, quantity=-part, unit_cost=cost,
                    value=-taking, reference=self.number,
                    occurred_at=timezone.now(),
                    booked_on=self.receipt_date,
                    notes=_consumed_note(self, line),
                )
                consumed += taking
        return consumed

    def _accrual_given_back(self, line, per_unit):
        """
        What a return takes back off the accrual, total first (R6): what its
        receipt line still has there before the return, rounded, less what it
        has after, rounded. Rounded on its own, 1.4 of 7 at 9.8475 took 13.79
        while the 5.6 left cleared 55.15, and GRNI kept a paisa of 68.93.
        """
        original = line.reverses_line
        if original is None:
            return line.quantity_received * per_unit
        earlier = GoodsReceiptLine.objects.filter(reverses_line=original).filter(
            Q(receipt__posted=True) | Q(receipt=self, pk__lt=line.pk)).exclude(pk=line.pk)
        left = original.quantity_received - sum((row.quantity_received for row in earlier), Decimal("0"))
        return round_money(per_unit * left) - round_money(per_unit * (left - line.quantity_received))

    def _clear_what_was_billed_ahead(self, lines):
        """
        Goods arriving that bills already paid for clear GRNI at what those
        bills debited for them, and the difference from what this receipt
        credits is exchange (R5: EUR 10 @ 5 billed at 95, 4,750, received at
        92, 4,600: GRNI kept 150), or, in one currency, the paisa the parts
        rounded to. Each side as it booked it: the bills' units by their
        place among the order line's units (BillLine.accrual), this receipt's
        at its own rate.
        """
        rows = defaultdict(Decimal)
        for line in lines:
            order_line = line.order_line
            if not order_line.item.track_inventory or line.accrued_unit_cost is None:
                continue
            # What came in before this receipt, which is not posted yet.
            before = sum((quantity for quantity, _price, _cost in order_line.accrual_layers()), Decimal("0"))
            billed = BillLine.objects.filter(order_line=order_line, bill__posted=True, bill__debits__isnull=True,
                                             ).select_related("bill").order_by("bill__posted_at", "bill_id", "id")
            unit = order_line.unit_price * (Decimal("1") - order_line.discount_percent / Decimal("100"))
            low, high = before, before + line.quantity_received
            at, cleared, ahead, foreign = Decimal("0"), Decimal("0"), Decimal("0"), False
            for bill_line in billed:
                start, at = at, at + bill_line.quantity
                lo, hi = max(start, low), min(at, high)
                if hi <= lo:
                    continue
                rate = bill_line.bill.exchange_rate or Decimal("1")
                foreign = foreign or rate != (self.exchange_rate or Decimal("1"))
                cleared += round_money(unit * rate * hi) - round_money(unit * rate * lo)
                ahead += hi - lo
            if not ahead:
                continue
            difference = cleared - round_money(line.accrued_unit_cost * ahead)
            if difference:
                rows[("fx" if foreign else "ppv", difference > 0)] += difference
        if not rows:
            return None
        company = Company.get()
        entry = JournalEntry.objects.create(date=self.receipt_date, reference=self.reference or self.number,
                                            memo=f"Goods billed ahead received on {self.number}")
        grni = grni_account()
        for (kind, loss), amount in rows.items():
            account = (company.purchase_price_variance_account if kind == "ppv"
                       else company.fx_loss_account if loss else company.fx_gain_account)
            if account is None:
                raise ValidationError(f"{self.number} receives goods billed ahead at {amount} other than it "
                                      f"books them, and the company has no {'price variance' if kind == 'ppv' else 'exchange'} "
                                      "account configured to put it in.")
            JournalLine.objects.create(entry=entry, account=account, description=entry.memo,
                                       debit=amount if amount > 0 else Decimal("0"),
                                       credit=-amount if amount < 0 else Decimal("0"))
            JournalLine.objects.create(entry=entry, account=grni, description=entry.memo,
                                       debit=-amount if amount < 0 else Decimal("0"),
                                       credit=amount if amount > 0 else Decimal("0"))
        entry.post()
        return entry

    def _booked_so_far(self, line):
        """
        What a return line books to the inventory account: what the shelf
        has moved over the returns of its receipt line, this one included,
        rounded once, less what the earlier ones booked. `line.shelf_change`
        is this line's, exact.
        """
        earlier = GoodsReceiptLine.objects.none()
        if line.reverses_line_id:
            earlier = GoodsReceiptLine.objects.filter(
                reverses_line_id=line.reverses_line_id, shelf_change__isnull=False, shelf_booked__isnull=False,
            ).filter(Q(receipt__posted=True) | Q(receipt=self, pk__lt=line.pk)).exclude(pk=line.pk)
        # From the receipt itself, which put its goods on the shelf exactly and
        # on the account rounded: started from the first return, a return of
        # 1.85 of 9.25 rounded on its own, and the account and shelf parted by
        # a paisa that the receipt and its return each held half of.
        original = line.reverses_line
        start = (original.quantity_received * original.accrued_unit_cost
                 if original is not None and original.accrued_unit_cost is not None else Decimal("0"))
        moved = start + sum((row.shelf_change for row in earlier), Decimal("0")) + line.shelf_change
        booked = round_money(start) + sum((row.shelf_booked for row in earlier), Decimal("0"))
        return round_money(moved) - booked

    def _bill_lines_that_paid_for(self, line):
        """
        The bill lines that paid for what a return line sends back, those
        that billed the returned receipt's own goods first (O94), then the
        rest oldest first, as (bill line, what it holds of the receipt). Which bills hold a receipt's goods is replayed in
        posting order, net of what went back before each bill
        (receipts_billed_by): bills clear receipts in the order they were
        received, each bill after those posted before it. Oldest bill first,
        three sent back from a second receipt billed dearer were debited at
        the first bill's price: 15.00 for 16.20. Counted gross, a return
        posted before the bills shifted every later range, and a return of
        the second receipt found the first bill (O211).
        """
        bill_lines = list(BillLine.objects.filter(
            order_line=line.order_line, bill__posted=True, bill__debits__isnull=True,
        ).select_related("bill").order_by("bill__posted_at", "bill_id", "id"))
        original = line.reverses_line
        if original is None:
            return [(row, None) for row in sorted(bill_lines, key=lambda row: (row.bill.bill_date, row.bill_id))]
        # Only the bills that hold the receipt's goods, each for what it holds of them. Goods that no
        # bill has billed go back off GRNI alone (the return's own entry): falling to the oldest bill,
        # 4 returned unbilled were debited on a bill for other goods, and GRNI kept 20.00 for ever
        # (review F2).
        holding = receipts_billed_by(line.order_line, excluding=self).get(original.pk, {})
        return [(row, holding[row.pk]) for row in bill_lines if holding.get(row.pk, Decimal("0")) > 0]

    def _debit_returned_goods(self, post=True):
        """
        Debit the bills that paid for the returned goods.

        A receipt's quantities may have been spread over several bills, so
        the returned quantity is allocated oldest-bill-first and one debit
        note is raised per affected bill — the mirror of how a customer
        return credits its invoices.

        Without this, sending goods back reversed the stock and left the
        company still owing the vendor for them until somebody separately
        remembered.
        """
        allocations = defaultdict(dict)
        # What each return line took out of the accrual, per bill line
        # it lands on, so the debit note puts back exactly that — at the
        # returned receipt's price and rate, not at the average the bill
        # line cleared across several receipts.
        returned = defaultdict(dict)
        for line in self.lines.all():
            remaining = line.quantity_received
            for bill_line, held in self._bill_lines_that_paid_for(line):
                if remaining <= 0:
                    break
                available = bill_line.quantity_debitable()
                if held is not None:
                    available = min(available, held)
                if available <= 0:
                    continue
                taken = min(available, remaining)
                if nothing_left_to_give_back(bill_line.bill, "debits", "bill"):
                    # Debited in full already, a goodwill debit of the whole: the goods go back and debit
                    # nothing more (O366, the sales mirror). Still its goods, so no later bill is debited.
                    remaining -= taken
                    continue
                per_bill = allocations[bill_line.bill]
                per_bill[bill_line] = per_bill.get(bill_line, Decimal("0")) + taken
                if line.accrued_unit_cost is not None:
                    doc, base = returned[bill_line.bill].get(
                        bill_line, (Decimal("0"), Decimal("0"))
                    )
                    returned[bill_line.bill][bill_line] = (
                        doc + taken * line.accrued_unit_price,
                        base + taken * line.accrued_unit_cost,
                    )
                remaining -= taken

        # Every bill before the first note, in key order (O169, the sales mirror).
        lock_rows(*allocations, refresh=False)
        return [
            # After a goodwill debit of part, the goods go back and their note debits their share of what is left
            # (O448, the sales mirror).
            bill.create_debit_note(
                memo=f"Goods returned on {self.number}", quantities=quantities, after_goodwill=True,
                accruals=returned.get(bill, {}),
                # On the day the goods went back, or the bill's when it is dated after them.
                on_date=max(to_date(self.receipt_date), to_date(bill.bill_date)), post=post,
            )
            for bill, quantities in sorted(allocations.items(), key=lambda pair: pair[0].pk)
        ]

    @transaction.atomic
    def _post_return_price_difference(self, differences):
        """
        Inventory and the price variance account, for what the vendor is
        owed back less what the shelf gave up. Written here rather than
        through post_inventory_entry, which knows a receipt's GRNI and
        inventory and has no argument meaning "the shelf and the price
        disagree on a return" (CLAUDE.md, mistake 6).
        """
        rows = {}
        for item, difference in differences.items():
            amount = round_money(difference)
            if amount:
                account = inventory_account_for(item)
                rows[account] = rows.get(account, Decimal("0")) + amount
        rows = {account: amount for account, amount in rows.items() if amount}
        if not rows:
            return None
        variance = Company.get().purchase_price_variance_account
        if variance is None:
            raise ValidationError(
                "These goods go back at a price other than what the shelf holds them at, "
                "and the company has no purchase price variance account to take the "
                "difference. Set one, then post the return.")
        memo = f"Price difference returning goods to vendor for {self.purchase_order}"
        entry = JournalEntry.objects.create(date=self.receipt_date,
                                            reference=self.reference or self.number, memo=memo)
        for account, amount in rows.items():
            # Credited at cost, the shelf gave up less: inventory is put
            # back and the vendor's refund is a gain. The other way round,
            # a loss.
            gain, loss = (amount, Decimal("0")) if amount > 0 else (Decimal("0"), -amount)
            JournalLine.objects.create(entry=entry, account=account, debit=gain, credit=loss,
                                       description=memo[:255])
            JournalLine.objects.create(entry=entry, account=variance, debit=loss, credit=gain,
                                       description=memo[:255])
        entry.post()
        return entry

    def _shelves(self, rows):
        """
        Every shelf a receipt touches, for lock_positions, from [(order line, warehouse, where the goods arrive or
        leave)]. Subcontract lines read the components before consuming them, a receipt into a routed warehouse
        lands somewhere other than the line names, and a return takes the goods off the step they are on. One list,
        so that create_return holds before it reads the batches there exactly what post() holds after (O650).
        """
        return [pair for order_line, warehouse, place in rows for pair in (
            (order_line.item, warehouse),
            (order_line.item, warehouse.first_receipt_step()),
            (order_line.item, place),
            *((component.item, self.purchase_order.subcontract_warehouse)
              for component in order_line.components.all()),
        )]

    def locked_before_returning(self):
        """
        Its order and every order of each bill that billed its lines, in key order, then the
        customer's order a drop-ship delivered to: a return debits those bills, each debit note
        holds all of its bill's orders before the bill, and a drop-ship's return reverses the
        delivery on the customer's order. The sales mirror's deadlock (O169).
        """
        from apps.sales.models import SalesOrder

        billed = Bill.objects.filter(posted=True, debits__isnull=True,
                                     lines__order_line__in=self.lines.values("order_line"))
        orders = list(PurchaseOrder.objects.filter(
            Q(pk=self.purchase_order_id) | Q(pk__in=billed.values("purchase_order"))
            | Q(pk__in=BillLine.objects.filter(bill__in=billed).values("order_line__order"))
        ).order_by("pk"))
        sold = sorted({order.drop_ship_for_id for order in orders if order.drop_ship_for_id})
        return orders + [SalesOrder(pk=pk) for pk in sold]

    @serialised("posted", held_first="locked_before_returning")
    @takes_back
    def create_return(self, quantities=None, debit_bills=True, from_inspection=False, post_notes=True,
                      on_date=None, also_holding=()):
        """
        Send goods back. By default all of them; pass `quantities` as
        {receipt_line: quantity} to send back part, which is what a
        partial fault actually looks like. `also_holding`: more (item, warehouse) positions the caller moves stock
        at once with the return, held with the return's own shelves in the one lock order: put_back_on_consignment's
        vendor bay (O828).

        Whole-receipt-only was the last place a correction could not be
        partial. Returning ten units to send back three, then re-receiving
        seven, loses the receipt date on the seven and books three stock
        movements where one belongs.

        Off the places the goods are, a return line each: what failed
        inspection from the inspection step (`from_inspection`), anything
        else the earliest place first.
        """
        if not self.posted:
            raise ValidationError("Only a posted goods receipt can be returned.")
        if self.reverses_id:
            raise ValidationError("Cannot return a return.")

        if quantities is None:
            selected = [(line, line.quantity_returnable()) for line in self.lines.all()]
            selected = [(line, quantity) for line, quantity in selected if quantity > 0]
        else:
            selected = [(line, Decimal(quantity)) for line, quantity in quantities.items()
                        if Decimal(quantity) > 0]
            for line, quantity in selected:
                if line.receipt_id != self.pk:
                    raise ValidationError("That line belongs to a different receipt.")
                if quantity > line.quantity_returnable():
                    raise ValidationError(
                        f"Only {line.quantity_returnable()} of {line.order_line.item} is "
                        f"left to return; cannot return {quantity}."
                    )
        if not selected:
            raise ValidationError("There is nothing left on this receipt to return.")

        if debit_bills:
            # The bills it debits and the prepayments they drew, then their lines the notes give
            # back, before the goods go back: the stock is taken last (O182).
            billed = Bill.objects.filter(posted=True, debits__isnull=True,
                                         lines__order_line__in=self.lines.values("order_line")).distinct()
            hold_with_what_they_draw(billed.order_by("pk"))
            lock_rows(*BillLine.objects.filter(bill__in=billed, order_line__in=self.lines.values("order_line"))
                      .order_by("pk"), refresh=False)
        # Off the shelves the goods are actually on. A routed receipt
        # leaves them in the bay or in inspection while the line still
        # names the shelf they were destined for, and part of them may
        # have been put away: all forty taken from the bay with
        # twenty-five already in the stock room left the bay at minus
        # twenty-five and the stock room holding goods sent back.
        planned = [(line, [(line.inspection_step() or line.arrived_at(), quantity)] if from_inspection
                    else line.split_by_position(quantity)) for line, quantity in selected]
        # Held before the batches there are read (O650), the shelves post() holds; two returns at once read
        # each other's L-2 otherwise. A drop-ship's goods were never on a shelf of ours, and post() holds none.
        shelved = not self.purchase_order.is_drop_ship()
        if shelved or also_holding:
            lock_positions([*(self._shelves((line.order_line, line.warehouse, place)
                                            for line, parts in planned for place, _part in parts) if shelved else ()),
                            *also_holding])

        return_receipt = GoodsReceipt.objects.create(
            purchase_order=self.purchase_order,
            # The day the goods went back (`on_date`), never before they came nor on a day to come; its
            # debit notes are dated on it too (_debit_returned_goods).
            receipt_date=correction_date(on_date, self.receipt_date, f"{self.number} is not returned on",
                                         "the goods came in"),
            reference=self.reference,
            reverses=self,
        )
        for line, parts in planned:
            for place, part in parts:
                # And in the batches they are in now: re-batched since they came, L-1 asked for was gone (O650).
                for batch, share in (line.batches_at(place, part) if shelved else [(line.lot, part)]):
                    GoodsReceiptLine.objects.create(
                        receipt=return_receipt,
                        order_line=line.order_line,
                        reverses_line=line,
                        lot=batch,
                        # A re-batch moves no goods between shelves and records none.
                        bin=line.bin_at(place) if batch == line.lot else None,
                        warehouse=line.warehouse,
                        landed_warehouse=place,
                        quantity_received=share,
                    )
        return_receipt.post()
        return_receipt.debit_notes_created = (
            return_receipt._debit_returned_goods(post=post_notes) if debit_bills else []
        )
        return return_receipt


class GoodsReceiptLine(AuditModel):
    receipt = models.ForeignKey(GoodsReceipt, related_name="lines", on_delete=models.CASCADE)
    order_line = models.ForeignKey(PurchaseOrderLine, on_delete=models.PROTECT, related_name="receipt_lines")
    reverses_line = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="return_lines",
        help_text="On a return line, the receipt line being sent back.",
    )
    warehouse = models.ForeignKey(Warehouse, on_delete=models.PROTECT, related_name="+")
    bin = models.ForeignKey(
        "inventory.StorageBin", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+",
        help_text="Which shelf to put the goods on. Left blank in a binned "
                  "warehouse, the receipt puts them next to the same item and "
                  "records where.",
    )
    lot = models.ForeignKey(
        "inventory.Lot", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Which batch arrived. Required when the item is tracked: the "
                  "receipt is where a batch enters the company, and if it is not "
                  "recorded here there is nothing to trace it from.",
    )
    quantity_received = models.DecimalField(max_digits=18, decimal_places=4)
    accrued_unit_price = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True, editable=False,
        help_text="The agreed price this receipt accrued at, in the order's "
                  "currency, frozen. The order's price can still be revised "
                  "before a bill arrives; what this receipt booked cannot.",
    )
    accrued_unit_cost = models.DecimalField(
        max_digits=18, decimal_places=6, null=True, blank=True, editable=False,
        help_text="The same in base currency, at the receipt's rate — what "
                  "went into goods received not invoiced per unit.",
    )
    shelf_change = models.DecimalField(
        max_digits=24, decimal_places=10, null=True, blank=True, editable=False,
        help_text="On a return: what it moved the shelf by, exactly, components put back included.",
    )
    shelf_booked = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True, editable=False,
        help_text="On a return: what it moved the inventory account by, total first over the "
                  "returns of its receipt line (O206).",
    )
    outside_movement = models.ForeignKey(
        "manufacturing.OutsideMovement", null=True, blank=True,
        on_delete=models.PROTECT, related_name="receipt_lines", editable=False,
        help_text="Where this line put a vendor's work into a run, when it "
                  "pays for an outside step.",
    )
    stock_movement = models.ForeignKey(
        "inventory.StockMovement", null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
        help_text="What this line wrote into the stock ledger. Kept because under "
                  "FIFO a landed cost has to raise the layer these goods created, "
                  "not an average of every layer on the shelf.",
    )
    landed_warehouse = models.ForeignKey(
        Warehouse, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        editable=False,
        help_text="Where the goods actually arrived, which is the first step of the "
                  "destination's receipt route and not always the destination. "
                  "Frozen, because a return has to take them back off the shelf "
                  "they are really on.",
    )

    def drop_ship_cost(self):
        """
        What this line of a drop-ship receipt books to cost of sales: what was received at the cost frozen as it
        posted, to the paisa. The posting and the margin report (apps/web/margins.py) both ask this, so a sale's
        margin is costed at what the books charged for it.
        """
        return round_money(self.quantity_received * self.accrued_unit_cost)

    def arrived_at(self):
        """Where the goods landed — the destination, if nothing says otherwise."""
        return self.landed_warehouse or self.warehouse

    def route_steps(self):
        return self.warehouse.receipt_steps()

    def quantity_advanced_from(self, warehouse):
        total = Decimal("0")
        for move in self.route_moves.filter(from_warehouse=warehouse):
            total += move.quantity
        return total

    def quantity_advanced_to(self, warehouse):
        total = Decimal("0")
        for move in self.route_moves.filter(to_warehouse=warehouse):
            total += move.quantity
        return total

    def quantity_at(self, warehouse):
        """
        How much of this line is sitting at one step of its route.

        Derived from the moves rather than stored, so a half-advanced
        line cannot claim to be somewhere it is not. Every way the goods
        leave a place counts: put away onward, cleared out of inspection
        to the shelf named, sent back from it. Counting only the hops, a
        return or a clearance left the line still claiming the goods it
        had given up, and the next return took them from there again.
        """
        arrived = (
            self.quantity_received if warehouse.pk == self.arrived_at().pk
            else Decimal("0")
        )
        accepted = self.inspections.filter(accepted=True)
        cleared_in = accepted.filter(warehouse=warehouse).aggregate(
            total=models.Sum("quantity"))["total"] or Decimal("0")
        inspection = self.inspection_step()
        cleared_out = (
            accepted.aggregate(total=models.Sum("quantity"))["total"] or Decimal("0")
            if inspection is not None and inspection.pk == warehouse.pk else Decimal("0")
        )
        return (
            arrived
            + self.quantity_advanced_to(warehouse)
            - self.quantity_advanced_from(warehouse)
            + cleared_in - cleared_out - self.sent_back_from(warehouse)
        )

    def sent_back_from(self, warehouse):
        """What posted returns naming this line sent back to the vendor from `warehouse`."""
        return self.return_lines.filter(receipt__posted=True).filter(
            Q(landed_warehouse=warehouse) | Q(landed_warehouse__isnull=True, warehouse=warehouse)
        ).aggregate(total=models.Sum("quantity_received"))["total"] or Decimal("0")

    def places(self):
        """
        Every place this line's goods have been, in the order they got
        there: where they landed, each hop, each shelf inspection cleared
        them to. From what happened, not from the route the warehouse
        declares now, which may have changed since.
        """
        reached = [self.arrived_at()]
        reached += [move.to_warehouse for move in self.route_moves.select_related("to_warehouse")]
        reached += [row.warehouse for row in self.inspections.filter(
            accepted=True, warehouse__isnull=False).select_related("warehouse").order_by("id")]
        seen, places = set(), []
        for place in reached:
            if place.pk not in seen:
                seen.add(place.pk)
                places.append(place)
        return places

    def positions(self):
        """[(warehouse, quantity)] where this line's goods are now, in that order."""
        return [(place, held) for place in self.places() if (held := self.quantity_at(place)) > 0]

    def arrivals_at(self, warehouse):
        """
        The movements that put this line's goods on `warehouse`, oldest
        first: the receipt's own where they landed, each hop's arrival
        there that still stands, each clearance out of inspection onto it.
        Under FIFO each is a layer, and a cost incurred on these goods
        lands on those layers and on no others.
        """
        from apps.inventory.models import StockTransferStep

        found = []
        if self.stock_movement_id and self.stock_movement.warehouse_id == warehouse.pk:
            found.append(self.stock_movement)
        hops = self.route_moves.filter(to_warehouse=warehouse).values_list("transfer_id", flat=True)
        found += [
            step.in_movement for step in StockTransferStep.objects.filter(
                line__transfer_id__in=list(hops), destination=warehouse,
                reversed_step__isnull=True, reverses__isnull=True,
            ).select_related("in_movement__bin").order_by("id")
        ]
        found += [
            row.movement for row in self.inspections.filter(
                accepted=True, warehouse=warehouse, movement__isnull=False,
            ).select_related("movement__bin").order_by("id")
        ]
        return found

    def inspection_step(self):
        """
        Where this line's goods wait to be looked at: the quarantine place
        they reached, on landing or by a hop. None when they never did.
        """
        reached = [self.arrived_at()]
        reached += [move.to_warehouse for move in self.route_moves.select_related("to_warehouse")]
        return next((place for place in reached if place.is_quarantine), None)

    def bin_at(self, warehouse):
        """Which shelf in `warehouse` this line's goods were put on, when anything says."""
        from apps.inventory.models import StockTransferStep

        if warehouse.pk == self.arrived_at().pk:
            return self.bin
        move = self.route_moves.filter(to_warehouse=warehouse).order_by("-id").first()
        if move is None:
            return None
        step = (StockTransferStep.objects.filter(line__transfer=move.transfer, destination=warehouse,
                                                 reversed_step__isnull=True)
                .select_related("in_movement__bin").order_by("-id").first())
        return step.in_movement.bin if step is not None else None

    def split_by_position(self, quantity):
        """
        [(warehouse, quantity)] taking `quantity` from where the goods are,
        the earliest place first. Sending forty back with fifteen in the
        bay and twenty-five put away took all forty from the bay.
        """
        parts, remaining = [], quantity
        for place, held in self.positions():
            if remaining <= 0:
                break
            taken = min(held, remaining)
            parts.append((place, taken))
            remaining -= taken
        if remaining > 0:
            # Nothing records where the rest is; where it landed, as it always
            # was, and the shelf's own check refuses it if it is not there.
            parts.append((self.arrived_at(), remaining))
        return parts

    def batches_at(self, place, quantity):
        """
        [(batch, quantity)] for sending `quantity` of this line back from `place` (O650): its own batch first, as
        far as `place` holds it, then each batch re-made from it since, in the order they were made and followed
        through later re-batches, by what each holds there. 10 received as L-1 and re-sorted into L-2 (6) and L-3
        (4) go back as L-2 and L-3; create_return asked for L-1, which was gone, and nothing the office application
        offers could send them back. What no batch holds stays on the line's own, and the shelf's check refuses it.
        """
        if self.lot_id is None:
            return [(None, quantity)]
        from apps.manufacturing.rebatch import followed

        parts, left = {}, quantity
        for batch in followed(self.lot):
            if left <= 0:
                break
            taken = min(max(batch.on_hand_at(place), Decimal("0")), left)
            if taken > 0:
                parts[batch] = taken
                left -= taken
        if left > 0:
            parts[self.lot] = parts.get(self.lot, Decimal("0")) + left
        return list(parts.items())

    def current_step(self):
        """
        Where this line's goods are now, not where they landed.

        The first step on the route still holding any of them. Defaulting
        to where they landed instead meant the second hop looked at an
        empty bay and reported nothing to move, which is what happens
        when a position is assumed rather than asked.
        """
        for step in self.route_steps():
            if step is not None and self.quantity_at(step) > 0:
                return step
        return self.arrived_at()

    def quarantined_quantity(self):
        """How much of this line is sitting somewhere it cannot ship from."""
        return sum((self.quantity_at(place) for place in self.places() if place.is_quarantine),
                   Decimal("0"))

    @transaction.atomic
    def advance(self, quantity=None, from_warehouse=None, occurred_at=None):
        """
        Move goods to the next place on their way in.

        A transfer, because that is what it is: the goods were received,
        owned and valued when they arrived, and moving them between the
        bay and the shelf changes where they are and not what they are
        worth. Reusing StockTransfer also means the reverse path, the
        batch and bin handling and the value arithmetic are the ones
        already written and tested, rather than a second set that drifts.

        Clearing an inspection is `GoodsReceipt.accept()` and not this:
        goods leave quarantine when somebody has looked at them, which is
        a decision with its own record.
        """
        from apps.inventory.models import StockTransfer, StockTransferLine

        if not self.receipt.posted:
            raise ValidationError("Only a posted receipt has goods to move.")
        lock_positions(
            (self.order_line.item, step)
            for step in self.route_steps() if step is not None
        )
        origin = from_warehouse or self.current_step()
        if origin.is_quarantine:
            raise ValidationError(
                f"{origin} holds goods awaiting inspection. Accept or reject them on "
                "the receipt; they do not simply move on."
            )
        destination = self.warehouse.next_receipt_step(origin)
        if destination is None:
            raise ValidationError(
                f"{self.order_line.item} is already at {origin}, the end of its route."
            )
        here = self.quantity_at(origin)
        quantity = Decimal(quantity) if quantity is not None else here
        if quantity <= 0:
            raise ValidationError("Nothing to move.")
        if quantity > here:
            raise ValidationError(
                f"Only {here} of {self.order_line.item} is at {origin}; cannot move "
                f"{quantity}."
            )

        transfer = StockTransfer.objects.create(
            transfer_date=to_date(occurred_at) or timezone.localdate(),
            from_warehouse=origin, to_warehouse=destination,
            reference=self.receipt.number,
            memo=f"Put away from {origin.code} for {self.receipt.number}",
        )
        StockTransferLine.objects.create(
            transfer=transfer, item=self.order_line.item,
            uom=self.order_line.item.uom, lot=self.lot,
            from_bin=self.bin_at(origin),
            # Somewhere on the shelf it goes to, as a receipt chooses: a
            # binned stock room refused every put-away that named none.
            to_bin=plan_putaway(self.order_line.item, destination),
            quantity=self.order_line.item.to_stock_quantity(
                quantity, self.order_line.uom
            ),
        )
        transfer.post()
        return ReceiptRouteMove.objects.create(
            receipt_line=self, from_warehouse=origin, to_warehouse=destination,
            quantity=quantity, transfer=transfer,
        )

    def quantity_uninspected(self):
        """
        How much is waiting to be looked at.

        Measured from what is actually in quarantine rather than from
        what was received, because a routed line reaches inspection a
        pallet at a time and the rest is still in the bay. What was
        decided has left it: cleared to a shelf, or sent back.
        """
        return self.quarantined_quantity()

    def quantity_returned(self):
        """How much of this line posted returns have already sent back."""
        return self.return_lines.filter(receipt__posted=True).aggregate(
            total=models.Sum("quantity_received")
        )["total"] or Decimal("0")

    def quantity_returnable(self):
        """Left to send back: none past its receipt's share of its order line, returns naming no line counted (O645)."""
        return left_to_take_back(self, original="reverses", corrects="reverses_line", quantity="quantity_received",
                                 on="receipt")

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=Q(quantity_received__gt=0), name="received_quantity_positive"
            ),
        ]

    def __str__(self):
        return f"{self.order_line.item} x{self.quantity_received} @ {self.warehouse}"

    def clean(self):
        self._check_line()

    def _check_line(self):
        # Its quantity is the database's to refuse (received_quantity_positive),
        # which answers beside the field rather than above the form.
        if self.order_line_id and self.receipt_id and self.order_line.order_id != self.receipt.purchase_order_id:
            raise ValidationError("This line's order_line must belong to the receipt's purchase_order.")

    def locked_before_it(self):
        """The receipts it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        return documents_it_answers_to(self, "receipt")

    @transaction.atomic
    def save(self, *args, **kwargs):
        # Shared rule B: the receipt it leaves and the one it joins, both held. A line added as the
        # receipt posted had its order line read 20 received while 10 moved.
        answer_to_its_document(
            self, "receipt", "Cannot modify a line on a posted goods receipt. Create a return instead.")
        # In save() rather than only clean(): receipts are built in code,
        # where nothing calls full_clean() for us.
        self._check_line()
        if self.order_line_id and self.order_line.is_charge():
            raise ValidationError(
                f"'{self.order_line.charge}' is a charge, not goods; nothing arrives for it."
            )
        if self._state.adding and self.warehouse_id is None and self.order_line_id:
            # Where the order said it was going, unless the receipt says
            # where it actually went.
            self.warehouse_id = self.order_line.warehouse_id
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        answer_to_its_document(
            self, "receipt", "Cannot delete a line on a posted goods receipt. Create a return instead.")
        super().delete(*args, **kwargs)


def land_on_goods(receipt_line, amount, reference, memo, entry, on_date):
    """
    Put `amount` of cost incurred on a receipt line's goods where those
    goods are now (O2, O42, O48), the one rule both a charge on the goods'
    own bill and one allocated from another follow:
    - on each shelf they are on, the share they bear there, as value-only
      movements on the layers that brought them (goods_held);
    - on goods issued to a run since, production cost: the run takes it
      (WorkOrder.add_cost, the owner's decision of 9 October);
    - on goods sold or written off, cost of sales: what the caller books
      for the rest.
    Returns (movements, [(account, value)] booked elsewhere, the same for
    accounts other than a run's, kept by the caller for the reverse). Total first,
    divide last: each part by quantity, the last taking what is left.
    """
    item = receipt_line.order_line.item
    uom = receipt_line.order_line.uom
    positions = receipt_line.positions()
    if item.costing_method == CostingMethod.FIFO:
        # Under FIFO a return to vendor takes the oldest layer on the shelf, not the one the receipt
        # line it names brought in (O417): what is left of this line's goods is what is left of its
        # own layers, and goods_held reads exactly that. Asked for the line's goods less what returns
        # naming it sent back, four of ten returned off another layer left this one whole and the
        # landing put six tenths of a freight bill on it and four tenths in cost of sales. What did
        # leave its layers, on a return or anything else, follow_value follows from its arrival.
        positions = [(place, there) for place in receipt_line.places()
                     if (there := receipt_line.quantity_at(place) + receipt_line.sent_back_from(place)) > 0]
    lock_positions((item, place) for place, _there in positions)
    shelves = [
        (place, source, held)
        for place, there in positions
        for source, held in goods_held(
            item, place, item.to_stock_quantity(there, uom),
            sources=receipt_line.arrivals_at(place), lot=receipt_line.lot,
        )
    ]
    received = item.to_stock_quantity(receipt_line.quantity_received, uom)
    gone = received - sum((held for _place, _source, held in shelves), Decimal("0"))
    parts = shelves + ([(None, None, gone)] if gone > 0 else [])
    movements, remaining = [], amount
    for index, (place, source, quantity) in enumerate(parts):
        share = remaining if index == len(parts) - 1 else round_money(amount * quantity / received)
        if place is None:
            break
        remaining -= share
        if not share:
            continue
        movements.append(StockMovement.objects.create(
            item=item, warehouse=place,
            movement_type=MovementType.ADJUSTMENT, uom=item.uom,
            lot=receipt_line.lot,
            bin=source.bin if source is not None else receipt_line.bin_at(place),
            # Landed cost belongs to the goods it was incurred on, and the
            # receipt says which those were. Under FIFO that decides which
            # layer it raises; spreading it over the shelf would misprice
            # everything that was already standing there.
            adjusts=source,
            quantity=Decimal("0"),
            value=share, reference=reference,
            occurred_at=timezone.now(), booked_on=on_date, notes=memo,
        ))
    found = []
    if gone > 0 and remaining and receipt_line.stock_movement_id:
        # Which way the goods that left went: followed from their arrival.
        found = _to_the_runs(remaining, follow_value(receipt_line.stock_movement, remaining),
                             entry, on_date, memo)
    # What went to an account rather than a run is kept, so its reverse gives
    # it back from there (R1): a write-off's share, a return's variance.
    went = [[account.pk, str(value)] for account, value, into_run in found if not into_run]
    return movements, [(account, value) for account, value, _run in found], went


def _landed_cost_entry(date, reference, memo):
    """The entry an allocation books, made before its lines so the runs it reaches can name it."""
    return JournalEntry.objects.create(date=date, reference=reference, memo=memo)


def _to_the_runs(value, where, entry, on_date, memo, sign=Decimal("1")):
    """
    [(account, value, into a run)]: the share of `value`, which left with goods, that
    belongs where cost of sales is not the answer, each as `where` ([(kind,
    row, value)], follow_value) weighs it against all that left:
    - into a run on an issue: production cost (WorkOrder.add_cost, signed by
      `sign`, kept with the issue's movement so a void of the issue gives it
      back to the shelf, R4);
    - back to the vendor on a return: the price variance the return booked;
    - written off on an adjustment: the account the write-off posted to,
      read from its entry (R1, the integrator's ruling; a write-off's reason
      may be re-pointed later).
    The rest is cost of sales, the caller's to book: goods sold.
    """
    from apps.inventory.adjustments import StockAdjustmentLine
    from apps.manufacturing.orders import IssueDirection, MaterialIssueLine

    gone = [(row, weight) for kind, row, weight in where if kind == "gone" and weight > 0]
    total = sum((weight for _row, weight in gone), Decimal("0"))
    if total <= 0:
        return []
    moved = [row.pk for row, _weight in gone]
    runs = {
        line.stock_movement_id: line.issue.work_order
        for line in MaterialIssueLine.objects.filter(
            stock_movement__in=moved, issue__direction=IssueDirection.ISSUE,
        ).select_related("issue__work_order")
    }
    returned = set(GoodsReceiptLine.objects.filter(
        stock_movement__in=moved, receipt__reverses__isnull=False).values_list("stock_movement_id", flat=True))
    written_off = {}
    for line in StockAdjustmentLine.objects.filter(movement__in=moved, adjustment__journal_entry__isnull=False) \
            .select_related("adjustment__journal_entry", "item"):
        stock = inventory_account_for(line.item).pk
        offset = line.adjustment.journal_entry.lines.exclude(account_id=stock).select_related("account").first()
        if offset is not None:
            written_off[line.movement_id] = offset.account
    found = []
    for row, weight in sorted(gone, key=lambda pair: pair[0].pk):
        if not (row.pk in runs or row.pk in returned or row.pk in written_off):
            continue
        share = round_money(value * weight / total)
        if not share:
            continue
        if row.pk in runs:
            found.append((runs[row.pk].add_cost(sign * share, on_date, entry, memo, came_with=row), share, True))
        elif row.pk in written_off:
            found.append((written_off[row.pk], share, False))
        else:
            variance = Company.get().purchase_price_variance_account
            if variance is None:
                raise ValidationError("Landed cost on goods returned to the vendor goes to the price variance "
                                      "their return booked, and the company has none configured.")
            found.append((variance, share, False))
    return found


def take_back_landed(item, landed, added, landed_amount, back, entry, on_date, memo, reference, went=()):
    """
    Give back `back` of `landed_amount` of cost that was put on goods: by
    `landed`, the value-only movements it went onto shelves as, and
    `added`, what it put into runs (AddedCost). The one reverse a release
    and a debit note both take (O42, and the reverse of O2):
    - off each shelf the value is on now, followed through every move;
    - out of each run it went into, as recorded;
    - out of whatever took it off the shelves since: a run, a return's
      price variance (_to_the_runs);
    - the rest out of cost of sales.
    Returns (off_shelf, [(account, value)]); cost of sales is the rest.
    """
    share = back / landed_amount if landed_amount else Decimal("0")
    where = [part for movement in landed for part in where_value_is(movement)]
    lock_positions({(item, row.warehouse) for _kind, row, _value in where} | {(item, m.warehouse) for m in landed})
    # Read again under the locks: an object read before the lock is stale.
    where = [part for movement in landed for part in where_value_is(movement)]
    off_shelf = Decimal("0")
    for kind, row, value in where:
        still = round_money(value * share)
        if kind != "held" or still <= 0:
            continue
        on_landing = any(row.pk == movement.pk for movement in landed)
        StockMovement.objects.create(
            item=item, warehouse=row.warehouse,
            movement_type=MovementType.ADJUSTMENT, uom=item.uom,
            lot=row.lot, bin=row.bin, adjusts=row.adjusts if on_landing else row,
            quantity=Decimal("0"), value=-still,
            reference=reference, occurred_at=timezone.now(), booked_on=on_date, notes=memo,
        )
        off_shelf += still
    elsewhere = []
    for cost in added:
        taken = round_money(cost.amount * share)
        if taken:
            elsewhere.append((cost.work_order.add_cost(-taken, on_date, entry, memo, came_with=cost.came_with),
                              taken))
    # What the landing put on an account (a write-off's, a return's variance)
    # comes back from that account, its share (R1).
    for account_pk, value in went or ():
        taken = round_money(Decimal(value) * share)
        if taken:
            elsewhere.append((Account.objects.get(pk=account_pk), taken))
    on_shelves = round_money(sum((m.value_adjustment for m in landed), Decimal("0")) * share)
    elsewhere += [(account, value) for account, value, _run in
                  _to_the_runs(on_shelves - off_shelf, where, entry, on_date, memo, sign=Decimal("-1"))]
    return off_shelf, elsewhere


def _post_landed_cost(item, expense, amount, on_shelf, date, reference, memo, undoing=None,
                      elsewhere=(), entry=None):
    """
    The ledger side of landing a charge on goods, or of taking it back off:
    the expense it sat in, the inventory account for what the shelf took
    (`on_shelf`), and cost of sales for the rest, where goods no longer on
    the shelf took their cost. Written here rather than bent out of
    post_inventory_entry, whose sides are GRNI and cost of sales, not an
    expense (CLAUDE.md, mistake 6). `undoing` the entry being released: the
    same lines the other way round, as far as the shelf still allows.
    """
    if entry is None:
        entry = JournalEntry.objects.create(date=date, reference=reference, memo=memo, reverses=undoing)
    elif undoing is not None:
        entry.reverses = undoing
        entry.save(update_fields=["reverses", "updated_at"])
    sign = Decimal("-1") if undoing is not None else Decimal("1")
    to_runs = sum((value for _account, value in elsewhere), Decimal("0"))
    rows = [(inventory_account_for, on_shelf), (cogs_account_for, amount - on_shelf - to_runs)]
    rows += [((lambda _item, account=account: account), value) for account, value in elsewhere]
    rows.append(((lambda _item: expense), -amount))
    for account, value in rows:
        value = sign * value
        if value:
            JournalLine.objects.create(
                entry=entry, account=account(item), description=memo[:255],
                debit=value if value > 0 else Decimal("0"),
                credit=-value if value < 0 else Decimal("0"),
            )
    entry.post()
    return entry


class LandedBasis(models.TextChoices):
    """What a landed cost is split by (L23), kept on each application it makes."""

    VALUE = "value", "Value received"
    QUANTITY = "quantity", "Quantity in the stocking unit"
    WEIGHT = "weight", "Weight in kilogrammes"


def goods_to_land_on(receipt_lines):
    """The receipt lines a cost may land on: posted goods in, of stocked items, at least one."""
    lines = list(receipt_lines)
    for line in lines:
        if not line.receipt.posted or line.receipt.is_return():
            raise ValidationError("Landed cost can only be applied to goods actually received.")
        if not line.order_line.item.track_inventory:
            raise ValidationError(f"{line.order_line.item} is not stocked; there is nothing to add the cost to.")
    if not lines:
        raise ValidationError("Name the goods this cost should land on.")
    return lines


def weight_in_kg(receipt_line):
    """
    What a receipt line weighed, in kilogrammes (L23): the weighbridge's net where its receipt names
    a weighing, shared over the receipt's lines by what each received (a weighed receipt carries one
    item, so they are one measure); otherwise the quantity received through the item's own unit
    conversion. None when neither answers: the caller refuses, never falls back to value.
    """
    from apps.manufacturing.daily import kilogramme

    order_line = receipt_line.order_line
    item = order_line.item
    receipt = receipt_line.receipt
    # Its own share of the truck's net, never the whole truck's when it brought other orders' goods (O733).
    net = receipt.share_of_the_weighing() if receipt.weighing_id else None
    if net is not None:
        lines = list(receipt.lines.select_related("order_line__item", "order_line__uom").order_by("pk"))
        received = sum((line.order_line.item.to_stock_quantity(line.quantity_received, line.order_line.uom)
                        for line in lines), Decimal("0"))
        if received > 0:
            return net * item.to_stock_quantity(receipt_line.quantity_received, order_line.uom) / received
    kg = kilogramme()
    if kg is None:
        return None
    try:
        return item.to_stock_quantity(receipt_line.quantity_received, order_line.uom) / item.unit_factor(kg)
    except ValidationError:
        return None


def landing_weights(lines, basis):
    """Each line's weight under `basis`, unrounded: total first, divide last (land_on_receipts)."""
    if basis == LandedBasis.VALUE:
        return [round_money(line.quantity_received * (line.order_line.unit_price or Decimal("0"))) for line in lines]
    if basis == LandedBasis.QUANTITY:
        return [line.order_line.item.to_stock_quantity(line.quantity_received, line.order_line.uom)
                for line in lines]
    if basis == LandedBasis.WEIGHT:
        weights = [weight_in_kg(line) for line in lines]
        unweighed = [line for line, weight in zip(lines, weights) if not weight]
        if unweighed:
            names = ", ".join(f"{line.receipt.number} {line.order_line.item}" for line in unweighed)
            raise ValidationError(
                f"{names}: no weight in kilogrammes, from a weighing or a unit conversion. Give the item a "
                "conversion to kg, or split this cost by value or quantity instead.")
        return weights
    raise ValidationError({"basis": f"{basis!r} is not a basis: value, quantity or weight."})


@transaction.atomic
def land_on_receipts(receipt_lines, total, basis, on_date, reference, account, source):
    """
    Land `total` (in base; negative takes value off, a polymer price that fell) on goods received,
    split by `basis`: the one way a cost lands on received goods, for a charge allocated from
    another bill, a bill of entry's duty and a rate-difference note (L23, L21, L16). On each line it
    goes where the goods are now (land_on_goods): shelf, run, or cost of sales. `account` is where
    the cost sits until it lands, credited here and kept on the application, so the release gives it
    back there. `source` names what landed it: {"charge_line"|"bill_of_entry"|"rate_difference": row}.
    Total first, divide last; the last line takes what is left.
    """
    on_date = to_date(on_date) or timezone.localdate()
    basis = basis or LandedBasis.VALUE
    lines = goods_to_land_on(receipt_lines)
    if not total:
        raise ValidationError("There is nothing to land.")
    weights = landing_weights(lines, basis)
    whole = sum(weights, Decimal("0"))
    if whole <= 0:
        raise ValidationError(f"Those receipt lines have no {LandedBasis(basis).label.lower()} to spread the cost over.")
    # Every shelf of every line at once, in key order, before the first is landed on: line by
    # line, two charges onto the same two receipt lines listed the other way round each held one
    # line's shelf and wanted the other's, and PostgreSQL ended one as a deadlock (O182).
    lock_positions((line.order_line.item, place) for line in lines for place, _there in line.positions())
    applications, remaining = [], total
    for index, (line, weight) in enumerate(zip(lines, weights)):
        is_last = index == len(lines) - 1
        share = remaining if is_last else round_money(total * weight / whole)
        remaining -= share
        if not share:
            continue
        item = line.order_line.item
        memo = f"Landed cost from {reference} onto {item}"
        entry = _landed_cost_entry(on_date, reference, memo)
        movements, elsewhere, went = land_on_goods(line, share, reference, memo, entry, on_date)
        _post_landed_cost(
            item, account, share, on_shelf=sum((movement.value_adjustment for movement in movements), Decimal("0")),
            date=on_date, reference=reference, memo=memo, elsewhere=elsewhere, entry=entry)
        application = LandedCostApplication.objects.create(
            receipt_line=line, amount=share, date=on_date, journal_entry=entry, went=went, basis=basis,
            weight=weight, account=account, **source)
        # What each shelf took, kept: its release takes it back off there.
        application.movements.set(movements)
        applications.append(application)
    return applications


class LandedByItsBill(AuditModel):
    """
    Where a bill's own capitalised charge went on one receipt line's goods
    when the bill posted (land_on_goods): the movements it put on shelves
    and the costs it added to runs; cost of sales took the rest. Kept, so a
    debit note gives it back off where it is now (_give_back_landing).
    """

    charge_line = models.ForeignKey(BillLine, on_delete=models.PROTECT, related_name="landings")
    receipt_line = models.ForeignKey(GoodsReceiptLine, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=18, decimal_places=2, help_text="In base, as the bill booked it.")
    movements = models.ManyToManyField(StockMovement, blank=True, related_name="+")
    added_costs = models.ManyToManyField("manufacturing.AddedCost", blank=True, related_name="+")
    went = models.JSONField(default=list, blank=True, editable=False,
                            help_text="[[account, amount]]: what went to an account rather than a run (R1).")

    class Meta:
        constraints = [models.CheckConstraint(check=Q(amount__gt=0), name="landed_by_its_bill_amount_positive")]

    def delete(self, *args, **kwargs):
        raise ValidationError("A landing is part of its posted bill; a debit note gives it back.")


class CapitalisedFromStock(AuditModel):
    """
    A machine capitalised off the shelf it was received to (O101): the
    movement that took it off, and the value it went at, kept so undoing
    the capitalisation puts it back at that figure.
    """

    asset = models.OneToOneField("assets.FixedAsset", on_delete=models.PROTECT, related_name="+")
    movement = models.ForeignKey(StockMovement, on_delete=models.PROTECT, related_name="+")
    value = models.DecimalField(max_digits=18, decimal_places=2)
    put_back = models.ForeignKey(StockMovement, null=True, blank=True, on_delete=models.PROTECT,
                                 related_name="+", editable=False)

    def delete(self, *args, **kwargs):
        raise ValidationError("A capitalisation off the shelf is posted; un-capitalise the asset instead.")


def _put_back_on_the_shelf(asset, on_date):
    """Un-capitalised, a machine taken off the shelf goes back there at the value it left at."""
    taken = CapitalisedFromStock.objects.filter(asset=asset, put_back__isnull=True).select_related(
        "movement__item", "movement__warehouse").first()
    if taken is None:
        return
    out = taken.movement
    lock_positions([(out.item, out.warehouse)])
    taken.put_back = StockMovement.objects.create(
        item=out.item, warehouse=out.warehouse, movement_type=MovementType.RECEIPT, uom=out.item.uom,
        lot=out.lot, bin=out.bin, quantity=-out.quantity, unit_cost=taken.value / -out.quantity,
        value=taken.value, reference=out.reference, occurred_at=timezone.now(), booked_on=on_date,
        notes=f"Un-capitalised {asset}",
    )
    taken.save(update_fields=["put_back", "updated_at"])


UNDOING_CAPITALISATION.append(_put_back_on_the_shelf)


class LandedCostApplication(AuditModel):
    """
    A capitalised charge from one bill applied to goods received on
    another.

    The same-bill path only works when the carrier invoices on the
    vendor's bill, which for anything imported is the rare case: freight,
    duty and the customs broker arrive as three separate bills, weeks
    apart, from three parties who never met. Without this they expense,
    and the stock is carried at less than it cost to land.
    """

    charge_line = models.ForeignKey(
        BillLine, null=True, blank=True, on_delete=models.PROTECT, related_name="landed_cost_applications"
    )
    # What else lands a cost through land_on_receipts (L21, L16); exactly one source names it.
    bill_of_entry = models.ForeignKey(
        "purchasing.BillOfEntry", null=True, blank=True, on_delete=models.PROTECT, related_name="landings",
        editable=False)
    rate_difference = models.ForeignKey(
        "purchasing.RateDifferenceNote", null=True, blank=True, on_delete=models.PROTECT, related_name="landings",
        editable=False)
    receipt_line = models.ForeignKey(
        GoodsReceiptLine, on_delete=models.PROTECT, related_name="landed_costs"
    )
    amount = models.DecimalField(max_digits=18, decimal_places=2,
                                 help_text="In base; negative where a rate-difference note took value off.")
    basis = models.CharField(max_length=10, choices=LandedBasis.choices, default=LandedBasis.VALUE, editable=False,
                             help_text="What the cost was split by, as it was (L23).")
    weight = models.DecimalField(max_digits=24, decimal_places=8, null=True, blank=True, editable=False,
                                 help_text="This line's weight under the basis as the split read it: value, "
                                           "stocking-unit quantity or kilogrammes.")
    account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="Where the cost sat until it landed, credited then; the release gives it back there.")
    date = models.DateField()
    journal_entry = models.ForeignKey(
        JournalEntry, on_delete=models.PROTECT, related_name="+", editable=False
    )
    stock_movement = models.ForeignKey(
        StockMovement, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
        help_text="The one shelf an allocation made before `movements` were kept landed on.",
    )
    movements = models.ManyToManyField(
        StockMovement, blank=True, related_name="+", editable=False,
        help_text="What each shelf took: one value-only movement per shelf the goods were "
                  "on. What the shelves did not take went to cost of sales.",
    )
    released_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
        help_text="Set when this allocation was released.",
    )
    went = models.JSONField(default=list, blank=True, editable=False,
                            help_text="[[account, amount]]: what went to an account rather than a shelf or "
                                      "a run (R1), given back from there by the release.")

    # Kept as allocated (O639): released (release) once, its entry and stock value standing beside it.
    WRITTEN_AFTER = ("released_entry",)
    CORRECTED_BY = "released"

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [
            models.CheckConstraint(check=~Q(amount=0), name="landed_cost_amount_not_zero"),
            models.CheckConstraint(check=Q(amount__gt=0) | Q(rate_difference__isnull=False),
                                   name="landed_cost_negative_only_for_a_fall"),
            models.CheckConstraint(
                check=(Q(charge_line__isnull=False, bill_of_entry__isnull=True, rate_difference__isnull=True)
                       | Q(charge_line__isnull=True, bill_of_entry__isnull=False, rate_difference__isnull=True)
                       | Q(charge_line__isnull=True, bill_of_entry__isnull=True, rate_difference__isnull=False)),
                name="landed_cost_has_one_source"),
        ]

    def __str__(self):
        return f"{self.source()} -> {self.receipt_line} ({self.amount})"

    def source(self):
        return self.charge_line or self.bill_of_entry or self.rate_difference

    def source_reference(self):
        if self.charge_line_id:
            return self.charge_line.bill.number
        return self.source().number

    def credited_account(self):
        """Where the cost sat before it landed: kept on the application; read off the line for those before."""
        if self.account_id:
            return self.account
        return self.charge_line.posted_account or self.charge_line.expense_account

    def is_released(self):
        return bool(self.released_entry_id)

    @transaction.atomic
    @serialised("released_entry")
    def release(self, on_date=None):
        """
        Undo the allocation: take the value back out of stock and return
        it to the expense it came from.

        Off each shelf it went onto, what that shelf took scaled to what of
        its goods is still there (inventory/costing.py, value_still_held);
        the rest left with the goods and comes back out of cost of sales.

        Written in the same sitting as the allocation, because a costing
        decision made weeks after the goods arrived is exactly the kind
        that gets revised.
        """
        if self.is_released():
            raise ValidationError("This allocation has already been released.")
        # Released before it was allocated, the freight leaves stock in a
        # period it never entered; on a day to come, the allocation reads
        # undone while the books still hold it.
        on_date = correction_date(on_date, self.date, f"{self} is not released on", "it was allocated")
        item = self.receipt_line.order_line.item
        # Off the shelves it went onto, as each recorded what it took, and
        # only the share their goods still there bear: goods sold or
        # written off since took their freight with them, and that part
        # comes back out of cost of sales. Taken back whole, 80 came off
        # the two left of ten, worth 26, and priced them below nothing.
        landed = list(self.movements.select_related("warehouse", "adjusts", "lot", "bin").order_by("id"))
        if not landed and self.stock_movement_id:
            landed = [self.stock_movement]
        from apps.manufacturing.orders import AddedCost

        memo = f"Landed cost released from {self.source_reference()}"
        entry = JournalEntry.objects.create(date=on_date, reference=self.journal_entry.reference,
                                            memo=f"Landed cost released from {item}")
        # Off every shelf it is on now (O42), out of the runs it went into
        # (O48), the rest out of cost of sales: the reverse a debit note of
        # a bill's own landed charge takes too.
        off_shelf, elsewhere = take_back_landed(
            item, landed, AddedCost.objects.filter(journal_entry=self.journal_entry).select_related("work_order"),
            self.amount, self.amount, entry, on_date, memo, self.source_reference(), went=self.went)
        entry = _post_landed_cost(
            item, self.credited_account(),
            self.amount, on_shelf=off_shelf,
            date=on_date,
            reference=self.journal_entry.reference,
            memo=f"Landed cost released from {item}", undoing=self.journal_entry,
            elsewhere=elsewhere, entry=entry,
        )
        self.released_entry = entry
        self.save(update_fields=["released_entry", "updated_at"])
        return entry


class StandingRouteMoves(models.Manager):
    """
    The hops whose transfer still stands. A put-away cancelled from the
    transfers screen put the goods back in the bay, and its hop went on
    saying they had left: the bay read nothing, and they could never be
    put away again (O11). The hop stays as the record it is; it stops
    counting when its transfer is undone, for every reader at once.
    """

    def get_queryset(self):
        return super().get_queryset().exclude(transfer__status="cancelled")


class ReceiptRouteMove(AuditModel):
    """
    One hop a receipt line made on its way in.

    Recorded rather than recomputed, so a line half put away can say how
    much is still in the bay. It holds the transfer it produced rather
    than describing it — a second record that merely describes the first
    is a record that can disagree with it. Counted while that transfer
    stands (StandingRouteMoves): cancelled, the goods are back where the
    hop took them from.
    """

    objects = StandingRouteMoves()
    every_move = models.Manager()

    receipt_line = models.ForeignKey(
        GoodsReceiptLine, on_delete=models.CASCADE, related_name="route_moves"
    )
    from_warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, related_name="+"
    )
    to_warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, related_name="+"
    )
    quantity = models.DecimalField(
        max_digits=18, decimal_places=4, help_text="In the order line's unit."
    )
    transfer = models.ForeignKey(
        "inventory.StockTransfer", on_delete=models.PROTECT, related_name="+",
        editable=False,
    )

    class Meta:
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                check=Q(quantity__gt=0), name="receipt_route_move_quantity_positive"
            ),
        ]

    def __str__(self):
        return (
            f"{self.quantity} {self.from_warehouse.code}->{self.to_warehouse.code}"
        )


class ReceiptInspection(AuditModel):
    """
    One decision about goods held for inspection.

    Kept as a record rather than a flag because "these failed" is vendor
    performance data, and a flag flipped back to accepted after a rework
    would erase the fact that they ever failed.
    """

    receipt_line = models.ForeignKey(
        GoodsReceiptLine, on_delete=models.PROTECT, related_name="inspections"
    )
    quantity = models.DecimalField(max_digits=18, decimal_places=4)
    accepted = models.BooleanField()
    inspected_on = models.DateField()
    warehouse = models.ForeignKey(
        Warehouse, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Where accepted goods were cleared to.",
    )
    movement = models.ForeignKey(
        StockMovement, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        editable=False,
        help_text="The movement that put accepted goods on that shelf: under FIFO their layer, "
                  "which a cost landed on them later raises. Blank on clearances made before "
                  "it was kept.",
    )
    note = models.CharField(max_length=255, blank=True)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        editable=False,
        help_text="Who decided it: named on a concession, assemblies cleared though the batch they "
                  "were made from is held. Blank on decisions made before it was kept.",
    )

    class Meta:
        ordering = ["-inspected_on", "-id"]
        constraints = [
            models.CheckConstraint(check=Q(quantity__gt=0), name="inspection_quantity_positive"),
        ]

    def __str__(self):
        verdict = "accepted" if self.accepted else "rejected"
        return f"{self.quantity} {verdict} on {self.inspected_on}"


from .tds import TdsChallan, TdsDeduction, TdsYearToDate  # noqa: E402,F401
from .freight import FreightDelivery, FreightRelease  # noqa: E402,F401
from .weight_claims import WeightClaim  # noqa: E402,F401


# A tax added to or taken off a confirmed order's line asks the policy again (review F3).
asks_its_policy_when_taxes_change(PurchaseOrderLine)
from .imports import BillOfEntry, BillOfEntryLine, CustomsValuationDefault  # noqa: E402,F401
from .licences import BillScripPayment, Licence, LicenceExport, ObligationRule  # noqa: E402,F401
from .rate_contracts import (  # noqa: E402,F401
    PurchaseRateContract, RateContractLine, RateDifferenceLine, RateDifferenceNote,
)
from .rate_contracts import _land_rate_differences  # noqa: E402

AFTER_BILL_POSTED.append(_land_rate_differences)
