from django.conf import settings
from django.db import models


class InvoiceDocument(models.Model):
    """
    Uploaded Invoice Document Model.
    Purpose: Uploaded PDF/Image file, OCR extraction raw results, and processing metadata.
    """

    class DocumentType(models.TextChoices):
        ORIGINAL_INVOICE = "ORIGINAL_INVOICE", "Original Invoice"
        PURCHASE_ORDER = "PURCHASE_ORDER", "Purchase Order"
        RECEIPT = "RECEIPT", "Receipt"
        DELIVERY_CHALLAN = "DELIVERY_CHALLAN", "Delivery Challan"
        SUPPORTING_DOCUMENT = "SUPPORTING_DOCUMENT", "Supporting Document"
        OTHER = "OTHER", "Other"

    class ProcessingStatus(models.TextChoices):
        UPLOADED = "UPLOADED", "Uploaded"
        PROCESSING = "PROCESSING", "Processing OCR & AI"
        COMPLETED = "COMPLETED", "Extraction Completed"
        FAILED = "FAILED", "Processing Failed"

    invoice = models.ForeignKey(
        "invoices.Invoice",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="documents",
        help_text="Linked invoice after parsing or manual linking.",
    )
    document_type = models.CharField(
        max_length=30,
        choices=DocumentType.choices,
        default=DocumentType.ORIGINAL_INVOICE,
        help_text="Type/category of document (Original Invoice, PO, Receipt, Challan, etc.).",
    )
    description = models.CharField(
        max_length=255,
        blank=True,
        help_text="Optional description or note for the document.",
    )
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_documents",
        help_text="User who uploaded this file.",
    )
    file = models.FileField(
        upload_to="invoice_documents/%Y/%m/",
        help_text="Uploaded invoice PDF, PNG, JPG, or TIFF file.",
    )
    file_name = models.CharField(max_length=255, help_text="Original uploaded filename.")
    file_type = models.CharField(
        max_length=20,
        default="PDF",
        help_text="File extension / format (PDF, PNG, JPEG, etc.).",
    )
    file_size = models.BigIntegerField(default=0, help_text="File size in bytes.")

    status = models.CharField(
        max_length=20,
        choices=ProcessingStatus.choices,
        default=ProcessingStatus.UPLOADED,
        help_text="Current OCR / AI ingestion lifecycle stage.",
    )

    ocr_extracted_text = models.TextField(
        blank=True,
        help_text="Full raw text extracted via OCR scanning.",
    )
    ai_raw_data = models.JSONField(
        default=dict,
        blank=True,
        help_text="Raw structured key-value JSON extracted by LLM/Vision model.",
    )

    processing_attempts = models.PositiveIntegerField(
        default=0,
        help_text="Number of times processing has been attempted.",
    )
    last_processing_error = models.TextField(
        blank=True,
        default="",
        help_text="Last error encountered during processing.",
    )
    processing_started_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Timestamp when the current processing attempt began.",
    )
    last_processed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Timestamp when processing last completed or attempted.",
    )

    uploaded_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Invoice Document"
        verbose_name_plural = "Invoice Documents"
        ordering = ["-uploaded_at"]

    def __str__(self):
        return f"{self.file_name} ({self.get_status_display()})"

    @property
    def file_url(self):
        """Safely returns the protected document file URL."""
        if bool(self.file):
            if self.pk:
                return f"/api/documents/{self.pk}/file/"
            try:
                return self.file.url
            except ValueError:
                return ""


class StoredFile(models.Model):
    """
    Database-backed file blob storage for stateless/serverless environments (e.g. Vercel)
    where local MEDIA_ROOT is ephemeral across serverless function invocations.
    """
    name = models.CharField(max_length=500, unique=True)
    content = models.BinaryField()
    size = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Stored File"
        verbose_name_plural = "Stored Files"

    def __str__(self):
        return f"{self.name} ({self.size} bytes)"
