"""
Advance Authorisation and EPCG licences over the API (L37): the obligation rules, the licences with what they
imported and what discharged them, the list of obligations near their end, and duty paid by RoDTEP scrip.
"""

from django.utils import timezone
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from apps.core.api import ModelSerializer, money_amount, record_or_404, takes_only
from apps.core.audit import AuditableViewSetMixin
from apps.core.models import to_date
from apps.core.permissions import RequiredPermission

from .licences import BillScripPayment, Licence, LicenceExport, ObligationRule, obligations, pay_duty_with_scrip
from .models import Bill


def _day(value, name):
    from django.core.exceptions import ValidationError

    try:
        return to_date(value)
    except ValidationError as exc:
        raise DRFValidationError({name: exc.messages}) from None


class ObligationRuleSerializer(ModelSerializer):
    class Meta:
        model = ObligationRule
        fields = ["id", "kind", "valid_from", "months", "multiple", "first_block_months", "first_block_percent",
                  "citation", "confirmed"]


class ObligationRuleViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """How long a licence has to export, and EPCG's multiple and first block, from a day, with the source."""

    serializer_class = ObligationRuleSerializer
    queryset = ObligationRule.objects.all()
    filter_fields = ["kind"]
    search_fields = ["citation"]
    ordering_fields = ["valid_from"]


class LicenceSerializer(ModelSerializer):
    eo_unit_code = serializers.CharField(source="eo_unit.code", read_only=True, default="")
    import_unit_code = serializers.CharField(source="import_unit.code", read_only=True, default="")
    rule_text = serializers.StringRelatedField(source="rule")
    rule_confirmed = serializers.BooleanField(source="rule.confirmed", read_only=True, default=False)
    imported_cif = serializers.SerializerMethodField()
    imported_quantity = serializers.SerializerMethodField()
    duty_saved = serializers.SerializerMethodField()
    obligation_value = serializers.SerializerMethodField()
    discharged_value = serializers.SerializerMethodField()
    discharged_quantity = serializers.SerializerMethodField()
    value_left = serializers.SerializerMethodField()
    quantity_left = serializers.SerializerMethodField()
    first_block_due = serializers.SerializerMethodField()
    first_block_short = serializers.SerializerMethodField()
    value_addition = serializers.SerializerMethodField()
    days_left = serializers.SerializerMethodField()
    met = serializers.SerializerMethodField()

    class Meta:
        model = Licence
        fields = ["id", "kind", "number", "issued_on", "applied_on", "port_code", "imports_until", "exempts_igst",
                  "export_product", "eo_value", "eo_quantity", "eo_unit", "eo_unit_code", "import_cif",
                  "import_quantity", "import_unit", "import_unit_code", "duty_saved_authorised", "eo_ends",
                  "extension_reference", "rule", "rule_text", "rule_confirmed", "multiple", "first_block_ends",
                  "first_block_percent", "status", "eodc_number", "redeemed_on", "reopened_because",
                  "imported_cif", "imported_quantity", "duty_saved", "obligation_value", "discharged_value",
                  "discharged_quantity", "value_left", "quantity_left", "first_block_due", "first_block_short",
                  "value_addition", "days_left", "met"]
        read_only_fields = ["rule", "multiple", "first_block_ends", "first_block_percent", "status", "eodc_number",
                            "redeemed_on", "reopened_because"]
        # Left empty, save() works the obligation's end out by the rule in force on the day of issue.
        extra_kwargs = {"eo_ends": {"required": False, "allow_null": True}}

    def _position(self, licence):
        if not hasattr(licence, "_position"):
            licence._position = licence.position()
        return licence._position

    def get_imported_cif(self, licence):
        return self._position(licence)["imported_cif"]

    def get_imported_quantity(self, licence):
        return self._position(licence)["imported_quantity"]

    def get_duty_saved(self, licence):
        return self._position(licence)["duty_saved"]

    def get_obligation_value(self, licence):
        return self._position(licence)["obligation_value"]

    def get_discharged_value(self, licence):
        return self._position(licence)["discharged_value"]

    def get_discharged_quantity(self, licence):
        return self._position(licence)["discharged_quantity"]

    def get_value_left(self, licence):
        return self._position(licence)["value_left"]

    def get_quantity_left(self, licence):
        return self._position(licence)["quantity_left"]

    def get_first_block_due(self, licence):
        return self._position(licence)["first_block_due"]

    def get_first_block_short(self, licence):
        return self._position(licence)["first_block_short"]

    def get_value_addition(self, licence):
        return self._position(licence)["value_addition"]

    def get_days_left(self, licence):
        return self._position(licence)["days_left"]

    def get_met(self, licence):
        return self._position(licence)["met"]


class LicenceViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """Advance Authorisation and EPCG licences, with their obligation and what discharged it; redeemed by the EODC."""

    serializer_class = LicenceSerializer
    queryset = Licence.objects.select_related("eo_unit", "import_unit", "rule")
    filter_fields = ["kind", "status"]
    search_fields = ["number", "export_product", "port_code"]
    date_field = "issued_on"
    ordering_fields = ["issued_on", "eo_ends", "number"]
    action_permission_map = {"redeem": "purchasing.redeem_licence", "reopen": "purchasing.redeem_licence"}

    @action(detail=True, methods=["post"])
    def redeem(self, request, pk=None):
        """{eodc_number, date}: the obligation met, DGFT's discharge certificate in hand."""
        takes_only(request.data, "date", "eodc_number")
        licence = self.get_object()
        licence.redeem(eodc_number=request.data.get("eodc_number") or "",
                       on_date=_day(request.data.get("date"), "date"))
        return Response(self.get_serializer(self.get_queryset().get(pk=licence.pk)).data)

    @action(detail=True, methods=["post"])
    def reopen(self, request, pk=None):
        """{reason}: redeemed in error, or the certificate withdrawn."""
        takes_only(request.data, "reason")
        licence = self.get_object()
        licence.reopen(reason=request.data.get("reason") or "")
        return Response(self.get_serializer(self.get_queryset().get(pk=licence.pk)).data)


class LicenceExportSerializer(ModelSerializer):
    sb_number = serializers.CharField(source="shipping_bill.sb_number", read_only=True)
    sb_date = serializers.DateField(source="shipping_bill.sb_date", read_only=True)
    port_code = serializers.CharField(source="shipping_bill.port_code", read_only=True)
    invoice = serializers.IntegerField(source="shipping_bill.invoice_id", read_only=True)
    invoice_number = serializers.CharField(source="shipping_bill.invoice.number", read_only=True)
    licence_number = serializers.CharField(source="licence.number", read_only=True)

    class Meta:
        model = LicenceExport
        fields = ["id", "licence", "licence_number", "shipping_bill", "sb_number", "sb_date", "port_code", "invoice",
                  "invoice_number", "fob_inr", "quantity"]
        # Left empty, save() counts all of the bill's FOB not counted under another licence.
        extra_kwargs = {"fob_inr": {"required": False, "allow_null": True}}


class LicenceExportViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """The shipping bills that discharge a licence's export obligation: changed or removed while it is open."""

    serializer_class = LicenceExportSerializer
    queryset = LicenceExport.objects.select_related("licence", "shipping_bill__invoice")
    filter_fields = ["licence", "shipping_bill"]
    search_fields = ["shipping_bill__sb_number", "licence__number"]
    ordering_fields = ["id"]


class ObligationsViewSet(viewsets.ViewSet):
    """
    GET /api/purchasing/export-obligations/?as_of=&within=: open licences still short whose obligation, or first
    block, ends within `within` days (90 by default) of the day asked, or has ended; the nearer due first.
    """

    permission_classes = [IsAuthenticated, RequiredPermission]
    required_permission = "purchasing.view_licence"

    def list(self, request):
        params = request.query_params
        as_of = _day(params.get("as_of"), "as_of") or timezone.localdate()
        within = params.get("within") or "90"
        if not str(within).isdigit():
            raise DRFValidationError({"within": ["Give a number of days."]})
        return Response(obligations(as_of=as_of, within_days=int(within)))


class BillScripPaymentSerializer(ModelSerializer):
    bill_number = serializers.CharField(source="bill.number", read_only=True)
    scrip = serializers.IntegerField(source="use.scrip_id", read_only=True)
    scrip_number = serializers.CharField(source="use.scrip.scrip_number", read_only=True)
    reversed = serializers.SerializerMethodField()

    class Meta:
        model = BillScripPayment
        fields = ["id", "bill", "bill_number", "use", "scrip", "scrip_number", "amount", "date", "reversed"]
        read_only_fields = fields

    def get_reversed(self, row):
        return row.use.reversed_entry_id is not None


class BillScripPaymentViewSet(AuditableViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """Basic customs duty on a bill of entry's duty bill paid from a RoDTEP scrip; reversed, the bill owes it again."""

    serializer_class = BillScripPaymentSerializer
    queryset = BillScripPayment.objects.select_related("bill", "use__scrip")
    filter_fields = ["bill", "bill__bill_of_entry"]
    search_fields = ["bill__number", "use__scrip__scrip_number"]
    date_field = "date"
    ordering_fields = ["date"]
    action_permission_map = {"pay": "purchasing.add_billscrippayment",
                             "reverse": "purchasing.change_billscrippayment"}

    @action(detail=False, methods=["post"])
    def pay(self, request):
        """{bill, scrip, amount, date}: part of a credited scrip spent on the bill's basic customs duty."""
        from apps.sales.incentives import IncentiveScrip

        takes_only(request.data, "amount", "bill", "date", "scrip")
        bill = record_or_404(Bill, request.data.get("bill"), "bill")
        scrip = record_or_404(IncentiveScrip, request.data.get("scrip"), "scrip")
        amount = money_amount(request.data, "amount")
        if amount is None:
            raise DRFValidationError({"amount": ["Say how much of the scrip pays the duty."]})
        row = pay_duty_with_scrip(bill, scrip, amount, on_date=_day(request.data.get("date"), "date"),
                                  by=request.user)
        return Response(self.get_serializer(row).data, status=201)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """{date}: the scrip's use reversed; the duty bill owes it again."""
        takes_only(request.data, "date")
        row = self.get_object()
        row.reverse(on_date=_day(request.data.get("date"), "date"))
        return Response(self.get_serializer(self.get_queryset().get(pk=row.pk)).data)
