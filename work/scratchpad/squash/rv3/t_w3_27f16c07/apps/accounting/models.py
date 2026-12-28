from decimal import ROUND_HALF_UP, Decimal

import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q, Sum
from django.utils import timezone

UDYAM = re.compile(r"^UDYAM-[A-Z]{2}-[0-9]{2}-[0-9]{7}$")

from apps.core.models import (
    numbering_first,
    correction_date,
    AuditModel,
    answer_to_its_document,
    documents_it_answers_to,
    lock_rows,
    row_lock_query,
    Country,
    Currency,
    DocumentSequence,
    Party,
    serialised,
    to_date,
)

CENTS = Decimal("0.01")


from apps.core.models import takes_back  # noqa: E402  (O354: a correction step)

def round_money(amount):
    return amount.quantize(CENTS, rounding=ROUND_HALF_UP)


class AccountType(models.TextChoices):
    ASSET = "asset", "Asset"
    LIABILITY = "liability", "Liability"
    EQUITY = "equity", "Equity"
    INCOME = "income", "Income"
    EXPENSE = "expense", "Expense"


class Account(AuditModel):
    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=255)
    account_type = models.CharField(max_length=16, choices=AccountType.choices)
    parent = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="children"
    )
    currency = models.ForeignKey(
        Currency,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="accounts",
        help_text="Defaults to the company's base currency if unset.",
    )
    is_active = models.BooleanField(default=True)
    holds_money = models.BooleanField(
        default=False,
        help_text="A bank, cash box, card or overdraft: what payments, claims and challans are paid "
                  "from or into. Nothing else is offered as one.")
    schedule_heading = models.CharField(
        max_length=40, blank=True, default="",
        help_text="The Schedule III heading the annual accounts report it under (accounting/annual.py). Blank "
                  "is its parent's, else one worked out from what it is used for, listed for the accountant to "
                  "confirm.")
    reconciled_from = models.DateField(
        null=True, blank=True,
        help_text="For a bank: the day its statements are reconciled from. What it moved before then is taken "
                  "as cleared by then, but for what is listed as outstanding at it; nothing new is dated before it.")
    number_at_bank = models.CharField(
        max_length=34, blank=True, default="",
        help_text="For a bank: the account's number at the bank, which its bulk payment files pay from.")

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return f"{self.code} - {self.name}"

    def clean(self):
        self._check_tree()
        self._check_money()
        self._check_currency()

    def _check_currency(self):
        """
        The currency an account is kept in is what its posted amounts were written in, as its type and
        whether it holds money are (O282): a rupee bank turned dollar reads its rupees as dollars and
        refuses the payments it carried. Unset is the base currency, so setting it to the base is no change.
        """
        if self.pk is None:
            return
        from apps.core.models import Company

        before = Account.objects.filter(pk=self.pk).values_list("currency_id", flat=True).first()
        company = Company.objects.order_by("pk").values_list("base_currency_id", flat=True).first()
        if (before or company) == (self.currency_id or company):
            return
        # Held as _check_money holds it: a payment through it holds the row while it posts.
        list(row_lock_query(Account, self.pk))
        if JournalLine.objects.filter(account_id=self.pk, entry__posted=True).exists():
            raise ValidationError({"currency": [
                f"{self} has posted entries in the currency it was kept in; they would be read in another. "
                "Open a new account in the new currency instead."]})

    @transaction.atomic
    def save(self, *args, **kwargs):
        # In save() as well: ModelSerializer never calls clean(), and the
        # office writes through the API. Only the admin ever asked this.
        self._check_tree()
        self._check_money()
        self._check_currency()
        self._check_cut_off()
        from .annual import refuse_a_heading_on_the_wrong_side

        refuse_a_heading_on_the_wrong_side(self.account_type, self.schedule_heading)
        super().save(*args, **kwargs)

    def _check_cut_off(self):
        """
        The day a bank's statements are reconciled from (O615). Every statement of the account reads it, a
        closed one too, so it moves only while none is closed; never past the start of a statement the account
        already has, nor to or before the day of an item listed as outstanding at it; and it is not cleared
        while one is listed. Only money is reconciled with a bank's statements.
        """
        day = to_date(self.reconciled_from) if self.reconciled_from else None
        self.reconciled_from = day
        if day is not None and not self.holds_money:
            raise ValidationError({"reconciled_from": [
                "Only a bank, cash or card account is reconciled with statements; mark it as one first."]})
        if self.pk is None:
            return
        before = Account.objects.filter(pk=self.pk).values_list("reconciled_from", flat=True).first()
        if day == before:
            return
        # The account held, then its statements, against close() (which holds its statement as it reads the
        # cut-off) and a statement saved meanwhile (which holds the account as it asks).
        list(row_lock_query(Account, self.pk))
        statements = list(BankStatement.objects.filter(bank_account_id=self.pk))
        lock_rows(*statements)
        closed = min((statement for statement in statements if statement.closed), default=None,
                     key=lambda statement: statement.end_date)
        if closed is not None:
            raise ValidationError({"reconciled_from": [
                f"{closed} is closed, reconciled from {before or 'the first entry'}; reopen it to move the day."]})
        if day is None:
            if self.cut_off_items.exists():
                raise ValidationError({"reconciled_from": [
                    f"Items are listed as outstanding at {before}; remove them before clearing the day."]})
            return
        early = min((statement for statement in statements if statement.start_date < day), default=None,
                    key=lambda statement: statement.start_date)
        if early is not None:
            raise ValidationError({"reconciled_from": [
                f"{early} starts on {early.start_date}, before {day}: statements are reconciled from the day on."]})
        late = self.cut_off_items.filter(date__gte=day).order_by("date", "pk").first()
        if late is not None:
            raise ValidationError({"reconciled_from": [
                f"{late} is listed as outstanding at the cut-off and was written on {late.date}; the day comes "
                "after what was outstanding at it."]})

    def _check_money(self):
        """
        Money is an asset or a liability (a card or an overdraft is owed).
        Once anything is posted to an account it stays what it was: the
        payments through it, and the documents owed on it, were read by it.
        """
        from .money import purposes_kept_on

        if self.holds_money and self.account_type not in (AccountType.ASSET, AccountType.LIABILITY):
            raise ValidationError({"holds_money": [
                "A bank, cash or card account is an asset, or a liability (a card, an overdraft)."]})
        if self.pk is None:
            return
        before = Account.objects.filter(pk=self.pk).values_list("holds_money", flat=True).first()
        if before is None or before == self.holds_money:
            return
        # FOR UPDATE, which waits for a payment holding it as money (money.hold_money_account), and
        # then asked: unlocked, it was unmarked as a payment posted through it (O16).
        list(row_lock_query(Account, self.pk))
        if JournalLine.objects.filter(account=self, entry__posted=True).exists():
            was = "a bank, cash or card account" if before else "not one"
            raise ValidationError({"holds_money": [
                f"{self} has posted entries as {was}. What it was is what they were read as; "
                "open a new account instead."]})
        kept = purposes_kept_on(self) if self.holds_money else ""
        if kept:
            raise ValidationError({"holds_money": [
                f"{self} is the {kept}; money does not move through it."]})

    def _check_tree(self):
        # Each beside the field it is about, so the form that made the
        # choice shows it there and not only in a passing notice.
        if self.parent_id and self.parent_id == self.pk:
            raise ValidationError({"parent": ["An account cannot be its own parent."]})
        if self.parent_id and self.parent.account_type != self.account_type:
            raise ValidationError({"parent": ["A sub-account must have the same account_type as its parent."]})
        # Its own parent at one remove is still its own parent: the chart
        # would have no top, and every report that walks it would not end.
        # The loop closes on this account, read back; the one chosen is
        # what is already under it.
        seen, above = {self.pk}, self.parent
        while above is not None and self.pk is not None:
            if above.pk in seen:
                raise ValidationError({"parent": [
                    f"{self.parent} is already under {self}; it cannot also be above it."]})
            seen.add(above.pk)
            above = above.parent
        if self.pk:
            before = Account.objects.filter(pk=self.pk).values_list("account_type", flat=True).first()
            if before and before != self.account_type:
                if self.children.exclude(account_type=self.account_type).exists():
                    raise ValidationError({"account_type": [
                        "Its sub-accounts are of the old type; change them first."]})
                if JournalLine.objects.filter(account=self, entry__posted=True).exists():
                    raise ValidationError({"account_type": [
                        f"{self} has posted entries, reported as {before}. Changing its type would "
                        "move them between the statements; open a new account instead."]})


