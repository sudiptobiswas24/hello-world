"""Half-pair punches over the API (O734): listed, dismissed with a reason, reopened."""

from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api import ModelSerializer, flag, takes_only
from apps.core.audit import AuditableViewSetMixin

from .payroll_views import _run
from .punches import HalfPunch, open_half_punches


class HalfPunchSerializer(ModelSerializer):
    employee_number = serializers.CharField(source="employee.employee_number", read_only=True)
    employee_name = serializers.CharField(source="employee.party.name", read_only=True)
    open = serializers.SerializerMethodField()

    class Meta:
        model = HalfPunch
        fields = ["id", "employee", "employee_number", "employee_name", "on", "time_in", "time_out", "dismissed_at",
                  "dismissed_reason", "open"]
        read_only_fields = ["employee", "on"]

    def get_open(self, obj):
        return obj.is_open()


class HalfPunchViewSet(AuditableViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """Made by the punch file only; ?open=true lists those the morning checks count."""

    queryset = HalfPunch.objects.select_related("employee__party")
    serializer_class = HalfPunchSerializer
    filter_fields = ["employee"]
    search_fields = ["employee__employee_number", "employee__party__name"]
    date_field = "on"
    extra_params = ["open"]
    action_permission_map = {"dismiss": "hr.dismiss_halfpunch", "reopen": "hr.dismiss_halfpunch"}

    def get_queryset(self):
        queryset = super().get_queryset()
        if flag(self.request.query_params, "open", False):
            queryset = queryset.filter(pk__in=open_half_punches().values("pk"))
        return queryset

    @action(detail=True, methods=["post"])
    def dismiss(self, request, pk=None):
        takes_only(request.data, "reason")
        punch = self.get_object()
        _run(punch.dismiss, request.data.get("reason", ""))
        return Response(self.get_serializer(HalfPunch.objects.get(pk=punch.pk)).data)

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        takes_only(request.data)
        punch = self.get_object()
        _run(punch.reopen)
        return Response(self.get_serializer(HalfPunch.objects.get(pk=punch.pk)).data)
