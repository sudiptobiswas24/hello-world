from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import serializers

from apps.core.api import ModelSerializer

from apps.accounting.serializers import MoneyLineSerializerMixin, NamesItsCurrencyMixin, TakesItsLinesMixin
from apps.inventory.tracking import Lot

from .models import (
    Bill,
    BillLine,
    BillPayment,
    GoodsReceipt,
    GoodsReceiptLine,
    PurchaseOrder,
    PurchaseOrderLine,
    SubcontractComponent,
    WeightClaim,
)
from apps.core.customfields import ExtensibleSerializerMixin


class SubcontractComponentSerializer(ModelSerializer):
    class Meta:
        model = SubcontractComponent
        fields = ["id", "order_line", "item", "quantity_per", "is_computed"]
        read_only_fields = ["is_computed"]


class PurchaseOrderLineSerializer(MoneyLineSerializerMixin, ModelSerializer):
    quantity_received = serializers.SerializerMethodField()
    quantity_billed = serializers.SerializerMethodField()
    quantity_open = serializers.DecimalField(max_digits=18, decimal_places=4, read_only=True)
    # What the line is called: its description, else its charge or item.
    label = serializers.CharField(read_only=True)
    components = SubcontractComponentSerializer(many=True, read_only=True)

    class Meta:
        model = PurchaseOrderLine
        fields = [
            "id", "order", "item", "uom", "quantity", "unit_price",
            "discount_percent", "taxes", "expense_account", "quantity_received",
            "quantity_billed", "bom", "components", "work_order_operation", "warehouse",
            "expected_date",
            "charge", "description", "inspect_on_receipt", "quantity_open", "label",
            "closed_short_at", "closed_short_reason", "rate_contract", "contract_index_value",
            "gross_amount", "discount_amount", "net_amount", "tax_total", "total",
            "receiving_tolerance_percent", "most_receivable",
        ]

    # The most a receipt may bring in on it: its quantity and the tolerance over it (O733).
    most_receivable = serializers.SerializerMethodField()

    def get_most_receivable(self, obj):
        return obj.most_receivable() if obj.item_id else None

    def get_quantity_received(self, obj):
        return obj.quantity_received()

    def get_quantity_billed(self, obj):
        return obj.quantity_billed()


class PurchaseOrderSerializer(NamesItsCurrencyMixin, TakesItsLinesMixin, ExtensibleSerializerMixin, ModelSerializer):
    line_serializer = PurchaseOrderLineSerializer
    line_parent = "order"
    lines = PurchaseOrderLineSerializer(many=True, read_only=True)
    # Named, so a list can say who without asking for every vendor.
    vendor_name = serializers.CharField(source="vendor.name", read_only=True)
    buyer_name = serializers.CharField(source="buyer.name", read_only=True, default="")
    receipt_status = serializers.CharField(read_only=True)
    bill_status = serializers.CharField(read_only=True)
    subtotal = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    tax_total = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    total = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)

    class Meta:
        model = PurchaseOrder
        fields = [
            "id", "number", "vendor", "vendor_name", "order_date", "reference", "old_number", "status",
            "currency", "bill_policy", "lines",
            "payment_terms", "freight_terms", "incoterm", "port_of_loading",
            "shipping_note", "drop_ship_for", "subcontract_warehouse",
            "receipt_status", "bill_status", "subtotal", "tax_total", "total", "extra", "taxes_taken_under",
            "not_cancellable", "buyer", "buyer_name",
            # Set by the system: the rate it kept when confirmed (O825), the bay a consignment draw took from (O828).
            "exchange_rate", "drawn_from",
        ]
        # Status moves by confirm/cancel, which ask what they ask. Written
        # here, a clerk confirmed past the approval tiers. Sales always had
        # it read-only.
        read_only_fields = ["number", "status", "taxes_taken_under", "old_number"]

    not_cancellable = serializers.SerializerMethodField()

    def get_not_cancellable(self, order):
        """Why the screen offers no Cancel (PurchaseOrder.refused_cancelling, O681); on the record only."""
        if self.parent is not None:
            return ""
        return order.refused_cancelling()


