"""
Money arithmetic shared by every trading document.

These mixins live in Accounting because both Sales and Purchasing need
them and neither may import the other. Accounting already owns Tax and
compute_taxes, so it is the lowest layer that can express "a line with
a price, a discount and some taxes on it".
"""

from collections import defaultdict
from decimal import ROUND_DOWN, Decimal

from django.core.exceptions import ValidationError
from django.db import models, transaction

from apps.core.models import Company, correction_date

from .models import JournalEntry, Payment, Tax, compute_taxes, round_money


class MetWithinItsTolerance:
    """
    A line met within its tolerance: one rule for both trading sides (O834).

    A customer accepts delivery a few per cent short of the order, and a vendor's delivery is accepted a few per
    cent short of it. Either way, once that much has come the line is met: nothing more is awaited, and nothing more
    is billed than what came. Sales held the first half (quantity_open treated a line met within its tolerance as
    done) and not the second (invoice_limit billed the whole order), the gap purchasing had closed for itself in
    49977bed: two copies of one rule, one of them wrong (mistake 5). Both lines take it from here.

    A line using it has `quantity`, `least_accepted()` (shipped or received this far, it is met) and
    `is_closed_short()`; `done` is what it shipped or received, net of returns, in the line's unit.

    Here, beside the rest of both sides' line arithmetic, since neither trading module may own what both use; it
    lived in sales/tolerance.py, imported by purchasing from sales (O925).
    """

    def is_met(self, done):
        """
        `done` meets this line: its quantity less the tolerance short of it came. What is still awaited (owed_after)
        and what may be billed (comes_to) both ask this, so a line cannot stop being awaited and go on being billed
        for the rest.
        """
        return done >= self.least_accepted()

    def is_met_short(self, done):
        """Met within its tolerance, short of its quantity: the rest is not coming, as if closed short."""
        return self.is_met(done) and done < self.quantity

    def owed_after(self, done):
        """What is still awaited once `done` has come: nothing once met or closed short, else the rest."""
        if self.is_closed_short() or self.is_met(done):
            return Decimal("0")
        return max(self.quantity - done, Decimal("0"))

    def comes_to(self, done):
        """
        What the line comes to, the most it bills: what came, once closed short or met short of its quantity, and
        otherwise the quantity or the overrun that came within the tolerance, whichever is more. 10,000 kg at 2%
        under with 9,850 shipped comes to 9,850: the 150 kg will never ship, and billed as ordered they were
        billed for nothing.
        """
        if self.is_closed_short() or self.is_met_short(done):
            return done
        return max(self.quantity, done)


def refuse_included(taxes):
    """
    A tax included in the price is supported by the tax engine but by no
    document: every document books its lines' net amount as revenue or
    cost and adds the tax on top, so an inclusive 1,180 was billed at
    1,360 with 180 of tax left inside revenue. Refused where a document
    first computes its tax, until documents extract the base.
    """
    for tax in taxes:
        if tax.price_included:
            raise ValidationError(
                f"{tax.code} is set as included in the price, which documents "
                "do not support: the line's amount would be booked with the "
                "tax still inside it and the tax charged again on top."
            )


def _currency_or_base(currency_id):
    """A document with no currency is in the company's own."""
    if currency_id is not None:
        return currency_id
    base = Company.get().currency()
    return base.pk if base is not None else None


def refuse_naming_another_order_line(line, document, party, order):
    """
    Shared rule B, the order-line half (apps.core.models.answer_to_its_document
    is the other): an invoice or bill line bills only an order line of its own
    document's party and currency, on its own document's order where the
    document names one, for the item or charge that line ordered.

    The delivery and the receipt line had this and the invoice and bill line
    did not: Acme's line read invoiced while another customer was billed, a
    euro bill on a dollar order posted 4,450 as exchange loss, and a bill for
    one widget cleared another's accrual. One function for both sides, so a
    fix to either is a fix to both (CLAUDE.md, mistake 5).

    `party` is the field the document and the order both name it by
    ("customer", "vendor"); `order` the one the document names its order by
    ("sales_order", "purchase_order"). A line naming neither item nor charge
    takes the order line's. Asked when the line is saved and again, under the
    order's lock, when the document posts: the document's party or order may
    have changed since.
    """
    if not line.order_line_id:
        return
    order_line = line.order_line
    placed = order_line.order
    named = getattr(document, f"{order}_id")
    label = order_line.label()
    if named and named != placed.pk:
        raise ValidationError({"order_line": [
            f"{label} is on {placed}; {document} bills {getattr(document, order)}."]})
    if getattr(placed, f"{party}_id") != getattr(document, f"{party}_id"):
        raise ValidationError({"order_line": [
            f"{label} is on {getattr(placed, party)}'s order {placed}; {document} is for "
            f"{getattr(document, party)}."]})
    if _currency_or_base(placed.currency_id) != _currency_or_base(document.currency_id):
        raise ValidationError({"order_line": [
            f"{label} is on {placed}, in {placed.currency}; {document} is in {document.currency}."]})
    if line.item_id is None and line.charge_id is None:
        line.item_id, line.charge_id = order_line.item_id, order_line.charge_id
    if (line.item_id, line.charge_id) != (order_line.item_id, order_line.charge_id):
        raise ValidationError({"order_line": [
            f"{placed} ordered {order_line.item or order_line.charge} on that line; this line bills "
            f"{line.item or line.charge}."]})


def refuse_correcting_a_note(document, original):
    """
    A note corrects an invoice or a bill, never another note. Crediting the
    credit note of 500 on an invoice of 1,000 with a second note of 500 took
    receivables to 0 with the goods still out (O170). `original` is the
    note's pointer ("credits", "debits"). Asked of the note in save() and
    of each of its lines, so the posting asks it again.
    """
    corrected = getattr(document, original) if getattr(document, f"{original}_id") else None
    if corrected is not None and getattr(corrected, f"{original}_id"):
        raise ValidationError({original: [
            f"{corrected} is itself a note, correcting {getattr(corrected, original)}; "
            f"correct {getattr(corrected, original)} instead."]})


def refuse_correcting_another_line(line, document, corrects, original, fill=False):
    """
    Shared rule B, the correcting half: a credit or debit note's line gives
    back only a line of the document the note corrects, posted, in the
    note's currency, and for the same order line where it names one.

    Asked of the order line alone, another customer's invoice named Acme's
    invoice line as the one it credited: Acme's line then had nothing left
    to credit. `corrects` is the line's pointer ("credits_line",
    "debits_line"), `original` the note's ("credits", "debits"); the party
    is the note's own check (a note is for its original's party). Asked
    when the line is saved and again when the note posts, under the
    original's lock (refuse_correcting_past_what_it_holds asks how much).
    """
    if not getattr(line, f"{corrects}_id"):
        refuse_an_account_its_original_never_used(line, document, original)
        return
    corrected = getattr(line, corrects)
    held = corrected.document()
    refuse_correcting_a_note(held, original)
    # A claim gives back money on the line, not goods: its line names no order line (quantity_invoiced).
    claim = bool(getattr(document, "claim_reason", ""))
    if fill and not claim and not line.order_line_id:
        # The order line of the line it gives back: left blank, the order
        # line read invoiced 10 after the whole 10 were credited (O172).
        line.order_line_id = corrected.order_line_id
    noted = getattr(document, f"{original}_id")
    if noted != held.pk:
        raise ValidationError({corrects: [
            f"{corrected.label()} is on {held}; {document} corrects "
            f"{getattr(document, original) if noted else 'no document'}."]})
    if not held.posted:
        raise ValidationError({corrects: [f"{held} has not posted; there is nothing on it to give back."]})
    if _currency_or_base(held.currency_id) != _currency_or_base(document.currency_id):
        raise ValidationError({corrects: [f"{held} is in {held.currency}; {document} is in {document.currency}."]})
    if (line.order_line_id or not claim) and line.order_line_id != corrected.order_line_id:
        raise ValidationError({"order_line": [
            f"{corrected.label()} billed {corrected.order_line or 'no order line'}; this line names "
            f"{line.order_line}."]})
    # And through the account its line was booked to (O201): a typed credit
    # line on a sale booked to 4000 credited 4100, and one revenue account
    # read low by what the other read high, for good. Left blank, it takes
    # the line's (on save, `fill`).
    account = next(name for name in ("revenue_account", "expense_account")
                   if hasattr(type(line), name))
    booked = getattr(corrected, f"{account}_id")
    if fill and booked and not getattr(line, f"{account}_id"):
        setattr(line, f"{account}_id", booked)
    if booked and getattr(line, f"{account}_id") != booked:
        raise ValidationError({account: [
            f"{corrected.label()} on {held} was booked to {getattr(corrected, account)}; a line giving it "
            f"back is booked there too, not to {getattr(line, account)}."]})


