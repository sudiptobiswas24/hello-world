from django.contrib import admin

from apps.core.audit import AuditableAdminMixin

from .leave_year import LeaveYearClose
from .models import Department, Employee, LeaveEntitlement, LeavePolicy, LeavePolicyYear, LeaveRequest


@admin.register(Department)
class DepartmentAdmin(AuditableAdminMixin, admin.ModelAdmin):
    list_display = ("code", "name", "manager")


@admin.register(Employee)
class EmployeeAdmin(AuditableAdminMixin, admin.ModelAdmin):
    list_display = (
        "employee_number",
        "party",
        "department",
        "manager",
        "job_title",
        "employment_status",
    )
    list_filter = ("employment_status", "department")
    search_fields = ("employee_number", "party__name", "job_title")


@admin.register(LeaveRequest)
class LeaveRequestAdmin(AuditableAdminMixin, admin.ModelAdmin):
    list_display = ("employee", "leave_type", "start_date", "end_date", "status", "decided_by")
    list_filter = ("status", "leave_type")
    readonly_fields = ("status", "decided_by", "decided_at")


class LeavePolicyYearInline(admin.TabularInline):
    """The days each past year granted, kept when the policy's figure changed: read, never typed (O307)."""

    model = LeavePolicyYear
    fields = readonly_fields = ("year", "annual_days")
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(LeavePolicy)
class LeavePolicyAdmin(AuditableAdminMixin, admin.ModelAdmin):
    """Made and changed here and on the Leave policies screen (O719)."""

    list_display = ("code", "name", "leave_type", "annual_days", "carry_over_limit", "is_paid", "is_active")
    list_filter = ("leave_type", "is_active")
    search_fields = ("code", "name")
    inlines = [LeavePolicyYearInline]


@admin.register(LeaveEntitlement)
class LeaveEntitlementAdmin(AuditableAdminMixin, admin.ModelAdmin):
    list_display = ("employee", "policy", "year", "days", "carried_over", "note")
    list_filter = ("policy", "year")
    search_fields = ("employee__party__name", "employee__employee_number")


@admin.register(LeaveYearClose)
class LeaveYearCloseAdmin(AuditableAdminMixin, admin.ModelAdmin):
    """Read here; a year is closed and reopened on the Leave year ends screen, where its refusals are asked."""

    list_display = ("policy", "year", "created_at", "reopened_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