class BillLineSerializer(MoneyLineSerializerMixin, ModelSerializer):
    # What the line is called: its description, else its charge or item.
    label = serializers.CharField(read_only=True)
    cost_centre_name = serializers.CharField(source="cost_centre.name", read_only=True, default="")
    # Which bill, as a person knows it: a picker of lines showed only the bill's id (drive gst2).
    bill_number = serializers.CharField(source="bill.number", read_only=True, default="")
    bill_date = serializers.DateField(source="bill.bill_date", read_only=True, default=None)
    vendor_name = serializers.CharField(source="bill.vendor.name", read_only=True, default="")

    class Meta:
        model = BillLine
        fields = [
            "id", "bill", "order_line", "item", "description", "quantity", "unit_price",
            "discount_percent", "taxes", "expense_account", "cost_centre", "cost_centre_name",
            "charge", "label", "bill_number", "bill_date", "vendor_name",
            "gross_amount", "discount_amount", "net_amount", "tax_total", "total",
        ]


class BillPaymentSerializer(ModelSerializer):
    bill_number = serializers.CharField(source="bill.number", read_only=True)
    payment_number = serializers.CharField(source="payment.number", read_only=True)

    discount_earned = serializers.SerializerMethodField(
        help_text="What its payment earns of the document's early-settlement discount (settlement.discount_earned_by).")

    def get_discount_earned(self, row):
        from apps.accounting.settlement import discount_earned_by

        return discount_earned_by(row.bill, row.payment)

    class Meta:
        model = BillPayment
        fields = ["id", "bill", "bill_number", "payment", "payment_number", "amount", "date", "discount_earned"]


class BillListSerializer(serializers.ListSerializer):
    """A page of bills, with what each MSME bill's Act day reads of its order lines asked once (O501)."""

    def to_representation(self, data):
        from django.db.models.manager import BaseManager

        from .msme import know_the_page

        bills = list(data.all() if isinstance(data, BaseManager) else data)
        know_the_page(bills)
        return super().to_representation(bills)


