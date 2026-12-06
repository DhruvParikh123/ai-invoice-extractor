from decimal import Decimal
from django.conf import settings
from django.db import models


class Invoice(models.Model):
    """
    Invoice Master Model.
    Purpose: Main invoice information containing header totals, statuses, and AI audit metrics.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        PROCESSING = "PROCESSING", "AI Extracting"
        PENDING_APPROVAL = "PENDING_APPROVAL", "Pending Approval"
        APPROVED = "APPROVED", "Approved"
        PAID = "PAID", "Paid"
        REJECTED = "REJECTED", "Rejected"
        REQUEST_CHANGES = "REQUEST_CHANGES", "Request Changes"
        CHANGES_REQUESTED = "CHANGES_REQUESTED", "Changes Requested"

    company = models.ForeignKey(
        "companies.Company",
        on_delete=models.CASCADE,
        related_name="invoices",
        help_text="Receiving organization responsible for this invoice.",
    )
    vendor = models.ForeignKey(
        "vendors.Vendor",
        on_delete=models.CASCADE,
        related_name="invoices",
        help_text="Supplier issuing this invoice.",
    )
    invoice_number = models.CharField(max_length=100, help_text="Supplier invoice identification number.")
    invoice_date = models.DateField(help_text="Date invoice was issued.")
    due_date = models.DateField(null=True, blank=True, help_text="Payment deadline.")

    status = models.CharField(
        max_length=25,
        choices=Status.choices,
        default=Status.DRAFT,
        help_text="Current processing or approval state.",
    )
    currency = models.CharField(max_length=3, default="USD")

    # Financial breakdown
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"), null=True, blank=True, help_text="Invoice-level discount amount applied to subtotal.")
    discount_rate = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True, help_text="Invoice-level discount percentage if stated (e.g. 10.00 for 10%).")
    discount_type = models.CharField(
        max_length=20,
        choices=[("FIXED", "Fixed Amount"), ("PERCENTAGE", "Percentage")],
        default="FIXED",
        help_text="Discount type: Fixed Amount or Percentage.",
    )
    taxable_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, help_text="Taxable base / net amount after discount on which tax is calculated.")
    tax_calculation_position = models.CharField(
        max_length=25,
        choices=[
            ("AFTER_DISCOUNT", "Tax on Subtotal after Discount"),
            ("BEFORE_DISCOUNT", "Tax on Subtotal before Discount"),
            ("LINE_LEVEL", "Line Item Level"),
            ("AMBIGUOUS", "Ambiguous / Needs Review"),
        ],
        default="AFTER_DISCOUNT",
        help_text="Indicates whether tax is applied before or after invoice-level discounts.",
    )
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    shipping_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"), help_text="Shipping, freight, or delivery charge.")
    additional_charges = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"), help_text="Additional charges, packaging, or fees.")
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    is_tax_inclusive = models.BooleanField(
        default=False,
        db_default=False,
        help_text="True if line items and subtotal are tax-inclusive.",
    )

    # AI Audit & Telemetry
    ai_confidence_score = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="AI extraction accuracy score percentage (0-100%).",
    )
    ai_anomaly_detected = models.BooleanField(
        default=False,
        help_text="Flagged if potential duplication, price discrepancy, or fraud risk was detected.",
    )
    notes = models.TextField(blank=True, help_text="Internal notes or AI audit summary.")

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_invoices",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Invoice"
        verbose_name_plural = "Invoices"
        ordering = ["-invoice_date", "-created_at"]
        unique_together = ("vendor", "invoice_number")

    def __str__(self):
        return f"{self.invoice_number} - {self.vendor.name} ({self.currency} {self.total_amount})"

    def save(self, *args, **kwargs):
        if self.is_tax_inclusive is None:
            self.is_tax_inclusive = False
        if self.discount_amount is None:
            self.discount_amount = Decimal("0.00")
        if self.shipping_amount is None:
            self.shipping_amount = Decimal("0.00")
        if self.additional_charges is None:
            self.additional_charges = Decimal("0.00")
        super().save(*args, **kwargs)

    def get_allowed_actions(self):
        return get_allowed_actions(self)


def get_allowed_actions(invoice, user=None) -> list:
    """
    Return the list of allowed review actions based on the invoice's current status and user role:
    1. DRAFT            -> ["APPROVE", "REJECT", "REQUEST_CHANGES"]
    2. PENDING_APPROVAL -> ["APPROVE", "REJECT", "REQUEST_CHANGES"]
    3. REQUEST_CHANGES  -> ["SUBMIT_FOR_REVIEW"]
    4. APPROVED         -> ["MARK_PAID"]
    5. PAID             -> []
    6. REJECTED         -> []
    If user is provided, filtered by user's role permissions.
    """
    status_val = invoice.status if hasattr(invoice, "status") else invoice

    WORKFLOW_ALLOWED_ACTIONS = {
        Invoice.Status.DRAFT: ["SUBMIT_FOR_REVIEW", "APPROVE", "REJECT", "REQUEST_CHANGES"],
        Invoice.Status.PENDING_APPROVAL: ["APPROVE", "REJECT", "REQUEST_CHANGES"],
        Invoice.Status.REQUEST_CHANGES: ["SUBMIT_FOR_REVIEW"],
        Invoice.Status.CHANGES_REQUESTED: ["SUBMIT_FOR_REVIEW"],
        Invoice.Status.APPROVED: ["MARK_PAID"],
        Invoice.Status.PAID: [],
        Invoice.Status.REJECTED: [],
    }
    actions = list(WORKFLOW_ALLOWED_ACTIONS.get(status_val, []))
    if user and getattr(user, "is_authenticated", False) and not getattr(user, "is_superuser", False):
        try:
            from .permissions import can_user_review_action
            actions = [a for a in actions if can_user_review_action(user, a)]
        except Exception:
            pass
    return actions


class InvoiceItem(models.Model):
    """
    Invoice Line Item Model.
    Purpose: Products/Services inside invoice with individual quantities, unit rates, and taxes.
    """

    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.CASCADE,
        related_name="items",
        help_text="Parent invoice this item belongs to.",
    )
    description = models.CharField(max_length=500, help_text="Item or service description.")
    item_code = models.CharField(max_length=100, blank=True, help_text="SKU or catalog part number.")
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("1.00"))
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    tax_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Applicable tax percentage (e.g., 18.00 for 18%).",
    )
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    discount_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        null=True,
        blank=True,
        help_text="Line-item discount amount.",
    )
    discount_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Line-item discount rate percentage if stated.",
    )
    total_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))

    class Meta:
        verbose_name = "Invoice Item"
        verbose_name_plural = "Invoice Items"
        ordering = ["id"]

    def __str__(self):
        return f"{self.description} ({self.quantity} @ {self.unit_price})"

    @property
    def subtotal(self):
        """Line item subtotal before line discount and tax (quantity * unit_price)."""
        qty = Decimal(str(self.quantity)) if self.quantity is not None else Decimal("0.00")
        price = Decimal(str(self.unit_price)) if self.unit_price is not None else Decimal("0.00")
        return (qty * price).quantize(Decimal("0.01"))

    @property
    def discounted_subtotal(self):
        """Line item base after line-level discount."""
        sub = self.subtotal
        disc = Decimal(str(self.discount_amount)) if self.discount_amount is not None else Decimal("0.00")
        return max(sub - disc, Decimal("0.00")).quantize(Decimal("0.01"))

    def save(self, *args, **kwargs):
        # Auto-compute line item total if not explicitly provided
        qty = Decimal(str(self.quantity)) if self.quantity is not None else Decimal("0.00")
        price = Decimal(str(self.unit_price)) if self.unit_price is not None else Decimal("0.00")
        base = qty * price
        if self.discount_amount is None:
            if self.discount_rate and self.discount_rate > Decimal("0.00"):
                self.discount_amount = (base * (self.discount_rate / Decimal("100.00"))).quantize(Decimal("0.01"))
            else:
                self.discount_amount = Decimal("0.00")
        elif self.discount_amount == Decimal("0.00") and self.discount_rate and self.discount_rate > Decimal("0.00"):
            self.discount_amount = (base * (self.discount_rate / Decimal("100.00"))).quantize(Decimal("0.01"))

        disc = self.discount_amount if self.discount_amount is not None else Decimal("0.00")
        taxable_base = max(base - disc, Decimal("0.00"))
        if self.tax_amount == Decimal("0.00") and self.tax_rate > Decimal("0.00"):
            self.tax_amount = (taxable_base * (self.tax_rate / Decimal("100.00"))).quantize(Decimal("0.01"))
        self.total_price = taxable_base + (self.tax_amount or Decimal("0.00"))
        super().save(*args, **kwargs)


class InvoiceTaxLine(models.Model):
    """
    Invoice Tax Line Component Model.
    Purpose: Normalized representation of individual tax components (CGST, SGST, IGST, VAT, SALES_TAX, etc.)
             at the invoice or item level. Stores printed amount, calculated amount, taxable base,
             rate, and extraction source.
    """

    class TaxType(models.TextChoices):
        CGST = "CGST", "Central GST"
        SGST = "SGST", "State GST"
        IGST = "IGST", "Integrated GST"
        GST = "GST", "Generic GST"
        VAT = "VAT", "Value Added Tax"
        SALES_TAX = "SALES_TAX", "Sales Tax"
        CESS = "CESS", "Cess"
        DUTY = "DUTY", "Customs / Excise Duty"
        OTHER = "OTHER", "Other Tax / Charge"

    class ExtractionSource(models.TextChoices):
        PRINTED = "PRINTED", "Printed on Invoice"
        CALCULATED = "CALCULATED", "Calculated by System"
        USER_CORRECTED = "USER_CORRECTED", "User Corrected"

    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.CASCADE,
        related_name="tax_lines",
        help_text="Parent invoice this tax line belongs to.",
    )
    line_item = models.ForeignKey(
        InvoiceItem,
        on_delete=models.CASCADE,
        related_name="tax_lines",
        null=True,
        blank=True,
        help_text="Optional line item this tax component specifically applies to.",
    )
    tax_type = models.CharField(
        max_length=20,
        choices=TaxType.choices,
        default=TaxType.OTHER,
        help_text="Standardized tax type (CGST, SGST, IGST, GST, VAT, CESS, DUTY, OTHER).",
    )
    name = models.CharField(
        max_length=100,
        help_text="Display name (e.g. 'CGST (9%)', 'SGST (9%)', 'VAT 20%').",
    )
    tax_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Applicable tax percentage/rate if known.",
    )
    taxable_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Tax base / taxable amount this tax was assessed on.",
    )
    tax_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        help_text="Actual tax amount (either extracted printed amount or applied amount).",
    )
    calculated_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Recalculated amount (taxable_amount * tax_rate / 100) for cross-checking.",
    )
    source = models.CharField(
        max_length=20,
        choices=ExtractionSource.choices,
        default=ExtractionSource.PRINTED,
        help_text="Extraction or calculation origin of this tax component.",
    )
    is_inclusive = models.BooleanField(
        default=False,
        help_text="Whether this tax was included in the base item/subtotal price.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Invoice Tax Line"
        verbose_name_plural = "Invoice Tax Lines"
        ordering = ["id"]

    def __str__(self):
        rate_str = f" ({self.tax_rate}%)" if self.tax_rate is not None else ""
        return f"{self.name or self.tax_type}{rate_str}: {self.tax_amount}"

    @property
    def is_invoice_level(self) -> bool:
        """True if this tax line represents an invoice-level component rather than an item-level component."""
        return self.line_item_id is None


class InvoiceReviewHistory(models.Model):
    """
    Invoice Review Audit & History Model.
    Purpose: Tracks every human review lifecycle event, status transition,
             reviewer comments, and manual data corrections applied.
    """

    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.CASCADE,
        related_name="review_history",
        help_text="Parent invoice being reviewed.",
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invoice_reviews",
        help_text="User who conducted this review action.",
    )
    action = models.CharField(
        max_length=50,
        help_text="Action performed (e.g., APPROVE, REJECT, REQUEST_CHANGES, MARK_PAID).",
    )
    previous_status = models.CharField(
        max_length=25,
        choices=Invoice.Status.choices,
        help_text="Invoice status prior to this review action.",
    )
    new_status = models.CharField(
        max_length=25,
        choices=Invoice.Status.choices,
        help_text="Invoice status resulting from this review action.",
    )
    notes = models.TextField(
        blank=True,
        help_text="Reviewer remarks or notes.",
    )
    rejection_reason = models.TextField(
        blank=True,
        help_text="Rejection justification if action was REJECT.",
    )
    requested_changes = models.TextField(
        blank=True,
        help_text="Specific change instructions if action was REQUEST_CHANGES.",
    )
    changes = models.JSONField(
        default=dict,
        blank=True,
        help_text="Detailed audit of field and item modifications applied.",
    )
    changes_made = models.JSONField(
        default=dict,
        blank=True,
        help_text="Record of field overrides and manual adjustments applied during review.",
    )
    reviewed_at = models.DateTimeField(
        auto_now_add=True,
        help_text="Timestamp when the review was submitted.",
    )

    class Meta:
        verbose_name = "Invoice Review History"
        verbose_name_plural = "Invoice Review Histories"
        ordering = ["-reviewed_at"]

    def __str__(self):
        return f"Invoice #{self.invoice.invoice_number}: {self.action} ({self.previous_status} -> {self.new_status})"


class InvoiceComment(models.Model):
    """
    Invoice Comment & Discussion Thread Model.
    Supports comments by users, threaded replies, user mentions (@username),
    and resolution status with audit attribution.
    """
    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.CASCADE,
        related_name="comments",
        help_text="Parent invoice this comment belongs to.",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="invoice_comments",
        help_text="User who authored the comment.",
    )
    message = models.TextField(
        help_text="Comment text content.",
    )
    parent = models.ForeignKey(
        "self",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="replies",
        help_text="Parent comment if this is a reply.",
    )
    resolved = models.BooleanField(
        default=False,
        help_text="Flag indicating whether this comment/question has been resolved.",
    )
    resolved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="resolved_invoice_comments",
        help_text="User who marked this comment resolved or reopened.",
    )
    resolved_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Timestamp when this comment was marked resolved.",
    )
    mentioned_users = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        blank=True,
        related_name="mentioned_in_comments",
        help_text="Users mentioned via @username in the comment.",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        help_text="Timestamp when comment was created.",
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        help_text="Timestamp when comment was last updated.",
    )

    class Meta:
        verbose_name = "Invoice Comment"
        verbose_name_plural = "Invoice Comments"
        ordering = ["created_at"]

    def __str__(self):
        user_name = self.user.username if self.user else "Anonymous"
        prefix = f"Reply to #{self.parent_id}: " if self.parent_id else ""
        return f"{prefix}Comment #{self.id} on Invoice #{self.invoice_id} by {user_name}"


class InvoiceCommentHistory(models.Model):
    """
    Comment History / Audit Trail Model.
    Records creation, replies, resolutions, unresolutions, and edits.
    """
    class Action(models.TextChoices):
        CREATED = "CREATED", "Comment Created"
        REPLIED = "REPLIED", "Reply Added"
        RESOLVED = "RESOLVED", "Comment Resolved"
        UNRESOLVED = "UNRESOLVED", "Comment Reopened"
        EDITED = "EDITED", "Comment Edited"

    comment = models.ForeignKey(
        InvoiceComment,
        on_delete=models.CASCADE,
        related_name="history",
        help_text="Comment being audited.",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="comment_history_actions",
        help_text="User who performed the action.",
    )
    action = models.CharField(
        max_length=20,
        choices=Action.choices,
        help_text="Action performed on the comment.",
    )
    note = models.TextField(
        blank=True,
        help_text="Remarks or snapshot description.",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        help_text="Timestamp when this history event occurred.",
    )

    class Meta:
        verbose_name = "Invoice Comment History"
        verbose_name_plural = "Invoice Comment Histories"
        ordering = ["-created_at"]

    def __str__(self):
        user_name = self.user.username if self.user else "System"
        return f"Comment #{self.comment_id}: {self.action} by {user_name} at {self.created_at}"


class InvoiceNotification(models.Model):
    """
    Invoice Notification Model.
    Notifies users of critical lifecycle and collaboration events:
    REQUEST_CHANGES, SUBMIT_FOR_REVIEW, APPROVED, REJECTED, MARK_PAID, CORRECTION, COMMENT, REPLY, MENTION.
    """
    class Event(models.TextChoices):
        REQUEST_CHANGES = "REQUEST_CHANGES", "Request Changes"
        SUBMIT_FOR_REVIEW = "SUBMIT_FOR_REVIEW", "Submit For Review"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        MARK_PAID = "MARK_PAID", "Mark Paid"
        CORRECTION = "CORRECTION", "Correction"
        COMMENT = "COMMENT", "Comment"
        REPLY = "REPLY", "Reply"
        MENTION = "MENTION", "Mention"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="invoice_notifications",
        help_text="Recipient user of the notification.",
    )
    invoice = models.ForeignKey(
        Invoice,
        on_delete=models.CASCADE,
        related_name="notifications",
        help_text="Invoice related to this notification.",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="triggered_notifications",
        help_text="User whose action triggered this notification.",
    )
    event = models.CharField(
        max_length=30,
        choices=Event.choices,
        help_text="Type of event that occurred.",
    )
    title = models.CharField(max_length=255, help_text="Short notification headline.")
    message = models.TextField(help_text="Descriptive notification message.")
    read = models.BooleanField(default=False, help_text="Status if notification was read.")
    read_at = models.DateTimeField(null=True, blank=True, help_text="When the notification was marked as read.")
    comment = models.ForeignKey(
        InvoiceComment,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="notifications",
        help_text="Optional link to comment if event is comment/reply/mention.",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Invoice Notification"
        verbose_name_plural = "Invoice Notifications"
        ordering = ["-created_at"]

    def __str__(self):
        return f"[{self.event}] {self.user.username}: {self.title}"

    def mark_as_read(self):
        from django.utils import timezone
        if not self.read:
            self.read = True
            self.read_at = timezone.now()
            self.save(update_fields=["read", "read_at"])


class UserNotificationPreference(models.Model):
    """
    User Notification Preference Model.
    Controls notification delivery channels (email, in-app) and event-specific
    toggles for each authenticated user.
    """
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notification_preferences",
        help_text="User owning these notification preferences.",
    )
    email_enabled = models.BooleanField(
        default=True,
        help_text="Master toggle to receive notifications via email.",
    )
    in_app_enabled = models.BooleanField(
        default=True,
        help_text="Master toggle to receive in-app notifications.",
    )

    # Review Requests
    review_requests = models.BooleanField(
        default=True,
        help_text="Master toggle for review request events.",
    )
    review_requests_email = models.BooleanField(
        default=True,
        help_text="Email toggle for review requests.",
    )
    review_requests_in_app = models.BooleanField(
        default=True,
        help_text="In-app toggle for review requests.",
    )

    # Approvals & Rejections
    approval_rejection = models.BooleanField(
        default=True,
        help_text="Master toggle for invoice approvals and rejections.",
    )
    approval_rejection_email = models.BooleanField(
        default=True,
        help_text="Email toggle for invoice approvals and rejections.",
    )
    approval_rejection_in_app = models.BooleanField(
        default=True,
        help_text="In-app toggle for invoice approvals and rejections.",
    )

    # Payments
    payment_notifications = models.BooleanField(
        default=True,
        help_text="Master toggle for invoice payment events.",
    )
    payment_email = models.BooleanField(
        default=True,
        help_text="Email toggle for invoice payment events.",
    )
    payment_in_app = models.BooleanField(
        default=True,
        help_text="In-app toggle for invoice payment events.",
    )

    # Comments, Replies, Mentions
    comment_notifications = models.BooleanField(
        default=True,
        help_text="Master toggle for invoice comments, replies, and mentions.",
    )
    comment_email = models.BooleanField(
        default=True,
        help_text="Email toggle for invoice comments, replies, and mentions.",
    )
    comment_in_app = models.BooleanField(
        default=True,
        help_text="In-app toggle for invoice comments, replies, and mentions.",
    )

    # Corrections
    correction_notifications = models.BooleanField(
        default=True,
        help_text="Master toggle for invoice corrections.",
    )
    correction_email = models.BooleanField(
        default=True,
        help_text="Email toggle for invoice corrections.",
    )
    correction_in_app = models.BooleanField(
        default=True,
        help_text="In-app toggle for invoice corrections.",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "User Notification Preference"
        verbose_name_plural = "User Notification Preferences"

    def __str__(self):
        return f"Preferences for {self.user.username}"

    @classmethod
    def get_or_create_for_user(cls, user):
        """
        Retrieves or creates preferences for a given user.
        """
        if not user or not getattr(user, "is_authenticated", False):
            return None
        pref, _ = cls.objects.get_or_create(user=user)
        return pref

    def should_send_in_app(self, event_type: str) -> bool:
        """
        Determines whether an in-app notification should be dispatched based on preferences.
        """
        if not self.in_app_enabled:
            return False
        event_str = str(event_type).upper()
        if event_str in ("REQUEST_CHANGES", "SUBMIT_FOR_REVIEW"):
            return self.review_requests and self.review_requests_in_app
        if event_str in ("APPROVED", "APPROVE", "REJECTED", "REJECT"):
            return self.approval_rejection and self.approval_rejection_in_app
        if event_str in ("MARK_PAID", "PAID"):
            return self.payment_notifications and self.payment_in_app
        if event_str in ("COMMENT", "REPLY", "MENTION"):
            return self.comment_notifications and self.comment_in_app
        if event_str in ("CORRECTION", "CORRECT"):
            return self.correction_notifications and self.correction_in_app
        return True

    def should_send_email(self, event_type: str) -> bool:
        """
        Determines whether an email notification should be dispatched based on preferences.
        """
        if not self.email_enabled:
            return False
        event_str = str(event_type).upper()
        if event_str in ("REQUEST_CHANGES", "SUBMIT_FOR_REVIEW"):
            return self.review_requests and self.review_requests_email
        if event_str in ("APPROVED", "APPROVE", "REJECTED", "REJECT"):
            return self.approval_rejection and self.approval_rejection_email
        if event_str in ("MARK_PAID", "PAID"):
            return self.payment_notifications and self.payment_email
        if event_str in ("COMMENT", "REPLY", "MENTION"):
            return self.comment_notifications and self.comment_email
        if event_str in ("CORRECTION", "CORRECT"):
            return self.correction_notifications and self.correction_email
        return True


class SavedInvoiceFilter(models.Model):
    """
    Saved Search & Reporting Filter Configuration.
    Stores user/company-isolated filter preferences without duplicating invoice records.
    """
    company = models.ForeignKey(
        "companies.Company",
        on_delete=models.CASCADE,
        related_name="saved_invoice_filters",
        help_text="Company isolation boundary for this saved filter.",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="saved_invoice_filters",
        help_text="User who created and owns this saved filter.",
    )
    name = models.CharField(max_length=150, help_text="Human-readable name for the filter configuration.")
    filter_params = models.JSONField(
        default=dict,
        help_text="JSON dictionary storing the filter parameters (e.g., status, vendor, min_amount, etc.).",
    )
    is_default = models.BooleanField(default=False, help_text="Whether this is the user's default filter view.")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Saved Invoice Filter"
        verbose_name_plural = "Saved Invoice Filters"
        ordering = ["-is_default", "name"]
        unique_together = ("user", "name")

    def __str__(self):
        return f"{self.name} ({self.user.username})"


class PurchaseOrder(models.Model):
    """
    Purchase Order Master Model.
    Stores structured PO data separately from invoice data.
    Supports multiple invoices against one PO where appropriate, with safeguards
    against exceeding approved quantities or amounts.
    """

    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        EXTRACTED = "EXTRACTED", "Extracted"
        CONFIRMED = "CONFIRMED", "Confirmed"
        CLOSED = "CLOSED", "Closed / Fulfilled"

    company = models.ForeignKey(
        "companies.Company",
        on_delete=models.CASCADE,
        related_name="purchase_orders",
        help_text="Company issuing and responsible for this purchase order.",
    )
    vendor = models.ForeignKey(
        "vendors.Vendor",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="purchase_orders",
        help_text="Supplier to whom this PO was issued.",
    )
    po_number = models.CharField(
        max_length=100,
        db_index=True,
        help_text="Purchase Order identification number.",
    )
    po_date = models.DateField(null=True, blank=True, help_text="Date purchase order was issued.")
    delivery_date = models.DateField(null=True, blank=True, help_text="Expected delivery date.")
    currency = models.CharField(max_length=10, blank=True, null=True, default=None)

    # Financial totals
    subtotal = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, default=None)
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, default=None)
    total_amount = models.DecimalField(max_digits=12, decimal_places=2, null=True, blank=True, default=None)

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.CONFIRMED,
        help_text="Status of the PO.",
    )
    document = models.ForeignKey(
        "documents.InvoiceDocument",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="purchase_orders",
        help_text="Attached original PO document.",
    )
    notes = models.TextField(blank=True, help_text="PO terms, instructions, or internal notes.")
    raw_extracted_data = models.JSONField(
        default=dict,
        blank=True,
        help_text="Raw structured data extracted from PO document.",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="created_purchase_orders",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Purchase Order"
        verbose_name_plural = "Purchase Orders"
        ordering = ["-po_date", "-created_at"]
        unique_together = ("company", "po_number")

    def __str__(self):
        vendor_name = self.vendor.name if self.vendor else "Unknown Vendor"
        curr = self.currency or "UNKNOWN"
        tot = f"{self.total_amount}" if self.total_amount is not None else "UNVERIFIED"
        return f"PO #{self.po_number} - {vendor_name} ({curr} {tot})"

    def get_billed_amount(self, exclude_invoice_id=None):
        """Calculates total amount billed across all active matched invoices."""
        qs = self.invoice_matches.all()
        if exclude_invoice_id:
            qs = qs.exclude(invoice_id=exclude_invoice_id)
        invoices = [m.invoice for m in qs.select_related("invoice") if m.invoice.status != Invoice.Status.REJECTED]
        return sum((inv.total_amount for inv in invoices), Decimal("0.00")).quantize(Decimal("0.01"))

    def get_remaining_amount(self, exclude_invoice_id=None):
        """Calculates remaining unbilled amount on this PO."""
        if self.total_amount is None:
            return None
        billed = self.get_billed_amount(exclude_invoice_id=exclude_invoice_id)
        return max(Decimal("0.00"), (self.total_amount - billed)).quantize(Decimal("0.01"))

    def get_billed_quantity_for_item(self, item_description, item_code="", exclude_invoice_id=None):
        """Calculates total quantity already billed across invoices for a specific item."""
        qs = self.invoice_matches.all()
        if exclude_invoice_id:
            qs = qs.exclude(invoice_id=exclude_invoice_id)
        total_qty = Decimal("0.00")
        target_code = (item_code or "").strip().lower()
        target_desc = (item_description or "").strip().lower()

        for match in qs.select_related("invoice"):
            inv = match.invoice
            if inv.status == Invoice.Status.REJECTED:
                continue
            for item in inv.items.all():
                code = (item.item_code or "").strip().lower()
                desc = (item.description or "").strip().lower()
                matched = False
                if target_code and code and target_code == code:
                    matched = True
                elif target_desc and desc and (target_desc in desc or desc in target_desc):
                    matched = True
                if matched:
                    total_qty += item.quantity or Decimal("0.00")
        return total_qty.quantize(Decimal("0.01"))


class PurchaseOrderItem(models.Model):
    """
    Purchase Order Line Item Model.
    Individual authorized items, quantities, and agreed unit rates.
    """

    purchase_order = models.ForeignKey(
        PurchaseOrder,
        on_delete=models.CASCADE,
        related_name="items",
        help_text="Parent purchase order.",
    )
    description = models.CharField(max_length=500, help_text="Item or service description.")
    item_code = models.CharField(max_length=100, blank=True, help_text="SKU or part number.")
    quantity = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("1.00"))
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    tax_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Tax percentage (e.g. 10.00 for 10%).",
    )
    tax_amount = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    total_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))

    class Meta:
        verbose_name = "Purchase Order Item"
        verbose_name_plural = "Purchase Order Items"
        ordering = ["id"]

    def __str__(self):
        return f"{self.description} ({self.quantity} @ {self.unit_price})"

    def save(self, *args, **kwargs):
        qty = Decimal(str(self.quantity)) if self.quantity is not None else Decimal("0.00")
        price = Decimal(str(self.unit_price)) if self.unit_price is not None else Decimal("0.00")
        base = qty * price
        if self.tax_amount == Decimal("0.00") and self.tax_rate > Decimal("0.00"):
            self.tax_amount = (base * (self.tax_rate / Decimal("100.00"))).quantize(Decimal("0.01"))
        self.total_price = base + (self.tax_amount or Decimal("0.00"))
        super().save(*args, **kwargs)


class InvoicePOMatch(models.Model):
    """
    Invoice-Purchase Order Match Model.
    Records matching results, reconciliation discrepancies, variances, and reviewer overrides.
    """

    class MatchStatus(models.TextChoices):
        MATCHED = "MATCHED", "Matched"
        MISMATCH = "MISMATCH", "Mismatch"
        NEEDS_REVIEW = "NEEDS_REVIEW", "Needs Review"
        NOT_CHECKED = "NOT_CHECKED", "Not Checked"

    invoice = models.OneToOneField(
        Invoice,
        on_delete=models.CASCADE,
        related_name="po_match",
        help_text="Matched invoice.",
    )
    purchase_order = models.ForeignKey(
        PurchaseOrder,
        on_delete=models.CASCADE,
        related_name="invoice_matches",
        help_text="Associated Purchase Order.",
    )
    match_status = models.CharField(
        max_length=20,
        choices=MatchStatus.choices,
        default=MatchStatus.NOT_CHECKED,
        help_text="Outcome of PO-Invoice comparison.",
    )
    summary = models.JSONField(
        default=dict,
        blank=True,
        help_text="Detailed comparison results and breakdown.",
    )
    discrepancies = models.JSONField(
        default=list,
        blank=True,
        help_text="List of detected discrepancies (rule, expected, actual, variance, severity, message).",
    )
    is_overridden = models.BooleanField(
        default=False,
        help_text="Whether discrepancies were authorized and overridden by an authorized reviewer.",
    )
    override_reason = models.TextField(
        blank=True,
        help_text="Justification provided by reviewer when overriding discrepancies.",
    )
    overridden_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="po_match_overrides",
        help_text="User who authorized the discrepancy override.",
    )
    overridden_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Timestamp when discrepancy override was recorded.",
    )
    matched_at = models.DateTimeField(auto_now=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Invoice PO Match"
        verbose_name_plural = "Invoice PO Matches"
        ordering = ["-matched_at"]

    def __str__(self):
        return f"Invoice #{self.invoice.invoice_number} <-> PO #{self.purchase_order.po_number}: {self.match_status}"