class AccountingPeriod(AuditModel):
    """
    A span of time the books have been reported for, and may be closed
    against.

    Financial statements that can change after they are issued are not
    statements. A close is the only thing standing between a signed-off
    month and somebody back-dating an invoice into it.
    """

    name = models.CharField(max_length=64)
    start_date = models.DateField()
    end_date = models.DateField()
    closed = models.BooleanField(default=False)
    closed_at = models.DateTimeField(null=True, blank=True, editable=False)
    closed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
    )
    note = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-start_date"]
        permissions = [("close_accountingperiod", "Can close and reopen accounting periods")]
        constraints = [
            models.UniqueConstraint(
                fields=["start_date", "end_date"], name="one_period_per_span"
            ),
        ]

    def __str__(self):
        return self.name

    def clean(self):
        self._check_span()

    def save(self, *args, **kwargs):
        # In save() as well: ModelSerializer never calls clean(), and the
        # office writes through the API. Only the admin ever asked this.
        self._check_span()
        super().save(*args, **kwargs)

    def _check_span(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError("A period cannot end before it starts.")
        if self.pk:
            before = AccountingPeriod.objects.filter(pk=self.pk).values(
                "start_date", "end_date", "closed").first()
            if before and before["closed"] and self.closed and (
                    before["start_date"], before["end_date"]) != (self.start_date, self.end_date):
                raise ValidationError(f"{self} is closed; reopen it before moving its dates.")
        overlapping = AccountingPeriod.objects.filter(
            start_date__lte=self.end_date, end_date__gte=self.start_date
        ).exclude(pk=self.pk)
        if overlapping.exists():
            raise ValidationError(
                f"This overlaps {overlapping.first()}. Periods that overlap would let one "
                "close while the other stays open, which locks nothing."
            )

    def covers(self, on_date):
        on_date = to_date(on_date)
        return self.start_date <= on_date <= self.end_date

    @serialised("closed")
    def delete(self, *args, **kwargs):
        # Deleting a closed period would unlock its months as a side
        # effect of tidying up; unlocking is a decision, made by reopening.
        if self.closed:
            raise ValidationError(f"{self} is closed; reopen it before deleting it.")
        super().delete(*args, **kwargs)

    @classmethod
    def blocking(cls, on_date, lock=False):
        """
        The closed period covering this date, if any. `lock`: the periods
        covering it held until the caller's transaction ends, so a close
        cannot land between a posting's check and its commit.
        """
        on_date = to_date(on_date)
        if on_date is None:
            return None
        covering = cls.objects.filter(start_date__lte=on_date, end_date__gte=on_date)
        if lock:
            numbering_first()  # a raw row lock, after the company's numbering row (O257)
            covering = covering.select_for_update(no_key=True)
        return next((period for period in covering.order_by("pk") if period.closed), None)

    @classmethod
    def refuse_closed(cls, on_date, doing):
        """
        Refuse `doing` on a day a closed period covers: the one period check.

        JournalEntry.post() asks it of every entry. A document that posts no
        entry but is reported to the government all the same (a job-work
        challan and the losses on it, on ITC-04) asks it itself, as it is
        issued and as it is withdrawn: nothing else would, and the closed
        half-year's return would change under it. `doing` says what is
        refused, "JWC-2026-00001 is not issued on 2026-05-15".
        """
        blocking = cls.blocking(on_date, lock=True)
        if blocking is not None:
            raise ValidationError(
                f"{blocking} is closed: {doing}. Nothing further is dated into it; "
                "date it in an open period, or reopen that one."
            )

    @serialised("closed")
    def close(self, by=None, note=""):
        """
        Lock the period. Refused while a module that posts into it says
        something it owes the period is not in yet (CLOSE_CHECKS): closed
        with its depreciation uncharged, January could never be charged,
        and every asset's month-end run stopped on it (O29).
        """
        if self.closed:
            raise ValidationError("This period is already closed.")
        owed = [said for ask in CLOSE_CHECKS for said in ask(self)]
        if owed:
            raise ValidationError(f"{self} cannot close yet. " + " ".join(owed))
        self.closed = True
        self.closed_at = timezone.now()
        self.closed_by = by
        self.note = note[:255] or self.note
        self.save(update_fields=["closed", "closed_at", "closed_by", "note", "updated_at"])

    @serialised("closed")
    def reopen(self, by=None, note=""):
        """
        Unlock a closed period.

        Deliberately possible and deliberately permissioned: books do get
        reopened, and a system that makes it impossible gets worked around
        by back-dating into the next period instead, which is worse.
        """
        if not self.closed:
            raise ValidationError("This period is not closed.")
        self.closed = False
        self.closed_at = None
        self.closed_by = by
        self.note = note[:255] or self.note
        self.save(update_fields=["closed", "closed_at", "closed_by", "note", "updated_at"])


# What a period's close asks of the modules that post into it: each
# `ask(period)` answers [sentence, ...] for what it still owes the period,
# [] for nothing. Registered by the module (assets: depreciation), since
# accounting may not import it.
CLOSE_CHECKS = []


def register_close_check(ask):
    if ask not in CLOSE_CHECKS:
        CLOSE_CHECKS.append(ask)


# Draft documents that post into the books on their own date (O361): each
# (model, date field, what one is called, what still makes it a draft). A
# period closes with none of them dated in it, or the draft could only ever
# be posted on another day than the one it says. Registered by the module
# that owns the document, as CLOSE_CHECKS are; one close check asks them all.
DATED_DRAFTS = []


def register_dated_draft(model, date_field, called, draft=None):
    """
    `called(document)` names one ("invoice", "credit note"); `draft` is the Q
    that still makes a row a draft: `posted=False` unless the model keeps a
    status instead.
    """
    if not any(kept[0] is model and kept[1] == date_field for kept in DATED_DRAFTS):
        DATED_DRAFTS.append((model, date_field, called, draft if draft is not None else Q(posted=False)))


def drafts_owed(period, shown=10):
    """
    [sentence]: draft documents dated in `period`, named by type, number (or id) and date, for its close to
    refuse on (O361). Posting one, moving it to a date outside the period or deleting it takes it off the list.
    """
    found = []
    for model, date_field, called, draft in DATED_DRAFTS:
        rows = model.objects.filter(draft, **{f"{date_field}__gte": period.start_date,
                                              f"{date_field}__lte": period.end_date})
        found += [(getattr(row, date_field), called(row), getattr(row, "number", "") or f"id {row.pk}")
                  for row in rows.order_by(date_field, "pk")]
    if not found:
        return []
    found.sort(key=lambda row: (row[0], row[1], str(row[2])))
    listed = "; ".join(f"{called} {number} dated {day}" for day, called, number in found[:shown])
    more = f"; and {len(found) - shown} more" if len(found) > shown else ""
    return [f"{len(found)} draft document(s) are dated in it: {listed}{more}. "
            "Post each, move it to a date outside the period, or delete it."]


register_close_check(drafts_owed)


def refuse_switched_off(lines):
    """
    An account or cost centre switched off takes nothing new (O283): its flag was read by the money
    pickers and nothing else, so a retired revenue account still took every invoice. What takes back an
    earlier posting (a reversal, a note, a void, a return: what runs under apps.core.models.takes_back)
    is not new, and is not asked.
    """
    from apps.core.models import is_taking_back

    lines = list(lines)
    off = [line for line in lines
           if not line.account.is_active or (line.cost_centre_id and not line.cost_centre.is_active)]
    if not off or is_taking_back():
        return
    line = off[0]
    if not line.account.is_active:
        raise ValidationError(
            f"{line.account} is switched off; it takes nothing new. Post to the account that replaced "
            "it, or switch it on again.")
    raise ValidationError({"cost_centre": [
        f"{line.cost_centre} is switched off; it takes no new line. Switch it on again to use it."]})


class JournalEntry(AuditModel):
    """
    A single balanced transaction. Draft entries (posted=False) may be
    freely edited. Once posted, an entry and its lines are immutable —
    correcting a mistake means posting a reversing entry, never editing
    history. That immutability is enforced in save()/delete() below, not
    just by convention.
    """

    date = models.DateField()
    reference = models.CharField(max_length=64, blank=True)
    memo = models.TextField(blank=True)
    posted = models.BooleanField(default=False)
    posted_at = models.DateTimeField(null=True, blank=True)
    reverses = models.ForeignKey(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="reversed_by"
    )
    recurring_journal = models.ForeignKey(
        "accounting.RecurringJournal", null=True, blank=True, on_delete=models.PROTECT, related_name="entries",
        help_text="The schedule this entry was taken from (recurring.py), if any.",
    )
    auto_reverse = models.BooleanField(
        default=False,
        help_text="An accrual: the entry takes itself back on the first day of the next period (accruals.py).")
    reverses_on = models.DateField(
        null=True, blank=True, editable=False,
        help_text="The day an accrual takes itself back, kept as it was posted: the periods may be redrawn later.")
    accrual = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="automatic_reversal",
        editable=False, help_text="On an automatic reversal: the accrual it takes back on its day.")

    class Meta:
        verbose_name_plural = "journal entries"
        ordering = ["-date", "-id"]
        indexes = [models.Index(fields=["date", "id"], name="journal_entry_by_date")]
        permissions = [("post_journalentry", "Can post and reverse journal entries")]

    def __str__(self):
        return f"JE-{self.pk} {self.date} {self.memo[:40]}"

    def _was_posted_in_db(self):
        if not self.pk:
            return False
        return JournalEntry.objects.filter(pk=self.pk, posted=True).exists()

    def save(self, *args, **kwargs):
        if self._was_posted_in_db():
            raise ValidationError(
                "This journal entry is posted and immutable. Create a reversing entry instead."
            )
        super().save(*args, **kwargs)

    @serialised("posted")
    def delete(self, *args, **kwargs):
        if self.posted or self._was_posted_in_db():
            raise ValidationError(
                "Posted journal entries cannot be deleted. Create a reversing entry instead."
            )
        super().delete(*args, **kwargs)

    def recorded_by(self):
        """
        The document that posted this entry and keeps it, if any: it is
        corrected there, by a credit note, a void or a return. Reversed
        from the journal, an invoice still read as owed while receivables
        said nothing was, and a payment could no longer be voided.

        Asked of every model that points at an entry, so a document added
        later is covered the day it keeps its entry.
        """
        for model, field in entry_keepers():
            found = model._base_manager.filter(**{field: self}).first()
            if found is not None:
                return found
        return None

    @serialised("posted")
    @takes_back
    def reverse_by_hand(self, memo="", on_date=None):
        """
        A person's reversal, from the journal: only of an entry no document keeps, and never of a reversal.
        `on_date`: the day it is dated, from the entry's own day to today (correction_date); blank is today.
        An accrual is voided with its automatic reversal (accruals.void_accrual).
        """
        document = self.recorded_by()
        if document is not None:
            raise ValidationError(
                f"JE-{self.pk} was posted by {document._meta.verbose_name} {document}: correct it there "
                "(a credit note, a void, a return), not by reversing its entry."
            )
        # As the journal screen already offers it. A document corrected twice keeps only its
        # latest reversal, so the earlier one belongs to nothing; reversed by hand it put back
        # a payment, a close or a disposal its document had taken back.
        if self.reverses_id is not None:
            raise ValidationError(
                f"JE-{self.pk} reverses JE-{self.reverses_id}. To stand again, JE-{self.reverses_id} is "
                "posted again as an entry of its own, not by reversing its reversal."
            )
        # An accrual's automatic reversal is taken back with its accrual, never alone: alone, the accrual would
        # stand twice over in the next period (accruals.py).
        if self.accrual_id is not None:
            raise ValidationError(
                f"JE-{self.pk} is the automatic reversal of the accrual JE-{self.accrual_id}. Void JE-{self.accrual_id}"
                ", which takes back both.")
        if self.auto_reverse:
            from .accruals import void_accrual

            return void_accrual(self, memo=memo, on_date=on_date)
        self.refuse_reversing_what_a_statement_shows()
        return self.create_reversal(
            entry_date=None if on_date is None else correction_date(
                on_date, self.date, f"JE-{self.pk} is not reversed on", "it is dated"),
            memo=memo)

    def refuse_reversing_what_a_statement_shows(self):
        # A bank's statement line says it showed this entry (O614): reversed, the line would say the bank moved
        # money the books no longer hold, and the reversal would wait for a statement that never shows it.
        shown = BankStatementLine.objects.filter(booked_entry=self).select_related("statement").first()
        if shown is not None:
            raise ValidationError(
                f"JE-{self.pk} is matched to a line of {shown.statement}; unmatch it there before reversing it.")
        cancels = BankCutOffItem.objects.filter(cancelled_by=self).first()
        if cancels is not None:
            raise ValidationError(f"JE-{self.pk} cancels {cancels}, outstanding at the cut-off; take the "
                                  "cancellation back there before reversing it.")

    def total_debit(self):
        return self.lines.aggregate(total=Sum("debit"))["total"] or Decimal("0")

    def total_credit(self):
        return self.lines.aggregate(total=Sum("credit"))["total"] or Decimal("0")

    def is_balanced(self):
        debit = self.total_debit()
        return debit > 0 and debit == self.total_credit()

    @serialised("posted")
    def post(self, opening_balance=False, correcting=False, in_its_currency=False):
        """
        `in_its_currency`: the entry moves an account kept in another currency (an EEFC account) in that
        currency, as a payment through it does, or values it at a rate, as a restatement does. Any other entry
        carries base money only and is refused on such an account (O24): asked here, every path is asked, not
        only the journal keyed by hand. A reversal takes back what was let through, so it is let through too.

        `opening_balance`: the entry is an open invoice or bill brought in from the old system, which
        keeps the date it was issued on, before the books opened (O281). Nothing else is dated then.

        `correcting`: the entry takes back what an earlier one posted (a credit or debit note), so an
        account or cost centre switched off since still takes it (O283), as a reversal does.
        """
        if self.posted:
            raise ValidationError("This journal entry is already posted.")
        if self.auto_reverse and (self.reverses_id or self.accrual_id):
            raise ValidationError("A reversal does not take itself back again; only an accrual reverses itself.")
        # The one chokepoint every module posts through, so the period
        # lock only has to be enforced here. A guard per document type
        # would be six guards, and the seventh would be forgotten. What
        # posts no entry asks the same rule itself (refuse_closed).
        AccountingPeriod.refuse_closed(self.date, f"an entry is not posted on {to_date(self.date)}")
        # The opening balances stand at the day the books opened; an entry dated before it would move a
        # position the opening import fixed, in books that had not opened (O281).
        books = BooksOpening.get()
        if books is not None and not opening_balance and to_date(self.date) < books.opened_on:
            raise ValidationError(
                f"The books opened on {books.opened_on}; an entry is not posted on {to_date(self.date)}, before "
                "them. Only an open invoice or bill brought in from the old system keeps an earlier date.")
        # A bank reconciled from a day took what it moved before then as cleared by then (O615): an entry dated
        # before it would read as cleared though no statement showed it. Asked here, every path is asked: a
        # payment, its void, a challan, a reversal, a journal keyed by hand.
        reconciled = (Account.objects.filter(lines__entry=self, reconciled_from__gt=to_date(self.date))
                      .order_by("code").first())
        if reconciled is not None:
            raise ValidationError(
                f"{reconciled} is reconciled with its statements from {reconciled.reconciled_from}: what it moved "
                f"before then is taken as cleared, so nothing new is dated before it. Date this on or after "
                f"{reconciled.reconciled_from}.")
        if not correcting and self.reverses_id is None:
            refuse_switched_off(self.lines.select_related("account", "cost_centre"))
        if not in_its_currency and self.reverses_id is None:
            self.refuse_accounts_in_another_currency(keyed_by_hand=False)
        if not self.is_balanced():
            raise ValidationError(
                f"Cannot post an unbalanced entry (debit={self.total_debit()}, "
                f"credit={self.total_credit()})."
            )
        self.posted = True
        self.posted_at = timezone.now()
        fields = ["posted", "posted_at", "updated_at"]
        if self.auto_reverse:
            # Kept as posted (mistake 4): a period redrawn later does not move the day an accrual said it reverses.
            from .accruals import next_period_start

            self.reverses_on = next_period_start(self.date)
            fields.append("reverses_on")
        super(JournalEntry, self).save(update_fields=fields)
        if self.auto_reverse and self.reverses_on <= timezone.localdate():
            # An accrual posted late, its reversal's day already come: taken back now, not at tomorrow's run.
            from .accruals import take_back_on_its_day

            take_back_on_its_day(self)

    def refuse_accounts_in_another_currency(self, keyed_by_hand=True):
        """
        Asked of an entry keyed by hand (review F8): a journal line carries base money only, so it is not
        posted to an account kept in another currency (an EEFC account), whose movements are payments in
        that currency (O24). Documents that move money through such an account post in its currency.
        """
        from apps.core.models import Company

        base = Company.get().base_currency_id
        for line in self.lines.select_related("account__currency"):
            account = line.account
            if account.currency_id and account.currency_id != base:
                raise ValidationError(
                    f"{account.code} {account.name} is kept in {account.currency.code}; "
                    f"{'an entry keyed by hand' if keyed_by_hand else 'this entry'} carries base money only, so it "
                    f"is not posted to it. Record the movement as a payment in {account.currency.code}.")

    @serialised("posted")
    @takes_back
    def create_reversal(self, entry_date=None, memo=""):
        if not self.posted:
            raise ValidationError("Only a posted journal entry can be reversed.")
        # Nothing asked before: reversing an entry twice through the API
        # took it back twice, and a second click was all it needed.
        # Asked of the database after the lock, not of self.reversed_by: a
        # list that prefetched the reversals answers from what it read
        # before the lock, and a reversal committed since would be missed.
        standing = list(JournalEntry.objects.filter(reverses=self).values_list("pk", flat=True))
        if standing:
            raise ValidationError(
                f"JE-{self.pk} has already been reversed by "
                f"{', '.join(f'JE-{pk}' for pk in standing)}."
            )
        # Undated, as the journal's own Reverse leaves it, a reversal is dated by correction_date (O657): today,
        # or the entry's own day while that is still to come. Taken as today, a reversal of an accrual dated the
        # 28th stood on the 8th, twenty days before what it took back. A caller that names its day has asked
        # the rule for it already, each in its own words.
        reversal = JournalEntry.objects.create(
            date=entry_date or correction_date(None, self.date, f"JE-{self.pk} is not reversed on", "it is dated"),
            reference=self.reference,
            memo=memo or f"Reversal of JE-{self.pk}",
            reverses=self,
        )
        reversal.write_lines_taking_back(self)
        reversal.post()
        return reversal

    def write_lines_taking_back(self, entry):
        """
        This entry's lines: each of `entry`'s, the other way, saying why it is taken back and what. The one place a
        reversal's lines are written; a test (tests_reversal_lines) refuses any other line written as another's
        credit for its debit.

        The ledger prints a line's description before the entry's memo: copied as it was, a returned cheque's void
        read 'Payment PAY-2026-00022' exactly as its deposit did, the other way (drive acct8), and an accrual's
        automatic reversal and a restatement's void did the same while each wrote its own. With no description of
        its own a line says nothing, and the memo, which the ledger prints in its place, says it.
        """
        for line in entry.lines.all():
            JournalLine.objects.create(
                entry=self, account=line.account, party=line.party, debit=line.credit, credit=line.debit,
                description=f"{self.memo} ({line.description})"[:255] if line.description else "",
                cost_centre=line.cost_centre,
            )


