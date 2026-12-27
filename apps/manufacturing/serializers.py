from decimal import Decimal

from rest_framework import serializers

from apps.core.api import ModelSerializer, Serializer

from apps.inventory.serializers import HidesStockMoney

from .bom import BillOfMaterials, BomByproduct, BomComponent
from .orders import (
    MaterialIssue,
    MaterialIssueLine,
    ProductionByproduct,
    ProductionEntry,
    TimeBooking,
    WorkCentre,
    WorkOrder,
    WorkOrderComponent,
    WorkOrderOperation,
)
from .bom import BomSubstitute
from .costing import CostVersion, StandardCost
from .changeover import ChangeoverRule, SetupFamily
from .jobwork import JobWorkChallan, JobWorkLine, JobWorkLoss
from .machines import Machine
from .targets import ProductionTarget
from .certificates import TestCertificate
from .energy import EnergyMeter, EnergyTariff, MeterReading
from .inward import (
    CustomerMaterialReceipt,
    CustomerMaterialReceiptLine,
    CustomerMaterialReturn,
    CustomerMaterialReturnLine,
)
from .quoting import CostSheet, CostSheetLine, MaterialRate, QuotePolicy, StageRate
from .maintenance import MaintenanceJob, MaintenanceSchedule
from .rolls import FabricRoll
from .tooling import PrintDesign, Tool, ToolRenewal, ToolUsage
from .liners import FilmSpecification, LinerSpecification
from .manning import CrewAssignment
from .routing import AlternateRouting, Routing, RoutingOperation
from .scrap import OperationReport, ProductionScrap, ScrapReason
from .rebatch import Rebatch, RebatchLine
from .shifts import Downtime, DowntimeReason, Shift
from apps.accounting.models import Tax
from apps.inventory.models import Item
from apps.sales.models import Quotation

from .woven import (
    FOLD_ALLOWANCE_CM, BagSpecification, FabricSpecification, TapeSpecification,
)
from apps.core.customfields import ExtensibleSerializerMixin


class TapeSpecificationSerializer(ModelSerializer):
    virgin_percent = serializers.SerializerMethodField()
    metres_per_kg = serializers.SerializerMethodField()

    class Meta:
        model = TapeSpecification
        fields = [
            "id", "code", "name", "tape_item", "denier", "tape_width_mm",
            "draw_ratio", "virgin_granule", "regrind_item", "regrind_percent",
            "filler_item", "filler_percent", "masterbatch_item",
            "masterbatch_percent", "uv_item", "uv_percent",
            "extrusion_waste_percent", "waste_recovered_percent",
            "denier_tolerance_percent", "min_tenacity_gpd", "elongation_min_percent",
            "elongation_max_percent",
            "bom", "is_active", "virgin_percent", "metres_per_kg",
            "valid_from", "valid_to", "routing",
        ]
        read_only_fields = ["bom"]

    def get_virgin_percent(self, obj):
        return obj.virgin_percent()

    def get_metres_per_kg(self, obj):
        return round(obj.metres_per_kg(), 2)


class FilmSpecificationSerializer(ModelSerializer):
    grams_per_metre = serializers.SerializerMethodField()

    class Meta:
        model = FilmSpecification
        fields = [
            "id", "code", "name", "film_item", "micron", "lay_flat_width_cm",
            "base_polymer", "lldpe_item", "lldpe_percent", "masterbatch_item",
            "masterbatch_percent", "extrusion_waste_percent", "waste_item",
            "waste_recovered_percent", "micron_tolerance_percent", "routing", "valid_from",
            "valid_to", "bom", "is_active", "grams_per_metre",
        ]
        read_only_fields = ["bom"]

    def get_grams_per_metre(self, obj):
        return str(obj.grams_per_metre().quantize(Decimal("0.001")))


class LinerSpecificationSerializer(ModelSerializer):
    liner_grams = serializers.SerializerMethodField()

    class Meta:
        model = LinerSpecification
        fields = [
            "id", "code", "name", "liner_item", "film", "cut_length_cm", "seal_waste_percent",
            "waste_recovered_percent", "weight_tolerance_percent", "routing", "valid_from",
            "valid_to", "bom", "is_active", "liner_grams",
        ]
        read_only_fields = ["bom"]

    def get_liner_grams(self, obj):
        return str(obj.liner_grams().quantize(Decimal("0.001")))


class FabricSpecificationSerializer(ModelSerializer):
    gsm = serializers.SerializerMethodField()
    gsm_deviation_percent = serializers.SerializerMethodField()
    grams_per_metre = serializers.SerializerMethodField()
    metres_per_kg = serializers.SerializerMethodField()

    class Meta:
        model = FabricSpecification
        fields = [
            "id", "code", "name", "fabric_item", "warp_tape", "weft_tape",
            "ends_per_inch", "picks_per_inch", "lay_flat_width_cm", "shrink_percent", "weave",
            "is_leno",
            "target_gsm", "gsm_tolerance_percent", "weaving_waste_percent",
            "waste_recovered_percent", "loom_waste_item", "bom", "is_active",
            "gsm", "gsm_deviation_percent", "grams_per_metre", "metres_per_kg",
            "warp_strength_min_n", "weft_strength_min_n", "mesh_tolerance_per_inch",
            "valid_from", "valid_to", "routing",
        ]
        read_only_fields = ["bom"]

    def get_gsm(self, obj):
        return round(obj.gsm(), 3)

    def get_gsm_deviation_percent(self, obj):
        return round(obj.gsm_deviation_percent(), 3)

    def get_grams_per_metre(self, obj):
        return round(obj.grams_per_metre(), 3)

    def get_metres_per_kg(self, obj):
        return round(obj.metres_per_kg(), 4)


class FoldAllowanceDefault:
    """
    A fold named without an allowance takes the fold's own: 1.25 inches
    single, 2 double, 0.75 easy-open without fold. Given one, it stands.
    """

    def validate(self, attrs):
        attrs = super().validate(attrs)
        fold = attrs.get("fold_type")
        if fold and "bottom_hem_cm" not in self.initial_data:
            attrs["bottom_hem_cm"] = FOLD_ALLOWANCE_CM[fold]
        return attrs


