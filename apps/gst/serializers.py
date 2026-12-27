from decimal import Decimal

from rest_framework import serializers

from apps.core.api import ModelSerializer

from .einvoice import EInvoice
from .ewaybill import EwayBill
from .gstr2b import Gstr2bStatement
from .models import GstLedgers
from .reversals import BlockedCredit, CreditReversal
from .setoff import GstSetOff


class PortalWayMixin(serializers.Serializer):
    """How a document went to the portal, the GSP set up, and every request and answer (gst.portal)."""

    way = serializers.SerializerMethodField()
    gsp = serializers.SerializerMethodField()
    exchanges = serializers.SerializerMethodField()

    def get_way(self, record) -> str:
        from .portal import way

        return way(record)

    def get_gsp(self, record) -> str:
        from .gsp import provider_name

        return provider_name()

    def get_exchanges(self, record) -> list:
        return [exchange.as_row() for exchange in record.exchanges.order_by("sent_at", "pk")]


class EInvoiceSerializer(PortalWayMixin, ModelSerializer):
    invoice_number = serializers.CharField(source="invoice.number", read_only=True)
    warnings = serializers.SerializerMethodField()
    awaiting_books = serializers.SerializerMethodField()

    class Meta:
        # Method fields that return a list: sent, refused beside the field (apps.core.api, O587).
        read_back_lists = ["warnings", "exchanges"]
        model = EInvoice
        fields = ["id", "invoice", "invoice_number", "payload", "irn", "ack_number",
                  "ack_date", "signed_qr", "cancel_reason", "cancel_remarks", "cancel_payload",
                  "cancelled_at", "cancellation_note", "awaiting_books", "warnings", "way", "gsp", "exchanges",
                  "created_at", "updated_at"]
        read_only_fields = fields

    def get_warnings(self, obj):
        return obj.warnings()

    def get_awaiting_books(self, obj) -> bool:
        """The portal cancelled the IRN through the GSP and the credit note is still to be posted."""
        from .portal import awaiting_the_books

        return awaiting_the_books(obj)


class EwayBillSerializer(PortalWayMixin, ModelSerializer):
    carried_on_number = serializers.CharField(source="carried_on.number", read_only=True, default="")
    document_number = serializers.SerializerMethodField()
    vehicle_now = serializers.SerializerMethodField()
    valid_until_now = serializers.SerializerMethodField()
    updates = serializers.SerializerMethodField()

    def get_document_number(self, bill):
        """The paper it moves on: a lot's delivery challan, else the document's own number."""
        return (bill.payload or {}).get("docNo") or bill.document().number

    def get_vehicle_now(self, bill) -> str:
        return bill.vehicle_now()

    def get_valid_until_now(self, bill):
        return bill.valid_until_now()

    def get_updates(self, bill) -> list:
        return [{"id": update.pk, "kind": update.kind, "kind_label": update.get_kind_display(),
                 "vehicle_number": update.vehicle_number, "from_place": update.from_place,
                 "from_state": update.from_state, "from_pincode": update.from_pincode, "reason": update.reason,
                 "reason_label": update.reason_label(), "remarks": update.remarks,
                 "remaining_km": update.remaining_km, "valid_until": update.valid_until, "at": update.at,
                 "through_gsp": update.exchange_id is not None}
                for update in bill.updates.order_by("at", "pk")]

    class Meta:
        model = EwayBill
        read_back_lists = ["exchanges", "updates"]
        fields = ["id", "invoice", "challan", "delivery", "carried_on", "carried_on_number", "document_number",
                  "mode", "distance_km", "transporter_id",
                  "transporter_name", "vehicle_number", "vehicle_type",
                  "transport_doc_number", "transport_doc_date", "payload", "required",
                  "required_because", "number", "generated_at", "valid_until",
                  "cancelled_at", "cancel_reason", "cancel_remarks", "vehicle_now", "valid_until_now", "updates",
                  "way", "gsp", "exchanges", "created_at", "updated_at"]
        read_only_fields = fields


class Gstr2bStatementSerializer(ModelSerializer):
    line_count = serializers.IntegerField(read_only=True)
    kept_by = serializers.SerializerMethodField()

    class Meta:
        model = Gstr2bStatement
        fields = ["id", "period", "gstin", "generated_on", "source", "note", "line_count", "kept_by", "created_at"]
        read_only_fields = ["period", "gstin", "generated_on", "source", "note"]

    def get_kept_by(self, row):
        user = row.created_by
        return (user.get_full_name() or user.username) if user else ""


from .reverse_charge import GstCashPayment, PaymentVoucher, SelfInvoice  # noqa: E402


class SelfInvoiceSerializer(ModelSerializer):
    bill_number = serializers.CharField(source="bill.number", read_only=True)

    class Meta:
        model = SelfInvoice
        fields = ["id", "number", "bill", "bill_number", "date", "received_on", "supplier_name", "place_of_supply",
                  "taxable", "igst", "cgst", "sgst", "cess", "cancelled_on", "cancellation_reason"]
        read_only_fields = fields