class JournalLine(AuditModel):
    entry = models.ForeignKey(JournalEntry, related_name="lines", on_delete=models.CASCADE)
    account = models.ForeignKey(Account, related_name="lines", on_delete=models.PROTECT)
    party = models.ForeignKey(
        Party, null=True, blank=True, on_delete=models.PROTECT, related_name="journal_lines"
    )
    debit = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"))
    credit = models.DecimalField(max_digits=18, decimal_places=2, default=Decimal("0"))
    description = models.CharField(max_length=255, blank=True)
    cost_centre = models.ForeignKey(
        "accounting.CostCentre", null=True, blank=True, on_delete=models.PROTECT, related_name="lines",
        help_text="The centre that incurred a cost, stamped when the line was posted (analytic.py).",
    )

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=~(Q(debit__gt=0) & Q(credit__gt=0)),
                name="line_not_both_debit_and_credit",
            ),
            models.CheckConstraint(
                check=Q(debit__gte=0) & Q(credit__gte=0),
                name="line_amounts_non_negative",
            ),
        ]

    def __str__(self):
        return f"{self.account} D{self.debit}/C{self.credit}"

    def clean(self):
        if self.debit and self.credit:
            raise ValidationError("A journal line cannot have both a debit and a credit.")
        if not self.debit and not self.credit:
            raise ValidationError("A journal line must have either a debit or a credit.")

    def locked_before_it(self):
        """The entries it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        return documents_it_answers_to(self, "entry")

    # Where it is going and where it has been, both held and both asked of the database: moved out of
    # a posted entry into a draft, a line left an invoice's entry unbalanced and its amount off the
    # ledger. Held, because post() holds the entry while it totals the lines: asked unlocked, a line
    # could be added as the entry posted (O125).
    @transaction.atomic
    def save(self, *args, **kwargs):
        answer_to_its_document(
            self, "entry", "Cannot modify a line on a posted journal entry. Create a reversing entry instead.")
        # Asked where the centre is chosen too, so the line is refused beside its field (O283).
        if self.cost_centre_id and (self.pk is None or "cost_centre" in (kwargs.get("update_fields") or ["cost_centre"])):
            from .analytic import CostCentre

            if (not CostCentre.objects.filter(pk=self.cost_centre_id, is_active=True).exists()
                    and not JournalEntry.objects.filter(pk=self.entry_id, reverses__isnull=False).exists()):
                refuse_switched_off([self])
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        answer_to_its_document(
            self, "entry", "Cannot delete a line on a posted journal entry. Create a reversing entry instead.")
        super().delete(*args, **kwargs)


class TaxComputation(models.TextChoices):
    PERCENTAGE = "percentage", "Percentage of base"
    FIXED = "fixed", "Fixed amount per unit"


class TaxScope(models.TextChoices):
    SALES = "sales", "Sales only"
    PURCHASE = "purchase", "Purchases only"
    BOTH = "both", "Sales and purchases"


class TaxGroup(AuditModel):
    """Groups taxes for summary lines and reporting (e.g. 'VAT 20%')."""

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=128)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return self.name


class Tax(AuditModel):
    """
    A single tax rate. Lives in Accounting rather than Core because a tax
    is meaningless without the GL accounts it posts to, and Core must not
    depend on Accounting.
    """

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=128)
    group = models.ForeignKey(
        TaxGroup, null=True, blank=True, on_delete=models.PROTECT, related_name="taxes"
    )
    computation = models.CharField(
        max_length=16, choices=TaxComputation.choices, default=TaxComputation.PERCENTAGE
    )
    rate = models.DecimalField(
        max_digits=9,
        decimal_places=4,
        help_text="Percentage (20.0000 = 20%) or, for fixed taxes, amount per unit.",
    )
    price_included = models.BooleanField(
        default=False, help_text="The unit price already contains this tax (common in EU retail)."
    )
    include_base_amount = models.BooleanField(
        default=False,
        help_text="Add this tax to the base used by later taxes in sequence (compound tax).",
    )
    sequence = models.PositiveSmallIntegerField(
        default=10, help_text="Application order; matters for compound taxes."
    )
    scope = models.CharField(max_length=16, choices=TaxScope.choices, default=TaxScope.BOTH)
    collected_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Sales: where tax collected is credited (usually a liability).",
    )
    paid_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Purchases: where tax paid is debited (usually a recoverable asset).",
    )
    is_active = models.BooleanField(default=True)
    gst_head = models.CharField(
        max_length=8, blank=True,
        choices=[
            ("cgst", "Central tax (CGST)"),
            ("sgst", "State or union territory tax (SGST/UTGST)"),
            ("igst", "Integrated tax (IGST)"),
            ("cess", "Compensation cess"),
            ("other", "Not GST"),
        ],
        help_text="Which column of a GST return this tax is reported in. "
                  "Blank is refused on a document posted under GST: a return "
                  "cannot put an unclassified tax anywhere.",
    )
    reverse_charge = models.BooleanField(
        default=False,
        help_text="Paid by the company rather than charged by the vendor: freight from a goods "
                  "transport agency, say. Adds nothing to what the vendor is owed; the company owes "
                  "it to the government and claims it back as credit.",
    )
    reverse_charge_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Reverse charge: where the tax the company owes on the vendor's supply waits to be "
                  "paid in cash.",
    )
    reverse_charge_waiting_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Reverse charge: where the credit waits until the tax is paid in cash and its document stands "
                  "(Rule 36(1)(b), s.16(2)(a)); it moves to the paid account then.",
    )

    class Meta:
        verbose_name_plural = "taxes"
        ordering = ["sequence", "code"]
        constraints = [models.CheckConstraint(check=Q(rate__gte=0), name="tax_rate_not_negative")]

    def __str__(self):
        if self.computation == TaxComputation.FIXED:
            return f"{self.name} ({self.rate}/unit)"
        return f"{self.name} ({self.rate}%)"

    def clean(self):
        self._check_accounts()

    def save(self, *args, **kwargs):
        # In save() as well: ModelSerializer never calls clean(), and the
        # office writes through the API. Only the admin ever asked this.
        self._check_accounts()
        from .money import refuse_money_kept_as, settings_fields

        refuse_money_kept_as(self, *settings_fields(Tax))
        super().save(*args, **kwargs)

    def _check_accounts(self):
        if self.scope in (TaxScope.SALES, TaxScope.BOTH) and not self.collected_account_id:
            raise ValidationError("A sales tax needs a collected_account to post to.")
        if self.scope in (TaxScope.PURCHASE, TaxScope.BOTH) and not self.paid_account_id:
            raise ValidationError("A purchase tax needs a paid_account to post to.")
        if self.price_included and self.computation == TaxComputation.FIXED and self.rate < 0:
            raise ValidationError("A fixed included tax cannot be negative.")
        if self.reverse_charge:
            if self.scope != TaxScope.PURCHASE:
                raise ValidationError({"reverse_charge": "Reverse charge is on what the company buys; the "
                                                         "tax's scope is purchases."})
            if not self.reverse_charge_account_id:
                raise ValidationError({"reverse_charge_account": "Say where the tax the company owes on it "
                                                                 "is owed."})
            if not self.reverse_charge_waiting_account_id or \
                    self.reverse_charge_waiting_account_id == self.paid_account_id:
                raise ValidationError({"reverse_charge_waiting_account": (
                    "Say where its credit waits until the tax is paid in cash and its document stands: an account "
                    "of its own, not the paid account it is claimed in.")})
            if self.price_included:
                raise ValidationError({"price_included": "The vendor's price holds no tax it does not charge."})
        if self.pk and self._used():
            before = Tax.objects.get(pk=self.pk)
            if before.reverse_charge != self.reverse_charge:
                raise ValidationError({"reverse_charge": "Posted documents bore this tax as they found it; a "
                                                         "tax charged the other way is a new tax."})

    def _used(self):
        """Whether any posted line recorded this tax."""
        from django.apps import apps

        from .mixins import RecordedLineTax

        return any(model._base_manager.filter(tax=self).exists() for model in apps.get_models()
                   if issubclass(model, RecordedLineTax))

    def applies_to_sales(self):
        return self.scope in (TaxScope.SALES, TaxScope.BOTH)

    def applies_to_purchases(self):
        return self.scope in (TaxScope.PURCHASE, TaxScope.BOTH)

    def account_for(self, is_sale):
        return self.collected_account if is_sale else self.paid_account

    def compute(self, base_amount, quantity=Decimal("1")):
        """Tax due on `base_amount`, which must already be tax-exclusive."""
        if self.computation == TaxComputation.FIXED:
            return round_money(self.rate * quantity)
        return round_money(base_amount * self.rate / Decimal("100"))


def compute_taxes(taxes, amount, quantity=Decimal("1")):
    """
    Apply `taxes` to `amount` and return (net_base, [(tax, tax_amount)], total).

    `amount` is the line amount as entered. Any price-included taxes are
    stripped out of it first to find the tax-exclusive base, then every
    tax is applied in `sequence` order, with compound taxes adding their
    own amount to the base seen by later taxes.
    """
    ordered = sorted(taxes, key=lambda tax: (tax.sequence, tax.code))
    base = amount

    included_percentage = [
        tax for tax in ordered
        if tax.price_included and tax.computation == TaxComputation.PERCENTAGE
    ]
    included_fixed = [
        tax for tax in ordered
        if tax.price_included and tax.computation == TaxComputation.FIXED
    ]
    for tax in included_fixed:
        base -= tax.rate * quantity
    if included_percentage:
        total_rate = sum(tax.rate for tax in included_percentage)
        base = base * Decimal("100") / (Decimal("100") + total_rate)
    base = round_money(base)

    results = []
    running_base = base
    for tax in ordered:
        tax_amount = tax.compute(running_base, quantity)
        results.append((tax, tax_amount))
        if tax.include_base_amount:
            running_base += tax_amount

    total = base + sum(amount for _, amount in results)
    return base, results, round_money(total)


class ChargeType(AuditModel):
    """
    Something billable that isn't stock: freight, handling, installation,
    a rush surcharge.

    Modelled as a line on the document rather than a separate charges
    table, because that is what it is — the other party sees it as a line,
    and it needs the same discount, tax and correction treatment every
    other line gets. Making it an Item instead would put freight through
    inventory valuation and fold it into product margin, since a charge
    has revenue but no cost of goods.

    One row serves both directions because it is one concept: a carrier
    charges the company freight, and the company recharges freight to its
    customers. Two models would mean two code lists to keep aligned and
    two places to get the tax treatment wrong.
    """

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=128)
    revenue_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Where this lands when charged to a customer. Keep it separate from "
                  "product revenue: recharged freight with no cost behind it otherwise "
                  "flatters gross margin.",
    )
    expense_account = models.ForeignKey(
        Account, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="Where this lands when a vendor charges it to the company.",
    )
    taxes = models.ManyToManyField(
        Tax, blank=True, related_name="charge_types",
        help_text="Applied by default when this charge is added to a document.",
    )
    capitalise_into_inventory = models.BooleanField(
        default=False,
        help_text="Inbound only: add this charge to the value of the goods it brought in "
                  "rather than expensing it, so cost of sales reflects what the stock "
                  "actually cost to get here.",
    )
    is_active = models.BooleanField(default=True)
    hsn_code = models.CharField(
        max_length=8, blank=True,
        help_text="SAC for a service charge — 9965 for goods transport, say.",
    )

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        from .gst import validate_hsn

        self.hsn_code = validate_hsn(self.hsn_code)
        super().save(*args, **kwargs)

    def account_for(self, is_sale):
        account = self.revenue_account if is_sale else self.expense_account
        if account is None:
            side = "revenue" if is_sale else "expense"
            raise ValidationError(f"Charge '{self.code}' has no {side} account configured.")
        return account


class FiscalPosition(AuditModel):
    """
    Substitutes taxes based on who you're dealing with — zero-rating an
    export, or swapping domestic VAT for a reverse charge. Without this,
    every customer would be taxed as if they were domestic.
    """

    code = models.CharField(max_length=32, unique=True)
    name = models.CharField(max_length=128)
    country = models.ForeignKey(
        Country, null=True, blank=True, on_delete=models.PROTECT, related_name="fiscal_positions"
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]

    def __str__(self):
        return self.name

    def map_tax(self, tax):
        """The tax that replaces `tax` here; None means it doesn't apply at all."""
        mapping = self.tax_mappings.filter(source_tax=tax).first()
        if mapping is None:
            return tax
        return mapping.target_tax

    def map_taxes(self, taxes):
        mapped = [self.map_tax(tax) for tax in taxes]
        return [tax for tax in mapped if tax is not None]


class FiscalPositionTaxMapping(AuditModel):
    fiscal_position = models.ForeignKey(
        FiscalPosition, on_delete=models.CASCADE, related_name="tax_mappings"
    )
    source_tax = models.ForeignKey(Tax, on_delete=models.CASCADE, related_name="+")
    target_tax = models.ForeignKey(
        Tax, null=True, blank=True, on_delete=models.CASCADE, related_name="+",
        help_text="Leave empty to drop the source tax entirely (e.g. an exempt export).",
    )

    class Meta:
        ordering = ["fiscal_position", "source_tax"]
        constraints = [
            models.UniqueConstraint(
                fields=["fiscal_position", "source_tax"], name="unique_tax_mapping_per_position"
            )
        ]

    def __str__(self):
        target = self.target_tax.code if self.target_tax_id else "no tax"
        return f"{self.source_tax.code} -> {target}"

    def clean(self):
        self._check_target()

    def save(self, *args, **kwargs):
        # In save() as well: ModelSerializer never calls clean(), and the
        # office writes through the API. Only the admin ever asked this.
        self._check_target()
        from .gst import interstate_position_faults, plants_position_if_among, refuse_breaking_the_plants_position

        before = FiscalPositionTaxMapping.objects.filter(pk=self.pk).select_related("fiscal_position").first() \
            if self.pk else None
        plants = plants_position_if_among(self.fiscal_position, before.fiscal_position if before else None)
        with transaction.atomic():
            faults = interstate_position_faults(plants) if plants else []
            super().save(*args, **kwargs)
            # The guard on choosing the plant's position is otherwise undone by editing its mappings afterwards.
            # Asked after the write, of the position as it now maps; a refusal rolls the write back.
            if plants:
                refuse_breaking_the_plants_position(plants, faults)

    def delete(self, *args, **kwargs):
        from .gst import interstate_position_faults, plants_position_if_among, refuse_breaking_the_plants_position

        plants = plants_position_if_among(self.fiscal_position)
        pk = self.pk
        try:
            with transaction.atomic():
                faults = interstate_position_faults(plants) if plants else []
                result = super().delete(*args, **kwargs)
                if plants:
                    refuse_breaking_the_plants_position(plants, faults)
        except ValidationError:
            self.pk = pk  # Django cleared it as the row went; the refusal put the row back
            raise
        return result

    def _check_target(self):
        if self.target_tax_id and self.target_tax_id == self.source_tax_id:
            raise ValidationError("Mapping a tax to itself has no effect.")
        # A line stores its taxes as mapped (TaxedLineMixin.default_taxes) and posting maps them again: that is
        # only the same as mapping once when nothing a position produces is itself mapped by it (O427).
        others = FiscalPositionTaxMapping.objects.filter(fiscal_position_id=self.fiscal_position_id).exclude(pk=self.pk)
        if self.target_tax_id and others.filter(source_tax_id=self.target_tax_id).exists():
            raise ValidationError({"target_tax": [
                f"{self.fiscal_position} already maps {self.target_tax.code} to another tax: a line given "
                f"{self.target_tax.code} here would be mapped twice. Map {self.source_tax.code} to where "
                f"{self.target_tax.code} goes."]})
        if others.filter(target_tax_id=self.source_tax_id).exists():
            raise ValidationError({"source_tax": [
                f"{self.fiscal_position} maps another tax to {self.source_tax.code}: a line stored with it would be "
                f"mapped twice. Map that tax to where {self.source_tax.code} goes instead."]})


