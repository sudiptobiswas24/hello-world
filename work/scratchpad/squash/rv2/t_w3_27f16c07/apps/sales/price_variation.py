"""
The polymer price variation clause: a sack priced on polymer at one
figure, billed up or down as a published polymer price moves.

A woven-sack price is mostly polymer, and a customer on a long order
agrees a clause rather than a new price every fortnight: the price
stands on an index at a base value, and when the index moves by more
than the agreed threshold, every sack dispatched carries the move times
the polymer in it.

**The index is dated, never edited.** A value is what was published
from its date; a correction is a new row. A delivery is varied at the
index in force on the day it was dispatched.

**The clause is on the order line**, where the price is: its index, the
base value the price stood on, the polymer kilogrammes in one unit, the
share of the move passed on, and the threshold inside which nothing
moves. Symmetric: a fall is credited as a rise is billed.

**Billed per period, delivery by delivery, and again when the index of
its day is revised.** A variation bill takes an order's dispatches in a
window and varies each by what it should carry at the value now known
for its day, less what its standing rows already carry: a dispatch not
yet billed carries nothing, one billed at the value still in force
carries all of it and is left out, and one whose day the makers revised
since is billed the difference, a further bill on a rise or a credit
note on a fall (O642, the owner's ruling of 13 December 2026, as the
purchase side's rate-difference note does since O641). Each row freezes
the value it used, the variation per unit and the amount. A return is
varied back at its delivery's day, by the same rule, so a delivery, its
revisions and its return always net to nothing. The net of
each order line is billed on a supplementary invoice, or — where the
index fell — credited on a credit note against the order's latest
invoice; both are drafted for review, taxed as the order line is.

A bill is cancelled only while its documents are drafts, which frees
its deliveries for the next one. Once posted, it is corrected like any
invoice: by a credit note.
"""

from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q
from django.utils import timezone

from apps.accounting.models import round_money
from apps.core.models import numbering_first, AuditModel, DocumentSequence, serialised, to_date

ZERO = Decimal("0")
HUNDRED = Decimal("100")
PER_UNIT = Decimal("0.000001")


from apps.core.models import takes_back  # noqa: E402  (O354: a correction step)


def variation_per_unit(base_value, index_value, kg_per_unit, pass_through_percent=HUNDRED, threshold_percent=ZERO):
    """
    What one unit moves by when the index stands at `index_value` against `base_value`: the move
    times the polymer kilogrammes in a unit times the share passed on, to six places; nothing inside
    the threshold. The one arithmetic a sack's price clause and a polymer rate contract's
    rate-difference note both vary by (L16, mistake 5).
    """
    move = index_value - base_value
    if abs(move) <= base_value * threshold_percent / HUNDRED:
        return ZERO
    return (move * kg_per_unit * pass_through_percent / HUNDRED).quantize(PER_UNIT)


def _figure(value):
    """A figure as written, without the places its column pads it to: 110, not 110.0000."""
    return format(value.normalize(), "f")


def varied_amount(quantity, per_unit):
    """A row's amount: quantity times the variation a unit, rounded once, at the end."""
    return round_money(quantity * per_unit) + 0

class PriceIndex(AuditModel):
    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=255)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return self.code

    def value_on(self, on_date):
        """
        The value in force on `on_date`, as now known: the latest from on or before it, and of a day the
        makers revised back-dated, the revision published last (L16).
        """
        row = self.values.filter(valid_from__lte=to_date(on_date)).order_by(
            "-valid_from", models.F("published_on").desc(nulls_last=True), "-id").first()
        if row is None:
            raise ValidationError(f"{self} has no value published on or before {on_date}.")
        return row.value


class PriceIndexValue(AuditModel):
    index = models.ForeignKey(PriceIndex, on_delete=models.PROTECT, related_name="values")
    valid_from = models.DateField()
    value = models.DecimalField(max_digits=12, decimal_places=4,
                                help_text="Per kilogramme of polymer.")
    published_on = models.DateField(
        null=True, blank=True,
        help_text="The day the circular was issued. A circular revised back-dated is a second value from "
                  "the same day, published later; blank on values entered before revisions were kept.")

    class Meta:
        ordering = ["index", "-valid_from"]
        constraints = [
            models.UniqueConstraint(fields=["index", "valid_from"], condition=Q(published_on__isnull=True),
                                    name="one_index_value_a_day"),
            models.UniqueConstraint(fields=["index", "valid_from", "published_on"],
                                    name="one_index_revision_a_day"),
            models.CheckConstraint(check=Q(value__gt=0), name="index_value_positive"),
        ]

    def __str__(self):
        return f"{self.index} {self.value} from {self.valid_from}"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("A published value is what it was; enter a new one from "
                                  "the date it changed.")
        if self.published_on is None:
            self.published_on = timezone.localdate()
        if to_date(self.published_on) > timezone.localdate():
            raise ValidationError({"published_on": "That day has not come."})
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if PriceVariationLine.objects.filter(index=self.index,
                                             delivery__delivery_date__gte=self.valid_from).exists():
            raise ValidationError(f"{self} has been billed on; it stays.")
        return super().delete(*args, **kwargs)


