from django.contrib import admin
# pyrefly: ignore [missing-import]
from .models import (
    Invoice,
    InvoiceItem,
    InvoiceReviewHistory,
    InvoiceComment,
    InvoiceCommentHistory,
    InvoiceNotification,
    UserNotificationPreference,
)


@admin.register(UserNotificationPreference)
class UserNotificationPreferenceAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "user",
        "email_enabled",
        "in_app_enabled",
        "review_requests",
        "approval_rejection",
        "payment_notifications",
        "comment_notifications",
        "correction_notifications",
        "updated_at",
    )
    list_filter = ("email_enabled", "in_app_enabled")
    search_fields = ("user__username", "user__email")
    raw_id_fields = ("user",)


class InvoiceItemInline(admin.TabularInline):
    model = InvoiceItem
    extra = 1


class InvoiceReviewHistoryInline(admin.TabularInline):
    model = InvoiceReviewHistory
    extra = 0
    readonly_fields = ("reviewed_by", "action", "previous_status", "new_status", "notes", "rejection_reason", "changes_made", "reviewed_at")
    can_delete = False


class InvoiceCommentHistoryInline(admin.TabularInline):
    model = InvoiceCommentHistory
    extra = 0
    readonly_fields = ("user", "action", "note", "created_at")
    can_delete = False


@admin.register(Invoice)
class InvoiceAdmin(admin.ModelAdmin):
    list_display = (
        "invoice_number",
        "vendor",
        "company",
        "invoice_date",
        "due_date",
        "status",
        "currency",
        "total_amount",
        "ai_confidence_score",
        "ai_anomaly_detected",
    )
    list_filter = ("status", "currency", "ai_anomaly_detected", "company", "vendor")
    search_fields = ("invoice_number", "vendor__name", "company__name")
    inlines = [InvoiceItemInline, InvoiceReviewHistoryInline]


@admin.register(InvoiceItem)
class InvoiceItemAdmin(admin.ModelAdmin):
    list_display = ("invoice", "description", "item_code", "quantity", "unit_price", "tax_rate", "total_price")
    search_fields = ("description", "item_code", "invoice__invoice_number")


@admin.register(InvoiceReviewHistory)
class InvoiceReviewHistoryAdmin(admin.ModelAdmin):
    list_display = ("invoice", "action", "previous_status", "new_status", "reviewed_by", "reviewed_at")
    list_filter = ("action", "previous_status", "new_status", "reviewed_at")
    search_fields = ("invoice__invoice_number", "notes", "rejection_reason")
    readonly_fields = (
        "invoice",
        "reviewed_by",
        "action",
        "previous_status",
        "new_status",
        "notes",
        "rejection_reason",
        "requested_changes",
        "changes",
        "changes_made",
        "reviewed_at",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(InvoiceComment)
class InvoiceCommentAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "invoice",
        "user",
        "parent",
        "resolved",
        "resolved_by",
        "resolved_at",
        "created_at",
    )
    list_filter = ("resolved", "created_at", "invoice__company")
    search_fields = ("message", "user__username", "invoice__invoice_number")
    raw_id_fields = ("invoice", "user", "parent", "resolved_by")
    filter_horizontal = ("mentioned_users",)
    inlines = [InvoiceCommentHistoryInline]


@admin.register(InvoiceCommentHistory)
class InvoiceCommentHistoryAdmin(admin.ModelAdmin):
    list_display = ("comment", "user", "action", "created_at")
    list_filter = ("action", "created_at")
    search_fields = ("comment__message", "user__username", "note")
    readonly_fields = ("comment", "user", "action", "note", "created_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(InvoiceNotification)
class InvoiceNotificationAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "user",
        "invoice",
        "event",
        "title",
        "actor",
        "read",
        "read_at",
        "created_at",
    )
    list_filter = ("event", "read", "created_at", "invoice__company")
    search_fields = ("title", "message", "user__username", "actor__username", "invoice__invoice_number")
    raw_id_fields = ("user", "invoice", "actor", "comment")
    readonly_fields = ("created_at", "read_at")


class PurchaseOrderItemInline(admin.TabularInline):
    from .models import PurchaseOrderItem
    model = PurchaseOrderItem
    extra = 1


class InvoicePOMatchInline(admin.StackedInline):
    from .models import InvoicePOMatch
    model = InvoicePOMatch
    extra = 0
    readonly_fields = ("matched_at", "created_at")


from .models import PurchaseOrder, PurchaseOrderItem, InvoicePOMatch


@admin.register(PurchaseOrder)
class PurchaseOrderAdmin(admin.ModelAdmin):
    list_display = (
        "po_number",
        "company",
        "vendor",
        "po_date",
        "currency",
        "total_amount",
        "status",
        "created_at",
    )
    list_filter = ("status", "company", "currency", "po_date")
    search_fields = ("po_number", "vendor__name", "company__name")
    raw_id_fields = ("company", "vendor", "document", "created_by")
    inlines = [PurchaseOrderItemInline]


@admin.register(InvoicePOMatch)
class InvoicePOMatchAdmin(admin.ModelAdmin):
    list_display = (
        "invoice",
        "purchase_order",
        "match_status",
        "is_overridden",
        "overridden_by",
        "matched_at",
    )
    list_filter = ("match_status", "is_overridden", "matched_at")
    search_fields = ("invoice__invoice_number", "purchase_order__po_number", "override_reason")
    raw_id_fields = ("invoice", "purchase_order", "overridden_by")
    readonly_fields = ("matched_at", "created_at")