class PartyTaxProfile(AuditModel):
    """
    Tax settings for a Party. Held here rather than on core.Party so the
    kernel stays independent of Accounting.
    """

    party = models.OneToOneField(Party, on_delete=models.CASCADE, related_name="tax_profile")
    fiscal_position = models.ForeignKey(
        FiscalPosition, null=True, blank=True, on_delete=models.PROTECT, related_name="parties"
    )
    tax_exempt = models.BooleanField(default=False)
    exemption_reference = models.CharField(
        max_length=64, blank=True, help_text="Certificate or registration number for the exemption."
    )
    gstin = models.CharField(
        max_length=15, blank=True,
        help_text="The party's GST registration, checked character by "
                  "character. Its first two digits are its state.",
    )
    gst_state = models.CharField(
        max_length=2, blank=True,
        help_text="Where the party is, as a GST state code. Read off the "
                  "GSTIN when there is one; typed only for an unregistered "
                  "party, whose state still decides which taxes a supply to "
                  "it bears.",
    )
    gst_registration = models.CharField(
        max_length=16, blank=True,
        choices=[
            ("regular", "Registered, regular"),
            ("composition", "Registered, composition"),
            ("sez", "Special economic zone"),
            ("unregistered", "Unregistered"),
            ("overseas", "Overseas"),
        ],
    )
    pan = models.CharField(
        max_length=10, blank=True,
        help_text="The party's PAN. Read off the GSTIN when there is one; without either, "
                  "tax is deducted at the no-PAN rate.",
    )
    tds_section = models.ForeignKey(
        "accounting.TdsSection", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="The section its bills are deducted under by default.",
    )
    tds_rate_percent = models.DecimalField(
        max_digits=7, decimal_places=4, null=True, blank=True,
        help_text="A rate of its own under that section: an individual's 1% under 194C, or a "
                  "lower-deduction certificate (section 197). Empty for the section's rate.",
    )
    tds_rate_reference = models.CharField(
        max_length=64, blank=True, help_text="The certificate or reason the rate of its own rests on.",
    )
    tds_rate_basis = models.CharField(
        max_length=12, blank=True, default="", db_default="", choices=[("deductee", "The deductee's own class"),
                                            ("certificate", "A lower-deduction certificate (section 197)")],
        help_text="What the rate of its own rests on. A certificate's rate stands only from its first day to its "
                  "last; outside them the section's rate applies (O247). Empty only on a rate entered before "
                  "the basis was asked, which Health lists.",
    )
    tds_rate_from = models.DateField(null=True, blank=True, help_text="A certificate's first day.")
    tds_rate_until = models.DateField(null=True, blank=True,
                                      help_text="A certificate's last day, in the financial year it was issued for.")
    tds_rate_limit = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True,
        help_text="The amount a certificate's rate applies up to, as the certificate states (section 197): past what "
                  "is deducted at it between its days, the section's rate applies (O598), a nil rate's too (O618). Empty "
                  "only on one entered before the amount was asked, which Health lists.")
    msme_category = models.CharField(
        max_length=8, blank=True, choices=[("micro", "Micro"), ("small", "Small"), ("medium", "Medium")],
        help_text="As its Udyam registration says. A micro or small vendor is paid within 45 days, or "
                  "the expense waits for the payment before it is deducted (section 43B(h)).",
    )
    udyam_number = models.CharField(max_length=19, blank=True, help_text="UDYAM-XX-00-0000000")

    class Meta:
        constraints = [
            # One registration, one party: the rule's floor, under the words _refuse_a_second_party gives.
            models.UniqueConstraint(fields=["gstin"], condition=~Q(gstin=""), name="one_party_per_gstin"),
        ]

    def __str__(self):
        return f"Tax profile for {self.party}"

    def clean(self):
        self._check()

    def save(self, *args, **kwargs):
        # On save as well: profiles are made in code by every import and
        # fixture, and `clean()` is not called for those — which is how
        # an exempt party with no exemption on file got through before.
        self._check()
        self._refuse_rewriting_a_used_certificate()
        with transaction.atomic():
            # Behind the company's numbering row: two clerks entering the same vendor at once meet here.
            numbering_first()
            self._refuse_a_second_party()
            super().save(*args, **kwargs)

    def _refuse_a_second_party(self):
        """
        One registration is one party, and one PAN one person. A second vendor with a GSTIN already on file took the
        same invoice again, the duplicate-invoice rule being per vendor (the review panel's procurement seat). A
        person registered in several states holds a GSTIN in each, each its own party with the one PAN inside it;
        a PAN on two parties where either has no GSTIN is the same person entered twice.
        """
        others = PartyTaxProfile.objects.exclude(party_id=self.party_id).select_related("party")
        if self.gstin:
            twin = others.filter(gstin=self.gstin).first()
            if twin is not None:
                raise ValidationError({"gstin": f"{self.gstin} is on {twin.party} already: one registration is one "
                                                "party. Use that party, or put its GSTIN right first."})
        pan = self.pan_on_file()
        if not pan:
            return
        for twin in others.filter(Q(pan=pan) | Q(gstin__contains=pan)):
            if twin.pan_on_file() != pan or (self.gstin and twin.gstin):
                continue
            raise ValidationError({"pan": f"PAN {pan} is on {twin.party} already. The same person is one party, "
                                          "or one for each state's GSTIN; give each its GSTIN, or use that party."})

    CERTIFICATE_TERMS = ("tds_section_id", "tds_rate_percent", "tds_rate_basis", "tds_rate_reference",
                         "tds_rate_from", "tds_rate_until", "tds_rate_limit")

    def _refuse_rewriting_a_used_certificate(self):
        """
        A lower-deduction certificate's terms stay as they stood once tax was deducted under it (O631), as a TCS
        certificate's do once invoices were collected on under it (O619), but for an edit that can only deduct more
        (_deducts_no_less_than), which is how a figure typed too generously is put right. What is left on it is read
        from these fields: its number corrected or its first day moved, the tax already deducted under it went
        uncounted and the next bill was deducted at its rate past its amount. The officer's new certificate goes in
        under its own number, from a day after the tax deducted under the one before; a certificate withdrawn is
        removed (the section's rate applies from then), and a number tax was deducted under is not entered again,
        with other terms or the same ones. Each deduction keeps the number and rate it was made at, so what was
        deducted stands either way.
        """
        def certificate(profile):
            if profile is None or profile.tds_rate_basis != "certificate" or profile.tds_rate_percent is None:
                return None
            return profile.tds_rate_reference

        stored = None if self._state.adding else PartyTaxProfile.objects.filter(pk=self.pk).first()
        before, now = certificate(stored), certificate(self)
        # Asked first: a number used before is refused as that, whatever else the edit does.
        if now and now != before and certificate_used_on(self.party, now):
            raise ValidationError({"tds_rate_reference": (
                f"Tax was deducted under certificate {now} before it was replaced or removed; it is not entered "
                "again. The officer's new certificate goes in under its own number.")})
        if before and any(getattr(stored, name) != getattr(self, name) for name in self.CERTIFICATE_TERMS):
            used = certificate_used_on(self.party, before)
            if used and now == before and not self._deducts_no_less_than(stored, used[-1]):
                raise ValidationError({"tds_rate_reference": (
                    f"Tax was deducted under certificate {before} as it stands, last on {used[-1]:%d %b %Y}; its "
                    "terms stay, but for its amount lowered, its rate raised or its last day brought forward to "
                    "that day, which deduct no less. Enter the officer's new certificate under its own number, from "
                    "the day it starts, or remove this one if it was withdrawn.")})
            if used and now and now != before and self.tds_rate_from <= used[-1]:  # _check() asked for its days
                raise ValidationError({"tds_rate_from": (
                    f"Tax was deducted under certificate {before} up to {used[-1]:%d %b %Y}; certificate {now} "
                    f"starts after that, not on {self.tds_rate_from:%d %b %Y}.")})

    def _deducts_no_less_than(self, stored, last_used):
        """
        Whether a used certificate's terms, as edited, can only deduct as much or more than they did: its amount
        lowered, its rate raised, its last day brought forward but not before the last day tax was deducted under it
        (O631). An amount or a last day typed too long is put right this way; what frees part of what was used, or
        lets a later bill go at its rate, is not.
        """
        return (self.tds_section_id == stored.tds_section_id and self.tds_rate_basis == stored.tds_rate_basis
                and self.tds_rate_from == stored.tds_rate_from
                and self.tds_rate_percent >= stored.tds_rate_percent
                and self.tds_rate_limit <= stored.tds_rate_limit
                and last_used <= self.tds_rate_until <= stored.tds_rate_until)

    def _check(self):
        from .gst import STATES, validate_gstin

        if self.tax_exempt and not self.exemption_reference:
            raise ValidationError("An exempt party needs an exemption reference on file.")
        if self.gstin:
            self.gstin = validate_gstin(self.gstin)
            if self.gst_state and self.gst_state != self.gstin[:2]:
                raise ValidationError(
                    f"{self.gstin} is registered in {STATES[self.gstin[:2]]}, "
                    f"not {STATES.get(self.gst_state, self.gst_state)}."
                )
            self.gst_state = self.gstin[:2]
            if not self.gst_registration or self.gst_registration == "unregistered":
                self.gst_registration = "regular"
        elif self.gst_state and self.gst_state not in STATES:
            raise ValidationError(f"{self.gst_state} is not a GST state code.")
        self._check_tds()
        self._check_msme()

    def _check_tds(self):
        from .tds import validate_pan

        if self.pan:
            try:
                self.pan = validate_pan(self.pan)
            except ValidationError as error:
                # Beside the PAN, on the screen and in an import's report, not as the profile's whole complaint.
                raise ValidationError({"pan": error.messages}) from None
            if self.gstin and self.gstin[2:12] != self.pan:
                raise ValidationError({"pan": f"The GSTIN {self.gstin} carries the PAN {self.gstin[2:12]}, "
                                              f"not {self.pan}."})
        if self.tds_rate_percent is not None:
            if self.tds_section_id is None:
                raise ValidationError({"tds_rate_percent": "A rate of its own is under a section; name it."})
            if not self.tds_rate_reference:
                raise ValidationError({"tds_rate_reference": "Say what the rate rests on: the certificate "
                                                             "number, or the deductee being an individual."})
            if not self.pan_on_file():
                raise ValidationError({"tds_rate_percent": "Without a PAN the no-PAN rate applies whatever "
                                                           "else is on file."})
        self._check_tds_basis()

    def _check_tds_basis(self):
        """
        A rate of its own says what it rests on, and a certificate its dates (O247): undated, a lapsed
        certificate went on deducting at its rate. A rate entered before the basis was asked keeps its
        old meaning until it is next saved, and Health lists it.
        """
        from .tds import financial_year

        dated = self.tds_rate_from is not None or self.tds_rate_until is not None
        if self.tds_rate_percent is None:
            if self.tds_rate_basis or dated or self.tds_rate_limit is not None:
                raise ValidationError({"tds_rate_basis": "A basis, dates and an amount belong to a rate of its own; "
                                                         "give the rate, or leave them empty for the section's."})
            return
        if not self.tds_rate_basis:
            raise ValidationError({"tds_rate_basis": "Say whether the rate is the deductee's own class (an "
                                                     "individual's 1% under 194C) or a lower-deduction "
                                                     "certificate (section 197)."})
        if self.tds_rate_basis == "deductee":
            if dated:
                raise ValidationError({"tds_rate_from": "A deductee's own class has no dates; a certificate does."})
            if self.tds_rate_limit is not None:
                raise ValidationError({"tds_rate_limit": "A deductee's own class has no amount; a certificate "
                                                         "does."})
            return
        if self.tds_rate_from is None or self.tds_rate_until is None:
            raise ValidationError({"tds_rate_from": "A lower-deduction certificate stands from its first day to its "
                                                    "last; give both, as the certificate says."})
        if self.tds_rate_until < self.tds_rate_from:
            raise ValidationError({"tds_rate_until": f"The certificate cannot end on {self.tds_rate_until:%d %b %Y}, "
                                                     f"before it starts on {self.tds_rate_from:%d %b %Y}."})
        if financial_year(self.tds_rate_from) != financial_year(self.tds_rate_until):
            start, end = financial_year(self.tds_rate_from)
            raise ValidationError({"tds_rate_until": f"A certificate is issued for one financial year: this one "
                                                     f"starts in {start.year}-{end:%y}, so it ends by "
                                                     f"{end:%d %b %Y}."})
        # Its rate applies up to the amount it states (O598), a nil rate's as well: what is paid under it is recorded
        # at nothing and counted against the amount (O618).
        if self.tds_rate_limit is None:
            raise ValidationError({"tds_rate_limit": "A lower-deduction certificate's rate applies up to the amount "
                                                     "it states, and the section's rate past it; give the amount."})
        elif self.tds_rate_limit <= 0:
            raise ValidationError({"tds_rate_limit": "A certificate's amount is more than nothing."})

    def own_tds_rate_on(self, section, day):
        """
        The rate of its own standing under `section` on `day`, or None where the section's rate applies: a
        certificate's only from its first day to its last (O247). A rate with no basis, entered before one was
        asked, keeps its old meaning: it stands every day.
        """
        if self.tds_rate_percent is None or self.tds_section_id != getattr(section, "pk", section):
            return None
        if self.tds_rate_basis == "certificate" and not (self.tds_rate_from <= day <= self.tds_rate_until):
            return None
        return self.tds_rate_percent

    def _check_msme(self):
        if self.udyam_number:
            self.udyam_number = self.udyam_number.strip().upper()
            if not UDYAM.match(self.udyam_number):
                raise ValidationError({"udyam_number": f"{self.udyam_number!r} is not a Udyam number: "
                                                       "UDYAM-, the state, two digits, seven digits."})
        if self.msme_category and not self.udyam_number:
            raise ValidationError({"udyam_number": "An MSME category rests on its Udyam registration; give the "
                                                   "number."})

    def pan_on_file(self):
        """The PAN given, or the one inside the GSTIN."""
        return self.pan or (self.gstin[2:12] if self.gstin else "")

    def place_of_supply(self):
        from .gst import OVERSEAS_PLACE

        if self.gst_registration == "overseas":
            return OVERSEAS_PLACE
        return self.gst_state

    def applicable_taxes(self, taxes, place=None):
        """`place`: where the supply is, when its document says (gst.place_of_supply); else the party's state."""
        from .gst import gst_taxes

        if self.tax_exempt:
            return []
        if self.fiscal_position_id:
            # What the party is (an exporter under bond, a unit in a
            # special economic zone) outranks where it is.
            return self.fiscal_position.map_taxes(taxes)
        return gst_taxes(self, taxes, place=place)


class PaymentDirection(models.TextChoices):
    RECEIPT = "receipt", "Receipt (money in)"
    DISBURSEMENT = "disbursement", "Disbursement (money out)"


# What a trading module refuses of a payment with one of its parties
# (a vendor whose payments are held), registered when it loads:
# `check(payment) -> the reason in words, or None`. Accounting imports
# neither module, so each says its own. Asked inside post()'s transaction,
# after the payment's own row and before its bank is shared: a check may
# hold what the lock order puts before an account (the payer, O374).
PAYMENT_CHECKS = []


def register_payment_check(check):
    if check not in PAYMENT_CHECKS:
        PAYMENT_CHECKS.append(check)


# What else a void takes back, asked of the side that knows which documents the money settled
# (accounting imports neither): a discount for paying early, once the payment is returned.
VOID_FOLLOW_UPS = []


def register_void_follow_up(follow_up):
    if follow_up not in VOID_FOLLOW_UPS:
        VOID_FOLLOW_UPS.append(follow_up)


# The days tax stands deducted under a party's lower-deduction certificate, asked of the side that deducts it
# (accounting imports neither): a profile's certificate keeps its terms once used (O631).
CERTIFICATE_USES = []


def register_certificate_use(reader):
    if reader not in CERTIFICATE_USES:
        CERTIFICATE_USES.append(reader)


def certificate_used_on(party, reference):
    """The days tax stands deducted under `party`'s certificate `reference`, earliest first; empty where none."""
    return sorted(day for reader in CERTIFICATE_USES for day in reader(party, reference))


# Money a document moves through a bank without a Payment: a TDS challan paid
# over, an expense claim paid out. Each module that books one says which
# entries are its documents' (the payment, and the reversal that voided it),
# without accounting importing it. A statement line is then matched to the
# entry rather than posted a second time, and a reconciliation counts the entry
# as not yet presented until a line is. A challan's line could only be posted:
# the books then said -1,400 for 700 paid.
BANK_MOVEMENTS = []


def register_bank_movements(entries):
    """entries() -> a JournalEntry queryset: what the module's documents posted, wherever the money went."""
    if entries not in BANK_MOVEMENTS:
        BANK_MOVEMENTS.append(entries)


# Fields that name an entry without having posted it (O614): a statement line matched to it, an item listed as
# outstanding at a bank's cut-off, the entry that cancelled one. The entry stays its own document's, or nobody's.
ENTRY_REFERENCES = {
    ("accounting.bankstatementline", "booked_entry"),
    ("accounting.bankcutoffitem", "entry"),
    ("accounting.bankcutoffitem", "cancelled_by"),
}


def entry_keepers():
    """
    (model, field) for every document that posted an entry and keeps it, read from the models: a document
    added later is covered the day it keeps its entry. JournalEntry.recorded_by() asks them one by one.
    """
    keepers = []
    for relation in JournalEntry._meta.get_fields(include_hidden=True):
        if not relation.auto_created or relation.concrete or relation.related_model in (JournalEntry, JournalLine):
            continue
        if relation.related_model._meta.auto_created:
            continue  # a many-to-many's own table: the document is asked through the relation itself
        if (relation.related_model._meta.label_lower, relation.field.name) in ENTRY_REFERENCES:
            continue
        keepers.append((relation.related_model, relation.field.name))
    return keepers


def hand_movements(bank_account):
    """
    Posted entries through `bank_account` that no document keeps (O614): a journal keyed by hand or taken from
    a recurring schedule (the rent, the power bill, a transfer between two banks), and a statement line's
    posting once reversed. The bank shows them as it shows a payment; matched to nothing, a month with one
    could never close.
    """
    kept = Q()
    for model, field in entry_keepers():
        kept |= Q(pk__in=model._base_manager.filter(**{f"{field}__isnull": False}).values(field))
    return JournalEntry.objects.filter(posted=True, lines__account=bank_account).exclude(kept).distinct()


