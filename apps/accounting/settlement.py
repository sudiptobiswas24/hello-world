"""
Realised exchange differences on settlement.

A foreign-currency document is booked to the ledger at the rate on its
own date and settled at the rate on the payment's date. In the document's
own currency it is square — the customer owes 1,000 EUR and paid 1,000
EUR — but in base currency the two sides do not match, and the control
account is left holding the difference forever.

That difference is not an error to be hidden. It is a realised gain or
loss: the company genuinely received more or fewer pounds than it
expected when it booked the sale, because the rate moved while the money
was outstanding. It belongs in the P&L.

Lives in Accounting because Sales and Purchasing both need it and
neither may import the other — the same reason the tax mixins and
ChargeType ended up here.
"""

from collections import defaultdict
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.core.models import Company, correction_date, lock_rows, takes_back, to_date

from .models import JournalEntry, JournalLine, PaymentDirection, round_money



def in_base(amount, currency, on_date, rate=None):
    """
    A document's figure in the base currency, at the document's own rate: `rate`, the rate it
    posted at, once it has one (a bill's exchange_rate); else its currency's rate on the document's
    own date (an order's order_date). Approval limits, margin floors and budgets are kept in the
    base currency, and both trading sides weigh a document against them through this: weighed in
    the document's currency, 10 x 5,000 EUR at 90 (45,00,000 base) passed a 10,00,000 limit, and
    a euro sale at a 95.6% margin read -300% against its rupee cost (O293).
    """
    if rate is None:
        rate = rate_or_none(currency, on_date)
        if rate is None:
            raise ValidationError(no_rate(currency, on_date) + ": add one effective on or before that day to "
                                  "weigh this document in the base currency.")
    return round_money(amount * rate)


def rate_or_none(currency, on_date):
    """The currency's rate on `on_date` (1 for none or the base), or None where no rate stands that day."""
    if currency is None:
        return Decimal("1")
    try:
        return currency.rate_on(on_date)
    except ValidationError:
        return None


def no_rate(currency, on_date):
    """The gap, in words: the currency and the day with no rate."""
    return f"No exchange rate for {currency.code} on {to_date(on_date):%d-%m-%Y}"


def base_or_none(amount, currency, on_date, rate=None):
    """
    in_base() for a reader: None where the document's currency has no rate on its date, so one
    document without a rate does not make a budget or another order unreadable. The reader says the
    gap where it shows the figure (review of O293). Confirming such a document is refused by in_base().
    """
    rate = rate if rate is not None else rate_or_none(currency, on_date)
    return None if rate is None else round_money(amount * rate)


def in_the_base(document):
    """What a figure from in_base() is said in: nothing for a document in the base currency."""
    currency = getattr(document, "currency", None)
    return "" if currency is None or currency.is_base else f" in the base currency (the order is in {currency.code})"

def settlement_difference(amount, document_rate, payment_rate, *, document_base=None, payment_base=None):
    """
    The base-currency difference left on the control account.

    Positive means the document was booked at a higher rate than it
    settled at; which way that reads as a gain or a loss depends on
    whether the control account is a receivable or a payable.

    It is the base each side booked for `amount`, each rounded as it was
    booked, subtracted (O49). The rate difference times the amount,
    rounded, is a third figure neither side holds: 100.09 EUR booked at
    1.12345 (112.45) and paid at 1.09876 (109.97) cleared 2.47 of the
    2.48 between them and left a paisa on the receivable for good. Each
    side's base is its slice of what it booked when that is known
    (`document_base`, `payment_base`: slice_of), so the part that settles
    the last of either takes what is left of it (review F1).

    Equal rates are no exception (O447): three lines of USD 10.01 at 83.25
    book 833.33 each, 2,499.99, and USD 30.03 received at 83.25 credits
    2,500.00. Comparing the rates and returning 0 left the paisa on the
    receivable with the invoice settled. Nor are both in the base currency
    (O450): what a document booked beside its own entry (an invoice's TCS)
    is in its slice (booked_by), so there each side's base is the same
    figure and the difference is 0 by subtraction, not by an exception.
    """
    document_rate = document_rate or Decimal("1")
    payment_rate = payment_rate or Decimal("1")
    amount = Decimal(amount)
    document_base = round_money(amount * document_rate) if document_base is None else document_base
    payment_base = round_money(amount * payment_rate) if payment_base is None else payment_base
    return document_base - payment_base


def booked_on(entry, control_account):
    """The base an entry put on its control account, whichever side: what the document or payment booked."""
    if entry is None:
        return None
    lines = [line for line in entry.lines.all() if line.account_id == control_account.pk]
    if not lines:
        return None
    return abs(sum((line.debit - line.credit for line in lines), Decimal("0")))


def booked_on_together(entries, control_account):
    """
    What `entries` together put on the control account, as one figure: a drawdown is its own entry and
    the exchange entry beside it, and only the two together say what it cleared (review F1).
    """
    lines = [line for entry in entries if entry is not None for line in entry.lines.all()
             if line.account_id == control_account.pk]
    if not lines:
        return None
    return abs(sum((line.debit - line.credit for line in lines), Decimal("0")))


def entries_booked(document):
    """
    The entries `document` booked on its control account: its own and any it posted beside it (an
    invoice's TCS is its own entry at the base rate, sales.tcs), as the document names them
    (`booked_entries`). One list both readers of "what this document booked" ask (O260).
    """
    named = getattr(document, "booked_entries", None)
    return list(named()) if named is not None else [document.journal_entry]


def booked_by(document, control_account):
    """
    What `document` booked on its control account, with every entry it posted beside its own (O260): the
    one reader an allocation's slice (document_slice) and a drawdown (post_drawdown's document_slice) both
    ask. Read off the invoice's own entry alone, an invoice's TCS was left out of what it booked while its
    total() counted it, and a foreign one would have read the TCS as exchange.
    """
    return booked_on_together(entries_booked(document), control_account)


def base_of_the_part(document, control_account, booked, amount, others):
    """
    The base the last `amount` of what has settled `document` clears: what the document booked for all of
    it settled so far, less what the rest cleared. `others`, the allocations standing besides this part, as
    each recorded it (O209); its notes wholly absorbed and its drawdowns at what they booked; a note partly
    absorbed, on the note's side, at what its document had left for it (absorbed_base); the rest of it
    (write-offs, tax deducted) at its slice.
    """
    total = document.total()
    if not total:
        return Decimal("0")
    after = total - document.amount_due()
    return round_money(booked * min(after, total) / total) - base_cleared(
        document, control_account, booked, others, leaving=amount)


def base_cleared(document, control_account, booked, others, leaving=Decimal("0")):
    """
    The base what has settled `document` cleared off its control account, but for its last `leaving`, which
    base_of_the_part prices: `others` as each recorded it, what booked its own base at that, the rest at its
    slice. With nothing left out it is all of it, and `booked` less it is the base still held (held_base).
    """
    total = document.total()
    if not total:
        return Decimal("0")
    after = total - document.amount_due()
    if any(row.document_base is None for row in others):
        # Made before the base was kept: the slice, as it was then.
        return slice_of(booked, total, Decimal("0"), after - leaving)
    applied = sum((row.amount for row in others), Decimal("0"))
    # What else settled it and booked its own base on the control account (a credit note, a drawdown,
    # as the document lists them: settled_by_entries) counts at what it booked; the rest at its slice.
    known = [(part, booked_on_together(entries, control_account))
             for part, entries in getattr(document, "settled_by_entries", lambda: [])()]
    if any(base is None for _, base in known):
        known = []
    known += absorbed_part(document, control_account)
    known_amount = sum((part for part, _ in known), Decimal("0"))
    return (sum((row.document_base for row in others), Decimal("0"))
            + sum((base for _, base in known), Decimal("0"))
            + slice_of(booked, total, applied + known_amount, after - leaving - applied - known_amount))