class CoatingLineSerializer(Serializer):
    item = serializers.PrimaryKeyRelatedField(queryset=Item.objects.all())
    item_label = serializers.SerializerMethodField()
    parts = serializers.DecimalField(max_digits=10, decimal_places=3)

    def get_item_label(self, line):
        return f"{line.item.sku} · {line.item.name}"


class BagSpecificationSerializer(FoldAllowanceDefault, ModelSerializer):
    # Written through the specification, never line by line, so that
    # the blend is checked and the bill rebuilt in the same save.
    coating = CoatingLineSerializer(many=True, required=False, source="coating_lines")
    cut_length_cm = serializers.SerializerMethodField()
    fabric_area_sqm = serializers.SerializerMethodField()
    fabric_grams = serializers.SerializerMethodField()
    bag_grams = serializers.SerializerMethodField()
    fabric_metres_per_bag = serializers.SerializerMethodField()
    construction = serializers.SerializerMethodField()

    class Meta:
        model = BagSpecification
        fields = [
            "id", "code", "name", "bag_item", "fabric", "bag_width_cm",
            "bag_length_cm", "bottom_hem_cm", "top_hem_cm", "is_laminated",
            "lamination_gsm", "coating", "lamination_waste_percent",
            "print_colours", "print_colours_back", "ink_grams_per_sqm_per_colour",
            "ink_item", "reducer_item", "reducer_percent", "solvent_item", "solvent_percent",
            "fold_type", "thread_grams_per_bag", "thread_denier", "stitches_per_dm",
            "thread_item", "liner_item", "print_design", "registration_tolerance_mm",
            "max_delta_e", "seconds_item", "seconds_percent",
            "seam_strength_min_n",
            "drop_test_drops", "bond_strength_min_n", "uv_retention_min_percent",
            "uv_exposure_hours",
            "liner_grams_per_bag", "conversion_waste_percent",
            "waste_recovered_percent", "cutting_waste_item", "bom", "is_active",
            "gusset_cm", "closure", "bopp_film_item", "bopp_micron", "bopp_faces",
            "bopp_waste_percent", "valve_patch_item", "valve_patch_grams",
            "cover_patch_item", "cover_patch_grams", "handle_item", "handle_grams",
            "dcut_area_sqcm", "metallic_film_item", "metallic_micron",
            "metallic_coverage_percent", "liner_micron",
            "liner_width_cm", "liner_length_cm", "target_grams", "weight_tolerance_percent",
            "cut_length_cm", "fabric_area_sqm", "fabric_grams", "bag_grams",
            "fabric_metres_per_bag", "construction",
            "valid_from", "valid_to", "lamination_tolerance_percent", "routing",
        ]
        read_only_fields = ["bom"]

    def get_cut_length_cm(self, obj):
        return obj.cut_length_cm()

    def get_construction(self, obj):
        return obj.construction()

    def get_fabric_area_sqm(self, obj):
        return round(obj.fabric_area_sqm(), 6)

    def get_fabric_grams(self, obj):
        return round(obj.fabric_grams(), 4)

    def get_bag_grams(self, obj):
        return round(obj.bag_grams(), 4)

    def get_fabric_metres_per_bag(self, obj):
        return round(obj.fabric_metres_per_bag(), 4)

    def _save(self, instance, validated_data):
        blend = validated_data.pop("coating_lines", None)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        if blend is not None:
            instance.set_coating([(row["item"], row["parts"]) for row in blend])
        instance.save()
        return instance

    def create(self, validated_data):
        return self._save(BagSpecification(), validated_data)

    def update(self, instance, validated_data):
        return self._save(instance, validated_data)


class BagSolveSerializer(FoldAllowanceDefault, ModelSerializer):
    """
    A sack described before any fabric exists for it: the construction,
    the contracted weight and the loom's mesh, and nothing saved.
    """

    target_grams = serializers.DecimalField(max_digits=10, decimal_places=3,
                                            min_value=Decimal("0.001"))
    ends_per_inch = serializers.DecimalField(max_digits=6, decimal_places=2,
                                             min_value=Decimal("0.01"))
    picks_per_inch = serializers.DecimalField(max_digits=6, decimal_places=2,
                                              min_value=Decimal("0.01"))
    shrink_percent = serializers.DecimalField(
        max_digits=5, decimal_places=2, min_value=Decimal("0"), max_value=Decimal("99.99"),
        default=FabricSpecification._meta.get_field("shrink_percent").default,
    )
    warp_tape_denier = serializers.DecimalField(max_digits=8, decimal_places=2,
                                                min_value=Decimal("0.01"), required=False)

    class Meta:
        model = BagSpecification
        fields = [
            "bag_width_cm", "bag_length_cm", "gusset_cm", "bottom_hem_cm", "top_hem_cm",
            "is_laminated", "lamination_gsm", "bopp_micron", "bopp_faces",
            "print_colours", "print_colours_back", "ink_grams_per_sqm_per_colour",
            "fold_type", "thread_grams_per_bag", "thread_denier", "stitches_per_dm",
            "liner_grams_per_bag", "liner_micron",
            "liner_width_cm", "liner_length_cm", "valve_patch_grams", "cover_patch_grams",
            "handle_grams", "dcut_area_sqcm", "metallic_micron", "metallic_coverage_percent",
            "weight_tolerance_percent", "target_grams", "ends_per_inch", "picks_per_inch",
            "shrink_percent", "warp_tape_denier",
        ]


class TestCertificateSerializer(ModelSerializer):
    delivery_number = serializers.CharField(source="delivery.number", read_only=True)
    customer_name = serializers.CharField(source="delivery.sales_order.customer.name", read_only=True)

    class Meta:
        model = TestCertificate
        fields = ["id", "number", "delivery", "issued_on", "content", "voided_at",
                  "voided_reason", "delivery_number", "customer_name"]
        read_only_fields = fields


class MaterialRateSerializer(ModelSerializer):
    item_label = serializers.SerializerMethodField()

    def get_item_label(self, row):
        return f"{row.item.sku} · {row.item.name}"

    class Meta:
        model = MaterialRate
        fields = ["id", "item", "rate", "valid_from", "note", "item_label"]


class CustomerMaterialReceiptLineSerializer(ModelSerializer):
    lot_code = serializers.CharField(source="lot.code", read_only=True, default="")
    item_label = serializers.SerializerMethodField()

    def get_item_label(self, row):
        return f"{row.item.sku} · {row.item.name}"

    class Meta:
        model = CustomerMaterialReceiptLine
        fields = ["id", "receipt", "item", "lot", "quantity", "declared_value", "item_label", "lot_code"]


