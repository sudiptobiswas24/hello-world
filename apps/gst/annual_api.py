"""
GSTR-9 and GSTR-9C (annual.py) and the statutory calendar (duedates.py) over the API.

  GET      /api/gst/annual/return/?year=2025-26           the annual return, table by table, and its rows for the screen
  GET      /api/gst/annual/return/json/?year=2025-26      the portal's JSON, a file to check in the offline tool
  GET      /api/gst/annual/reconciliation/?year=2025-26   the reconciliation statement and its rows
  GET/POST /api/gst/annual-returns/                       the annual returns as filed: recorded once, never edited
  GET      /api/gst/calendar/?start=&end=                 every due in the span, with what is unfiled or unpaid for it

The returns take the permission every return takes (gst.compile_returns); the calendar is read by whoever reads
the due dates (accounting.view_duedaterule), since it shows only what is filed and paid, never a party's figures.
"""

import datetime

from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import HttpResponse
from rest_framework import mixins, serializers, viewsets
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.core.api import ModelSerializer
from apps.core.audit import AuditableViewSetMixin
from django.utils import timezone

from .annual import (
    AnnualReturnFiled, gstr9_json, gstr9_rows, gstr9c_rows, reported_gstr9, reported_gstr9c, year_label, year_start)
from .views import CanCompileReturns


def _year(request):
    text = request.query_params.get("year")
    if not text:
        raise DRFValidationError({"year": ["Give the financial year, as 2025-26."]})
    try:
        return year_start(text)
    except DjangoValidationError as exc:
        raise DRFValidationError({"year": exc.messages})


class Gstr9View(APIView):
    permission_classes = [IsAuthenticated, CanCompileReturns]

    def get(self, request):
        start = _year(request)
        try:
            result = reported_gstr9(start)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(result | {"rows": gstr9_rows(result)})


class Gstr9JsonView(APIView):
    """Written here, not by the renderer: the tool reads numbers, and each amount goes out exact (O728)."""

    permission_classes = [IsAuthenticated, CanCompileReturns]

    def get(self, request):
        from .returns import gstr1_json_text

        start = _year(request)
        try:
            payload = gstr9_json(reported_gstr9(start))
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        response = HttpResponse(gstr1_json_text(payload), content_type="application/json")
        response["Content-Disposition"] = f'attachment; filename="GSTR9_{payload["gstin"]}_{year_label(start)}.json"'
        return response


class Gstr9cView(APIView):
    permission_classes = [IsAuthenticated, CanCompileReturns]

    def get(self, request):
        start = _year(request)
        try:
            result = reported_gstr9c(start)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response(result | {"rows": gstr9c_rows(result)})


class AnnualReturnFiledSerializer(ModelSerializer):
    return_label = serializers.CharField(source="get_return_name_display", read_only=True)
    year = serializers.SerializerMethodField()
    figures_kept = serializers.SerializerMethodField()

    class Meta:
        model = AnnualReturnFiled
        fields = ["id", "return_name", "return_label", "year_start", "year", "filed_on", "arn", "figures_kept",
                  "not_kept"]
        read_only_fields = ["not_kept"]

    def get_year(self, row) -> str:
        return year_label(row.year_start)

    def get_figures_kept(self, row) -> bool:
        return row.figures is not None


class AnnualReturnFiledViewSet(AuditableViewSetMixin, mixins.CreateModelMixin, mixins.ListModelMixin,
                               mixins.RetrieveModelMixin, viewsets.GenericViewSet):
    """An annual return as filed on the portal: recorded once, its figures kept as compiled then; never edited."""

    queryset = AnnualReturnFiled.objects.all()
    serializer_class = AnnualReturnFiledSerializer
    filter_fields = ["return_name", "year_start"]
    search_fields = ["arn"]
    date_field = "filed_on"


class CanReadDueDates(BasePermission):
    def has_permission(self, request, view):
        return request.user.has_perm("accounting.view_duedaterule")


class CalendarView(APIView):
    """GET ?start=YYYY-MM-DD&end=YYYY-MM-DD (by default this month and the next): every due, in date order."""

    permission_classes = [IsAuthenticated, CanReadDueDates]

    def get(self, request):
        from apps.accounting.dated_rates import add_months, month_end

        from .duedates import calendar

        today = timezone.localdate()
        try:
            start = datetime.date.fromisoformat(request.query_params.get("start") or today.replace(day=1).isoformat())
            default_end = add_months(today.replace(day=1), 1)
            end = datetime.date.fromisoformat(request.query_params.get("end")
                                              or month_end(default_end.year, default_end.month).isoformat())
        except ValueError:
            raise DRFValidationError({"start": ["Give start and end as YYYY-MM-DD."]})
        try:
            rows = calendar(start, end, as_of=today)
        except DjangoValidationError as exc:
            raise DRFValidationError(exc.messages)
        return Response({"start": start, "end": end, "as_of": today, "rows": rows})