def held_base(document, control_account):
    """
    The base the control account still holds for `document` (O423): what it booked, every line rounded on its
    own, less what its settlements cleared. Not its due at its rate, rounded once: three lines of USD 10.01 at
    83.25 book 2,499.99, and 30.03 x 83.25 reads 2,500.00. None where it booked nothing to read.
    """
    booked = booked_by(document, control_account) if document.journal_entry_id else None
    if booked is None:
        return None
    return booked - base_cleared(document, control_account, booked, standing_allocations(document))


def absorbed_base(document, control_account, amount):
    """
    The base the last `amount` settling `document` clears when that part is a note absorbed into it (O261):
    what the document booked, less what its allocations recorded, its notes and drawdowns booked, and the
    rest of what settled it took as its slice. A note partly absorbed always takes the last of its document
    (amount_absorbed: capacity is what the rest left), so this is what the document has left for it, and
    the note's refund clears the rest of what the note booked. Counted on the note at its own slice, a
    receipt of 48.73 of 66.33 EUR applied first left 19.77 on the invoice where the note's slice read 19.78,
    and the receivable kept -0.01 with every document settled.
    """
    booked = booked_by(document, control_account) if document.journal_entry_id else None
    if booked is None:
        return round_money(Decimal(amount) * (document.exchange_rate or Decimal("1")))
    return base_of_the_part(document, control_account, booked, amount, standing_allocations(document))


def absorbed_part(note, control_account):
    """
    [(amount, base)] for a note partly absorbed into its document, on the note's own side: the part
    absorbed, at what its document had left for it (absorbed_base). A note wholly absorbed has nothing
    else to settle; a document that is not a note, nothing. Both sides name it (`absorbed_into`).
    """
    named = getattr(note, "absorbed_into", None)
    taken = named() if named is not None else None
    if not taken:
        return []
    document, amount = taken
    if not amount or amount == note.total():
        return []
    return [(amount, absorbed_base(document, control_account, amount))]


def entries_that_settled(notes, drawdowns):
    """
    [(amount, [entries])]: what settled a document other than a payment and booked its own base on the
    control account, for an allocation to count at what it booked (O209). A note taken wholly against the
    document (a credit note on an invoice, a debit note on a bill); a drawdown of money held, with the
    exchange entry it posted beside it (review F1: counted without it, a euro advance drawn on posting
    read 44.98 cleared where it netted 43.99, and the receipt after it left 0.99 on the receivable).
    One rule for both sides: Invoice and Bill each name their notes and drawdowns.
    """
    rows = [(note.total(), entries_booked(note)) for note in notes
            if note.posted and note.journal_entry_id and note.amount_absorbed() == note.total()]
    rows += [(drawn.amount, [drawn.journal_entry, drawn.fx_entry]) for drawn in drawdowns if drawn.journal_entry_id]
    return rows


def slice_of(booked, total, before, amount):
    """
    The base of `amount` of a document (or a payment) worth `total` and
    booked at `booked`, `before` of it settled already: the base booked to
    what is settled after it, less the base booked to what was settled
    before, each rounded on its own. The slices telescope, so the part that
    settles the last of it takes exactly what is left of what it booked
    (O49, review F1): 100.09 EUR booked at 112.45 and settled 50 + 50.09
    cleared 56.17 + 56.27 and left a paisa that nothing explained.
    """
    total, before, amount = Decimal(total), Decimal(before), Decimal(amount)
    if not total:
        return Decimal("0")
    after = min(before + amount, total)
    before = max(min(before, total), Decimal("0"))
    return round_money(booked * after / total) - round_money(booked * before / total)


def _post_exchange_difference(
    *, party, control_account, difference, date, reference, memo, is_receivable,
    doing="Settling this at a different rate than it was booked at",
):
    """`difference`: base booked on the document less base cleared off it."""
    if not difference:
        return None

    company = Company.get()
    is_gain = (difference < 0) if is_receivable else (difference > 0)
    account = company.fx_gain_account if is_gain else company.fx_loss_account
    if account is None:
        side = "gain" if is_gain else "loss"
        raise ValidationError(
            f"{doing} leaves {abs(difference)} on {control_account.code}, which is a "
            f"realised exchange {side}, and the company has no FX {side} account configured."
        )

    size = abs(difference)
    # Clear the residue off the control account, whichever side it sits on.
    control_debit = size if (difference < 0) == is_receivable else Decimal("0")
    control_credit = size - control_debit

    entry = JournalEntry.objects.create(date=date, reference=reference, memo=memo)
    JournalLine.objects.create(
        entry=entry, account=control_account, party=party,
        debit=control_debit, credit=control_credit, description=memo,
    )
    JournalLine.objects.create(
        entry=entry, account=account, party=party,
        debit=control_credit, credit=control_debit, description=memo,
    )
    entry.post()
    return entry


# What other modules keep of an allocation as it was, told when it no longer says that: deleted, re-sized or
# re-pointed (RealisedOnItsOwnDay.follow_the_change). Accounting imports neither trading module nor gst, so
# they register here, as a payment's void follow-ups do (accounting.models.register_void_follow_up).
ALLOCATION_FOLLOW_UPS = []


def register_allocation_follow_up(follow_up):
    if follow_up not in ALLOCATION_FOLLOW_UPS:
        ALLOCATION_FOLLOW_UPS.append(follow_up)