class CustomerMaterialReceiptSerializer(ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)
    lines = CustomerMaterialReceiptLineSerializer(many=True, read_only=True)

    class Meta:
        model = CustomerMaterialReceipt
        fields = ["id", "number", "customer", "warehouse", "received_on", "their_challan",
                  "their_challan_date", "posted", "posted_at", "voided_at", "voided_reason",
                  "lines", "customer_name", "warehouse_name"]
        read_only_fields = ["number", "posted", "posted_at", "voided_at", "voided_reason"]
        validators = []


class CustomerMaterialReturnLineSerializer(ModelSerializer):
    lot_code = serializers.CharField(source="lot.code", read_only=True, default="")
    item_label = serializers.SerializerMethodField()

    def get_item_label(self, row):
        return f"{row.item.sku} · {row.item.name}"

    class Meta:
        model = CustomerMaterialReturnLine
        fields = ["id", "material_return", "receipt_line", "item", "lot", "quantity", "item_label", "lot_code"]
        # Taken from the receipt line when not given (the model's save).
        extra_kwargs = {"item": {"required": False}}


class CustomerMaterialReturnSerializer(ModelSerializer):
    customer_name = serializers.CharField(source="customer.name", read_only=True)
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)
    lines = CustomerMaterialReturnLineSerializer(many=True, read_only=True)

    class Meta:
        model = CustomerMaterialReturn
        fields = ["id", "number", "customer", "warehouse", "returned_on", "posted",
                  "posted_at", "voided_at", "voided_reason", "lines", "customer_name", "warehouse_name"]
        read_only_fields = ["number", "posted", "posted_at", "voided_at", "voided_reason"]


class EnergyMeterSerializer(ModelSerializer):
    serves = serializers.SerializerMethodField()

    class Meta:
        model = EnergyMeter
        fields = ["id", "code", "machine", "work_centre", "serves", "multiplier", "installed_on",
                  "initial_reading", "retired_on"]

    def get_serves(self, obj):
        return str(obj.serves())


class MeterReadingSerializer(ModelSerializer):
    meter_code = serializers.CharField(source="meter.code", read_only=True)
    shift_name = serializers.CharField(source="shift.name", read_only=True, default="")
    read_by_name = serializers.CharField(source="read_by.party.name", read_only=True, default="")

    class Meta:
        model = MeterReading
        fields = ["id", "meter", "meter_code", "shift_date", "shift", "shift_name", "reading",
                  "max_demand_kva", "power_factor", "read_by", "read_by_name", "voided_at", "voided_reason"]
        read_only_fields = ["voided_at", "voided_reason"]
        validators = []


class EnergyTariffSerializer(ModelSerializer):
    class Meta:
        model = EnergyTariff
        fields = ["id", "rate", "valid_from", "note"]


class StageRateSerializer(ModelSerializer):
    work_centre_name = serializers.CharField(source="work_centre.name", read_only=True, default="")

    class Meta:
        model = StageRate
        fields = ["id", "stage", "rate", "valid_from", "note",
            "work_centre", "work_centre_name",
        ]


class ProductionTargetSerializer(ModelSerializer):
    work_centre_code = serializers.CharField(source="work_centre.code", read_only=True)
    machine_code = serializers.CharField(source="machine.code", read_only=True, default="")
    shift_code = serializers.CharField(source="shift.code", read_only=True, default="")
    uom_code = serializers.CharField(source="uom.code", read_only=True)

    class Meta:
        model = ProductionTarget
        fields = ["id", "work_centre", "machine", "shift", "quantity", "uom", "valid_from", "note",
                  "work_centre_code", "machine_code", "shift_code", "uom_code"]


class QuotePolicySerializer(ModelSerializer):
    class Meta:
        model = QuotePolicy
        fields = ["id", "overhead_percent", "margin_percent", "valid_from", "note"]


class CostSheetLineSerializer(ModelSerializer):
    class Meta:
        model = CostSheetLine
        fields = ["kind", "stage", "item", "description", "quantity", "rate", "amount",
                  "last_receipt_cost"]


class CostSheetSerializer(ModelSerializer):
    lines = CostSheetLineSerializer(many=True, read_only=True)
    specification_code = serializers.CharField(source="specification.code", read_only=True)
    per_kg = serializers.SerializerMethodField()
    order_value = serializers.SerializerMethodField()

    class Meta:
        model = CostSheet
        fields = [
            "id", "specification", "quantity", "costed_on", "bag_grams", "overhead_percent",
            "margin_percent", "material", "conversion", "credit", "overhead", "cost", "price",
            "quoted_price", "per_kg", "order_value", "quotation_line", "lines", "specification_code",
        ]
        read_only_fields = fields

    def get_per_kg(self, obj):
        return str(obj.per_kg())

    def get_order_value(self, obj):
        return str(obj.order_value())


class CostSheetRequestSerializer(Serializer):
    specification = serializers.PrimaryKeyRelatedField(queryset=BagSpecification.objects.all())
    quantity = serializers.DecimalField(max_digits=14, decimal_places=2, min_value=Decimal("1"))
    costed_on = serializers.DateField(required=False)
    margin_percent = serializers.DecimalField(max_digits=6, decimal_places=2, required=False)


class CarriedQuotationField(serializers.PrimaryKeyRelatedField):
    """A quotation the login may price: for a rep, their own customers' only."""

    def get_queryset(self):
        from apps.sales.scoping import UNLIMITED, carried_by, rep_limit

        rep = rep_limit(self.context["request"].user)
        quotations = Quotation.objects.all()
        return quotations if rep is UNLIMITED else quotations.filter(carried_by(rep, "customer"))


class QuoteRequestSerializer(Serializer):
    quotation = CarriedQuotationField()
    # As every line's taxes since O459: named, even as [], set as sent; not named, the sack's own. Required as it
    # was, the screen named [] for everyone, and every sack it put on went out with no tax (O667).
    taxes = serializers.PrimaryKeyRelatedField(queryset=Tax.objects.all(), many=True,
                                               allow_empty=True, required=False)


