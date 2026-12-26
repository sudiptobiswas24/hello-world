from decimal import Decimal

from rest_framework import serializers

from apps.core.api import ModelSerializer

from apps.accounting.serializers import MoneyLineSerializerMixin, NamesItsCurrencyMixin, TakesItsLinesMixin

from .models import (
    SuppliedItem,
    ThirdPartyRelease,
    ThirdPartyReleaseLine,
    CommissionPlan,
    CustomerProfile,
    Delivery,
    DunningLevel,
    DunningNotice,
    DeliveryLine,
    Invoice,
    InvoiceLine,
    InvoicePayment,
    PriceList,
    PriceListItem,
    Quotation,
    QuotationLine,
    RecurringInvoice,
    RecurringInvoiceLine,
    SalesOrder,
    SalesOrderLine,
    SalesRep,
)
from apps.core.customfields import ExtensibleSerializerMixin

from .teams import SalesTarget, SalesTeam


class SalesOrderLineSerializer(MoneyLineSerializerMixin, ModelSerializer):
    # What the line is called: its description, else its charge or item.
    label = serializers.CharField(read_only=True)
    order_number = serializers.CharField(source="order.number", read_only=True)
    customer_name = serializers.CharField(source="order.customer.name", read_only=True)
    quantity_shipped = serializers.DecimalField(max_digits=18, decimal_places=4, read_only=True)
    quantity_invoiced = serializers.DecimalField(max_digits=18, decimal_places=4, read_only=True)
    quantity_uninvoiced = serializers.DecimalField(max_digits=18, decimal_places=4, read_only=True)
    quantity_open = serializers.DecimalField(max_digits=18, decimal_places=4, read_only=True)
    # What it bills on in the end (L22): its own policy, else its order's.
    billing_policy = serializers.CharField(read_only=True)
    # The rate contract it was priced under, and what that agreed (set as the line is priced).
    rate_contract_code = serializers.CharField(source="rate_contract.code", read_only=True, default="")

    class Meta:
        model = SalesOrderLine
        fields = [
            "id", "order", "item", "uom", "quantity", "unit_price", "discount_percent",
            "revenue_account", "taxes", "quantity_shipped", "quantity_invoiced",
            "quantity_uninvoiced", "over_delivery_percent", "under_delivery_percent",
            "quantity_open", "closed_short_at", "closed_short_reason",
            "gross_amount", "discount_amount", "net_amount", "tax_total", "total",
            "charge", "description", "warehouse", "delivery_date", "label",
            "order_number", "customer_name", "customer_line", "customer_material",
            "invoice_policy", "shipping_policy", "billing_policy", "rate_contract", "rate_contract_code",
            "contract_price",
        ]


class SalesOrderSerializer(NamesItsCurrencyMixin, TakesItsLinesMixin, ExtensibleSerializerMixin, ModelSerializer):
    line_serializer = SalesOrderLineSerializer
    line_parent = "order"
    lines = SalesOrderLineSerializer(many=True, read_only=True)
    # Named, so a list can say who without asking for every customer.
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    invoice_status = serializers.CharField(read_only=True)
    delivery_status = serializers.CharField(read_only=True)
    subtotal = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    tax_total = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    total = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    broker_name = serializers.CharField(source="broker.name", read_only=True, default="")

    class Meta:
        # Method fields that return a list: sent, refused beside the field (apps.core.api, O587).
        read_back_lists = ["supplied_items"]
        model = SalesOrder
        fields = [
            "id", "number", "customer", "customer_name", "order_date", "reference", "customer_po_date", "old_number",
            "status", "currency",
            "payment_terms", "billing_address", "shipping_address", "shipping_address_label", "port_address",
            "port_address_label", "sales_rep", "lines", "subtotal", "tax_total", "total",
            "invoice_status", "delivery_status", "is_job_work", "supplied_items",
            "third_party_inspection",
            "freight_terms", "incoterm", "port_of_discharge", "sacks_per_bale", "marking",
            "invoice_policy", "extra", "taxes_taken_under", "not_cancellable",
            "broker", "broker_name", "broker_scheme", "broker_basis", "broker_rate", "sample",
        ]
        read_only_fields = ["number", "status", "taxes_taken_under", "old_number"]

    supplied_items = serializers.SerializerMethodField()
    port_address_label = serializers.SerializerMethodField()
    shipping_address_label = serializers.SerializerMethodField()
    not_cancellable = serializers.SerializerMethodField()

    def validate(self, attrs):
        attrs = super().validate(attrs)
        # A broker's scheme is the sales manager's: a rep picks one, and types no rate of their own (brokers.py).
        request = self.context.get("request")
        if request is not None:
            from .brokers import refuse_typing_broker_terms

            refuse_typing_broker_terms(self.instance, attrs, request.user)
        return attrs

    def get_not_cancellable(self, order):
        """Why the screen offers no Cancel (SalesOrder.refused_cancelling, O681); on the record only, not in a list."""
        if self.parent is not None:
            return ""
        return order.refused_cancelling()

    def get_shipping_address_label(self, order):
        site = order.shipping_address
        return ", ".join(part for part in (site.label, site.one_line()) if part) if site is not None else ""

    def get_port_address_label(self, order):
        """How the port reads once the order cannot be changed: its name and place, not its key."""
        port = order.port_address
        return ", ".join(part for part in (port.label, port.one_line()) if part) if port is not None else ""

    def get_supplied_items(self, obj):
        return [row.item_id for row in obj.supplied_items.all()]


