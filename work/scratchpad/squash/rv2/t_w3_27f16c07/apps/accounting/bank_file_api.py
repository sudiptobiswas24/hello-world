"""
Vendor payments by bank file, over the API (accounting.bank_file).

POST vendor-transfer-files/ {"payments": [ids], "bank_account", "mode": "neft"|"rtgs", "value_date", "narration"}
writes the file; GET {id}/csv/ is the file for the bank; POST {id}/send/ marks it taken by the bank, which posts
every payment on it; DELETE takes back a file not sent, its payments drafts again. A row the bank sends back:
POST vendor-transfers/{id}/return_unpaid/ {"date", "charges", "charges_account", "reason"}.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Q
from django.http import HttpResponse
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.core.api import NOT_NEGATIVE, ModelSerializer, number, takes_only
from apps.core.audit import AuditableViewSetMixin

from apps.core.models import Company

from .bank_file import VendorTransfer, VendorTransferFile
from .models import Instrument, Payment, PaymentDirection


def return_row(row, data):
    """The bank sent this transfer back: its payment voided on the day, the bank's charges booked (cheques)."""
    row.return_unpaid(on_date=data.get("date") or None,
                      charges=number(data, "charges", 2, sign=NOT_NEGATIVE, default=None),
                      charges_account=data.get("charges_account") or None, reason=str(data.get("reason") or ""))


class VendorTransferSerializer(ModelSerializer):
    party = serializers.CharField(source="payment.party.code", read_only=True)
    party_name = serializers.CharField(source="payment.party.name", read_only=True)
    payment_number = serializers.CharField(source="payment.number", read_only=True)
    returned = serializers.SerializerMethodField()
    returned_on = serializers.SerializerMethodField()
    voided = serializers.SerializerMethodField()
    sent = serializers.SerializerMethodField()

    class Meta:
        model = VendorTransfer
        fields = ["id", "file", "payment", "payment_number", "party", "party_name", "bank_account", "holder",
                  "account_number", "ifsc", "amount", "reference", "sent", "returned", "returned_on", "voided"]
        # Every one written by the file as it is made (VendorTransferFile.prepare), from the payment and the account.
        read_only_fields = fields

    def get_returned(self, row):
        return row.is_returned()

    def get_returned_on(self, row):
        return row.returned_on()

    def get_voided(self, row):
        """Voided from its payment (a transfer recalled), or returned by the bank: either way it paid nobody."""
        return row.payment.is_voided()

    def get_sent(self, row):
        return row.file.is_sent()


class VendorTransferFileSerializer(ModelSerializer):
    payments = serializers.PrimaryKeyRelatedField(
        queryset=Payment.objects.all(), many=True, write_only=True,
        help_text="The draft payments out the file pays, one a row.")
    rows = VendorTransferSerializer(many=True, read_only=True)
    bank_account_name = serializers.CharField(source="bank_account.__str__", read_only=True)
    sent = serializers.SerializerMethodField()
    returned_total = serializers.SerializerMethodField()

    class Meta:
        model = VendorTransferFile
        fields = ["id", "number", "bank_account", "bank_account_name", "mode", "value_date", "narration", "total",
                  "sent", "sent_at", "returned_total", "payments", "rows"]
        read_only_fields = ["number", "total", "sent_at"]
        extra_kwargs = {"narration": {"required": False, "allow_blank": True}}

    def get_sent(self, made):
        return made.is_sent()

    def get_returned_total(self, made):
        """What the bank sent back of it, read off its payments: a row returned is its payment voided."""
        return sum((row.amount for row in made.rows.all() if row.is_returned()), Decimal("0.00"))

    def create(self, validated_data):
        # Written by prepare(), never from a client's figures: the rows are the payments as they stand.
        payments = validated_data.pop("payments")
        return VendorTransferFile.prepare(payments, **validated_data)


class VendorTransferFileViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    queryset = VendorTransferFile.objects.select_related("bank_account").prefetch_related(
        "rows__payment__party", "rows__payment__journal_entry__reversed_by", "rows__payment__voided_entry",
        "rows__file")
    serializer_class = VendorTransferFileSerializer
    search_fields = ["number", "narration"]
    filter_fields = ["bank_account", "mode"]
    date_field = "value_date"
    ordering_fields = ["value_date", "number", "total"]
    # Written once: a file is what the bank was sent. To change one not yet sent, delete it and write another.
    http_method_names = ["get", "post", "delete", "head", "options"]
    action_permission_map = {"send": "accounting.post_payment", "return_transfer": "accounting.post_payment"}

    def answer(self, made):
        return Response(self.get_serializer(self.get_queryset().get(pk=made.pk)).data)

    @action(detail=False, methods=["get"])
    def payable(self, request):
        """
        The payments a file can pay: drafts out, by transfer or not said, in the company's currency, on no file yet;
        through one bank account if ?bank_account= says. What prepare() refuses for the party's account it still says.
        """
        rows = (Payment.objects.filter(posted=False, direction=PaymentDirection.DISBURSEMENT,
                                       instrument__in=("", Instrument.TRANSFER), bank_transfer__isnull=True)
                .filter(Q(currency__isnull=True) | Q(currency_id=Company.get().base_currency_id))
                .select_related("party").order_by("payment_date", "pk"))
        if request.query_params.get("bank_account"):
            rows = rows.filter(bank_account_id=request.query_params["bank_account"])
        return Response([{"id": payment.pk, "party": payment.party.code, "party_name": payment.party.name,
                          "amount": payment.amount, "payment_date": payment.payment_date,
                          "bank_account": payment.bank_account_id, "memo": payment.memo} for payment in rows])

    @action(detail=True, methods=["get"])
    def csv(self, request, pk=None):
        made = self.get_object()
        response = HttpResponse(made.text, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{made.number}.csv"'
        response["X-Total-Amount"] = f"{made.total:.2f}"
        return response

    @action(detail=True, methods=["post"])
    def send(self, request, pk=None):
        """The bank took the file: every payment on it posts on the value date."""
        takes_only(request.data)
        made = self.get_object()
        made.send()
        return self.answer(made)

    @action(detail=True, methods=["post"])
    def return_transfer(self, request, pk=None):
        """One row the bank sent back: {"row", "date", "charges", "charges_account", "reason"} (VendorTransfer)."""
        takes_only(request.data, "row", "date", "charges", "charges_account", "reason")
        made = self.get_object()
        row = made.rows.filter(pk=request.data.get("row") or None).first()
        if row is None:
            raise ValidationError({"row": [f"Choose a transfer on {made.number}."]})
        return_row(row, request.data)
        return self.answer(made)


class VendorTransferViewSet(AuditableViewSetMixin, viewsets.ReadOnlyModelViewSet):
    queryset = VendorTransfer.objects.select_related(
        "file", "payment__party", "payment__voided_entry", "payment__journal_entry").prefetch_related(
        "payment__journal_entry__reversed_by")
    serializer_class = VendorTransferSerializer
    search_fields = ["reference", "holder", "payment__party__code"]
    filter_fields = ["file"]
    action_permission_map = {"return_unpaid": "accounting.post_payment"}

    @action(detail=True, methods=["post"])
    def return_unpaid(self, request, pk=None):
        """The bank sent it back: {"date", "charges", "charges_account", "reason"}; its payment is voided that day."""
        takes_only(request.data, "date", "charges", "charges_account", "reason")
        row = self.get_object()
        return_row(row, request.data)
        return Response(self.get_serializer(self.get_queryset().get(pk=row.pk)).data)