class BomSubstituteSerializer(ModelSerializer):
    item_label = serializers.SerializerMethodField()
    instead_of = serializers.SerializerMethodField()

    def get_item_label(self, row):
        return f"{row.item.sku} · {row.item.name}"

    def get_instead_of(self, row):
        return f"{row.component.item.sku} · {row.component.item.name}"

    class Meta:
        model = BomSubstitute
        fields = ["id", "component", "item", "quantity_per", "priority",
                  "is_active", "notes", "item_label", "instead_of"]


class BomComponentSerializer(ModelSerializer):
    gross_quantity = serializers.SerializerMethodField()
    substitutes = BomSubstituteSerializer(many=True, read_only=True)
    item_label = serializers.SerializerMethodField()
    uom_code = serializers.CharField(source="uom.code", read_only=True)

    def get_item_label(self, row):
        return f"{row.item.sku} · {row.item.name}"


    class Meta:
        model = BomComponent
        fields = ["id", "bom", "item", "quantity", "uom", "waste_percent",
                  "line_number", "notes", "gross_quantity", "substitutes", "item_label", "uom_code"]

    def get_gross_quantity(self, obj):
        return round(obj.gross_quantity(), 6)


class BomByproductSerializer(ModelSerializer):
    item_label = serializers.SerializerMethodField()
    uom_code = serializers.CharField(source="uom.code", read_only=True)

    def get_item_label(self, row):
        return f"{row.item.sku} · {row.item.name}"

    class Meta:
        model = BomByproduct
        fields = ["id", "bom", "item", "quantity", "uom", "valuation",
                  "cost_share_percent", "line_number", "item_label", "uom_code"]


class BillOfMaterialsSerializer(ModelSerializer):
    components = BomComponentSerializer(many=True, read_only=True)
    byproducts = BomByproductSerializer(many=True, read_only=True)
    routing_name = serializers.CharField(source="routing.name", read_only=True, default="")
    item_label = serializers.SerializerMethodField()
    uom_code = serializers.CharField(source="uom.code", read_only=True)

    def get_item_label(self, row):
        return f"{row.item.sku} · {row.item.name}"


    class Meta:
        model = BillOfMaterials
        fields = ["id", "item", "version", "name", "quantity_produced", "uom",
                  "is_computed", "is_default", "is_active", "is_rework",
                  "backflush", "expected_reject_percent", "notes",
                  "components", "byproducts",
            "routing", "valid_from", "valid_to", "is_phantom",
            "item_label", "uom_code", "routing_name",
        ]
        read_only_fields = ["is_computed"]


class StandardCostSerializer(ModelSerializer):
    item_label = serializers.SerializerMethodField()

    def get_item_label(self, row):
        return f"{row.item.sku} · {row.item.name}"

    class Meta:
        model = StandardCost
        fields = ["id", "version", "item", "material", "conversion",
                  "byproduct_credit", "total", "is_rolled", "bom", "notes", "item_label"]
        read_only_fields = ["total", "is_rolled", "bom"]


class CostVersionSerializer(ModelSerializer):
    is_published = serializers.BooleanField(read_only=True)
    items = serializers.SerializerMethodField()

    class Meta:
        model = CostVersion
        fields = ["id", "code", "name", "effective_from", "notes",
                  "published_at", "published_on", "revaluation_entry",
                  "is_published", "items"]
        read_only_fields = ["published_at", "published_on",
                            "revaluation_entry"]

    def get_items(self, obj):
        return obj.costs.count()


class MaintenanceScheduleSerializer(ModelSerializer):
    hours_remaining = serializers.SerializerMethodField()
    due_on = serializers.SerializerMethodField()
    is_due = serializers.SerializerMethodField()

    class Meta:
        model = MaintenanceSchedule
        fields = ["id", "work_centre", "machine", "serves", "name", "every_days",
                  "every_run_hours", "duration_minutes", "last_done_on",
                  "is_active", "notes", "hours_remaining", "due_on", "is_due"]

    serves = serializers.SerializerMethodField()

    def get_serves(self, obj):
        return str(obj.machine or obj.work_centre)

    def get_hours_remaining(self, obj):
        return obj.hours_remaining()

    def get_due_on(self, obj):
        return obj.due_on()

    def get_is_due(self, obj):
        return obj.is_due()


class MaintenanceJobSerializer(ModelSerializer):
    serves = serializers.SerializerMethodField()
    title = serializers.SerializerMethodField()
    status = serializers.SerializerMethodField()
    schedule_name = serializers.CharField(source="schedule.name", read_only=True, default="")
    technician_name = serializers.CharField(source="technician.party.name", read_only=True, default="")

    class Meta:
        model = MaintenanceJob
        fields = ["id", "schedule", "schedule_name", "work_centre", "machine", "serves", "title",
                  "status", "due_on", "planned_minutes", "done_on", "actual_minutes", "downtime",
                  "notes", "is_breakdown", "fault", "technician", "technician_name", "cause",
                  "action_taken", "cancelled_at", "cancelled_reason", "labour_minutes"]
        # A schedule's job is raised from the schedule, which refuses a
        # second one on the board; typed in, it would not be asked.
        read_only_fields = ["schedule", "done_on", "actual_minutes", "downtime", "is_breakdown", "cause",
                            "action_taken", "cancelled_at", "cancelled_reason"]

    labour_minutes = serializers.SerializerMethodField()

    def get_labour_minutes(self, obj):
        return str(obj.labour_minutes())

    def get_serves(self, obj):
        return str(obj.machine or obj.work_centre)

    def get_title(self, obj):
        # What the job is, in the words it was raised with.
        return (obj.schedule.name if obj.schedule_id else obj.fault) or obj.notes or "Repair"

    def get_status(self, obj):
        return "cancelled" if obj.cancelled_at else "done" if obj.done_on else "open"


class MaintenanceJobDetailSerializer(MaintenanceJobSerializer):
    """One job, with the fitters' time and the spares on it."""

    labour = serializers.SerializerMethodField()
    spares = serializers.SerializerMethodField()
    spares_value = serializers.SerializerMethodField()

    class Meta(MaintenanceJobSerializer.Meta):
        # Method fields that return a list: sent, refused beside the field (apps.core.api, O587).
        read_back_lists = ["labour", "spares"]
        fields = MaintenanceJobSerializer.Meta.fields + ["labour", "spares", "spares_value"]

    def get_labour(self, obj):
        return [{"id": row.pk, "technician_name": row.technician.party.name,
                 "worked_on": row.worked_on, "minutes": str(row.minutes)}
                for row in obj.labour.select_related("technician__party")]

    def get_spares(self, obj):
        rows = []
        for issue in obj.spares.select_related("adjustment").prefetch_related("adjustment__lines__item"):
            rows.append({
                "id": issue.pk, "adjustment": issue.adjustment.number,
                "items": ", ".join(f"{line.item.sku} x {abs(line.quantity).normalize():f}"
                                   for line in issue.adjustment.lines.all()),
                "value": str(issue.value()), "standing": issue.is_standing(),
            })
        return rows

    def get_spares_value(self, obj):
        return str(obj.spares_value())


