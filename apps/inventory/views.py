"""
The API for stock.

Warehouses, items and raw movements were exposed. Adjustments, counts,
transfers, lots, bins and reservations were not — all of them built,
tested, and reachable only from a Python shell.

Posting, voiding, dispatching and cancelling are actions rather than
writable fields. A status somebody can PATCH is not a state machine, and
the models refuse those edits anyway; exposing them as fields would only
turn a considered refusal into a confusing one.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.generics import get_object_or_404
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated

from apps.core.permissions import ActionPermission, RequiredPermission
from rest_framework.response import Response

from apps.core.api import flag, record_or_404, takes_only
from apps.core.papers import PrintsItsPaper
from apps.core.audit import AuditableViewSetMixin

from .models import (
    AdjustmentReason,
    Item,
    ItemUnit,
    ItemAttribute,
    ItemAttributeValue,
    ItemTemplate,
    Lot,
    StockAdjustment,
    StockAdjustmentLine,
    StockCount,
    StockCountLine,
    StockMovement,
    StockReservation,
    StockTransfer,
    StockTransferLine,
    StorageBin,
    Warehouse,
    movement_summary,
    negative_stock,
    reconcile_to_ledger,
    slow_moving,
    stock_aging,
    stock_ledger,
    stock_valuation,
)
from .serializers import (
    sees_stock_value,
    AdjustmentReasonSerializer,
    ItemUnitSerializer,
    ItemAttributeSerializer,
    ItemAttributeValueSerializer,
    ItemSerializer,
    ItemTemplateSerializer,
    LotSerializer,
    StockAdjustmentLineSerializer,
    StockAdjustmentSerializer,
    StockCountLineSerializer,
    StockCountSerializer,
    StockMovementSerializer,
    StockReservationSerializer,
    StockTransferLineSerializer,
    StockTransferSerializer,
    StorageBinSerializer,
    WarehouseSerializer,
)
from .documents import render_transfer_pdf
from .tracking import expiring, traceability


def _scanned_at(value):
    """
    When a device says it made a scan: milliseconds since 1970 as a browser's clock gives them (Date.now()), sent
    with a scan made with no network (O683). None for a scan sent as it is made.
    """
    import datetime

    if value in (None, ""):
        return None
    try:
        milliseconds = int(value)
    except (TypeError, ValueError):
        raise DRFValidationError({"at": ["When the scan was made, in milliseconds since 1970."]}) from None
    try:
        return datetime.datetime.fromtimestamp(milliseconds / 1000, tz=datetime.timezone.utc)
    except (OverflowError, OSError, ValueError):
        raise DRFValidationError({"at": [f"{value} is no moment a scan was made."]}) from None


def _run(callable_, *args, **kwargs):
    """Let a model's refusal reach the caller as the sentence it wrote."""
    from apps.core.approvals import PolicyRefusal

    try:
        return callable_(*args, **kwargs)
    except PolicyRefusal:
        # Worded by the exception handler for whoever asked: a figure only to whoever may read it (g105).
        raise
    except DjangoValidationError as exc:
        raise DRFValidationError(exc.messages)


class ApprovedAboveALimitActions:
    """
    A stock adjustment or count's approval past the company's limit (adjustments.ApprovedAboveALimit, g105); what
    holds a draft up is its serializer's `approval`. Who may approve is the document's own check as well as this
    view's.
    """

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        takes_only(request.data, "note")
        document = self.get_object()
        _run(document.approve, by=request.user, note=request.data.get("note", ""))
        return Response(self.get_serializer(self.get_object()).data)


class WarehouseViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = Warehouse.objects.all()
    serializer_class = WarehouseSerializer
    filter_fields = ["is_active", "is_quarantine", "is_transit", "is_out_for_repair", "held_for"]
    extra_params = ["shelves"]
    search_fields = ["code", "name"]

    def get_queryset(self):
        # Every login reads the stores; whose material one holds (held_for) only one that may read
        # that customer (O129, the rep scope): a rep read another rep's customer off a store.
        from django.db.models import Exists, OuterRef

        from apps.core.models import Party
        from apps.core.scoping import scoped

        seen = scoped(Party.objects.filter(pk=OuterRef("held_for")), self.request.user)
        return super().get_queryset().annotate(held_for_seen=Exists(seen))

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        # ?held_for= asks whose material a store holds: answered only of a customer the login may read.
        if "held_for" in self.request.query_params:
            queryset = queryset.filter(held_for_seen=True)
        # ?shelves=true: only the shelves goods are picked or sent out from (Warehouse.shelves).
        if flag(self.request.query_params, "shelves", False):
            queryset = queryset.filter(pk__in=Warehouse.shelves().values("pk"))
        return queryset


class ItemUnitViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """Bales, cartons: a unit an item is also counted in, from another chain."""

    queryset = ItemUnit.objects.select_related("item", "uom")
    serializer_class = ItemUnitSerializer
    filter_fields = ["item", "uom"]


class ItemViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    search_fields = ["sku", "name", "hsn_code"]
    filter_fields = ["item_type", "is_active", "tracking"]
    extra_params = ("without_hsn",)  # ?without_hsn=true: the morning check's list
    ordering_fields = ["sku", "name"]

    queryset = Item.objects.all()
    serializer_class = ItemSerializer

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        if flag(self.request.query_params, "without_hsn", False):
            queryset = queryset.filter(hsn_code="")
        return queryset
    action_permission_map = {"set_standard_cost": "accounting.post_journalentry"}

    @action(detail=True, methods=["get"])
    def stock(self, request, pk=None):
        """Where this item is, and what it is worth (the worth to whoever may read it)."""
        item = self.get_object()
        report = stock_valuation(
            as_of=request.query_params.get("as_of"), item=item
        )
        return Response(_without_money(request, {
            "total_value": report["total_value"],
            "rows": [
                {
                    "warehouse": row["warehouse"].code,
                    "quantity": row["quantity"],
                    "value": row["value"],
                    "unit_cost": row["unit_cost"],
                }
                for row in report["rows"]
            ],
        }))

    @action(detail=True, methods=["get"])
    def ledger(self, request, pk=None):
        item = self.get_object()
        report = _run(
            stock_ledger, item,
            start=request.query_params.get("start"),
            end=request.query_params.get("end"),
        )
        return Response({
            "opening": report["opening"],
            "closing": report["closing"],
            "rows": [
                {
                    "date": row["date"],
                    "booked_on": row["booked_on"],
                    "type": row["type"],
                    "warehouse": row["warehouse"].code,
                    "lot": row["lot"].code if row["lot"] else None,
                    "bin": row["bin"].code if row["bin"] else None,
                    "quantity": row["quantity"],
                    "balance": row["balance"],
                    "reference": row["reference"],
                }
                for row in report["rows"]
            ],
        })

    @action(detail=True, methods=["post"])
    def set_standard_cost(self, request, pk=None):
        """
        Changing a standard revalues the stock on hand, which is a
        posting — so it is an action and not a writable field.
        """
        takes_only(request.data, "on_date", "reason", "standard_cost")
        item = self.get_object()
        amount = request.data.get("standard_cost")
        if amount is None:
            raise DRFValidationError("standard_cost is required.")
        reason_id = request.data.get("reason")
        reason = get_object_or_404(AdjustmentReason, pk=reason_id) if reason_id else None
        from .models import set_standard_cost

        raised = _run(
            set_standard_cost, item, amount,
            on_date=request.data.get("on_date"), reason=reason,
        )
        return Response({
            "item": self.get_serializer(item).data,
            "revaluations": [adjustment.number for adjustment in raised],
        })


class StockMovementViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Read only. A movement is what a posted document did; one written
    here was stock out of nothing, at any cost, with no ledger entry and
    none of the rules a receipt or an adjustment asks.
    """
    search_fields = ["item__sku", "item__name", "lot__code", "reference"]
    filter_fields = ["item", "warehouse", "movement_type", "lot"]
    date_field = "occurred_at"
    ordering_fields = ["occurred_at"]

    queryset = StockMovement.objects.select_related("item", "warehouse", "lot", "bin")
    serializer_class = StockMovementSerializer


class LotViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    search_fields = ["code", "item__sku", "item__name", "supplier_reference"]
    filter_fields = ["item", "is_active"]
    ordering_fields = ["code", "expires_on"]

    queryset = Lot.objects.select_related("item")
    serializer_class = LotSerializer

    @action(detail=True, methods=["get"])
    def trail(self, request, pk=None):
        """Everywhere this batch has been — the question a recall asks."""
        lot = self.get_object()
        return Response([
            {
                "date": row["occurred_at"],
                "warehouse": row["warehouse"].code,
                "type": row["type"],
                "quantity": row["quantity"],
                "reference": row["reference"],
            }
            for row in traceability(lot)
        ])

    @action(detail=False, methods=["get"])
    def expiring(self, request):
        before = request.query_params.get("before")
        if not before:
            raise DRFValidationError("before is required, as a date.")
        from .tracking import held_because, one_question

        # Held lots stay listed, each saying why in the gate's words (O207, review F7).
        with one_question():
            return Response([
                {
                    "lot": row["lot"].code,
                    "item": row["item"].sku,
                    "quantity": row["quantity"],
                    "expires_on": row["expires_on"],
                    "expired": row["expired"],
                    "held_because": held_because(row["lot"]),
                }
                for row in _run(expiring, before)
            ])


class StorageBinViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = StorageBin.objects.select_related("warehouse", "parent")
    serializer_class = StorageBinSerializer
    filter_fields = ["warehouse", "is_active", "is_pickable"]
    search_fields = ["code", "name"]
    ordering_fields = ["code"]
    action_permission_map = {"labels": "inventory.view_storagebin"}

    @action(detail=False, methods=["get"])
    def labels(self, request):
        """A sheet of a warehouse's bin labels, each its code as Code 128, in walking order."""
        from django.http import HttpResponse

        from .scanning import label_sheet

        warehouse = get_object_or_404(Warehouse, pk=request.query_params.get("warehouse"))
        rows = self.get_queryset().filter(warehouse=warehouse, is_active=True, is_pickable=True).order_by(
            "sequence", "code")
        return HttpResponse(label_sheet(f"Bins of {warehouse}", [(row.code, row.name or str(warehouse))
                                                                  for row in rows]),
                            content_type="text/html; charset=utf-8")


class ScanViewSet(viewsets.ViewSet):
    """
    What a scanned code is: GET /api/inventory/scan/?code=. The one
    resolver every scan screen asks (apps.inventory.scanning.resolve).
    Each kind is read through its own viewset, so what it answers is what
    the asker may read; a code naming only what they may not answers as
    one naming nothing.
    """

    permission_classes = [IsAuthenticated]

    def list(self, request):
        from .scanning import resolve

        code = (request.query_params.get("code") or "").strip()
        if not code:
            raise DRFValidationError("code is required.")
        found = resolve(code, request)
        if not found:
            from rest_framework.exceptions import NotFound

            raise NotFound(f"Nothing you may read is coded {code}.")
        return Response({"code": code, "matches": found})

    @action(detail=False, methods=["get"], url_path="open", url_name="open")
    def open_drafts(self, request):
        """The drafts the person may scan into, each with what they may do (apps.inventory.scanning.open_to_scan)."""
        from .scanning import open_to_scan

        return Response(open_to_scan(request))


class AdjustmentReasonViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = AdjustmentReason.objects.all()
    serializer_class = AdjustmentReasonSerializer
    filter_fields = ["is_active", "direction"]
    search_fields = ["code", "name"]
    ordering_fields = ["code"]