class BillSerializer(NamesItsCurrencyMixin, TakesItsLinesMixin, ExtensibleSerializerMixin, ModelSerializer):
    line_serializer = BillLineSerializer
    line_parent = "bill"
    lines = BillLineSerializer(many=True, read_only=True)
    # What is owed on it, as the invoice has always said: without these an
    # AP clerk could post a bill and not read back what it came to.
    subtotal = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    tax_total = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    total = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    amount_paid = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    amount_debited = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    amount_due = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    settlement_status = serializers.CharField(read_only=True)
    vendor_name = serializers.CharField(source="vendor.name", read_only=True)
    amount_tds = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    carried = serializers.SerializerMethodField()
    # A debit note on a freight bill: the deliveries it takes back, and those it still may (a draft's choices).
    released = serializers.SerializerMethodField()
    releasable = serializers.SerializerMethodField()
    # The MSME Act's day for a micro or small vendor's posted bill (O483). due_date is the day it must be paid
    # by, the earlier of the two (O498); terms_due_date the terms' alone.
    act_pay_by = serializers.DateField(read_only=True)
    late_into = serializers.SerializerMethodField(help_text=(
        "For a draft dated in a month whose GSTR-3B is filed: the month a late post reports it in, and claims its "
        "credit in (post_bill with late, O727); else empty. The bill screen offers that post from it (drive gst1)."))

    def get_late_into(self, bill):
        from django.core.exceptions import ValidationError as DjangoValidationError

        from apps.accounting.gst import GstSettings

        if bill.posted or not bill.pk or not bill.bill_date or bill.outside_the_returns() or GstSettings.active() is None:
            return ""
        try:
            bill.month_reported_in(late=False)
            return ""  # its own month is open: posted plainly
        except DjangoValidationError:
            pass
        try:
            return bill.month_reported_in(late=True)
        except DjangoValidationError:
            return ""  # no open month to report it in: Post says why

    def get_carried(self, bill):
        def taken_back_on(row):  # the posted debit note that took the charge back, if one has
            release = getattr(row, "release", None)
            return release.debit_note.number if release is not None and release.debit_note.posted else ""

        return [{"id": row.pk, "delivery": row.delivery_id, "number": row.delivery.number,
                 "date": row.delivery.delivery_date, "lr_number": row.delivery.lr_number,
                 "taken_back_on": taken_back_on(row)}
                for row in bill.carried.all()]

    def get_released(self, bill):
        return [{"id": row.pk, "delivery": row.charge.delivery_id, "number": row.charge.delivery.number,
                 "date": row.charge.delivery.delivery_date, "lr_number": row.charge.delivery.lr_number}
                for row in bill.released.all()]

    def get_releasable(self, bill):
        """For a draft debit note: the deliveries the bill it corrects charges for that no note takes back yet."""
        from .freight import FreightDelivery, standing

        if bill.posted or not bill.debits_id:
            return []
        rows = standing(FreightDelivery.objects.filter(bill_id=bill.debits_id, release__isnull=True)).select_related(
            "delivery").order_by("pk")
        return [{"delivery": row.delivery_id, "number": row.delivery.number, "lr_number": row.delivery.lr_number}
                for row in rows]

    class Meta:
        # Method fields that return a list: sent, refused beside the field (apps.core.api, O587).
        read_back_lists = ["carried", "released", "releasable"]
        model = Bill
        list_serializer_class = BillListSerializer
        fields = [
            "id",
            "number",
            "amount_tds",
            "carried",
            "released",
            "releasable",
            "vendor",
            "vendor_name",
            "bill_date",
            "due_date",
            "terms_due_date",
            "accepted_on",
            "act_pay_by",
            "currency",
            "payment_terms",
            "reference",
            "supplier_note_number",
            "supplier_note_date",
            "tcs_amount",
            "tcs_section",
            "tcs_account",
            "purchase_order",
            "payable_account",
            "debits",
            "journal_entry",
            "posted",
            "posted_at",
            "lines",
            "exchange_rate",
            "subtotal",
            "tax_total",
            "total",
            "amount_paid",
            "amount_debited",
            "amount_due",
            "settlement_status",
            "is_prepayment",
            "is_opening_balance",
            "corrects_old_supply",
            "old_bill_value", "extra", "taxes_taken_under",
            # The month whose GSTR-3B reports it, kept as it posted (O727); late_into, a draft's if posted late.
            "reported_in", "late_into",
        ]
        read_only_fields = [
            "taxes_taken_under", "reported_in",
            "number", "due_date", "terms_due_date", "accepted_on", "debits", "journal_entry", "posted", "posted_at",
            "exchange_rate", "is_prepayment", "is_opening_balance", "corrects_old_supply",
            "old_bill_value",
        ]
        # Left out, the company's default payable account (Bill.save).
        extra_kwargs = {"payable_account": {"required": False}}