class PrintDesignSerializer(ModelSerializer):
    is_approved = serializers.BooleanField(read_only=True)
    customer_name = serializers.CharField(source="customer.name", read_only=True, default="")
    cylinders_short_by = serializers.SerializerMethodField()
    # O822: the approval is the artwork's in sales, read here, never kept on the design.
    artwork_title = serializers.CharField(source="artwork.title", read_only=True, default="")
    approved_version = serializers.SerializerMethodField()
    approved_on = serializers.SerializerMethodField()
    approved_by = serializers.SerializerMethodField()
    # The bag its specifications print, which the artwork it names must be of (refuse_another_bags_artwork): the
    # screen's picker asks for that bag's artworks only (O951). None while it prints no bag, when any of its
    # customer's artworks may be named, or bags of more than one item, when none can.
    prints_item = serializers.SerializerMethodField()

    class Meta:
        model = PrintDesign
        fields = ["id", "code", "name", "customer", "colours",
                  "artwork_reference", "artwork", "engraving_lead_days",
                  "is_active", "notes", "is_approved", "cylinders_short_by", "ready_on", "customer_name",
                  "artwork_title", "approved_version", "approved_on", "approved_by", "prints_item"]

    def get_prints_item(self, obj):
        items = {spec.bag_item_id for spec in obj.bag_specifications.all()}
        return items.pop() if len(items) == 1 else None

    def get_approved_version(self, obj):
        version = obj.approval()
        return version.number if version is not None else None

    def get_approved_on(self, obj):
        version = obj.approval()
        return version.decided_on if version is not None else None

    def get_approved_by(self, obj):
        version = obj.approval()
        return version.decided_by if version is not None else ""

    ready_on = serializers.SerializerMethodField()

    def get_ready_on(self, obj):
        from django.utils import timezone

        return obj.readiness(timezone.localdate())[0]

    def get_cylinders_short_by(self, obj):
        return obj.cylinder_set()["short_by"]


class ToolSerializer(ModelSerializer):
    work_centre_name = serializers.CharField(source="work_centre.name", read_only=True, default="")
    used = serializers.SerializerMethodField()
    remaining = serializers.SerializerMethodField()
    used_percent = serializers.SerializerMethodField()
    is_worn = serializers.SerializerMethodField()
    used_ever = serializers.SerializerMethodField()
    life_since = serializers.SerializerMethodField()
    engravings = serializers.SerializerMethodField()
    design_code = serializers.CharField(source="design.code", read_only=True, default="")

    class Meta:
        model = Tool
        fields = ["id", "code", "name", "kind", "design", "work_centre",
                  "life_limit", "life_uom", "status", "acquired_on", "notes",
                  "used", "remaining", "used_percent", "is_worn", "expected_on",
                  "work_centre_name", "used_ever", "life_since", "engravings", "design_code"]

    def get_used_ever(self, obj):
        return obj.used_ever()

    def get_life_since(self, obj):
        return obj.life_since()

    def get_engravings(self, obj):
        # On the record only: a list of tools does not need each one's history.
        if self.parent is not None:
            return None
        return obj.engravings()

    def get_used(self, obj):
        return obj.used()

    def get_remaining(self, obj):
        return obj.remaining()

    def get_used_percent(self, obj):
        return obj.used_percent()

    def get_is_worn(self, obj):
        return obj.is_worn()


class ToolRenewalSerializer(ModelSerializer):
    tool_code = serializers.CharField(source="tool.code", read_only=True)
    status_before_label = serializers.CharField(source="get_status_before_display", read_only=True)

    class Meta:
        model = ToolRenewal
        fields = ["id", "tool", "renewed_on", "reference", "notes", "status_before", "voided_at",
                  "voided_reason", "tool_code", "status_before_label"]


class ToolUsageSerializer(ModelSerializer):
    class Meta:
        model = ToolUsage
        fields = ["id", "tool", "entry", "quantity"]


class FabricRollSerializer(ModelSerializer):
    implied_gsm = serializers.SerializerMethodField()
    metres_per_kg = serializers.SerializerMethodField()
    gsm_deviation_percent = serializers.SerializerMethodField()
    within_tolerance = serializers.SerializerMethodField()

    class Meta:
        model = FabricRoll
        fields = ["id", "lot", "specification", "entry", "machine", "width_mm",
                  "length_m", "net_weight_kg", "core_weight_kg", "is_tubular",
                  "notes", "implied_gsm", "metres_per_kg",
                  "gsm_deviation_percent", "within_tolerance", "lot_code", "machine_code",
                  "specification_name"]

    lot_code = serializers.CharField(source="lot.code", read_only=True)
    machine_code = serializers.CharField(source="machine.code", read_only=True, default="")
    specification_name = serializers.SerializerMethodField(
        help_text="The fabric specification it was woven to, by its name, else its code (a name is optional); "
                  "empty for a roll with none.")

    def get_specification_name(self, obj):
        # The Rolls screen's Fabric column read the name alone, and every roll of a specification given only a code
        # (the demo's F-50) showed no fabric at all (O605).
        spec = obj.specification
        return (spec.name or spec.code) if spec is not None else ""

    def get_implied_gsm(self, obj):
        return str(obj.implied_gsm())

    def get_metres_per_kg(self, obj):
        return str(obj.metres_per_kg())

    def get_gsm_deviation_percent(self, obj):
        deviation = obj.gsm_deviation_percent()
        return None if deviation is None else str(round(deviation, 3))

    def get_within_tolerance(self, obj):
        return obj.is_within_tolerance()


