"""The books of numbers set aside for when the server is down, and their spoiled leaves (g117)."""

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from .api import ModelSerializer, takes_only
from .audit import AuditableViewSetMixin
from .downtime import DowntimeBook, SpoiledLeaf


class SpoiledLeafSerializer(ModelSerializer):
    class Meta:
        model = SpoiledLeaf
        fields = ["id", "number", "on_date", "reason"]
        read_only_fields = fields


class DowntimeBookSerializer(ModelSerializer):
    first_number = serializers.CharField(read_only=True)
    last_number = serializers.CharField(read_only=True)
    entered_back = serializers.SerializerMethodField()
    spoiled = SpoiledLeafSerializer(many=True, read_only=True)
    issued_by = serializers.SerializerMethodField()

    class Meta:
        model = DowntimeBook
        fields = ["id", "kind", "year", "first", "last", "first_number", "last_number", "note", "entered_back",
                  "spoiled", "issued_by", "created_at"]
        read_only_fields = fields
        read_back_lists = ["entered_back"]

    def get_entered_back(self, book):
        """The numbers of it entered back so far (invoices only, for now)."""
        return list(book.invoices.order_by("number").values_list("number", flat=True))

    def get_issued_by(self, book):
        return book.created_by.get_username() if book.created_by_id else ""


class DowntimeBookViewSet(AuditableViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """A book is issued (issue) and its leaves spoiled (spoil); nothing else changes one."""

    queryset = DowntimeBook.objects.prefetch_related("spoiled", "invoices")
    serializer_class = DowntimeBookSerializer
    filter_fields = ["kind", "year"]
    search_fields = ["note"]
    ordering_fields = ["year", "first"]
    action_permission_map = {"issue": "core.issue_downtimebook", "spoil": "core.view_downtimebook"}

    @action(detail=False, methods=["post"])
    def issue(self, request):
        """{kind, count, note}: that many numbers of the kind's downtime series set aside, as one book."""
        takes_only(request.data, "count", "kind", "note")
        try:
            book = DowntimeBook.issue(request.data.get("kind") or "sales.invoice", request.data.get("count"),
                                      request.user, note=request.data.get("note") or "")
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(book).data, status=201)

    @action(detail=True, methods=["post"])
    def spoil(self, request, pk=None):
        """{number, on_date, reason}: a leaf of this book spoiled on paper, counted cancelled in its series."""
        takes_only(request.data, "number", "on_date", "reason")
        book = self.get_object()
        try:
            book.spoil(request.data.get("number") or "", request.user, request.data.get("on_date"),
                       request.data.get("reason") or "")
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(self.get_serializer(DowntimeBook.objects.get(pk=book.pk)).data, status=201)