class RealisedOnItsOwnDay:
    """
    What a payment applied to a document realises, on the day it is applied.
    InvoicePayment and BillPayment share it, each saying through
    `settles()` what it settles: (document, its date, party, control
    account, is_receivable), and each keeping `date`, `fx_entry` and
    `fx_released_entry`.

    The exchange difference was dated on the payment's own day. A foreign
    receipt of 15 February, applied in March once February had closed,
    could then never be applied at all: its entry fell in the closed month.
    The difference is realised when the payment is applied, so it is dated
    on the allocation's day: the day given, or today. Never before the
    payment or the document (the money cannot settle what it predates),
    and never a day to come (correction_date), and the period it falls in
    must be open, as for any entry.

    The edit and the delete are dated the same way: re-pointing or
    re-sizing an allocation re-states its difference on the day of the
    edit, the old one reversed and the new one posted that day; deleting
    it reverses the difference on the day it is deleted. Re-stated on the
    first day instead, an edit to a closed month's allocation could not be
    made either.
    """

    # The field naming what this allocation settles: "invoice" or "bill".
    document_field = None
    # The document's method that takes a discount for paying early on a payment (O599).
    discount_taker = None

    def settles(self):
        raise NotImplementedError

    def locked_before_it(self):
        """
        The payment and the document, as save() takes them and as voiding the
        payment does, which then releases this allocation's exchange
        difference (apps.core.models.lock_for_change).
        """
        named = getattr(self, f"{self.document_field}_id")
        documents = [getattr(self, self.document_field)] if named else []
        # Moved to another document, the one it leaves gives back the discount its payment earned there
        # (restate_discount, O599): held with the one it joins, the two in key order, as lock_in_turn takes
        # them in the order given (an edit over the API, apps.core.models.lock_for_change).
        left = (type(self).objects.filter(pk=self.pk).values_list(f"{self.document_field}_id", flat=True).first()
                if self.pk is not None else None)
        if left is not None and left != named:
            documents.append(self._meta.get_field(self.document_field).related_model.objects.get(pk=left))
        return [self.payment if self.payment_id else None,
                *(sorted(documents, key=lambda document: document.pk) or [None])]

    @transaction.atomic
    def save(self, *args, **kwargs):
        """
        One save for both sides (the redundant-code audit of 16 November, M3): InvoicePayment and BillPayment each
        carried this body, line for line, so a fix to one would have left the other.
        """
        # What is left on the payment and due on the document are read in
        # clean(); two allocations at once must not both spend them.
        lock_rows(*self.locked_before_it())
        self.full_clean()
        # Re-posting rather than adjusting: an allocation can be re-pointed
        # or re-sized after the fact, and the exchange difference it caused
        # has to move with it or the control account keeps the old one. Both
        # on the allocation's own day.
        previous = self.fx_entry if self.fx_entry_id else None
        stored = type(self).objects.select_related("payment").filter(pk=self.pk).first() if self.pk else None
        self.date = self.day_applied()
        self.fx_entry = None
        super().save(*args, **kwargs)
        self.realise_exchange_difference(previous)
        self.restate_discount(stored, self.date)
        self.follow_the_change(stored, self.date)

    def follow_the_change(self, stored, on_date):
        """
        Tell what was kept of this allocation as `stored` that it no longer says that: deleted (no pk),
        re-pointed to another payment or document, or re-sized (ALLOCATION_FOLLOW_UPS), on the day of the
        change. Made afresh, or re-dated only, it says what it said. A reverse-charge payment voucher is
        one: it said what this payment paid of this bill, and stood when the allocation was deleted (O678).
        """
        if stored is None:
            return
        if self.pk is not None and (stored.payment_id, stored.settles()[0].pk, stored.amount) == (
                self.payment_id, self.settles()[0].pk, self.amount):
            return
        for follow_up in ALLOCATION_FOLLOW_UPS:
            follow_up(stored, on_date)

    def restate_discount(self, stored, on_date):
        """
        What this allocation's payment earned of its document's discount for paying early rests on
        what it applied there (O599). Re-sized, re-pointed or deleted (`stored` is the allocation as it
        was), that discount is taken back, as the exchange difference is re-stated: on the day of the
        change, or the discount's own day when that is later. Still applied to the same document, the
        payment earns again on what it applies now, that day. Moved to another document, it earns
        there only when someone takes it. Left standing, 490 cut to 245 kept a discount of 10.00 that
        245 earns 5.00 of, and a deleted allocation left the document owing what its discount covered.
        """
        if stored is None:
            return
        document = stored.settles()[0]
        same = stored.payment_id == self.payment_id and stored.settles()[0].pk == self.settles()[0].pk
        if same and stored.amount == self.amount and self.pk is not None:
            return
        held = list(document.discounts.filter(payment_id=stored.payment_id, withdrawal_entry__isnull=True))
        if not held:
            return
        day = max([to_date(on_date), *(row.date for row in held)])
        document.withdraw_unearned_discount(on_date=day, payment=stored.payment, its_own_only=True,
                                           why=f"what {stored.payment.number} applied there changed")
        if same and self.pk is not None and self.payment.posted and not self.payment.is_voided():
            if discount_earned_by(document, self.payment) > 0:
                getattr(document, self.discount_taker)(on_date=day, payment=self.payment)

    def outstanding_for_it(self):
        """
        What the document this allocation now names leaves room for: its
        amount due, plus what this allocation as stored already takes off
        that same document. Re-pointed to another one, it took nothing off
        it yet (O54): 1,000 moved from X (1,000) to Y (500) was measured
        against X's 1,000 added back to Y's 500, and Y read -500 due.
        """
        document, *_ = self.settles()
        stored = type(self).objects.filter(pk=self.pk).first() if self.pk else None
        here = stored.amount if stored is not None and stored.settles()[0].pk == document.pk else Decimal("0")
        return document.amount_due() + here

    def day_applied(self):
        """
        The day this allocation is made or re-stated: its `date` when one is
        given (on an edit, when it is changed); made afresh with none, today;
        edited with none, the day it was made.
        """
        from apps.core.models import correction_date, to_date

        document, document_date, *_ = self.settles()
        stored = (type(self).objects.filter(pk=self.pk).values_list("date", flat=True).first()
                  if self.pk else None)
        if stored is not None and self.date == stored:
            # An edit that gives no new day keeps the day it was made (O163);
            # its re-statement is posted there, so a closed month asks for one.
            return stored
        given = self.date if self.date != stored else None
        verb = "received" if self.payment.direction == PaymentDirection.RECEIPT else "paid"
        earliest, since = max(
            (to_date(self.payment.payment_date), f"it was {verb}"),
            (to_date(document_date), f"{document.number or document} is dated"),
            *([(stored, "it was last applied")] if stored else []),
        )
        return correction_date(given, earliest, f"{self.payment.number} is not applied to "
                                                f"{document.number or document} on", since)

    def realise_exchange_difference(self, previous):
        """
        Reverse what this allocation realised before (`previous`, its old
        entry) and realise what it realises now, both on its own day.
        """
        document, _, party, control_account, is_receivable = self.settles()
        # Applied on or before a day a standing restatement restated it, the document and the money on
        # account would no longer be what was restated (g24); re-dated from such a day, nor would they.
        self.refuse_behind_a_restatement(document, self.date)
        if previous is not None:
            self.refuse_behind_a_restatement(document, previous.date)
            previous.create_reversal(entry_date=self.date, memo=f"Re-stating exchange difference on {self}")
        payment_base = self.payment_slice(control_account)
        difference = settlement_difference(
            self.amount, document.exchange_rate, self.payment.exchange_rate,
            document_base=self.document_slice(document, control_account),
            payment_base=payment_base)
        entry = _post_exchange_difference(
            party=party, control_account=control_account, difference=difference,
            date=self.date, reference=document.number,
            memo=f"Exchange difference settling {document.number}", is_receivable=is_receivable,
        )
        # What this allocation cleared off each side, kept as the fact the
        # next allocation of either reads (O209): the document's side is what
        # the payment put on the control account plus the difference posted.
        self.document_base = payment_base + difference
        self.payment_base = payment_base
        fields = ["document_base", "payment_base", "updated_at"]
        if entry is not None:
            self.fx_entry = entry
            fields.append("fx_entry")
        super(RealisedOnItsOwnDay, self).save(update_fields=fields)

    def document_slice(self, document, control_account):
        """
        The base this allocation clears off its document: what the document
        booked for all of it settled so far, less what the others still
        standing cleared, as each recorded it (O209). Asked once this
        allocation is saved, so amount_due() already counts it.

        Measured as a slice against the amount settled before it
        (slice_of), a middle allocation deleted or re-pointed took its own
        slice back and left the later ones' slices cut against a total that
        no longer held: 100.09 EUR booked at 112.45, applied 30 + 30 + 40.09,
        the middle 30 deleted and applied again, cleared 33.70 + 45.04 +
        33.70 = 112.44 and left a paisa on the receivable. What settled it
        other than an allocation counts as base_of_the_part says.
        """
        booked = booked_by(document, control_account) if document.journal_entry_id else None
        if booked is None:
            return round_money(self.amount * (document.exchange_rate or Decimal("1")))
        others = [row for row in standing_allocations(document) if row.pk != self.pk]
        return base_of_the_part(document, control_account, booked, self.amount, others)

    def payment_slice(self, control_account):
        """
        The base this allocation takes of its payment: what the payment
        booked for all of it applied so far, less what its other allocations
        took, as each recorded it (O209, as document_slice).
        """
        payment = self.payment
        booked = booked_on(payment.journal_entry, control_account) if payment.journal_entry_id else None
        if booked is None:
            return round_money(self.amount * (payment.exchange_rate or Decimal("1")))
        after = allocated_on(payment)
        others = allocations_of(payment, excluding=self)
        if not payment.amount or any(row.payment_base is None for row in others):
            return slice_of(booked, payment.amount, after - self.amount, self.amount)
        taken = sum((row.payment_base for row in others), Decimal("0"))
        return round_money(booked * min(after, payment.amount) / payment.amount) - taken

    def refuse_behind_a_restatement(self, document, day):
        from .restatement import refuse_behind_a_restatement as refuse

        refuse([self.payment, document], day,
                               f"{self.payment.number} is not applied to {document.number} on {to_date(day):%d-%m-%Y}")

    @transaction.atomic
    def delete(self, *args, **kwargs):
        from django.utils import timezone

        if self.pk is not None:
            stored = type(self).objects.filter(pk=self.pk).values_list("date", flat=True).first()
            if stored is not None:
                self.refuse_behind_a_restatement(self.settles()[0], stored)
        if self.fx_entry_id and not self.fx_released_entry_id:
            self.fx_entry.create_reversal(
                entry_date=max(timezone.localdate(), self.fx_entry.date),
                memo=f"Releasing exchange difference on {self}")
        stored = type(self).objects.select_related("payment").filter(pk=self.pk).first() if self.pk else None
        done = super().delete(*args, **kwargs)
        self.pk = None
        self.restate_discount(stored, timezone.localdate())
        self.follow_the_change(stored, timezone.localdate())
        return done

    def release_exchange_difference(self, on_date):
        """
        Its payment returned, the difference it realised never was: reversed
        once, on the day the bank returned it (Payment.void asks that day of
        the rule), or on the day it was realised when that came later.
        Left standing, the control account kept it after the void, at a rate
        the money never came at, and the gain or loss stayed in the profit
        and loss.
        """
        if self.fx_entry_id and not self.fx_released_entry_id:
            document, *_ = self.settles()
            self.fx_released_entry = self.fx_entry.create_reversal(
                entry_date=max(on_date, self.fx_entry.date),
                memo=f"Exchange difference on {document.number} released: {self.payment.number} returned")
            super(RealisedOnItsOwnDay, self).save(update_fields=["fx_released_entry", "updated_at"])


