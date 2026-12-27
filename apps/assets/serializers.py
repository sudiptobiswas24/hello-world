from rest_framework import serializers

from apps.core.api import ModelSerializer

from .models import AssetCategory, DepreciationEntry, FixedAsset
from apps.core.customfields import ExtensibleSerializerMixin


class AssetCategorySerializer(ModelSerializer):
    class Meta:
        model = AssetCategory
        fields = ["id", "code", "name", "asset_account", "accumulated_account",
                  "expense_account", "disposal_account", "proceeds_account", "default_life_months",
                  "method", "is_active", "tax_block", "life_class", "residual_percent", "residual_justification"]


class DepreciationEntrySerializer(ModelSerializer):
    class Meta:
        model = DepreciationEntry
        fields = ["id", "asset", "period_end", "amount", "journal_entry", "reversal", "kind", "to_disposal"]
        read_only_fields = fields


class FixedAssetSerializer(ExtensibleSerializerMixin, ModelSerializer):
    category_name = serializers.CharField(source="category.name", read_only=True)
    vendor_name = serializers.CharField(source="vendor.name", read_only=True, default="")
    accumulated = serializers.SerializerMethodField()
    net_book_value = serializers.SerializerMethodField()
    monthly_charge = serializers.SerializerMethodField()
    out_on_pass = serializers.SerializerMethodField()
    damaged_on_return = serializers.SerializerMethodField()
    buyer_name = serializers.CharField(source="buyer.name", read_only=True, default="")
    sale_invoices = serializers.SerializerMethodField()
    parent_number = serializers.CharField(source="parent.number", read_only=True, default="")
    replaced_part_number = serializers.CharField(source="replaced_part.number", read_only=True, default="")
    retired_by_number = serializers.CharField(source="retired_by.number", read_only=True, default="")
    life_class_name = serializers.SerializerMethodField()
    split_off = serializers.SerializerMethodField()

    class Meta:
        model = FixedAsset
        fields = ["id", "number", "name", "category", "vendor", "bill_line",
                  "acquisition_date", "in_service_date", "cost",
                  "salvage_value", "life_months", "depreciated_before", "opening_depreciation", "status", "disposed_on",
                  "capitalisation_entry", "disposal_entry", "reinstatement_entry", "accumulated",
                  "net_book_value", "monthly_charge", "category_name", "vendor_name", "extra",
                  "asset_account", "accumulated_account", "method", "tax_block", "disposal_proceeds",
                  "out_on_pass", "damaged_on_return", "buyer", "buyer_name", "proceeds_account", "sale_invoices",
                  "parent", "parent_number", "replaced_part", "replaced_part_number", "retired_by", "retired_by_number",
                  "life_class", "life_class_name", "split_off", "residual_justification"]
        read_only_fields = ["number", "bill_line", "status", "disposed_on",
                            "capitalisation_entry", "disposal_entry", "reinstatement_entry",
                            "asset_account", "accumulated_account", "method", "disposal_proceeds",
                            "buyer", "proceeds_account", "retired_by", "life_class", "residual_justification"]

    def get_life_class_name(self, obj):
        """Its Schedule II Part C class: kept as it went into service, its category's while a draft."""
        from .schedule_ii import life_class_of

        life_class = life_class_of(obj)
        return str(life_class) if life_class else ""

    def get_split_off(self, obj):
        """Split off its machine's capitalisation: a part of that machine until rejoined, its machine fixed."""
        return obj.stands_on_its_machine()

    def get_sale_invoices(self, obj):
        """The invoices (and credit notes) that billed its sale, read from the ledger (O729)."""
        return obj.sale_invoices() if obj.disposed_on else []

    def get_damaged_on_return(self, obj):
        """
        Came back damaged on a gate pass: the register asks for an impairment review. Nothing is written down
        from the pass; a write-down is the register's own decision.
        """
        rows = [entry for line in obj.gate_pass_lines.all()
                for entry in line.returns.filter(condition="damaged", cancelled_at__isnull=True)]
        if not rows:
            return None
        latest = max(rows, key=lambda entry: (entry.returned_on, entry.pk))
        return {"pass": latest.line.gate_pass.number, "returned_on": latest.returned_on, "note": latest.note,
                "impairment_review": True}

    def get_out_on_pass(self, obj):
        """The returnable gate pass it is out on (L18), read through the pass's own pointer: out until back."""
        for line in obj.gate_pass_lines.filter(gate_pass__status="out", gate_pass__kind="returnable"):
            if line.outstanding() > 0:
                gate_pass = line.gate_pass
                return {"id": gate_pass.pk, "number": gate_pass.number, "party": gate_pass.party_name,
                        "expected_return_date": gate_pass.expected_return_date}
        return None

    def get_accumulated(self, obj):
        return obj.accumulated()

    def get_net_book_value(self, obj):
        return obj.net_book_value()

    def get_monthly_charge(self, obj):
        return obj.monthly_charge()
