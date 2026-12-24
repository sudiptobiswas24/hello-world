"""
The API for returnable packaging: its types, its movements (made and cancelled, never edited) and the balance per
party, replayed from the movements (apps/inventory/packaging.py).
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from apps.core.api import ModelSerializer, record_or_404, takes_only
from apps.core.audit import AuditableViewSetMixin
from apps.core.models import Party

from .packaging import PackagingMovement, PackagingType, balances


def _run(callable_, *args, **kwargs):
    try:
        return callable_(*args, **kwargs)
    except DjangoValidationError as exc:
        raise DRFValidationError(exc.message_dict if hasattr(exc, "error_dict") else exc.messages)


class PackagingTypeSerializer(ModelSerializer):
    class Meta:
        model = PackagingType
        fields = ["id", "code", "name", "deposit_per_unit", "is_active"]


class PackagingMovementSerializer(ModelSerializer):
    party_name = serializers.CharField(source="party.name", read_only=True, default="")
    packaging_code = serializers.CharField(source="packaging.code", read_only=True, default="")

    class Meta:
        model = PackagingMovement
        fields = ["id", "number", "packaging", "packaging_code", "party", "party_name", "direction", "quantity",
                  "moved_on", "document", "deposit_rate", "deposit_amount", "note", "cancelled_at", "cancel_reason"]
        read_only_fields = ["number", "deposit_amount", "cancelled_at", "cancel_reason"]
        extra_kwargs = {"moved_on": {"required": False}}

    def validate(self, attrs):
        if self.instance is not None:
            raise DRFValidationError("A packaging movement stands as made; cancel it if it was wrong.")
        return attrs


class PackagingTypeViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = PackagingType.objects.all()
    serializer_class = PackagingTypeSerializer
    filter_fields = ["is_active"]
    search_fields = ["code", "name"]
    ordering_fields = ["code", "name"]


class PackagingMovementViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = PackagingMovement.objects.select_related("packaging", "party")
    serializer_class = PackagingMovementSerializer
    # Made and cancelled: no edit, no delete (the model refuses both as well).
    http_method_names = ["get", "post", "head", "options"]
    filter_fields = ["packaging", "party", "direction", "document"]
    search_fields = ["number", "document", "party__name", "note"]
    date_field = "moved_on"
    ordering_fields = ["moved_on", "number"]
    action_permission_map = {
        "cancel": "inventory.change_packagingmovement",
        "balances": "inventory.view_packagingmovement",
    }

    @action(detail=True, methods=["post"])
    def cancel(self, request, pk=None):
        """A movement made in error: {reason}. Kept, marked cancelled."""
        takes_only(request.data, "reason")
        movement = self.get_object()
        _run(movement.cancel, reason=request.data.get("reason") or "")
        return Response(self.get_serializer(self.get_object()).data)

    @action(detail=False, methods=["get"])
    def balances(self, request):
        """Per party and packaging: ours they hold, theirs we hold, the deposit standing. ?party=&packaging="""
        party = record_or_404(Party, request.query_params.get("party"), "party", optional=True)
        packaging = record_or_404(PackagingType, request.query_params.get("packaging"), "packaging", optional=True)
        return Response(balances(party=party, packaging=packaging))