class PriceVariationClause(AuditModel):
    order_line = models.OneToOneField("sales.SalesOrderLine", on_delete=models.PROTECT,
                                      related_name="price_clause")
    index = models.ForeignKey(PriceIndex, on_delete=models.PROTECT, related_name="clauses")
    base_value = models.DecimalField(
        max_digits=12, decimal_places=4,
        help_text="The index value the order's price stood on.")
    polymer_kg_per_unit = models.DecimalField(
        max_digits=12, decimal_places=6,
        help_text="Polymer in one unit of the line — kilogrammes a sack.")
    pass_through_percent = models.DecimalField(max_digits=6, decimal_places=2,
                                               default=Decimal("100"))
    threshold_percent = models.DecimalField(
        max_digits=6, decimal_places=2, default=Decimal("0"),
        help_text="A move of the index within this share of the base changes nothing.")

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=Q(base_value__gt=0) & Q(polymer_kg_per_unit__gt=0)
                & Q(pass_through_percent__gt=0) & Q(pass_through_percent__lte=100)
                & Q(threshold_percent__gte=0),
                name="price_clause_figures_sensible"),
        ]

    def __str__(self):
        return f"{self.index} clause on {self.order_line}"

    # A clause is part of the line's price (g113, the panel's sales head): added, changed or taken off, it is a re-price
    # of the line, weighed by the line's own rule (SalesOrderLine.changing_its_price_terms). A rep added one to an
    # approved order at a base of 110 against an index of 100, and every sack was credited from the first bill.
    def locked_before_it(self):
        """The order its line is on, then the line: held before the clause, by the lock order (apps.core.models)."""
        line = self.order_line
        return [*line.locked_before_it(), line]

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self.pk is not None:
            stored = type(self)._base_manager.filter(pk=self.pk).values_list("order_line", flat=True).first()
            if stored is not None and stored != self.order_line_id:
                raise ValidationError("A price clause stays on the line it was agreed for: take it off that line and "
                                      "put one on the other.")
        with self.order_line.changing_its_price_terms():
            if PriceVariationLine.objects.filter(order_line_id=self.order_line_id).exists():
                raise ValidationError(f"{self} has been billed on; its terms are as agreed.")
            super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        with self.order_line.changing_its_price_terms(removing=True):
            if PriceVariationLine.objects.filter(order_line_id=self.order_line_id).exists():
                raise ValidationError(f"{self} has been billed on; it stays.")
            return super().delete(*args, **kwargs)

    def on_the_order_date(self):
        """
        The index on its order's own date, and what one unit moves by at it, the move its first bill carries:
        (value, per unit), or (None, None) where the index had no value then and the base cannot be weighed.
        """
        try:
            value = self.index.value_on(self.order_line.order.order_date)
        except ValidationError:
            return None, None
        return value, self.variation_per_unit(value)

    def terms_key(self):
        """Its terms as one text: an approval covers a clause by them, and another set is another clause."""
        return ":".join([str(self.index_id), *(_figure(value) for value in (
            self.base_value, self.polymer_kg_per_unit, self.pass_through_percent, self.threshold_percent))])

    def in_words(self):
        """Its terms and what they do on the first bill, as an approver reads them."""
        value, per = self.on_the_order_date()
        day = self.order_line.order.order_date
        if value is None:
            first = f"{self.index} had no value on or before {day:%d %b %Y}, so its base cannot be weighed against it"
        elif per < 0:
            first = (f"the index stood at {_figure(value)} on {day:%d %b %Y}, so each unit is credited {_figure(-per)} "
                     "from the first bill")
        elif per > 0:
            first = (f"the index stood at {_figure(value)} on {day:%d %b %Y}, so each unit is billed {_figure(per)} "
                     "more from the first bill")
        else:
            first = f"the index stood at {_figure(value)} on {day:%d %b %Y}, so nothing moves on the first bill"
        return (f"'{self.order_line.label()}' is priced on {self.index}: base {_figure(self.base_value)}, "
                f"{_figure(self.polymer_kg_per_unit)} kg a unit, {_figure(self.pass_through_percent)}% passed on, "
                f"nothing within {_figure(self.threshold_percent)}%; {first}.")

    def variation_per_unit(self, index_value):
        """What one unit moves by at this index value: nothing inside the threshold."""
        return variation_per_unit(self.base_value, index_value, self.polymer_kg_per_unit,
                                  self.pass_through_percent, self.threshold_percent)