class StockAdjustmentViewSet(ApprovedAboveALimitActions, AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = StockAdjustment.objects.select_related("warehouse", "reason").prefetch_related(
        "lines__item", "lines__lot")
    serializer_class = StockAdjustmentSerializer
    filter_fields = ["warehouse", "reason", "posted"]
    search_fields = ["number", "memo"]
    date_field = "adjustment_date"
    ordering_fields = ["adjustment_date", "number"]
    action_permission_map = {
        "post": "inventory.change_stockadjustment",
        "void": "inventory.change_stockadjustment",
        "approve": "inventory.approve_stockadjustment",
    }

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        takes_only(request.data, "memo")
        adjustment = self.get_object()
        _run(adjustment.post, memo=request.data.get("memo", ""))
        return self._as_it_now_stands()

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "memo", "on_date")
        adjustment = self.get_object()
        _run(
            adjustment.void,
            on_date=request.data.get("on_date"), memo=request.data.get("memo", ""),
        )
        return self._as_it_now_stands()

    def _as_it_now_stands(self):
        # Read again: its lines were prefetched before posting froze each
        # one's value, and the answer showed the total as it was on the way
        # in, 0.00 for a write-off of 3,333.33 (O23).
        return Response(self.get_serializer(self.get_object()).data)


class StockAdjustmentLineViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = StockAdjustmentLine.objects.select_related("item", "adjustment")
    serializer_class = StockAdjustmentLineSerializer