def refuse_an_account_its_original_never_used(line, document, original):
    """
    A note's line that names no line of its original (a goodwill credit typed
    in, a price variation) is booked to an account the original booked a line
    to (O201, review F6): "Goodwill" 100 credited to 4100 on a sale booked to
    4000 left 4000 at -1,000 and 4100 at +100. A note line naming no account
    is left to the line's own default, which save() then asks here again.
    """
    if not getattr(document, f"{original}_id"):
        return
    account = next(name for name in ("revenue_account", "expense_account") if hasattr(type(line), name))
    chosen = getattr(line, f"{account}_id")
    if not chosen:
        return
    held = getattr(document, original)
    booked = {getattr(row, f"{account}_id") for row in held.lines.all()} - {None}
    if booked and chosen not in booked:
        from apps.accounting.models import Account

        names = ", ".join(str(account_) for account_ in Account.objects.filter(pk__in=booked).order_by("code"))
        raise ValidationError({account: [
            f"{held} booked its lines to {names}; a note on it is booked there too, not to {getattr(line, account)}."]})


def line_value(line):
    """A line's value before tax, unrounded: what partial notes on it add up to exactly."""
    return line.quantity * (line.unit_price or Decimal("0")) * (1 - (line.discount_percent or 0) / Decimal("100"))


def value_left(corrected, corrects, already, on):
    """
    What is left to give back of `corrected`, an invoice or bill line: its
    value (unrounded, every posted note on it counted, a claim's money
    included) and its quantity (`already(line)`, goods notes only).
    """
    notes = type(corrected)._base_manager.filter(**{corrects: corrected, f"{on}__posted": True})
    value = line_value(corrected) - sum((line_value(note) for note in notes), Decimal("0"))
    return value, corrected.quantity - already(corrected)


def booked_left(corrected, corrects, on):
    """What is left of `corrected` as the documents booked it: its net less every posted note line's on it."""
    notes = type(corrected)._base_manager.filter(**{corrects: corrected, f"{on}__posted": True})
    return corrected.net_amount() - sum((note.net_amount() for note in notes), Decimal("0"))


def _lines_booking(target, quantity):
    """Note lines, 2-place prices, of `quantity` whose booked nets add to `target` exactly."""
    cent = Decimal("0.01")
    price = (target / quantity).quantize(cent, rounding=ROUND_DOWN) if quantity else Decimal("0")
    if quantity <= 1:
        # A step of quantity x 0.01 is under a paisa, so one of two prices books it.
        for candidate in (price, price + cent):
            if round_money(quantity * candidate) == target:
                return [(quantity, candidate, Decimal("0"))]
        return [(quantity, price, Decimal("0"))]
    if round_money(quantity * price) == target:
        return [(quantity, price, Decimal("0"))]
    first = round_money((quantity - 1) * price)
    return [(quantity - 1, price, Decimal("0")), (Decimal("1"), target - first, Decimal("0"))]


def priced_to_give_back(corrected, quantity, corrects, already, on):
    """
    The note lines, as (quantity, unit price, discount), that give back
    `quantity` of `corrected`: at its own price, or at the goods' share of
    what is left of it when a claim has given back money on it (O185):
    10 x 100 with a claim of 100 gives back 900 for the ten, and the claim
    keeps what it gave. The share is a total divided last; when the paisa
    does not divide it, one unit takes what is left, so the whole comes back.

    What the rule allows, in words (O199): a part of what is left is given
    back at its share of the value left, unrounded, and may book up to a
    paisa under it; the last of a line is given back at what is left of it
    as the documents booked it, to the paisa, so the line's notes add up to
    what it booked. 2.5 at 3.33 books 8.33; two notes of 1.25 booked 4.16
    each and left a paisa on the receivable, where the second now books
    4.17 (0.25 at 3.33 and 1 at 3.34).
    """
    left, held = value_left(corrected, corrects, already, on)
    if quantity == held and held > 0:
        target = booked_left(corrected, corrects, on)
        own = type(corrected)(quantity=quantity, unit_price=corrected.unit_price or Decimal("0"),
                              discount_percent=corrected.discount_percent or Decimal("0"))
        if own.net_amount() == target:
            return [(quantity, corrected.unit_price, corrected.discount_percent)]
        return _lines_booking(max(target, Decimal("0")), quantity)
    share = left if quantity == held else (left * quantity / held if held > 0 else Decimal("0"))
    if share >= quantity * (corrected.unit_price or Decimal("0")) * (1 - corrected.discount_percent / Decimal("100")):
        return [(quantity, corrected.unit_price, corrected.discount_percent)]
    share = max(share, Decimal("0"))
    price = (share / quantity).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    if quantity * price == share or quantity <= 1:
        return [(quantity, price, Decimal("0"))]
    rest = (share - (quantity - 1) * price).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
    return [(quantity - 1, price, Decimal("0")), (Decimal("1"), rest, Decimal("0"))]


def refuse_correcting_past_what_it_holds(lines, corrects, already, on, by_value_only=False):
    """
    A note gives back no more of a line than it holds: `already(line)` is
    what posted notes have given back of it, by quantity, and two lines of
    this note on one line count together. A claim (`by_value_only`) gives
    back money, not goods: it is held to the value left alone.

    And no more than it is worth, per unit (O171, O185): by quantity alone,
    ten at 1,000 given back on a line of ten at 100 posted, receivables
    -9,000; by the line's total value alone, one at 1,000 posted and the
    other nine could not be given back. So a note's value on a line is held
    to its quantity's share of the value left: every posted note on the line
    counted, a claim's money included, unrounded, so three notes of one on a
    line of three add up to it exactly. `on` is the note line's document
    field ("invoice", "bill").
    """
    from apps.core.api import plain

    going = defaultdict(Decimal)
    worth = defaultdict(Decimal)
    booked = defaultdict(Decimal)
    held = {}
    for line in lines:
        corrected = getattr(line, corrects) if getattr(line, f"{corrects}_id") else None
        if corrected is None:
            continue
        held[corrected.pk] = corrected
        going[corrected.pk] += line.quantity
        worth[corrected.pk] += line_value(line)
        booked[corrected.pk] += line.net_amount()
        if by_value_only:
            continue
        given = already(corrected)
        if given + going[corrected.pk] > corrected.quantity:
            raise ValidationError({corrects: [
                f"Only {plain(max(corrected.quantity - given, Decimal('0')))} of {corrected.label()} on "
                f"{corrected.document()} is left to give back; this note gives back {plain(going[corrected.pk])}."]})
    for pk, corrected in held.items():
        left, quantity = value_left(corrected, corrects, already, on)
        if not by_value_only and going[pk] == quantity and quantity > 0:
            # The last of the line: held to what is left of it as booked, to the paisa (O199).
            last = booked_left(corrected, corrects, on)
            if booked[pk] > last:
                raise ValidationError({corrects: [
                    f"{corrected.label()} on {corrected.document()} has {last} left to give back; "
                    f"this note gives back {booked[pk]}."]})
            continue
        cap = left if by_value_only or going[pk] == quantity else (
            left * going[pk] / quantity if quantity > 0 else Decimal("0"))
        if worth[pk] > cap:
            share = "" if cap == left else f" ({plain(going[pk])} of {plain(quantity)} left: {round_money(max(cap, Decimal('0')))})"
            raise ValidationError({corrects: [
                f"{corrected.label()} on {corrected.document()} has {round_money(max(left, Decimal('0')))} "
                f"left to give back{share}; this note gives back {round_money(worth[pk])}."]})


