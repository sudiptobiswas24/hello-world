"""
The API for ABC/XYZ classification and the cycle count it drives (apps/inventory/classification.py). A run is made
by POSTing its period and limits; it is worked out as it is made and stands. Applying and withdrawing are actions.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from apps.core.api import ModelSerializer, record_or_404, takes_only
from apps.core.audit import AuditableViewSetMixin

from .adjustments import AdjustmentReason
from .classification import ClassificationRun, ItemClassification, due_for_count, start_cycle_count
from .models import Warehouse
from .serializers import HidesStockMoney


def _run(callable_, *args, **kwargs):
    try:
        return callable_(*args, **kwargs)
    except DjangoValidationError as exc:
        raise DRFValidationError(exc.message_dict if hasattr(exc, "error_dict") else exc.messages)


class ItemClassificationSerializer(HidesStockMoney, ModelSerializer):
    stock_money = ("consumption_value", "share", "cumulative_share")
    item_label = serializers.SerializerMethodField()

    class Meta:
        model = ItemClassification
        fields = ["id", "item", "item_label", "rank", "consumption_quantity", "consumption_value", "share",
                  "cumulative_share", "months_used", "variation", "abc", "xyz"]
        read_only_fields = fields

    def get_item_label(self, row):
        return f"{row.item.sku} · {row.item.name}"


class ClassificationRunSerializer(HidesStockMoney, ModelSerializer):
    stock_money = ("total_value",)
    rows = ItemClassificationSerializer(many=True, read_only=True)
    in_force = serializers.SerializerMethodField()

    class Meta:
        model = ClassificationRun
        fields = ["id", "number", "run_on", "period_from", "period_to", "a_share", "b_share", "x_limit", "y_limit",
                  "days_a", "days_b", "days_c", "z_halves", "total_value", "applied_at", "applied_by",
                  "withdrawn_at", "withdrawn_reason", "in_force", "rows"]
        read_only_fields = ["number", "run_on", "total_value", "applied_at", "applied_by", "withdrawn_at",
                            "withdrawn_reason"]

    def get_in_force(self, run):
        current = ClassificationRun.in_force()
        return current is not None and current.pk == run.pk

    def validate(self, attrs):
        if self.instance is not None:
            raise DRFValidationError("A classification stands as it was worked out; run another.")
        return attrs


class ClassificationRunViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = ClassificationRun.objects.prefetch_related("rows__item")
    serializer_class = ClassificationRunSerializer
    # Worked out once and kept: no edit, no delete.
    http_method_names = ["get", "post", "head", "options"]
    search_fields = ["number"]
    date_field = "run_on"
    ordering_fields = ["run_on", "number"]
    action_permission_map = {
        "apply": "inventory.change_classificationrun",
        "withdraw": "inventory.change_classificationrun",
        "due": "inventory.view_classificationrun",
        "start_count": "inventory.add_stockcount",
    }

    @action(detail=True, methods=["post"])
    def apply(self, request, pk=None):
        """Put in force: the cycle count asks this run from now on."""
        takes_only(request.data)
        _run(self.get_object().apply, by=request.user)
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=True, methods=["post"])
    def withdraw(self, request, pk=None):
        """Out of force: {reason}. The run applied before it is in force again."""
        takes_only(request.data, "reason")
        _run(self.get_object().withdraw, reason=request.data.get("reason") or "")
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=False, methods=["get"])
    def due(self, request):
        """What is due to be counted in ?warehouse= on ?on= (today), under the run in force."""
        warehouse = record_or_404(Warehouse, request.query_params.get("warehouse"), "warehouse")
        return Response(_run(due_for_count, warehouse, request.query_params.get("on") or None))

    @action(detail=False, methods=["post"], url_path="start-count")
    def start_count(self, request):
        """A draft count sheet for what is due: {warehouse, reason, count_date, classes ("A", "AB"), counted_by}."""
        takes_only(request.data, "classes", "count_date", "counted_by", "reason", "warehouse")
        warehouse = record_or_404(Warehouse, request.data.get("warehouse"), "warehouse")
        reason = record_or_404(AdjustmentReason, request.data.get("reason"), "reason")
        classes = (request.data.get("classes") or "").upper().replace(",", "").replace(" ", "")
        if set(classes) - set("ABC"):
            raise DRFValidationError({"classes": "A, B or C, or any of them together."})
        count = _run(start_cycle_count, warehouse, reason, request.data.get("count_date") or None,
                     classes=classes or None, counted_by=(request.data.get("counted_by") or "")[:255])
        return Response({"id": count.pk, "items": count.cycle_items.count()}, status=201)
