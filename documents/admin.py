from django.contrib import admin
from django.utils.html import format_html
from .models import InvoiceDocument
from .tasks import process_invoice_task


@admin.register(InvoiceDocument)
class InvoiceDocumentAdmin(admin.ModelAdmin):
    list_display = (
        "file_name",
        "status_badge",
        "processing_attempts",
        "invoice_link",
        "uploaded_by",
        "uploaded_at",
        "processing_started_at",
        "processed_at",
        "error_summary",
    )
    list_filter = ("status", "document_type", "file_type", "uploaded_at")
    search_fields = ("file_name", "description", "invoice__invoice_number", "last_processing_error")
    readonly_fields = (
        "uploaded_at",
        "processed_at",
        "processing_started_at",
        "last_processed_at",
        "processing_attempts",
        "last_processing_error",
        "ocr_extracted_text",
        "ai_raw_data",
    )
    actions = ["retry_processing_action", "mark_failed_action"]

    @admin.display(description="Status")
    def status_badge(self, obj):
        colors = {
            InvoiceDocument.ProcessingStatus.COMPLETED: "#10b981",
            InvoiceDocument.ProcessingStatus.PROCESSING: "#3b82f6",
            InvoiceDocument.ProcessingStatus.FAILED: "#ef4444",
            InvoiceDocument.ProcessingStatus.UPLOADED: "#6b7280",
        }
        color = colors.get(obj.status, "#6b7280")
        return format_html(
            '<span style="font-weight:600; color:{};">● {}</span>',
            color,
            obj.get_status_display(),
        )

    @admin.display(description="Invoice")
    def invoice_link(self, obj):
        if obj.invoice:
            return format_html(
                '<a href="/admin/invoices/invoice/{}/change/">#{}</a>',
                obj.invoice.id,
                obj.invoice.invoice_number,
            )
        return "—"

    @admin.display(description="Last Error")
    def error_summary(self, obj):
        if obj.last_processing_error:
            err = obj.last_processing_error[:60] + "..." if len(obj.last_processing_error) > 60 else obj.last_processing_error
            return format_html('<span style="color:#dc2626;" title="{}">{}</span>', obj.last_processing_error, err)
        return "—"

    @admin.action(description="Retry background processing for selected documents")
    def retry_processing_action(self, request, queryset):
        queued = 0
        skipped = 0
        for doc in queryset:
            if doc.status == InvoiceDocument.ProcessingStatus.COMPLETED and doc.invoice_id:
                skipped += 1
                continue

            doc.status = InvoiceDocument.ProcessingStatus.PROCESSING
            doc.last_processing_error = ""
            doc.save(update_fields=["status", "last_processing_error"])

            company_id = getattr(doc.uploaded_by, "company_id", None) if doc.uploaded_by else None
            user_id = getattr(doc.uploaded_by, "id", None) if doc.uploaded_by else None

            process_invoice_task.delay(
                document_id=doc.id,
                company_id=company_id,
                user_id=user_id,
                force_retry=True,
            )
            queued += 1

        msg = f"Queued processing retry for {queued} document(s)."
        if skipped:
            msg += f" Skipped {skipped} already COMPLETED document(s)."
        self.message_user(request, msg)

    @admin.action(description="Mark selected stuck documents as FAILED")
    def mark_failed_action(self, request, queryset):
        count = queryset.filter(status=InvoiceDocument.ProcessingStatus.PROCESSING).update(
            status=InvoiceDocument.ProcessingStatus.FAILED,
            last_processing_error="Manually marked as FAILED by administrator.",
        )
        self.message_user(request, f"Marked {count} stuck document(s) as FAILED.")
