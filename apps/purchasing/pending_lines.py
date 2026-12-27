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

As of a past day (O838) the report is that day's: orders placed after it are left out, what was received and billed
counts only the receipts, returns, bills and debit notes dated on or before it, and a line closed short after it was
still open then. What it cannot replay is a line's quantity edited since, or an order cancelled since (cancelling is
refused once anything came, so such an order is left out with nothing received on it).

?warehouse= lists the lines that belong to it as every other reader counts them (Warehouse.named_or_defaulted,
O829): those naming it, and in the default receiving warehouse those naming none, which are received there.
"""

from decimal import Decimal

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
from apps.inventory.models import Warehouse

from .models import BillLine, GoodsReceiptLine, OrderStatus, PurchaseOrderLine, not_received_in_full


def _net(rows, quantity, dated, backwards, as_of):
    """The posted rows dated on or before `as_of`, the ones that take back counted against the rest."""
    return sum(((-quantity(row) if backwards(row) else quantity(row)) for row in rows
                if dated(row) is not None and dated(row) <= as_of), Decimal("0"))


def pending_order_lines(as_of=None, vendor=None, buyer=None, item=None, warehouse=None, late_only=False):
    """The open lines of confirmed orders on `as_of`, oldest due first: one dict each, in the line's unit."""
    today = timezone.localdate()
    as_of = as_of or today
    lines = PurchaseOrderLine.objects.filter(order__status=OrderStatus.CONFIRMED, charge__isnull=True,
                                             order__order_date__lte=as_of)
    if as_of >= today:
        # Narrowed by what stands now only when now is the day asked: a line received in full since was open then.
        lines = not_received_in_full(lines.filter(closed_short_at__isnull=True))
    lines = lines.select_related(
        "order", "order__vendor", "order__buyer", "item", "uom", "warehouse",
    ).prefetch_related(
        Prefetch("receipt_lines", queryset=GoodsReceiptLine.objects.filter(receipt__posted=True)
                 .select_related("receipt")),
        Prefetch("bill_lines", queryset=BillLine.objects.filter(bill__posted=True).select_related("bill")),
    )
    if vendor:
        lines = lines.filter(order__vendor_id=vendor)
    if buyer:
        lines = lines.filter(order__buyer_id=buyer)
    if item:
        lines = lines.filter(item_id=item)
    if warehouse:
        place = Warehouse.objects.filter(pk=warehouse).first()
        lines = lines.filter(Warehouse.named_or_defaulted(place)) if place is not None else lines.none()
    rows = []
    for line in lines.order_by("pk"):
        if line.closed_short_at is not None and to_date(line.closed_short_at) <= as_of:
            continue
        received = _net(line.receipt_lines.all(), lambda row: row.quantity_received,
                        lambda row: row.receipt.receipt_date, lambda row: row.receipt.reverses_id is not None, as_of)
        billed = _net(line.bill_lines.all(), lambda row: row.quantity, lambda row: row.bill.bill_date,
                      lambda row: row.bill.debits_id is not None, as_of)
        # quantity_open() at that day: met within its tolerance owes nothing (the rule both sides share, O834).
        still = Decimal("0") if line.is_met(received) else max(line.quantity - received, Decimal("0"))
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
            "ordered": _places(line.quantity), "received": _places(received),
            "billed": _places(billed), "open": _places(still),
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
    """
    Through the shared writer (O839): a date is a date, and each quantity at its own places, so 1,000 kg reads
    1,000 and 12.3456 its four places, not every figure in the money style.
    """
    def shown(quantity):
        return quantity.normalize() + 0

    return [[xlsx.Bold(f"Pending order lines as of {as_of:%d-%m-%Y}")], [xlsx.Bold(h) for h in HEADINGS]] + [
        [row["order_number"], row["order_date"], row["vendor_name"], row["buyer_name"], row["item"], row["unit"],
         shown(row["ordered"]), shown(row["received"]), shown(row["billed"]), shown(row["open"]),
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
            return xlsx.response(f"pending-order-lines-{as_of:%Y%m%d}", [xlsx.Sheet(
                "Pending order lines", workbook_rows(rows, as_of), widths=[14, 11, 28, 18, 30, 8, 12, 12, 12, 12, 18, 9],
                header=2, filters=True)])
        return Response(rows)
