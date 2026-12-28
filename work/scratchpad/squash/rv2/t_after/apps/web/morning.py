"""
The managing director's morning: one page of what the plant did yesterday and
where the money stands, read from the books and the floor's own records. The
panel's first missing item: the home page held to-do counts and no figure for
sales, cash, stock or production, and the morning mail sent counts only.

Every figure is one another screen already shows, and comes from the code that
screen asks, so the two cannot disagree: production is the daily production
report's, overdue is receivables by age, billed and the month's margin are the
revenue report's and the margin report's (margins.py), cash is the ledger.

It is the plant's: a login the rep scope limits to its own customers is not
given it (api.py), whatever rights it holds.
"""

import datetime
from collections import defaultdict
from decimal import Decimal

from django.db.models import Q, Sum
from django.utils import timezone

from apps.accounting.models import round_money
from apps.core.models import to_date

ZERO = Decimal("0")
THOUSANDTH = Decimal("0.001")
TOP = 10  # customers named in a list; the rest are in the total


def _kilograms(item, quantity, day, kg, per_kg):
    """`quantity` of `item`, in its stocking unit, in kilogrammes; None where nothing converts it."""
    from django.core.exceptions import ValidationError

    if kg is None:
        return None
    if item.pk not in per_kg:
        try:
            per_kg[item.pk] = item.unit_factor(kg, day)  # stocking units in one kilogramme
        except ValidationError:
            per_kg[item.pk] = None
    return quantity / per_kg[item.pk] if per_kg[item.pk] else None


def dispatch(day):
    """
    What left the plant on `day`: the loads (posted deliveries, not returns, not a vendor's
    drop-ship), their weight where each item converts to kilogrammes, the items that do not, and
    what was billed that day (invoices less credit notes, in the base currency).
    """
    from apps.manufacturing.daily import kilogramme
    from apps.sales.models import DeliveryLine, revenue_report

    lines = DeliveryLine.objects.filter(
        delivery__posted=True, delivery__reverses__isnull=True, delivery__is_drop_ship=False,
        delivery__delivery_date=day).select_related("order_line__item", "order_line__uom", "delivery")
    kg, per_kg = kilogramme(), {}
    weight, unweighed, loads = ZERO, set(), set()
    for line in lines:
        loads.add(line.delivery_id)
        item = line.order_line.item
        if item is None:
            continue
        stock = item.to_stock_quantity(line.quantity_shipped, line.order_line.uom)
        each = _kilograms(item, stock, day, kg, per_kg)
        if each is None:
            unweighed.add(str(item))
        else:
            weight += each
    billed = round_money(sum((row["net"] for row in revenue_report(day, day)), ZERO))  # two places on SQLite too
    return {"loads": len(loads), "kg": weight.quantize(THOUSANDTH), "unweighed": sorted(unweighed),
            "billed": billed}


def cash(day):
    """Each cash and bank account's balance at the close of `day`, in the base currency, and their total."""
    from apps.accounting.models import Account, JournalLine

    accounts = Account.objects.filter(holds_money=True, is_active=True).order_by("code")
    sums = {row["account"]: (row["debit"] or ZERO) - (row["credit"] or ZERO)
            for row in JournalLine.objects.filter(entry__posted=True, entry__date__lte=day, account__in=accounts)
            .values("account").annotate(debit=Sum("debit"), credit=Sum("credit"))}
    rows = [{"account": str(account), "balance": round_money(sums.get(account.pk, ZERO))} for account in accounts]
    return {"accounts": rows, "total": sum((row["balance"] for row in rows), ZERO)}


def collections(day):
    """Money received from customers on `day` and still standing (a bounced cheque voided is not), in base."""
    from apps.accounting.models import Payment, PaymentDirection

    received = Payment.objects.filter(posted=True, voided_entry__isnull=True, direction=PaymentDirection.RECEIPT,
                                      payment_date=day).select_related("journal_entry")
    standing = [payment for payment in received if not payment.is_voided()]
    return {"count": len(standing),
            "amount": sum((round_money(payment.amount * (payment.exchange_rate or 1)) for payment in standing),
                          ZERO)}


