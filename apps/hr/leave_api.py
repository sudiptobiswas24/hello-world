"""
Leave policies, each person's allowance where it differs, and the leave year's end (O719): made and changed
here, as the admin makes them, so a fresh install can run leave without the demo.
"""
from rest_framework import mixins, serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api import ModelSerializer
from apps.core.audit import AuditableViewSetMixin

from .leave_year import LeaveYearClose, LeaveYearCloseLine
from .models import LeaveEntitlement, LeavePolicy
from .payroll_views import _run


class LeavePolicySerializer(ModelSerializer):
    class Meta:
        model = LeavePolicy
        fields = ["id", "code", "name", "leave_type", "annual_days", "accrues_monthly", "carry_over_limit",
                  "allows_negative", "is_paid", "sandwich", "is_active"]


class LeavePolicyViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """The allowances a leave request may draw on: made and changed here and in the admin (O719)."""

    queryset = LeavePolicy.objects.order_by("code")
    serializer_class = LeavePolicySerializer
    search_fields = ["code", "name"]
    filter_fields = ["leave_type", "is_active"]

    def perform_create(self, serializer):
        _run(super().perform_create, serializer)

    def perform_update(self, serializer):
        _run(super().perform_update, serializer)


class LeaveEntitlementSerializer(ModelSerializer):
    employee_name = serializers.CharField(source="employee.party.name", read_only=True)
    policy_code = serializers.CharField(source="policy.code", read_only=True)

    class Meta:
        model = LeaveEntitlement
        fields = ["id", "employee", "policy", "year", "days", "carried_over", "note", "employee_name", "policy_code"]


class LeaveEntitlementViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """One person's allowance for a year where it differs from the policy, and the carry into it."""

    queryset = LeaveEntitlement.objects.select_related("employee__party", "policy")
    serializer_class = LeaveEntitlementSerializer
    filter_fields = ["employee", "policy", "year"]
    search_fields = ["employee__party__name", "policy__code", "note"]
    ordering_fields = ["year"]

    def perform_create(self, serializer):
        _run(super().perform_create, serializer)

    def perform_update(self, serializer):
        _run(super().perform_update, serializer)

    def perform_destroy(self, instance):
        _run(super().perform_destroy, instance)


class LeaveYearCloseLineSerializer(ModelSerializer):
    employee_name = serializers.CharField(source="employee.party.name", read_only=True)

    class Meta:
        model = LeaveYearCloseLine
        fields = ["id", "employee", "employee_name", "entitled", "taken", "balance", "carried", "lapsed",
                  "carried_before", "made_entitlement"]
        read_only_fields = fields


class LeaveYearCloseSerializer(ModelSerializer):
    policy_code = serializers.CharField(source="policy.code", read_only=True)
    lines = LeaveYearCloseLineSerializer(many=True, read_only=True)

    class Meta:
        model = LeaveYearClose
        fields = ["id", "policy", "policy_code", "year", "reopened_at", "reopened_by", "created_at", "lines"]
        read_only_fields = ["reopened_at", "reopened_by", "created_at"]

    def create(self, validated_data):
        """Made by closing the year, never by writing the row: the close reads every balance and carries it."""
        return LeaveYearClose.close(validated_data["policy"], validated_data["year"],
                                    by=validated_data.get("created_by"))


class LeaveYearCloseViewSet(AuditableViewSetMixin, mixins.CreateModelMixin, viewsets.ReadOnlyModelViewSet):
    """
    A year closed under a policy: made by closing it (POST policy and year), undone by reopening it. Never
    edited or deleted: what carried and lapsed is a fact of the day it was closed.
    """

    queryset = LeaveYearClose.objects.select_related("policy").prefetch_related("lines__employee__party")
    serializer_class = LeaveYearCloseSerializer
    filter_fields = ["policy", "year"]
    action_permission_map = {"reopen": "hr.reopen_leaveyearclose"}

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        close = self.get_object()
        _run(close.reopen, by=request.user)
        return Response(self.get_serializer(close).data)


# -- pay revisions dated back into paid months (O720) ---------------------------------------------------------

from .arrears import ArrearsMonth, PayRevision  # noqa: E402


class ArrearsMonthSerializer(ModelSerializer):
    received_in = serializers.SerializerMethodField()

    def get_received_in(self, row) -> int | None:
        return row.received_in()

    class Meta:
        model = ArrearsMonth
        fields = ["id", "period_start", "period_end", "paid", "due", "arrears", "tax_year", "paid_on", "received_in"]
        read_only_fields = fields


class PayRevisionSerializer(ModelSerializer):
    employee_name = serializers.CharField(source="employee.party.name", read_only=True)
    component_code = serializers.CharField(source="component.code", read_only=True)
    # The component by name on its own record: the form's list offers only components with an open rate, so one
    # whose rate has since ended read "#1" (review of hr10).
    component_name = serializers.CharField(source="component.name", read_only=True)
    months = ArrearsMonthSerializer(many=True, read_only=True)

    class Meta:
        model = PayRevision
        fields = ["id", "employee", "component", "amount", "effective_from", "note", "replaced", "replaced_amount",
                  "new_rate", "withdrawn_at", "withdrawn_by", "employee_name", "component_code", "component_name",
                  "months"]
        read_only_fields = ["replaced", "replaced_amount", "new_rate", "withdrawn_at", "withdrawn_by"]


class PayRevisionViewSet(AuditableViewSetMixin, mixins.CreateModelMixin, viewsets.ReadOnlyModelViewSet):
    """
    A rise dated back into paid months: entered (POST), read with its months of arrears and the tax year each
    belongs to (section 89), and withdrawn before a posted run pays them. Never edited or deleted.
    """

    queryset = PayRevision.objects.select_related("employee__party", "component").prefetch_related(
        "months__paid_on__run")
    serializer_class = PayRevisionSerializer
    filter_fields = ["employee", "component"]
    search_fields = ["employee__party__name", "employee__employee_number"]
    date_field = "effective_from"
    action_permission_map = {"withdraw": "hr.withdraw_payrevision"}

    @action(detail=True, methods=["post"])
    def withdraw(self, request, pk=None):
        revision = self.get_object()
        _run(revision.withdraw, by=request.user)
        return Response(self.get_serializer(revision).data)