class PaymentVoucherSerializer(ModelSerializer):
    bill_number = serializers.CharField(source="bill.number", read_only=True)
    payment_number = serializers.CharField(source="payment.number", read_only=True)

    class Meta:
        model = PaymentVoucher
        fields = ["id", "number", "payment", "payment_number", "bill", "bill_number", "date", "amount",
                  "igst", "cgst", "sgst", "cess", "cancelled_on"]
        read_only_fields = fields


class GstCashPaymentSerializer(ModelSerializer):
    voided = serializers.BooleanField(source="voided_entry_id", read_only=True)

    class Meta:
        model = GstCashPayment
        fields = ["id", "month", "date", "cpin", "bank_account", "cash_ledger_account", "igst", "cgst", "sgst",
                  "cess", "journal_entry", "voided_entry", "voided"]
        read_only_fields = fields


class NilWhenEmpty(serializers.DecimalField):
    """
    An opening credit left empty is nil, on a new record and a saved one alike (gst6): the model's default is 0,
    and a cleared box sent null, refused on a save though the same box left empty on a create took the 0.
    """

    def validate_empty_values(self, data):
        if data is None or (isinstance(data, str) and not data.strip()):
            return True, Decimal("0")
        return super().validate_empty_values(data)


class GstLedgersSerializer(ModelSerializer):
    opening_igst = NilWhenEmpty(max_digits=18, decimal_places=2, required=False)
    opening_cgst = NilWhenEmpty(max_digits=18, decimal_places=2, required=False)
    opening_sgst = NilWhenEmpty(max_digits=18, decimal_places=2, required=False)
    opening_cess = NilWhenEmpty(max_digits=18, decimal_places=2, required=False)

    class Meta:
        model = GstLedgers
        fields = ["id", "input_igst", "input_cgst", "input_sgst", "input_cess", "output_igst", "output_cgst",
                  "output_sgst", "output_cess", "cash_ledger", "credit_on_hold", "blocked_credit", "lapsed_credit",
                  "interest", "late_fee", "turnover_band", "opening_igst", "opening_cgst", "opening_sgst",
                  "opening_cess", "created_at", "updated_at"]
        read_only_fields = ["created_at", "updated_at"]


class CreditReversalSerializer(ModelSerializer):
    """
    A reversal on a bill (or note), or on a free sample's delivery (17(5)(h), O848): `number`, `reference` and
    `party_name` are the document's, whichever it is; `bill_number` and `vendor_name` stay for a bill's.
    """

    bill_number = serializers.SerializerMethodField()
    delivery_number = serializers.SerializerMethodField()
    number = serializers.SerializerMethodField(help_text="The bill's number, or the free sample's delivery's.")
    reference = serializers.SerializerMethodField()
    vendor_name = serializers.SerializerMethodField()
    party_name = serializers.SerializerMethodField(help_text="The supplier of a bill, or the customer sent the sample.")
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)

    class Meta:
        model = CreditReversal
        fields = ["id", "bill", "bill_number", "delivery", "delivery_number", "number", "reference", "vendor_name",
                  "party_name", "kind", "kind_label", "reason", "date", "period", "igst", "cgst", "sgst", "cess",
                  "account", "input_accounts", "journal_entry", "worked", "created_at", "updated_at"]
        read_only_fields = fields

    def get_bill_number(self, row):
        return row.bill.number if row.bill_id else ""

    def get_delivery_number(self, row):
        return row.delivery.number if row.delivery_id else ""

    def get_number(self, row):
        return row.document().number

    def get_reference(self, row):
        return row.document().reference

    def get_vendor_name(self, row):
        return row.bill.vendor.name if row.bill_id else ""

    def get_party_name(self, row):
        return row.bill.vendor.name if row.bill_id else row.delivery.sales_order.customer.name


class BlockedCreditSerializer(ModelSerializer):
    bill = serializers.IntegerField(source="bill_line.bill_id", read_only=True)
    bill_number = serializers.CharField(source="bill_line.bill.number", read_only=True)
    vendor_name = serializers.CharField(source="bill_line.bill.vendor.name", read_only=True)
    line_description = serializers.CharField(source="bill_line.description", read_only=True)
    clause_label = serializers.CharField(source="get_clause_display", read_only=True)

    class Meta:
        model = BlockedCredit
        fields = ["id", "bill_line", "bill", "bill_number", "vendor_name", "line_description", "clause",
                  "clause_label", "reason", "created_at", "updated_at"]
        read_only_fields = ["created_at", "updated_at"]


class GstSetOffSerializer(ModelSerializer):
    figures = serializers.SerializerMethodField(help_text="The working as it was set off: liability, credit, "
                                                "what each credit head paid, the cash, interest, fee, the challan.")
    cash_total = serializers.SerializerMethodField(help_text="What the challan paid from the bank.")
    voided = serializers.SerializerMethodField()

    class Meta:
        model = GstSetOff
        fields = ["id", "period", "date", "cpin", "bank_account", "figures", "accounts", "cash_total",
                  "journal_entry", "voided_on", "voided_entry", "voided", "created_at", "updated_at"]
        read_only_fields = fields

    def get_figures(self, obj):
        from .returns import revived

        return revived(obj.figures)

    def get_cash_total(self, obj):
        return obj.cash_total()

    def get_voided(self, obj):
        return obj.voided_on is not None
