from decimal import Decimal

from django.db.models import Sum
from rest_framework import serializers

from apps.core.api import ModelSerializer

from .adjustments import offset_account_refusal
from .models import (
    AdjustmentReason,
    Item,
    ItemUnit,
    ItemAttribute,
    ItemAttributeValue,
    ItemTemplate,
    Lot,
    StockAdjustment,
    StockAdjustmentLine,
    StockCount,
    StockCountLine,
    StockMovement,
    StockReservation,
    StockTransfer,
    StockTransferShortClose,
    StockTransferLine,
    StorageBin,
    Warehouse,
    summed_quantity,
)
from apps.core.customfields import ExtensibleSerializerMixin


class WarehouseSerializer(ModelSerializer):
    class Meta:
        model = Warehouse
        # Everything that decides how a warehouse behaves, not just its
        # name: quarantine, transit, consignment and binning all changed
        # what stock does here and none of them were reachable.
        fields = [
            "id", "code", "name", "address", "consignment_vendor",
            "is_quarantine", "is_transit", "is_out_for_repair", "requires_bins",
            "receipt_route", "input_warehouse", "quality_warehouse",
            "allow_negative_stock", "is_active",
            "held_for", "receives_by_default",
        ]
        # The one-default constraint is said by Warehouse.save(), naming the warehouse that has it; DRF's own
        # check of it said "warehouse with this receives by default already exists" (O415). The database
        # constraint still holds two saves at once to one.
        validators = []
        extra_kwargs = {"receives_by_default": {"validators": []}}

    def to_representation(self, warehouse):
        data = super().to_representation(warehouse)
        # Named only to a login that may read that customer (WarehouseViewSet.get_queryset, O129).
        if not getattr(warehouse, "held_for_seen", True):
            data["held_for"] = None
        return data


class ItemUnitSerializer(ModelSerializer):
    uom_code = serializers.CharField(source="uom.code", read_only=True)

    class Meta:
        model = ItemUnit
        fields = ["id", "item", "uom", "factor", "uom_code"]


def validate_kept_account(serializer, account, field, refusal_of, what):
    """
    An item's account for `what` is the accountant's to say: the type rule is `refusal_of`'s, and choosing or
    changing the account needs accounting.post_journalentry, as a reason's account does. Blank (the company's
    default) stays the keeper's to choose. Asked of the inventory account (the review of O324) and the
    cost-of-sales account (O347).
    """
    refusal = refusal_of(account)
    if refusal:
        raise serializers.ValidationError(refusal)
    if getattr(serializer.instance, f"{field}_id", None) == getattr(account, "pk", None):
        return account
    if account is None and serializer.instance is None:
        return account
    request = serializer.context.get("request")
    if request is None or not request.user.has_perm("accounting.post_journalentry"):
        raise serializers.ValidationError(
            f"Which account holds an item's {what} is set by someone who may post journal entries, not by "
            "whoever keeps the item.")
    return account


# What a movement says about money. Warehouse Staff and Quality Inspectors read the stock ledger for its quantities
# and see none of these (O331).
MOVEMENT_MONEY = ("unit_cost", "value", "value_adjustment")


def sees_stock_value(request):
    """Whether the person asking may read what stock is worth; no request (code, the shell) reads everything."""
    return request is None or request.user.has_perm("inventory.view_stock_value")


class HidesStockMoney:
    """
    The one rule for what stock is worth over the API (O331): a serializer that carries it names those fields in
    `stock_money`, and they are left out for whoever lacks inventory.view_stock_value, nested lines included (a
    nested serializer reads its root's request). Warehouse Staff read money through the adjustments until every
    such serializer asked this, not only the stock ledger's.
    """

    stock_money = ()

    def to_representation(self, instance):
        row = super().to_representation(instance)
        if self.stock_money and not sees_stock_value(self.context.get("request")):
            for field in self.stock_money:
                row.pop(field, None)
        return row


# What an item says about money: at a standard cost, quantity x standard_cost is the stock's worth (O348).
ITEM_MONEY = ("standard_cost",)


