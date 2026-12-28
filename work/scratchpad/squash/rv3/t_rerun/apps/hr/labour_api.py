"""Comp-off grants and the month's muster roll, wages and overtime registers over the API (L35)."""

from django.core.exceptions import PermissionDenied
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.core.api import ModelSerializer, takes_only
from apps.core.audit import AuditableViewSetMixin
from apps.core.models import to_date

from .compoff import CompOffGrant
from .labour_registers import muster_roll, overtime_register, wages_register
from .payroll_views import _run


class CompOffGrantSerializer(ModelSerializer):
    employee_number = serializers.CharField(source="employee.employee_number", read_only=True)
    employee_name = serializers.CharField(source="employee.party.name", read_only=True)

    class Meta:
        model = CompOffGrant
        fields = ["id", "employee", "employee_number", "employee_name", "worked_on", "earned_by", "hours", "days",
                  "take_by", "note", "voided_at"]


class CompOffViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """Granted as earned, voided, never changed or deleted."""

    queryset = CompOffGrant.objects.select_related("employee__party")
    serializer_class = CompOffGrantSerializer
    filter_fields = ["employee", "earned_by"]
    search_fields = ["employee__employee_number", "employee__party__name", "note"]
    date_field = "worked_on"
    http_method_names = ["get", "post", "head", "options"]
    action_permission_map = {"void": "hr.void_compoffgrant"}

    def perform_create(self, serializer):
        _run(super().perform_create, serializer)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data)
        grant = self.get_object()
        _run(grant.void)
        return Response(self.get_serializer(CompOffGrant.objects.get(pk=grant.pk)).data)


# What each register is read with: who keeps attendance reads the roll and the overtime; the wages, who reads pay.
REGISTERS = {
    "muster": (muster_roll, "hr.view_attendanceday"),
    "wages": (wages_register, "hr.view_payslip"),
    "overtime": (overtime_register, "hr.view_attendanceday"),
}


class LabourRegistersView(viewsets.ViewSet):
    """GET ?kind=muster|wages|overtime&month=YYYY-MM: the month's register, read off what was recorded and posted."""

    permission_classes = [IsAuthenticated]

    def list(self, request):
        kind = request.query_params.get("kind", "")
        if kind not in REGISTERS:
            raise DRFValidationError({"kind": ["Say which register: muster, wages or overtime."]})
        build, permission = REGISTERS[kind]
        if not request.user.has_perm(permission):
            raise PermissionDenied
        month = request.query_params.get("month", "")
        day = to_date(f"{month}-01") if len(month) == 7 else None
        if day is None:
            raise DRFValidationError({"month": ["Give the month as YYYY-MM."]})
        found = build(day)
        return Response({"kind": kind, "month": month, **found})
