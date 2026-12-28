"""
The gate's API (L17, L18): the register of vehicles, their weighings, and gate passes.

The Security Guard reads only what the gate needs and sees no prices: a pass's lines name an item
or an asset by its code and name, and the pickers below answer with nothing more, so the guard
holds no right to read the item master or the asset register, both of which carry money.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Q
from rest_framework.generics import get_object_or_404
from rest_framework import serializers, viewsets

from apps.core.api import ModelSerializer, takes_only
from apps.core.papers import PrintsItsPaper

from .documents import render_gate_pass_pdf
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api import flag, record_or_404
from apps.core.audit import AuditableViewSetMixin

from .gate import (
    GatePassLoss, GatePass, GatePassLine, GatePassReturn, GateVisit, Weighing, WeightSource, approved_not_out, open_too_long, overdue_passes,
)
from .adjustments import AdjustmentReason
from .models import Item, Warehouse


class WeighingSerializer(ModelSerializer):
    net_kg = serializers.SerializerMethodField()
    typed = serializers.SerializerMethodField()
    vehicle_number = serializers.CharField(source="visit.vehicle_number", read_only=True)
    visit_number = serializers.CharField(source="visit.number", read_only=True)
    replaced_by = serializers.SerializerMethodField()
    state = serializers.SerializerMethodField()

    class Meta:
        model = Weighing
        fields = ["id", "number", "visit", "visit_number", "vehicle_number", "scale_code",
                  "gross_kg", "gross_at", "gross_source", "gross_reason", "gross_note",
                  "tare_kg", "tare_at", "tare_source", "tare_reason", "tare_note",
                  "net_kg", "typed", "replaced_at", "replace_reason", "replaces", "replaced_by", "state"]
        read_only_fields = fields

    def get_net_kg(self, weighing):
        return weighing.net_kg()

    def get_typed(self, weighing):
        """Each side typed, so a typed weight shows as typed wherever the weighing does."""
        return {"gross": weighing.gross_source == WeightSource.TYPED,
                "tare": weighing.tare_source == WeightSource.TYPED, "any": weighing.typed()}

    def get_replaced_by(self, weighing):
        following = Weighing.objects.filter(replaces=weighing).first()
        return following.pk if following else None

    def get_state(self, weighing):
        if weighing.visit.status == "cancelled":
            return "cancelled"
        if weighing.replaced_at:
            return "replaced"
        return "weighed" if weighing.is_complete() else "weighing"


class GateVisitSerializer(ModelSerializer):
    weighings = WeighingSerializer(many=True, read_only=True)
    passes = serializers.SerializerMethodField()
    # Time on site, to the hundredth of an hour: so far while in, gate to gate once out.
    hours_in = serializers.SerializerMethodField()
    # What it lacks to leave, so the screen offers Out only with its papers and the release beside it.
    papers_missing = serializers.SerializerMethodField()
    released_by_name = serializers.SerializerMethodField()

    class Meta:
        # Method fields that return a list: sent, refused beside the field (apps.core.api, O587).
        read_back_lists = ["passes", "papers_missing"]
        model = GateVisit
        fields = ["id", "number", "vehicle_number", "driver_name", "driver_mobile", "transporter_name", "purpose",
                  "reference", "carried", "status", "in_at", "out_at", "cancelled_at", "cancel_reason",
                  "weighings", "passes", "hours_in", "papers_missing", "released_by", "released_by_name",
                  "release_reason"]
        read_only_fields = ["number", "status", "in_at", "out_at", "cancelled_at", "cancel_reason", "released_by",
                            "release_reason"]

    def get_papers_missing(self, visit):
        # Asked of one visit, while it is in: a list would read every truck's deliveries and invoices.
        if self.parent is not None or visit.pk is None or visit.status != "in":
            return []
        return visit.papers_missing()

    def get_released_by_name(self, visit):
        return visit.released_by.get_username() if visit.released_by_id else ""

    def get_hours_in(self, visit):
        if visit.in_at is None:
            return None
        return visit.hours_in().quantize(Decimal("0.01"))

    def get_passes(self, visit):
        return [{"id": each.pk, "number": each.number, "status": each.status} for each in visit.gate_passes.all()]


class GatePassReturnSerializer(ModelSerializer):
    class Meta:
        model = GatePassReturn
        fields = ["id", "line", "quantity", "returned_on", "condition", "note", "visit", "warehouse", "reason",
                  "out_movement", "in_movement", "adjustment", "reversal_movement", "cleared_to", "cleared_movement",
                  "cancelled_at", "cancel_reason"]
        read_only_fields = fields


class GatePassLossSerializer(ModelSerializer):
    adjustment_number = serializers.CharField(source="adjustment.number", read_only=True, default="")

    class Meta:
        model = GatePassLoss
        fields = ["id", "gate_pass", "adjustment", "adjustment_number", "reason", "closed_on", "note", "closed_by",
                  "found_at", "found_reason"]
        read_only_fields = fields


class GatePassLineSerializer(ModelSerializer):
    label = serializers.SerializerMethodField()
    returned = serializers.SerializerMethodField()
    outstanding = serializers.SerializerMethodField()
    returns = GatePassReturnSerializer(many=True, read_only=True)

    class Meta:
        model = GatePassLine
        fields = ["id", "gate_pass", "item", "asset", "description", "quantity", "value", "movement", "lot", "bin",
                  "away_movement", "label", "returned", "outstanding", "returns"]
        read_only_fields = ["away_movement"]

    def get_fields(self):
        fields = super().get_fields()
        if self.instance is not None and not isinstance(self.instance, (list, tuple)) and hasattr(self.instance, "pk"):
            # Written on one pass, a line stays on it (g25 review F5): moved, it left the pass that took it out.
            fields["gate_pass"].read_only = True
        return fields

    def get_label(self, line):
        return line.label()

    def get_returned(self, line):
        return line.returned()

    def get_outstanding(self, line):
        return line.outstanding()


class GatePassSerializer(ModelSerializer):
    lines = GatePassLineSerializer(many=True, read_only=True)
    losses = GatePassLossSerializer(many=True, read_only=True)
    visit_number = serializers.CharField(source="visit.number", read_only=True, default="")
    vehicle_number = serializers.CharField(source="visit.vehicle_number", read_only=True, default="")
    approved_by_name = serializers.SerializerMethodField()
    overdue = serializers.SerializerMethodField()

    class Meta:
        model = GatePass
        fields = ["id", "number", "kind", "pass_date", "party_name", "party_address", "party_gstin", "purpose",
                  "expected_return_date", "visit", "from_warehouse", "repair_warehouse",
                  "visit_number", "vehicle_number", "status", "approved_by", "approved_by_name", "approved_at",
                  "out_at", "checked_out_by", "cancelled_at", "cancel_reason", "overdue", "lines", "losses",
                  "write_off_waiting"]
        read_only_fields = ["number", "status", "approved_by", "approved_at", "out_at", "checked_out_by", "cancelled_at",
                            "cancel_reason", "write_off_waiting"]

    def get_approved_by_name(self, gate_pass):
        return gate_pass.approved_by.get_username() if gate_pass.approved_by_id else ""

    def get_overdue(self, gate_pass):
        return gate_pass.is_overdue()


class GateVisitViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = GateVisit.objects.prefetch_related("weighings", "gate_passes")
    serializer_class = GateVisitSerializer
    http_method_names = ["get", "post", "patch", "put", "head", "options"]
    filter_fields = ["status", "purpose"]
    extra_params = ["open_too_long"]
    search_fields = ["number", "vehicle_number", "driver_name", "transporter_name", "reference"]
    ordering_fields = ["in_at", "number"]
    def get_queryset(self):
        rows = super().get_queryset()
        if flag(self.request.query_params, "open_too_long", False):
            rows = rows.filter(pk__in=open_too_long().values("pk"))
        return rows

    action_permission_map = {
        "leave": "inventory.change_gatevisit",
        "cancel": "inventory.change_gatevisit",
        "weigh": "inventory.add_weighing",
    }

    # Not check_out(): the URL says what the guard does, the vehicle leaves. {release_reason}: why it goes without
    # its papers, from someone who may let it (the model asks the permission).
    @action(detail=True, methods=["post"])
    def leave(self, request, pk=None):
        takes_only(request.data, "release_reason")
        visit = self.get_object()
        visit.check_out(by=request.user, release_reason=request.data.get("release_reason") or "")
        return Response(self.get_serializer(visit).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        takes_only(request.data, "reason")
        visit = self.get_object()
        visit.cancel(reason=request.data.get("reason") or "")
        return Response(self.get_serializer(visit).data)

    @action(detail=True, methods=["post"])
    def weigh(self, request, pk=None):
        """A weighing of this vehicle on {scale_code}, the weighbridge's scale."""
        takes_only(request.data, "scale_code")
        visit = self.get_object()
        weighing = visit.start_weighing(scale_code=request.data.get("scale_code") or "")
        return Response(WeighingSerializer(weighing).data, status=201)