class RoutingOperationSerializer(ModelSerializer):
    work_centre_name = serializers.CharField(source="work_centre.name", read_only=True, default="")

    class Meta:
        model = RoutingOperation
        fields = ["id", "routing", "sequence", "name", "work_centre",
                  "is_outside", "outside_lead_days", "outside_cost_per_unit",
                  "setup_minutes", "units_per_hour", "rate_uom", "notes", "instructions", "photo_checks",
                  "work_centre_name"]


class CrewAssignmentSerializer(ModelSerializer):
    employee_name = serializers.CharField(source="employee.party.name", read_only=True)
    work_centre_name = serializers.CharField(source="work_centre.name", read_only=True)
    shift_name = serializers.CharField(source="shift.name", read_only=True)

    class Meta:
        model = CrewAssignment
        fields = ["id", "employee", "work_centre", "shift", "valid_from", "valid_to",
                  "employee_name", "work_centre_name", "shift_name"]


class AlternateRoutingSerializer(ModelSerializer):
    routing_name = serializers.CharField(source="routing.name", read_only=True)

    class Meta:
        model = AlternateRouting
        fields = ["id", "bom", "routing", "priority", "notes", "routing_name"]


class RoutingSerializer(ModelSerializer):
    operations = RoutingOperationSerializer(many=True, read_only=True)

    class Meta:
        model = Routing
        fields = ["id", "code", "name", "description", "is_active", "operations"]


class SetupFamilySerializer(ModelSerializer):
    item_label = serializers.SerializerMethodField()
    work_centre_name = serializers.CharField(source="work_centre.name", read_only=True)

    def get_item_label(self, row):
        return f"{row.item.sku} · {row.item.name}"

    class Meta:
        model = SetupFamily
        fields = ["id", "item", "work_centre", "family", "item_label", "work_centre_name"]


class ChangeoverRuleSerializer(ModelSerializer):
    work_centre_name = serializers.CharField(source="work_centre.name", read_only=True)

    class Meta:
        model = ChangeoverRule
        fields = ["id", "work_centre", "from_family", "to_family", "minutes",
                  "purge_kg", "notes", "work_centre_name"]


class MachineSerializer(ExtensibleSerializerMixin, ModelSerializer):
    work_centre_name = serializers.CharField(source="work_centre.name", read_only=True)

    class Meta:
        model = Machine
        fields = ["id", "work_centre", "work_centre_name", "code", "name", "capacity_per_hour",
                  "capacity_uom", "available_hours_per_day", "working_days",
                  "hours_per_day", "days_pattern", "is_active", "notes",
                  "min_width_cm", "max_width_cm", "min_length_cm", "max_length_cm",
                  "max_colours", "inserts_liner",
            "contractor", "extra",
        ]

    hours_per_day = serializers.SerializerMethodField()
    days_pattern = serializers.SerializerMethodField()

    def get_hours_per_day(self, obj):
        """What it falls back to, shown beside what it states."""
        return obj.hours_per_day()

    def get_days_pattern(self, obj):
        return obj.days_pattern()


class WorkCentreSerializer(ModelSerializer):
    class Meta:
        model = WorkCentre
        fields = ["id", "code", "name", "description", "stage", "capacity_per_hour",
                  "capacity_uom", "available_hours_per_day", "working_days",
                  "holiday_region",
                  "machine_rate_per_hour", "labour_rate_per_hour",
                  "overhead_rate_per_hour", "conversion_rate_per_hour",
                  "standard_kwh_per_hour", "is_active", "efficiency_percent",
                  "operators_per_machine", "speed_basis", "tape_ends", "line_speed_m_per_min", "loom_rpm",
                  "shuttles"]

    conversion_rate_per_hour = serializers.SerializerMethodField()

    def get_conversion_rate_per_hour(self, obj):
        return obj.conversion_rate_per_hour()


class OperationChoiceSerializer(ModelSerializer):
    """A run's step, named the way a person picks it: which run, which step, making what."""

    label = serializers.SerializerMethodField()

    class Meta:
        model = WorkOrderOperation
        fields = ["id", "work_order", "sequence", "name", "label"]
        read_only_fields = fields

    def get_label(self, row):
        return f"{row.work_order.number} · {row.sequence} {row.name} · {row.work_order.item.sku}"


# What a run says about money (O348): what it was planned to cost, what it has cost and what is left in it. A
# Quality Inspector reads the run for its quantities and steps, and sees none of these.
WORK_ORDER_MONEY = ("planned_unit_cost", "planned_material_cost", "planned_conversion_cost", "conversion_cost",
                    "conversion_variance", "wip_balance", "unaccounted")
OPERATION_MONEY = ("planned_outside_cost",)


class WorkOrderOperationSerializer(HidesStockMoney, ModelSerializer):
    stock_money = OPERATION_MONEY
    planned_hours = serializers.SerializerMethodField()

    minutes_booked = serializers.SerializerMethodField()
    quantity_completed = serializers.SerializerMethodField()

    class Meta:
        model = WorkOrderOperation
        fields = ["id", "work_order", "sequence", "name", "work_centre",
                  "is_outside", "outside_lead_days", "planned_outside_cost",
                  "machine", "setup_minutes", "units_per_hour", "planned_minutes",
                  "planned_hours", "minutes_booked", "quantity_completed", "instructions", "photo_checks"]
        read_only_fields = ["instructions", "photo_checks"]

    def get_planned_hours(self, obj):
        return round(obj.planned_minutes / 60, 2)

    def get_minutes_booked(self, obj):
        return obj.minutes_booked()

    def get_quantity_completed(self, obj):
        return obj.quantity_completed()


class WorkOrderComponentSerializer(ModelSerializer):
    quantity_issued = serializers.SerializerMethodField()
    item_sku = serializers.CharField(source="item.sku", read_only=True)
    item_name = serializers.CharField(source="item.name", read_only=True)

    class Meta:
        model = WorkOrderComponent
        fields = ["id", "work_order", "item", "item_sku", "item_name", "quantity_required", "uom",
                  "waste_percent", "line_number", "quantity_issued"]

    def get_quantity_issued(self, obj):
        return round(obj.quantity_issued(), 4)