def validate_stock_account(serializer, account):
    from .valuation import stock_account_refusal

    return validate_kept_account(serializer, account, "inventory_account", stock_account_refusal, "stock value")


def validate_cogs_account(serializer, account):
    from .valuation import cogs_account_refusal

    return validate_kept_account(serializer, account, "cogs_account", cogs_account_refusal, "cost of sales")


class ItemSerializer(HidesStockMoney, ExtensibleSerializerMixin, ModelSerializer):
    stock_money = ITEM_MONEY

    def validate_inventory_account(self, account):
        return validate_stock_account(self, account)

    def validate_cogs_account(self, account):
        return validate_cogs_account(self, account)

    def validate_tcs_section(self, section):
        """
        Whether its sales collect TCS is the accountant's to say: cleared by whoever keeps the item, every
        later scrap invoice collected nothing and nothing refused it (review F9).
        """
        before = getattr(self.instance, "tcs_section_id", None)
        if (section.pk if section else None) == before:
            return section
        request = self.context.get("request")
        if request is None or not request.user.has_perm("accounting.change_tcssection"):
            raise serializers.ValidationError(
                "Which TCS section an item's sales collect under is set by the accountant (who may change TCS "
                "sections), not by whoever keeps the item.")
        return section

    class Meta:
        model = Item
        fields = [
            "id", "sku", "gtin", "name", "description", "item_type", "stock_class", "uom",
            "track_inventory", "tracking", "costing_method", "standard_cost",
            "sale_price", "inventory_account", "cogs_account", "is_active",
            "hsn_code", "sales_taxes", "purchase_taxes", "tcs_section", "extra", "weight_tolerance_percent",
        ]
        # A standard cost cannot be assigned: changing it revalues the
        # stock on hand, which is a posting. set_standard_cost() does it.
        read_only_fields = ["standard_cost"]

    def validate(self, attrs):
        # A default a line would take must be a tax of that side (O395): a purchase-only tax among an item's sales
        # taxes would be charged to a customer.
        attrs = super().validate(attrs)
        for key, side in (("sales_taxes", "sales"), ("purchase_taxes", "purchase")):
            refused = Item.taxes_of_the_other_side(attrs.get(key, []), side)
            if refused:
                raise serializers.ValidationError({key: [refused]})
        return attrs


class StockMovementSerializer(HidesStockMoney, ModelSerializer):
    stock_money = MOVEMENT_MONEY

    # Named, so the stock ledger reads without a call per row.
    item_sku = serializers.CharField(source="item.sku", read_only=True)
    item_name = serializers.CharField(source="item.name", read_only=True)
    warehouse_code = serializers.CharField(source="warehouse.code", read_only=True)
    lot_code = serializers.CharField(source="lot.code", read_only=True, default="")

    class Meta:
        model = StockMovement
        fields = [
            "id", "item", "item_sku", "item_name", "warehouse", "warehouse_code",
            "movement_type", "uom", "lot", "lot_code", "bin",
            "quantity", "document_quantity", "unit_cost", "value_adjustment",
            "adjusts", "reference", "occurred_at", "notes",
        ]
        # The ledger restates a movement into the item's stocking unit
        # when it is written; document_quantity is what the paperwork
        # said, and is not something a caller sets.
        read_only_fields = ["document_quantity"]


# -- the documents -----------------------------------------------------
#
# Everything below was built and had no way in: adjustments, counts,
# transfers, lots, bins and reservations were reachable only from a
# Python shell. Posting, voiding and cancelling are actions rather than
# writable fields, because a status somebody can PATCH is not a state
# machine.