class WeighingViewSet(AuditableViewSetMixin, viewsets.ReadOnlyModelViewSet):
    queryset = Weighing.objects.select_related("visit")
    serializer_class = WeighingSerializer
    filter_fields = ["visit"]
    search_fields = ["number", "visit__vehicle_number", "visit__number"]
    ordering_fields = ["number"]
    action_permission_map = {
        "record": "inventory.change_weighing",
        "replace": "inventory.change_weighing",
    }

    @action(detail=True, methods=["post"])
    def record(self, request, pk=None):
        """A typed weight: {side: gross|tare, source: typed, kg, reason, note}; needs inventory.type_weight.
        From the scale: /api/manufacturing/weighbridge/{id}/from-scale/, where the readings are."""
        takes_only(request.data, "kg", "note", "reason", "side", "source")
        weighing = self.get_object()
        weighing.record(request.data.get("side"), request.data.get("source"), kg=request.data.get("kg"),
                        reason=request.data.get("reason") or "", note=request.data.get("note") or "",
                        by=request.user)
        return Response(self.get_serializer(weighing).data)

    @action(detail=True, methods=["post"])
    def replace(self, request, pk=None):
        takes_only(request.data, "reason")
        weighing = self.get_object()
        following = weighing.replace(reason=request.data.get("reason") or "")
        return Response(self.get_serializer(following).data, status=201)


