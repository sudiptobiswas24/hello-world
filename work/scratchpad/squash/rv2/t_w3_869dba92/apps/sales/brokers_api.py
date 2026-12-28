"""
Brokers over the API (brokers.py): their schemes, what each invoice accrued for them, and their bills.

    /api/sales/broker-schemes/                      kept by the sales manager
    /api/sales/broker-commissions/                  accrued and taken back, read only (?broker=, ?unbilled=true)
    /api/sales/broker-commissions/owed/             each broker: accrued, taken back, billed, TDS, still to bill
    /api/sales/broker-bills/                        read
    POST /api/sales/broker-bills/bill/ {broker, bill_date, reference}   accounts bill what is accrued
    POST /api/sales/broker-bills/{id}/void/ {reason, on_date?}
"""

from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api import ModelSerializer, flag, record_or_404, takes_only
from apps.core.audit import AuditableViewSetMixin
from apps.core.models import Party

from .brokers import BrokerBill, BrokerCommission, BrokerScheme, brokers_owed


class BrokerSchemeSerializer(ModelSerializer):
    class Meta:
        model = BrokerScheme
        fields = ["id", "code", "name", "basis", "rate", "is_active"]


class BrokerSchemeViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = BrokerScheme.objects.all()
    serializer_class = BrokerSchemeSerializer
    search_fields = ["code", "name"]
    filter_fields = ["is_active", "basis"]
    ordering_fields = ["code"]


class BrokerCommissionSerializer(ModelSerializer):
    broker_name = serializers.CharField(source="broker.name", read_only=True)
    invoice_number = serializers.CharField(source="invoice.number", read_only=True)
    bill_number = serializers.CharField(source="broker_bill.number", read_only=True, default="")

    class Meta:
        model = BrokerCommission
        fields = ["id", "invoice", "invoice_number", "broker", "broker_name", "date", "basis", "rate", "value",
                  "quantity", "amount", "takes_back", "broker_bill", "bill_number"]
        read_only_fields = fields


class BrokerCommissionViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = BrokerCommission.objects.select_related("broker", "invoice", "broker_bill")
    serializer_class = BrokerCommissionSerializer
    search_fields = ["broker__name", "invoice__number"]
    filter_fields = ["broker", "broker_bill", "invoice"]
    date_field = "date"
    ordering_fields = ["date"]
    extra_params = ("unbilled",)

    def filter_queryset(self, queryset):
        queryset = super().filter_queryset(queryset)
        if flag(self.request.query_params, "unbilled", False):
            queryset = queryset.filter(broker_bill__isnull=True)
        return queryset

    @action(detail=False, methods=["get"])
    def owed(self, request):
        return Response(brokers_owed(request.query_params.get("as_of")))


class BrokerBillSerializer(ModelSerializer):
    broker_name = serializers.CharField(source="broker.name", read_only=True)
    section_code = serializers.CharField(source="section.code", read_only=True)
    net = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    caught_up_by_number = serializers.CharField(source="caught_up_by.number", read_only=True, default="")

    class Meta:
        model = BrokerBill
        fields = ["id", "number", "broker", "broker_name", "bill_date", "reference", "amount", "section",
                  "section_code", "tds_rate", "pan", "tds_base", "tds_amount", "net", "caught_up_by",
                  "caught_up_by_number", "journal_entry", "voided_entry", "voided_on", "void_reason"]
        read_only_fields = fields


class BrokerBillViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = BrokerBill.objects.select_related("broker", "section", "caught_up_by")
    serializer_class = BrokerBillSerializer
    search_fields = ["number", "reference", "broker__name"]
    filter_fields = ["broker", "voided_entry__isnull"]
    date_field = "bill_date"
    ordering_fields = ["bill_date", "number"]
    action_permission_map = {"bill": "sales.add_brokerbill", "void": "sales.change_brokerbill"}

    @action(detail=False, methods=["post"])
    def bill(self, request):
        """{broker, bill_date, reference}: everything accrued for the broker up to the day, billed, TDS deducted."""
        takes_only(request.data, "broker", "bill_date", "reference")
        broker = record_or_404(Party, request.data.get("broker"), "broker")
        bill = BrokerBill.bill(broker, request.data.get("bill_date"), str(request.data.get("reference", "")),
                               user=request.user)
        return Response(self.get_serializer(bill).data, status=201)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        takes_only(request.data, "reason", "on_date")
        bill = self.get_object()
        bill.void(str(request.data.get("reason", "")), request.data.get("on_date"))
        return Response(self.get_serializer(bill).data)