class LotSerializer(ModelSerializer):
    on_hand = serializers.SerializerMethodField()
    has_expired = serializers.SerializerMethodField()
    item_label = serializers.SerializerMethodField()
    # Why it may not go, in the release gate's words; "" when it may (O207). Computed, not stored.
    held_because = serializers.SerializerMethodField()

    def get_held_because(self, lot):
        from .tracking import held_because

        page = self.context.get("held_because")
        if page is not None and lot.pk in page:
            return page[lot.pk]
        return held_because(lot)

    @classmethod
    def many_init(cls, *args, **kwargs):
        kwargs["child"] = cls(*args[1:], **{k: v for k, v in kwargs.items() if k != "many"})
        return LotListSerializer(*args, **kwargs)

    def get_item_label(self, lot):
        return f"{lot.item.sku} · {lot.item.name}"

    class Meta:
        model = Lot
        fields = [
            "id", "item", "code", "expires_on", "manufactured_on",
            "supplier_reference", "notes", "is_active", "on_hand", "has_expired", "item_label",
            "held_because",
        ]

    def get_on_hand(self, lot):
        page = self.context.get("on_hand")
        if page is not None and lot.pk in page:
            return page[lot.pk]
        return lot.on_hand_at()

    def get_has_expired(self, lot):
        return lot.has_expired()


class LotListSerializer(serializers.ListSerializer):
    """A page of batches: the gate asked once for the page, not once a row (O231)."""

    def to_representation(self, data):
        from .tracking import held_because_page

        lots = list(data.all() if hasattr(data, "all") else data)
        self.child.context["held_because"] = held_because_page(lots)
        # And what each has on hand, in one sum for the page rather than one a row.
        totals = dict(StockMovement.objects.filter(lot__in=lots).values("lot_id")
                      .annotate(total=Sum("quantity")).values_list("lot_id", "total"))
        self.child.context["on_hand"] = {lot.pk: summed_quantity(totals.get(lot.pk)) for lot in lots}
        return super().to_representation(lots)


class StorageBinSerializer(ModelSerializer):
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)

    class Meta:
        model = StorageBin
        fields = [
            "id", "warehouse", "warehouse_name", "parent", "code", "name", "sequence",
            "is_pickable", "is_active",
        ]


class AdjustmentReasonSerializer(ModelSerializer):
    account_label = serializers.SerializerMethodField()

    class Meta:
        model = AdjustmentReason
        fields = ["id", "code", "name", "account", "account_label", "direction", "is_active",
                  "follows_books_opening"]

    def validate_account(self, account):
        """
        Where an adjustment's other side books is the accountant's to say: a Stores Manager who could point a
        reason at the payables credited them 50.00 with no vendor (O324). The type rule is the model's.
        """
        if getattr(self.instance, "account_id", None) == account.pk:
            return account  # unchanged: a legacy reason can be renamed; posting asks the type again
        refusal = offset_account_refusal(account)
        if refusal:
            raise serializers.ValidationError(refusal)
        request = self.context.get("request")
        if request is None or not request.user.has_perm("accounting.post_journalentry"):
            raise serializers.ValidationError(
                "Which account a stock adjustment reason books to is set by someone who may post journal "
                "entries, not by whoever keeps the stock.")
        return account

    def validate_follows_books_opening(self, follows):
        """Ticking it moves the reason to the books' opening account, so it takes the right the account takes (O542)."""
        if follows == bool(getattr(self.instance, "follows_books_opening", False)):
            return follows
        request = self.context.get("request")
        if request is None or not request.user.has_perm("accounting.post_journalentry"):
            raise serializers.ValidationError(
                "Whether a reason books to the books' opening account is set by someone who may post journal "
                "entries, not by whoever keeps the stock.")
        return follows

    def get_account_label(self, reason):
        return f"{reason.account.code} · {reason.account.name}" if reason.account_id else ""


class StockAdjustmentLineSerializer(HidesStockMoney, ModelSerializer):
    stock_money = ("revaluation", "unit_cost")
    item_label = serializers.SerializerMethodField()
    lot_code = serializers.CharField(source="lot.code", read_only=True, default="")

    def get_item_label(self, line):
        return f"{line.item.sku} · {line.item.name}"

    class Meta:
        model = StockAdjustmentLine
        fields = [
            "id", "adjustment", "item", "uom", "lot", "bin", "quantity",
            "revaluation", "unit_cost", "notes", "item_label", "lot_code",
        ]
        # unit_cost is given, not only read: a gain of something with no cost to take from (sweepings
        # never stocked, a found pallet) posts at the cost the line gives (the g22 month). Blank, the
        # line takes the average when it posts; a write-down given another cost is refused there.
        # The unit is the item's when not given (the model's save); required, no line could be
        # added from the screen, which never sends one.
        extra_kwargs = {"uom": {"required": False}}


