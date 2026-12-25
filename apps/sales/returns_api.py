"""Return inspections over the API (O721): read, made with POST inspect, undone with POST undo. Never edited."""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.core.api import ModelSerializer, record_or_404, takes_only
from apps.core.permissions import ActionPermission, RequiredPermission
from apps.inventory.models import Warehouse

from .models import DeliveryLine, ReturnInspection
from .scoping import UNLIMITED, CustomerScopedMixin, carried_by, rep_limit


class ReturnInspectionSerializer(ModelSerializer):
    delivery = serializers.IntegerField(source="return_line.delivery_id", read_only=True)
    delivery_number = serializers.CharField(source="return_line.delivery.number", read_only=True)
    item = serializers.CharField(source="return_line.order_line.label", read_only=True)
    accepted_to_code = serializers.CharField(source="accepted_to.code", read_only=True, default="")
    inspected_by_name = serializers.CharField(source="inspected_by.username", read_only=True, default="")

    class Meta:
        model = ReturnInspection
        fields = ["id", "return_line", "delivery", "delivery_number", "item", "accepted", "rejected", "accepted_to",
                  "accepted_to_code", "inspected_on", "inspected_by", "inspected_by_name", "note", "undone_at",
                  "undone_by", "undone_reason"]
        read_only_fields = fields


class ReturnInspectionViewSet(CustomerScopedMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                              viewsets.GenericViewSet):
    customer_path = "return_line__delivery__sales_order__customer"
    queryset = ReturnInspection.objects.select_related(
        "return_line__delivery", "return_line__order_line__item", "accepted_to", "inspected_by")
    serializer_class = ReturnInspectionSerializer
    permission_classes = [IsAuthenticated, RequiredPermission, ActionPermission]
    required_permission = "sales.view_returninspection"
    action_permission_map = {"inspect": "sales.add_returninspection", "undo": "sales.change_returninspection"}
    filter_fields = ["return_line", "return_line__delivery"]

    @action(detail=False, methods=["post"])
    def inspect(self, request):
        """{return_line, accepted, rejected, to (a warehouse; the shelf it left by default), note}."""
        takes_only(request.data, "return_line", "accepted", "rejected", "to", "note")
        line = record_or_404(DeliveryLine, request.data.get("return_line"), "return_line")
        rep = rep_limit(request.user)
        if rep is not UNLIMITED and not DeliveryLine.objects.filter(
                carried_by(rep, "delivery__sales_order__customer"), pk=line.pk).exists():
            raise DRFValidationError({"return_line": ["No such line."]})
        to = record_or_404(Warehouse, request.data.get("to") or None, "to", optional=True)
        try:
            made = ReturnInspection.inspect(line, request.data.get("accepted"), request.data.get("rejected"), to=to,
                                            note=request.data.get("note") or "", by=request.user)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.message_dict if hasattr(exc, "error_dict") else exc.messages)
        return Response(self.get_serializer(made).data, status=201)

    @action(detail=True, methods=["post"])
    def undo(self, request, pk=None):
        takes_only(request.data, "reason")
        try:
            undone = self.get_object().undo(request.data.get("reason") or "", by=request.user)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.message_dict if hasattr(exc, "error_dict") else exc.messages)
        return Response(self.get_serializer(undone).data)