class PriceVariationBill(AuditModel):
    number = models.CharField(max_length=32, blank=True, editable=False)
    order = models.ForeignKey("sales.SalesOrder", on_delete=models.PROTECT,
                              related_name="price_variation_bills")
    start = models.DateField()
    end = models.DateField()
    invoice = models.OneToOneField("sales.Invoice", null=True, blank=True,
                                   on_delete=models.PROTECT, related_name="+", editable=False)
    credit_note = models.OneToOneField("sales.Invoice", null=True, blank=True,
                                       on_delete=models.PROTECT, related_name="+", editable=False)
    cancelled_at = models.DateTimeField(null=True, blank=True, editable=False)

    # Kept as billed (O639): its invoice and credit note drafted (bill_variation), and taken off with them by
    # cancel(), once.
    WRITTEN_AFTER = ("invoice", "credit_note", "cancelled_at")
    WRITTEN_AGAIN = {"invoice": "cancel(): its draft deleted", "credit_note": "cancel(): its draft deleted"}
    CORRECTED_BY = "cancelled while its documents are drafts, or corrected with a credit note"

    class Meta:
        ordering = ["-end", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["number"], condition=~Q(number=""),
                                    name="price_variation_bill_number_unique"),
        ]

    def __str__(self):
        return self.number

    def total(self):
        return sum((line.amount for line in self.lines.all()), ZERO)

    @serialised("cancelled_at", "invoice", "credit_note")
    @takes_back
    def cancel(self):
        """Only while its documents are drafts; frees its deliveries."""
        if self.cancelled_at is not None:
            raise ValidationError(f"{self} is already cancelled.")
        documents = [doc for doc in (self.invoice, self.credit_note) if doc is not None]
        if any(doc.posted for doc in documents):
            raise ValidationError(f"{self} has been issued; correct it with a credit note.")
        self.cancelled_at = timezone.now()
        self.invoice = self.credit_note = None
        self.save(update_fields=["cancelled_at", "invoice", "credit_note", "updated_at"])
        for doc in documents:
            doc.delete()


class PriceVariationLine(AuditModel):
    bill = models.ForeignKey(PriceVariationBill, on_delete=models.CASCADE, related_name="lines")
    delivery = models.ForeignKey("sales.Delivery", on_delete=models.PROTECT, related_name="+")
    delivery_line = models.ForeignKey("sales.DeliveryLine", on_delete=models.PROTECT,
                                      related_name="+")
    order_line = models.ForeignKey("sales.SalesOrderLine", on_delete=models.PROTECT,
                                   related_name="+")
    index = models.ForeignKey(PriceIndex, on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=18, decimal_places=4,
                                   help_text="Negative for a return.")
    index_value = models.DecimalField(max_digits=12, decimal_places=4)
    variation_per_unit = models.DecimalField(max_digits=14, decimal_places=6)
    amount = models.DecimalField(max_digits=18, decimal_places=2)

    class Meta:
        ordering = ["bill", "id"]
        constraints = [
            # Signed on purpose - a return is negative, a fall is negative -
            # but the amount's sign is the quantity's times the variation's:
            # a return billed the wrong way round is refused here.
            models.CheckConstraint(
                check=~Q(quantity=0) & (
                    Q(amount=0)
                    | (Q(quantity__gt=0) & Q(variation_per_unit__gt=0) & Q(amount__gt=0))
                    | (Q(quantity__gt=0) & Q(variation_per_unit__lt=0) & Q(amount__lt=0))
                    | (Q(quantity__lt=0) & Q(variation_per_unit__gt=0) & Q(amount__lt=0))
                    | (Q(quantity__lt=0) & Q(variation_per_unit__lt=0) & Q(amount__gt=0))),
                name="price_variation_amount_signed_as_quantity_times_rate"),
        ]

    def __str__(self):
        return f"{self.delivery} {self.quantity} x {self.variation_per_unit}"


def _standing(delivery_line):
    """The standing variation rows of a delivery line: what it carries, bill by bill."""
    return list(PriceVariationLine.objects.filter(delivery_line=delivery_line, bill__cancelled_at__isnull=True))