def given_back_or_waiting(corrected, corrects, but=None, **only):
    """
    How much of `corrected`, an invoice or bill line, the notes on it give
    back: posted ones and drafts still waiting alike, less line `but` (the
    one being saved). `only` narrows the notes (a claim gives back money,
    not goods). The room a new note is offered (quantity_creditable,
    quantity_debitable) and a return's allocation both ask it (O336, O335):
    counted only once posted, a store hand's return waited as a draft of
    10 while AR credited the same 10 by hand, and a second return's draft
    took the bill the first had already taken. Posting asks posted notes
    alone (refuse_correcting_past_what_it_holds): a draft waiting does not
    stop the draft before it posting.
    """
    notes = type(corrected)._base_manager.filter(**{corrects: corrected}, **only)
    if but is not None and but.pk:
        notes = notes.exclude(pk=but.pk)
    return notes.aggregate(total=models.Sum("quantity"))["total"] or Decimal("0")


def refuse_holding_past_what_is_left(line, corrects, **only):
    """
    At save: a note's line gives back no more of the line it names than
    is left of it, posted notes and drafts waiting counted, this note's
    other lines on it too (given_back_or_waiting). Every way a note line
    is made comes here; posting asks again, of posted notes alone.
    """
    if not getattr(line, f"{corrects}_id"):
        return
    from apps.core.api import plain

    corrected = getattr(line, corrects)
    # Its quantity as stored, not as the object in hand was read.
    whole = type(corrected)._base_manager.values_list("quantity", flat=True).get(pk=corrected.pk)
    left = whole - given_back_or_waiting(corrected, corrects, but=line, **only)
    if line.quantity > left:
        raise ValidationError({corrects: [
            f"Only {plain(max(left, Decimal('0')))} of {corrected.label()} on {corrected.document()} is left to "
            f"give back, notes still waiting as drafts counted; this line gives back {plain(line.quantity)}."]})


def refuse_a_note_off_its_original(document, original, account, date, refused, since):
    """
    A note is booked on its original's control account and dated by
    correction_date: never before the original, nor on a day still to
    come (O298). Made in code, a credit note posted on another receivable
    account, before its invoice or a year ahead; only the generated path
    kept to them, by copying the invoice. Asked as the note is saved and
    again as it posts.
    """
    if not getattr(document, f"{original}_id") or document.posted:
        return
    held = getattr(document, original)
    if getattr(document, f"{account}_id") != getattr(held, f"{account}_id"):
        raise ValidationError({account: [
            f"{held} is booked on {getattr(held, account)}; a note on it is booked there too, "
            f"not on {getattr(document, account)}."]})
    correction_date(getattr(document, date), getattr(held, date), refused, since)


def refuse_giving_back_past_the_document(document, original, corrects, on):
    """
    Every note, whatever made it, gives back, all its lines together, no
    more than is left of its original: the original's booked net less every
    posted note's on it (O298). A typed line of 5,000 posted against an
    invoice of 1,000 and took the receivable to -4,000; and asked only of a
    note with a typed line, a goodwill credit of the whole 1,000 and then a
    return's credit of the goods both posted, the receivable at -1,000 (the
    review of O298). Asked as the note posts, under its original's lock. A
    goods line is also held line by line (refuse_correcting_past_what_it_holds),
    to the paisa; as each line is saved, refuse_a_line_past_the_document asks
    a note with a typed line, drafts waiting counted.
    """
    if not getattr(document, f"{original}_id"):
        return
    lines = document.lines.model._base_manager
    mine = list(lines.filter(**{on: document}))
    _refuse_past_the_document(document, original, mine, lines, corrects, on, waiting=False)


def document_left(held, original, on):
    """What is left to give back of `held`, an invoice or bill, as booked: its lines' net less every posted note's."""
    whole = sum((row.net_amount() for row in held.lines.all()), Decimal("0"))
    notes = held.lines.model._base_manager.filter(**{f"{on}__{original}": held, f"{on}__posted": True})
    return whole - sum((row.net_amount() for row in notes), Decimal("0"))


def nothing_left_to_give_back(held, original, on):
    """
    True when posted notes on `held`, an invoice or bill, have given back all its booked net (O366).
    A return of goods after a goodwill credit of the whole was refused outright, its note past the
    ceiling above, so the goods could not come back either. Decided: the goods come back, and the
    return gives back nothing more, sales and purchasing alike. Asked by a return as it chooses
    which documents its notes give back on. After a goodwill credit of part, the return gives back
    what is left (priced_within, O448).
    """
    return document_left(held, original, on) <= 0


def priced_within(planned, held, original, on, line_model, already):
    """
    `planned` note lines giving back goods of `held`, [(corrected line, quantity, unit price, discount)], priced
    again to the goods' share of what is left of the document, when a credit typed on no line (a goodwill credit of
    part) has given some of it back (O448, decided by the owner on 22 November 2026): 1,000 of goods with 600 credited
    as goodwill, all the goods returned give back the 400 left, half of them 200, where the note was refused and the
    goods with it. The share is of the goods still held, each at its own price (`already(line)`, the quantity goods
    notes gave back), total first, divided last: a return priced below its goods' value leaves the goods still held
    at theirs, so the next one takes its share of what is left, not of a figure the first one bent. Each line's part
    is booked exactly (_lines_booking), the last taking what is left, so the note adds up to the paisa. Never priced
    up: without such a credit the goods give back what they always did.
    """
    def net(quantity, price, discount):
        return line_model(quantity=quantity, unit_price=price, discount_percent=discount).net_amount()

    def at_its_price(line, quantity):
        return net(quantity, line.unit_price or Decimal("0"), line.discount_percent or Decimal("0"))

    values = [net(quantity, price, discount) for _, quantity, price, discount in planned]
    whole = sum(values, Decimal("0"))
    going = sum((at_its_price(line, quantity) for line, quantity, _, _ in planned), Decimal("0"))
    goods = sum((at_its_price(line, line.quantity - already(line)) for line in held.lines.all()), Decimal("0"))
    left = document_left(held, original, on)
    at_most = left if going >= goods else (round_money(left * going / goods) if goods > 0 else Decimal("0"))
    if whole <= at_most:
        return planned
    at_most = max(at_most, Decimal("0"))
    priced, given = [], Decimal("0")
    for index, ((corrected, quantity, _, _), value) in enumerate(zip(planned, values)):
        share = at_most - given if index == len(planned) - 1 else round_money(at_most * value / whole)
        given += share
        priced += [(corrected, part_quantity, price, discount)
                   for part_quantity, price, discount in _lines_booking(share, quantity)]
    return priced


def refuse_a_line_past_the_document(line, document, original, corrects, on):
    """refuse_giving_back_past_the_document, asked as `line` is saved: its new figures, its note's others."""
    if not getattr(document, f"{original}_id"):
        return
    lines = type(line)._base_manager
    mine = [row for row in lines.filter(**{on: document}) if row.pk != line.pk] + [line]
    _refuse_past_the_document(document, original, mine, lines, corrects, on, waiting=True)