def approval_of(serializer, document):
    """
    What holds a draft adjustment or count up past the company's limit (g105), and the figure to whoever reads
    stock value: on the one record read, as a list of them would price every line of every draft.
    """
    from apps.core.approvals import ApprovalStatus, told

    view = serializer.context.get("view")
    if document.posted or getattr(view, "action", None) == "list":
        return None
    request = serializer.context.get("request")
    reasons = [] if document.approved_at else document.approval_reasons()
    status = (ApprovalStatus.APPROVED if document.approved_at
              else ApprovalStatus.PENDING if reasons else ApprovalStatus.NOT_REQUIRED)
    return {"status": status, "reasons": [told(reason, getattr(request, "user", None)) for reason in reasons]}


class StockAdjustmentSerializer(HidesStockMoney, ModelSerializer):
    stock_money = ("total_value",)
    lines = StockAdjustmentLineSerializer(many=True, read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True, default="")
    reason_name = serializers.CharField(source="reason.name", read_only=True, default="")
    total_value = serializers.SerializerMethodField()
    voided = serializers.SerializerMethodField()
    # Who approved it past the company's limit, and what holds a draft up (g105).
    approved_by_name = serializers.CharField(source="approved_by", read_only=True, default="")
    approval = serializers.SerializerMethodField()

    def get_approval(self, adjustment):
        return approval_of(self, adjustment)

    class Meta:
        model = StockAdjustment
        fields = [
            "id", "number", "adjustment_date", "warehouse", "reason", "memo",
            "posted", "posted_at", "journal_entry", "voided_entry", "voided_at",
            "count", "lines", "total_value", "voided", "warehouse_name", "reason_name",
            "approved_by", "approved_by_name", "approved_at", "approval_note", "approval",
        ]
        read_only_fields = [
            "number", "posted", "posted_at", "journal_entry", "voided_entry",
            "voided_at", "count",
        ]

    def get_total_value(self, adjustment):
        return adjustment.total_value()

    def get_voided(self, adjustment):
        return adjustment.is_voided()


# Who reads what the books say on a sheet still being counted: whoever may post it (g108). A counter shown the
# books' figure writes it down; the sheet is blind to them until it posts, then reads as it always did.
READS_THE_BOOKS = "inventory.change_stockcount"


class StockCountLineSerializer(ModelSerializer):
    item_label = serializers.SerializerMethodField()
    lot_code = serializers.CharField(source="lot.code", read_only=True, default="")

    def get_item_label(self, line):
        return f"{line.item.sku} · {line.item.name}"

    variance = serializers.SerializerMethodField()

    class Meta:
        model = StockCountLine
        fields = [
            "id", "count", "item", "uom", "lot", "bin", "counted_quantity",
            "system_quantity", "variance", "notes", "item_label", "lot_code",
        ]
        read_only_fields = ["system_quantity"]

    def get_variance(self, line):
        return line.variance()

    def to_representation(self, line):
        row = super().to_representation(line)
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if not line.count.posted and not (user is not None and user.has_perm(READS_THE_BOOKS)):
            row.pop("system_quantity", None)
            row.pop("variance", None)
        return row


class StockCountSerializer(ModelSerializer):
    lines = StockCountLineSerializer(many=True, read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True, default="")
    reason_name = serializers.CharField(source="reason.name", read_only=True, default="")
    lines_count = serializers.SerializerMethodField()
    approved_by_name = serializers.CharField(source="approved_by", read_only=True, default="")
    approval = serializers.SerializerMethodField()

    def get_approval(self, count):
        return approval_of(self, count)

    def get_lines_count(self, count):
        return len(count.lines.all())

    class Meta:
        model = StockCount
        fields = [
            "id", "number", "count_date", "warehouse", "reason", "memo",
            "counted_by", "posted", "posted_at", "lines", "warehouse_name", "reason_name",
            "lines_count", "approved_by", "approved_by_name", "approved_at", "approval_note", "approval",
            "whole_warehouse", "frozen_at", "cycle_items",
        ]
        read_only_fields = ["number", "posted", "posted_at", "frozen_at", "cycle_items"]