def last_of_held(amount, held_left):
    """
    The base the last of money held leaves at, or None when `amount` is not
    the last of it. `held_left` is (amount left, base left: held_base_left).

    Every taker asks it: a drawdown (post_drawdown) and the note that gives
    back what is left (a deposit credited back, a prepayment debited back),
    which books its line at it (InvoiceLine / BillLine.held_base). A
    drawdown alone asked, and 100 EUR held at 1.12345 (112.35), drawn 50
    and the other 50 credited back, booked 56.17 twice and left 0.01 held
    with nothing left to take (O51, review F2).
    """
    if held_left is not None and Decimal(amount) == held_left[0]:
        return held_left[1]
    return None


def give_back_what_is_held(note, held, lines, *, line_field, value, left, base_left):
    """
    Asked of every note that gives back money held up front, a deposit credited back or a
    prepayment debited back, as it posts, whoever made it (O644): one line, naming the held
    document's own; no more than is left of it; and the last of it at the base it is held at
    (last_of_held), recorded on that line. `value` is what the note gives back, `left` and
    `base_left` what is held without it, read under the held document's lock.

    _credit_deposit and _debit_prepayment asked the first two and worked the third, and the note
    asked nothing as it posted: one typed in naming the advance gave back a deposit of 300 drawn
    down in full, or 500 of it, or the same 300 twice, and 50.01 EUR given back at the rate left a
    paisa held that nothing explained.
    """
    own = held.lines.get()  # One: a deposit's or prepayment's shape.
    if len(lines) != 1 or getattr(lines[0], f"{line_field}_id") != own.pk:
        raise ValidationError(
            f"This note gives back {held.number}, money held up front: by amount, on one line naming its "
            "own, as giving it back from the advance makes it.")
    if value <= 0:
        raise ValidationError(f"This note gives back nothing of {held.number}.")
    if value > left:
        raise ValidationError(f"Only {left} of {held.number} is left to give back; this note gives back {value}.")
    line = lines[0]
    line.held_base = last_of_held(value, (left, base_left))
    super(type(line), line).save(update_fields=["held_base", "updated_at"])


def held_base_left(held_account, entries, *, is_receivable):
    """
    The base still held on `held_account` by `entries`: what a deposit or
    a prepayment put there less what its drawdowns and its notes took off,
    as each was booked. A deposit sits as a credit, a prepayment as a
    debit; either way the figure is positive while something is held.
    """
    from django.db.models import Sum

    rows = JournalLine.objects.filter(
        entry__in=[entry for entry in entries if entry is not None], entry__posted=True,
        account=held_account,
    ).aggregate(debit=Sum("debit"), credit=Sum("credit"))
    debit, credit = rows["debit"] or Decimal("0"), rows["credit"] or Decimal("0")
    return credit - debit if is_receivable else debit - credit