def _refuse_past_the_document(document, original, mine, lines, corrects, on, waiting):
    from apps.core.api import plain

    if waiting and all(getattr(row, f"{corrects}_id") for row in mine):
        # At save a goods line is held line by line, drafts waiting counted; posting asks the whole.
        return
    held = getattr(document, original)
    others = lines.filter(**{f"{on}__{original}": held}).exclude(**{on: document})
    if not waiting:
        others = others.filter(**{f"{on}__posted": True})
    whole = sum((row.net_amount() for row in held.lines.all()), Decimal("0"))
    given = sum((row.net_amount() for row in others), Decimal("0"))
    going = sum((row.net_amount() for row in mine), Decimal("0"))
    if going > whole - given:
        counted = "posted notes and drafts waiting" if waiting else "posted notes"
        raise ValidationError(
            f"{held} has {plain(max(whole - given, Decimal('0')))} left to give back ({plain(given)} of "
            f"{plain(whole)} given back by {counted}); this note gives back {plain(going)}.")


def _taken_back_of(held, order_line_id, *, original, quantity, on):
    """What posted returns of `held`, a delivery or a goods receipt, took back of one order line, naming a line or not."""
    rows = held.lines.model._base_manager.filter(
        **{f"{on}__{original}": held, f"{on}__posted": True, "order_line_id": order_line_id})
    return rows.aggregate(total=models.Sum(quantity))["total"] or Decimal("0")


def _came_on(held, order_line_id, *, quantity):
    """What `held`, a delivery or a goods receipt, moved of one order line, on all its lines."""
    return sum((getattr(row, quantity) for row in held.lines.all() if row.order_line_id == order_line_id),
               Decimal("0"))


def left_to_take_back(line, *, original, corrects, quantity, on):
    """
    What is left to take back of `line`, a delivery's or a goods receipt's (O645): what it moved
    less the posted returns naming it, and never more than its document has left of its order
    line, which a return naming no line takes from too. `original` and `corrects` are the
    return's pointers ("reverses", "reverses_line"), `quantity` the line's figure
    ("quantity_shipped", "quantity_received"), `on` its document field ("delivery", "receipt").
    The room create_return offers and the most posting lets a return take back, both.
    """
    held = getattr(line, on)
    named = line._meta.model._base_manager.filter(**{corrects: line, f"{on}__posted": True}).aggregate(
        total=models.Sum(quantity))["total"] or Decimal("0")
    by_document = (_came_on(held, line.order_line_id, quantity=quantity)
                   - _taken_back_of(held, line.order_line_id, original=original, quantity=quantity, on=on))
    return max(min(getattr(line, quantity) - named, by_document), Decimal("0"))


def refuse_taking_back_past_what_came(document, *, original, corrects, quantity, on):
    """
    Asked of every return of goods as it posts, a customer's or one to the vendor, however it was
    made (O645), under the order's lock: each line it names is a line of the document it returns,
    and no more of it is taken back than is left (left_to_take_back); and all its lines together,
    named or not, take back no more of an order line than that document moved of it less what its
    posted returns took back. create_return asked the first, of what it drafted, and posting asked
    neither: a line returned in full was returned again by hand and the shelf gained ten that
    never came back, and a return naming no line took fifteen back off a delivery of ten.
    """
    from apps.core.api import plain

    held = getattr(document, original)
    named, by_line, by_order_line = {}, defaultdict(Decimal), defaultdict(Decimal)
    mine = list(document.lines.select_related(corrects, "order_line"))
    for line in mine:
        by_order_line[line.order_line_id] += getattr(line, quantity)
        if not getattr(line, f"{corrects}_id"):
            continue
        corrected = getattr(line, corrects)
        if getattr(corrected, f"{on}_id") != held.pk:
            raise ValidationError({corrects: [
                f"{corrected.order_line.label()} named here is on {getattr(corrected, on)}; this return takes "
                f"back {held}."]})
        named[corrected.pk] = corrected
        by_line[corrected.pk] += getattr(line, quantity)
    for pk, going in by_line.items():
        corrected = named[pk]
        left = left_to_take_back(corrected, original=original, corrects=corrects, quantity=quantity, on=on)
        if going > left:
            raise ValidationError({corrects: [
                f"Only {plain(left)} of {corrected.order_line.label()} on {held} is left to take back; this return "
                f"takes back {plain(going)}."]})
    labels = {line.order_line_id: line.order_line.label() for line in mine}
    for order_line_id, going in by_order_line.items():
        left = max(_came_on(held, order_line_id, quantity=quantity)
                   - _taken_back_of(held, order_line_id, original=original, quantity=quantity, on=on), Decimal("0"))
        if going > left:
            raise ValidationError(
                f"Only {plain(left)} of {labels[order_line_id]} on {held} is left to take back; this return takes "
                f"back {plain(going)}.")


_NOW = object()


def position_for_defaults(party):
    """The fiscal position a line's default taxes are mapped through for `party` now: None for none, or exempt."""
    profile = getattr(party, "tax_profile", None) if party is not None else None
    if profile is None or profile.tax_exempt:
        return None
    return profile.fiscal_position