def bank_movements(bank_account):
    """
    The posted entries through `bank_account` a statement line is matched to rather than posted again: what
    each module registered its documents moved (a TDS challan, a claim paid out), and every entry no document
    keeps (hand_movements). A payment is matched as a payment; anything else a document keeps, a
    restatement's valuation or a statement line's own posting, moved no money a bank shows.
    """
    moved = Q(pk__in=hand_movements(bank_account).values("pk"))
    for entries in BANK_MOVEMENTS:
        moved |= Q(pk__in=entries().values("pk"))
    return JournalEntry.objects.filter(moved, posted=True, lines__account=bank_account).distinct()


def netted_by_hand(entries, hand, seen):
    """
    The pks among `entries` of an entry keyed by hand and the reversal that took it back, neither shown by the
    bank (`seen`): the two net to nothing and never reached it, as a voided payment the bank showed neither
    way did not (BankStatement._unseen). A document's void stays listed its own way (O164).
    """
    by_pk = {entry.pk: entry for entry in entries}
    netted = set()
    for entry in entries:
        original = by_pk.get(entry.reverses_id)
        if original is not None and {original.pk, entry.pk} <= hand and not seen(original) and not seen(entry):
            netted |= {original.pk, entry.pk}
    return netted


def reconciled_from(bank_account_id):
    """The day the account's statements are reconciled from (O615), as stored: None reconciles from the first entry."""
    return Account.objects.filter(pk=bank_account_id).values_list("reconciled_from", flat=True).first()


def moved_through(entry, bank_account):
    """What `entry` moved through `bank_account`, signed as the bank sees it: money in is positive."""
    rows = entry.lines.filter(account=bank_account).aggregate(debit=Sum("debit"), credit=Sum("credit"))
    # At the paisa on either database: SQLite sums to whatever places the figures had.
    return round_money((rows["debit"] or Decimal("0")) - (rows["credit"] or Decimal("0")))


class Instrument(models.TextChoices):
    CHEQUE = "cheque", "Cheque"
    TRANSFER = "transfer", "Bank transfer (NEFT, RTGS, UPI)"
    CASH = "cash", "Cash"
    DRAFT = "draft", "Demand draft"


class Payment(AuditModel):
    """
    Money actually moving, posted to the ledger. Deliberately generic and
    free of any link to invoices or bills: Accounting must not import
    Sales or Purchasing, so each of those owns its own allocation model
    pointing back here.

    Posting is one-way like everything else in the ledger — a mistaken
    payment is voided with a reversing entry, never edited.
    """

    number = models.CharField(max_length=32, blank=True, editable=False)
    party = models.ForeignKey(Party, on_delete=models.PROTECT, related_name="payments")
    direction = models.CharField(max_length=16, choices=PaymentDirection.choices)
    payment_date = models.DateField()
    amount = models.DecimalField(max_digits=18, decimal_places=2)
    currency = models.ForeignKey(
        Currency, null=True, blank=True, on_delete=models.PROTECT, related_name="+"
    )
    exchange_rate = models.DecimalField(
        max_digits=18, decimal_places=8, null=True, blank=True, editable=False,
        help_text="Rate to the base currency captured at posting time.",
    )
    bank_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name="+",
        help_text="The cash or bank account the money moves through.",
    )
    counterpart_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name="+",
        help_text="Receivable for a receipt, payable for a disbursement.",
    )
    reference = models.CharField(max_length=64, blank=True)
    memo = models.TextField(blank=True)
    # Money out: the party's account it went to, named on the draft or its primary one, and that account as it
    # read on the day it posted (_keep_where_it_went). Read back from here, never from the party's page today.
    paid_to = models.ForeignKey(
        "core.PartyBankAccount", null=True, blank=True, on_delete=models.PROTECT, related_name="payments",
        help_text="Money out: the party's account it goes to. Empty: their primary account, if they have one.")
    paid_to_particulars = models.CharField(max_length=255, blank=True, editable=False)
    journal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
    )
    posted = models.BooleanField(default=False)
    posted_at = models.DateTimeField(null=True, blank=True)
    voided_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
        help_text="The reversing entry, set when this payment is voided.",
    )
    # How the money moved (L19, cheques.py). A cheque names its number and the date written on it; one dated
    # ahead of the day it is received is post-dated, held as a draft in the register until it is deposited.
    instrument = models.CharField(max_length=16, choices=Instrument.choices, blank=True, default="",
                                  help_text="Cheque, transfer, cash or demand draft. Blank: not said.")
    cheque_number = models.CharField(max_length=16, blank=True)
    cheque_date = models.DateField(null=True, blank=True,
                                   help_text="The date written on the cheque: it is not deposited before it.")
    drawn_on = models.CharField(max_length=64, blank=True, help_text="The bank the cheque is drawn on.")
    received_on = models.DateField(null=True, blank=True,
                                   help_text="The day the cheque came into our hands (or left them, ours).")
    # A cheque the bank returned unpaid, as bounce() booked it: the day, the charges the bank took, where they went.
    bounced_on = models.DateField(null=True, blank=True, editable=False)
    bounce_charges = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True, editable=False)
    bounce_charges_account = models.ForeignKey(Account, null=True, blank=True, on_delete=models.PROTECT,
                                               related_name="+", editable=False)
    bounce_charges_entry = models.ForeignKey(JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
                                             related_name="+", editable=False)

    class Meta:
        ordering = ["-payment_date", "-id"]
        indexes = [models.Index(fields=["payment_date", "id"], name="payment_by_date")]
        permissions = [("post_payment", "Can post and void payments")]
        constraints = [
            models.CheckConstraint(check=Q(amount__gt=0), name="payment_amount_positive"),
            models.CheckConstraint(check=Q(bounce_charges__isnull=True) | Q(bounce_charges__gte=0),
                                   name="payment_bounce_charges_not_negative"),
            # Drafts share an empty number until posted.
            models.UniqueConstraint(
                fields=["number"], condition=~Q(number=""), name="unique_payment_number"
            ),
        ]

    def __str__(self):
        return f"{self.number or f'PAY-draft-{self.pk}'} {self.party} {self.amount}"

    def _was_posted_in_db(self):
        if not self.pk:
            return False
        return Payment.objects.filter(pk=self.pk, posted=True).exists()

    def save(self, *args, **kwargs):
        if self._was_posted_in_db():
            raise ValidationError("This payment is posted and immutable. Void it instead.")
        if self._state.adding and not self.currency_id and self.party_id:
            self.currency = self.party.default_currency
        if self._state.adding:
            from .defaults import default_account

            if not self.bank_account_id:
                self.bank_account = default_account("bank", "bank_account")
            if not self.counterpart_account_id:
                # Money in settles what a customer owes; money out, what is
                # owed to a vendor.
                purpose = "receivable" if self.is_receipt() else "payable"
                self.counterpart_account = default_account(purpose, "counterpart_account")
        from .money import refuse_as_money_account

        refuse_as_money_account(self.bank_account)
        if self.bank_account_id == self.counterpart_account_id:
            raise ValidationError({"bank_account": [
                f"{self.bank_account} is the account this payment settles as well; money moves "
                "between two accounts, not out of one and into it again."]})
        from .cheques import refuse_cheque_without_particulars

        refuse_cheque_without_particulars(self)
        from .bank_file import refuse_change_on_a_file

        # A draft on a bank file not yet sent keeps what the file was written with (bank_file.WRITTEN_WITH).
        refuse_change_on_a_file(self)
        if self.paid_to_id is not None:
            if self.is_receipt():
                raise ValidationError({"paid_to": ["Money in goes into our account; it names none of theirs."]})
            if self.paid_to.party_id != self.party_id:
                raise ValidationError({"paid_to": [f"{self.paid_to.particulars()} is {self.paid_to.party}'s, not "
                                                   f"{self.party}'s."]})
        super().save(*args, **kwargs)

    def _keep_where_it_went(self):
        """
        The account money out went to, kept as it posts. The remittance printed the party's account as the party's
        page read on the day it was printed, so a change to the page rewrote where past money had gone (a setting
        read live where a fact should be kept). Named on the draft, else the party's primary active account; none
        for a party with no account on file (a cheque). Paid only once somebody other than whoever entered or
        changed the account has confirmed it: one person could otherwise redirect a vendor's money (the review panel).
        """
        account = self.where_it_goes()
        if account is None:
            return
        lock_rows(account)
        if not account.is_active:
            raise ValidationError({"paid_to": [f"{account.particulars()} is archived; pay into an account in use."]})
        if account.confirmed_at is None:
            raise ValidationError({"paid_to": [
                f"{account.particulars()} is not confirmed. Somebody other than whoever entered or changed it "
                f"confirms it on {self.party}'s page before money goes to it."]})
        self.paid_to, self.paid_to_particulars = account, account.particulars()[:255]

    def where_it_goes(self):
        """
        The party's account money out goes to: the one named on the draft, else their primary active account, else
        their first active one; None for a party with no account on file (a cheque). Asked as it posts
        (_keep_where_it_went) and as a bank file is written (bank_file.VendorTransferFile.prepare).
        """
        from apps.core.models import PartyBankAccount

        accounts = PartyBankAccount.objects.filter(party_id=self.party_id)
        account = (accounts.filter(pk=self.paid_to_id).first() if self.paid_to_id
                   else accounts.filter(is_active=True).order_by("-is_primary", "pk").first())
        if account is None and self.paid_to_id:
            raise ValidationError({"paid_to": [f"That account is not {self.party}'s."]})
        return account

    @serialised("posted")
    def delete(self, *args, **kwargs):
        if self.posted:
            raise ValidationError("Posted payments cannot be deleted. Void the payment instead.")
        from .bank_file import VendorTransfer

        row = VendorTransfer.objects.filter(payment_id=self.pk).select_related("file").first()
        if row is not None:
            raise ValidationError(f"{self} is on {row.file}, written for the bank. Delete the file first; the "
                                  "payment is a draft again then.")
        super().delete(*args, **kwargs)

    def is_receipt(self):
        return self.direction == PaymentDirection.RECEIPT

    def _rate_for_posting(self):
        if self.currency is None:
            return Decimal("1")
        return self.currency.rate_on(self.payment_date)

    @serialised("posted")
    def post(self):
        if self.posted:
            raise ValidationError("This payment is already posted.")
        from apps.core.models import Company

        from .money import refuse_as_money_account

        # The checks before the bank is shared (O374): one holds the person a receipt came from
        # (hr.shortfalls.hold_the_payer), and a person comes before an account in the lock order. Asked after
        # the bank, a receipt from a person took them after their bank, which PostgreSQL alone showed.
        for check in PAYMENT_CHECKS:
            said = check(self)
            if said:
                raise ValidationError(said)
        # Asked again as the money moves: a draft outlives the account it named being closed.
        bank = Account.objects.get(pk=self.bank_account_id)
        refuse_as_money_account(bank)
        # An account kept in a currency other than the base (an EEFC account) moves only that currency
        # (O24): a dollar receipt booked through a euro account read as euros the bank never held.
        base = Company.get().base_currency_id
        if bank.currency_id and bank.currency_id != base and (self.currency_id or base) != bank.currency_id:
            raise ValidationError(
                f"{bank} is kept in {bank.currency.code}; a payment through it is in {bank.currency.code}, "
                f"not {self.currency.code if self.currency_id else 'the base currency'}.")

        self.payment_date = to_date(self.payment_date)
        from .cheques import refuse_before_the_cheque_date

        refuse_before_the_cheque_date(self, self.payment_date)
        if not self.is_receipt():
            self._keep_where_it_went()
        # Money dated into a restated day would be open there at its own rate (the mirror of E).
        from .restatement import refuse_behind_a_restatement

        refuse_behind_a_restatement([self], self.payment_date, f"A payment is not posted on {self.payment_date}")
        if not self.number:
            self.number = DocumentSequence.next_for(
                "accounting.payment", self.payment_date, name="Payments", prefix="PAY-"
            )
        self.exchange_rate = self._rate_for_posting()
        base_amount = round_money(self.amount * self.exchange_rate)

        entry = JournalEntry.objects.create(
            date=self.payment_date,
            reference=self.number,
            memo=self.memo or f"Payment {self.number} for {self.party}",
        )
        if self.is_receipt():
            debit_account, credit_account = self.bank_account, self.counterpart_account
        else:
            debit_account, credit_account = self.counterpart_account, self.bank_account

        JournalLine.objects.create(
            entry=entry, account=debit_account, party=self.party,
            debit=base_amount, description=f"Payment {self.number}",
        )
        JournalLine.objects.create(
            entry=entry, account=credit_account, party=self.party,
            credit=base_amount, description=f"Payment {self.number}",
        )
        entry.post(in_its_currency=True)

        self.journal_entry = entry
        self.posted = True
        self.posted_at = timezone.now()
        super(Payment, self).save(
            update_fields=[
                "number", "payment_date", "exchange_rate", "journal_entry",
                "posted", "posted_at", "paid_to", "paid_to_particulars", "updated_at",
            ]
        )

    @serialised("posted", "voided_entry")
    @takes_back
    def void(self, memo="", on_date=None):
        """
        Reverse a posted payment — a bounced cheque, a recalled transfer.

        Voiding records the fact on the payment rather than deleting its
        allocations. The allocations are history: they say what this money
        was once believed to settle, and that belief is worth keeping.
        What changes is that every balance stops counting them, which the
        readers do by ignoring allocations whose payment has been voided.

        This used to only post the reversal. The ledger was right and every
        document was wrong: a bounced receipt left its invoice reading as
        paid, so dunning never chased it, aging never showed it and the
        customer's credit limit was quietly freed — while the ledger
        insisted the money was still owed.
        """
        if not self.posted:
            raise ValidationError("Only a posted payment can be voided.")
        # The entry's reversals asked of the database, not of a cache filled
        # before the lock (create_reversal asks again, under its own lock).
        if self.voided_entry_id or JournalEntry.objects.filter(reverses_id=self.journal_entry_id).exists():
            raise ValidationError("This payment has already been voided.")

        # On the day the bank returned it, not the day someone keyed it in: dated today, a cheque
        # returned on the 3rd and voided next month left that month's books holding the money, and
        # its statement could not be reconciled.
        # Not before it was made, and not ahead of the ledger, where the documents would read it unpaid from
        # now and the books paid until then (correction_date, O15).
        on_date = correction_date(on_date, self.payment_date, "A payment is not voided on", "it was made")
        # What it was, and what it settled, are restated as they stood on a day: voided on or before it, the
        # money on account or the document it paid would no longer be what was restated (g24).
        from .restatement import refuse_behind_a_restatement
        from .settlement import allocations_of

        refuse_behind_a_restatement([self] + [row.settles()[0] for row in allocations_of(self)], on_date,
                               f"{self.number} is not voided on {on_date:%d-%m-%Y}")
        entry = self.journal_entry.create_reversal(
            entry_date=on_date, memo=memo or f"Void of payment {self.number}"
        )
        self.voided_entry = entry
        super(Payment, self).save(update_fields=["voided_entry", "updated_at"])
        for follow_up in VOID_FOLLOW_UPS:
            follow_up(self, on_date)
        return entry

    def deposit(self, day=None):
        """
        A cheque held, deposited (ours: presented) on `day`, never before its date nor on a day to come
        (cheques.deposit). Not a correction: it posts the payment for the first time, on the day the money moves.
        """
        from .cheques import deposit

        return deposit(self, day)

    def bounce(self, on_date=None, charges=None, charges_account=None, memo=""):
        """The bank returned the cheque unpaid: voided on the day, its charges booked (cheques.bounce)."""
        from .cheques import bounce

        return bounce(self, on_date=on_date, charges=charges, charges_account=charges_account, memo=memo)

    def base_amount(self):
        """What this payment moved through the bank in base currency."""
        return round_money(self.amount * (self.exchange_rate or Decimal("1")))

    def signed_base_amount(self):
        """Positive for money in, negative for money out — as a bank sees it."""
        amount = self.base_amount()
        return amount if self.is_receipt() else -amount

    def is_reconciled(self):
        return self.statement_lines.exists()

    def is_voided(self):
        if self.voided_entry_id:
            return True
        return bool(self.journal_entry_id) and self.journal_entry.reversed_by.exists()

    def render_pdf(self):
        """Remittance advice for money out, a receipt for money in."""
        from .documents import render_payment_pdf

        return render_payment_pdf(self)

    def email_to_party(self, to=None, subject=None, body=None, user=None):
        """The advice or the receipt to the party, once posted and standing. Returns the address used."""
        from apps.core.mail import send_document

        if not self.posted:
            raise ValidationError("Only a posted payment is advised; post it first.")
        if self.is_voided():
            raise ValidationError("This payment is void; nothing of it is sent.")
        what = "Remittance advice" if self.direction == PaymentDirection.DISBURSEMENT else "Payment receipt"
        return send_document(self, self.party, what, to=to, subject=subject, body=body, user=user)