class WorkOrderListSerializer(ModelSerializer):
    """
    A run as a list shows it: what, how many, where, when, and its state.
    What it booked and cost is for the run's own page; working that out
    for fifty rows was fifty runs' worth of time bookings and ledger.
    """

    item_sku = serializers.CharField(source="item.sku", read_only=True)
    item_name = serializers.CharField(source="item.name", read_only=True)
    work_centre_code = serializers.CharField(source="work_centre.code", read_only=True, default="")

    class Meta:
        model = WorkOrder
        fields = ["id", "number", "item", "item_sku", "item_name", "quantity_ordered", "uom",
                  "warehouse", "work_centre", "work_centre_code", "scheduled_start", "scheduled_end",
                  "status", "released_at", "closed_at", "sales_order_line"]
        read_only_fields = fields


class WorkOrderSerializer(HidesStockMoney, ModelSerializer):
    stock_money = WORK_ORDER_MONEY
    item_sku = serializers.CharField(source="item.sku", read_only=True)
    item_name = serializers.CharField(source="item.name", read_only=True)
    work_centre_code = serializers.CharField(source="work_centre.code", read_only=True, default="")
    components = WorkOrderComponentSerializer(many=True, read_only=True)
    operations = WorkOrderOperationSerializer(many=True, read_only=True)
    planned_minutes = serializers.SerializerMethodField()
    minutes_booked = serializers.SerializerMethodField()
    conversion_cost = serializers.SerializerMethodField()
    conversion_variance = serializers.SerializerMethodField()
    quantity_produced = serializers.SerializerMethodField()
    wip_balance = serializers.SerializerMethodField()
    unaccounted = serializers.SerializerMethodField()

    class Meta:
        model = WorkOrder
        fields = ["id", "number", "item", "item_sku", "item_name", "work_centre_code", "bom", "quantity_ordered",
                  "quantity_to_start", "uom",
                  "warehouse", "work_centre", "scheduled_start", "scheduled_end",
                  "status", "over_production_percent", "planned_unit_cost",
                  "planned_material_cost", "released_at", "closed_at",
                  "close_entry", "reopened_entry", "routing", "sales_order_line",
                  "notes",
                  "time_allowance_percent", "planned_conversion_cost",
                  "backflush", "rework_of",
                  "components", "operations", "planned_minutes",
                  "minutes_booked", "conversion_cost", "conversion_variance",
                  "quantity_produced", "wip_balance", "unaccounted"]
        read_only_fields = ["number", "status", "planned_unit_cost",
                            "planned_material_cost", "released_at", "closed_at",
                            "close_entry", "reopened_entry", "routing",
                            "backflush", "planned_conversion_cost"]

    def get_planned_minutes(self, obj):
        return round(obj.planned_minutes(), 2)

    def get_minutes_booked(self, obj):
        return obj.minutes_booked()

    def get_conversion_cost(self, obj):
        return round(obj.conversion_cost(), 2)

    def get_conversion_variance(self, obj):
        return round(obj.conversion_variance(), 2)

    def get_quantity_produced(self, obj):
        return round(obj.quantity_produced(), 4)

    def get_wip_balance(self, obj):
        return round(obj.wip_balance(), 2)

    def get_unaccounted(self, obj):
        return round(obj.unaccounted(), 2)


class MaterialIssueLineSerializer(ModelSerializer):
    item_label = serializers.SerializerMethodField()
    uom_code = serializers.CharField(source="uom.code", read_only=True)
    lot_code = serializers.CharField(source="lot.code", read_only=True, default="")

    def get_item_label(self, row):
        return f"{row.item.sku} · {row.item.name}"

    class Meta:
        model = MaterialIssueLine
        fields = ["id", "issue", "item", "quantity", "uom", "lot", "bin",
                  "returns_line", "unit_cost", "stock_movement", "line_number",
                  "item_label", "uom_code", "lot_code"]
        read_only_fields = ["unit_cost", "stock_movement"]


class MaterialIssueSerializer(ModelSerializer):
    lines = MaterialIssueLineSerializer(many=True, read_only=True)
    work_order_number = serializers.CharField(source="work_order.number", read_only=True)
    makes = serializers.SerializerMethodField()
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)

    def get_makes(self, row):
        return f"{row.work_order.item.sku} · {row.work_order.item.name}"

    class Meta:
        model = MaterialIssue
        fields = ["id", "number", "work_order", "direction", "issue_date",
                  "warehouse", "memo", "posted", "posted_at", "posted_value",
                  "journal_entry", "voided_entry", "voided_at", "lines",
            "contractor", "work_order_number", "makes", "warehouse_name",
        ]
        read_only_fields = ["number", "posted", "posted_at", "posted_value",
                            "journal_entry", "voided_entry", "voided_at"]


class ProductionByproductSerializer(ModelSerializer):
    item_label = serializers.SerializerMethodField()
    uom_code = serializers.CharField(source="uom.code", read_only=True)
    lot_code = serializers.CharField(source="lot.code", read_only=True, default="")

    def get_item_label(self, row):
        return f"{row.item.sku} · {row.item.name}"

    class Meta:
        model = ProductionByproduct
        fields = ["id", "entry", "item", "quantity", "uom", "lot", "bin",
                  "unit_value", "stock_movement", "line_number", "item_label", "uom_code", "lot_code"]
        read_only_fields = ["unit_value", "stock_movement"]


class ProductionEntrySerializer(HidesStockMoney, ModelSerializer):
    # What the output was booked at is what the stock is worth: the floor (a Quality Inspector) reads the
    # quantities only (O331, decided with the review).
    stock_money = ("posted_value", "unit_cost")
    byproducts = ProductionByproductSerializer(many=True, read_only=True)
    work_order_number = serializers.CharField(source="work_order.number", read_only=True)
    makes = serializers.SerializerMethodField()
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)
    uom_code = serializers.CharField(source="uom.code", read_only=True)
    lot_code = serializers.CharField(source="lot.code", read_only=True, default="")
    machine_code = serializers.CharField(source="machine.code", read_only=True, default="")
    shift_code = serializers.CharField(source="shift.code", read_only=True, default="")
    operator_name = serializers.CharField(source="operator.party.name", read_only=True, default="")

    def get_makes(self, row):
        return f"{row.work_order.item.sku} · {row.work_order.item.name}"

    class Meta:
        model = ProductionEntry
        fields = ["id", "number", "work_order", "entry_date", "warehouse",
                  "quantity_produced", "quantity_scrapped", "uom", "lot", "bin",
                  "work_centre", "machine", "shift", "operator", "memo", "posted", "posted_at", "posted_value",
                  "unit_cost", "stock_movement", "journal_entry", "voided_entry",
                  "voided_at", "byproducts", "work_order_number", "makes", "warehouse_name",
                  "uom_code", "lot_code", "machine_code", "shift_code", "operator_name"]
        read_only_fields = ["number", "posted", "posted_at", "posted_value",
                            "unit_cost", "stock_movement", "journal_entry",
                            "voided_entry", "voided_at"]