class GoodsReceiptLineSerializer(ModelSerializer):
    description = serializers.SerializerMethodField()
    # "lot", "serial" or "none": whether the batch must be named before
    # the receipt posts.
    tracking = serializers.CharField(source="order_line.item.tracking", read_only=True, default="none")
    lot_code = serializers.CharField(source="lot.code", read_only=True, default="")
    # The batch as it is written on the bags. The receipt is where a batch
    # enters the company, so it is named here, made if it is new.
    batch = serializers.CharField(write_only=True, required=False, allow_blank=True, max_length=64)
    # Received through steps (the warehouse's receipt route: an input bay, inspection) rather than straight to stock:
    # the receipt screen then shows where the goods are and moves them on (goods-receipt-lines/{id}/route/, advance/).
    routed = serializers.SerializerMethodField()

    class Meta:
        model = GoodsReceiptLine
        fields = ["id", "receipt", "order_line", "description", "warehouse", "quantity_received",
            "bin", "lot", "lot_code", "tracking", "batch", "routed",
        ]

    def get_routed(self, obj):
        # Read off the warehouse the list holds already (receipt_steps names no other row for a straight receipt).
        return bool(obj.warehouse_id) and obj.warehouse.receipt_route in ("input", "inspect")

    def get_description(self, obj):
        return obj.order_line.label()

    def validate(self, data):
        batch = data.pop("batch", None)
        self._new_batch = None
        if batch is None:
            return data
        batch = batch.strip()
        if not batch:
            data["lot"] = None
            return data
        order_line = data.get("order_line") or getattr(self.instance, "order_line", None)
        item = getattr(order_line, "item", None)
        if item is None:
            raise serializers.ValidationError({"batch": ["Only goods come in batches."]})
        lot = Lot.objects.filter(item=item, code=batch).first()
        if lot is None:
            request = self.context.get("request")
            if request is not None and not request.user.has_perm("inventory.add_lot"):
                raise serializers.ValidationError({"batch": [
                    f"There is no batch {batch} of {item} yet, and naming a new one "
                    "takes the right to add batches."]})
            # Made with the line, not before it: a line refused on saving
            # must not leave a batch behind that nothing ever received.
            self._new_batch = (item, batch)
        else:
            data["lot"] = lot
        return data

    def _with_batch(self, data):
        if getattr(self, "_new_batch", None):
            item, code = self._new_batch
            data["lot"], _ = Lot.objects.get_or_create(item=item, code=code)
        return data

    def create(self, validated_data):
        with transaction.atomic():
            return super().create(self._with_batch(validated_data))

    def update(self, instance, validated_data):
        with transaction.atomic():
            return super().update(instance, self._with_batch(validated_data))


class GoodsReceiptSerializer(ModelSerializer):
    lines = GoodsReceiptLineSerializer(many=True, read_only=True)
    order_number = serializers.CharField(source="purchase_order.number", read_only=True)
    vendor_name = serializers.CharField(source="purchase_order.vendor.name", read_only=True)
    weighing_number = serializers.CharField(source="weighing.number", read_only=True, default="")
    weight = serializers.SerializerMethodField()

    class Meta:
        model = GoodsReceipt
        fields = [
            "id",
            "number",
            "purchase_order",
            "order_number",
            "vendor_name",
            "receipt_date",
            "reference",
            "reverses",
            "posted",
            "posted_at",
            "objected_on",
            "objection",
            "objection_removed_on",
            "lines",
            "weighing",
            "weighing_number",
            "documented_weight_kg",
            "weighed_net_kg",
            "weight",
        ]
        read_only_fields = ["reverses", "posted", "posted_at", "objected_on", "objection", "objection_removed_on",
                            "weighed_net_kg"]

    def get_weight(self, receipt):
        """The weighbridge's net beside the invoice weight and what was received, in the stocking unit."""
        try:
            comparison = receipt.weight_comparison()
        except DjangoValidationError:
            return None
        return comparison


class WeightClaimSerializer(ModelSerializer):
    receipt_number = serializers.CharField(source="receipt.number", read_only=True)
    vendor_name = serializers.CharField(source="receipt.purchase_order.vendor.name", read_only=True)
    transporter_name = serializers.CharField(source="transporter.name", read_only=True, default="")
    debit_note_number = serializers.CharField(source="debit_note.number", read_only=True, default="")

    class Meta:
        model = WeightClaim
        fields = ["id", "number", "receipt", "receipt_number", "vendor_name", "against", "transporter",
                  "transporter_name", "raised_on", "quantity", "value", "note", "status", "debit_note",
                  "debit_note_number", "recovery_entry", "recovery_reversal", "settled_on", "withdrawn_on",
                  "withdraw_reason"]
        read_only_fields = ["number", "value", "status", "debit_note", "recovery_entry", "recovery_reversal",
                            "settled_on", "withdrawn_on", "withdraw_reason"]
