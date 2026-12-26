"""
Quotation templates, and section and note lines on a quotation (w2-sal, part 2, L13; calc_w2-sal/
part2_scenarios.py, CRM).

A quotation's priced lines are QuotationLine, as ever: every total, tax, revision and order reads those alone. A
section heading or a note is a QuotationText beside them, printed before the priced line in its place (1 for the
top; past the last line, after them all), so a line removed moves nothing else's wording. Texts are the
quotation's lines as far as shared rule B goes: written only while it is a draft, holding it first. A revision
copies them; an order made from the quotation takes the priced lines only, as an order has no wording of its own.

A template is the rows a kind of offer usually carries: sections, notes, and items with a quantity and, where the
template fixes one, a price (else the customer's price as the line is saved, as a line added by hand). Applied to
a draft, its rows are added after what the quotation already holds. Its reverse is the draft's own: each line or
text it added is removed while the quotation is a draft.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q

from apps.core.models import AuditModel, answer_to_its_document, documents_it_answers_to, lock_rows


class TextKind(models.TextChoices):
    SECTION = "section", "Section heading"
    NOTE = "note", "Note"


class QuotationText(AuditModel):
    quotation = models.ForeignKey("sales.Quotation", on_delete=models.CASCADE, related_name="texts")
    kind = models.CharField(max_length=8, choices=TextKind.choices, default=TextKind.NOTE)
    text = models.TextField()
    position = models.PositiveIntegerField(
        default=1, help_text="Printed before the priced line in this place, counted from 1; past the last line, "
                             "after them all.")

    class Meta:
        ordering = ["quotation", "position", "pk"]
        constraints = [models.CheckConstraint(check=Q(position__gte=1), name="quotation_text_from_one")]

    def __str__(self):
        return f"{self.get_kind_display()}: {self.text[:40]}"

    def locked_before_it(self):
        """The quotations it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        return documents_it_answers_to(self, "quotation")

    @staticmethod
    def _sent(quotation):
        from .models import QuotationStatus

        return quotation.status != QuotationStatus.DRAFT

    @staticmethod
    def _refused(quotation):
        from .models import QuotationLine

        return QuotationLine.LINES_FIXED

    @transaction.atomic
    def save(self, *args, **kwargs):
        answer_to_its_document(self, "quotation", self._refused, fixed=self._sent)
        self.text = (self.text or "").strip()
        if not self.text:
            raise ValidationError({"text": ["Say what the heading or the note reads."]})
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        answer_to_its_document(self, "quotation", self._refused, fixed=self._sent)
        return super().delete(*args, **kwargs)


class QuotationTemplate(AuditModel):
    name = models.CharField(max_length=128, unique=True)
    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True, help_text="What it is for, for whoever picks it.")

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name

    @transaction.atomic
    def apply(self, quotation, by=None):
        """
        Its rows added to a draft `quotation`, after what it holds: [(lines added), (texts added)]. Held first, as a
        line added by hand holds it, and asked again once held.
        """
        from .models import QuotationLine, QuotationStatus

        lock_rows(quotation)
        if quotation.status != QuotationStatus.DRAFT:
            raise ValidationError(f"{quotation} has gone to the customer; revise it to offer something else.")
        if not self.is_active:
            raise ValidationError(f"{self} is no longer in use.")
        rows = list(self.lines.select_related("item").order_by("position", "pk"))
        if not rows:
            raise ValidationError(f"{self} has no rows to add.")
        placed = quotation.lines.count()
        lines, texts = [], []
        for row in rows:
            if row.kind == TemplateRowKind.ITEM:
                lines.append(QuotationLine.objects.create(
                    quotation=quotation, item=row.item, description=row.text[:255], quantity=row.quantity,
                    unit_price=row.unit_price, created_by=by, updated_by=by))
                placed += 1
            else:
                texts.append(QuotationText.objects.create(quotation=quotation, kind=row.kind, text=row.text,
                                                          position=placed + 1, created_by=by, updated_by=by))
        return lines, texts


class TemplateRowKind(models.TextChoices):
    SECTION = "section", "Section heading"
    NOTE = "note", "Note"
    ITEM = "item", "Item"


class QuotationTemplateLine(AuditModel):
    template = models.ForeignKey(QuotationTemplate, on_delete=models.CASCADE, related_name="lines")
    position = models.PositiveIntegerField(default=1, help_text="Its place among the template's rows.")
    kind = models.CharField(max_length=8, choices=TemplateRowKind.choices, default=TemplateRowKind.ITEM)
    item = models.ForeignKey("inventory.Item", null=True, blank=True, on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=14, decimal_places=4, null=True, blank=True)
    unit_price = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True,
                                     help_text="Empty: the customer's price as the line is added.")
    text = models.TextField(blank=True, help_text="The heading or the note; for an item, its description.")

    class Meta:
        ordering = ["template", "position", "pk"]
        constraints = [
            models.CheckConstraint(check=Q(quantity__isnull=True) | Q(quantity__gt=0),
                                   name="template_row_quantity_positive"),
            models.CheckConstraint(check=Q(unit_price__isnull=True) | Q(unit_price__gte=0),
                                   name="template_row_price_not_negative"),
        ]

    def __str__(self):
        return f"{self.template}: {self.item or self.text[:40]}"

    def save(self, *args, **kwargs):
        self.text = (self.text or "").strip()
        if self.kind == TemplateRowKind.ITEM:
            if self.item_id is None or self.quantity is None:
                raise ValidationError({"item": ["An item row names the item and how many."]})
        else:
            if self.item_id is not None or self.quantity is not None or self.unit_price is not None:
                raise ValidationError({"kind": ["A heading or a note carries words, not an item."]})
            if not self.text:
                raise ValidationError({"text": ["Say what the heading or the note reads."]})
        super().save(*args, **kwargs)


ZERO = Decimal("0")


def quotation_rows(quotation):
    """The quotation as printed: ("text", QuotationText) and ("line", QuotationLine), in their places."""
    lines = list(quotation.lines.order_by("pk"))
    texts = list(quotation.texts.order_by("position", "pk"))
    rows, waiting = [], list(texts)
    for place, line in enumerate(lines, start=1):
        while waiting and waiting[0].position <= place:
            rows.append(("text", waiting.pop(0)))
        rows.append(("line", line))
    rows.extend(("text", text) for text in waiting)
    return rows