@transaction.atomic
def post_drawdown(
    *, party, held_account, control_account, amount, held_rate, document_rate,
    date, reference, memo, is_receivable, taxes=(), held_left=None, document_slice=None,
):
    """
    Draw money held up front — a customer's deposit, a prepayment to a
    vendor — down against the document it pays for. Returns the entry
    and the exchange entry, or None for the second when there is none.

    Shared by Sales and Purchasing: the two were written apart, the same
    holes were found in both, and they were fixed twice.

    The held account is cleared at the rate the money came in at, which
    is what it holds it at; at the document's rate a deposit taken at 80
    and drawn at 83 stayed on the deposit account for good. What that
    leaves on the control account is the document settled at a moved
    rate: a realised exchange difference.

    The difference is the base the document booked for this amount less
    the base cleared, each rounded on its own. Rounding the difference
    of the rates instead can leave a paisa on the control account that
    no document explains.

    `taxes`, [(account, amount)], is tax the money held carried (an
    advance for a service bears it when received): that much is taken
    off the tax accounts rather than the held one, since the document it
    is drawn against charges tax on the whole.

    `held_left`, (amount, base), is what is still held, in the document's
    currency and in base as booked (`held_base_left`). The drawdown that
    takes the last of the amount takes the last of the base: each rounded
    on its own, 100 EUR held at 1.12345 (112.35) and drawn 50 + 50 cleared
    56.17 twice and left a paisa held with nothing left to draw (O51).
    """
    held_base = round_money(Decimal(amount) * (held_rate or Decimal("1")))
    tax_base = [(account, round_money(Decimal(tax) * (held_rate or Decimal("1"))))
                for account, tax in taxes]
    taxed = sum((tax for _, tax in tax_base), Decimal("0"))
    last = last_of_held(amount, held_left)
    if last is not None:
        held_base = last + taxed
    # `document_slice`, (booked, total, settled before): the document's side is
    # its slice of what it booked (slice_of), as a payment applied to it takes.
    booked_base = (slice_of(document_slice[0], document_slice[1], document_slice[2], amount)
                   if document_slice and document_slice[0] is not None
                   else round_money(Decimal(amount) * (document_rate or Decimal("1"))))

    entry = JournalEntry.objects.create(date=date, reference=reference, memo=memo)
    # A receivable: Dr the deposit held / Cr what the customer owes.
    # A payable: Dr what is owed the vendor / Cr the prepayment held.
    debit, credit = (
        (held_account, control_account) if is_receivable else (control_account, held_account)
    )
    if tax_base and not is_receivable:
        raise ValueError("Tax on money held is drawn down only from a customer's advance.")
    JournalLine.objects.create(
        entry=entry, account=debit, party=party,
        debit=held_base - taxed, description=memo,
    )
    for account, tax in tax_base:
        JournalLine.objects.create(entry=entry, account=account, party=party, debit=tax,
                                   description=f"Tax on the advance: {memo}"[:255])
    JournalLine.objects.create(
        entry=entry, account=credit, party=party, credit=held_base, description=memo,
    )
    entry.post()

    fx_entry = _post_exchange_difference(
        party=party, control_account=control_account, difference=booked_base - held_base,
        date=date, reference=reference,
        memo=f"Exchange difference on {memo[0].lower()}{memo[1:]}",
        is_receivable=is_receivable,
        doing=f"{memo}, at the rate it was taken at rather than the document's,",
    )
    return entry, fx_entry


def installment_schedule(*, terms, document_date, total, settled):
    """
    [{due_date, amount, settled, outstanding}] for a document, with money
    received applied to the earliest installment first.

    Oldest-first because that is what both sides of a trade assume when
    nobody says otherwise: a customer paying half of a 50/50 order has
    paid the deposit, not the balance. Anything else would need the payer
    to nominate which installment they meant, which they almost never do.

    Shared by Sales and Purchasing — a bill falls due in installments the
    same way an invoice does, and two implementations would drift.
    """
    from apps.core.models import to_date

    total = Decimal(total)
    if terms is None or not document_date:
        return [{
            "due_date": to_date(document_date),
            "amount": total,
            "settled": min(settled, total),
            "outstanding": max(total - settled, Decimal("0")),
        }]

    remaining = Decimal(settled)
    rows = []
    for due_date, amount in terms.schedule(to_date(document_date), total):
        applied = min(remaining, amount)
        remaining -= applied
        rows.append({
            "due_date": due_date,
            "amount": amount,
            "settled": applied,
            "outstanding": amount - applied,
        })
    return rows


def amount_overdue(schedule, as_of):
    """How much of a schedule is past its due date and still unsettled."""
    return sum(
        (row["outstanding"] for row in schedule if row["due_date"] < as_of),
        Decimal("0"),
    )


def oldest_overdue(schedule, as_of):
    """The earliest unsettled installment that is past due, or None."""
    for row in schedule:
        if row["outstanding"] > 0 and row["due_date"] < as_of:
            return row
    return None



class LateByItsInstallments:
    """
    What is late on an invoice or a bill, read from its installments: how much, whether any, and since when. Each
    side carried these three, line for line (the redundant-code audit of 16 November, M4). The document gives
    `installments()`, `posted` and `amount_due()`.
    """

    def amount_overdue(self, as_of=None):
        """
        How much is actually late — not the whole balance.

        On a 50/50 term the deposit can be weeks overdue while the balance
        is not due for another month. Chasing the full amount would be
        wrong, and chasing nothing would be worse.
        """
        if not self.posted or self.amount_due() <= 0:
            return Decimal("0")
        return amount_overdue(self.installments(), to_date(as_of) or timezone.localdate())

    def is_overdue(self, as_of=None):
        if not self.posted or self.amount_due() <= 0:
            return False
        return self.amount_overdue(as_of) > 0

    def days_overdue(self, as_of=None):
        """Days since the *earliest* installment that is still unpaid."""
        as_of = to_date(as_of) or timezone.localdate()
        if not self.is_overdue(as_of):
            return 0
        oldest = oldest_overdue(self.installments(), as_of)
        return (as_of - oldest["due_date"]).days if oldest else 0

def owed_beyond(candidates, *, notes, drawdowns, reductions=()):
    """
    Of `candidates`, the posted documents whose amount_due() is above
    nothing, decided in the database. Sales and purchasing both ask it.

    amount_due() is the posted total less what was settled otherwise
    (standing payments, drawdowns of a deposit or prepayment, and the
    document's own `reductions`: a discount, a write-off) less what its
    notes corrected, the correction taken only down to nothing. So it is
    above nothing exactly when the total is more than all of them
    together.

    `candidates` comes annotated with `standing_paid` (each side's
    not_paid_in_full); `notes` is (queryset, field pointing at the
    document), and `drawdowns` a list of them: a deposit or prepayment
    drawn down, tax withheld. Documents with no posted total recorded are
    left out: their side asks amount_due() of each itself.
    """
    from django.db import models
    from django.db.models import DecimalField, OuterRef, Subquery, Value
    from django.db.models.functions import Coalesce

    money = DecimalField(max_digits=18, decimal_places=2)
    zero = Value(Decimal("0"))

    def total_of(rows, pointer, field):
        summed = rows.filter(**{pointer: OuterRef("pk")}).values(pointer).annotate(
            total=models.Sum(field)).values("total")
        return Coalesce(Subquery(summed), zero, output_field=money)

    # A note's fields named after its pointer are what it spent undoing a
    # settlement that moved no money: that much of it corrected nothing owed.
    note_rows, note_pointer, *undoing = notes
    note_value = models.F("posted_total")
    for name in undoing:
        note_value = note_value - models.F(name)
    settled = (models.F("standing_paid") + models.F("corrected_total")
               + models.F("drawn_total"))
    for name in reductions:  # "-name" puts one back: a discount withdrawn
        amount = Coalesce(models.F(name.lstrip("-")), zero, output_field=money)
        settled = settled - amount if name.startswith("-") else settled + amount
    drawn = Value(Decimal("0"), output_field=money)
    for rows, pointer in drawdowns:
        drawn = drawn + total_of(rows, pointer, "amount")
    return candidates.annotate(
        corrected_total=total_of(note_rows, note_pointer,
                                 models.ExpressionWrapper(note_value, output_field=money)),
        drawn_total=models.ExpressionWrapper(drawn, output_field=money),
    ).filter(posted_total__isnull=False, posted_total__gt=settled)