class BankStatement(AuditModel):
    """
    A period of a bank account as the bank reports it.

    Reconciliation is the control that proves the ledger matches reality.
    Everything else here derives one number from another inside the same
    system; this is the only place an outside source gets to disagree, and
    a books-to-bank difference nobody has explained is how both fraud and
    plain error stay invisible.
    """

    bank_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name="statements",
        help_text="The cash or bank account this statement covers.",
    )
    reference = models.CharField(max_length=64, blank=True)
    start_date = models.DateField()
    end_date = models.DateField()
    opening_balance = models.DecimalField(max_digits=18, decimal_places=2)
    closing_balance = models.DecimalField(max_digits=18, decimal_places=2)
    closed = models.BooleanField(default=False)
    closed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-end_date", "-id"]
        permissions = [("close_bankstatement", "Can close a reconciled bank statement")]

    def __str__(self):
        return f"{self.bank_account.code} to {self.end_date:%d %b %Y}"

    def clean(self):
        self._check_span()

    def _check_span(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError("A statement cannot end before it starts.")

    @transaction.atomic
    def save(self, *args, **kwargs):
        if self.pk and BankStatement.objects.filter(pk=self.pk, closed=True).exists():
            raise ValidationError("This statement is closed. Reopen it to make changes.")
        self._check_span()
        stored = BankStatement.objects.filter(pk=self.pk).values_list("bank_account_id", "start_date").first()
        moved = stored != (self.bank_account_id, to_date(self.start_date))
        if moved:
            # Held as Account._check_cut_off holds it (O615), and before refuse_as_money_account shares it below:
            # shared first and held after is an upgrade, which two saves at once deadlock on (PostgreSQL, g55).
            list(row_lock_query(Account, self.bank_account_id))
        if stored is None or stored[0] != self.bank_account_id:
            from .money import refuse_as_money_account

            # A bank's statement is of an account money moves through.
            refuse_as_money_account(self.bank_account)
        if moved:
            # Reconciled from a day, the account's statements start on or after it, and what moved before it
            # cleared by then.
            cut_off = reconciled_from(self.bank_account_id)
            if cut_off is not None and to_date(self.start_date) < cut_off:
                raise ValidationError({"start_date": [
                    f"{self.bank_account} is reconciled from {cut_off}: a statement of it starts on or after "
                    "that day. What moved before it cleared by then, or is listed as outstanding at it."]})
        super().save(*args, **kwargs)

    @serialised("closed")
    def delete(self, *args, **kwargs):
        # Its lines go with it, and a line posted to an account would leave
        # its entry in the ledger with nothing to say why.
        if self.closed:
            raise ValidationError("This statement is closed. Reopen it to make changes.")
        if self.lines.filter(journal_entry__isnull=False).exists():
            raise ValidationError("Lines on this statement were posted to the ledger; reverse them first.")
        super().delete(*args, **kwargs)

    def line_total(self):
        return sum((line.amount for line in self.lines.all()), Decimal("0"))

    def computed_closing(self):
        return self.opening_balance + self.line_total()

    def statement_difference(self):
        """
        Closing balance the bank states, less what its own lines come to.

        Non-zero means the statement was keyed in wrong — a missing line
        or a typo — and there is no point reconciling against it until
        that is fixed.
        """
        return self.closing_balance - self.computed_closing()

    def unresolved_lines(self):
        return [line for line in self.lines.all() if not line.is_resolved()]

    def ledger_balance(self):
        """What the books say this account holds at the statement's end."""
        rows = JournalLine.objects.filter(
            account=self.bank_account, entry__posted=True, entry__date__lte=self.end_date
        ).aggregate(debit=models.Sum("debit"), credit=models.Sum("credit"))
        return (rows["debit"] or Decimal("0")) - (rows["credit"] or Decimal("0"))

    def unpresented(self):
        """
        Posted payments through this account that no statement line
        matches — cheques written but not yet cashed, mostly.

        These are the legitimate reason the books and the bank differ, and
        naming them is the difference between a reconciliation and a
        shrug.

        As they stood at the statement's end (O52), as unpresented_entries()
        reads them: presented by a line dated by then, voided by an entry
        dated by then. September's cheque of 400 presented on 2 October, or
        cancelled on 3 October, was outstanding on 30 September all the
        same; read from today's facts, September read nothing unpresented
        and differed by -400 for good.
        """
        return self._unseen()[0]

    def unreturned(self):
        """
        Payments voided by the statement's end whose money the bank showed
        arriving (or leaving) and no line by then shows it taking back: a
        cheque deposited, matched, bounced and voided, its return line still
        to come. The void's reversal is a reconciling item the other way
        until a line is matched to it (O230): left out, a void dated in one
        month with the bank's return line in the next left the books 400
        short of the bank with nothing named.
        """
        return self._unseen()[1]

    def _unseen(self):
        """
        (payments, voided payments): each payment's own movement and its void's
        reversal, as the bank had shown them by the statement's end. A payment
        voided by then that the bank showed neither way never reached it: its
        two movements net to nothing, and neither is listed.
        """
        presented = set(BankStatementLine.objects.filter(
            payment__isnull=False, date__lte=self.end_date).values_list("payment_id", flat=True))
        returned = set(BankStatementLine.objects.filter(
            returned_payment__isnull=False, date__lte=self.end_date).values_list("returned_payment_id", flat=True))
        payments = Payment.objects.filter(
            bank_account=self.bank_account, posted=True, payment_date__lte=self.end_date,
        ).select_related("voided_entry").order_by("payment_date", "pk")
        # From the account's cut-off (O615): a payment, and a void, dated before it cleared by then, but for a
        # payment listed as outstanding at it, which is read as itself.
        cut_off = reconciled_from(self.bank_account_id)
        listed = set(BankCutOffItem.objects.filter(bank_account_id=self.bank_account_id, payment__isnull=False)
                     .values_list("payment_id", flat=True))
        unpresented, unreturned, unvoided, never_shown = [], [], [], []
        for payment in payments:
            voided = payment.voided_entry_id is not None and payment.voided_entry.date <= self.end_date
            cleared = cut_off is not None and payment.pk not in listed
            seen = payment.pk in presented or (cleared and payment.payment_date < cut_off)
            seen_back = payment.pk in returned or (cleared and voided and payment.voided_entry.date < cut_off)
            if voided and not seen and not seen_back:
                never_shown.append(payment)
                continue
            if not seen:
                unpresented.append(payment)
            if voided and not seen_back:
                unreturned.append(payment)
            if seen_back and not voided:
                # The bank took it back by the statement's end and the books void it later (review F7): the
                # return is a reconciling item until the void, the payment's own amount the books still hold.
                unvoided.append(payment)
        self._unvoided = unvoided
        # Voided by the statement's end and shown by no line either way: reconciling nothing, unless this
        # statement shows both its movements (a cheque deposited and returned unpaid in the same month).
        self._never_shown = never_shown
        return unpresented, unreturned

    def returned_unvoided(self):
        """Payments a line by the statement's end shows the bank took back, voided in the books only after it."""
        self._unseen()
        return self._unvoided

    def unpresented_entries(self):
        """
        [(entry, amount)]: money moved through this account by the statement's
        end (bank_movements: a document's, or keyed by hand) that no statement
        line is matched to. A document's payment that was taken back is two
        such entries, and they net to nothing until the bank shows either; an
        entry keyed by hand and reversed, neither shown, is listed as neither.

        From the account's cut-off (O615), what moved before it cleared by
        then, but for an entry listed as outstanding at it; an entry that
        cancelled a listed item goes with the item.
        """
        bank = self.bank_account
        cut_off = reconciled_from(bank.pk)
        # Presented by the statement's end: a line of a later statement leaves it unpresented at this one's.
        matched = set(BankStatementLine.objects.filter(booked_entry__isnull=False, date__lte=self.end_date)
                      .values_list("booked_entry", flat=True))
        items = BankCutOffItem.objects.filter(bank_account=bank)
        listed = set(items.filter(entry__isnull=False).values_list("entry_id", flat=True))
        cancelling = items.filter(cancelled_by__isnull=False).values("cancelled_by")
        entries = list(bank_movements(bank).filter(date__lte=self.end_date).exclude(pk__in=cancelling)
                       .order_by("date", "pk"))

        def seen(entry):
            return entry.pk in matched or (cut_off is not None and entry.date < cut_off and entry.pk not in listed)

        hand = set(hand_movements(bank).filter(pk__in=[entry.pk for entry in entries]).values_list("pk", flat=True))
        netted = netted_by_hand(entries, hand, seen)
        return [(entry, moved_through(entry, bank)) for entry in entries
                if not seen(entry) and entry.pk not in netted]

    def outstanding_at_cut_off(self):
        """
        The plain items listed as outstanding at the account's cut-off (O615),
        cheques from before the books opened, that the bank had still not
        shown by the statement's end: matched by a line dated by then, or
        cancelled by an entry dated by then, an item is not. A payment or an
        entry listed is read as itself, with the payments and the entries.
        """
        return list(BankCutOffItem.objects.filter(
            bank_account_id=self.bank_account_id, payment__isnull=True, entry__isnull=True,
        ).exclude(line__date__lte=self.end_date).exclude(cancelled_by__date__lte=self.end_date).order_by("date", "pk"))

    def reconciliation(self):
        """
        Books to bank, with every reconciling item named.

        Reconciled when the ledger balance plus the payments the bank has
        not seen yet equals what the bank says it is holding.
        """
        unpresented, unreturned = self._unseen()
        unvoided = self._unvoided
        unpresented_entries = self.unpresented_entries()
        outstanding = self.outstanding_at_cut_off()
        adjustment = (sum((payment.signed_base_amount() for payment in unpresented), Decimal("0"))
                      - sum((payment.signed_base_amount() for payment in unreturned), Decimal("0"))
                      + sum((payment.signed_base_amount() for payment in unvoided), Decimal("0"))
                      + sum((amount for _, amount in unpresented_entries), Decimal("0"))
                      + sum((item.amount for item in outstanding), Decimal("0")))
        ledger = self.ledger_balance()
        return {
            "statement": self,
            "ledger_balance": ledger,
            "statement_balance": self.closing_balance,
            "unpresented": unpresented,
            "unreturned": unreturned,
            "returned_unvoided": unvoided,
            "unpresented_entries": unpresented_entries,
            "outstanding_at_cut_off": outstanding,
            "unpresented_total": adjustment,
            "unresolved_lines": self.unresolved_lines(),
            "statement_difference": self.statement_difference(),
            # The books, less what the bank has not seen, should be what
            # the bank says.
            "difference": (ledger - adjustment) - self.closing_balance,
        }

    def is_reconciled(self, report=None):
        """Books and bank agree with nothing unexplained: what close() asks before it signs off."""
        report = report if report is not None else self.reconciliation()
        return (
            report["difference"] == 0
            and report["statement_difference"] == 0
            and not report["unresolved_lines"]
        )

    @serialised("closed")
    def close(self):
        """
        Sign the statement off. Refused while anything is unexplained,
        because a reconciliation that closes over a difference is not a
        reconciliation.
        """
        if self.closed:
            raise ValidationError("This statement is already closed.")
        report = self.reconciliation()
        if report["statement_difference"]:
            raise ValidationError(
                f"The statement's own lines come to {self.computed_closing()}, not the "
                f"{self.closing_balance} it reports. Fix the statement before reconciling."
            )
        if report["unresolved_lines"]:
            raise ValidationError(
                f"{len(report['unresolved_lines'])} statement line(s) are still "
                "unexplained. Match them to a payment or post them to an account."
            )
        if report["difference"]:
            raise ValidationError(
                f"The books and the bank differ by {report['difference']} with nothing "
                "left to explain it."
            )
        self.closed = True
        self.closed_at = timezone.now()
        super(BankStatement, self).save(update_fields=["closed", "closed_at", "updated_at"])

    @serialised("closed")
    def reopen(self):
        if not self.closed:
            raise ValidationError("This statement is not closed.")
        self.closed = False
        self.closed_at = None
        super(BankStatement, self).save(update_fields=["closed", "closed_at", "updated_at"])

    def auto_match(self, tolerance_days=5, not_matched=None):
        """
        Match the obvious ones: same signed amount, same account, a date
        close by, and the payment not already matched.

        Deliberately conservative. An automatic match that is wrong is
        worse than no match, because nobody looks at it again — so two
        candidates for the same line means neither is taken.

        A match its own rules refuse (a voided payment the bank never took)
        is that line's alone (O414): one such line stopped the whole run and
        left the plain bank charges unmatched too. Each is tried in its own
        savepoint; `not_matched`, when given, collects (line, why), a line
        that more than one thing fits included.

        A cheque deposited and returned unpaid in one statement (drive acct6):
        its void dropped it from what is unpresented, so neither the deposit
        line nor the return line had a candidate, and nothing said so. It is
        matched now when the statement shows both its movements, the pair
        together (_bounced_pairs), and never one line alone: offered on its
        own, a receipt keyed twice and voided explained two bank lines the
        books never had, and stood beside its genuine twin as a second
        candidate for the real deposit (review of acct6). The run goes round
        again while a round matches something, since a match can leave
        another line with one candidate, and says why only for what the last
        round left.
        """
        matched = []
        while True:
            refused = []
            done = self._match_round(tolerance_days, refused)
            matched += done
            if not done:
                break
        if not_matched is not None:
            not_matched.extend(refused)
        return matched

    def _match_round(self, tolerance_days, refused):
        """One pass of auto_match over the lines still unexplained: the lines matched; refusals into `refused`."""
        matched = []
        near = lambda day, line: abs((to_date(day) - to_date(line.date)).days) <= tolerance_days  # noqa: E731
        for line in self.lines.order_by("date", "pk"):
            line.refresh_from_db()  # a bounced pair matched earlier in the round may have taken it
            if line.is_resolved():
                continue
            candidates = self._candidates(line, near)
            bounced = [pair for pair in self._bounced_pairs(near) if line in pair[1:]]
            if len(candidates) + len(bounced) > 1:
                refused.append((line, f"{len(candidates) + len(bounced)} payments or entries of {line.amount} are "
                                      "near it; match it by hand"))
                continue
            if bounced:
                payment, deposit, back = bounced[0]
                other = back if line == deposit else deposit
                fits_other = self._candidates(other, near) + [p for p in self._bounced_pairs(near) if other in p[1:]]
                if len(fits_other) > 1:
                    refused.append((line, f"{payment.number} was voided, and this statement shows it deposited and "
                                          "taken back, but something else fits one of those lines too; match them "
                                          "by hand"))
                    continue
                try:
                    with transaction.atomic():
                        lock_rows(self, deposit, back)  # both lines in key order, whichever match() asks first
                        back.match(payment)  # its return first, as match() asks; both lines or neither
                        deposit.match(payment)
                except ValidationError as refusal:
                    refused.append((line, " ".join(refusal.messages)))
                    continue
                matched += [deposit, back]
            elif candidates:
                match, what = candidates[0]
                try:
                    with transaction.atomic():
                        match(what)
                except ValidationError as refusal:
                    refused.append((line, " ".join(refusal.messages)))
                    continue
                matched.append(line)
        return matched

    def _candidates(self, line, near):
        """What auto_match may explain `line` with on its own: (how, what)."""
        unpresented, unreturned = self._unseen()
        return [
            (line.match, payment) for payment in unpresented
            if payment.signed_base_amount() == line.amount and near(payment.payment_date, line)
        ] + [
            # The bank taking back a payment it showed, voided since: its own amount the other way, near the void.
            (line.match, payment) for payment in unreturned
            if -payment.signed_base_amount() == line.amount and near(payment.voided_entry.date, line)
        ] + [
            (line.match_entry, entry) for entry, amount in self.unpresented_entries()
            if amount == line.amount and near(entry.date, line)
        ] + [
            # A cheque from before the books is presented whenever its payee banks it: no date to be near.
            (line.match_cut_off_item, item) for item in self.outstanding_at_cut_off() if item.amount == line.amount
        ]

    def _bounced_pairs(self, near):
        """
        (payment, deposit line, return line) for a payment voided by the statement's end that no line shows
        either way, where two lines still open here show both its movements: its amount near its date, then its
        amount the other way near the void. Neither line alone says the bank ever had it (review of acct6): a
        receipt keyed twice and voided is such a payment too, and a debit of its amount near the void is then
        something else the books do not have. So the return is on or after the deposit, and the void too, since a
        payment voided because the bank sent it back was voided after the bank had it.
        """
        self._unseen()
        open_lines = [line for line in self.lines.order_by("date", "pk") if not line.is_resolved()]
        pairs = []
        for payment in self._never_shown:
            amount, voided_on = payment.signed_base_amount(), to_date(payment.voided_entry.date)
            for deposit in open_lines:
                banked = to_date(deposit.date)
                if deposit.amount != amount or not near(payment.payment_date, deposit) or voided_on < banked:
                    continue
                pairs += [
                    (payment, deposit, back) for back in open_lines
                    if back.amount == -amount and near(voided_on, back)
                    and to_date(back.date) >= max(banked, to_date(payment.payment_date))
                ]
        return pairs


class BankCutOffItem(AuditModel):
    """
    What was outstanding at a bank account's cut-off (O615): money the books
    had moved through it that the bank had not shown by the day the account
    is reconciled from. Everything else dated before that day cleared by
    then; these are reconciling items until a statement line shows them.

    A payment or an entry from before the cut-off is read as itself from
    then on: matched as a payment or an entry, cancelled by its own void or
    reversal. A plain amount is a cheque from before the books opened, inside
    their opening balance: matched to its line here, or cancelled by the
    entry that put its money back.
    """

    # A pairing with the entry that cancels it, not a correction of the item: taken back before that entry is.
    CORRECTIONS_TAKEN_BACK = {"cancelled_by": "uncancel(): outstanding again from the cancelling entry's day"}

    bank_account = models.ForeignKey(Account, on_delete=models.PROTECT, related_name="cut_off_items")
    payment = models.ForeignKey(
        Payment, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="A payment from before the cut-off the bank had not shown by then.")
    entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="An entry through the bank from before the cut-off it had not shown by then: a journal keyed "
                  "by hand, a challan paid over.")
    date = models.DateField(blank=True, help_text="The day it was written: a payment's or an entry's own.")
    reference = models.CharField(max_length=64, blank=True, help_text="The cheque's number")
    description = models.CharField(max_length=255, blank=True)
    amount = models.DecimalField(
        max_digits=18, decimal_places=2, blank=True,
        help_text="As the bank will show it: money in positive, a cheque issued negative. A payment's or an "
                  "entry's own.")
    cancelled_by = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="The entry that put a plain item's money back: a cheque from before the books, cancelled.")

    class Meta:
        ordering = ["bank_account", "date", "id"]
        verbose_name = "item outstanding at a bank's cut-off"
        constraints = [
            models.CheckConstraint(check=~Q(amount=0), name="cut_off_item_amount_not_zero"),
            models.CheckConstraint(check=Q(payment__isnull=True) | Q(entry__isnull=True),
                                   name="cut_off_item_a_payment_or_an_entry"),
            models.UniqueConstraint(fields=["payment"], condition=Q(payment__isnull=False),
                                    name="one_cut_off_item_per_payment"),
            models.UniqueConstraint(fields=["entry"], condition=Q(entry__isnull=False),
                                    name="one_cut_off_item_per_entry"),
            models.UniqueConstraint(fields=["cancelled_by"], condition=Q(cancelled_by__isnull=False),
                                    name="one_cut_off_item_per_cancelling_entry"),
        ]

    def __str__(self):
        what = self.reference or self.description or (f"JE-{self.entry_id}" if self.entry_id else "an item")
        return f"{what} of {self.amount} on {self.date}"

    def _hold_the_bank(self, since=None):
        """
        The account (and the one it named before), held with every statement of it, and refused if one of
        those statements is closed (ending on or after `since`, when given): each reads what was outstanding
        at the cut-off. Held against close(), which holds its statement as it reads them.
        """
        ids = {self.bank_account_id}
        if self.pk is not None:
            ids |= set(BankCutOffItem.objects.filter(pk=self.pk).values_list("bank_account_id", flat=True))
        banks = list(Account.objects.filter(pk__in=ids))
        statements = list(BankStatement.objects.filter(bank_account_id__in=ids))
        lock_rows(*banks, *statements)
        closed = min((statement for statement in statements if statement.closed
                      and (since is None or statement.end_date >= to_date(since))),
                     default=None, key=lambda statement: statement.end_date)
        if closed is not None:
            raise ValidationError(
                f"{closed} is closed and reads what was outstanding at its account's cut-off; reopen it first.")
        return next(bank for bank in banks if bank.pk == self.bank_account_id)

    def _refuse_if_settled(self):
        shown = BankStatementLine.objects.filter(cut_off_item_id=self.pk).select_related("statement").first()
        if shown is not None:
            raise ValidationError(f"{self} is matched to a line of {shown.statement}; unmatch it first.")
        if BankCutOffItem.objects.filter(pk=self.pk, cancelled_by__isnull=False).exists():
            raise ValidationError(f"{self} is cancelled; take the cancellation back first.")

    @transaction.atomic
    def save(self, *args, **kwargs):
        bank = self._hold_the_bank()
        cut_off = bank.reconciled_from
        if not bank.holds_money or cut_off is None:
            raise ValidationError({"bank_account": [
                f"{bank} has no day its statements are reconciled from; set it on the account first: what is "
                "listed here was outstanding at that day."]})
        if self.pk is not None:
            self._refuse_if_settled()
        if self.payment_id and self.entry_id:
            raise ValidationError({"entry": ["An item is a payment or an entry, not both."]})
        if self.payment_id:
            self._read_payment(bank, cut_off)
        elif self.entry_id:
            self._read_entry(bank, cut_off)
        else:
            if not self.date:
                raise ValidationError({"date": ["The day the cheque was written."]})
            if not self.amount:
                raise ValidationError({"amount": [
                    "What the bank will show: money in positive, a cheque issued negative."]})
        self.date = to_date(self.date)
        if self.date >= cut_off:
            raise ValidationError({"date": [
                f"{bank} is reconciled from {cut_off}: what was outstanding then was written before it."]})
        super().save(*args, **kwargs)

    def _read_payment(self, bank, cut_off):
        payment = Payment.objects.select_related("party", "voided_entry").get(pk=self.payment_id)
        if not payment.posted:
            raise ValidationError({"payment": ["Only a posted payment moved money."]})
        if payment.bank_account_id != bank.pk:
            raise ValidationError({"payment": [f"{payment.number} went through another account."]})
        listed = BankCutOffItem.objects.filter(payment=payment).exclude(pk=self.pk).first()
        if listed is not None:
            raise ValidationError({"payment": [f"{payment.number} is listed already, as {listed}."]})
        if payment.voided_entry_id and payment.voided_entry.date < cut_off:
            raise ValidationError({"payment": [
                f"{payment.number} was voided on {payment.voided_entry.date}, before the cut-off: it was not "
                "outstanding at it."]})
        self.date, self.amount = payment.payment_date, payment.signed_base_amount()
        self.reference = self.reference or payment.number
        self.description = self.description or payment.party.name[:255]

    def _read_entry(self, bank, cut_off):
        entry = JournalEntry.objects.get(pk=self.entry_id)
        if not bank_movements(bank).filter(pk=entry.pk).exists():
            raise ValidationError({"entry": [
                f"JE-{entry.pk} is not money moved through {bank} by hand or by a challan or a claim: a payment is "
                "listed as a payment, and a valuation moved nothing the bank shows."]})
        listed = BankCutOffItem.objects.filter(entry=entry).exclude(pk=self.pk).first()
        if listed is not None:
            raise ValidationError({"entry": [f"JE-{entry.pk} is listed already, as {listed}."]})
        reversal = JournalEntry.objects.filter(reverses=entry, posted=True, date__lt=cut_off).first()
        if reversal is not None:
            raise ValidationError({"entry": [
                f"JE-{entry.pk} was reversed by JE-{reversal.pk} on {reversal.date}, before the cut-off: it was "
                "not outstanding at it."]})
        moved = moved_through(entry, bank)
        if not moved:
            raise ValidationError({"entry": [f"JE-{entry.pk} moved nothing through {bank}."]})
        self.date, self.amount = entry.date, moved
        self.reference = self.reference or entry.reference
        self.description = self.description or entry.memo[:255]

    @transaction.atomic
    def delete(self, *args, **kwargs):
        self._hold_the_bank()
        self._refuse_if_settled()
        super().delete(*args, **kwargs)

    @transaction.atomic
    def cancel(self, entry):
        """
        A plain item taken back by the entry that put its money back: a cheque from before the books, never
        presented, and the journal that returned it to the books. From the entry's day the two net to nothing
        and neither is listed. A payment or entry listed is cancelled by its own void or reversal.
        """
        bank = self._hold_the_bank(since=entry.date)
        lock_rows(self)
        if self.payment_id or self.entry_id:
            raise ValidationError(f"{self} is a payment or an entry: void or reverse it instead, and it goes.")
        self._refuse_if_settled()
        if not hand_movements(bank).filter(pk=entry.pk).exists():
            raise ValidationError(
                f"JE-{entry.pk} is not an entry keyed by hand through {bank}: an item is cancelled by the journal "
                "that put its money back.")
        if moved_through(entry, bank) != -self.amount:
            raise ValidationError(
                f"JE-{entry.pk} moved {moved_through(entry, bank)} through {bank}; taking back {self} moves "
                f"{-self.amount}.")
        if entry.date < bank.reconciled_from:
            raise ValidationError(f"JE-{entry.pk} is dated before the cut-off, where {self} was outstanding.")
        shown = BankStatementLine.objects.filter(booked_entry=entry).select_related("statement").first()
        if shown is not None:
            raise ValidationError(f"JE-{entry.pk} is matched to a line of {shown.statement}: the bank showed it.")
        other = BankCutOffItem.objects.filter(Q(cancelled_by=entry) | Q(entry=entry)).first()
        if other is not None:
            raise ValidationError(f"JE-{entry.pk} is {other} already.")
        self.cancelled_by = entry
        super().save(update_fields=["cancelled_by", "updated_at"])

    @transaction.atomic
    def uncancel(self):
        """The cancellation taken back: outstanding again from the cancelling entry's day."""
        # The bank and its statements first, then the item, as cancel() takes them: the other way round, the two
        # at once could each hold what the other waits for.
        since = BankCutOffItem.objects.filter(pk=self.pk).values_list("cancelled_by__date", flat=True).first()
        if since is None:
            raise ValidationError(f"{self} is not cancelled.")
        self._hold_the_bank(since=since)
        lock_rows(self)
        if self.cancelled_by_id is None:
            raise ValidationError(f"{self} is not cancelled.")
        self._hold_the_bank(since=self.cancelled_by.date)  # asked again of what the lock read; held already
        self.cancelled_by = None
        super().save(update_fields=["cancelled_by", "updated_at"])