def overdue(day):
    """What customers owe past its due date at the close of `day`, by customer, the most first."""
    from apps.accounting.balances import OVERDUE
    from apps.sales.models import ar_aging

    report = ar_aging(as_of=day)
    owed, oldest = defaultdict(lambda: ZERO), defaultdict(int)
    for key in OVERDUE:
        for row in report[key]["invoices"]:
            customer = str(row["invoice"].customer)
            owed[customer] += row["amount_due"]
            oldest[customer] = max(oldest[customer], row["days_overdue"])
    customers = sorted(owed, key=lambda name: (-owed[name], name))
    return {"total": sum(owed.values(), ZERO), "customers": len(customers),
            "top": [{"customer": name, "amount": owed[name], "oldest_days": oldest[name]}
                    for name in customers[:TOP]]}


def late(day):
    """
    Order lines promised on or before `day` and still owed at its close: a line with no date of its own was
    wanted on its order's date. By customer, the most lines first.
    """
    from apps.sales.models import OrderStatus, SalesOrderLine

    lines = SalesOrderLine.objects.filter(
        order__status=OrderStatus.CONFIRMED, item__isnull=False, closed_short_at__isnull=True).filter(
        Q(delivery_date__lte=day) | Q(delivery_date__isnull=True, order__order_date__lte=day)).select_related(
        "order__customer", "item", "uom")
    count, earliest = defaultdict(int), {}
    for line in lines:
        if line.quantity_open() <= 0:
            continue
        customer = str(line.order.customer)
        promised = line.delivery_date or line.order.order_date
        count[customer] += 1
        earliest[customer] = min(earliest.get(customer, promised), promised)
    customers = sorted(count, key=lambda name: (-count[name], name))
    return {"lines": sum(count.values()), "customers": len(customers),
            "top": [{"customer": name, "lines": count[name], "since": earliest[name],
                     "days_late": (day - earliest[name]).days} for name in customers[:TOP]]}


def month_to_date(day):
    """The month's margin so far, to the close of `day`, and its customers, the most revenue first."""
    from .margins import margin_report

    report = margin_report(day.replace(day=1), day, group_by="customer")
    return {"from": day.replace(day=1), "total": report["total"], "customers": report["rows"][:TOP]}


def reads_management(user):
    """Whether `user` may read the plant's figures: holds the right, and no rep scope keeps it to its own."""
    from apps.core.scoping import visible_parties

    return user.has_perm("core.view_management") and visible_parties(user) is None


def management_pack(day=None):
    """Yesterday's, unless `day` is given: the figures, section by section."""
    from apps.manufacturing.daily import daily_production

    day = to_date(day) or timezone.localdate() - datetime.timedelta(days=1)
    return {"day": day, "dispatch": dispatch(day), "production": daily_production(day), "cash": cash(day),
            "collections": collections(day), "overdue": overdue(day), "late": late(day),
            "month": month_to_date(day)}


def mail_lines(pack):
    """The pack as the morning mail's lines: the figures, without the tables."""
    from apps.core.api import plain

    made = [row for row in pack["production"] if row["kg"] is not None]
    lines = [
        f"{pack['day']:%d %b %Y}, for the plant:",
        f"Dispatched: {pack['dispatch']['loads']} load(s), {plain(pack['dispatch']['kg'])} kg; "
        f"billed {pack['dispatch']['billed']}",
        "Made: " + ("; ".join(f"{row['name']} {plain(row['kg'])} kg" + (
            f", waste {row['waste_percent']}%" if row["waste_percent"] is not None else "") for row in made)
                    or "nothing weighed"),
        f"Cash and bank at the close: {pack['cash']['total']}",
        f"Collected: {pack['collections']['amount']} in {pack['collections']['count']} receipt(s)",
        f"Overdue from customers: {pack['overdue']['total']} across {pack['overdue']['customers']}",
        f"Order lines late: {pack['late']['lines']} for {pack['late']['customers']} customer(s)",
    ]
    total = pack["month"]["total"]
    lines.append(f"This month so far: sold {total['revenue']}, margin {total['margin']}"
                 + (f" ({total['margin_percent']}%)" if total["margin_percent"] is not None else ""))
    return lines