def standing_allocations(document):
    """
    The payments applied to `document` (an invoice, a bill, either's note)
    that still stand. A voided payment is money that never arrived, or
    never left: a bounced cheque, a recalled transfer. Its allocation stays
    on record as history, but nothing counts it.

    The one rule both sides ask (O53): a debit note's refund counted every
    allocation, so a vendor's bounced 300 refund read the note settled
    while the payable held 300; the sales mirror had always skipped voided
    payments. Commission on collection counted the bounced cheque too
    (O74). Read through `document.payment_allocations`, so a caller's
    prefetch is used.
    """
    return [allocation for allocation in document.payment_allocations.all()
            if not allocation.payment.is_voided()]


def standing_paid(document):
    """What of the payments applied to `document` still stands."""
    return sum((allocation.amount for allocation in standing_allocations(document)), Decimal("0"))


# What records a payment being applied to a document: sales registers
# InvoicePayment, purchasing BillPayment (each in its apps.py), so neither
# is imported here. A party can be a customer and a vendor at once, and
# its receipt could be applied in full to an invoice and again in full to
# a debit note while each side counted only its own applications.
ALLOCATION_MODELS = []


def register_allocation_model(model):
    if model not in ALLOCATION_MODELS:
        ALLOCATION_MODELS.append(model)


# What takes a payment whole with no allocation row: a document whose `field` names the payment (hr registers
# the slip, the bank file, a returned transfer's receipt, an advance, a remittance, a gratuity payout, a
# shortfall's receipt in its apps.py). unapplied() asked only the allocation rows, so every salary payment read as
# money applied to nothing, and the one a refused application left standing on net pay payable could not be told
# from the rest (O383).
TAKING_FIELDS = []


def register_taking_field(model, field="payment"):
    if (model, field) not in TAKING_FIELDS:
        TAKING_FIELDS.append((model, field))


def allocations_of(payment, excluding=None):
    """Every allocation of `payment`, on either side, less `excluding`."""
    rows = []
    for model in ALLOCATION_MODELS:
        found = model.objects.filter(payment=payment)
        if isinstance(excluding, model) and excluding.pk:
            found = found.exclude(pk=excluding.pk)
        rows.extend(found)
    return rows


def allocated_on(payment, excluding=None):
    """What of `payment` is applied to anything, on either side, less `excluding`."""
    from django.db.models import Sum

    total = Decimal("0")
    for model in ALLOCATION_MODELS:
        rows = model.objects.filter(payment=payment)
        if isinstance(excluding, model) and excluding.pk:
            rows = rows.exclude(pk=excluding.pk)
        total += rows.aggregate(total=Sum("amount"))["total"] or Decimal("0")
    return total


def apply_oldest_first(payment, documents, make):
    """
    What is left of `payment` applied to `documents` in the order given, each up to what it still owes
    (amount_due), until nothing is left: a buyer pays many bills in one sum, net of the tax it deducted and the
    claims it was credited, and Tally applies it bill by bill, oldest first (the review panel's sales seat, g116).

    One rule for a customer's receipt and a payment to a vendor, as the trading sides' allocation models are one
    shape (mistake 5). The caller chooses and orders the documents (the party's, open, in the payment's currency,
    oldest due first; none it disputes and none this payment is applied to already), and `make(document, amount)`
    makes each allocation through its own model, whose save() holds the payment and the document and asks every
    check again. All or none: one refused, nothing is applied. Returns the allocations made.
    """
    made = []
    documents = list(documents)
    with transaction.atomic():
        # Every document and the payment held first, in the lock order, as each allocation's save() takes its pair:
        # taken pair by pair, an older bill with the higher key was held after the newer one and the payment, and
        # the lock order refused it (a 500 on the first payment to two bills out of key order).
        lock_rows(*documents, payment)
        for document in documents:
            left = payment.amount - allocated_on(payment)
            if left <= 0:
                break
            owed = document.amount_due()
            if owed <= 0:
                continue
            made.append(make(document, min(left, owed)))
    if not made:
        raise ValidationError(f"Nothing of {payment} could be applied: "
                              + ("nothing of it is left to apply." if payment.amount - allocated_on(payment) <= 0
                                 else "the party has nothing open in its currency to apply it to."))
    return made


def unapplied(payments):
    """
    The `payments` with money applied to nothing yet, each annotated with
    `unallocated`; a payment a document takes whole (TAKING_FIELDS) is not. Asked in the database, through the allocation models
    each trading side registered, so a list over a year does not build
    every payment to find the few still open.
    """
    from django.db.models import DecimalField, ExpressionWrapper, F, OuterRef, Subquery, Sum, Value
    from django.db.models.functions import Coalesce

    money = DecimalField(max_digits=18, decimal_places=2)
    for model, field in TAKING_FIELDS:
        payments = payments.exclude(pk__in=model.objects.filter(**{f"{field}__isnull": False}).values(field))
    applied = Value(Decimal("0"), output_field=money)
    for model in ALLOCATION_MODELS:
        total = (model.objects.filter(payment=OuterRef("pk")).order_by().values("payment")
                 .annotate(total=Sum("amount")).values("total"))
        applied = applied + Coalesce(Subquery(total, output_field=money), Value(Decimal("0"), output_field=money))
    return payments.annotate(
        unallocated=ExpressionWrapper(F("amount") - applied, output_field=money)
    ).filter(unallocated__gt=0)


def standing_on_account(payments):
    """
    Of `payments`, the money no document has taken and still stands, as
    (received, paid out) in the base currency, each at the rate its
    payment posted at (O416): a customer's receipt not yet matched to its
    invoices, a payment to a vendor ahead of the bill. It sits in the
    control account all the same, so a balance that leaves it out tells the
    party they owe what they have paid.
    """
    received = paid_out = Decimal("0")
    for payment in unapplied(payments.filter(posted=True, voided_entry__isnull=True).select_related("currency")):
        base = in_base(payment.unallocated, payment.currency, payment.payment_date, rate=payment.exchange_rate)
        if payment.direction == PaymentDirection.RECEIPT:
            received += base
        else:
            paid_out += base
    return received, paid_out


def discount_base_moved(document, before, after):
    """
    The base a discount for paying early moves when what stands of `document`'s discounts goes from
    `before` to `after` (its own currency): each at the document's rate, rounded, subtracted, as an
    exchange difference is. Taken, withdrawn or undone by a note, each one's base rounded on its own
    left a paisa nothing explained: two discounts of 10.00 at 1.12345 booked 11.23 + 11.23, and the
    note that undid both booked 22.47 (O250). So the books hold the rounded base of what stands.
    """
    rate = document.exchange_rate or Decimal("1")
    return abs(round_money(after * rate) - round_money(before * rate))


def discount_left(document):
    """Of the whole discount for paying early its terms offer, what no discount still standing has taken."""
    return document.settlement_discount() - sum((row.standing() for row in document.discounts.all()), Decimal("0"))