class StockCountViewSet(ApprovedAboveALimitActions, AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = StockCount.objects.select_related("warehouse", "reason").prefetch_related(
        "lines__item", "lines__lot")
    serializer_class = StockCountSerializer
    filter_fields = ["warehouse", "posted"]
    search_fields = ["number", "memo"]
    date_field = "count_date"
    ordering_fields = ["count_date", "number"]
    # Putting an item on the sheet adds a line, as the count lines' own
    # address does: the counter's, while posting the differences is not.
    action_permission_map = {"post": "inventory.change_stockcount", "add": "inventory.add_stockcountline",
                             "scan": "inventory.add_stockcountline",
                             "approve": "inventory.approve_stockadjustment",
                             # Holding the warehouse still is the store head's, as posting is (O732).
                             "freeze": "inventory.change_stockcount", "release": "inventory.change_stockcount"}

    @action(detail=True, methods=["get"])
    def sheet(self, request, pk=None):
        """
        Every place the books hold stock in the count's warehouse, each saying whether the sheet counts it
        (O732); ?uncounted=true, only what nobody has. What the books say is shown to whoever reads it on the
        sheet (READS_THE_BOOKS): a counter counts blind until the sheet posts.
        """
        from .serializers import READS_THE_BOOKS

        count = self.get_object()
        rows = count.uncounted() if flag(request.query_params, "uncounted", False) else count.sheet()
        items = Item.objects.select_related("uom").in_bulk({row["item"] for row in rows})
        lots = Lot.objects.in_bulk({row["lot"] for row in rows if row["lot"]})
        bins = StorageBin.objects.in_bulk({row["bin"] for row in rows if row["bin"]})
        books = count.posted or request.user.has_perm(READS_THE_BOOKS)
        return Response([{
            "id": index, "item": row["item"], "item_label": f"{items[row['item']].sku} · {items[row['item']].name}",
            "uom": items[row["item"]].uom.code, "lot": row["lot"], "lot_code": lots[row["lot"]].code if row["lot"] else "",
            "bin": row["bin"], "bin_code": bins[row["bin"]].code if row["bin"] else "", "counted": row["counted"],
            **({"quantity": row["quantity"]} if books else {}),
        } for index, row in enumerate(rows)])

    @action(detail=True, methods=["post"])
    def freeze(self, request, pk=None):
        takes_only(request.data)
        _run(self.get_object().freeze)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def release(self, request, pk=None):
        takes_only(request.data)
        _run(self.get_object().release)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def scan(self, request, pk=None):
        """
        A scan in a bin while counting: the item or batch scanned is counted
        up by `quantity`. `key` is made on the device and recorded once, so
        a scan sent again after the network came back counts once.
        """
        from .scanning import scan_into_count

        takes_only(request.data, "at", "bin", "code", "key", "quantity")
        count = self.get_object()
        code = request.data.get("code")
        if not code:
            raise DRFValidationError("code is required.")
        line, again = _run(scan_into_count, count, request, code, request.data.get("quantity"),
                           bin_code=request.data.get("bin"), key=request.data.get("key"),
                           at=_scanned_at(request.data.get("at")))
        if line is not None:
            # As stored: the variance of the line in hand went out at every digit the unit conversion made
            # (-111172.257700000), the same line read back at its column's four.
            line.refresh_from_db()
        return Response({"line": StockCountLineSerializer(line, context={"request": request}).data
                         if line is not None else None,
                         "again": again})

    @action(detail=True, methods=["post"])
    def add(self, request, pk=None):
        """
        Put an item on the sheet, freezing what the books say right now —
        which is the whole point of the document and cannot be done by
        POSTing a line with a system quantity of the caller's choosing.
        """
        takes_only(request.data, "bin", "counted_quantity", "item", "lot")
        count = self.get_object()
        item = get_object_or_404(Item, pk=request.data.get("item"))
        counted = request.data.get("counted_quantity")
        if counted is None:
            raise DRFValidationError("counted_quantity is required.")
        lot_id = request.data.get("lot")
        bin_id = request.data.get("bin")
        line = _run(
            count.add, item, counted,
            lot=get_object_or_404(Lot, pk=lot_id) if lot_id else None,
            storage_bin=get_object_or_404(StorageBin, pk=bin_id) if bin_id else None,
        )
        # As stored, as the scan endpoint answers (O437): the line in hand carries what was sent at every digit,
        # and its variance went out so (-111172.257700000), not at the column's four.
        line.refresh_from_db()
        return Response(StockCountLineSerializer(line, context={"request": request}).data)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        takes_only(request.data, "memo", "uncounted_as_nil")
        count = self.get_object()
        adjustment = _run(count.post, memo=request.data.get("memo", ""),
                          uncounted_as_nil=flag(request.data, "uncounted_as_nil", False))
        return Response({
            "count": self.get_serializer(count).data,
            "adjustment": (
                StockAdjustmentSerializer(adjustment).data if adjustment else None
            ),
        })


class StockCountLineViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = StockCountLine.objects.select_related("item", "count")
    serializer_class = StockCountLineSerializer


class StockTransferViewSet(PrintsItsPaper, AuditableViewSetMixin, viewsets.ModelViewSet):
    paper = staticmethod(render_transfer_pdf)  # the challan the lorry carries between our places (g106)
    queryset = StockTransfer.objects.select_related("from_warehouse", "to_warehouse").prefetch_related(
        "lines__item", "lines__lot")
    serializer_class = StockTransferSerializer
    filter_fields = ["status", "from_warehouse", "to_warehouse"]
    search_fields = ["number", "reference"]
    date_field = "transfer_date"
    ordering_fields = ["transfer_date", "number"]
    action_permission_map = {
        "post": "inventory.change_stocktransfer",
        "send": "inventory.change_stocktransfer",
        "receive": "inventory.change_stocktransfer",
        "cancel": "inventory.change_stocktransfer",
        "scan": "inventory.add_stocktransferline",
        "close_short": "inventory.add_stockadjustment",
        "reopen_short": "inventory.add_stockadjustment",
    }

    @action(detail=True, methods=["post"])
    def scan(self, request, pk=None):
        """
        A transfer by scan, in `stage`s: "from" (the bin it leaves), "goods"
        (a batch or an item, `quantity` of it, from `from_bin`), "to" (the
        bin every line scanned without one goes to).
        """
        from .scanning import scan_into_transfer

        takes_only(request.data, "code", "from_bin", "key", "quantity", "stage")
        transfer = self.get_object()
        code, stage = request.data.get("code"), request.data.get("stage") or "goods"
        if not code:
            raise DRFValidationError("code is required.")
        if stage not in ("from", "goods", "to"):
            raise DRFValidationError("stage is from, goods or to.")
        done = _run(scan_into_transfer, transfer, request, code, stage, quantity=request.data.get("quantity"),
                    from_bin=request.data.get("from_bin"), key=request.data.get("key"))
        answer = {}
        if "bin" in done:
            answer["bin"] = StorageBinSerializer(done["bin"]).data
        if done.get("line") is not None:
            answer["line"] = StockTransferLineSerializer(done["line"]).data
        if "lines" in done:
            answer["lines"] = StockTransferLineSerializer(done["lines"], many=True).data
        return Response(answer)

    @action(detail=True, methods=["post"])
    def post(self, request, pk=None):
        transfer = self.get_object()
        _run(transfer.post)
        return Response(self.get_serializer(transfer).data)

    # Not named dispatch(): that is View.dispatch, the method that routes
    # every request on this viewset, and overriding it sent each of them
    # into the despatch action instead. The URL is still /dispatch/.
    @action(detail=True, methods=["post"], url_path="dispatch")
    def send(self, request, pk=None):
        transfer = self.get_object()
        _run(transfer.dispatch)
        return Response(self.get_serializer(transfer).data)

    @action(detail=True, methods=["post"])
    def receive(self, request, pk=None):
        """
        `quantities` is {line id: quantity} for a lorry that arrived with
        less than it left with. Omit it and everything still in transit
        arrives.
        """
        takes_only(request.data, "quantities")
        transfer = self.get_object()
        supplied = request.data.get("quantities")
        quantities = None
        if supplied:
            quantities = {
                get_object_or_404(StockTransferLine, pk=line_id, transfer=transfer): amount
                for line_id, amount in supplied.items()
            }
        _run(transfer.receive, quantities=quantities)
        return Response(self.get_serializer(transfer).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        takes_only(request.data, "memo")
        transfer = self.get_object()
        _run(transfer.cancel, memo=request.data.get("memo", ""))
        return Response(self.get_serializer(transfer).data)

    @action(detail=True, methods=["post"], url_path="close-short")
    def close_short(self, request, pk=None):
        """
        Received short and the rest is not coming (O731): {reason (adjustment reason), note, on_date}. What is
        still in transit is written off under the reason and the transfer is closed.
        """
        takes_only(request.data, "note", "on_date", "reason")
        transfer = self.get_object()
        reason = record_or_404(AdjustmentReason, request.data.get("reason"), "reason", optional=True)
        closed = _run(transfer.close_short, reason, note=request.data.get("note") or "",
                      on_date=request.data.get("on_date") or None, by=request.user)
        # None: the write-off waits for approval (write_off_waiting), and the transfer is still in transit.
        return Response(self.get_serializer(self.get_object()).data, status=202 if closed is None else 200)

    @action(detail=True, methods=["post"], url_path="reopen-short")
    def reopen_short(self, request, pk=None):
        """The rest turned up: {reason, on_date}. The short close's write-off is voided; in transit again."""
        takes_only(request.data, "on_date", "reason")
        transfer = self.get_object()
        _run(transfer.reopen_short, reason=request.data.get("reason") or "",
             on_date=request.data.get("on_date") or None, by=request.user)
        return Response(self.get_serializer(self.get_object()).data)


class StockTransferLineViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = StockTransferLine.objects.select_related("item", "transfer")
    serializer_class = StockTransferLineSerializer


class StockReservationViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Read-only on purpose. A reservation is made and released by the
    document that holds it — a claim somebody can POST out of thin air
    is a claim nothing will ever give back.
    """

    queryset = StockReservation.objects.select_related("item", "warehouse").prefetch_related("source")
    serializer_class = StockReservationSerializer
    filter_fields = ["item", "warehouse", "released_at__isnull"]
    search_fields = ["item__sku", "item__name"]


REPORT_MONEY = ("total_value", "value", "unit_cost")


def _without_money(request, report):
    """The report as the person may read it: Warehouse Staff and Quality Inspectors see quantities (O331)."""
    if sees_stock_value(request):
        return report
    report = {key: value for key, value in report.items() if key not in REPORT_MONEY}
    report["rows"] = [{key: value for key, value in row.items() if key not in REPORT_MONEY}
                      for row in report["rows"]]
    return report


class StockReportViewSet(viewsets.ViewSet):
    """Reading the stock ledger back. Every one of these is read-only."""

    # DjangoModelPermissions needs a queryset to derive a permission from,
    # and a report is not a model. Reading one is allowed to anybody who
    # may see stock at all; what they must not do is change it, and there
    # is nothing here that can.
    permission_classes = [IsAuthenticated, RequiredPermission, ActionPermission]
    required_permission = "inventory.view_stockmovement"
    # Reports that are nothing but money; the others answer their quantities to anyone who reads the ledger (O331).
    action_permission_map = {
        "reconciliation": "inventory.view_stock_value",
        "movements": "inventory.view_stock_value",
    }

    def list(self, request):
        return Response({
            "valuation": "valuation/",
            "reconciliation": "reconciliation/",
            "aging": "aging/",
            "slow-moving": "slow-moving/",
            "negative": "negative/",
            "movements": "movements/",
        })

    @action(detail=False, methods=["get"])
    def valuation(self, request):
        """What is on hand where, at what value. ?warehouse= and ?item= (ids) narrow it."""
        params = request.query_params
        report = stock_valuation(
            as_of=params.get("as_of"),
            warehouse=get_object_or_404(Warehouse, pk=params["warehouse"]) if params.get("warehouse") else None,
            item=get_object_or_404(Item, pk=params["item"]) if params.get("item") else None,
        )
        return Response(_without_money(request, {
            "as_of": report["as_of"],
            "total_value": report["total_value"],
            "rows": [
                {
                    "item": row["item"].sku,
                    "item_id": row["item"].pk,
                    "item_name": row["item"].name,
                    "uom": row["item"].uom.code,
                    "warehouse": row["warehouse"].code,
                    "warehouse_id": row["warehouse"].pk,
                    "warehouse_name": row["warehouse"].name,
                    "quantity": row["quantity"],
                    "value": row["value"],
                    "unit_cost": row["unit_cost"],
                    "method": row["method"],
                }
                for row in report["rows"]
            ],
        }))

    @action(detail=False, methods=["get"], url_path="reconciliation")
    def reconciliation(self, request):
        """Does the stock agree with the accounts?"""
        report = reconcile_to_ledger(as_of=request.query_params.get("as_of"))
        return Response({
            "as_of": report["as_of"],
            "balanced": report["balanced"],
            "total_stock_value": report["total_stock_value"],
            "total_ledger_balance": report["total_ledger_balance"],
            "difference": report["difference"],
            "out_by": report["out_by"],
            "rows": [
                {
                    "account": row["account"].code,
                    "stock_value": row["stock_value"],
                    "ledger_balance": row["ledger_balance"],
                    "difference": row["difference"],
                    "items": row["items"],
                }
                for row in report["rows"]
            ],
            "unvalued_items": [item.sku for item in report["unvalued_items"]],
        })

    @action(detail=False, methods=["get"])
    def aging(self, request):
        report = stock_aging(as_of=request.query_params.get("as_of"))
        return Response({
            "as_of": report["as_of"],
            "labels": report["labels"],
            "rows": [
                {
                    "item": row["item"].sku,
                    "warehouse": row["warehouse"].code,
                    "quantity": row["quantity"],
                    "oldest_days": row["oldest_days"],
                    "buckets": row["buckets"],
                }
                for row in report["rows"]
            ],
        })

    @action(detail=False, methods=["get"], url_path="slow-moving")
    def slow(self, request):
        since = request.query_params.get("since")
        if not since:
            raise DRFValidationError("since is required, as a date.")
        report = _run(slow_moving, since)
        return Response(_without_money(request, {
            "since": report["since"],
            "total_value": report["total_value"],
            "rows": [
                {
                    "item": row["item"].sku,
                    "warehouse": row["warehouse"].code,
                    "quantity": row["quantity"],
                    "value": row["value"],
                    "last_issued": row["last_issued"],
                }
                for row in report["rows"]
            ],
        }))

    @action(detail=False, methods=["get"])
    def negative(self, request):
        report = negative_stock(as_of=request.query_params.get("as_of"))
        return Response(_without_money(request, {
            "rows": [
                {
                    "item": row["item"].sku,
                    "warehouse": row["warehouse"].code,
                    "quantity": row["quantity"],
                    "value": row["value"],
                    "allowed": row["allowed"],
                }
                for row in report["rows"]
            ],
            "unexpected": len(report["unexpected"]),
        }))

    @action(detail=False, methods=["get"])
    def movements(self, request):
        start = request.query_params.get("start")
        end = request.query_params.get("end")
        if not (start and end):
            raise DRFValidationError("start and end are required, as dates.")
        # One warehouse or one item, where asked: the screen offers both (inv10).
        params = request.query_params
        report = _run(movement_summary, start, end,
                      warehouse=get_object_or_404(Warehouse, pk=params["warehouse"]) if params.get("warehouse") else None,
                      item=get_object_or_404(Item, pk=params["item"]) if params.get("item") else None)
        return Response(report)


class ItemAttributeViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = ItemAttribute.objects.prefetch_related("values")
    serializer_class = ItemAttributeSerializer
    filter_fields = ["is_active"]
    search_fields = ["code", "name"]


class ItemAttributeValueViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = ItemAttributeValue.objects.select_related("attribute")
    serializer_class = ItemAttributeValueSerializer
    filter_fields = ["attribute", "is_active"]


class ItemTemplateViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = ItemTemplate.objects.prefetch_related("attributes", "variants")
    serializer_class = ItemTemplateSerializer
    filter_fields = ["is_active", "item_type"]
    search_fields = ["code", "name"]
    action_permission_map = {
        "generate_variants": "inventory.add_item",
        "deactivate": "inventory.change_itemtemplate",
    }

    @action(detail=True, methods=["post"], url_path="generate-variants")
    def generate_variants(self, request, pk=None):
        """
        Create the variants this product implies. Skips any that already
        exist: one that has been sold is a product with history.
        """
        template = self.get_object()
        created = _run(template.generate_variants)
        return Response({
            "created": [ItemSerializer(item, context=self.get_serializer_context()).data for item in created],
            # Counted freshly rather than off template.variants: the
            # queryset was prefetched before any of these existed, so the
            # cached one reports the set as it was on the way in.
            "total": Item.objects.filter(template=template).count(),
        })

    @action(detail=True, methods=["get"])
    def stock(self, request, pk=None):
        """How many of this product there are, across every variant."""
        template = self.get_object()
        return Response({
            "on_hand": template.on_hand_at(),
            "value": template.stock_value_at(as_of=request.query_params.get("as_of")),
            "variants": [
                {
                    "sku": variant.sku,
                    "description": variant.variant_description(),
                    "on_hand": sum(
                        (variant.on_hand_at(shelf) for shelf in Warehouse.objects.all()),
                        0,
                    ),
                }
                for variant in template.variants.all()
            ],
        })

    @action(detail=True, methods=["post"])
    def deactivate(self, request, pk=None):
        """Retiring a product retires everything it comes in."""
        template = self.get_object()
        _run(template.deactivate)
        return Response(self.get_serializer(template).data)
