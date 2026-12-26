"""
A rate the law sets, from the day it applies: TCS (accounting.tcs.TcsRate)
and TDS (accounting.tds.TdsRate) keep theirs the one way, here, so the two
cannot drift.

Each rate is a row with the day it applies from, the rate on a party with a
PAN on file and on one without, and the accountant's confirmation. Nothing
is taken at a rate until it is confirmed: a figure seeded by a setup command
or typed by anyone else waits, and the document meanwhile is refused in
words rather than taxed at a guess. A rate something was taken at is a
fact: changing its figures is refused, and a new rate is a new row from the
day it applies. What a document took is kept on it, with the row, as the
rate stood (O233: TDS rates were a table of today's figures).
"""

import datetime
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Exists, OuterRef
from django.utils import timezone
from django.utils.dateparse import parse_date

from apps.core.models import lock_rows


def _same(stored, given):
    """Whether a figure as stored is the one a request read, given as text or as the value."""
    if given is None or given == "":
        return stored in (None, "")
    if isinstance(stored, Decimal):
        try:
            return Decimal(str(given)) == stored
        except InvalidOperation:
            return False
    if isinstance(stored, datetime.date):
        return (given if isinstance(given, datetime.date) else parse_date(str(given))) == stored
    return str(stored) == str(given)


class DatedRate:
    """
    The rules of a dated rate row. The model has `section` (its rates as
    `section.rates`), `applies_from`, `rate_percent`, `no_pan_rate_percent`,
    `confirmed_by` and `confirmed_on`, and names:
      FIGURES, the fields a confirmation vouches for;
      OPTIONAL_FIGURES, those of them a confirmation vouches for only where
        the reader names them (a figure added to the row after its screens
        and callers were written: the screen sends it, an older caller is not
        refused for not knowing it, L14);
      TAKEN_BY, the related name of what was taken at the rate, or a tuple of
        them where more than one kind of record is (L14: a deduction at the
        rate and one worked at its thresholds);
      TAKEN_WORDS, those documents in words ("Invoices collected").

    A row need not hang from a section: the GST figures (gst.figures) are
    keyed by what they are, the GST rates (gst.rates) by HSN. `standing()`
    reads any set of rows by the day; rate_standing() is it for a section.
    """

    FIGURES = ("section_id", "applies_from", "rate_percent", "no_pan_rate_percent")
    OPTIONAL_FIGURES = ()
    TAKEN_BY = ""
    TAKEN_WORDS = ""

    @classmethod
    def _taken_by(cls):
        return (cls.TAKEN_BY,) if isinstance(cls.TAKEN_BY, str) else tuple(cls.TAKEN_BY)

    def taken(self):
        return any(getattr(self, name).exists() for name in self._taken_by() if name)

    @classmethod
    def with_taken(cls, queryset):
        """
        The rows, each with `was_taken` asked in the one query: a list read `taken()` once a row, an EXISTS for
        each (O568). Only for what is shown; delete() asks again, as it is refused.
        """
        names = [name for name in cls._taken_by() if name]
        if not names:
            return queryset
        asked = None
        for name in names:
            relation = cls._meta.get_field(name)
            exists = Exists(relation.related_model._default_manager.filter(**{relation.field.name: OuterRef("pk")}))
            asked = exists if asked is None else asked | exists
        return queryset.annotate(was_taken=asked)

    def save(self, *args, **kwargs):
        if self._state.adding:
            return super().save(*args, **kwargs)
        # Under the row's lock, which a deduction or collection reading it holds too: edited as a bill
        # deducted, the deduction kept 2% on a row that then said 5% (review F4).
        with transaction.atomic():
            lock_rows(self, refresh=False)
            before = type(self).objects.get(pk=self.pk)
            changed = any(getattr(before, name) != getattr(self, name) for name in self.FIGURES)
            if changed and self.taken():
                raise ValidationError(f"{self.TAKEN_WORDS} at this rate; a new rate is a new row from the day "
                                      "it applies.")
            if changed:
                # A changed figure is a new figure: the accountant confirms it again.
                self.confirmed_by, self.confirmed_on = None, None
            return super().save(*args, **kwargs)

    def kept_because(self, taken=None):
        """
        Why the row may not be deleted, in words, or "" where it may. delete() refuses in these words and the
        screen reads them to offer Delete or not (O556), so the two cannot disagree. `taken` is whether it was
        taken, where a list asked it of every row at once (with_taken); asked here otherwise.
        """
        if taken is None:
            taken = self.taken()
        return f"{self.TAKEN_WORDS} at this rate; it stays." if taken else ""

    def delete(self, *args, **kwargs):
        if reason := self.kept_because():
            raise ValidationError(reason)
        return super().delete(*args, **kwargs)

    def confirm(self, user, seen=None):
        """
        The accountant's word that the rate is the law's: from now it is taken
        at. It vouches for the figures the accountant read (`seen`, as a request
        gives them; by default this row as it was read), and is refused if the
        row has changed since, or is confirmed already: a screen read at 2%,
        edited to 20% by another, then confirmed, confirmed 20% (review F9).
        """
        read = seen if seen is not None else {name: getattr(self, name) for name in self.FIGURES}
        with transaction.atomic():
            lock_rows(self, refresh=False)
            stored = type(self).objects.get(pk=self.pk)
            if stored.confirmed_on is not None:
                raise ValidationError(f"{stored} is already confirmed, on {stored.confirmed_on:%d %b %Y}.")
            moved = [name.removesuffix("_id").replace("_", " ") for name in self.FIGURES
                     if (name in read or name not in self.OPTIONAL_FIGURES)
                     and not _same(getattr(stored, name), read.get(name))]
            if moved:
                raise ValidationError(
                    f"{stored} is not what was read: its {', '.join(moved)} differ. Read it again, and confirm "
                    "what it says now.")
            stored.confirmed_by, stored.confirmed_on = user, timezone.localdate()
            super(DatedRate, stored).save(update_fields=["confirmed_by", "confirmed_on", "updated_at"])
        self.confirmed_by, self.confirmed_on = stored.confirmed_by, stored.confirmed_on

    def percent_for(self, pan):
        """The rate on a party with `pan` on file, or the no-PAN rate."""
        return self.rate_percent if pan else self.no_pan_rate_percent


