"""
Balance confirmations: a letter to each chosen customer or vendor stating their balance in our books as at a day,
with the open documents behind it; their reply; and the differences left to clear (w3).

**A run** is a day and a side (customers, what they owe us; vendors, what we owe them). Each party added to it gets
a letter, `BalanceConfirmation`, whose balance and lines are worked out once, as the party is added, and kept:

- the balance is the ledger's, what the side's control accounts hold for the party at the close of the day (the
  books, which is what an auditor asks the party to confirm);
- the lines are the documents open on that day, each at what was open on it then (a payment, a note, a write-off
  dated after the day is added back: restatement.document_open_on), with money paid ahead or on account; a
  foreign document at the base the ledger carried for it (restatement.carried_on). Whatever of the balance no
  open document explains (a journal to the control account, a restatement on its own day, an opening balance)
  is one more line, said in words, so the letter always foots to the balance it states.

**Kept, not recomputed (mistake 4).** A reply is compared with the balance the letter told the party, never with
the books as they read when the reply comes. A bill dated before the day and posted after the letter went would
otherwise make the books agree with a figure the party was never sent, and the difference they wrote about would
vanish unexplained. The books as they now read for the day are shown beside it (books_now), for clearing.

**The reply** is agreed, or differs: their balance, and the items of their list that explain it (ReplyItem). The
difference is their balance less ours as told; what their items do not explain is left over in words. Each item
is cleared when it is dealt with (a bill posted, a payment they had not seen), and the differences to clear are
every item not yet cleared, and every letter whose items do not add up to its difference.

Reverse, edit and delete paths:
- a reply is withdrawn (the letter awaits a reply again, its items gone), not while an item of it is cleared;
- an item is changed or deleted while not cleared; cleared, it is un-cleared first;
- a letter not emailed and not answered is deleted, and so is a run none of whose letters is; the day and side of
  a run are fixed once it is made: a run for another day is a new run;
- an email sent is sent: it is written in the letter's history (apps.core.mail.deliver) and on the letter.
"""

from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from apps.core.models import (AuditModel, DocumentSequence, Party, answer_to_its_document, day_that_has_come,
                              documents_it_answers_to, gives_back_its_number, lock_rows, serialised, to_date)

from .models import round_money


class ConfirmationSide(models.TextChoices):
    RECEIVABLE = "receivable", "Customers: what they owe us"
    PAYABLE = "payable", "Vendors: what we owe them"


class ReplyStatus(models.TextChoices):
    AWAITING = "awaiting", "Awaiting reply"
    AGREED = "agreed", "Agreed"
    DIFFERS = "differs", "Differs"


class LineKind(models.TextChoices):
    DOCUMENT = "document", "Open document"
    NOTE = "note", "Note owed back"
    ON_ACCOUNT = "on_account", "On account"
    OTHER = "other", "Other entries"


# -- what the books say for a party on a day ---------------------------------------------------------------------

def _side(name):
    from .balances import SIDES

    if name not in SIDES:
        raise ValidationError({"side": [f"There is no {name} side to confirm: customers or vendors."]})
    return SIDES[name]


def balance_as_at(side_name, party, day):
    """
    What the side's control accounts held for `party` at the close of `day`, from the ledger, signed as the side
    reads: on the receivable, positive is owed by them; on the payable, positive is owed to them.
    """
    side = _side(side_name)
    from .models import JournalLine

    rows = JournalLine.objects.filter(account__in=side.control_accounts(), party=party, entry__posted=True,
                                      entry__date__lte=day).aggregate(debit=Sum("debit"), credit=Sum("credit"))
    return round_money(side.sign * ((rows["debit"] or Decimal("0")) - (rows["credit"] or Decimal("0"))))


