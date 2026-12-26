from django.contrib import admin

from apps.core.audit import AuditableAdminMixin

from .models import AssetCategory, DepreciationEntry, FixedAsset
from .schedule_ii import CategoryLife, ShiftWorking, UsefulLife, UsefulLifeClass


@admin.register(AssetCategory)
class AssetCategoryAdmin(AuditableAdminMixin, admin.ModelAdmin):
    list_display = (
        "code", "name", "asset_account", "accumulated_account", "expense_account",
        "default_life_months", "method", "is_active",
    )
    list_filter = ("is_active", "method")


class DepreciationEntryInline(admin.TabularInline):
    model = DepreciationEntry
    extra = 0
    readonly_fields = ("period_end", "amount", "kind", "journal_entry")

    def has_add_permission(self, request, obj=None):
        # Charges are posted by depreciate(), which also writes the ledger.
        return False


@admin.register(FixedAsset)
class FixedAssetAdmin(AuditableAdminMixin, admin.ModelAdmin):
    list_display = (
        "number", "name", "category", "acquisition_date", "in_service_date",
        "cost", "accumulated", "net_book_value", "status",
    )
    list_filter = ("status", "category")
    # Its status is what has happened to it, changed by the method that did it (O14).
    readonly_fields = ("number", "status", "disposed_on", "disposal_entry")
    inlines = [DepreciationEntryInline]


@admin.register(UsefulLifeClass)
class UsefulLifeClassAdmin(AuditableAdminMixin, admin.ModelAdmin):
    list_display = ("code", "part_c", "name", "extra_shift")


@admin.register(UsefulLife)
class UsefulLifeAdmin(AuditableAdminMixin, admin.ModelAdmin):
    list_display = ("life_class", "applies_from", "life_years", "authority")


@admin.register(CategoryLife)
class CategoryLifeAdmin(AuditableAdminMixin, admin.ModelAdmin):
    list_display = ("category", "applies_from", "life_months")


@admin.register(ShiftWorking)
class ShiftWorkingAdmin(AuditableAdminMixin, admin.ModelAdmin):
    list_display = ("asset", "from_date", "to_date", "shifts")