class StockTransferLineSerializer(ModelSerializer):
    item_label = serializers.SerializerMethodField()
    lot_code = serializers.CharField(source="lot.code", read_only=True, default="")

    def get_item_label(self, line):
        return f"{line.item.sku} · {line.item.name}"

    outstanding = serializers.SerializerMethodField()

    class Meta:
        model = StockTransferLine
        fields = [
            "id", "transfer", "item", "uom", "lot", "from_bin", "to_bin",
            "quantity", "notes", "outstanding", "item_label", "lot_code",
        ]
        # The item's unit when not given, as the adjustment line's.
        extra_kwargs = {"uom": {"required": False}}

    def get_outstanding(self, line):
        if line.transfer.status == "closed_short":
            # Written off as it was closed short (O731): nothing is still to arrive.
            return Decimal("0")
        return line.quantity_outstanding()


class StockTransferShortCloseSerializer(ModelSerializer):
    adjustment_number = serializers.CharField(source="adjustment.number", read_only=True, default="")

    class Meta:
        model = StockTransferShortClose
        fields = ["id", "transfer", "adjustment", "adjustment_number", "reason", "closed_on", "note", "closed_by",
                  "reopened_at", "reopened_reason"]
        read_only_fields = fields


class StockTransferSerializer(ModelSerializer):
    lines = StockTransferLineSerializer(many=True, read_only=True)
    short_closes = StockTransferShortCloseSerializer(many=True, read_only=True)
    from_name = serializers.CharField(source="from_warehouse.name", read_only=True, default="")
    to_name = serializers.CharField(source="to_warehouse.name", read_only=True, default="")

    class Meta:
        model = StockTransfer
        fields = [
            "id", "number", "transfer_date", "from_warehouse", "to_warehouse",
            "transit_warehouse", "status", "reference", "memo",
            "dispatched_at", "received_at", "cancelled_at", "lines", "from_name", "to_name", "short_closes",
            "write_off_waiting",
        ]
        read_only_fields = [
            "number", "status", "dispatched_at", "received_at", "cancelled_at", "write_off_waiting",
        ]


class StockReservationSerializer(ModelSerializer):
    remaining = serializers.SerializerMethodField()
    item_label = serializers.SerializerMethodField()
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True, default="")
    held_for = serializers.SerializerMethodField()

    def get_item_label(self, reservation):
        return f"{reservation.item.sku} · {reservation.item.name}"

    def get_held_for(self, reservation):
        return str(reservation.source) if reservation.source is not None else ""

    class Meta:
        model = StockReservation
        fields = [
            "id", "item", "warehouse", "quantity", "consumed", "remaining",
            "released_at", "released_reason", "item_label", "warehouse_name", "held_for",
        ]
        read_only_fields = fields

    def get_remaining(self, reservation):
        return reservation.remaining()


class ItemAttributeValueSerializer(ModelSerializer):
    class Meta:
        model = ItemAttributeValue
        fields = ["id", "attribute", "code", "name", "sequence", "is_active"]


class ItemAttributeSerializer(ModelSerializer):
    values = ItemAttributeValueSerializer(many=True, read_only=True)

    class Meta:
        model = ItemAttribute
        fields = ["id", "code", "name", "sequence", "is_active", "values"]


class ItemTemplateSerializer(ModelSerializer):
    variant_count = serializers.SerializerMethodField()

    def validate_inventory_account(self, account):
        return validate_stock_account(self, account)

    def validate_cogs_account(self, account):
        return validate_cogs_account(self, account)

    class Meta:
        model = ItemTemplate
        fields = [
            "id", "code", "name", "description", "uom", "item_type",
            "track_inventory", "tracking", "costing_method",
            "inventory_account", "cogs_account", "sale_price", "attributes",
            "is_active", "variant_count",
        ]

    def get_variant_count(self, template):
        return template.variants.count()
