"""
Pending orders: every open line of a confirmed order, with what was ordered, delivered and invoiced, what is still
due and how many days late it is, its customer and its rep. Asked with filters (customer, rep, item, late only)
and read on the screen or downloaded as a workbook.

Open is quantity_open(): a line met within its tolerance, closed short, or a charge owes nothing and is not
listed. Due on is the line's promised date, else its order's date ("wanted now"). Days late count from that day
to the day asked (today in the plant, unless ?as_of= says otherwise), and are 0 until it has passed.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import viewsets
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.accounting import xlsx
from apps.core.api import flag
from apps.core.permissions import RequiredPermission
from apps.core.scoping import scoped

from .models import OrderStatus, SalesOrderLine


def pending_order_lines(user, as_of=None, customer=None, rep=None, item=None, late_only=False):
    """The open lines `user` may read, oldest due first: one dict each, quantities in the line's unit."""
    as_of = as_of or timezone.localdate()
    lines = (SalesOrderLine.objects.filter(order__status=OrderStatus.CONFIRMED, item__isnull=False,
                                           closed_short_at__isnull=True)
             .select_related("order", "order__customer", "order__sales_rep", "item", "uom"))
    lines = scoped(lines, user, path="order__customer")
    if customer:
        lines = lines.filter(order__customer_id=customer)
    if rep:
        lines = lines.filter(order__sales_rep_id=rep)
    if item:
        lines = lines.filter(item_id=item)
    rows = []
    for line in lines:
        due = line.quantity_open()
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
            "ordered": _places(line.quantity), "delivered": _places(line.quantity_shipped()),
            "invoiced": _places(line.quantity_invoiced()), "due": _places(due), "due_on": due_on, "days_late": late,
        })
    rows.sort(key=lambda row: (row["due_on"], row["order_number"] or "", row["id"]))
    return rows


def _places(quantity):
    """At the four places a line's quantity is kept: a sum reads 400 on SQLite and 400.0000 on PostgreSQL."""
    return Decimal(quantity).quantize(Decimal("0.0001")) + 0


HEADINGS = ["Order", "Order date", "Customer", "Rep", "Item", "Unit", "Ordered", "Delivered", "Invoiced", "Due",
            "Due on", "Days late"]


def workbook_rows(rows, as_of):
    return [[xlsx.Bold(f"Pending orders as of {as_of:%d-%m-%Y}")], [xlsx.Bold(h) for h in HEADINGS]] + [
        [row["order_number"], row["order_date"], row["customer_name"], row["rep_name"], row["item"], row["unit"],
         row["ordered"], row["delivered"], row["invoiced"], row["due"], row["due_on"], row["days_late"]]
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
            return xlsx.response(f"pending-orders-{as_of:%Y%m%d}.xlsx", "Pending orders", workbook_rows(rows, as_of),
                                 widths=[14, 11, 28, 18, 30, 8, 12, 12, 12, 12, 11, 9])
        return Response(rows)