class GatePassViewSet(PrintsItsPaper, AuditableViewSetMixin, viewsets.ModelViewSet):
    paper = staticmethod(render_gate_pass_pdf)  # the challan of rule 55 a returnable pass is (g106)
    queryset = GatePass.objects.select_related("visit", "approved_by").prefetch_related(
        "lines__item", "lines__asset", "lines__returns")
    serializer_class = GatePassSerializer
    http_method_names = ["get", "post", "patch", "put", "head", "options"]
    filter_fields = ["status", "kind", "visit"]
    extra_params = ["overdue", "waiting"]
    search_fields = ["number", "party_name", "purpose"]
    date_field = "pass_date"
    ordering_fields = ["pass_date", "number", "expected_return_date"]
    action_permission_map = {
        "approve": "inventory.approve_gatepass",
        "leave": "inventory.change_gatepass",
        "cancel": "inventory.change_gatepass",
        "returned": "inventory.add_gatepassreturn",
        "cancel_return": "inventory.change_gatepassreturn",
        "clear": "inventory.add_stockadjustment",
        "close_lost": "inventory.approve_gatepass",
        "reopen": "inventory.approve_gatepass",
    }

    def get_queryset(self):
        rows = super().get_queryset()
        if flag(self.request.query_params, "overdue", False):
            rows = rows.filter(pk__in=overdue_passes().values("pk"))
        if flag(self.request.query_params, "waiting", False):
            # Approved and not checked out within the company's gate hours: the health check lists them too.
            rows = rows.filter(pk__in=approved_not_out().values("pk"))
        return rows

    @action(detail=True, methods=["post"])
    def approve(self, request, pk=None):
        gate_pass = self.get_object()
        gate_pass.approve(by=request.user)
        return Response(self.get_serializer(gate_pass).data)

    @action(detail=True, methods=["post"])
    def leave(self, request, pk=None):
        """A pass carried out on foot, checked out at the gate by the guard; one on a vehicle leaves with it."""
        gate_pass = self.get_object()
        gate_pass.check_out(by=request.user)
        return Response(self.get_serializer(gate_pass).data)

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        takes_only(request.data, "reason")
        gate_pass = self.get_object()
        gate_pass.cancel(reason=request.data.get("reason") or "")
        return Response(self.get_serializer(gate_pass).data)

    @action(detail=True, methods=["post"])
    def returned(self, request, pk=None):
        """
        What came back: {line, quantity, returned_on, condition: good|damaged, note, visit, warehouse, reason}.
        Stock out for repair lands in `warehouse` (good: a shelf, the pass's own by default; damaged: a quarantine
        bay) or, damaged, is written off under the adjustment `reason` (O730).
        """
        takes_only(request.data, "condition", "line", "note", "quantity", "returned_on", "visit", "warehouse", "reason")
        gate_pass = self.get_object()
        line = get_object_or_404(GatePassLine, pk=request.data.get("line"), gate_pass=gate_pass)
        visit = record_or_404(GateVisit, request.data.get("visit"), "visit", optional=True)
        warehouse = record_or_404(Warehouse, request.data.get("warehouse"), "warehouse", optional=True)
        reason = record_or_404(AdjustmentReason, request.data.get("reason"), "reason", optional=True)
        gate_pass.record_return(line, request.data.get("quantity") or "0", request.data.get("returned_on") or None,
                                request.data.get("condition") or "good", request.data.get("note") or "", visit,
                                warehouse=warehouse, reason=reason, by=request.user)
        # Read again: the returns were prefetched before this one was recorded.
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"], url_path="cancel-return")
    def cancel_return(self, request, pk=None):
        takes_only(request.data, "entry", "reason")
        gate_pass = self.get_object()
        entry = get_object_or_404(GatePassReturn, pk=request.data.get("entry"), line__gate_pass=gate_pass)
        gate_pass.cancel_return(entry, reason=request.data.get("reason") or "")
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def clear(self, request, pk=None):
        """Damaged goods back in quarantine found fit: {entry, warehouse (a shelf; blank, the one they left)}."""
        takes_only(request.data, "entry", "warehouse")
        gate_pass = self.get_object()
        entry = get_object_or_404(GatePassReturn, pk=request.data.get("entry"), line__gate_pass=gate_pass)
        warehouse = record_or_404(Warehouse, request.data.get("warehouse"), "warehouse", optional=True)
        gate_pass.clear_from_quarantine(entry, warehouse=warehouse, by=request.user)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"], url_path="close-lost")
    def close_lost(self, request, pk=None):
        """Not coming back: {reason (adjustment reason), note, on_date}; what is still out is written off (O730)."""
        takes_only(request.data, "note", "on_date", "reason")
        gate_pass = self.get_object()
        reason = record_or_404(AdjustmentReason, request.data.get("reason"), "reason", optional=True)
        if reason is None:
            raise ValidationError({"reason": "Say which adjustment reason the loss is written off under."})
        loss = gate_pass.close_lost(reason, note=request.data.get("note") or "",
                                    on_date=request.data.get("on_date") or None, by=request.user)
        # None: the write-off waits for approval (write_off_waiting), and the pass is still out.
        return Response(self.get_serializer(self.get_object()).data, status=202 if loss is None else 200)

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        """The goods turned up: {reason, on_date}. The lost close's write-off is voided and the pass is out again."""
        takes_only(request.data, "on_date", "reason")
        gate_pass = self.get_object()
        gate_pass.reopen(reason=request.data.get("reason") or "", on_date=request.data.get("on_date") or None,
                         by=request.user)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=False, methods=["get"])
    def items(self, request):
        """The items a pass may name, by code and name only: the gate sees no prices."""
        text = (request.query_params.get("search") or "").strip()
        rows = Item.objects.filter(is_active=True)
        if text:
            rows = rows.filter(Q(sku__icontains=text) | Q(name__icontains=text))
        return Response([{"id": row.pk, "sku": row.sku, "name": row.name, "uom": str(row.uom)}
                         for row in rows.select_related("uom").order_by("sku")[:50]])

    @action(detail=False, methods=["get"])
    def assets(self, request):
        """The assets a pass may name, by number and name only."""
        from apps.assets.models import AssetStatus, FixedAsset

        text = (request.query_params.get("search") or "").strip()
        rows = FixedAsset.objects.filter(status=AssetStatus.IN_SERVICE)
        if text:
            rows = rows.filter(Q(number__icontains=text) | Q(name__icontains=text))
        return Response([{"id": row.pk, "number": row.number, "name": row.name}
                         for row in rows.order_by("number")[:50]])


class GatePassLineViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = GatePassLine.objects.select_related("gate_pass", "item", "asset")
    serializer_class = GatePassLineSerializer
