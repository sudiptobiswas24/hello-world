"""
Accruals that take themselves back.

An accrual books at the month's end what the month used and nobody has billed yet: the electricity of March,
read off the meter on the 31st, billed in April. On the first day of the next period it is taken back whole, so
April's bill lands on an account that already gave March its share and April reads only its own.

**Marked on the draft, dated as posted.** `JournalEntry.auto_reverse` is set on the draft. As it posts, the day it
reverses on is worked out and kept (`reverses_on`): the day after the accounting period covering it ends, or the
first of the next month where no period is drawn. Kept, because a period redrawn later must not move what a
posted entry said (CLAUDE.md, mistake 4).

**Taken back on its day, not before.** What is posted for a day has happened on it (day_that_has_come), so the
reversal is not posted ahead. The morning's `generate_recurring` posts every reversal whose day has come
(`post_due_reversals`), dated on that day however late the run; an accrual posted after its day reverses as it
posts. Its period's close refuses while one dated in it is still owed (`reversals_owed`), so a reversal can never be
shut out of the month it belongs to.

**Voiding one voids its reversal.** The reverse path is `void_accrual`, reached from the journal's own Reverse:
the accrual is reversed, and its automatic reversal with it when it stands, so neither period keeps half. Dated
on the accrual's day, March and April both come back to nothing. Before its day the reversal is never made at all.
The automatic reversal alone is refused (reverse_by_hand): taken back without its accrual, March's charge would be
in April twice.
"""

import calendar
import datetime

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.core.models import correction_date, lock_rows, takes_back, to_date


def next_period_start(day):
    """The first day of the period after the one `day` is in: after its AccountingPeriod, else the next month."""
    from .models import AccountingPeriod

    day = to_date(day)
    period = (AccountingPeriod.objects.filter(start_date__lte=day, end_date__gte=day)
              .order_by("start_date").first())
    if period is not None:
        return period.end_date + datetime.timedelta(days=1)
    last = calendar.monthrange(day.year, day.month)[1]
    return day.replace(day=last) + datetime.timedelta(days=1)


def _still_owed(accrual):
    from .models import JournalEntry

    return (accrual.posted and accrual.auto_reverse
            and not JournalEntry.objects.filter(accrual=accrual).exists()
            and not JournalEntry.objects.filter(reverses=accrual).exists())


@takes_back
def take_back_on_its_day(accrual):
    """
    Post `accrual`'s automatic reversal on the day it said, once that day has come; None if it is made already,
    or the accrual was voided before its day. The accrual's row is held first, so a void at the same moment
    waits, and reads the reversal this made.
    """
    from .models import JournalEntry, JournalLine

    with transaction.atomic():
        lock_rows(accrual)
        if not _still_owed(accrual):
            return None
        day = accrual.reverses_on
        if day > timezone.localdate():
            raise ValidationError(f"JE-{accrual.pk} reverses on {day}: that day has not come.")
        reversal = JournalEntry.objects.create(
            date=day, reference=accrual.reference,
            memo=f"Automatic reversal of JE-{accrual.pk}" + (f": {accrual.memo}" if accrual.memo else ""),
            accrual=accrual)
        for line in accrual.lines.all():
            JournalLine.objects.create(
                entry=reversal, account=line.account, party=line.party, debit=line.credit, credit=line.debit,
                description=line.description, cost_centre=line.cost_centre)
        reversal.post()
        return reversal


def post_due_reversals(as_of=None):
    """
    (made, refused): every accrual whose day has come by `as_of` taken back, and [(JE-n, why)] for each refused
    (its day's period closed, an account since switched off). One refusal does not stop the rest.
    """
    from .models import JournalEntry

    as_of = to_date(as_of) or timezone.localdate()
    made, refused = [], []
    due = (JournalEntry.objects.filter(posted=True, auto_reverse=True, reverses_on__lte=as_of,
                                       automatic_reversal__isnull=True, reversed_by__isnull=True)
           .order_by("reverses_on", "pk"))
    for accrual in due:
        try:
            with transaction.atomic():
                reversal = take_back_on_its_day(accrual)
        except ValidationError as why:
            refused.append((f"JE-{accrual.pk}", " ".join(why.messages)))
            continue
        if reversal is not None:
            made.append(reversal)
    return made, refused


def void_accrual(accrual, memo="", on_date=None):
    """
    Take back an accrual and, where it stands, its automatic reversal: the accrual's reversal is dated `on_date`
    (from the accrual's day to today; blank is today), the automatic reversal's no earlier than its own day.
    Returns the accrual's reversal. Called from reverse_by_hand, which holds the accrual's row.
    """
    from .models import JournalEntry

    accrual.refuse_reversing_what_a_statement_shows()
    day = correction_date(on_date, accrual.date, f"JE-{accrual.pk} is not voided on", "it is dated")
    automatic = JournalEntry.objects.filter(accrual=accrual).first()
    if automatic is not None:
        lock_rows(automatic)
        automatic.refuse_reversing_what_a_statement_shows()
    said = memo or f"Void of the accrual JE-{accrual.pk}"
    voided = accrual.create_reversal(entry_date=day, memo=said)
    if automatic is not None:
        automatic.create_reversal(
            entry_date=correction_date(max(day, automatic.date), automatic.date,
                                       f"JE-{automatic.pk} is not voided on", "it is dated"),
            memo=f"{said} (its automatic reversal JE-{automatic.pk})")
    return voided


def reversals_owed(period):
    """Close check: accruals that reverse on a day in `period` and have not been taken back yet."""
    from .models import JournalEntry

    owed = list(JournalEntry.objects.filter(
        posted=True, auto_reverse=True, reverses_on__gte=period.start_date, reverses_on__lte=period.end_date,
        automatic_reversal__isnull=True, reversed_by__isnull=True).order_by("reverses_on", "pk"))
    if not owed:
        return []
    named = ", ".join(f"JE-{entry.pk} on {entry.reverses_on}" for entry in owed[:10])
    return [f"{len(owed)} accrual(s) reverse in it and have not been taken back: {named}. The morning's "
            "generate_recurring posts them on their day; run it, or void the accrual."]