def discount_earned_by(document, payment):
    """
    What `payment` earns of `document`'s early-settlement discount (review F2): applied within the
    discount days at rate d, its P settles P/(1-d) of the document and earns P*d/(1-d), no more than
    the discount left nor what is still due after it, so that what it settles is never more than was
    outstanding. 980 on 1,000 at 2/10 earns 20.00; 100 earns 2.04, not the 20.00 the whole invoice's
    discount would be. Paid after the days, terms that offer none, or a payment whose discount here
    still stands: nothing. One withdrawn because its allocation changed may be earned again (O599).

    Every payment inside the days earns (O250), worked as a running total: what the payments that
    earned here and this one settle together, at the rate, less what those took. Each payment's
    share rounded on its own left a paisa nothing explained (400 + 400 + 180 earned 8.16 three ways
    and left 0.01 owing); totalled first it is 8.16, 8.17 and 3.67, and nothing owed.
    """
    terms = document.payment_terms
    if terms is None or not terms.discount_percent or not payment.posted or payment.is_voided():
        return Decimal("0")
    deadline = document.discount_due_date()
    if deadline is None or to_date(payment.payment_date) > deadline:
        return Decimal("0")
    rows = list(document.discounts.all())
    if any(row.payment_id == payment.pk and row.withdrawal_entry_id is None for row in rows):
        return Decimal("0")
    applied = defaultdict(Decimal)
    for row in standing_allocations(document):
        applied[row.payment_id] += row.amount
    if applied[payment.pk] <= 0:
        return Decimal("0")
    earners = [row for row in rows if row.payment_id is not None and row.standing() > 0]
    settled = sum((applied[row.payment_id] for row in earners), applied[payment.pk])
    rate = terms.discount_percent / Decimal("100")
    earned = round_money(settled * rate / (1 - rate)) - sum((row.standing() for row in earners), Decimal("0"))
    return max(min(earned, discount_left(document), document.amount_due()), Decimal("0"))


def settlement_discount_to_take(document, on_date, force=False):
    """
    The early-settlement discount an invoice or a bill may take now, with
    no payment named: what is left of the whole once the payments that
    earned theirs took them (discount_left), whatever `force` says (forcing
    waives the deadline, not the whole), something, and no more than is
    still owed.

    Each side kept its own copy and each lacked a rule the other had: a
    forced second call took a discount twice, and an invoice already paid
    in full was discounted into credit the customer was never owed.
    """
    amount = discount_left(document)
    if amount <= 0 < document.settlement_discount():
        raise ValidationError(f"{document.number}'s settlement discount is taken already.")
    if not force and not document.discount_is_available(on_date):
        raise ValidationError(f"No settlement discount is available on {document.number} at that date.")
    if amount <= 0:
        raise ValidationError("These payment terms offer no settlement discount.")
    due = document.amount_due()
    if amount > due:
        raise ValidationError(
            f"Only {due} is outstanding on {document.number}; a discount of {amount} would take it "
            "below zero. Settle it without the discount."
        )
    return amount


def take_settlement_discount(document, *, control_account, party, discount_account, account_label,
                             is_receivable, on_date, payment=None, force=False):
    """
    Book the early-settlement discount on an invoice or a bill as a financial
    discount, with no change to GST (O109): Dr discount allowed / Cr receivable
    on an invoice, Dr payable / Cr discount received on a bill, at the
    document's rate. The one function both sides call; each kept its own
    posting and neither was ever called.

    Taken on a payment (`payment`): standing, applied to the document, made
    within the discount days unless `force`, not one whose discount here
    still stands, and the discount is dated that day when no other
    is given. Each discount is a row of its own (document.discounts, O250);
    the caller saves the running total this adds it to,
    settlement_discount_amount. Terms that reduce the GST value instead
    (section 15(3)(b): agreed before the supply, the accountant's choice) are
    refused here: that discount is a credit note, not this entry.
    """
    from .restatement import refuse_behind_a_restatement

    # Asked as the day is first known: given, or worked out from the payment below (asked again there).
    refuse_behind_a_restatement([document], on_date, f"No settlement discount is taken on {document.number}")
    terms = document.payment_terms
    if terms is not None and terms.discount_reduces_gst:
        raise ValidationError(
            f"{terms} gives its discount as a reduction of the value, GST included (section 15(3)(b)): "
            f"issue a credit note for it rather than a settlement discount.")
    if payment is not None:
        if not payment.posted or payment.is_voided():
            raise ValidationError(f"{payment.number} does not stand: a discount is earned by money that arrived.")
        if not any(row.payment_id == payment.pk for row in standing_allocations(document)):
            raise ValidationError(f"{payment.number} is not applied to {document.number}: apply it first.")
        earned = document.discounts.filter(payment=payment, withdrawal_entry__isnull=True).first()
        if earned is not None:
            raise ValidationError(f"{payment.number} earned its settlement discount on {document.number} already "
                                  f"({earned.amount} on {earned.date:%d-%m-%Y}).")
        deadline = document.discount_due_date()
        if not force and (deadline is None or to_date(payment.payment_date) > deadline):
            raise ValidationError(f"{payment.number} was made on {to_date(payment.payment_date)}, after the "
                                  f"discount days on {document.number} ended ({deadline}).")
        on_date = on_date or max(to_date(payment.payment_date), document.date_for_discount())
        refuse_behind_a_restatement([document], on_date, f"No settlement discount is taken on {document.number}")
        amount = discount_earned_by(document, payment) if not force else settlement_discount_to_take(
            document, on_date, force)
        if amount <= 0:
            raise ValidationError(f"{payment.number} earns no settlement discount on {document.number}: nothing "
                                  "of it is left to settle, or its terms offer none.")
    else:
        amount = settlement_discount_to_take(document, on_date, force)
    if discount_account is None:
        raise ValidationError(f"The company has no {account_label} account configured.")
    standing = document.settlement_discount_standing()
    base_amount = discount_base_moved(document, standing, standing + amount)
    memo = f"Settlement discount on {document.number}"
    entry = JournalEntry.objects.create(date=on_date, reference=document.number, memo=memo)
    JournalLine.objects.create(entry=entry, account=discount_account if is_receivable else control_account,
                               party=party, debit=base_amount, description=memo)
    JournalLine.objects.create(entry=entry, account=control_account if is_receivable else discount_account,
                               party=party, credit=base_amount, description=memo)
    entry.post()
    document.discounts.create(payment=payment, date=on_date, amount=amount, journal_entry=entry)
    document.settlement_discount_amount = (document.settlement_discount_amount or Decimal("0")) + amount
    return entry


def undone_by_note(note_total, absorbed, write_off, discount, discount_taken, document_total, whole):
    """
    What a credit or debit note undoes of the settlements on its document
    that moved no money: (write-off, discount).

    A note first clears what is still owed (absorbed). Past that it undoes
    a write-off standing, which is the unpaid part given up; then the
    settlement discount, in proportion to what it gives back of the
    document, since the discount was a price for paying early, and all of
    what stands once the notes give back the whole (`whole`). Only the
    rest is owed back as cash. Counted as paid, a written-off invoice
    credited in full owed the customer the 1,000 they never paid, and a
    discount came back as cash on top of what was paid, on either side.
    """
    rest = max(note_total - absorbed, Decimal("0"))
    undo_write_off = min(rest, max(write_off, Decimal("0")))
    rest -= undo_write_off
    undo_discount = Decimal("0")
    if discount > 0 and rest > 0:
        share = discount if whole else round_money(rest * discount_taken / document_total)
        undo_discount = min(share, discount, rest)
    return undo_write_off, undo_discount


