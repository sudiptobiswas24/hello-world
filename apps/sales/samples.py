"""
Sample orders (w2-sal, part 2; calc_w2-sal/part2_scenarios.py, SAMPLES).

An order marked as a sample is either free (sent for the customer to try: never invoiced) or billed (invoiced as
any order). Either way what the goods cost is a selling expense, not the cost of a sale: as its delivery posts,
the cost it booked to cost of sales is moved to the samples account named in the sales settings, Dr Samples /
Cr Cost of sales, line for line with what the delivery's own entry booked (read off that entry, not worked out
again), or for a drop-ship what the vendor's receipt booked to cost of sales for the goods (O845). A return of
sample goods takes the same back: Dr Cost of sales / Cr Samples. The entry is kept on the delivery
(samples_entry).

Fixed once anything has shipped or been invoiced on the order: the goods went out, and were costed, as one or
the other.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import models

ZERO = Decimal("0")


class SampleKind(models.TextChoices):
    FREE = "free", "A free sample: never invoiced"
    BILLED = "billed", "A billed sample: invoiced as any order"


def refuse_billing_a_free_sample(order, what="invoiced"):
    if order is not None and order.sample == SampleKind.FREE:
        raise ValidationError(f"{order} is a free sample: it is not {what}. Its cost is booked to samples as it "
                              "ships.")


def refuse_changing_the_kind(order, before):
    """SalesOrder.save asks it: free or billed, as it stood when anything shipped or was invoiced."""
    if before is None or before["sample"] == order.sample:
        return
    from .models import Delivery, Invoice

    if (Delivery.objects.filter(sales_order=order, posted=True).exists()
            or Invoice.objects.filter(sales_order=order, posted=True).exists()):
        raise ValidationError({"sample": [f"{order} has shipped or been invoiced as it was: whether it is a sample, "
                                          "and which kind, stands now."]})


def book_to_samples(delivery, is_return, booked=None):
    """
    Delivery.post asks it after its own entry: the cost of a sample's goods moved from cost of sales to samples.
    Returns the entry, or None where the order is no sample or nothing was costed.

    `booked` is {cost of sales account: amount} where the delivery's own entry did not book the cost: a drop-ship,
    whose vendor's receipt charged cost of sales (purchasing's _post_drop_ship, which passes what it booked for
    these goods). Read off the delivery's entry, a drop-shipped sample's cost stayed in cost of sales (O845).
    """
    from apps.accounting.models import JournalEntry, JournalLine

    from .sales_settings import SalesSettings

    order = delivery.sales_order
    if not order.sample:
        return None
    if booked is not None:
        booked = {account: amount for account, amount in booked.items() if amount}
    elif delivery.journal_entry_id is not None:
        booked = {}
        # The delivery's entry is cost of sales against inventory (post_inventory_entry, "out"): shipped, the cost
        # side is its debits; returned, its credits. Read off what it booked, never the item's accounts as they
        # stand now.
        for line in delivery.journal_entry.lines.select_related("account"):
            amount = line.credit if is_return else line.debit
            if amount:
                booked[line.account] = booked.get(line.account, ZERO) + amount
    if not booked:
        return None
    samples = SalesSettings.account("samples", f"{delivery.number} ships samples costing {sum(booked.values())}")
    memo = f"{'Sample goods returned' if is_return else 'Samples'}: {order} ({delivery.number})"
    entry = JournalEntry.objects.create(date=delivery.delivery_date, reference=delivery.number, memo=memo)
    for account, amount in booked.items():
        JournalLine.objects.create(entry=entry, account=samples, debit=ZERO if is_return else amount,
                                   credit=amount if is_return else ZERO, description=memo[:255])
        JournalLine.objects.create(entry=entry, account=account, debit=amount if is_return else ZERO,
                                   credit=ZERO if is_return else amount, description=memo[:255])
    entry.post()
    return entry
