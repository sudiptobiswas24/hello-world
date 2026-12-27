"""
Pending orders: every open line of a confirmed order, with what was ordered, delivered and invoiced, what is still
due and how many days late it is, its customer and its rep. Asked with filters (customer, rep, item, late only)
and read on the screen or downloaded as a workbook.

Open is quantity_open(): a line met within its tolerance, closed short, or a charge owes nothing and is not
listed. Due on is the line's promised date, else its order's date ("wanted now"). Days late count from that day
to the day asked (today in the plant, unless ?as_of= says otherwise), and are 0 until it has passed.

As of a past day (O838) the report is that day's: orders placed after it are left out, what was delivered and
invoiced counts only the deliveries, returns, invoices and credit notes dated on or before it, and a line closed
short after it was still open then. What it cannot replay is a line's quantity edited since, or an order cancelled
since (cancelling is refused once anything shipped, so such an order is left out with nothing delivered on it).

The figures are read once for every line (O837): the lines with their deliveries and invoices prefetched, not
three queries a line.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Prefetch
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import viewsets
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.core import xlsx
from apps.core.api import flag
from apps.core.models import to_date
from apps.core.permissions import RequiredPermission
from apps.core.scoping import scoped

from .models import DeliveryLine, InvoiceLine, OrderStatus, SalesOrderLine


def _net(rows, quantity, dated, backwards, as_of):
    """The posted rows dated on or before `as_of`, the ones that take back counted against the rest."""
    return sum(((-quantity(row) if backwards(row) else quantity(row)) for row in rows
                if dated(row) is not None and dated(row) <= as_of), Decimal("0"))


def pending_order_lines(user, as_of=None, customer=None, rep=None, item=None, late_only=False):
    """The open lines `user` may read on `as_of`, oldest due first: one dict each, quantities in the line's unit."""
    today = timezone.localdate()
    as_of = as_of or today
    lines = (SalesOrderLine.objects.filter(order__status=OrderStatus.CONFIRMED, item__isnull=False,
                                           order__order_date__lte=as_of)
             # The customer's profile too: a line naming no tolerance takes the customer's (tolerances()).
             .select_related("order", "order__customer__customer_profile", "order__sales_rep", "item", "uom")
             .prefetch_related(
                 Prefetch("delivery_lines", queryset=DeliveryLine.objects.filter(delivery__posted=True)
                          .select_related("delivery")),
                 Prefetch("invoice_lines", queryset=InvoiceLine.objects.filter(invoice__posted=True)
                          .select_related("invoice"))))
    if as_of >= today:
        lines = lines.filter(closed_short_at__isnull=True)
    lines = scoped(lines, user, path="order__customer")
    if customer:
        lines = lines.filter(order__customer_id=customer)
    if rep:
        lines = lines.filter(order__sales_rep_id=rep)
    if item:
        lines = lines.filter(item_id=item)
    rows = []
    for line in lines.order_by("pk"):
        if line.closed_short_at is not None and to_date(line.closed_short_at) <= as_of:
            continue
        delivered = _net(line.delivery_lines.all(), lambda row: row.quantity_shipped,
                         lambda row: row.delivery.delivery_date, lambda row: row.delivery.reverses_id is not None,
                         as_of)
        invoiced = _net(line.invoice_lines.all(), lambda row: row.quantity,
                        lambda row: row.invoice.invoice_date, lambda row: row.invoice.credits_id is not None, as_of)
        # quantity_open() at that day: met within its tolerance owes nothing (the rule both sides share, O834).
        due = Decimal("0") if line.is_met(delivered) else max(line.quantity - delivered, Decimal("0"))
        if due <= 0:
            continue
        due_on = line.delivery_date or line.order.order_date
        late = max((as_of - due_on).days, 0)
        if late_only and not late:
            continue
        rep_party = line.order.sales_rep
        rows.append({
            "id": line.pk, "order": line.order_id, "order_number": line.order.number,
            "order_date": line.order.order_date,
            "customer": line.order.customer_id, "customer_name": line.order.customer.name,
            "rep": rep_party.pk if rep_party else None, "rep_name": rep_party.name if rep_party else "",
            "item": line.label(), "unit": line.uom.code if line.uom_id else "",
            "ordered": _places(line.quantity), "delivered": _places(delivered),
            "invoiced": _places(invoiced), "due": _places(due), "due_on": due_on, "days_late": late,
        })
    rows.sort(key=lambda row: (row["due_on"], row["order_number"] or "", row["id"]))
    return rows


def _places(quantity):
    """At the four places a line's quantity is kept: a sum reads 400 on SQLite and 400.0000 on PostgreSQL."""
    return Decimal(quantity).quantize(Decimal("0.0001")) + 0


HEADINGS = ["Order", "Order date", "Customer", "Rep", "Item", "Unit", "Ordered", "Delivered", "Invoiced", "Due",
            "Due on", "Days late"]


def workbook_rows(rows, as_of):
    """
    Through the shared writer (O839): a date is a date, and each quantity at its own places, so 1,000 kg reads
    1,000 and 12.3456 its four places, not every figure in the money style.
    """
    def shown(quantity):
        return quantity.normalize() + 0

    return [[xlsx.Bold(f"Pending orders as of {as_of:%d-%m-%Y}")], [xlsx.Bold(h) for h in HEADINGS]] + [
        [row["order_number"], row["order_date"], row["customer_name"], row["rep_name"], row["item"], row["unit"],
         shown(row["ordered"]), shown(row["delivered"]), shown(row["invoiced"]), shown(row["due"]), row["due_on"],
         row["days_late"]]
        for row in rows]


def _day(value, name):
    if not value:
        return None
    day = parse_date(str(value))
    if day is None:
        raise DRFValidationError({name: ["Give a date as YYYY-MM-DD."]})
    return day


def _id(value, name):
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise DRFValidationError({name: ["Give its number."]})


class PendingOrdersViewSet(viewsets.ViewSet):
    """GET /api/sales/pending-orders/?customer=&rep=&item=&late=true&as_of=, and &download=xlsx for the workbook."""

    permission_classes = [IsAuthenticated, RequiredPermission]
    required_permission = "sales.view_salesorder"

    def list(self, request):
        params = request.query_params
        as_of = _day(params.get("as_of"), "as_of") or timezone.localdate()
        try:
            rows = pending_order_lines(request.user, as_of=as_of, customer=_id(params.get("customer"), "customer"),
                                       rep=_id(params.get("rep"), "rep"), item=_id(params.get("item"), "item"),
                                       late_only=flag(params, "late", False))
        except ValidationError as exc:
            raise DRFValidationError(exc.messages)
        if params.get("download") == "xlsx":
            return xlsx.response(f"pending-orders-{as_of:%Y%m%d}", [xlsx.Sheet(
                "Pending orders", workbook_rows(rows, as_of), widths=[14, 11, 28, 18, 30, 8, 12, 12, 12, 12, 11, 9],
                header=2, filters=True)])
        return Response(rows)
