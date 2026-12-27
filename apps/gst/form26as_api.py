"""
Form 26AS (form26as.py) over the API.

  GET    /api/gst/form26as/                          the statements kept, latest first (?financial_year=2026-27)
  POST   /api/gst/form26as/upload/                   {financial_year, text, file_name}: kept, carried and matched
  POST   /api/gst/form26as/{id}/match/               {}: match what is still free (a deduction recorded, a TAN named)
  DELETE /api/gst/form26as/{id}/                     only while nothing was matched on it or undone by it
  GET    /api/gst/form26as/reconcile/?financial_year=2026-27   the current statement against the books
  GET    /api/gst/form26as-matches/                  the matches, live and undone
  POST   /api/gst/form26as-matches/hand/             {entry, deduction}: a person pairs them
  POST   /api/gst/form26as-matches/{id}/undo/        {reason}: the match undone, the deduction unconfirmed if it did
  GET/POST/PATCH/DELETE /api/gst/deductor-tans/      the TAN register: a deductor's TAN and the customer it is

Keeping, matching and undoing confirm or unconfirm customers' deductions, so each takes the right to confirm them
(sales.change_customertds) beside its own.
"""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Count
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError as DRFValidationError
from rest_framework.response import Response

from apps.core.api import ModelSerializer, record_or_404, takes_only
from apps.core.audit import AuditableViewSetMixin, RowHeldViewSetMixin

from .form26as import (DeductorTan, Form26AS, Form26ASEntry, Form26ASMatch, financial_year_of, keep, match,
                       match_by_hand, reconcile)


def _may_confirm(request):
    if not request.user.has_perm("sales.change_customertds"):
        raise PermissionDenied("Matching Form 26AS confirms customers' deductions: it takes the right to confirm them.")


class Form26ASSerializer(ModelSerializer):
    entry_count = serializers.IntegerField(read_only=True)
    current = serializers.SerializerMethodField()
    kept_by = serializers.SerializerMethodField()

    class Meta:
        model = Form26AS
        fields = ["id", "financial_year", "pan", "assessee", "made_on", "file_name", "entry_count", "current",
                  "kept_by", "created_at"]
        read_only_fields = fields

    def get_current(self, row):
        return row.superseded_by() is None

    def get_kept_by(self, row):
        return row.created_by.get_username() if row.created_by_id else ""


class Form26ASViewSet(RowHeldViewSetMixin, mixins.ListModelMixin, mixins.RetrieveModelMixin,
                      mixins.DestroyModelMixin, viewsets.GenericViewSet):
    """The Forms 26AS kept: `upload` keeps one (and matches it), `match` matches again, `reconcile` reads a year."""

    queryset = Form26AS.objects.select_related("created_by").annotate(entry_count=Count("entries"))
    serializer_class = Form26ASSerializer
    filter_fields = ["financial_year"]
    ordering_fields = ["made_on"]
    date_field = "made_on"
    action_permission_map = {"upload": "gst.add_form26as", "match": "gst.add_form26asmatch",
                             "reconcile": "gst.view_form26as"}

    @action(detail=False, methods=["post"])
    def upload(self, request):
        takes_only(request.data, "file_name", "financial_year", "text")
        _may_confirm(request)
        statement, made = keep(str(request.data.get("financial_year") or ""), str(request.data.get("text") or ""),
                               file_name=str(request.data.get("file_name") or ""), user=request.user)
        data = self.get_serializer(self.get_queryset().get(pk=statement.pk)).data
        data["matched"] = len(made)
        return Response(data, status=201)

    @action(detail=True, methods=["post"])
    def match(self, request, pk=None):
        takes_only(request.data)
        _may_confirm(request)
        made = match(self.get_object(), user=request.user)
        return Response({"matched": len(made)})

    @action(detail=False, methods=["get"])
    def reconcile(self, request):
        from django.utils import timezone

        year = request.query_params.get("financial_year") or financial_year_of(timezone.localdate())
        try:
            return Response(reconcile(year))
        except DjangoValidationError as exc:
            raise DRFValidationError({"financial_year": exc.messages}) from None


class Form26ASMatchSerializer(ModelSerializer):
    statement = serializers.IntegerField(source="entry.statement_id", read_only=True)
    line = serializers.IntegerField(source="entry.line", read_only=True)
    deductor = serializers.CharField(source="entry.deductor", read_only=True)
    tan = serializers.CharField(source="entry.tan", read_only=True)
    section = serializers.CharField(source="entry.section", read_only=True)
    deducted = serializers.DecimalField(source="entry.deducted", max_digits=18, decimal_places=2, read_only=True)
    invoice_number = serializers.CharField(source="deduction.invoice.number", read_only=True)
    customer_name = serializers.CharField(source="deduction.invoice.customer.name", read_only=True)

    class Meta:
        model = Form26ASMatch
        fields = ["id", "entry", "statement", "line", "deductor", "tan", "section", "deducted", "deduction",
                  "invoice_number", "customer_name", "matched_on", "by_hand", "confirmed_here", "undone_on",
                  "undo_reason", "undone_by", "undone_by_statement", "created_at"]
        read_only_fields = fields


class Form26ASMatchViewSet(viewsets.ReadOnlyModelViewSet):
    """Entries of Form 26AS paired with deductions: `hand` pairs one, `undo` takes one back in words."""

    queryset = Form26ASMatch.objects.select_related("entry", "deduction__invoice__customer")
    serializer_class = Form26ASMatchSerializer
    filter_fields = ["entry", "deduction", "entry__statement", "undone_on__isnull"]
    search_fields = ["entry__tan", "entry__deductor", "deduction__invoice__number"]
    date_field = "matched_on"
    action_permission_map = {"hand": "gst.add_form26asmatch", "undo": "gst.change_form26asmatch"}

    @action(detail=False, methods=["post"])
    def hand(self, request):
        from apps.sales.tds import CustomerTds

        takes_only(request.data, "deduction", "entry")
        _may_confirm(request)
        entry = record_or_404(Form26ASEntry, request.data.get("entry"), "entry")
        deduction = record_or_404(CustomerTds, request.data.get("deduction"), "deduction")
        made = match_by_hand(entry, deduction, user=request.user)
        return Response(self.get_serializer(self.get_queryset().get(pk=made.pk)).data, status=201)

    @action(detail=True, methods=["post"])
    def undo(self, request, pk=None):
        takes_only(request.data, "reason")
        _may_confirm(request)
        row = self.get_object()
        row.undo(request.data.get("reason"), user=request.user)
        return Response(self.get_serializer(self.get_queryset().get(pk=row.pk)).data)


class DeductorTanSerializer(ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)

    class Meta:
        model = DeductorTan
        fields = ["id", "tan", "customer", "customer_name", "name", "created_at", "updated_at"]
        read_only_fields = ["id", "customer_name", "created_at", "updated_at"]


class DeductorTanViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """The TAN register: which customer a deductor's TAN in Form 26AS is."""

    queryset = DeductorTan.objects.select_related("customer")
    serializer_class = DeductorTanSerializer
    filter_fields = ["customer"]
    search_fields = ["tan", "name", "customer__name"]
    ordering_fields = ["tan"]