def rows_for(order, start, end):
    """What a bill for this window would say, row by row: nothing written."""
    from .models import DeliveryLine

    start, end = to_date(start), to_date(end)
    if end < start:
        raise ValidationError(f"A window from {start} to {end} runs backwards.")
    rows = []
    lines = DeliveryLine.objects.filter(
        delivery__sales_order=order, delivery__posted=True,
        delivery__delivery_date__gte=start, delivery__delivery_date__lte=end,
        order_line__price_clause__isnull=False,
    ).select_related("delivery", "order_line__price_clause__index",
                     "reverses_line__delivery").order_by("delivery__delivery_date", "id")
    for line in lines:
        clause = line.order_line.price_clause
        # A return at its delivery's day, as the delivery is: the two net to nothing, revised or not.
        dispatched = line.reverses_line.delivery if line.reverses_line_id else line.delivery
        value = clause.index.value_on(dispatched.delivery_date)
        per_unit = clause.variation_per_unit(value)
        quantity = -line.quantity_shipped if line.reverses_line_id else line.quantity_shipped
        standing = _standing(line)
        carried = sum((row.variation_per_unit for row in standing), ZERO)
        if standing and per_unit == carried:
            continue
        # What it should carry at the value now known, total first, less what its rows carry (O642): billed
        # at 106 and revised to 105, 400 sacks carry 220.00 where 264.00 was billed, and 44.00 is credited.
        rows.append({
            "delivery": line.delivery, "delivery_line": line, "order_line": line.order_line,
            "index": clause.index, "quantity": quantity, "index_value": value,
            "variation_per_unit": per_unit - carried,
            "amount": varied_amount(quantity, per_unit) - sum((row.amount for row in standing), ZERO),
        })
    return rows


def _left_to_credit(invoice):
    """What credit notes, posted and drafts waiting, leave of an invoice to give back, net of tax."""
    from .models import InvoiceLine

    whole = sum((line.net_amount() for line in invoice.lines.all()), ZERO)
    given = sum((line.net_amount() for line in InvoiceLine._base_manager.filter(invoice__credits=invoice)), ZERO)
    return whole - given


@transaction.atomic
def bill_variation(order, start, end, receivable_account, invoice_date=None, by=None):
    """Write a bill for the window, and draft its invoice and credit note."""
    from .models import Invoice, InvoiceLine, SalesOrder

    numbering_first()  # a raw row lock, after the company's numbering row (O257)
    order = SalesOrder.objects.select_for_update(no_key=True).get(pk=order.pk)
    rows = rows_for(order, start, end)
    if not rows:
        raise ValidationError(f"Nothing dispatched on {order} between {start} and {end} "
                              "under a price clause is left to vary.")
    invoice_date = to_date(invoice_date) or timezone.localdate()
    # Who billed it, stamped on the bill and its invoice as on any other record (O202).
    bill = PriceVariationBill.objects.create(
        created_by=by, updated_by=by,
        order=order, start=to_date(start), end=to_date(end),
        number=DocumentSequence.next_for("sales.price_variation", invoice_date,
                                         name="Price variation bills", prefix="PV-"))
    net = defaultdict(lambda: ZERO)
    for row in rows:
        PriceVariationLine.objects.create(bill=bill, **row)
        net[row["order_line"]] += row["amount"]

    def draft(credits=None):
        return Invoice.objects.create(
            created_by=by, updated_by=by,
            customer=order.customer, invoice_date=invoice_date,
            reference=f"{bill.number} {order.number}"[:64], sales_order=order,
            receivable_account=receivable_account, currency=order.currency,
            payment_terms=order.payment_terms, billing_address=order.billing_address,
            shipping_address=order.shipping_address, sales_rep=order.sales_rep,
            credits=credits)

    for sign in (1, -1):
        lines = [(line, amount) for line, amount in net.items() if amount * sign > 0]
        if not lines:
            continue
        credits = None
        if sign < 0:
            invoiced = list(order.invoices.filter(posted=True, credits__isnull=True,
                                                  is_down_payment=False).order_by("-invoice_date", "-id"))
            if not invoiced:
                raise ValidationError(f"The polymer price fell, but nothing on {order} has "
                                      "been invoiced yet to credit it against.")
            # The latest invoice with that much left to give back: a revision's fall can be more than the
            # last invoice, a rise of 88.00 asked to take back 132.00, which no credit note may (O645).
            falling = sum((-amount for _line, amount in lines), ZERO)
            credits = next((invoice for invoice in invoiced if _left_to_credit(invoice) >= falling), None)
            if credits is None:
                raise ValidationError(f"The polymer price fell by {falling} on {order}, more than any one of "
                                      "its invoices has left to give back. Bill a shorter window.")
        document = draft(credits)
        for line, amount in lines:
            row = InvoiceLine.objects.create(
                invoice=document, varies=line, quantity=Decimal("1"), unit_price=abs(amount),
                description=(f"Polymer price variation, {line.label()}, "
                             f"{bill.start} to {bill.end} ({bill.number})")[:255],
                revenue_account=line.revenue_account)
            row.taxes.set(line.taxes.all())
        if sign > 0:
            bill.invoice = document
        else:
            bill.credit_note = document
    bill.save(update_fields=["invoice", "credit_note", "updated_at"])
    return bill