class BankStatementLine(AuditModel):
    """
    One movement as the bank reports it, signed the way a bank sees it:
    positive is money arriving.
    """

    statement = models.ForeignKey(BankStatement, on_delete=models.CASCADE, related_name="lines")
    date = models.DateField()
    description = models.CharField(max_length=255, blank=True)
    reference = models.CharField(max_length=64, blank=True)
    amount = models.DecimalField(
        max_digits=18, decimal_places=2,
        help_text="Positive for money in, negative for money out.",
    )
    payment = models.ForeignKey(
        Payment, null=True, blank=True, on_delete=models.PROTECT,
        related_name="statement_lines",
        help_text="The payment this line is, once matched.",
    )
    journal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT,
        related_name="+", editable=False,
        help_text="Set when this line was posted directly — bank charges, interest.",
    )
    returned_payment = models.OneToOneField(
        Payment, null=True, blank=True, on_delete=models.PROTECT, related_name="returned_line",
        help_text="The payment the bank took back on this line: a cheque returned unpaid, a transfer recalled.",
    )
    booked_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="Money already booked through the bank, not as a payment: a TDS challan, an expense claim "
                  "paid out, a journal keyed by hand. Matched to it, not posted again.",
    )
    cut_off_item = models.OneToOneField(
        BankCutOffItem, null=True, blank=True, on_delete=models.PROTECT, related_name="line", editable=False,
        help_text="A cheque from before the books, outstanding at the account's cut-off, that this line shows.",
    )

    class Meta:
        ordering = ["date", "id"]
        constraints = [
            models.CheckConstraint(check=~Q(amount=0), name="statement_line_amount_not_zero"),
            models.UniqueConstraint(fields=["payment"], name="one_statement_line_per_payment"),
            models.UniqueConstraint(fields=["booked_entry"], name="one_statement_line_per_booked_entry"),
        ]

    def __str__(self):
        return f"{self.date:%d %b %Y} {self.description} {self.amount}"

    def is_resolved(self):
        return bool(self.payment_id or self.journal_entry_id or self.returned_payment_id or self.booked_entry_id
                    or self.cut_off_item_id)

    def _refuse_cleared(self, day, listed, what):
        """Dated before the account's cut-off and not listed as outstanding at it, it cleared by then (O615)."""
        cut_off = reconciled_from(self.statement.bank_account_id)
        if cut_off is not None and to_date(day) < cut_off and not listed:
            raise ValidationError(
                f"{what} is dated {to_date(day)}, before {self.statement.bank_account} is reconciled from "
                f"({cut_off}): it cleared by then. If the bank had not shown it by then, list it as outstanding "
                "at the cut-off first.")

    def locked_before_it(self):
        """The statements it leaves and joins, as save() holds them (apps.core.models.answer_to_its_document)."""
        return documents_it_answers_to(self, "statement")

    def _check_open(self):
        # Under the statement's lock, which close() holds while it reads the lines: asked unlocked, a
        # line was unmatched as its statement closed, and the statement closed over it unexplained (O63).
        answer_to_its_document(self, "statement", "This statement is closed. Reopen it to make changes.",
                               fixed=lambda statement: statement.closed)

    @transaction.atomic
    def save(self, *args, **kwargs):
        self._check_open()
        if not self._state.adding:
            # Matching checked the amount against the payment, and posting
            # booked it; changed afterwards, the line says one thing and
            # what explains it another.
            before = BankStatementLine.objects.get(pk=self.pk)
            moved = (before.amount, before.date, before.statement_id) != (
                self.amount, to_date(self.date), self.statement_id)
            if moved and before.is_resolved():
                raise ValidationError("This line is explained already; unmatch or reverse it before "
                                      "changing it.")
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        self._check_open()
        if self.journal_entry_id:
            raise ValidationError("This line was posted to the ledger; reverse it first.")
        super().delete(*args, **kwargs)

    @serialised("payment", "journal_entry", "returned_payment", "booked_entry", "cut_off_item", held_first=True)
    def match(self, payment):
        """Say this line is that payment."""
        if self.is_resolved():
            raise ValidationError("This line is already explained.")
        if not payment.posted:
            raise ValidationError("Only a posted payment can be matched.")
        if payment.bank_account_id != self.statement.bank_account_id:
            raise ValidationError("That payment went through a different bank account.")
        if payment.is_voided():
            returned = BankStatementLine.objects.filter(returned_payment=payment).select_related("statement").first()
            # The bank taking it back: a cheque returned unpaid, the payment's own amount the other
            # way. Matched nowhere, a bounce reported after its cheque's statement closed could
            # never be explained: posted instead, it took the money off the books a second time.
            if self.amount == -payment.signed_base_amount():
                voided_on = payment.voided_entry.date if payment.voided_entry_id else payment.payment_date
                self._refuse_cleared(voided_on, BankCutOffItem.objects.filter(payment=payment).exists(),
                                     f"The void of {payment.number}")
                if returned is not None:
                    raise ValidationError(f"The bank's return of that payment is already matched, on {returned.statement}.")
                if to_date(self.date) < to_date(payment.payment_date):
                    raise ValidationError("A payment is not returned before it was made.")
                self.returned_payment = payment
                self.save(update_fields=["returned_payment", "updated_at"])
                return self
            # Voided because it never happened, it never reached the bank; one the bank returned did.
            if returned is None:
                raise ValidationError("A voided payment never reached the bank, unless the bank returned it: "
                                      "match the line that returned it first.")
        self._refuse_cleared(payment.payment_date, BankCutOffItem.objects.filter(payment=payment).exists(),
                             payment.number)
        elsewhere = BankStatementLine.objects.filter(payment=payment).select_related("statement").first()
        if elsewhere is not None:
            raise ValidationError(f"That payment is already matched, on the statement {elsewhere.statement}.")
        if payment.signed_base_amount() != self.amount:
            raise ValidationError(
                f"The bank shows {self.amount} and the payment is "
                f"{payment.signed_base_amount()}. Matching them would hide the difference."
            )
        self.payment = payment
        self.save(update_fields=["payment", "updated_at"])
        return self

    @serialised("payment", "journal_entry", "returned_payment", "booked_entry", "cut_off_item", held_first=True)
    def match_entry(self, entry):
        """
        Say this line is money already booked through the bank (a TDS challan,
        an expense claim paid out, a journal keyed by hand), as match() says it
        of a payment. Explained by posting instead, the books took it twice.
        """
        if self.is_resolved():
            raise ValidationError("This line is already explained.")
        bank = self.statement.bank_account
        if not bank_movements(bank).filter(pk=entry.pk).exists():
            raise ValidationError(f"JE-{entry.pk} is not money moved through {bank} by hand or by a challan or a "
                                  "claim: match a payment as a payment, and post what nothing booked.")
        cancels = BankCutOffItem.objects.filter(cancelled_by=entry).first()
        if cancels is not None:
            raise ValidationError(f"JE-{entry.pk} cancels {cancels}, outstanding at the cut-off: the bank never "
                                  "shows it.")
        self._refuse_cleared(entry.date, BankCutOffItem.objects.filter(entry=entry).exists(), f"JE-{entry.pk}")
        # Keyed by hand and taken back, it never reached the bank, unless the bank took it back too: as a voided
        # payment is matched only after its return (O614). A document's void is corrected through the document.
        reversal = JournalEntry.objects.filter(reverses=entry, posted=True).first()
        if (reversal is not None and hand_movements(bank).filter(pk=entry.pk).exists()
                and not BankStatementLine.objects.filter(booked_entry=reversal).exists()):
            raise ValidationError(
                f"JE-{entry.pk} was reversed by JE-{reversal.pk}: keyed by hand and taken back, it never reached the "
                f"bank, unless the bank took it back too. Match the line that took it back to JE-{reversal.pk} first.")
        elsewhere = BankStatementLine.objects.filter(booked_entry=entry).select_related("statement").first()
        if elsewhere is not None:
            raise ValidationError(f"JE-{entry.pk} is already matched, on the statement {elsewhere.statement}.")
        moved = moved_through(entry, bank)
        if moved != self.amount:
            raise ValidationError(f"The bank shows {self.amount} and JE-{entry.pk} moved {moved}. Matching them "
                                  "would hide the difference.")
        self.booked_entry = entry
        self.save(update_fields=["booked_entry", "updated_at"])
        return self

    @serialised("payment", "journal_entry", "returned_payment", "booked_entry", "cut_off_item", held_first=True)
    def match_cut_off_item(self, item):
        """
        Say this line is a plain item outstanding at the account's cut-off (O615): a cheque from before the
        books, presented now. A payment or an entry listed is matched as itself.
        """
        if self.is_resolved():
            raise ValidationError("This line is already explained.")
        # Read after the line's statement is held, which cancel() holds too: the item in hand may be stale.
        item = BankCutOffItem.objects.get(pk=item.pk)
        if item.bank_account_id != self.statement.bank_account_id:
            raise ValidationError(f"{item} was outstanding on another account.")
        if item.payment_id or item.entry_id:
            raise ValidationError(f"{item} is a payment or an entry: match the line to it as one.")
        if item.cancelled_by_id:
            raise ValidationError(f"{item} was cancelled by JE-{item.cancelled_by_id}; the bank does not show it.")
        elsewhere = BankStatementLine.objects.filter(cut_off_item=item).select_related("statement").first()
        if elsewhere is not None:
            raise ValidationError(f"{item} is already matched, on the statement {elsewhere.statement}.")
        if item.amount != self.amount:
            raise ValidationError(f"The bank shows {self.amount} and {item} is {item.amount}. Matching them would "
                                  "hide the difference.")
        self.cut_off_item = item
        self.save(update_fields=["cut_off_item", "updated_at"])
        return self

    @serialised("payment", "journal_entry", "returned_payment", "booked_entry", "cut_off_item", held_first=True)
    def unmatch(self):
        if self.journal_entry_id:
            raise ValidationError("This line was posted, not matched. Reverse it instead.")
        if self.cut_off_item_id:
            self.cut_off_item = None
            self.save(update_fields=["cut_off_item", "updated_at"])
            return
        if self.booked_entry_id:
            self.booked_entry = None
            self.save(update_fields=["booked_entry", "updated_at"])
            return
        if not (self.payment_id or self.returned_payment_id):
            raise ValidationError("This line is not matched.")
        # The return comes off after the payment's own line, as it went on before it: alone, that
        # line says a voided payment reached the bank and nothing says the bank gave it back.
        if self.returned_payment_id and BankStatementLine.objects.filter(payment_id=self.returned_payment_id).exists():
            raise ValidationError("That payment's own line is still matched to it; unmatch that line first.")
        self.payment = self.returned_payment = None
        self.save(update_fields=["payment", "returned_payment", "updated_at"])

    @serialised("payment", "journal_entry", "returned_payment", "booked_entry", "cut_off_item", held_first=True)
    def post_to(self, account, party=None, memo=""):
        """
        Explain a line that is not a payment at all — a bank charge,
        interest, a direct debit nobody recorded — by posting it straight
        to an account.

        Without this, reconciliation stalls on the handful of lines the
        bank originates, and those are exactly the ones nobody would
        otherwise enter.
        """
        if self.is_resolved():
            raise ValidationError("This line is already explained.")
        bank = self.statement.bank_account
        entry = self.already_booked()
        if entry is not None:
            raise ValidationError(
                f"JE-{entry.pk} ({entry.reference or entry.memo}) already moved {self.amount} through {bank} on "
                f"{entry.date} and no line is matched to it: match this line to it rather than post it again.")
        memo = memo or self.description or f"Bank statement {self.statement}"
        from apps.core.models import Company

        base = Company.get().base_currency_id
        if bank.currency_id and bank.currency_id != base:
            raise ValidationError(f"{bank} is kept in {bank.currency.code}; a line posted from its statement would "
                                  "carry base money (review F8). Record it as a payment in its currency.")
        entry = JournalEntry.objects.create(
            date=to_date(self.date), reference=self.reference, memo=memo
        )
        size = abs(self.amount)
        money_in = self.amount > 0
        JournalLine.objects.create(
            entry=entry, account=bank, party=party,
            debit=size if money_in else Decimal("0"),
            credit=Decimal("0") if money_in else size,
            description=memo,
        )
        JournalLine.objects.create(
            entry=entry, account=account, party=party,
            debit=Decimal("0") if money_in else size,
            credit=size if money_in else Decimal("0"),
            description=memo,
        )
        entry.post()
        self.journal_entry = entry
        self.save(update_fields=["journal_entry", "updated_at"])
        return entry

    def already_booked(self):
        """
        The entry the books already carry for this line, if any: money moved through the bank by a document or by
        hand, on the line's day, of its amount, that no line is matched to. Such a line is matched to it, never
        posted (post_to refuses); a bank rule that would post it proposes the match instead (bank_rules.proposal).
        """
        bank = self.statement.bank_account
        # A line a document already booked (a challan, a claim) is matched to it, not
        # posted a second time: the bank and the account it went to would carry it twice (O164).
        matched = BankStatementLine.objects.filter(booked_entry__isnull=False).values("booked_entry")
        # Nor what the bank never shows (O614): an entry keyed by hand and reversed, or its reversal (a line's own
        # posting, reversed, is posted again), and the entry that cancelled an item outstanding at the cut-off.
        taken_back = hand_movements(bank).filter(Q(reversed_by__isnull=False) | Q(reverses__isnull=False))
        cancelling = BankCutOffItem.objects.filter(cancelled_by__isnull=False).values("cancelled_by")
        for entry in (bank_movements(bank).filter(date=to_date(self.date)).exclude(pk__in=matched)
                      .exclude(pk__in=taken_back.values("pk")).exclude(pk__in=cancelling).order_by("pk")):
            if moved_through(entry, bank) == self.amount:
                return entry
        return None

    @serialised("payment", "journal_entry", "returned_payment", "booked_entry", "cut_off_item", held_first=True)
    @takes_back
    def reverse_posting(self, on_date=None):
        """
        Take back a line posted to the wrong account. `unmatch` said to
        reverse it and nothing could: the entry stayed, and the line read
        as explained by it whatever was done to the entry by hand.
        """
        if not self.journal_entry_id:
            raise ValidationError("This line was not posted to an account.")
        # On the posting's own date by default: dated later, the bank
        # account to the statement's end still holds the wrong posting, and
        # once the line is posted again it holds the movement twice.
        posted_on = self.journal_entry.date
        reversal = self.journal_entry.create_reversal(
            entry_date=correction_date(to_date(on_date) or posted_on, posted_on,
                                       f"{self} is not reversed on", "it was posted"),
            memo=f"Reversed: {self.journal_entry.memo}",
        )
        self.journal_entry = None
        self.save(update_fields=["journal_entry", "updated_at"])
        return reversal