class TimeBookingSerializer(ModelSerializer):
    hours = serializers.SerializerMethodField()
    work_order_number = serializers.CharField(source="work_order.number", read_only=True)
    operation_name = serializers.SerializerMethodField()
    shift_name = serializers.CharField(source="shift.name", read_only=True, default="")
    machine_code = serializers.CharField(source="machine.code", read_only=True, default="")

    def get_operation_name(self, row):
        return f"{row.operation.sequence} {row.operation.name}"

    def validate(self, attrs):
        # The step already says which run it is a step of: a booking may
        # name the step alone. One naming both, and not agreeing, is
        # refused when it posts.
        if "work_order" not in attrs and attrs.get("operation") is not None and self.instance is None:
            attrs["work_order"] = attrs["operation"].work_order
        return attrs

    class Meta:
        model = TimeBooking
        fields = ["id", "number", "work_order", "operation", "booking_date",
                  "started_at", "shift", "machine", "operators", "minutes", "hours",
                  "quantity_completed", "memo", "hourly_rate", "posted",
                  "posted_at", "posted_value", "journal_entry", "voided_entry",
                  "voided_at", "work_order_number", "operation_name", "shift_name", "machine_code"]
        extra_kwargs = {"work_order": {"required": False}}
        read_only_fields = ["number", "hourly_rate", "posted", "posted_at",
                            "posted_value", "journal_entry", "voided_entry",
                            "voided_at"]

    def get_hours(self, obj):
        return round(obj.hours(), 3)


class ShiftSerializer(ModelSerializer):
    ends_at = serializers.SerializerMethodField()
    crosses_midnight = serializers.SerializerMethodField()

    class Meta:
        model = Shift
        fields = ["id", "code", "name", "starts_at", "hours", "ends_at",
                  "crosses_midnight", "is_active"]

    def get_ends_at(self, obj):
        return obj.ends_at()

    def get_crosses_midnight(self, obj):
        return obj.crosses_midnight()


class DowntimeReasonSerializer(ModelSerializer):
    class Meta:
        model = DowntimeReason
        fields = ["id", "code", "name", "is_planned", "is_active"]


class DowntimeSerializer(ModelSerializer):
    hours = serializers.SerializerMethodField()
    serves = serializers.SerializerMethodField()
    reason_name = serializers.CharField(source="reason.name", read_only=True, default="")
    is_planned = serializers.BooleanField(source="reason.is_planned", read_only=True, default=False)
    shift_name = serializers.CharField(source="shift.name", read_only=True, default="")
    work_order_number = serializers.CharField(source="work_order.number", read_only=True, default="")

    class Meta:
        model = Downtime
        fields = ["id", "number", "work_centre", "machine", "serves", "shift_date",
                  "shift", "shift_name", "reason", "reason_name", "is_planned", "minutes", "hours",
                  "work_order", "work_order_number", "notes"]
        read_only_fields = ["number"]

    def get_serves(self, obj):
        return str(obj.machine or obj.work_centre)

    def get_hours(self, obj):
        return round(obj.hours(), 3)


class JobWorkLineSerializer(ModelSerializer):
    operation_label = serializers.SerializerMethodField()

    def get_operation_label(self, row):
        return f"{row.operation.work_order.number} · {row.operation.sequence} {row.operation.name}"

    class Meta:
        model = JobWorkLine
        fields = ["id", "challan", "operation", "description", "hsn_code", "quantity",
                  "value", "tax_rate", "is_capital_goods", "operation_label"]


class JobWorkChallanSerializer(ModelSerializer):
    lines = JobWorkLineSerializer(many=True, read_only=True)
    job_worker_name = serializers.CharField(source="job_worker.name", read_only=True)

    class Meta:
        model = JobWorkChallan
        fields = ["id", "number", "job_worker", "challan_date", "vehicle", "notes",
                  "job_worker_gstin", "job_worker_state", "posted", "posted_at",
                  "voided_at", "lines", "job_worker_name"]
        read_only_fields = ["number", "job_worker_gstin", "job_worker_state", "posted",
                            "posted_at", "voided_at"]


class JobWorkLossSerializer(ModelSerializer):
    line_description = serializers.CharField(source="line.description", read_only=True)

    class Meta:
        model = JobWorkLoss
        fields = ["id", "line", "loss_date", "quantity", "note", "voided_at", "line_description"]


class ScrapReasonSerializer(ModelSerializer):
    class Meta:
        model = ScrapReason
        fields = ["id", "code", "name", "is_active"]


class ProductionScrapSerializer(ModelSerializer):
    reason_name = serializers.CharField(source="reason.name", read_only=True)

    class Meta:
        model = ProductionScrap
        fields = ["id", "entry", "reason", "operation", "quantity", "reason_name"]


class OperationReportSerializer(ModelSerializer):
    step = serializers.SerializerMethodField()

    def get_step(self, row):
        return f"{row.operation.work_order.number} · {row.operation.sequence} {row.operation.name}"

    class Meta:
        model = OperationReport
        fields = ["id", "operation", "reported_on", "quantity_good", "machine", "memo",
                  "voided_at", "voided_reason", "step"]
        read_only_fields = fields


class RebatchLineSerializer(ModelSerializer):
    lot_code = serializers.CharField(source="lot.code", read_only=True)

    class Meta:
        model = RebatchLine
        fields = ["id", "side", "lot", "lot_code", "quantity"]


class RebatchSerializer(ModelSerializer):
    lines = RebatchLineSerializer(many=True, read_only=True)
    item_label = serializers.SerializerMethodField()
    warehouse_name = serializers.CharField(source="warehouse.name", read_only=True)

    def get_item_label(self, row):
        return f"{row.item.sku} · {row.item.name}"

    class Meta:
        model = Rebatch
        fields = ["id", "number", "item", "warehouse", "rebatched_on", "reason", "posted",
                  "posted_at", "voided_at", "voided_reason", "lines", "item_label", "warehouse_name"]
        read_only_fields = fields