class TaxedLineMixin(models.Model):
    """
    Money arithmetic for one line of a trading document: gross, discount,
    net, tax. Taxes apply to the discounted net, which is the conventional
    order.

    Lives here rather than in Sales because Purchasing needs exactly the
    same arithmetic, and a second implementation of it is how the two
    sides drift into charging tax differently on the way in and on the way
    out.
    """

    quantity = models.DecimalField(max_digits=18, decimal_places=4)
    unit_price = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True,
        help_text="On a sales document, left blank it resolves from the price list "
                  "or the item's list price.",
    )
    discount_percent = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("0"),
        help_text="Line discount, e.g. 10.00 for 10% off.",
    )

    class Meta:
        abstract = True

    def gross_amount(self):
        return round_money(self.quantity * self.unit_price)

    def discount_amount(self):
        return round_money(self.gross_amount() * self.discount_percent / Decimal("100"))

    def net_amount(self):
        """Amount before tax, after discount — the invoice line 'subtotal'."""
        return self.gross_amount() - self.discount_amount()

    # Kept as the conventional name for the pre-tax line amount.
    def subtotal(self):
        return self.net_amount()

    # "sales" or "purchase": which of an item's default taxes a line of this kind takes (O395).
    TAX_SIDE = None

    def party_for_tax(self):
        """
        The party whose fiscal position governs this line — the customer on
        a sales document, the vendor on a purchase one. Set by subclasses.
        """
        return None

    def taxed_as(self):
        """
        The item whose taxes this line carries (O617): its own, or for a line that varies an order line's price
        (a price variation billed or credited, a supplier's rate difference) the item of the line it varies. Such
        a line names no item of its own, so that nothing counts it as goods; it is consideration for them all the
        same, taxed as they are, and refuse_untaxed_lines asks it so.
        """
        item = getattr(self, "item", None)
        if item is not None:
            return item
        varies = getattr(self, "varies", None)
        return varies.item if varies is not None else None

    def default_taxes(self, under=_NOW):
        """
        `under`: the fiscal position to map through (None: none), when not the party's now (O446).

        The taxes this line takes when it names none: its item's for its
        side, active ones only, through the party's fiscal position, so the
        line stores what it posts (O427): an export under LUT is entered as
        IGST 0%, not as the item's CGST and SGST that posting would turn
        into it. Posting maps the stored taxes again (effective_taxes); a
        position maps a tax it has produced to itself (FiscalPositionTaxMapping
        refuses a chain), so nothing is mapped twice. Where the position drops
        every tax the item's stand, as before: a line naming none of an item
        that declares some is refused (refuse_untaxed_lines).

        A charge line (freight, handling) takes its charge's taxes the same
        way (O488): those kept for its side or for both, since one charge
        serves both directions. Before, only an add_charge called by tests
        alone gave them, and a charge added through the API took none.
        Nothing for a line with neither, or a kind of line that has not
        said its side.
        """
        if self.TAX_SIDE not in ("sales", "purchase"):
            return []
        item = getattr(self, "item", None)
        if item is not None:
            taxes = item.sales_taxes if self.TAX_SIDE == "sales" else item.purchase_taxes
        elif getattr(self, "charge_id", None) is not None:
            taxes = self.charge.taxes.filter(scope__in=(self.TAX_SIDE, "both"))
        else:
            return []
        taxes = list(taxes.filter(is_active=True))
        position = position_for_defaults(self.party_for_tax()) if under is _NOW else under
        if position is None:
            return taxes
        return position.map_taxes(taxes) or taxes

    # The taxes a line is created with, when whoever makes it names them (O459): None, the default,
    # takes the item's defaults as the line is first saved; a list, empty included, is set instead.
    # A copy names its source's taxes this way, and the API the taxes its caller sent, so "never
    # defaulted" and "set empty on purpose" are told apart at the one moment they differ: creation.
    # After that a line's taxes are what was stored, and no later save adds the defaults back.
    @property
    def given_taxes(self):
        return getattr(self, "_given_taxes", None)

    @given_taxes.setter
    def given_taxes(self, taxes):
        self._given_taxes = None if taxes is None else list(taxes)

    def save(self, *args, **kwargs):
        adding = self._state.adding
        super().save(*args, **kwargs)
        if adding:
            self._take_taxes_at_creation()

    def tax_document(self):
        """The document this line is a line of: the parent whose lines are called `lines`."""
        return next((getattr(self, field.name) for field in type(self)._meta.concrete_fields
                     if field.many_to_one and field.remote_field.related_name == "lines"), None)

    def _take_taxes_at_creation(self):
        """
        Every line built in code takes its item's taxes for its side, as one typed on screen does (O459):
        an order made from a requisition carried none, and confirm refused it. The defaults are taken in
        save() rather than by each caller, so no path that builds a line can leave them out.
        """
        given = self.given_taxes
        if given is not None:
            if given:
                self.taxes.set(given)
            return
        defaults = self.default_taxes()
        if not defaults:
            return
        document = self.tax_document()
        if isinstance(document, TaxesTakenUnder):
            # Its document keeps the fiscal position they were taken under (O446).
            document.note_taxes_taken()
        self.taxes.set(defaults)

    def fixed_tax_amounts(self):
        """
        [(tax, amount)] this line is bound to rather than computes, or None
        when it computes. Only a line that posts is ever bound; see
        PostedLineMixin.
        """
        return None

    def effective_taxes(self):
        """
        The taxes that actually apply, after the party's fiscal position
        substitutes or removes them. Without this the configuration sits
        there decorative: an export customer still gets charged VAT, and a
        reverse-charge vendor still has input tax claimed on their bill.
        """
        fixed = self.fixed_tax_amounts()
        if fixed is not None:
            return [tax for tax, _ in fixed]
        taxes = list(self.taxes.all())
        party = self.party_for_tax()
        if not taxes or party is None:
            return taxes
        profile = getattr(party, "tax_profile", None)
        if profile is None:
            from .gst import GstSettings

            if GstSettings.active() is not None:
                # Under GST a party nobody has placed cannot be taxed:
                # whether the supply bears central and state tax or
                # integrated tax depends on where it is. Charging the
                # intra-state pair by default is the plausible wrong
                # answer that takes months to unwind.
                raise ValidationError(
                    f"{party} has no tax profile, so there is no knowing "
                    "which state it is in — and a supply inside the state "
                    "and one across a state line bear different taxes."
                )
            return taxes
        return profile.applicable_taxes(taxes, place=self.place_for(profile))

    def place_for(self, profile):
        """
        Where this line's supply is: its document says, when it moves goods
        to a buyer (a sale, see gst.place_of_supply); otherwise the party's
        state on record.
        """
        return profile.place_of_supply()

    def tax_amounts(self):
        """[(tax, amount)] for this line, honouring inclusive and compound taxes."""
        fixed = self.fixed_tax_amounts()
        if fixed is not None:
            return fixed
        taxes = self.effective_taxes()
        if not taxes:
            return []
        refuse_included(taxes)
        _, lines, _ = compute_taxes(taxes, self.net_amount(), self.quantity)
        return lines

    def charged_tax_codes(self):
        """
        The codes of the taxes this line is charged: after its party's position, or as it was posted (O610). What
        `taxes` holds is what was chosen, the item's own: an export under LUT keeps CGST9 and SGST9 there and is
        charged IGST0, and the screen showed the first beside a tax of nothing while the print showed the second.
        """
        return [tax.code for tax, _ in self.tax_amounts()]

    def tax_total(self):
        return sum((amount for _, amount in self.tax_amounts()), Decimal("0"))

    def total(self):
        return self.net_amount() + self.tax_total()

    def is_charge(self):
        """True for a line billing a service charge rather than an item."""
        return getattr(self, "charge_id", None) is not None

    def take_its_charges_account(self):
        """
        A charge line naming no account takes its charge's for its side (O496): revenue on a sale, expense on a
        purchase, and a charge with none for that side is refused (ChargeType.account_for), as an order line's
        always was. An account the line names is kept. One rule for every line that bills a charge: the bill line
        alone never asked, so freight typed on a bill booked to the company's default purchase expense, not to
        "Freight inward", while the same freight on its order went there.

        A note line giving back another line is not asked: it is booked where that line was
        (refuse_correcting_another_line fills it), not where the charge points today.
        """
        if not self.is_charge() or self.TAX_SIDE not in ("sales", "purchase"):
            return
        if getattr(self, "credits_line_id", None) or getattr(self, "debits_line_id", None):
            return
        field = "revenue_account" if self.TAX_SIDE == "sales" else "expense_account"
        if getattr(self, f"{field}_id") is None:
            setattr(self, field, self.charge.account_for(is_sale=self.TAX_SIDE == "sales"))

    def label(self):
        """What this line is called on a document."""
        return (
            getattr(self, "description", "")
            or (str(self.charge) if self.is_charge() else "")
            or (str(self.item) if getattr(self, "item_id", None) else "")
            or "—"
        )