from .gst import GstSettings  # noqa: E402,F401
from .analytic import CostCentre  # noqa: E402,F401
from .budgets import Budget, BudgetLine  # noqa: E402,F401
from .recurring import RecurringJournal, RecurringJournalLine  # noqa: E402,F401
from .tds import TdsRate, TdsSection  # noqa: E402,F401
from .bank_rate import BankRate  # noqa: E402,F401
from .gst import LetterOfUndertaking  # noqa: E402,F401
from .tcs import SeededDefault, TcsCertificate, TcsDeclaration, TcsRate, TcsSection  # noqa: E402,F401


# The reference the go-live opening-balances entry carries (imports.importer): by it a second run finds the
# first, and an asset brought in as an opening balance finds whether its accounts came in that way already.
OPENING_BALANCES_REFERENCE = "Opening balances"


class BooksOpening(AuditModel):
    """
    The day the books opened, and the equity account opening balances stand
    against: one row, set once. What the old system left is brought in on
    that day against that account (the opening-balance import, an asset
    typed in by hand), so changing either is refused once anything is
    posted on or before the day, the old one or the new: those entries
    were written against it.
    """

    opened_on = models.DateField(help_text="The day the books opened: opening balances are dated it.")
    opening_account = models.ForeignKey(
        Account, on_delete=models.PROTECT, related_name="+",
        help_text="The equity account opening balances stand against.")

    class Meta:
        verbose_name = "books opening"

    def __str__(self):
        return f"Books opened on {self.opened_on} against {self.opening_account}"

    @classmethod
    def get(cls):
        return cls.objects.select_related("opening_account").order_by("pk").first()

    @transaction.atomic
    def save(self, *args, **kwargs):
        self.opened_on = to_date(self.opened_on)
        account = Account.objects.get(pk=self.opening_account_id)
        if account.account_type != AccountType.EQUITY:
            raise ValidationError(f"{account} is not an equity account; opening balances stand against equity.")
        if self.pk is None and BooksOpening.objects.exists():
            raise ValidationError("The books opened once: change the day they opened, not a second one.")
        if self.pk is None:
            # Opened on a day something is already posted on or before: those entries stood in books
            # that had not opened (review F5), as the change below refuses.
            posted = JournalEntry.objects.filter(posted=True, date__lte=self.opened_on).order_by("date", "pk").first()
            if posted is not None:
                raise ValidationError(
                    f"{posted.reference or posted.memo or posted} is posted on {posted.date}, on or before "
                    f"{self.opened_on}: the books cannot open on a day after what is already in them. "
                    "Open them on an earlier day, or reverse what was posted.")
        if self.pk is not None:
            numbering_first()  # a raw row lock, after the company's numbering row (O257)
            before = BooksOpening.objects.select_for_update(no_key=True).get(pk=self.pk)
            if (before.opened_on, before.opening_account_id) != (self.opened_on, self.opening_account_id):
                last = max(before.opened_on, self.opened_on)
                posted = JournalEntry.objects.filter(posted=True, date__lte=last).order_by("date", "pk").first()
                if posted is not None:
                    raise ValidationError(
                        f"The books opened on {before.opened_on} against {before.opening_account}, and "
                        f"{posted.reference or posted.memo or posted} is posted on {posted.date}, on or before that "
                        "day: opening balances were written against it. Reverse what was posted first.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if JournalEntry.objects.filter(posted=True, date__lte=self.opened_on).exists():
            raise ValidationError(f"Something is posted on or before {self.opened_on}, against the books' opening.")
        return super().delete(*args, **kwargs)


from .restatement import Restatement, RestatementLine, RestatementRate  # noqa: E402,F401
from .prepaid import PrepaidRelease, PrepaidSchedule  # noqa: E402,F401
from .bank_rules import BankRule  # noqa: E402,F401
from .bank_file import VendorTransfer, VendorTransferFile  # noqa: E402,F401
from .confirmations import (BalanceConfirmation, BalanceConfirmationLine, BalanceConfirmationRun,  # noqa: E402,F401
                            ReplyItem)
