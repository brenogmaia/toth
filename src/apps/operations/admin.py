from django.contrib import admin

from .models import (
    ChecklistItem,
    ChecklistTemplate,
    RecurrencePlan,
    WorkOrder,
    WorkOrderItem,
    WorkOrderPhoto,
)


class ChecklistItemInline(admin.TabularInline):
    model = ChecklistItem
    extra = 0
    fields = ("order", "label", "item_type", "is_required", "requires_photo")


@admin.register(ChecklistTemplate)
class ChecklistTemplateAdmin(admin.ModelAdmin):
    list_display = ("name", "organization", "is_active", "updated_at")
    list_filter = ("is_active", "organization")
    search_fields = ("name", "description")
    inlines = [ChecklistItemInline]


@admin.register(RecurrencePlan)
class RecurrencePlanAdmin(admin.ModelAdmin):
    list_display = (
        "name",
        "asset",
        "organization",
        "interval_days",
        "lead_time_days",
        "next_due_date",
        "is_active",
    )
    list_filter = ("is_active", "organization")
    search_fields = ("name", "asset__name", "asset__code")


class WorkOrderItemInline(admin.TabularInline):
    model = WorkOrderItem
    extra = 0
    readonly_fields = (
        "order",
        "label",
        "item_type",
        "is_required",
        "requires_photo",
        "status_value",
        "boolean_value",
        "number_value",
        "text_value",
        "answered_at",
    )


class WorkOrderPhotoInline(admin.TabularInline):
    model = WorkOrderPhoto
    extra = 0
    readonly_fields = ("image", "caption", "width", "height", "file_size_bytes", "uploaded_by")


@admin.register(WorkOrder)
class WorkOrderAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "asset",
        "organization",
        "status",
        "origin",
        "scheduled_for",
        "completed_at",
    )
    list_filter = ("status", "origin", "organization")
    search_fields = ("title", "asset__name", "asset__code", "signer_name")
    inlines = [WorkOrderItemInline, WorkOrderPhotoInline]
