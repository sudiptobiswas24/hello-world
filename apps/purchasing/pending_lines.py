"""
Pending and overdue purchase order lines: every line of a confirmed order still owed by its vendor, with what was
ordered, received and billed, what is still to come, when it was due and how many days late it is, its vendor and
its buyer. Asked with filters (vendor, buyer, item, warehouse, late only) and read on the screen or downloaded as a
workbook. The mirror of sales' pending orders (apps/sales/pending_orders.py): one reading of "open" each side.

Open is quantity_open(): a line met within its receiving tolerance, closed short, or a charge owes nothing and is
not listed; a draft has not been placed with the vendor and a cancelled order owes nothing. Received is net of
returns and billed net of debit notes, each in the line's own unit. Due on is the line's expected date, else its
order's date (the vendor gave no day, so it is owed from the day it was ordered). Days late count from that day to
the day asked (the plant's today unless ?as_of= says otherwise), and are 0 until it has passed.
"""

from decimal import Decimal

from django.db.models import Prefetch
from django.utils import timezone
from django.utils.dateparse import parse_date
from rest_framework import viewsets
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.accounting import xlsx
from apps.core.api import flag
from apps.core.permissions import RequiredPermission

from .models import BillLine, GoodsReceiptLine, OrderStatus, PurchaseOrderLine, not_received_in_full


def pending_order_lines(as_of=None, vendor=None, buyer=None, item=None, warehouse=None, late_only=False):
    """The open lines of confirmed orders, oldest due first: one dict each, quantities in the line's unit."""
    as_of = as_of or timezone.localdate()
    lines = not_received_in_full(PurchaseOrderLine.objects.filter(order__status=OrderStatus.CONFIRMED)).select_related(
        "order", "order__vendor", "order__buyer", "item", "uom", "warehouse",
    ).prefetch_related(
        Prefetch("receipt_lines", queryset=GoodsReceiptLine.objects.select_related("receipt")),
        Prefetch("bill_lines", queryset=BillLine.objects.select_related("bill")),
    )
    if vendor:
        lines = lines.filter(order__vendor_id=vendor)
    if buyer:
        lines = lines.filter(order__buyer_id=buyer)
    if item:
        lines = lines.filter(item_id=item)
    if warehouse:
        lines = lines.filter(warehouse_id=warehouse)
    rows = []
    for line in lines:
        still = line.quantity_open()
        if still <= 0:
            continue
        order = line.order
        due_on = line.expected_date or order.order_date
        late = max((as_of - due_on).days, 0)
        if late_only and not late:
            continue
        rows.append({
            "id": line.pk, "order": order.pk, "order_number": order.number, "order_date": order.order_date,
            "vendor": order.vendor_id, "vendor_name": order.vendor.name,
            "buyer": order.buyer_id, "buyer_name": order.buyer.name if order.buyer_id else "",
            "item": line.label(), "unit": line.uom.code if line.uom_id else "",
            "warehouse": line.warehouse.code if line.warehouse_id else "",
            "ordered": _places(line.quantity), "received": _places(line.quantity_received()),
            "billed": _places(line.quantity_billed()), "open": _places(still),
            "due_on": due_on, "dated": line.expected_date is not None, "days_late": late,
        })
    rows.sort(key=lambda row: (row["due_on"], row["order_number"] or "", row["id"]))
    return rows


def _places(quantity):
    """At the four places a line's quantity is kept: a sum reads 400 on SQLite and 400.0000 on PostgreSQL."""
    return Decimal(quantity).quantize(Decimal("0.0001")) + 0


HEADINGS = ["Order", "Order date", "Vendor", "Buyer", "Item", "Unit", "Ordered", "Received", "Billed", "Open",
            "Due on", "Days late"]


def workbook_rows(rows, as_of):
    return [[xlsx.Bold(f"Pending order lines as of {as_of:%d-%m-%Y}")], [xlsx.Bold(h) for h in HEADINGS]] + [
        [row["order_number"], row["order_date"], row["vendor_name"], row["buyer_name"], row["item"], row["unit"],
         row["ordered"], row["received"], row["billed"], row["open"],
         # A line the vendor gave no day for is owed from its order's date: the workbook says which.
         row["due_on"] if row["dated"] else f"{row['due_on']:%d-%m-%Y} (ordered)", row["days_late"]]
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


class PendingOrderLinesViewSet(viewsets.ViewSet):
    """
    GET /api/purchasing/pending-order-lines/?vendor=&buyer=&item=&warehouse=&late=true&as_of=, and
    &download=xlsx for the workbook.
    """

    permission_classes = [IsAuthenticated, RequiredPermission]
    required_permission = "purchasing.view_purchaseorder"

    def list(self, request):
        params = request.query_params
        try:
            as_of = _day(params.get("as_of"), "as_of") or timezone.localdate()
        except ValueError:
            raise DRFValidationError({"as_of": ["Give a date as YYYY-MM-DD."]})
        rows = pending_order_lines(as_of=as_of, vendor=_id(params.get("vendor"), "vendor"),
                                   buyer=_id(params.get("buyer"), "buyer"), item=_id(params.get("item"), "item"),
                                   warehouse=_id(params.get("warehouse"), "warehouse"),
                                   late_only=flag(params, "late", False))
        if params.get("download") == "xlsx":
            return xlsx.response(f"pending-order-lines-{as_of:%Y%m%d}.xlsx", "Pending order lines",
                                 workbook_rows(rows, as_of), widths=[14, 11, 28, 18, 30, 8, 12, 12, 12, 12, 18, 9])
        return Response(rows)