def open_items_as_at(side_name, party, day):
    """
    [dict(kind, reference, their_reference, date, currency_code, open_in_currency, amount)] behind the balance at the
    close of `day`: each document open then, at what was open on it then; each note owed back; money on account.
    `amount` in the base currency, signed as balance_as_at reads.
    """
    from .models import Payment
    from .restatement import _stood_on, carried_on, document_open_on, is_foreign
    from .settlement import allocations_of, booked_by, booked_on

    side = _side(side_name)
    rows = []
    documents = side.model.objects.filter(**{side.party_field: party, "posted": True,
                                             f"{side.date_field}__lte": day}).select_related("currency")
    for document in documents.order_by(side.date_field, "pk"):
        later = document.settled_otherwise_on() if hasattr(document, "settled_otherwise_on") else []
        open_amount = document_open_on(document, day, later)
        if open_amount <= 0:
            continue
        is_note = getattr(document, side.notes_field + "_id", None) is not None
        if is_foreign(document.currency) and document.journal_entry_id:
            account = getattr(document, side.control_field) if side.control_field else None
            booked = booked_by(document, account) or Decimal("0")
            base = carried_on(document, day, account, booked, later)
        else:
            base = open_amount
        rows.append({
            "kind": LineKind.NOTE if is_note else LineKind.DOCUMENT, "reference": document.number,
            "their_reference": getattr(document, "reference", "") or "",
            "date": getattr(document, side.date_field),
            "currency_code": document.currency.code if is_foreign(document.currency) else "",
            "open_in_currency": -open_amount if is_note else open_amount,
            "amount": round_money(-base if is_note else base)})
    payments = Payment.objects.filter(party=party, counterpart_account__in=side.control_accounts(), posted=True,
                                      payment_date__lte=day).select_related(
        "currency", "voided_entry", "journal_entry").order_by("payment_date", "pk")
    for payment in payments:
        if not _stood_on(payment, day):
            continue
        applied = sum((row.amount for row in allocations_of(payment) if to_date(row.date) <= day), Decimal("0"))
        left = payment.amount - applied
        if left <= 0:
            continue
        if is_foreign(payment.currency):
            booked = booked_on(payment.journal_entry, payment.counterpart_account) or Decimal("0")
            base = booked - round_money(booked * applied / payment.amount)
        else:
            base = left
        # Their money settles what they owe (a credit on the receivable, a debit on the payable): it counts against.
        sign = -1 if payment.direction == side.settles else 1
        rows.append({"kind": LineKind.ON_ACCOUNT, "reference": payment.number, "their_reference": payment.reference,
                     "date": payment.payment_date,
                     "currency_code": payment.currency.code if is_foreign(payment.currency) else "",
                     "open_in_currency": sign * left, "amount": round_money(sign * base)})
    return rows


# -- the run and its letters -------------------------------------------------------------------------------------

