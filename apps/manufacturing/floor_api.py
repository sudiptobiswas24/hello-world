"""The API for the shop floor's records (L11): the equipment register."""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from apps.core.api import ModelSerializer, whole_number
from apps.core.audit import AuditableViewSetMixin

from .equipment import ENDING_WITHIN_DAYS, Equipment, warranties_ending


def _run(callable_, *args, **kwargs):
    try:
        return callable_(*args, **kwargs)
    except DjangoValidationError as exc:
        raise DRFValidationError(exc.message_dict if hasattr(exc, "error_dict") else exc.messages)


class EquipmentSerializer(ModelSerializer):
    machine_code = serializers.CharField(source="machine.code", read_only=True, default="")
    vendor_name = serializers.CharField(source="vendor.name", read_only=True, default="")
    stands_in = serializers.SerializerMethodField()
    warranty = serializers.SerializerMethodField()
    warranty_label = serializers.SerializerMethodField()
    warranty_days_left = serializers.SerializerMethodField()
    warranty_said = serializers.SerializerMethodField()

    class Meta:
        model = Equipment
        fields = ["id", "code", "name", "machine", "work_centre", "maker", "model_number", "serial_number", "vendor",
                  "bought_on", "installed_on", "warranty_until", "warranty_terms", "is_active", "notes",
                  "machine_code", "vendor_name", "stands_in", "warranty", "warranty_label", "warranty_days_left",
                  "warranty_said"]

    def get_stands_in(self, row) -> str:
        where = row.stands_in()
        return where.code if where else ""

    def get_warranty(self, row) -> str:
        return row.warranty_on()[0].value

    def get_warranty_label(self, row) -> str:
        return row.warranty_on()[0].label

    def get_warranty_days_left(self, row) -> int | None:
        return row.warranty_on()[1]

    def get_warranty_said(self, row) -> str:
        return row.warranty_said()


class EquipmentViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """
    The register: kept by Maintenance, read by the floor. Delete is refused while papers are kept with it
    (Equipment.delete); retire it instead.
    """

    queryset = Equipment.objects.select_related("machine__work_centre", "work_centre", "vendor")
    serializer_class = EquipmentSerializer
    filter_fields = ["machine", "work_centre", "vendor", "is_active"]
    search_fields = ["code", "name", "maker", "model_number", "serial_number", "machine__code", "vendor__name"]
    date_field = "warranty_until"
    ordering_fields = ["code", "warranty_until", "bought_on"]

    def perform_destroy(self, instance):
        _run(super().perform_destroy, instance)

    @action(detail=False, methods=["get"], url_path="warranties-ending")
    def warranties_ending(self, request):
        """?within=30: active equipment whose warranty ends within so many days of today, soonest first."""
        within = whole_number(request.query_params, "within", default=ENDING_WITHIN_DAYS, least=1)
        return Response(self.get_serializer(warranties_ending(within=within), many=True).data)