class TaxesTakenUnder(models.Model):
    """
    The fiscal position a document's lines took their default taxes under (O446), a fact kept on the
    document. Since O427 a line stores its item's taxes mapped through the party's position as it is
    entered, and posting maps the stored taxes through the position the party has then: a draft
    entered for an exporter under LUT (IGST 0%) whose position was cleared before posting posted at
    0% where the line typed afterwards takes IGST 18%. Now:

    - a line taking its defaults records the party's position on its document (note_taxes_taken);
      one taken under another position while lines taken under the recorded one wait is refused;
    - a line "took its taxes by default" when its stored taxes are its item's mapped under the
      recorded position; a line whose taxes were typed is left as typed;
    - posting refuses while the party's position is not the recorded one and such lines wait
      (refuse_taxes_taken_under_another_position), and retake_taxes re-takes every one of them
      under the position the party has now. Recorded under no position, a line stores its item's
      own taxes, which posting maps through the party's position then, as before O427: not refused;
    - a document copied from another (order to invoice, quotation to order, schedule to invoice,
      blanket to order, order to bill) carries its source's position with its lines' taxes.

    A document made before this records its party's position as it stood at the migration: its
    lines were taken under some position nobody kept, and the party's then is the best reading.
    """

    taxes_taken_under = models.ForeignKey(
        "accounting.FiscalPosition", null=True, blank=True, on_delete=models.PROTECT, related_name="+",
        help_text="The party's fiscal position when the lines took their default taxes; blank for none. "
                  "Set by the system.")

    class Meta:
        abstract = True

    def tax_party(self):
        """The party whose position maps the lines' taxes: the customer selling, the vendor buying."""
        name = "customer" if hasattr(type(self), "customer") else "vendor"
        return getattr(self, name) if getattr(self, f"{name}_id") else None

    def lines_taken_by_default(self):
        """The lines whose stored taxes are their item's defaults under the recorded position."""
        position = self.taxes_taken_under
        taken = []
        for line in self.lines.all():
            defaults = line.default_taxes(under=position)
            if defaults and {tax.pk for tax in line.taxes.all()} == {tax.pk for tax in defaults}:
                taken.append(line)
        return taken

    def save(self, *args, **kwargs):
        if self._state.adding and self.taxes_taken_under_id is None:
            # A new document's lines take their taxes under the party's position now; a copy says its source's.
            self.taxes_taken_under = position_for_defaults(self.tax_party())
        super().save(*args, **kwargs)

    def _stale_lines(self):
        """
        (the position now, the lines taken by default under the recorded one) when they differ, else None.
        Under no position a line stores its item's own taxes, which posting maps through whatever position
        the party has then, as it always did: only lines mapped through a position can be stale.
        """
        now = position_for_defaults(self.tax_party())
        if self.taxes_taken_under_id is None or (now.pk if now else None) == self.taxes_taken_under_id:
            return None
        return now, self.lines_taken_by_default()

    def note_taxes_taken(self):
        """Asked before a line of this document takes its default taxes: under the party's position now."""
        from apps.core.models import lock_rows

        with transaction.atomic():
            # Held, and read again: two lines added at once both asked what the other was changing.
            lock_rows(self)
            self._note_taxes_taken()

    def _note_taxes_taken(self):
        stale = self._stale_lines()
        now = position_for_defaults(self.tax_party())
        if stale and stale[1]:
            raise ValidationError(self._taken_under_another(now))
        if (now.pk if now else None) != self.taxes_taken_under_id:
            self.taxes_taken_under = now
            type(self)._base_manager.filter(pk=self.pk).update(taxes_taken_under=now)

    def _taken_under_another(self, now):
        def named(position):
            return f"fiscal position {position.name}" if position else "no fiscal position"

        return (f"{self.number or 'This draft'}'s lines took {self.tax_party()}'s taxes under "
                f"{named(self.taxes_taken_under)}, and {self.tax_party()} is now under {named(now)}: "
                "re-take the taxes (retake_taxes), check them, then go on.")

    def refuse_taxes_taken_under_another_position(self):
        """Asked as an invoice or bill posts: no line posts at taxes mapped under a position the party has left."""
        stale = self._stale_lines()
        if stale and stale[1]:
            raise ValidationError(self._taken_under_another(stale[0]))

    def retake_taxes(self):
        """Every line that took its taxes by default takes them again, under the party's position now."""
        from apps.core.models import lock_rows

        with transaction.atomic():
            lock_rows(self)
            return self._retake_taxes()

    def _retake_taxes(self):
        if getattr(self, "posted", False):
            raise ValidationError(f"{self.number} is posted; its taxes are what it posted.")
        now = position_for_defaults(self.tax_party())
        taken = self.lines_taken_by_default()
        self.taxes_taken_under = now
        type(self)._base_manager.filter(pk=self.pk).update(taxes_taken_under=now)
        for line in taken:
            line.taxes.set(line.default_taxes(under=now))
        return taken


class TaxedDocumentMixin(models.Model):
    """Totals for a document made of TaxedLineMixin lines."""

    class Meta:
        abstract = True

    def subtotal(self):
        return sum((line.net_amount() for line in self.lines.all()), Decimal("0"))

    def line_tax_amounts(self):
        """
        {line: [(tax, amount)]} for every line, under the company's tax
        rounding rule.

        Rounding per line and rounding per document differ by pennies —
        three lines of 33.33 at 20% give 20.01 one way and 20.00 the
        other — and which is correct is a jurisdiction's choice, not a
        preference. Getting it wrong fails a VAT return's reconciliation
        by an amount too small to find and too persistent to ignore.

        Under document rounding the difference is pushed back onto the
        largest line rather than left floating, so the document's tax
        still equals the sum of its lines' tax. Anything else leaves
        every downstream report — the ledger, revenue by item, the
        statement — disagreeing with the invoice by a cent.
        """
        lines = list(self.lines.all())
        if Company.get().tax_rounding != "document":
            return {line: line.tax_amounts() for line in lines}

        # A line bound to what was posted is not re-rounded with the rest:
        # re-allocating its pennies is recomputing a fact.
        fixed = {line: line.fixed_tax_amounts() for line in lines}
        lines = [line for line in lines if fixed[line] is None]

        # Group by the exact set of taxes that applies, because compound
        # and price-included taxes depend on what else is on the line.
        groups = defaultdict(list)
        for line in lines:
            taxes = tuple(sorted(line.effective_taxes(), key=lambda tax: (tax.sequence, tax.code)))
            groups[taxes].append(line)

        amounts = {line: [] for line in lines}
        for taxes, group in groups.items():
            if not taxes:
                continue
            refuse_included(taxes)
            net = sum((line.net_amount() for line in group), Decimal("0"))
            quantity = sum((line.quantity for line in group), Decimal("0"))
            _, totals, _ = compute_taxes(list(taxes), net, quantity)
            biggest = max(group, key=lambda line: (line.net_amount(), line.pk or 0))
            for tax, target in totals:
                allocated = Decimal("0")
                for line in group:
                    if line is biggest:
                        continue
                    share = (line.net_amount() / net) if net else Decimal("0")
                    part = round_money(target * share)
                    allocated += part
                    amounts[line].append((tax, part))
                amounts[biggest].append((tax, target - allocated))
        amounts.update({line: bound for line, bound in fixed.items() if bound is not None})
        return amounts

    def tax_total(self):
        # Tax the company pays itself under reverse charge is not part of
        # what the other party is owed.
        return sum(
            (amount for amounts in self.line_tax_amounts().values() for tax, amount in amounts
             if not tax.reverse_charge),
            Decimal("0"),
        )

    def total(self):
        return self.subtotal() + self.tax_total()

    def worth_within(self, limit):
        """
        What the document can still come to: its total, less each line's part beyond
        `limit(line)` (what a line closed short will never bill), at that line's own share
        of the tax the total counts.
        """
        worth = self.total()
        for line, amounts in self.line_tax_amounts().items():
            short = line.quantity - limit(line)
            if short > 0 and line.quantity:
                gross = line.net_amount() + sum(
                    (amount for tax, amount in amounts if not tax.reverse_charge), Decimal("0"))
                worth -= round_money(gross * short / line.quantity)
        return worth

    def tax_breakdown(self):
        """{tax: amount} across all lines, for invoice summary lines."""
        totals = defaultdict(Decimal)
        for amounts in self.line_tax_amounts().values():
            for tax, amount in amounts:
                totals[tax] += amount
        return dict(totals)


def tax_in_parts(charged, part, before, whole, taken, held=None, key=lambda tax: tax.pk):
    """
    [(tax, amount)] of the tax `charged` ([(tax, amount)]) on `whole` that a part worth `part` of it gives back,
    once parts worth `before` have given back `taken` ({key(tax): amount}, a tax's pk unless `key` says
    otherwise). Each tax: what the parts so far, this one with them, carry in proportion, rounded once, less
    what they took (total first, divide last), between nothing and what is left of it. The last part takes
    exactly what is left. A tax taken in parts is the same arithmetic: a reverse-charge payment voucher, by head
    (gst.reverse_charge, O677).

    Rounded part by part, each rounding half up on its own, two parts that each rounded up gave back 90.36 of
    90.35 charged, and the last was left less than nothing: an advance's last invoice, or a line's last claim,
    could not post (O676).

    `held`: the part is a gross with its tax inside it (a drawdown), and `held` is the net still held. Its tax
    then also stays within it, so its net is not below nothing, and leaves no more than `held` to take off the
    net: two taxes each stepping a paisa on a drawdown of 0.01 took 0.02 of tax from it. The difference is moved
    on the last tax first; there is always room, as a part short of the last is less than what is left.
    """
    left = [(tax, amount - taken.get(key(tax), Decimal("0"))) for tax, amount in charged]
    if part >= whole - before:
        return left
    shares = [[tax, min(max(round_money(amount * (before + part) / whole) - taken.get(key(tax), Decimal("0")),
                            Decimal("0")), room)]
              for (tax, amount), (_, room) in zip(charged, left)]
    if held is not None:
        low, high = max(part - held, Decimal("0")), part
        total = sum((share for _, share in shares), Decimal("0"))
        for share, (_, room) in zip(reversed(shares), reversed(left)):
            if total > high:
                step = min(total - high, share[1])
            elif total < low:
                step = -min(low - total, room - share[1])
            else:
                break
            share[1] -= step
            total -= step
    return [(tax, share) for tax, share in shares]


