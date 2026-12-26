"""
Export incentives over the API (L37): the rates as dated data, RoDTEP and drawback booked on shipping bills, drawback
received and shortfalls written off, the RoDTEP scrips with what they credit and what became of them.
"""

from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.response import Response

from apps.accounting.models import Account
from apps.core.api import ModelSerializer, money_amount, record_or_404, takes_only
from apps.core.audit import AuditableViewSetMixin
from apps.core.models import Party

from .exports_api import _day
from .incentives import (
    ExportIncentive, IncentiveClearing, IncentiveRate, IncentiveScrip, ScripLine, ScripStatus, ScripUse, UseKind,
    lapse, receive_drawback, sell, write_off,
)


class IncentiveRateSerializer(ModelSerializer):
    # Typed as the schedule prints it (5407.20.00); saved as its eight digits.
    tariff_code = serializers.CharField(max_length=12)

    class Meta:
        model = IncentiveRate
        fields = ["id", "scheme", "tariff_code", "valid_from", "rate_percent", "cap_per_unit", "cap_unit", "citation",
                  "confirmed"]


class IncentiveRateViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """RoDTEP and drawback rates by tariff line from a day, with their source: one an incentive read stands."""

    serializer_class = IncentiveRateSerializer
    queryset = IncentiveRate.objects.all()
    filter_fields = ["scheme", "tariff_code", "confirmed"]
    search_fields = ["tariff_code", "citation"]
    ordering_fields = ["valid_from", "tariff_code"]


# -- The incentive on a shipping bill -----------------------------------------------------------------------------


class ExportIncentiveSerializer(ModelSerializer):
    tariff_code = serializers.CharField(max_length=12, required=False, allow_blank=True)
    sb_number = serializers.CharField(source="shipping_bill.sb_number", read_only=True)
    sb_date = serializers.DateField(source="shipping_bill.sb_date", read_only=True)
    port_code = serializers.CharField(source="shipping_bill.port_code", read_only=True)
    invoice = serializers.IntegerField(source="shipping_bill.invoice_id", read_only=True)
    invoice_number = serializers.CharField(source="shipping_bill.invoice.number", read_only=True)
    customer_name = serializers.CharField(source="shipping_bill.invoice.customer.name", read_only=True)
    rate_text = serializers.StringRelatedField(source="rate")
    rate_confirmed = serializers.BooleanField(source="rate.confirmed", read_only=True)
    credited = serializers.SerializerMethodField()
    received = serializers.SerializerMethodField()
    written_off = serializers.SerializerMethodField()
    outstanding = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()

    class Meta:
        model = ExportIncentive
        fields = ["id", "shipping_bill", "sb_number", "sb_date", "port_code", "invoice", "invoice_number",
                  "customer_name", "scheme", "tariff_code", "quantity", "fob_inr", "booked_on", "rate", "rate_text",
                  "rate_confirmed", "rate_percent", "cap_per_unit", "cap_unit", "amount", "receivable_account",
                  "income_account", "journal_entry", "voided_on", "void_reason", "voided_entry", "credited",
                  "received", "written_off", "outstanding", "status"]
        read_only_fields = ["rate", "rate_percent", "cap_per_unit", "cap_unit", "amount", "receivable_account",
                            "income_account", "journal_entry", "voided_on", "void_reason", "voided_entry"]
        # The tariff line is read off the invoice when left out: save() refuses a twin, in words, after it has.
        validators = []
        # Left empty (an adder sends null for a box left alone), save() fills them: the bill's FOB not yet claimed
        # under the scheme, and today at the plant.
        extra_kwargs = {"fob_inr": {"required": False, "allow_null": True},
                        "booked_on": {"required": False, "allow_null": True}}

    def get_credited(self, row):
        return row.credited()

    def get_received(self, row):
        return row.cleared("received")

    def get_written_off(self, row):
        return row.cleared("written_off")

    def get_outstanding(self, row):
        return row.outstanding()

    def get_status(self, row):
        if row.voided_on:
            return "void"
        return "cleared" if row.outstanding() <= 0 else "open"


class ExportIncentiveViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """
    RoDTEP or drawback on a shipping bill, booked at its rate as it is made; never changed, voided while nothing
    cleared it. Drawback is received into the bank; what customs never credit is written off.
    """

    serializer_class = ExportIncentiveSerializer
    queryset = ExportIncentive.objects.select_related(
        "shipping_bill__invoice__customer", "rate").prefetch_related("scrip_lines__scrip", "clearings")
    http_method_names = ["get", "post", "head", "options"]
    filter_fields = ["scheme", "shipping_bill", "shipping_bill__invoice", "voided_on__isnull"]
    search_fields = ["shipping_bill__sb_number", "shipping_bill__invoice__number", "tariff_code"]
    date_field = "booked_on"
    ordering_fields = ["booked_on", "amount"]
    action_permission_map = {
        "void": "sales.change_exportincentive",
        "receive": "sales.add_incentiveclearing",
        "write_off": "sales.add_incentiveclearing",
    }

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        """{reason, date}: its entry reversed; the shipping bill free to book again."""
        takes_only(request.data, "date", "reason")
        row = self.get_object()
        row.void(reason=request.data.get("reason") or "", on_date=_day(request.data.get("date"), "date"))
        return Response(self.get_serializer(self.get_queryset().get(pk=row.pk)).data)

    @action(detail=True, methods=["post"])
    def receive(self, request, pk=None):
        """{amount, bank_account, date, reference}: drawback customs paid into the bank."""
        takes_only(request.data, "amount", "bank_account", "date", "reference")
        row = self.get_object()
        amount = money_amount(request.data, "amount")
        if amount is None:
            raise DRFValidationError({"amount": ["Say how much customs paid."]})
        bank = record_or_404(Account, request.data.get("bank_account"), "bank_account")
        receive_drawback(row, amount, bank, on_date=_day(request.data.get("date"), "date"),
                         reference=(request.data.get("reference") or "").strip()[:64], by=request.user)
        return Response(self.get_serializer(self.get_queryset().get(pk=row.pk)).data)

    @action(detail=True, methods=["post"])
    def write_off(self, request, pk=None):
        """{reason, date}: what customs never credited, written back off the income."""
        takes_only(request.data, "date", "reason")
        row = self.get_object()
        write_off(row, reason=request.data.get("reason") or "", on_date=_day(request.data.get("date"), "date"),
                  by=request.user)
        return Response(self.get_serializer(self.get_queryset().get(pk=row.pk)).data)


class IncentiveClearingSerializer(ModelSerializer):
    sb_number = serializers.CharField(source="incentive.shipping_bill.sb_number", read_only=True)
    account_name = serializers.StringRelatedField(source="account")
    reversed = serializers.SerializerMethodField()

    class Meta:
        model = IncentiveClearing
        fields = ["id", "incentive", "sb_number", "kind", "amount", "date", "account", "account_name", "reference",
                  "journal_entry", "reversed_entry", "reversed"]
        read_only_fields = fields

    def get_reversed(self, row):
        return row.reversed_entry_id is not None