class BalanceConfirmationRun(AuditModel):
    number = models.CharField(max_length=32, unique=True, editable=False)
    as_at = models.DateField(help_text="The day the balances are confirmed at: the close of business that day.")
    side = models.CharField(max_length=16, choices=ConfirmationSide.choices)
    note = models.TextField(blank=True, help_text="Printed on each letter above its balance; blank for the "
                                                  "standard wording.")

    FIXED = ("as_at", "side")

    class Meta:
        ordering = ["-as_at", "-id"]

    def __str__(self):
        return f"{self.number} as at {self.as_at:%d %b %Y}"

    def save(self, *args, **kwargs):
        if self.side not in ConfirmationSide.values:
            raise ValidationError({"side": ["Customers or vendors."]})
        if self.pk is None:
            self.as_at = day_that_has_come(self.as_at, "A balance is not confirmed as at")
            if not self.number:
                # Taken and saved in one transaction; rolled back, the number is given back on this object too.
                with gives_back_its_number(self), transaction.atomic():
                    self.number = DocumentSequence.next_for("accounting.balanceconfirmationrun", self.as_at,
                                                            name="Balance confirmations", prefix="BCR-")
                    return super().save(*args, **kwargs)
        else:
            stored = BalanceConfirmationRun.objects.filter(pk=self.pk).values(*self.FIXED).first()
            if stored and (stored["as_at"] != to_date(self.as_at) or stored["side"] != self.side):
                raise ValidationError("The day and side of a run are fixed once it is made: its letters state the "
                                      "balances of that day. Make a new run for another.")
        super().save(*args, **kwargs)

    @transaction.atomic
    def delete(self, *args, **kwargs):
        lock_rows(self, refresh=False, deleting=True)
        used = self.confirmations.filter(Q(emailed_at__isnull=False) | ~Q(status=ReplyStatus.AWAITING))
        if used.exists():
            raise ValidationError(f"{self} has letters emailed or answered ({', '.join(c.party.code for c in used)}); "
                                  "it stays as the record of what was confirmed.")
        return super().delete(*args, **kwargs)

    def add(self, party, **audit):
        return BalanceConfirmation.make(self, party, **audit)

    def candidates(self):
        """Parties with a balance on the run's side at the close of its day, not yet in it, by code."""
        side = _side(self.side)
        from .models import JournalLine

        rows = (JournalLine.objects.filter(account__in=side.control_accounts(), party__isnull=False,
                                           entry__posted=True, entry__date__lte=self.as_at)
                .order_by().values("party").annotate(debit=Sum("debit"), credit=Sum("credit")))
        owing = [row["party"] for row in rows if round_money((row["debit"] or 0) - (row["credit"] or 0))]
        return Party.objects.filter(pk__in=owing).exclude(
            pk__in=self.confirmations.values("party")).order_by("code")

    def add_every_party(self, **audit):
        """A letter to every party with a balance on the side at the day, not already in the run."""
        with transaction.atomic():
            lock_rows(self, refresh=False)
            return [BalanceConfirmation.make(self, party, **audit) for party in self.candidates()]


