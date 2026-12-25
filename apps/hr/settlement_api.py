"""The leaver's full-and-final settlement over the API (L34): previewed, posted, paid, voided."""

from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response

from apps.core.api import ModelSerializer, takes_only
from apps.core.audit import AuditableViewSetMixin
from apps.core.models import Company, to_date

from .models import Employee
from .payroll_views import _run
from .settlement import FullAndFinalSettlement, SettlementRecovery, figures, work_out


class SettlementRecoverySerializer(ModelSerializer):
    advance_label = serializers.CharField(source="advance.label", read_only=True)
    # The advance's own figures, for the screen to say in its own forms (hr12), as the worksheet does.
    kind = serializers.CharField(source="advance.get_kind_display", read_only=True)
    given = serializers.DecimalField(source="advance.amount", max_digits=18, decimal_places=2, read_only=True)
    recover_from = serializers.DateField(source="advance.recover_from", read_only=True)

    class Meta:
        model = SettlementRecovery
        fields = ["id", "advance", "advance_label", "kind", "given", "recover_from", "amount"]


class SettlementSerializer(ModelSerializer):
    number = serializers.CharField(source="employee.employee_number", read_only=True)
    name = serializers.CharField(source="employee.party.name", read_only=True)
    recoveries = SettlementRecoverySerializer(many=True, read_only=True)
    paid = serializers.SerializerMethodField()
    days_late = serializers.SerializerMethodField()
    payment_number = serializers.CharField(source="payment.number", read_only=True, default=None)
    # What Pay may be paid by and what Money paid is opened with: a payment out to this party against net pay
    # payable. Pay offered every payment, receipts and drafts included (hr0).
    employee_party = serializers.IntegerField(source="employee.party_id", read_only=True)
    net_pay_account = serializers.SerializerMethodField()

    class Meta:
        model = FullAndFinalSettlement
        fields = ["id", "employee", "number", "name", "reason", "notice_required_days", "notice_given_on",
                  "notice_by", "date", "memo", "left_on", "due_on", "wages", "leave_days", "leave_encashment",
                  "leave_exempt", "notice_short_days", "notice_pay", "notice_owed", "notice_recovery",
                  "gratuity_years", "gratuity", "gratuity_figure", "bonus_year", "bonus", "bonus_accrued",
                  "last_payslip", "last_salary", "taxable", "tds", "tds_account", "net", "kept_terms",
                  "journal_entry", "payment", "payment_number", "voided_at", "voided_entry", "recoveries", "paid",
                  "days_late", "employee_party", "net_pay_account"]

    def get_paid(self, obj):
        return obj.is_paid()

    def get_days_late(self, obj):
        return obj.days_late()

    def get_net_pay_account(self, obj):
        # Where the net is owed now, as Pay checks it (FullAndFinalSettlement.pay asks _net_pay_account).
        return Company.get().net_pay_account_id


class SettlementViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """Posted as made: voided, never changed; paid by a payment out against net pay payable."""

    queryset = FullAndFinalSettlement.objects.select_related("employee__party", "payment").prefetch_related(
        "recoveries__advance")
    serializer_class = SettlementSerializer
    filter_fields = ["employee"]
    date_field = "left_on"
    http_method_names = ["get", "post", "head", "options"]
    action_permission_map = {"void": "hr.void_fullandfinalsettlement", "pay": "hr.pay_fullandfinalsettlement",
                             "preview": "hr.view_fullandfinalsettlement"}

    def perform_create(self, serializer):
        _run(super().perform_create, serializer)

    @action(detail=False, methods=["get"])
    def preview(self, request):
        """What a settlement would pay and take for `employee`, on the notice given, without posting it."""
        params = request.query_params
        if not params.get("employee"):
            raise DRFValidationError({"employee": "Say whose settlement."})
        employee = get_object_or_404(Employee.objects.select_related("party"), pk=params.get("employee"))
        try:
            days = int(params.get("notice_required_days") or 0)
        except ValueError:
            raise DRFValidationError({"notice_required_days": "A whole number of days."})
        found = _run(work_out, employee, params.get("reason", ""), days, to_date(params.get("notice_given_on")),
                     params.get("notice_by", ""))
        return Response(figures(found))

    @action(detail=True, methods=["post"])
    def pay(self, request, pk=None):
        takes_only(request.data, "payment")
        from apps.accounting.models import Payment

        settlement = self.get_object()
        payment = get_object_or_404(Payment, pk=request.data.get("payment"))
        _run(settlement.pay, payment)
        return Response(self.get_serializer(FullAndFinalSettlement.objects.get(pk=settlement.pk)).data)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "on_date")
        settlement = self.get_object()
        _run(settlement.void, on_date=to_date(request.data.get("on_date")))
        return Response(self.get_serializer(FullAndFinalSettlement.objects.get(pk=settlement.pk)).data)