class IncentiveClearingViewSet(AuditableViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """Drawback received and shortfalls written off; reversed when booked wrong."""

    serializer_class = IncentiveClearingSerializer
    queryset = IncentiveClearing.objects.select_related("incentive__shipping_bill", "account")
    filter_fields = ["incentive", "kind"]
    search_fields = ["reference", "incentive__shipping_bill__sb_number"]
    date_field = "date"
    ordering_fields = ["date"]
    action_permission_map = {"reverse": "sales.change_incentiveclearing"}

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """{date}: its entry reversed; the incentive outstanding again."""
        takes_only(request.data, "date")
        row = self.get_object()
        row.reverse(on_date=_day(request.data.get("date"), "date"))
        return Response(self.get_serializer(row).data)


# -- The RoDTEP scrip ---------------------------------------------------------------------------------------------


class IncentiveScripSerializer(ModelSerializer):
    account_name = serializers.StringRelatedField(source="account")
    face = serializers.SerializerMethodField()
    used = serializers.SerializerMethodField()
    balance = serializers.SerializerMethodField()

    class Meta:
        model = IncentiveScrip
        fields = ["id", "scrip_number", "scrip_date", "expires_on", "status", "account", "account_name",
                  "journal_entry", "voided_on", "void_reason", "voided_entry", "face", "used", "balance"]
        read_only_fields = ["status", "account", "journal_entry", "voided_on", "void_reason", "voided_entry"]

    def get_face(self, scrip):
        return scrip.face()

    def get_used(self, scrip):
        return scrip.used() if scrip.status == ScripStatus.CREDITED else 0

    def get_balance(self, scrip):
        return scrip.balance()


class IncentiveScripViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """RoDTEP e-scrips: the shipping bills each credits, credited and fixed, voided while nothing used it."""

    serializer_class = IncentiveScripSerializer
    queryset = IncentiveScrip.objects.select_related("account").prefetch_related("lines", "uses")
    filter_fields = ["status"]
    search_fields = ["scrip_number", "lines__incentive__shipping_bill__sb_number"]
    date_field = "scrip_date"
    ordering_fields = ["scrip_date", "expires_on"]
    action_permission_map = {"credit": "sales.credit_incentivescrip", "void": "sales.credit_incentivescrip"}

    def filter_queryset(self, queryset):
        return super().filter_queryset(queryset).distinct()

    @action(detail=True, methods=["post"])
    def credit(self, request, pk=None):
        takes_only(request.data)
        scrip = self.get_object()
        scrip.credit(by=request.user)
        return Response(self.get_serializer(self.get_queryset().get(pk=scrip.pk)).data)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        """{reason, date}: its entry reversed, its shipping bills outstanding again."""
        takes_only(request.data, "date", "reason")
        scrip = self.get_object()
        scrip.void(reason=request.data.get("reason") or "", on_date=_day(request.data.get("date"), "date"))
        return Response(self.get_serializer(self.get_queryset().get(pk=scrip.pk)).data)


class ScripLineSerializer(ModelSerializer):
    sb_number = serializers.CharField(source="incentive.shipping_bill.sb_number", read_only=True)
    sb_date = serializers.DateField(source="incentive.shipping_bill.sb_date", read_only=True)
    invoice_number = serializers.CharField(source="incentive.shipping_bill.invoice.number", read_only=True)
    booked = serializers.DecimalField(source="incentive.amount", max_digits=18, decimal_places=2, read_only=True)
    scrip_number = serializers.CharField(source="scrip.scrip_number", read_only=True)
    scrip_status = serializers.CharField(source="scrip.status", read_only=True)

    class Meta:
        model = ScripLine
        fields = ["id", "scrip", "scrip_number", "scrip_status", "incentive", "sb_number", "sb_date", "invoice_number",
                  "booked", "amount"]
        # Left empty, save() credits what the shipping bill's incentive still has outstanding.
        extra_kwargs = {"amount": {"required": False, "allow_null": True}}


class ScripLineViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    serializer_class = ScripLineSerializer
    queryset = ScripLine.objects.select_related("scrip", "incentive__shipping_bill__invoice")
    http_method_names = ["get", "post", "delete", "head", "options"]
    filter_fields = ["scrip", "incentive"]
    search_fields = ["incentive__shipping_bill__sb_number"]
    ordering_fields = ["id"]


class ScripUseSerializer(ModelSerializer):
    scrip_number = serializers.CharField(source="scrip.scrip_number", read_only=True)
    party_name = serializers.CharField(source="party.name", read_only=True, default="")
    bank_account_name = serializers.StringRelatedField(source="bank_account")
    loss = serializers.SerializerMethodField()
    reversed = serializers.SerializerMethodField()

    class Meta:
        model = ScripUse
        fields = ["id", "scrip", "scrip_number", "kind", "date", "face", "price", "loss", "bank_account",
                  "bank_account_name", "account", "party", "party_name", "reference", "journal_entry",
                  "reversed_entry", "reversed"]
        read_only_fields = fields

    def get_loss(self, use):
        """Sold below its face, or lapsed: what went to loss on scrips (below nothing, a premium)."""
        if use.kind == UseKind.SOLD:
            return use.face - use.price
        return use.face if use.kind == UseKind.LAPSED else None

    def get_reversed(self, use):
        return use.reversed_entry_id is not None


class ScripUseViewSet(AuditableViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """What became of each scrip: sold, lapsed, or spent on duty (from the bill of entry); reversed, never edited."""

    serializer_class = ScripUseSerializer
    queryset = ScripUse.objects.select_related("scrip", "party", "bank_account")
    filter_fields = ["scrip", "kind"]
    search_fields = ["scrip__scrip_number", "reference", "party__name"]
    date_field = "date"
    ordering_fields = ["date"]
    action_permission_map = {"sell": "sales.add_scripuse", "lapse": "sales.add_scripuse",
                             "reverse": "sales.change_scripuse"}

    @action(detail=False, methods=["post"])
    def sell(self, request):
        """{scrip, face, price, bank_account, date, buyer, reference}: part of a scrip transferred for money."""
        takes_only(request.data, "bank_account", "buyer", "date", "face", "price", "reference", "scrip")
        data = request.data
        scrip = record_or_404(IncentiveScrip, data.get("scrip"), "scrip")
        face, price = money_amount(data, "face"), money_amount(data, "price")
        if face is None:
            raise DRFValidationError({"face": ["Say how much of the scrip was sold."]})
        if price is None:
            raise DRFValidationError({"price": ["Say what the buyer paid."]})
        bank = record_or_404(Account, data.get("bank_account"), "bank_account")
        buyer = record_or_404(Party, data.get("buyer"), "buyer") if data.get("buyer") else None
        use = sell(scrip, face, price, bank, on_date=_day(data.get("date"), "date"), buyer=buyer,
                   reference=(data.get("reference") or "").strip()[:64], by=request.user)
        return Response(self.get_serializer(use).data, status=201)

    @action(detail=False, methods=["post"])
    def lapse(self, request):
        """{scrip, date}: what is left after its last day, written off."""
        takes_only(request.data, "date", "scrip")
        scrip = record_or_404(IncentiveScrip, request.data.get("scrip"), "scrip")
        use = lapse(scrip, on_date=_day(request.data.get("date"), "date"), by=request.user)
        return Response(self.get_serializer(use).data, status=201)

    @action(detail=True, methods=["post"])
    def reverse(self, request, pk=None):
        """{date}: booked wrong, its entry reversed; the scrip holds it again. Duty paid is reversed on its bill."""
        takes_only(request.data, "date")
        use = self.get_object()
        if use.kind == UseKind.DUTY:
            raise DRFValidationError({"kind": ["Duty paid by scrip is reversed on the bill of entry, where it "
                                               "settled the duty bill."]})
        use.reverse(on_date=_day(request.data.get("date"), "date"))
        return Response(self.get_serializer(use).data)
