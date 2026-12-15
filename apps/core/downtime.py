"""
When the server is down (the review panel's architect, item 8; g117): the server is the plant's one copy of the
books, and a truck does not wait for it. A desk writes its documents on paper from a book of numbers set aside
beforehand, in a series of their own, and enters each back when the server returns, with the number it was written
under and the day it was written.

A book is a run of numbers drawn from the document's downtime series (a DocumentSequence like any other, so no
number is drawn twice, and a book never overlaps another). Those numbers belong to nobody else: the ordinary series
goes on as it was. Entered back, a document keeps the number written on the paper; a leaf spoiled while it was
written is recorded as cancelled, so that GSTR-1's documents issued (table 13) lists the series with it, as the
portal asks of a gap. RUNBOOK.md, "When the server is down", is the procedure.
"""

import re

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone

from .models import AuditModel, DocumentNumbering, DocumentSequence, serialised, to_date

# The documents written from a book: (the series' name, its prefix, the right to enter one back).
KINDS = {
    "sales.invoice": ("Customer Invoices written while the server was down", "INV-D-", "sales.post_invoice"),
}
MOST_IN_A_BOOK = 200


class DowntimeBook(AuditModel):
    """A run of numbers of a document's downtime series, set aside beforehand for paper."""

    kind = models.CharField(max_length=64, choices=[(kind, name) for kind, (name, _, _) in KINDS.items()])
    year = models.PositiveIntegerField(help_text="The year its numbers carry: a book is used in the year it is issued.")
    first = models.PositiveIntegerField()
    last = models.PositiveIntegerField()
    note = models.CharField(max_length=255, blank=True, help_text="Where the paper book is kept, and who holds it.")

    class Meta:
        ordering = ["-year", "-first"]
        constraints = [
            models.CheckConstraint(condition=models.Q(last__gte=models.F("first")), name="downtime_book_in_order"),
        ]
        permissions = [("issue_downtimebook", "Can set aside a book of numbers for when the server is down")]

    def __str__(self):
        return f"{self.first_number()} to {self.last_number()}"

    @staticmethod
    def sequence_code(kind):
        return f"{kind}.downtime"

    def _sequence(self):
        return DocumentSequence.objects.get(code=self.sequence_code(self.kind))

    def first_number(self):
        return self._sequence()._format(self.first, self.year)

    def last_number(self):
        return self._sequence()._format(self.last, self.year)

    def numbers(self):
        sequence = self._sequence()
        return [sequence._format(place, self.year) for place in range(self.first, self.last + 1)]

    @classmethod
    def issue(cls, kind, count, by, note="", on_date=None):
        """
        `count` numbers of `kind`'s downtime series set aside, for the year of `on_date` (today): one book, its
        numbers drawn behind the company's numbering row as any document's are, so two books never share one.
        """
        if by is None or not by.has_perm("core.issue_downtimebook"):
            raise ValidationError("Setting a book of numbers aside is for someone who may.")
        if kind not in KINDS:
            raise ValidationError(f"Nothing is written from a book as {kind}: only {', '.join(KINDS)}.")
        try:
            count = int(count)
        except (TypeError, ValueError):
            raise ValidationError("Say how many numbers the book holds.")
        if not 1 <= count <= MOST_IN_A_BOOK:
            raise ValidationError(f"A book holds from 1 to {MOST_IN_A_BOOK} numbers: a long outage takes a second.")
        day = to_date(on_date) or timezone.localdate()
        name, prefix, _ = KINDS[kind]
        with transaction.atomic():
            DocumentNumbering.hold()
            sequence, _ = DocumentSequence.objects.get_or_create(
                code=cls.sequence_code(kind), defaults={"name": name, "prefix": prefix})
            places = [_place(sequence.next_value(day)) for _ in range(count)]
            return cls.objects.create(kind=kind, year=day.year, first=places[0], last=places[-1],
                                      note=" ".join((note or "").split())[:255])

    @classmethod
    def holding(cls, kind, number):
        """The book `number` was set aside in, as `kind`, or a refusal saying it was in none."""
        number = (number or "").strip()
        sequence = DocumentSequence.objects.filter(code=cls.sequence_code(kind)).first()
        match = re.search(r"(\d+)-(\d+)\D*$", number)
        if sequence is not None and match is not None:
            year, place = int(match.group(1)), int(match.group(2))
            book = cls.objects.filter(kind=kind, year=year, first__lte=place, last__gte=place).first()
            if book is not None and sequence._format(place, year) == number:
                return book
        raise ValidationError(f"{number or 'That'} is in no book set aside for when the server is down: enter it "
                              "as it was written on the paper, from a book issued before.")

    def refuse_written_already(self, number):
        """A number entered back once, or spoiled, is not entered again."""
        from django.apps import apps

        app_label, model = self.kind.split(".")
        if apps.get_model(app_label, model).objects.filter(number=number).exists():
            raise ValidationError(f"{number} is entered back already.")
        if self.spoiled.filter(number=number).exists():
            raise ValidationError(f"{number} was spoiled: it is not entered back.")

    @serialised()
    def spoil(self, number, by, on_date, reason):
        """A leaf spoiled while it was written: cancelled, so the series' count says so (GSTR-1 table 13)."""
        right = KINDS[self.kind][2]
        if by is None or not by.has_perm(right):
            raise ValidationError("Recording a spoiled leaf is for someone who enters the book back.")
        said = " ".join((reason or "").split())
        if not said:
            raise ValidationError("Say how the leaf was spoiled.")
        day = to_date(on_date)
        if day is None:
            raise ValidationError("Say the day the leaf was spoiled.")
        if day.year != self.year:
            raise ValidationError(f"{self} carries the year {self.year}: a leaf of it is spoiled in that year.")
        DocumentNumbering.hold()
        if type(self).holding(self.kind, number).pk != self.pk:
            raise ValidationError(f"{number} is in another book.")
        self.refuse_written_already(number)
        return SpoiledLeaf.objects.create(book=self, number=number, on_date=day, reason=said[:255])


class SpoiledLeaf(AuditModel):
    """A number of a downtime book spoiled on paper: never entered back, counted cancelled in its series."""

    book = models.ForeignKey(DowntimeBook, on_delete=models.PROTECT, related_name="spoiled", editable=False)
    number = models.CharField(max_length=32, unique=True, editable=False)
    on_date = models.DateField(editable=False)
    reason = models.CharField(max_length=255, editable=False)

    class Meta:
        ordering = ["number"]

    def __str__(self):
        return f"{self.number} spoiled"

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise ValidationError("A spoiled leaf is recorded once and kept as it was.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("A spoiled leaf is kept: the paper it records is spoiled for good.")


def _place(number):
    """'INV-D-2026-00012' -> 12."""
    return int(re.search(r"(\d+)\D*$", number).group(1))
