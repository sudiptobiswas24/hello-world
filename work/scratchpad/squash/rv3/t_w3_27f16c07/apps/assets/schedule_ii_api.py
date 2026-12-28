"""Schedule II depreciation over the API (assets.schedule_ii): Part C's lives, a category's lives, the shift record."""

from rest_framework import serializers, viewsets

from apps.core.api import ModelSerializer
from apps.core.audit import AuditableViewSetMixin

from .schedule_ii import CategoryLife, ShiftWorking, UsefulLife, UsefulLifeClass


class UsefulLifeClassSerializer(ModelSerializer):
    life_years = serializers.SerializerMethodField()

    class Meta:
        model = UsefulLifeClass
        fields = ["id", "code", "name", "part_c", "extra_shift", "life_years"]

    def get_life_years(self, obj):
        """Part C's life for the class today: what a category of it is measured against now."""
        from django.utils import timezone

        return obj.life_on(timezone.localdate())


class UsefulLifeSerializer(ModelSerializer):
    life_class_code = serializers.CharField(source="life_class.code", read_only=True)

    class Meta:
        model = UsefulLife
        fields = ["id", "life_class", "life_class_code", "applies_from", "life_years", "authority"]


class CategoryLifeSerializer(ModelSerializer):
    category_code = serializers.CharField(source="category.code", read_only=True)
    statutory_months = serializers.SerializerMethodField()

    class Meta:
        model = CategoryLife
        fields = ["id", "category", "category_code", "applies_from", "life_months", "justification",
                  "statutory_months"]

    def get_statutory_months(self, obj):
        """Part C's life for the category's class on the day the row applies from, in months, or None."""
        return obj.statutory_months()


class ShiftWorkingSerializer(ModelSerializer):
    asset_number = serializers.CharField(source="asset.number", read_only=True)
    days = serializers.SerializerMethodField()

    class Meta:
        model = ShiftWorking
        fields = ["id", "asset", "asset_number", "from_date", "to_date", "shifts", "note", "days"]

    def get_days(self, obj):
        return obj.days()


class UsefulLifeClassViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """Schedule II Part C's entries: the class of asset, where Part C lists it, whether it earns extra shift."""

    queryset = UsefulLifeClass.objects.all()
    serializer_class = UsefulLifeClassSerializer
    search_fields = ["code", "name", "part_c"]
    filter_fields = ["extra_shift"]


class UsefulLifeViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """The life Part C gives a class, from the day the law sets it, with its source."""

    queryset = UsefulLife.objects.select_related("life_class")
    serializer_class = UsefulLifeSerializer
    filter_fields = ["life_class"]
    search_fields = ["life_class__code", "authority"]
    date_field = "applies_from"


class CategoryLifeViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """A category's useful life from the first of a month: a change applies to months not yet charged."""

    queryset = CategoryLife.objects.select_related("category__life_class")
    serializer_class = CategoryLifeSerializer
    filter_fields = ["category"]
    date_field = "applies_from"


class ShiftWorkingViewSet(AuditableViewSetMixin, viewsets.ModelViewSet):
    """Days a machine worked double or triple shift, from the shift record, before the month is charged."""

    queryset = ShiftWorking.objects.select_related("asset")
    serializer_class = ShiftWorkingSerializer
    filter_fields = ["asset", "shifts"]
    search_fields = ["asset__number", "asset__name", "note"]
    date_field = "from_date"
