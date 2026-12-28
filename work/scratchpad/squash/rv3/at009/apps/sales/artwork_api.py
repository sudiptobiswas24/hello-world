"""
Artwork over the API (artwork.py).

    /api/sales/artworks/            a printed bag's artwork for a customer, with its latest version's state
    /api/sales/artwork-versions/    its versions: a draft is written and deleted; {id}/send/ {on_date},
                                    unsend/, decide/ {approved, by, note, on_date}, withdraw_decision/ {note}
    /api/sales/artworks/release_check/?item=&customer=   what the release gate would say, for a planner
"""

from django.core.exceptions import ValidationError
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api import ModelSerializer, flag, record_or_404, takes_only
from apps.core.audit import AuditableViewSetMixin
from apps.core.models import Party

from .artwork import Artwork, ArtworkVersion, refuse_unapproved_artwork
from .views import AgreedWithMixin


class ArtworkSerializer(ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    item_sku = serializers.CharField(source="item.sku", read_only=True)
    item_name = serializers.CharField(source="item.name", read_only=True)
    latest_number = serializers.SerializerMethodField()
    latest_status = serializers.SerializerMethodField()

    class Meta:
        model = Artwork
        fields = ["id", "customer", "customer_name", "item", "item_sku", "item_name", "title", "is_active",
                  "latest_number", "latest_status"]

    def get_latest_number(self, artwork):
        latest = artwork.latest()
        return latest.number if latest else None

    def get_latest_status(self, artwork):
        latest = artwork.latest()
        return latest.status if latest else ""


class ArtworkViewSet(AgreedWithMixin, AuditableViewSetMixin, viewsets.ModelViewSet):
    """Read and written as the customer it is for, as a rate contract is."""

    queryset = Artwork.objects.select_related("customer", "item")
    serializer_class = ArtworkSerializer
    search_fields = ["title", "customer__name", "item__sku", "item__name"]
    filter_fields = ["customer", "item", "is_active"]
    ordering_fields = ["title"]
    action_permission_map = {"release_check": "sales.view_artwork"}

    @action(detail=False, methods=["get"])
    def release_check(self, request):
        """What the gate before a production order's release says for a bag, and the customer if one is named."""
        item = record_or_404(Artwork._meta.get_field("item").related_model, request.query_params.get("item"),
                             "item")
        customer = record_or_404(Party, request.query_params.get("customer"), "customer", optional=True)
        try:
            refuse_unapproved_artwork(item, customer)
        except ValidationError as refused:
            return Response({"clear": False, "said": " ".join(refused.messages)})
        return Response({"clear": True, "said": ""})


class ArtworkVersionSerializer(ModelSerializer):
    artwork_title = serializers.CharField(source="artwork.title", read_only=True)
    customer_name = serializers.CharField(source="artwork.customer.name", read_only=True)
    is_latest = serializers.SerializerMethodField()

    class Meta:
        model = ArtworkVersion
        fields = ["id", "artwork", "artwork_title", "customer_name", "number", "changes", "file_reference",
                  "status", "sent_on", "decided_on", "decided_by", "decision_note", "is_latest"]
        read_only_fields = ["number", "status", "sent_on", "decided_on", "decided_by", "decision_note"]

    def get_is_latest(self, version):
        return version.artwork.latest().pk == version.pk


class ArtworkVersionViewSet(AgreedWithMixin, AuditableViewSetMixin, viewsets.ModelViewSet):
    customer_path = "artwork__customer"
    queryset = ArtworkVersion.objects.select_related("artwork", "artwork__customer")
    serializer_class = ArtworkVersionSerializer
    filter_fields = ["artwork", "status"]
    search_fields = ["artwork__title", "changes", "decided_by"]
    ordering_fields = ["number"]
    action_permission_map = {
        "send": "sales.change_artworkversion", "unsend": "sales.change_artworkversion",
        "decide": "sales.decide_artworkversion", "withdraw_decision": "sales.decide_artworkversion",
    }

    def _answer(self, version):
        version.refresh_from_db()
        return Response(self.get_serializer(version).data)

    @action(detail=True, methods=["post"])
    def send(self, request, pk=None):
        takes_only(request.data, "on_date")
        version = self.get_object()
        version.send(request.data.get("on_date"))
        return self._answer(version)

    @action(detail=True, methods=["post"])
    def unsend(self, request, pk=None):
        takes_only(request.data)
        version = self.get_object()
        version.unsend()
        return self._answer(version)

    @action(detail=True, methods=["post"])
    def decide(self, request, pk=None):
        takes_only(request.data, "approved", "by", "note", "on_date")
        version = self.get_object()
        version.decide(flag(request.data, "approved", False), str(request.data.get("by", "")),
                       str(request.data.get("note", "")), request.data.get("on_date"))
        return self._answer(version)

    @action(detail=True, methods=["post"])
    def withdraw_decision(self, request, pk=None):
        takes_only(request.data, "note")
        version = self.get_object()
        version.withdraw_decision(str(request.data.get("note", "")))
        return self._answer(version)