class PostedLineMixin(models.Model):
    """
    A line of a document that posts to the ledger: an invoice line, a
    bill line.

    What such a line bore in tax is a fact once it posts, recorded in its
    `recorded_taxes` and never recomputed. Recomputing it reads today's
    configuration: the party moved state, took an export position, or
    GST was switched on, and a posted invoice would quietly show taxes it
    never charged, disagreeing with its own journal entry and with the
    return it was filed in.

    A correcting line (a credit note's, a debit note's) is bound to the
    line it corrects: the same taxes, in proportion to how much of the
    line's value it gives back, the last of it taking whatever is left so
    that what is reversed never differs from what was charged by a penny.
    "The last of it" is measured in value, not quantity: a price
    adjustment credits every unit at a fraction of the price, and by
    quantity would reverse the whole tax.
    Before this, a credit note re-derived its taxes from the party as it
    stood, so a customer who moved state between invoice and credit note
    had central and state tax charged and integrated tax reversed.
    """

    hsn_code = models.CharField(
        max_length=8, blank=True, editable=False,
        help_text="HSN or SAC as it stood when the line posted — the code "
                  "its return reports, whatever the item says later.",
    )

    posted_net = models.DecimalField(
        max_digits=18, decimal_places=2, null=True, blank=True, editable=False,
        help_text="The line's amount before tax when it posted. With the taxes "
                  "it recorded, what reports sum instead of working every line "
                  "out again.",
    )

    class Meta:
        abstract = True

    def document(self):
        raise NotImplementedError

    def corrected_line(self):
        """The line this one corrects, on a credit or debit note."""
        return None

    def corrections(self):
        """Posted lines correcting this one."""
        raise NotImplementedError

    def current_hsn(self):
        corrected = self.corrected_line()
        if corrected is not None and corrected.document().taxes_recorded:
            return corrected.hsn_code
        if getattr(self, "item_id", None):
            return self.item.hsn_code
        if getattr(self, "charge_id", None):
            return self.charge.hsn_code
        return ""

    def fixed_tax_amounts(self):
        if self.document().taxes_recorded:
            return [(row.tax, row.amount) for row in self.recorded_taxes.all()]
        original = self.corrected_line()
        if original is None or not original.document().taxes_recorded:
            return None
        others = [line for line in original.corrections() if line.pk != self.pk]
        taken = defaultdict(Decimal)
        for line in others:
            for tax, amount in line.tax_amounts():
                taken[tax.pk] += amount
        return tax_in_parts([(row.tax, row.amount) for row in original.recorded_taxes.all()], self.net_amount(),
                            sum((line.net_amount() for line in others), Decimal("0")), original.net_amount(), taken)