def spent_undoing(note):
    """
    What a credit or debit note spent undoing a settlement that moved no money,
    as it recorded it (undone_by_note): a write-off, a discount. That part of
    it cleared nothing owed, so it is not also credit against its document,
    and not absorbed by it either. One rule for both sides (O80, review F3):
    sales subtracted it and purchasing did not, and a debit note that undid
    0.10 of a discount read -0.10 refund due once its bill's payment bounced.
    """
    return (getattr(note, "reversed_write_off", None) or Decimal("0")) + (note.reversed_discount or Decimal("0"))


def discount_history(document):
    """
    Each discount for paying early on `document` and each withdrawal of one, as its history() rows
    [(day, amount, entries, words)]: a row each, on its own day (O250). Shared by invoices and bills.
    """
    rows = []
    for row in document.discounts.select_related("journal_entry", "withdrawal_entry"):
        rows.append((row.journal_entry.date, row.amount, [row.journal_entry], "a settlement discount"))
        if row.withdrawal_entry_id:
            rows.append((row.withdrawal_entry.date, -row.withdrawn_amount, [row.withdrawal_entry],
                         "a settlement discount withdrawn"))
    return rows


@takes_back
def withdraw_unearned(document, payment, control_account, party, on_date, its_own_only=False,
                      why="its payment was returned"):
    """
    `payment` returned (Payment.void asks, through each side's withdraw_unearned_discount): what it
    earned of `document`'s discount for paying early is taken back, and so is a discount taken with
    no payment named once the document owes again. A discount another payment earned stands: that
    money arrived (O250). Never more than stands of the discount after what notes undid of it, and
    each discount is withdrawn once. Returns the entries; the caller saves the running total.

    `its_own_only`: the payment still stands and only what it applied here changed (O599,
    RealisedOnItsOwnDay.restate_discount), so a discount taken with no payment named is not its to take.
    """
    entries = []
    for row in document.discounts.filter(withdrawal_entry__isnull=True).order_by("-date", "-pk"):
        if row.payment_id is None and (its_own_only or document.amount_due() <= 0):
            continue
        if row.payment_id is not None and row.payment_id != getattr(payment, "pk", None):
            continue
        # What notes undid of it is off the books already: a payment returned after a note undid its discount
        # took it back a second time, and the document owed what its other payment had earned (O600).
        amount = min(row.on_the_books(), document.settlement_discount_standing())
        if amount <= 0:
            continue
        entries.append(withdraw_discount(
            document, row, control_account, party, amount, on_date,
            f"Settlement discount on {document.number} withdrawn: {why}"))
    return entries


@takes_back
def withdraw_discount(document, row, control_account, party, amount, on_date, memo):
    """
    Put `amount` of the settlement discount `row` took on `document` back
    on it: the discount's own entry turned round, at the document's rate,
    on the day the payment that earned it came back, never before the
    discount itself (correction_date). Returns the entry, and adds `amount`
    to the row's withdrawal and the document's running total. Shared by
    invoices and bills, so one rule dates both.
    """
    from .restatement import refuse_behind_a_restatement

    taken = row.journal_entry
    # Not before the discount it takes back (O256). A cheque of the 8th returned on the 9th, its discount taken on
    # the 11th: withdrawn on the 9th, the discount account read -20 and receivables 1,020 against 1,000 owed until
    # the 11th. Then it is withdrawn on the discount's own day, where the two cancel; the void is not refused.
    on_date = correction_date(max(to_date(on_date), to_date(taken.date)), taken.date,
                              f"{document.number}'s settlement discount is not withdrawn on", "it was taken")
    refuse_behind_a_restatement([document], on_date, f"{document.number}'s settlement discount is not withdrawn")
    standing = document.settlement_discount_standing()
    entry = JournalEntry.objects.create(date=on_date, reference=document.number, memo=memo)
    _turn_round(entry, row, control_account, party, discount_base_moved(document, standing, standing - amount), memo)
    entry.post()
    row.withdrawn_amount += amount
    row.withdrawal_entry = entry
    row.save(update_fields=["withdrawn_amount", "withdrawal_entry", "updated_at"])
    document.settlement_discount_withdrawn += amount
    return entry


def undo_discounts(document, amount, standing, control_account, party, entry, memo):
    """
    `amount` of `document`'s settlement discounts undone by a credit or debit note (undone_by_note), written
    into the note's `entry`: newest discount first, each turned round on the account it was booked to, at the
    step in the rounded base of what stands (`standing` before the note). Each row keeps what was undone of it,
    so a payment returned later takes back only what is left of its own (withdraw_unearned). Shared by the
    credit note and the debit note (O600): each booked the whole beside the newest discount, so two discounts
    booked to two accounts (the company's discount account changed between them) left one over and one under.
    """
    if amount <= 0:
        return
    left, moved = amount, Decimal("0")
    rows = list(document.discounts.select_related("journal_entry").order_by("-date", "-pk"))
    # Written newest first, so held first in key order, as rows of one model are taken (apps.core.lock_order),
    # and read again under the lock: a payment returned at the same moment withdraws from the same rows.
    lock_rows(*rows)
    for row in rows:
        here = min(row.on_the_books(), left)
        if here <= 0:
            continue
        _turn_round(entry, row, control_account, party,
                    discount_base_moved(document, standing - moved, standing - moved - here), memo)
        row.undone_amount += here
        row.save(update_fields=["undone_amount", "updated_at"])
        moved, left = moved + here, left - here
        if not left:
            return
    raise ValidationError(f"{document.number}'s discounts hold {amount - left} on the books, and the note would "
                          f"undo {amount}: its discounts and its notes disagree, and nothing is posted.")


def _turn_round(entry, row, control_account, party, base, memo):
    """A discount's own entry turned round for `base` in `entry`: between the control account and where it went."""
    taken = row.journal_entry
    credited = any(line.credit for line in taken.lines.all() if line.account_id == control_account.pk)
    to_control, to_other = (base, Decimal("0")) if credited else (Decimal("0"), base)
    JournalLine.objects.create(entry=entry, account=control_account, party=party, debit=to_control,
                               credit=to_other, description=memo[:255])
    JournalLine.objects.create(entry=entry, account=booked_beside(taken, control_account), party=party,
                               debit=to_other, credit=to_control, description=memo[:255])


def booked_beside(entry, control_account):
    """Where an entry put its other side: the account a write-off or a discount went to, as it was booked."""
    return next(line.account for line in entry.lines.select_related("account") if line.account_id != control_account.pk)


def refuse_other_control_account(payment, account, document):
    """
    A payment settles a document only through the account the document
    was booked to. Applied across accounts, the document reads settled
    while its control account keeps the balance and the payment's account
    the opposite one, and nothing ever matches them again.
    """
    if payment.counterpart_account_id != account.pk:
        raise ValidationError(
            f"{payment} was booked against {payment.counterpart_account}, and {document} "
            f"against {account}: applied to it, both accounts would be left wrong. Record "
            f"the money against {account}.")