class BalanceConfirmation(AuditModel):
    """One party's letter: the balance as told (kept), how it went, and their reply."""

    run = models.ForeignKey(BalanceConfirmationRun, on_delete=models.CASCADE, related_name="confirmations")
    party = models.ForeignKey(Party, on_delete=models.PROTECT, related_name="balance_confirmations")
    number = models.CharField(max_length=40, unique=True, editable=False)
    balance = models.DecimalField(
        max_digits=18, decimal_places=2, editable=False,
        help_text="As the letter told it: the books at the close of the run's day, as they read when it was made.")
    emailed_at = models.DateTimeField(null=True, blank=True, editable=False)
    emailed_to = models.CharField(max_length=254, blank=True, editable=False)
    status = models.CharField(max_length=16, choices=ReplyStatus.choices, default=ReplyStatus.AWAITING,
                              editable=False)
    replied_on = models.DateField(null=True, blank=True, editable=False)
    their_balance = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True, editable=False,
                                        help_text="Signed as ours: what they say is owed, the same way round.")
    reply_note = models.TextField(blank=True, editable=False)

    # Their items (ReplyItem) explain a reply that differs: none is added, changed or taken off a letter awaiting a
    # reply or agreed (answer_to_its_document).
    CLOSED_STATES = (ReplyStatus.AWAITING, ReplyStatus.AGREED)

    class Meta:
        ordering = ["run", "number"]
        constraints = [models.UniqueConstraint(fields=["run", "party"], name="one_letter_a_party_a_run")]
        permissions = [("reply_balanceconfirmation", "Can record a party's reply to a balance confirmation")]

    def __str__(self):
        return f"{self.number} {self.party}"

    @classmethod
    def make(cls, run, party, **audit):
        """The letter, with its balance and lines worked out now, as at the run's day, and kept."""
        with transaction.atomic():
            lock_rows(run, refresh=False)
            if cls.objects.filter(run=run, party=party).exists():
                raise ValidationError({"party": [f"{party} has a letter in {run} already."]})
            balance = balance_as_at(run.side, party, run.as_at)
            items = open_items_as_at(run.side, party, run.as_at)
            gap = balance - sum((row["amount"] for row in items), Decimal("0"))
            if gap:
                items.append({"kind": LineKind.OTHER, "reference": "",
                              "their_reference": "", "date": None, "currency_code": "", "open_in_currency": None,
                              "amount": gap})
            # From a sequence, which never gives a number back: counted from the letters standing, a letter deleted
            # unsent (its reverse) made the next one take a number already used, and every letter after it in the run
            # was refused. A printed letter may have gone by post under the number of one deleted since.
            number = DocumentSequence.next_for("accounting.balanceconfirmation", run.as_at,
                                               name="Balance confirmation letters", prefix="BC-")
            made = cls.objects.create(run=run, party=party, number=number, balance=balance, **audit)
            BalanceConfirmationLine.objects.bulk_create([BalanceConfirmationLine(
                confirmation=made, kind=row["kind"], reference=row["reference"][:64],
                their_reference=(row["their_reference"] or "")[:64], date=row["date"],
                currency_code=row["currency_code"], open_in_currency=row["open_in_currency"],
                amount=row["amount"]) for row in items])
            return made

    def save(self, *args, **kwargs):
        if self.pk is not None:
            stored = BalanceConfirmation.objects.filter(pk=self.pk).values("run_id", "party_id").first()
            if stored and (stored["run_id"], stored["party_id"]) != (self.run_id, self.party_id):
                raise ValidationError("A letter stays the letter of its party and run: add the party to the run "
                                      "it belongs in instead.")
        super().save(*args, **kwargs)

    @serialised("emailed_at", "status")
    def delete(self, *args, **kwargs):
        if self.emailed_at is not None or self.status != ReplyStatus.AWAITING:
            raise ValidationError(f"{self} has been {'answered' if self.status != ReplyStatus.AWAITING else 'emailed'}"
                                  "; it stays as the record of what was confirmed.")
        return super().delete(*args, **kwargs)

    # What the figures are, read off what is kept.
    def difference(self):
        """Their balance less ours as told: positive where they say more is owed than the letter did."""
        if self.status == ReplyStatus.AWAITING or self.their_balance is None:
            return None
        return self.their_balance - self.balance

    def explained(self):
        return sum((item.amount for item in self.reply_items.all()), Decimal("0"))

    def unexplained(self):
        difference = self.difference()
        return None if difference is None else difference - self.explained()

    def books_now(self):
        """The books for the run's day as they read now, for clearing: never what the reply is compared with."""
        return balance_as_at(self.run.side, self.party, self.run.as_at)

    @serialised("status")
    def record_reply(self, *, agreed, replied_on=None, their_balance=None, note=""):
        """Their answer: agreed, or differs with their balance (their items are added after, one by one)."""
        if self.status != ReplyStatus.AWAITING:
            raise ValidationError(f"{self.party}'s reply is recorded ({self.get_status_display().lower()}). "
                                  "Withdraw it to record another.")
        day = to_date(replied_on) or timezone.localdate()
        day_that_has_come(day, f"{self.party}'s reply is not dated")
        if day < self.run.as_at:
            raise ValidationError({"replied_on": [
                f"A reply to a letter as at {self.run.as_at:%d %b %Y} is not dated {day:%d %b %Y}, before it."]})
        if their_balance is not None:
            their_balance = Decimal(str(their_balance))
            if their_balance != their_balance.quantize(Decimal("0.01")):
                raise ValidationError({"their_balance": ["An amount in rupees and paise."]})
        if agreed:
            if their_balance is not None and their_balance != self.balance:
                raise ValidationError({"their_balance": [
                    f"Agreed is our {self.balance:,.2f}; they say {their_balance:,.2f}. Record that it differs."]})
            self.status, self.their_balance = ReplyStatus.AGREED, self.balance
        else:
            if their_balance is None:
                raise ValidationError({"their_balance": ["Say the balance they say is owed."]})
            if their_balance == self.balance:
                raise ValidationError({"their_balance": [
                    f"{their_balance:,.2f} is the balance the letter told them: record that they agreed."]})
            self.status, self.their_balance = ReplyStatus.DIFFERS, their_balance
        self.replied_on, self.reply_note = day, note or ""
        super().save(update_fields=["status", "their_balance", "replied_on", "reply_note", "updated_at"])
        return self

    @serialised("status")
    def withdraw_reply(self):
        """The reply recorded by mistake, or against the wrong letter: the letter awaits a reply again."""
        if self.status == ReplyStatus.AWAITING:
            raise ValidationError(f"{self.party} has not replied; there is nothing to withdraw.")
        items = list(self.reply_items.order_by("pk"))
        lock_rows(*items)
        cleared = [item.reference for item in items if item.cleared_on is not None]
        if cleared:
            raise ValidationError(f"{', '.join(cleared)} of the reply {'is' if len(cleared) == 1 else 'are'} cleared. "
                                  "Un-clear them first: what was done about them stays until then.")
        for item in items:
            super(ReplyItem, item).delete()
        self.status, self.their_balance, self.replied_on, self.reply_note = ReplyStatus.AWAITING, None, None, ""
        super().save(update_fields=["status", "their_balance", "replied_on", "reply_note", "updated_at"])
        return self

    def render_pdf(self):
        from .confirmation_letter import render_confirmation_pdf

        return render_confirmation_pdf(self)

    def email_to_party(self, to=None, subject=None, body=None, user=None):
        """The letter to the party: written in its history and kept on it, with the address it went to."""
        from apps.core.mail import send_document

        with transaction.atomic():
            lock_rows(self, refresh=False)
            sent_to = send_document(self, self.party, "Balance confirmation", to=to, subject=subject, body=body,
                                    user=user)
            self.emailed_at, self.emailed_to = timezone.now(), sent_to[:254]
            super().save(update_fields=["emailed_at", "emailed_to", "updated_at"])
            return sent_to