class RecordedLineTax(models.Model):
    """
    One tax as a posted line bore it: the rate and the return column
    frozen with it, because a rate is changed by notification and a
    column by whoever edits the tax next.
    """

    tax = models.ForeignKey(Tax, on_delete=models.PROTECT, related_name="+")
    rate = models.DecimalField(max_digits=9, decimal_places=4)
    gst_head = models.CharField(max_length=8, blank=True)
    reverse_charge = models.BooleanField(
        default=False, help_text="Paid by the company, not charged by the vendor, as the tax stood.")
    taxable = models.DecimalField(
        max_digits=18, decimal_places=2,
        help_text="The line's net amount the tax was charged on, in the "
                  "document's currency.",
    )
    amount = models.DecimalField(max_digits=18, decimal_places=2)

    class Meta:
        abstract = True
        ordering = ["id"]
        constraints = [
            models.CheckConstraint(
                check=models.Q(amount__gte=0, taxable__gte=0),
                name="%(app_label)s_%(class)s_not_negative",
            ),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError(
                "What a posted line bore in tax is a fact. Correct it with a "
                "credit or debit note."
            )
        super().save(*args, **kwargs)


def refuse_switched_off_settings(document):
    """
    A fiscal position or charge type switched off is used by no new document (O283); each flag was a
    filter on a screen and nothing more. Asked as the document posts, of what it names then.
    """
    profile = getattr(document.tax_party(), "tax_profile", None)
    position = getattr(profile, "fiscal_position", None) if profile is not None else None
    if position is not None and not position.is_active:
        raise ValidationError(
            f"{document.tax_party()}'s fiscal position {position} is switched off, so there is no saying which "
            "taxes replace which. Give the party a position in use, or switch it on again.")
    for line in document.lines.all():
        charge = getattr(line, "charge", None) if line.is_charge() else None
        if charge is not None and not charge.is_active:
            raise ValidationError(f"Charge {charge.code} is switched off; a new document does not bill it.")


class PostedTaxDocumentMixin(models.Model):
    """
    The tax facts a document freezes when it posts: each line's taxes,
    and the party's registration and state as they stood.

    A correcting note takes its original's registration and state, not
    the party's current ones: under GST a credit note is reported
    against the invoice it corrects, and a customer's re-registration
    does not move an old sale.
    """

    taxes_recorded = models.BooleanField(
        default=False, editable=False,
        help_text="Set when posting wrote down what each line bore. A "
                  "document posted before that existed computes, as it "
                  "always did.",
    )
    party_gstin = models.CharField(max_length=15, blank=True, editable=False)
    party_registration = models.CharField(
        max_length=16, blank=True, editable=False,
        help_text="Regular, SEZ, overseas… as it stood: which table of a "
                  "return the document is filed in.",
    )
    place_of_supply = models.CharField(max_length=2, blank=True, editable=False)
    reported_in = models.CharField(
        max_length=7, blank=True, editable=False,
        help_text="YYYY-MM: the month whose GST return reports it, kept when it posted (O727). Its own date's "
                  "month; for a bill received after that month's GSTR-3B was filed, the month it was posted in. "
                  "Blank on one posted before this was kept, or that no return reports.")

    # The field its return month is read from, and whether it may be posted late into a later month's
    # return when its own is filed: a supplier's bill may (its date is the supplier's); a sale may not.
    return_date_field = None
    posts_late = False

    class Meta:
        abstract = True

    def tax_party(self):
        raise NotImplementedError

    def outside_the_returns(self):
        """
        Reported in no GST return, as returns._invoices and _bills leave it out: an opening balance, a
        down payment or prepayment, and the plain note on one (a note with its own GST on an old supply is in).
        """
        if any(getattr(self, flag, False) for flag in ("is_opening_balance", "is_down_payment", "is_prepayment")):
            return True
        original = self.corrected_document()
        if original is None:
            return False
        if getattr(original, "is_down_payment", False) or getattr(original, "is_prepayment", False):
            return True
        return original.is_opening_balance and not getattr(self, "corrects_old_supply", False)

    def month_reported_in(self, late=False):
        """
        The month whose return reports this document, refusing one whose own month's return is filed (O727).
        A sale dated in a month whose GSTR-1 or GSTR-3B is filed is refused: the return filed would never
        carry it. A bill dated in a month whose GSTR-3B is filed is refused too, unless posted `late`: then
        it is reported, and its credit claimed, in this month's return, the dated correction path for a
        supplier's invoice received after its month closed. `late` on a bill whose month is open changes
        nothing: it is reported in its own month.
        """
        from django.utils import timezone

        from apps.core.models import to_date

        from .gst import GstReturnFiled

        day = to_date(getattr(self, self.return_date_field))
        own = f"{day:%Y-%m}"
        names = ("gstr3b",) if self.posts_late else ("gstr1", "gstr3b")
        filed = GstReturnFiled.objects.filter(return_name__in=names, period=own).order_by("return_name").first()
        if filed is None:
            return own
        refused = (f"{self} is dated {day:%d-%m-%Y}, in {filed}, filed on {filed.filed_on:%d-%m-%Y}: a document "
                   "is not posted into a return already filed.")
        if not self.posts_late:
            raise ValidationError(f"{refused} Date it in a month whose returns are open, or correct the month "
                                  "in a later return.")
        now = f"{timezone.localdate():%Y-%m}"
        if not late:
            raise ValidationError(f"{refused} A supplier's invoice received after its month's return was filed "
                                  f"is posted as late: it is reported, and its credit claimed, in {now}.")
        if GstReturnFiled.objects.filter(return_name="gstr3b", period=now).exists():
            raise ValidationError(f"{refused} GSTR-3B {now} is filed as well: there is no open month to report "
                                  "it in.")
        return now

    def month_to_report_in(self, late=False):
        """
        month_reported_in() for a document a return reports, '' for one none does (GST off, or
        outside_the_returns). Asked by post() before the document takes its number, and again by
        record_taxes(): a refusal names the draft as it stands, not a number it never gets (gst1).
        """
        from .gst import GstSettings

        if GstSettings.active() is None or self.outside_the_returns():
            return ""
        return self.month_reported_in(late)

    def corrected_document(self):
        return None

    def place_for(self, profile):
        """Where the supply is (gst.place_of_supply): a sale that moves goods says; else the party's state."""
        return profile.place_of_supply()

    def hold_lines_for_their_taxes(self):
        """
        Hold the lines record_taxes() will write, before the entry posts (O445). Posting an entry takes
        its accounting period, which the lock order puts last; record_taxes() then wrote each line, a row
        ranked before the period, so every posting into a period that already stood took its lines out
        of order. A period made in the same transaction hid it (a row a transaction made is held, not
        ranked). Every document that posts and records taxes calls this before its entry.

        Its own lines only, the rows record_taxes() writes: a customer return posts its credit notes
        after the stock came back, and holding the invoice lines a note corrects there took them after
        the shelf. A bill holds the lines its note debits as well, in its own call (Bill.post).
        """
        from apps.core.models import lock_rows

        lines = list(self.lines.all())
        if lines:
            lock_rows(*lines, refresh=False)
        return lines

    def record_taxes(self, late=False):
        """
        Write down what every line bore, and the month whose return reports it (month_reported_in; `late`
        for a bill received after its month's return was filed). Called last in posting, after the
        journal entry is built from the same figures: a posting that fails
        before this point leaves nothing that claims to be recorded. Its
        lines are held before that entry posts (hold_lines_for_their_taxes).
        """
        from .gst import GstSettings

        under_gst = GstSettings.active() is not None
        # The month its return reports it, asked first: a document dated in a filed return is refused (O727).
        reported_in = self.month_to_report_in(late)
        original = self.corrected_document()
        if original is not None and original.taxes_recorded:
            self.party_gstin = original.party_gstin
            self.party_registration = original.party_registration
            self.place_of_supply = original.place_of_supply
        else:
            profile = getattr(self.tax_party(), "tax_profile", None)
            self.party_gstin = profile.gstin if profile else ""
            self.party_registration = profile.gst_registration if profile else ""
            # The place its lines were taxed at: one rule for both.
            self.place_of_supply = (self.place_for(profile) or "") if profile else ""

        # In key order: each line's write below holds its row, and the lines come back in whatever order
        # the database keeps them; one edited earlier in the transaction came last (sales.invoiceline 1
        # locked after 13), against the lock order.
        if original is None:
            refuse_switched_off_settings(self)
        for line, amounts in sorted(self.line_tax_amounts().items(), key=lambda pair: pair[0].pk):
            for tax, amount in amounts:
                if original is None and not tax.is_active:
                    # A note bears what its original bore; anything else is new (O283).
                    raise ValidationError(
                        f"Tax {tax.code} is switched off; a new document is not taxed at it. Take it off "
                        f"{line.label()}, or switch it on again.")
                if under_gst and not tax.gst_head:
                    raise ValidationError(
                        f"Tax {tax.code} has no GST head, so no return can say "
                        "which column it belongs in. Set it before posting."
                    )
                line.recorded_taxes.create(
                    tax=tax, rate=tax.rate, gst_head=tax.gst_head, reverse_charge=tax.reverse_charge,
                    taxable=line.net_amount(), amount=amount,
                )
            line.hsn_code = line.current_hsn()
            line.posted_net = line.net_amount()
            type(line).objects.filter(pk=line.pk).update(
                hsn_code=line.hsn_code, posted_net=line.posted_net)
        self.taxes_recorded = True
        self.reported_in = reported_in
        type(self).objects.filter(pk=self.pk).update(reported_in=reported_in)


class SettlementDiscountTaken(models.Model):
    """
    One discount for paying early taken on an invoice or a bill: on the payment that earned it, or by
    date or forced with none named. A row each (O250), as a write-off is: the document kept a single
    discount, so a second payment inside the discount days earned nothing, and 490 + 490 paid by the
    10th on 1,000 at 2/10 left 10.00 owing that no one owed. Each keeps its own day, entry and
    withdrawal, because a returned payment takes back its own discount and no other. The document's
    settlement_discount_amount and settlement_discount_withdrawn are their totals, kept as each is
    written (settlement.take_settlement_discount, settlement.withdraw_discount).
    """

    payment = models.ForeignKey(
        Payment, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False,
        help_text="The payment that earned it; blank for one taken by date or forced, or taken before "
                  "each payment's discount was kept.")
    date = models.DateField(editable=False)
    amount = models.DecimalField(max_digits=18, decimal_places=2, editable=False)
    journal_entry = models.ForeignKey(JournalEntry, on_delete=models.PROTECT, related_name="+", editable=False)
    withdrawn_amount = models.DecimalField(
        max_digits=18, decimal_places=2, default=Decimal("0"), editable=False,
        help_text="What was taken back of it when a payment that settled the document was returned.")
    withdrawal_entry = models.ForeignKey(
        JournalEntry, null=True, blank=True, on_delete=models.PROTECT, related_name="+", editable=False)
    undone_amount = models.DecimalField(
        max_digits=18, decimal_places=2, default=Decimal("0"), editable=False,
        help_text="What credit or debit notes undid of it, on the account it was booked to, newest discount "
                  "first (settlement.undo_discounts, O600).")

    class Meta:
        abstract = True
        ordering = ["date", "id"]
        constraints = [
            models.CheckConstraint(
                check=models.Q(amount__gt=0, withdrawn_amount__gte=0, undone_amount__gte=0,
                               amount__gte=models.F("withdrawn_amount") + models.F("undone_amount")),
                name="%(app_label)s_%(class)s_amounts",
            ),
        ]

    # Written after it is taken, the rest kept as taken (core's kept_as_made, O639): its withdrawal, once
    # (settlement.withdraw_unearned withdraws each discount once), and what notes undid of it.
    WRITTEN_AFTER = ("withdrawn_amount", "withdrawal_entry", "undone_amount")
    WRITTEN_AGAIN = {"undone_amount": "settlement.undo_discounts(): each credit or debit note adds what it undid"}
    CORRECTED_BY = "withdrawn"

    def standing(self):
        """
        What of it was not taken back: what its payment earned and keeps, which the next payment's earning
        counts (discount_earned_by). What a note undid with the goods it gave back is not earned again.
        """
        return self.amount - self.withdrawn_amount

    def on_the_books(self):
        """What of it the books still hold: not withdrawn, and not undone by a note (O600)."""
        return self.amount - self.withdrawn_amount - self.undone_amount

