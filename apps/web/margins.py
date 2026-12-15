"""
What was sold less what it cost, by customer, by product or by month, in the
base currency: the margin the promoter steers by, which the order's own
profitability (manufacturing/profitability.py) gave one order at a time.

**Revenue** is the revenue report's (sales.revenue_report): posted invoices
less credit notes, by invoice date, each line as its posting booked it.

**Cost** is what the books charged for what went out: each posted delivery's
stock movements, less what a customer return put back, by delivery date; and,
for a drop-ship, what the vendor's receipt booked to cost of sales
(GoodsReceiptLine.drop_ship_cost), by receipt date. Both are the ledger's own
figures, so over a period the columns add up to what these documents put in
the revenue and cost-of-sales accounts: the profit and loss's gross margin,
split.

Dated as the books date them, so a load shipped on the 31st and billed on the
1st puts its cost in one month and its revenue in the next, as the profit and
loss does. A charge billed (freight) is revenue with no cost of its own. A
drop-ship bill that differs from the receipt posts its difference where the
bill posts it, not to the sale.
"""

from collections import defaultdict
from decimal import Decimal

from django.db.models import Sum

from apps.accounting.models import round_money
from apps.core.models import Party, to_date

ZERO = Decimal("0")
GROUPINGS = ("customer", "item", "month")


def _shipped(date_from, date_to):
    """(customer id, item id, day, cost) for what posted deliveries and drop-ship receipts took out."""
    from apps.purchasing.models import GoodsReceiptLine
    from apps.sales.models import DeliveryAllocation

    shipped = DeliveryAllocation.objects.filter(line__delivery__posted=True)
    if date_from:
        shipped = shipped.filter(line__delivery__delivery_date__gte=date_from)
    if date_to:
        shipped = shipped.filter(line__delivery__delivery_date__lte=date_to)
    for row in shipped.order_by().values(
            "line__delivery__sales_order__customer", "line__order_line__item",
            "line__delivery__delivery_date").annotate(value=Sum("movement__value")):
        # Off the shelf is negative; put back by a return, positive. Taken from nothing, not negated: -0.00.
        yield (row["line__delivery__sales_order__customer"], row["line__order_line__item"],
               row["line__delivery__delivery_date"], ZERO - row["value"])

    dropped = GoodsReceiptLine.objects.filter(
        receipt__posted=True, order_line__order__drop_ship_for__isnull=False,
        order_line__item__track_inventory=True).select_related(
        "receipt", "order_line__item", "order_line__order__drop_ship_for")
    if date_from:
        dropped = dropped.filter(receipt__receipt_date__gte=date_from)
    if date_to:
        dropped = dropped.filter(receipt__receipt_date__lte=date_to)
    for line in dropped:
        sign = -1 if line.receipt.reverses_id else 1
        yield (line.order_line.order.drop_ship_for.customer_id, line.order_line.item_id,
               line.receipt.receipt_date, sign * line.drop_ship_cost())


def margin_report(date_from=None, date_to=None, group_by="customer"):
    """
    [{key, revenue, cost, margin, margin_percent}] by `group_by` (customer,
    item or month), the most revenue first, and the totals. The keys are the
    revenue report's, so a row reads the same on both.
    """
    from apps.inventory.models import Item
    from apps.sales.models import revenue_report

    if group_by not in GROUPINGS:
        raise ValueError(f"Unsupported grouping: {group_by}")
    date_from, date_to = to_date(date_from), to_date(date_to)
    revenue = {row["key"]: row["net"] for row in revenue_report(date_from, date_to, group_by=group_by)}

    costs = defaultdict(lambda: ZERO)
    rows = list(_shipped(date_from, date_to))
    if group_by == "customer":
        names = Party.objects.in_bulk({row[0] for row in rows})
        for customer, _, _, cost in rows:
            costs[str(names[customer])] += cost
    elif group_by == "item":
        names = Item.objects.in_bulk({row[1] for row in rows})
        for _, item, _, cost in rows:
            costs[str(names[item])] += cost
    else:
        for _, _, day, cost in rows:
            costs[day.strftime("%Y-%m")] += cost

    def figures(key, sold, cost):
        # At two places on every database: SQLite sums 400.00 and 0.00 as 400 and 0 (PostgreSQL keeps the scale).
        sold, cost = round_money(sold), round_money(cost)
        margin = sold - cost
        return {"key": key, "revenue": sold, "cost": cost, "margin": margin,
                "margin_percent": round_money(margin / sold * 100) + 0 if sold else None}  # + 0: never -0.00

    keys = set(revenue) | set(costs)
    report = [figures(key, revenue.get(key, ZERO), costs[key]) for key in keys]
    report.sort(key=lambda row: (-row["revenue"], row["key"]))
    return {"rows": report,
            "total": figures("Total", sum(revenue.values(), ZERO), sum(costs.values(), ZERO))}