class BalanceConfirmationLine(AuditModel):
    """What stood behind a letter's balance on the run's day, as the letter told it. Kept, never recomputed."""

    confirmation = models.ForeignKey(BalanceConfirmation, on_delete=models.CASCADE, related_name="lines")
    kind = models.CharField(max_length=16, choices=LineKind.choices)
    reference = models.CharField(max_length=64, blank=True)
    their_reference = models.CharField(max_length=64, blank=True)
    date = models.DateField(null=True, blank=True)
    currency_code = models.CharField(max_length=3, blank=True)
    open_in_currency = models.DecimalField(max_digits=18, decimal_places=2, null=True, blank=True)
    amount = models.DecimalField(max_digits=18, decimal_places=2)

    class Meta:
        ordering = ["confirmation", "id"]
        # Each line says something: an amount, or what is open in its currency where that rounds to no rupee.
        constraints = [models.CheckConstraint(
            check=Q(amount__lt=0) | Q(amount__gt=0) | (Q(open_in_currency__isnull=False) & (
                Q(open_in_currency__lt=0) | Q(open_in_currency__gt=0))), name="confirmation_line_says_something")]

    def save(self, *args, **kwargs):
        if self.pk is not None:
            raise ValidationError("A line of a letter is what it told the party; it is never changed.")
        super().save(*args, **kwargs)