def row_on(rows, day):
    """The row of `rows` that applies on `day`: the latest dated on or before it, confirmed or not; None before any."""
    return rows.filter(applies_from__lte=day).order_by("-applies_from", "-pk").first()


def standing(rows, day, what, taken, screen, figure=None):
    """
    The row of `rows` that applies on `day`, confirmed by the accountant; refused in words otherwise. A row
    dated after `day` never applies to it, however long after the day it was entered: the next budget's row
    leaves every document before it as it was. `what` names the figure ("GST interest under s.50(1)"), `taken`
    what is done at it, `screen` where it is kept, `figure(row)` the row's figure in words for a refusal.
    """
    row = row_on(rows, day)
    if row is None:
        raise ValidationError(f"{what} has no figure from {day:%d %b %Y} or before, so this cannot be worked: the "
                              f"accountant enters the figure the law sets and the day it applies from, under "
                              f"Settings > {screen}.")
    if row.confirmed_on is None:
        shown = f" at {figure(row)}" if figure is not None else ""
        raise ValidationError(
            f"{what}{shown} from {row.applies_from:%d %b %Y} is not confirmed by the accountant, so this cannot be "
            f"worked and nothing is {taken} at it yet: confirm it, or correct it, under Settings > {screen}.")
    return row


def rate_standing(section, day, tax, taken, screen):
    """
    The rate row of `section` that applies on `day`, confirmed by the
    accountant; refused in words otherwise. `tax` is "TCS" or "TDS", `taken`
    what is done at it ("collected", "deducted"), `screen` where it is kept.
    """
    # The words name the tax, its section and the screen it is confirmed on: a supply the law taxes at source
    # is never posted taking nothing (g22, integrator's decision), and the person refused must know where to go.
    rate = row_on(section.rates, day)
    if rate is None:
        raise ValidationError(f"{tax} under {section.code} has no rate from {day:%d %b %Y} or before, so this "
                              f"cannot be posted: the accountant enters the rate the law sets and the day it "
                              f"applies from, under Settings > {screen}.")
    if rate.confirmed_on is None:
        raise ValidationError(
            f"{tax} under {section.code} at {rate.rate_percent.normalize():f}% from {rate.applies_from:%d %b %Y} "
            f"is not confirmed by the accountant, so this cannot be posted and nothing is {taken} at it yet: "
            f"confirm it, or correct it, under Settings > {screen}.")
    return rate