class SuppliedItemSerializer(ModelSerializer):
    order_number = serializers.CharField(source="order.number", read_only=True)
    item_label = serializers.SerializerMethodField()

    def get_item_label(self, row):
        return f"{row.item.sku} · {row.item.name}"

    class Meta:
        model = SuppliedItem
        fields = ["id", "order", "item", "order_number", "item_label"]
        validators = []


class InvoiceLineSerializer(MoneyLineSerializerMixin, ModelSerializer):
    # What the line is called: its description, else its charge or item.
    label = serializers.CharField(read_only=True)
    class Meta:
        model = InvoiceLine
        fields = [
            "id", "invoice", "order_line", "credits_line", "item", "description",
            "quantity", "unit_price",
            "discount_percent", "revenue_account", "taxes",
            "gross_amount", "discount_amount", "net_amount", "tax_total", "total",
            "charge", "label",
        ]
        # Left out, the charge's account or the company's default revenue
        # account (InvoiceLine.save).
        extra_kwargs = {"revenue_account": {"required": False}}


class InvoiceSerializer(NamesItsCurrencyMixin, TakesItsLinesMixin, ExtensibleSerializerMixin, ModelSerializer):
    line_serializer = InvoiceLineSerializer
    line_parent = "invoice"
    lines = InvoiceLineSerializer(many=True, read_only=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    subtotal = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    tax_total = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    total = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    amount_paid = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    amount_credited = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    amount_due = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    settlement_status = serializers.CharField(read_only=True)
    not_sendable = serializers.SerializerMethodField()
    lacks_where_it_went = serializers.SerializerMethodField()
    delivery_recorded_by_name = serializers.SerializerMethodField()
    disputed_by_name = serializers.SerializerMethodField()

    def get_disputed_by_name(self, invoice):
        """Who held it in dispute (g116)."""
        return invoice.disputed_by.get_username() if invoice.disputed_by_id else ""

    def get_lacks_where_it_went(self, invoice):
        """Why no e-way bill can be made for it yet (Invoice.lacks_where_it_went); on the record only."""
        if self.parent is not None or not invoice.posted:
            return ""
        return invoice.lacks_where_it_went()

    def get_delivery_recorded_by_name(self, invoice):
        by = invoice.delivery_recorded_by
        return (by.get_full_name() or by.username) if by else ""

    def get_not_sendable(self, invoice):
        """Why the screen offers no Email (Invoice.refused_sending); on the record only, not in a list."""
        if self.parent is not None or not invoice.posted:
            return ""
        return invoice.refused_sending()

    class Meta:
        model = Invoice
        fields = [
            "id", "number", "customer", "customer_name", "invoice_date", "due_date", "reference",
            "sales_order", "receivable_account", "currency", "exchange_rate",
            "payment_terms", "billing_address", "shipping_address", "port_address", "sales_rep",
            "delivery_state", "port", "delivery_recorded_at", "delivery_recorded_by_name", "lacks_where_it_went",
            "credits", "debits", "journal_entry", "posted", "posted_at",
            "lines", "subtotal", "tax_total", "total",
            "amount_paid", "amount_credited", "amount_due", "settlement_status", "sent_at",
            "is_down_payment", "is_opening_balance", "corrects_old_supply", "old_invoice_value",
            "party_gstin", "not_sendable", "extra", "taxes_taken_under",
            "disputed_at", "disputed_by_name", "dispute_reason", "terms_from", "terms_from_receipt",
            "freight_terms",
        ]
        read_only_fields = [
            "taxes_taken_under", "disputed_at", "dispute_reason", "terms_from", "terms_from_receipt",
            "number", "due_date", "exchange_rate", "credits", "debits", "journal_entry",
            "posted", "posted_at", "sent_at", "is_down_payment", "is_opening_balance",
            "corrects_old_supply", "old_invoice_value", "party_gstin",
            "delivery_state", "port", "delivery_recorded_at",
        ]
        # Left out, the company's default receivable account (Invoice.save).
        extra_kwargs = {"receivable_account": {"required": False}}


class InvoicePaymentSerializer(ModelSerializer):
    invoice_number = serializers.CharField(source="invoice.number", read_only=True)
    payment_number = serializers.CharField(source="payment.number", read_only=True)

    discount_earned = serializers.SerializerMethodField(
        help_text="What its payment earns of the document's early-settlement discount (settlement.discount_earned_by).")

    def get_discount_earned(self, row):
        from apps.accounting.settlement import discount_earned_by

        return discount_earned_by(row.invoice, row.payment)

    class Meta:
        model = InvoicePayment
        fields = ["id", "invoice", "invoice_number", "payment", "payment_number", "amount", "date", "discount_earned"]


class DeliveryLineSerializer(ModelSerializer):
    # What the line is, as the order line says it: a delivery line names
    # only the order line, and a screen needs to say "50 kg sacks".
    description = serializers.SerializerMethodField()
    # The batch as its label reads, for the pick-by-scan screen's lines.
    lot_code = serializers.CharField(source="lot.code", read_only=True, default="")
    # What actually left, batch by batch and shelf by shelf, once posted (O490): the answer a recall
    # needs. In the item's stocking unit, which it names, as the allocation holds it.
    lots_shipped = serializers.SerializerMethodField()

    class Meta:
        # Method fields that return a list: sent, refused beside the field (apps.core.api, O587).
        read_back_lists = ["lots_shipped"]
        model = DeliveryLine
        fields = ["id", "delivery", "order_line", "description", "warehouse", "quantity_shipped",
            "bin", "lot", "lot_code", "lots_shipped", "inspection",
        ]

    # On a return into a bay (O721): whether it waits for inspection, or what its live inspection found.
    inspection = serializers.SerializerMethodField()

    def get_inspection(self, obj):
        if not obj.delivery.reverses_id or not obj.warehouse.nobody_picks_from():
            return None
        live = next((row for row in obj.inspections.all() if row.undone_at is None), None)
        if live is None:
            return {"waiting": True}
        return {"waiting": False, "id": live.pk, "accepted": live.accepted, "rejected": live.rejected,
                "accepted_to": live.accepted_to.code if live.accepted_to_id else "",
                "inspected_on": live.inspected_on, "note": live.note}

    def get_description(self, obj):
        return obj.order_line.description or obj.order_line.label()

    def get_lots_shipped(self, obj):
        unit = obj.order_line.item.uom.code if obj.order_line.item_id else ""
        return [{"lot": lot.pk if lot else None, "lot_code": lot.code if lot else "",
                 "bin": shelf.pk if shelf else None, "bin_code": shelf.code if shelf else "",
                 "quantity": quantity.quantize(Decimal("0.0001")), "uom": unit}
                for lot, shelf, quantity in obj.lots_shipped()]


class BackorderMixin(serializers.Serializer):
    pass


class DeliverySerializer(ModelSerializer):
    lines = DeliveryLineSerializer(many=True, read_only=True)
    customer_name = serializers.CharField(source="sales_order.customer.name", read_only=True)
    order_number = serializers.CharField(source="sales_order.number", read_only=True)
    weighing_number = serializers.CharField(source="weighing.number", read_only=True, default="")
    transporter_name = serializers.CharField(source="transporter.name", read_only=True, default="")
    invoice_number = serializers.CharField(source="invoice.number", read_only=True, default="")
    port = serializers.SerializerMethodField()
    credit_released_by_name = serializers.SerializerMethodField()
    # Why it came back, and the replacement sending it again (O721): set by the return, never typed.
    return_reason_label = serializers.CharField(source="get_return_reason_display", read_only=True)
    replacement = serializers.SerializerMethodField()
    # Who pays the transporter for this load, by its order's freight terms (freight.py, w2-sal).
    freight_borne_by = serializers.SerializerMethodField()

    def get_freight_borne_by(self, delivery):
        from .freight import BORNE_BY

        return BORNE_BY.get(delivery.sales_order.freight_terms, BORNE_BY[""])

    credited = serializers.SerializerMethodField()

    def get_credited(self, delivery):
        """Whether a customer return is credited, read from the credit notes raised for it (Delivery.is_credited)."""
        return delivery.is_credited() if delivery.reverses_id else False

    def get_replacement(self, delivery):
        if not delivery.reverses_id:
            return None
        sent = delivery.replacements.order_by("pk").first()
        return {"id": sent.pk, "number": sent.number or "Draft", "posted": sent.posted} if sent else None

    def get_credit_released_by_name(self, delivery):
        """Who in accounts let it past the customer's credit (g115)."""
        return delivery.credit_released_by.get_username() if delivery.credit_released_by_id else ""

    def get_port(self, delivery):
        """For an export: the place in India the lorry goes to, as its order names it."""
        port = delivery.sales_order.port_address
        return port.one_line() if port is not None else ""

    class Meta:
        model = Delivery
        fields = ["weighing", "weighing_number", "invoice", "invoice_number", "port",
            "id", "number", "sales_order", "order_number", "customer_name", "delivery_date",
            "reference", "shipping_address", "reverses", "backorder_of", "posted", "posted_at", "lines",
            "returned_under_release", "transporter", "transporter_name", "lr_number", "lr_date", "vehicle_number",
            "received_on", "received_by", "receipt_reference", "credit_released_by", "credit_released_by_name",
            "credit_released_at", "credit_released_for", "credit_release_reason",
            "return_reason", "return_reason_label", "return_note", "replaces", "replacement", "credited",
            "freight_borne_by", "samples_entry",
        ]
        read_only_fields = ["weighing", "number", "reverses", "backorder_of", "posted", "posted_at",
                            "returned_under_release", "invoice", "credit_released_by", "credit_released_at",
                            "credit_released_for", "credit_release_reason"]


class PriceListItemSerializer(ModelSerializer):
    item_label = serializers.SerializerMethodField()

    def get_item_label(self, row):
        return f"{row.item.sku} · {row.item.name}"

    class Meta:
        model = PriceListItem
        fields = ["id", "price_list", "item", "min_quantity", "unit_price", "item_label"]


class PriceListSerializer(ModelSerializer):
    entries = PriceListItemSerializer(many=True, read_only=True)
    # Agreed with one customer: their rate contract.
    customer_name = serializers.CharField(source="customer.name", read_only=True, default="")

    class Meta:
        model = PriceList
        fields = [
            "id", "code", "name", "currency", "is_default",
            "valid_from", "valid_to", "is_active", "entries", "customer", "customer_name",
        ]


class CustomerProfileSerializer(ModelSerializer):
    sales_rep_name = serializers.CharField(source="sales_rep.name", read_only=True, default="")
    price_list_name = serializers.CharField(source="price_list.name", read_only=True, default="")
    transporter_name = serializers.CharField(source="transporter.name", read_only=True, default="")

    class Meta:
        model = CustomerProfile
        fields = ["id", "party", "price_list", "price_list_name", "credit_limit", "virgin_only",
                  "max_filler_percent", "min_uv_percent", "third_party_inspection",
                  "release_covers_returns",
            "over_delivery_percent", "under_delivery_percent", "sales_rep", "sales_rep_name",
            "industry", "freight_terms", "incoterm", "port_of_discharge", "transporter", "transporter_name",
            "credit_hold", "credit_hold_reason", "overdue_days_allowed", "due_from_receipt", "invoice_policy",
            "our_vendor_code",
            "sacks_per_bale",
            "marking",
        ]


class QuotationLineSerializer(MoneyLineSerializerMixin, ModelSerializer):
    # What the line is called: its description, else its charge or item.
    label = serializers.CharField(read_only=True)
    class Meta:
        model = QuotationLine
        fields = [
            "id", "quotation", "item", "uom", "quantity", "unit_price",
            "discount_percent", "revenue_account", "taxes",
            "gross_amount", "discount_amount", "net_amount", "tax_total", "total",
            "charge", "description", "label",
        ]


class QuotationSerializer(NamesItsCurrencyMixin, ModelSerializer):
    lines = QuotationLineSerializer(many=True, read_only=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    subtotal = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    tax_total = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)
    total = serializers.DecimalField(max_digits=18, decimal_places=2, read_only=True)

    class Meta:
        model = Quotation
        fields = [
            "id", "number", "customer", "customer_name", "quotation_date", "valid_until",
            "reference", "status", "currency", "payment_terms", "billing_address", "shipping_address",
            "sales_rep", "sales_order", "sent_at", "revision", "revision_of",
            "lines", "subtotal", "tax_total", "total", "taxes_taken_under",
        ]
        read_only_fields = [
            "number", "status", "sales_order", "sent_at", "revision", "revision_of", "taxes_taken_under",
        ]


class DunningLevelSerializer(ModelSerializer):
    class Meta:
        model = DunningLevel
        fields = ["id", "name", "days_overdue", "subject", "body", "is_active"]


class DunningNoticeSerializer(ModelSerializer):
    invoice_number = serializers.CharField(source="invoice.number", read_only=True)
    customer_name = serializers.CharField(source="invoice.customer.name", read_only=True)
    level_name = serializers.CharField(source="level.name", read_only=True)

    class Meta:
        model = DunningNotice
        fields = ["id", "invoice", "level", "days_overdue", "amount_due", "sent_to", "sent_at",
                  "invoice_number", "customer_name", "level_name"]
        read_only_fields = fields


class CommissionPlanSerializer(ModelSerializer):
    class Meta:
        model = CommissionPlan
        fields = ["id", "code", "name", "percent", "basis", "is_active"]


class SalesRepSerializer(ModelSerializer):
    name = serializers.CharField(source="party.name", read_only=True)
    plan_name = serializers.CharField(source="plan.name", read_only=True, default="")
    team_name = serializers.CharField(source="team.name", read_only=True, default="")

    class Meta:
        model = SalesRep
        fields = ["id", "party", "name", "plan", "team", "team_name", "is_active", "plan_name"]


class SalesTeamSerializer(ModelSerializer):
    leader_name = serializers.CharField(source="leader.party.name", read_only=True, default="")
    # Annotated on the list; a team just made or saved counts its own.
    member_count = serializers.SerializerMethodField()

    class Meta:
        model = SalesTeam
        fields = ["id", "code", "name", "leader", "leader_name", "member_count", "is_active"]

    def get_member_count(self, team):
        count = getattr(team, "member_count", None)
        return team.members.count() if count is None else count


class SalesTargetSerializer(ModelSerializer):
    who = serializers.CharField(read_only=True)
    team_name = serializers.CharField(source="team.name", read_only=True, default="")
    rep_name = serializers.CharField(source="rep.party.name", read_only=True, default="")

    class Meta:
        model = SalesTarget
        fields = ["id", "team", "team_name", "rep", "rep_name", "who", "period_start", "period_end", "amount", "note"]


class RecurringInvoiceLineSerializer(MoneyLineSerializerMixin, ModelSerializer):
    class Meta:
        model = RecurringInvoiceLine
        fields = [
            "id", "schedule", "item", "description", "quantity", "unit_price",
            "discount_percent", "revenue_account", "taxes",
            "gross_amount", "discount_amount", "net_amount", "tax_total", "total",
        ]


class RecurringInvoiceSerializer(ModelSerializer):
    lines = RecurringInvoiceLineSerializer(many=True, read_only=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)

    class Meta:
        model = RecurringInvoice
        fields = [
            "id", "code", "customer", "receivable_account", "currency", "payment_terms",
            "sales_rep", "interval", "interval_count", "start_date", "end_date",
            "next_run_date", "auto_post", "is_active", "lines", "customer_name", "taxes_taken_under",
        ]
        read_only_fields = ["next_run_date", "taxes_taken_under"]


class ThirdPartyReleaseLineSerializer(ModelSerializer):
    lot_code = serializers.CharField(source="lot.code", read_only=True)

    class Meta:
        model = ThirdPartyReleaseLine
        fields = ["id", "lot", "quantity_offered", "quantity_released", "remarks", "lot_code"]


class ThirdPartyReleaseSerializer(ModelSerializer):
    lines = ThirdPartyReleaseLineSerializer(many=True, read_only=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    agency_name = serializers.CharField(source="agency.name", read_only=True, default="")
    order_number = serializers.CharField(source="sales_order.number", read_only=True, default="")

    class Meta:
        model = ThirdPartyRelease
        fields = ["id", "number", "customer", "sales_order", "agency", "inspector",
                  "their_reference", "inspected_on", "posted", "posted_at", "voided_at",
                  "voided_reason", "lines", "customer_name", "agency_name", "order_number"]
        read_only_fields = fields