class ReplyItem(AuditModel):
    """One item of the party's list where their figure differs: what it is, and whether it has been cleared."""

    confirmation = models.ForeignKey(BalanceConfirmation, on_delete=models.CASCADE, related_name="reply_items")
    reference = models.CharField(max_length=64, help_text="Their number for it: their invoice, their payment.")
    date = models.DateField(null=True, blank=True)
    amount = models.DecimalField(max_digits=18, decimal_places=2,
                                 help_text="What it makes their figure more than ours: less than nothing where it "
                                           "makes theirs less.")
    description = models.CharField(max_length=255, blank=True)
    cleared_on = models.DateField(null=True, blank=True, editable=False)
    cleared_note = models.CharField(max_length=255, blank=True, editable=False)
    cleared_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT,
                                   related_name="+", editable=False)

    class Meta:
        ordering = ["confirmation", "date", "id"]
        permissions = [("clear_replyitem", "Can clear an item of a party's reply as dealt with")]
        constraints = [models.CheckConstraint(check=~Q(amount=0), name="reply_item_not_nil")]

    REFUSED = {"confirmation": [
        "Their items explain a reply that differs: record that it differs, with their balance, first."]}

    def __str__(self):
        return f"{self.reference} {self.amount}"

    def locked_before_it(self):
        """The letter it explains, as save() holds it (apps.core.models.answer_to_its_document)."""
        return documents_it_answers_to(self, "confirmation")

    def save(self, *args, **kwargs):
        with transaction.atomic():
            # Held, and read again once held: a reply withdrawn as an item is keyed leaves no item on a letter
            # that awaits a reply (BalanceConfirmation.CLOSED_STATES).
            answer_to_its_document(self, "confirmation", self.REFUSED)
            if not self.amount:
                raise ValidationError({"amount": ["An item that makes no difference explains none."]})
            if self.pk is not None:
                stored = ReplyItem.objects.filter(pk=self.pk).values("confirmation_id", "cleared_on").first()
                if stored and stored["cleared_on"] is not None:
                    raise ValidationError(f"{self.reference} is cleared; un-clear it to change it.")
                if stored and stored["confirmation_id"] != self.confirmation_id:
                    raise ValidationError("An item stays on the letter it was keyed against.")
            super().save(*args, **kwargs)

    @serialised("cleared_on")
    def delete(self, *args, **kwargs):
        answer_to_its_document(self, "confirmation", self.REFUSED)
        if self.cleared_on is not None:
            raise ValidationError(f"{self.reference} is cleared; un-clear it to delete it.")
        return super().delete(*args, **kwargs)

    @serialised("cleared_on")
    def clear(self, *, on_date=None, note="", by=None):
        """Dealt with: a bill posted for it, a payment shown them. Not before their reply, nor a day to come."""
        if self.cleared_on is not None:
            raise ValidationError(f"{self.reference} was cleared on {self.cleared_on:%d %b %Y}.")
        confirmation = self.confirmation
        day = day_that_has_come(to_date(on_date) or timezone.localdate(), f"{self.reference} is not cleared on")
        if confirmation.replied_on and day < confirmation.replied_on:
            raise ValidationError({"on_date": [
                f"{self.reference} came with the reply of {confirmation.replied_on:%d %b %Y}; it is not cleared on "
                f"{day:%d %b %Y}, before it."]})
        if not (note or "").strip():
            raise ValidationError({"note": ["Say what was done about it: the bill posted, the payment shown them."]})
        self.cleared_on, self.cleared_note, self.cleared_by = day, note.strip()[:255], by
        super().save(update_fields=["cleared_on", "cleared_note", "cleared_by", "updated_at"])
        return self

    @serialised("cleared_on")
    def unclear(self):
        if self.cleared_on is None:
            raise ValidationError(f"{self.reference} is not cleared.")
        self.cleared_on, self.cleared_note, self.cleared_by = None, "", None
        super().save(update_fields=["cleared_on", "cleared_note", "cleared_by", "updated_at"])
        return self


def differences_to_clear(side=None):
    """
    [dict] every letter answered as differing that has something left to clear: each of its items not cleared,
    and what its items leave unexplained, if anything. Oldest run first.
    """
    letters = BalanceConfirmation.objects.filter(status=ReplyStatus.DIFFERS).select_related(
        "run", "party").prefetch_related("reply_items").order_by("run__as_at", "run_id", "number")
    if side:
        letters = letters.filter(run__side=side)
    rows = []
    for letter in letters:
        base = {"confirmation": letter.pk, "number": letter.number, "run": letter.run.number,
                "as_at": letter.run.as_at, "side": letter.run.side, "party": letter.party.code,
                "party_name": letter.party.name, "ours": letter.balance, "theirs": letter.their_balance,
                "difference": letter.difference()}
        for item in letter.reply_items.all():
            if item.cleared_on is None:
                rows.append({**base, "item": item.pk, "reference": item.reference, "date": item.date,
                             "amount": item.amount, "description": item.description})
        unexplained = letter.unexplained()
        if unexplained:
            rows.append({**base, "item": None, "reference": "", "date": None, "amount": unexplained,
                         "description": "Not explained by their list"})
    return rows
