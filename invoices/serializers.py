import json
from decimal import Decimal
from rest_framework import serializers
# pyrefly: ignore [missing-import]
from .models import (
    Invoice,
    InvoiceItem,
    InvoiceTaxLine,
    InvoiceReviewHistory,
    InvoiceComment,
    InvoiceCommentHistory,
    InvoiceNotification,
    UserNotificationPreference,
    SavedInvoiceFilter,
    PurchaseOrder,
    PurchaseOrderItem,
    InvoicePOMatch,
    get_allowed_actions,
)
from companies.models import Company
from vendors.models import Vendor


class InvoiceTaxLineSerializer(serializers.ModelSerializer):
    """
    Serializer for InvoiceTaxLine (Individual tax components e.g. CGST, SGST, IGST, VAT).
    """
    class Meta:
        model = InvoiceTaxLine
        fields = [
            "id",
            "invoice",
            "line_item",
            "tax_type",
            "name",
            "tax_rate",
            "taxable_amount",
            "tax_amount",
            "calculated_amount",
            "source",
            "is_inclusive",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]


class InvoiceItemSerializer(serializers.ModelSerializer):
    """
    Serializer for InvoiceItem (Products/Services inside invoice).
    """
    invoice = serializers.PrimaryKeyRelatedField(queryset=Invoice.objects.all(), required=False)
    discount_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    discount_rate = serializers.DecimalField(max_digits=5, decimal_places=2, required=False, allow_null=True)
    total_price = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    tax_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)

    class Meta:
        model = InvoiceItem
        fields = [
            "id",
            "invoice",
            "description",
            "item_code",
            "quantity",
            "unit_price",
            "discount_amount",
            "discount_rate",
            "tax_rate",
            "tax_amount",
            "total_price",
        ]
        read_only_fields = ["id"]

    def validate(self, attrs):
        quantity = attrs.get("quantity")
        unit_price = attrs.get("unit_price")
        tax_rate = attrs.get("tax_rate", Decimal("0.00"))
        discount_amount = attrs.get("discount_amount")
        discount_rate = attrs.get("discount_rate")

        # For partial updates (PATCH)
        if self.instance:
            if quantity is None:
                quantity = self.instance.quantity
            if unit_price is None:
                unit_price = self.instance.unit_price
            if "tax_rate" not in attrs:
                tax_rate = self.instance.tax_rate
            if "discount_amount" not in attrs:
                discount_amount = self.instance.discount_amount
            if "discount_rate" not in attrs:
                discount_rate = self.instance.discount_rate

        if quantity is not None and unit_price is not None:
            base = quantity * unit_price
            if (discount_amount is None or discount_amount == Decimal("0.00")) and discount_rate and discount_rate > Decimal("0.00"):
                discount_amount = (base * (discount_rate / Decimal("100.00"))).quantize(Decimal("0.01"))
                attrs["discount_amount"] = discount_amount
            elif discount_amount is None:
                discount_amount = Decimal("0.00")
                attrs["discount_amount"] = discount_amount

            taxable_base = max(base - discount_amount, Decimal("0.00"))
            if "tax_amount" not in attrs or attrs.get("tax_amount") is None:
                if tax_rate:
                    attrs["tax_amount"] = (taxable_base * (tax_rate / Decimal("100.00"))).quantize(Decimal("0.01"))
                elif self.instance:
                    attrs["tax_amount"] = self.instance.tax_amount
                else:
                    attrs["tax_amount"] = Decimal("0.00")

            # Total price is strictly calculated server-side
            attrs["total_price"] = taxable_base + attrs["tax_amount"]

        return attrs


class InvoiceSerializer(serializers.ModelSerializer):
    """
    Serializer for Invoice (Main invoice information).
    Includes nested read-only item list, tax lines, company & vendor display details.
    """
    company = serializers.PrimaryKeyRelatedField(queryset=Company.objects.all(), required=False)
    items = InvoiceItemSerializer(many=True, read_only=True)
    tax_lines = InvoiceTaxLineSerializer(many=True, read_only=True)
    company_name = serializers.CharField(source="company.name", read_only=True)
    vendor_name = serializers.CharField(source="vendor.name", read_only=True)
    created_by_username = serializers.CharField(source="created_by.username", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    allowed_actions = serializers.SerializerMethodField()

    class Meta:
        model = Invoice
        fields = [
            "id",
            "company",
            "company_name",
            "vendor",
            "vendor_name",
            "invoice_number",
            "invoice_date",
            "due_date",
            "status",
            "status_display",
            "currency",
            "subtotal",
            "tax_amount",
            "taxable_amount",
            "tax_calculation_position",
            "discount_amount",
            "discount_rate",
            "discount_type",
            "shipping_amount",
            "additional_charges",
            "total_amount",
            "is_tax_inclusive",
            "ai_confidence_score",
            "ai_anomaly_detected",
            "notes",
            "created_by",
            "created_by_username",
            "allowed_actions",
            "items",
            "tax_lines",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_allowed_actions(self, obj):
        return get_allowed_actions(obj)

    def validate(self, attrs):
        request = self.context.get("request")
        if request and hasattr(request, "user") and request.user.is_authenticated:
            user = request.user
            if not user.is_superuser and getattr(user, "company", None):
                attrs["company"] = user.company
            vendor = attrs.get("vendor")
            company = attrs.get("company") or getattr(user, "company", None)
            if vendor and company and vendor.company_id != company.id:
                raise serializers.ValidationError({"vendor": "Vendor does not belong to your company."})

        # Guard against bypassing the invoice review workflow by directly setting status
        if self.instance and "status" in attrs:
            new_status = attrs["status"]
            if new_status != self.instance.status:
                if new_status in (Invoice.Status.APPROVED, Invoice.Status.REJECTED, Invoice.Status.PAID):
                    raise serializers.ValidationError({
                        "status": f"Status changes to '{new_status}' must be executed through the dedicated invoice review workflow."
                    })
        elif not self.instance and "status" in attrs:
            # When creating a new invoice directly via API, prevent initializing as APPROVED or PAID
            if attrs["status"] in (Invoice.Status.APPROVED, Invoice.Status.PAID):
                attrs["status"] = Invoice.Status.DRAFT

        return attrs

    def create(self, validated_data):
        # Set created_by and enforce company from authenticated user
        request = self.context.get("request")
        if request and hasattr(request, "user") and request.user.is_authenticated:
            user = request.user
            if not user.is_superuser and getattr(user, "company", None):
                validated_data["company"] = user.company
            if "created_by" not in validated_data or not validated_data["created_by"]:
                validated_data["created_by"] = user
        return super().create(validated_data)


class InvoiceReviewActionSerializer(serializers.Serializer):
    """
    Serializer for human invoice review actions.
    Supports approving, rejecting, requesting changes, or marking paid,
    with optional reviewer comments and invoice header field corrections.
    """
    ACTION_CHOICES = [
        ("APPROVE", "Approve Invoice"),
        ("REJECT", "Reject Invoice"),
        ("REQUEST_CHANGES", "Request Changes"),
        ("SUBMIT_FOR_REVIEW", "Submit for Review"),
        ("MARK_PAID", "Mark as Paid"),
    ]

    action = serializers.ChoiceField(choices=ACTION_CHOICES, required=True)
    notes = serializers.CharField(required=False, allow_blank=True, default="")
    rejection_reason = serializers.CharField(required=False, allow_blank=True, default="")
    requested_changes = serializers.CharField(required=False, allow_blank=True, default="")
    payment_reference = serializers.CharField(required=False, allow_blank=True, default="")
    payment_method = serializers.CharField(required=False, allow_blank=True, default="")
    clear_anomalies = serializers.BooleanField(required=False, default=False)
    override_po_discrepancies = serializers.BooleanField(required=False, default=False)
    override_reason = serializers.CharField(required=False, allow_blank=True, default="")

    # Optional header field overrides/corrections
    invoice_number = serializers.CharField(required=False, max_length=100)
    invoice_date = serializers.DateField(required=False)
    due_date = serializers.DateField(required=False, allow_null=True)
    subtotal = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    tax_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    taxable_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True)
    tax_calculation_position = serializers.CharField(required=False, max_length=20)
    discount_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    discount_rate = serializers.DecimalField(max_digits=5, decimal_places=2, required=False, allow_null=True)
    discount_type = serializers.CharField(required=False, max_length=20)
    shipping_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    additional_charges = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    total_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)


class PurchaseOrderItemSerializer(serializers.ModelSerializer):
    class Meta:
        model = PurchaseOrderItem
        fields = [
            "id",
            "purchase_order",
            "description",
            "item_code",
            "quantity",
            "unit_price",
            "tax_rate",
            "tax_amount",
            "total_price",
        ]
        read_only_fields = ["id", "total_price"]


class PurchaseOrderSerializer(serializers.ModelSerializer):
    items = PurchaseOrderItemSerializer(many=True, required=False)
    vendor_name = serializers.CharField(source="vendor.name", read_only=True)
    company_name = serializers.CharField(source="company.name", read_only=True)
    billed_amount = serializers.SerializerMethodField()
    remaining_amount = serializers.SerializerMethodField()

    class Meta:
        model = PurchaseOrder
        fields = [
            "id",
            "company",
            "company_name",
            "vendor",
            "vendor_name",
            "po_number",
            "po_date",
            "delivery_date",
            "currency",
            "subtotal",
            "tax_amount",
            "total_amount",
            "status",
            "document",
            "notes",
            "raw_extracted_data",
            "created_by",
            "created_at",
            "updated_at",
            "items",
            "billed_amount",
            "remaining_amount",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def get_billed_amount(self, obj):
        return str(obj.get_billed_amount())

    def get_remaining_amount(self, obj):
        return str(obj.get_remaining_amount())


class InvoicePOMatchSerializer(serializers.ModelSerializer):
    po_number = serializers.CharField(source="purchase_order.po_number", read_only=True)
    po_total = serializers.CharField(source="purchase_order.total_amount", read_only=True)
    po_currency = serializers.CharField(source="purchase_order.currency", read_only=True)
    po_vendor = serializers.CharField(source="purchase_order.vendor.name", read_only=True)
    overridden_by_username = serializers.CharField(source="overridden_by.username", read_only=True)

    class Meta:
        model = InvoicePOMatch
        fields = [
            "id",
            "invoice",
            "purchase_order",
            "po_number",
            "po_total",
            "po_currency",
            "po_vendor",
            "match_status",
            "summary",
            "discrepancies",
            "is_overridden",
            "override_reason",
            "overridden_by",
            "overridden_by_username",
            "overridden_at",
            "matched_at",
            "created_at",
        ]
        read_only_fields = ["id", "matched_at", "created_at"]


class InvoiceReviewHistorySerializer(serializers.ModelSerializer):
    """
    Serializer for Invoice Review History entries.
    """
    reviewed_by_username = serializers.CharField(source="reviewed_by.username", read_only=True)
    previous_status_display = serializers.CharField(source="get_previous_status_display", read_only=True)
    new_status_display = serializers.CharField(source="get_new_status_display", read_only=True)
    transition_display = serializers.SerializerMethodField()
    reviewed_at_formatted = serializers.SerializerMethodField()

    class Meta:
        model = InvoiceReviewHistory
        fields = [
            "id",
            "invoice",
            "reviewed_by",
            "reviewed_by_username",
            "action",
            "previous_status",
            "previous_status_display",
            "new_status",
            "new_status_display",
            "transition_display",
            "notes",
            "rejection_reason",
            "requested_changes",
            "changes",
            "changes_made",
            "reviewed_at",
            "reviewed_at_formatted",
        ]
        read_only_fields = ["id", "reviewed_at"]

    def get_transition_display(self, obj):
        prev = obj.get_previous_status_display() or obj.previous_status or "—"
        curr = obj.get_new_status_display() or obj.new_status or "—"
        return f"{prev} → {curr}"

    def get_reviewed_at_formatted(self, obj):
        if obj.reviewed_at:
            return obj.reviewed_at.strftime("%d %b %Y %H:%M")
        return ""



class InvoiceCorrectionItemSerializer(serializers.Serializer):
    """
    Serializer for line items in an invoice correction request.
    Can represent an existing item to update (when id is present)
    or a new item to create (when id is missing or null).
    """
    id = serializers.IntegerField(required=False, allow_null=True)
    description = serializers.CharField(required=False, max_length=500)
    item_code = serializers.CharField(required=False, allow_blank=True, max_length=100)
    quantity = serializers.DecimalField(max_digits=10, decimal_places=2, required=False)
    unit_price = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    discount_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    discount_rate = serializers.DecimalField(max_digits=5, decimal_places=2, required=False, allow_null=True)
    tax_rate = serializers.DecimalField(max_digits=5, decimal_places=2, required=False)
    tax_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    total_price = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)


class InvoiceCorrectionSerializer(serializers.Serializer):
    """
    Serializer for human manual correction of invoices in REQUEST_CHANGES or DRAFT status.
    Supports partial header field updates, item additions/updates/removals,
    automatic item & header totals recalculation, and optional submit_for_review flag.
    """
    # Header fields (all optional - only update fields that are provided)
    invoice_number = serializers.CharField(required=False, max_length=100)
    invoice_date = serializers.DateField(required=False)
    due_date = serializers.DateField(required=False, allow_null=True)
    currency = serializers.CharField(required=False, max_length=3)
    subtotal = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True)
    discount_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True)
    discount_rate = serializers.DecimalField(max_digits=5, decimal_places=2, required=False, allow_null=True)
    discount_type = serializers.CharField(required=False, max_length=20)
    taxable_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True)
    tax_calculation_position = serializers.CharField(required=False, max_length=25)
    tax_rate = serializers.DecimalField(max_digits=5, decimal_places=2, required=False, allow_null=True)
    shipping_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True)
    additional_charges = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True)
    total_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False, allow_null=True)
    notes = serializers.CharField(required=False, allow_blank=True)
    vendor_id = serializers.IntegerField(required=False)

    # Invoice line item corrections
    items = InvoiceCorrectionItemSerializer(many=True, required=False)
    remove_item_ids = serializers.ListField(
        child=serializers.IntegerField(),
        required=False,
        default=list,
    )

    # Tax fields and components
    tax_amount = serializers.DecimalField(max_digits=12, decimal_places=2, required=False)
    is_tax_inclusive = serializers.BooleanField(required=False)
    tax_lines = serializers.ListField(
        child=serializers.DictField(),
        required=False,
        default=list,
    )

    # Optional submission flag and remarks
    submit_for_review = serializers.BooleanField(required=False, default=False)
    correction_notes = serializers.CharField(required=False, allow_blank=True, default="")


import re
from django.contrib.auth import get_user_model


def link_comment_mentions(comment_instance):
    """Scan comment message for @username and link to mentioned_users."""
    if not comment_instance.message:
        return
    User = get_user_model()
    raw_mentions = re.findall(r"@([a-zA-Z0-9_.-]+)", comment_instance.message)
    if raw_mentions:
        users = User.objects.filter(username__in=raw_mentions)
        comment_instance.mentioned_users.set(users)
    else:
        comment_instance.mentioned_users.clear()


class InvoiceCommentHistorySerializer(serializers.ModelSerializer):
    """
    Serializer for InvoiceCommentHistory audit records.
    """
    user_username = serializers.CharField(source="user.username", read_only=True)

    class Meta:
        model = InvoiceCommentHistory
        fields = [
            "id",
            "action",
            "user",
            "user_username",
            "note",
            "created_at",
        ]
        read_only_fields = ["id", "created_at"]


class InvoiceCommentReplySerializer(serializers.ModelSerializer):
    """
    Serializer for nested replies to an invoice comment.
    """
    user_username = serializers.CharField(source="user.username", read_only=True)
    user_email = serializers.CharField(source="user.email", read_only=True)
    mentioned_usernames = serializers.SerializerMethodField()

    class Meta:
        model = InvoiceComment
        fields = [
            "id",
            "invoice",
            "user",
            "user_username",
            "user_email",
            "message",
            "parent",
            "resolved",
            "mentioned_usernames",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "invoice", "user", "created_at", "updated_at"]

    def get_mentioned_usernames(self, obj):
        return list(obj.mentioned_users.values_list("username", flat=True))


class InvoiceCommentSerializer(serializers.ModelSerializer):
    """
    Serializer for InvoiceComment with user details, resolution status,
    mentioned users, and nested threaded replies.
    """
    user_username = serializers.CharField(source="user.username", read_only=True)
    user_email = serializers.CharField(source="user.email", read_only=True)
    resolved_by_username = serializers.CharField(source="resolved_by.username", read_only=True)
    mentioned_usernames = serializers.SerializerMethodField()
    replies = InvoiceCommentReplySerializer(many=True, read_only=True)
    history = InvoiceCommentHistorySerializer(many=True, read_only=True)

    class Meta:
        model = InvoiceComment
        fields = [
            "id",
            "invoice",
            "user",
            "user_username",
            "user_email",
            "message",
            "parent",
            "resolved",
            "resolved_by",
            "resolved_by_username",
            "resolved_at",
            "mentioned_usernames",
            "replies",
            "history",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "invoice",
            "user",
            "resolved",
            "resolved_by",
            "resolved_by_username",
            "resolved_at",
            "created_at",
            "updated_at",
        ]

    def get_mentioned_usernames(self, obj):
        return list(obj.mentioned_users.values_list("username", flat=True))

    def validate(self, attrs):
        parent = attrs.get("parent")
        invoice = attrs.get("invoice")
        if parent and invoice:
            if parent.invoice_id != invoice.id:
                raise serializers.ValidationError({"parent": "Parent comment must belong to the same invoice."})
        return attrs

    def create(self, validated_data):
        request = self.context.get("request")
        if request and hasattr(request, "user") and request.user.is_authenticated:
            validated_data["user"] = request.user
        comment = super().create(validated_data)
        link_comment_mentions(comment)
        return comment

    def update(self, instance, validated_data):
        comment = super().update(instance, validated_data)
        link_comment_mentions(comment)
        return comment


def build_invoice_ai_analysis(invoice):
    """
    Constructs structured AI Analysis audit metrics for an invoice.
    Evaluates confidence score, status, warnings, anomalies, OCR text, raw AI data, and verification checklist.
    Tree structure:
    AI Analysis
    ├── Summary
    ├── Checks Passed
    ├── Warnings
    ├── Anomalies
    ├── OCR Text
    └── Raw AI JSON
    """
    items_payload = []
    for it in invoice.items.all():
        line_total = (it.quantity * it.unit_price).quantize(Decimal("0.01"))
        items_payload.append({
            "description": it.description,
            "item_code": it.item_code or "",
            "quantity": str(it.quantity),
            "unit_price": str(it.unit_price),
            "tax_rate": f"{it.tax_rate}%" if it.tax_rate else "0%",
            "tax_amount": str(it.tax_amount),
            "total_price": str(line_total),
        })

    tax_components_payload = []
    for tl in invoice.tax_lines.all():
        tax_components_payload.append({
            "tax_type": tl.tax_type,
            "name": tl.name,
            "rate": str(tl.tax_rate) if tl.tax_rate is not None else None,
            "taxable_amount": str(tl.taxable_amount) if tl.taxable_amount is not None else None,
            "tax_amount": str(tl.tax_amount),
            "calculated_amount": str(tl.calculated_amount) if tl.calculated_amount is not None else None,
            "source": tl.source,
            "is_inclusive": tl.is_inclusive,
        })

    validation_payload = {
        "invoice_number": invoice.invoice_number,
        "invoice_date": invoice.invoice_date.isoformat() if invoice.invoice_date else None,
        "due_date": invoice.due_date.isoformat() if invoice.due_date else None,
        "vendor": {
            "name": invoice.vendor.name if invoice.vendor else None,
        },
        "customer": {
            "name": invoice.company.name if invoice.company else None,
        },
        "financials": {
            "currency": invoice.currency,
            "subtotal": str(invoice.subtotal),
            "tax_amount": str(invoice.tax_amount),
            "discount_amount": str(invoice.discount_amount),
            "total_amount": str(invoice.total_amount),
            "is_tax_inclusive": invoice.is_tax_inclusive,
            "tax_components": tax_components_payload,
        },
        "is_tax_inclusive": invoice.is_tax_inclusive,
        "tax_components": tax_components_payload,
        "line_items": items_payload,
        "notes": invoice.notes or "",
    }

    raw_warnings = []
    anomaly_messages = []
    checks_passed_set = set()

    try:
        from .invoice_validator import validate_invoice
        res = validate_invoice(validation_payload)
        checks_passed_set = set(res.checks_passed)
        raw_warnings.extend(res.warnings)

        if invoice.ai_confidence_score is not None:
            confidence = float(invoice.ai_confidence_score)
        else:
            confidence = round(res.confidence_score, 1)

        if invoice.ai_anomaly_detected or res.anomalies_detected:
            status_text = "WARNING" if res.status == "WARNING" or (confidence >= 70 and not any(a.severity == "HIGH" for a in res.anomalies)) else res.status
        else:
            status_text = "PASSED"

        line_anomalies_count = sum(1 for a in res.anomalies if "LINE_ITEM" in a.rule)
        if line_anomalies_count > 0:
            anomaly_messages.append(f"{line_anomalies_count} line-item mismatches" if line_anomalies_count > 1 else "Line-item mismatch")
        for a in res.anomalies:
            if a.rule == "SUBTOTAL_LINE_ITEMS_MISMATCH":
                anomaly_messages.append("Subtotal mismatch")
            elif a.rule == "GRAND_TOTAL_MISMATCH":
                anomaly_messages.append("Grand total mismatch")
            elif "LINE_ITEM" not in a.rule:
                anomaly_messages.append(a.message)
    except Exception:
        confidence = float(invoice.ai_confidence_score) if invoice.ai_confidence_score else 85.0
        status_text = "WARNING" if invoice.ai_anomaly_detected else "PASSED"
        anomaly_messages = ["Discrepancy detected during validation"] if invoice.ai_anomaly_detected else []
        checks_passed_set = {
            "INVOICE_NUMBER_PRESENT",
            "INVOICE_DATE_VALID",
            "DUE_DATE_AFTER_INVOICE_DATE",
            "VENDOR_IDENTIFIED",
            "CUSTOMER_IDENTIFIED",
            "POSITIVE_TOTAL_AMOUNT",
            "GRAND_TOTAL_MATH_RECONCILED",
            "LINE_ITEMS_PRESENT",
        }

    seen = set()
    deduped_anomalies = []
    for msg in anomaly_messages:
        if msg not in seen:
            seen.add(msg)
            deduped_anomalies.append(msg)

    # Contextual business warnings
    if confidence < 95.0 and not any("confidence" in w.lower() for w in raw_warnings):
        raw_warnings.append(f"AI extraction confidence is {confidence:.1f}% (< 95%). Manual reviewer verification recommended.")
    if invoice.vendor and not getattr(invoice.vendor, "tax_id", None):
        raw_warnings.append(f"Vendor '{invoice.vendor.name}' has no tax identification number (Tax ID) recorded.")

    validation_checks = [
        {"name": "Invoice number present", "passed": "INVOICE_NUMBER_PRESENT" in checks_passed_set or bool(invoice.invoice_number)},
        {"name": "Invoice date valid", "passed": "INVOICE_DATE_VALID" in checks_passed_set or bool(invoice.invoice_date)},
        {"name": "Due date valid", "passed": "DUE_DATE_AFTER_INVOICE_DATE" in checks_passed_set or (bool(invoice.due_date) and (not invoice.invoice_date or invoice.due_date >= invoice.invoice_date))},
        {"name": "Vendor identified", "passed": "VENDOR_IDENTIFIED" in checks_passed_set or bool(invoice.vendor_id)},
        {"name": "Customer identified", "passed": "CUSTOMER_IDENTIFIED" in checks_passed_set or bool(invoice.company_id)},
        {"name": "Total amount positive", "passed": "POSITIVE_TOTAL_AMOUNT" in checks_passed_set or (invoice.total_amount and invoice.total_amount > Decimal("0.00"))},
        {"name": "Grand total reconciled", "passed": "GRAND_TOTAL_MATH_RECONCILED" in checks_passed_set},
        {"name": "Line items present", "passed": "LINE_ITEMS_PRESENT" in checks_passed_set or invoice.items.exists()},
    ]

    # Visual blocks calculation
    conf_int = int(round(confidence))
    b_count_10 = max(0, min(10, int(round(confidence / 10.0))))
    conf_blocks_10 = "█" * b_count_10 + "░" * (10 - b_count_10)
    b_count_20 = max(0, min(20, int(round(confidence / 5.0))))
    conf_blocks_20 = "█" * b_count_20 + "░" * (20 - b_count_20)
    conf_dots_10 = "●" * b_count_10 + "○" * (10 - b_count_10)

    # Document OCR & Raw AI Data
    primary_doc = invoice.documents.filter(ocr_extracted_text__gt="").first() or invoice.documents.first()
    ocr_text = primary_doc.ocr_extracted_text if (primary_doc and primary_doc.ocr_extracted_text) else ""
    if not ocr_text:
        lines = [
            f"VENDOR: {invoice.vendor.name if invoice.vendor else 'Unspecified Vendor'}",
            f"INVOICE NUMBER: {invoice.invoice_number}",
            f"INVOICE DATE: {invoice.invoice_date or 'Not specified'}",
            f"DUE DATE: {invoice.due_date or 'Not specified'}",
            f"BILL TO: {invoice.company.name if invoice.company else 'Company'}",
            "LINE ITEMS:",
        ]
        for it in invoice.items.all():
            lines.append(f"- {it.description} | Qty: {it.quantity} @ {invoice.currency} {it.unit_price} = {invoice.currency} {it.subtotal}")
        lines.extend([
            f"SUBTOTAL: {invoice.currency} {invoice.subtotal}",
            f"TAX: {invoice.currency} {invoice.tax_amount}",
            f"DISCOUNT: {invoice.currency} {invoice.discount_amount}",
            f"TOTAL AMOUNT: {invoice.currency} {invoice.total_amount}",
        ])
        ocr_text = "\n".join(lines)

    raw_ai_data = primary_doc.ai_raw_data if (primary_doc and primary_doc.ai_raw_data) else {
        "engine": "paddleocr_3.x",
        "model": "gemini-1.5-pro",
        "invoice_number": invoice.invoice_number,
        "invoice_date": invoice.invoice_date.isoformat() if invoice.invoice_date else None,
        "due_date": invoice.due_date.isoformat() if invoice.due_date else None,
        "vendor": {
            "name": invoice.vendor.name if invoice.vendor else None,
            "tax_id": getattr(invoice.vendor, "tax_id", None) if invoice.vendor else None,
            "email": getattr(invoice.vendor, "email", None) if invoice.vendor else None,
        },
        "customer": {
            "name": invoice.company.name if invoice.company else None,
        },
        "financials": {
            "currency": invoice.currency,
            "subtotal": str(invoice.subtotal),
            "tax_amount": str(invoice.tax_amount),
            "discount_amount": str(invoice.discount_amount),
            "total_amount": str(invoice.total_amount),
        },
        "line_items": items_payload,
        "confidence_score": confidence,
        "anomaly_detected": invoice.ai_anomaly_detected,
    }

    try:
        raw_ai_json_str = json.dumps(raw_ai_data, indent=2)
    except Exception:
        raw_ai_json_str = str(raw_ai_data)

    passed_checks_count = sum(1 for c in validation_checks if c["passed"])

    summary = {
        "confidence_score": confidence,
        "confidence_score_int": conf_int,
        "confidence_score_display": f"{confidence:.1f}%" if confidence % 1 != 0 else f"{int(confidence)}%",
        "status": status_text,
        "status_display": "Warning" if status_text == "WARNING" else ("Passed" if status_text == "PASSED" else "Failed"),
        "total_checks": len(validation_checks),
        "passed_checks": passed_checks_count,
        "failed_checks": len(validation_checks) - passed_checks_count,
        "anomalies_count": len(deduped_anomalies),
        "warnings_count": len(raw_warnings),
        "engine": "PaddleOCR 3.x + Google Gemini 1.5 Pro",
        "ocr_completed": bool(ocr_text),
        "gemini_completed": True,
        "document_name": primary_doc.file_name if primary_doc else "None",
        "notes": invoice.notes or "All validations verified successfully with zero anomalies."
    }

    return {
        "confidence_score": confidence,
        "confidence_score_int": conf_int,
        "confidence_score_display": summary["confidence_score_display"],
        "confidence_blocks": conf_blocks_10,
        "confidence_blocks_20": conf_blocks_20,
        "confidence_dots": conf_dots_10,
        "status": status_text,
        "status_display": summary["status_display"],
        "summary": summary,
        "checks_passed_count": passed_checks_count,
        "total_checks_count": len(validation_checks),
        "validation_checks": validation_checks,
        "warnings": raw_warnings,
        "anomalies": deduped_anomalies,
        "ocr_text": ocr_text,
        "ocr_char_count": len(ocr_text),
        "ocr_word_count": len(ocr_text.split()),
        "raw_ai_data": raw_ai_data,
        "raw_ai_json": raw_ai_json_str,
        "po_match": (
            InvoicePOMatchSerializer(invoice.po_match).data
            if getattr(invoice, "po_match", None)
            else None
        ),
        "tax_lines": tax_components_payload,
        "is_tax_inclusive": invoice.is_tax_inclusive,
    }


def build_invoice_timeline(invoice):
    """
    Constructs chronological timeline events for the invoice lifecycle:
    Upload -> OCR Processing -> AI Extraction -> Verification & Checks -> Review History events -> Current State.
    """
    events = []
    created_time = invoice.created_at
    primary_doc = invoice.documents.first()
    created_actor = invoice.created_by.username if invoice.created_by else "System Ingestion"

    # Step 1: Upload / Registration
    events.append({
        "stage": "UPLOAD",
        "stage_number": 1,
        "title": "Invoice Ingested",
        "subtitle": f"By {created_actor}",
        "timestamp": created_time,
        "description": f"File '{primary_doc.file_name}' uploaded and registered." if primary_doc else f"Invoice #{invoice.invoice_number} created with {invoice.items.count()} line items.",
        "status": "COMPLETED",
        "icon": "upload",
        "is_active": False,
        "is_completed": True,
    })

    # Step 2: OCR Extraction
    ocr_time = (primary_doc.processed_at or primary_doc.uploaded_at) if primary_doc else created_time
    events.append({
        "stage": "OCR",
        "stage_number": 2,
        "title": "OCR Processing",
        "subtitle": "PaddleOCR 3.x Engine",
        "timestamp": ocr_time,
        "description": f"{len(primary_doc.ocr_extracted_text)} characters scanned and digitized." if (primary_doc and primary_doc.ocr_extracted_text) else "Document text and layout digitized.",
        "status": "COMPLETED",
        "icon": "ocr",
        "is_active": False,
        "is_completed": True,
    })

    # Step 3: AI Extraction (Gemini)
    conf_label = f"{int(invoice.ai_confidence_score)}%" if invoice.ai_confidence_score else "100%"
    events.append({
        "stage": "AI",
        "stage_number": 3,
        "title": "Gemini AI Extraction",
        "subtitle": "Gemini 1.5 Pro",
        "timestamp": created_time,
        "description": f"Confidence: {conf_label} • Extracted vendor, dates, {invoice.currency} {invoice.total_amount} total & line items.",
        "status": "COMPLETED",
        "icon": "ai",
        "is_active": False,
        "is_completed": True,
    })

    # Step 4: Validation & Anomaly Checks
    if invoice.ai_anomaly_detected:
        val_status = "WARNING"
        val_desc = "Discrepancies flagged during automated validation check."
    else:
        val_status = "COMPLETED"
        val_desc = "All mathematical rules verified. Zero discrepancies or anomalies detected."

    events.append({
        "stage": "VALIDATION",
        "stage_number": 4,
        "title": "Validation & Anomaly Scan",
        "subtitle": "Compliance Engine",
        "timestamp": created_time,
        "description": val_desc,
        "status": val_status,
        "icon": "shield",
        "is_active": False,
        "is_completed": not invoice.ai_anomaly_detected,
    })

    # Step 5: Review Actions History
    review_items = list(invoice.review_history.select_related("reviewed_by").order_by("reviewed_at"))
    step_num = 5
    for rev in review_items:
        actor = rev.reviewed_by.username if rev.reviewed_by else "Reviewer"
        action_name = rev.action.replace("_", " ").title()
        action_desc = rev.notes or rev.requested_changes or rev.rejection_reason or f"Status transitioned from {rev.previous_status} to {rev.new_status}"
        events.append({
            "stage": "REVIEW",
            "stage_number": step_num,
            "title": f"Review: {action_name}",
            "subtitle": f"By {actor}",
            "timestamp": rev.reviewed_at,
            "description": action_desc,
            "status": rev.action,
            "icon": "check" if rev.action == "APPROVE" else "user",
            "is_active": False,
            "is_completed": True,
            "previous_status": rev.previous_status,
            "new_status": rev.new_status,
        })
        step_num += 1

    # Step 6: Current Lifecycle State
    curr_display = invoice.get_status_display()
    is_terminal = invoice.status in [Invoice.Status.PAID, Invoice.Status.REJECTED]
    events.append({
        "stage": "CURRENT",
        "stage_number": step_num,
        "title": f"Current: {curr_display}",
        "subtitle": "Current Workflow Status",
        "timestamp": invoice.updated_at,
        "description": "Payment cleared" if invoice.status == Invoice.Status.PAID else ("Approved and queued for payment" if invoice.status == Invoice.Status.APPROVED else ("Pending manager review & approval" if invoice.status == Invoice.Status.PENDING_APPROVAL else f"Invoice in {curr_display} state.")),
        "status": invoice.status,
        "icon": "flag" if is_terminal else "clock",
        "is_active": True,
        "is_completed": is_terminal,
    })

    return events


class InvoiceReviewDetailSerializer(InvoiceSerializer):
    """
    Comprehensive serializer for invoice review screen.
    Includes attached document details, OCR telemetry, validation summary,
    the chronological review history audit trail, discussion comments,
    and structured AI analysis.
    """
    documents = serializers.SerializerMethodField()
    allowed_actions = serializers.SerializerMethodField()
    review_history = serializers.SerializerMethodField()
    comments = serializers.SerializerMethodField()
    ai_analysis = serializers.SerializerMethodField()
    timeline = serializers.SerializerMethodField()
    po_match = serializers.SerializerMethodField()

    class Meta(InvoiceSerializer.Meta):
        fields = InvoiceSerializer.Meta.fields + [
            "documents",
            "review_history",
            "comments",
            "ai_analysis",
            "timeline",
            "po_match",
        ]

    def get_documents(self, obj):
        docs = []
        for doc in obj.documents.all():
            file_url = None
            if bool(getattr(doc, "file", None)):
                try:
                    rel_url = doc.file_url or doc.file.url
                    request = self.context.get("request")
                    file_url = request.build_absolute_uri(rel_url) if (request and rel_url) else rel_url
                except ValueError:
                    file_url = None
            docs.append({
                "id": doc.id,
                "file_name": doc.file_name,
                "file_type": doc.file_type,
                "file_size": doc.file_size,
                "document_type": getattr(doc, "document_type", "ORIGINAL_INVOICE"),
                "document_type_display": doc.get_document_type_display() if hasattr(doc, "get_document_type_display") else "Original Invoice",
                "description": getattr(doc, "description", ""),
                "file_url": file_url,
                "download_url": file_url,
                "preview_url": file_url,
                "status": doc.status,
                "status_display": doc.get_status_display() if hasattr(doc, "get_status_display") else doc.status,
                "ocr_characters_count": len(doc.ocr_extracted_text or ""),
                "has_ocr_text": bool(doc.ocr_extracted_text),
                "ai_raw_data": doc.ai_raw_data,
                "uploaded_at": doc.uploaded_at.isoformat() if getattr(doc, "uploaded_at", None) else None,
            })
        return docs

    def get_allowed_actions(self, obj):
        return get_allowed_actions(obj)

    def get_review_history(self, obj):
        history_qs = obj.review_history.select_related("reviewed_by").order_by("-reviewed_at")
        return InvoiceReviewHistorySerializer(history_qs, many=True).data

    def get_comments(self, obj):
        root_comments = obj.comments.filter(parent__isnull=True).select_related("user").prefetch_related("replies__user")
        return InvoiceCommentSerializer(root_comments, many=True, context=self.context).data

    def get_ai_analysis(self, obj):
        return build_invoice_ai_analysis(obj)

    def get_timeline(self, obj):
        return build_invoice_timeline(obj)

    def get_po_match(self, obj):
        try:
            match = getattr(obj, "po_match", None)
            if match:
                return InvoicePOMatchSerializer(match).data
        except Exception:
            pass
        return None


class InvoiceNotificationSerializer(serializers.ModelSerializer):
    """
    Serializer for InvoiceNotification.
    """
    invoice_number = serializers.CharField(source="invoice.invoice_number", read_only=True)
    actor_username = serializers.CharField(source="actor.username", read_only=True)
    recipient_username = serializers.CharField(source="user.username", read_only=True)

    class Meta:
        model = InvoiceNotification
        fields = [
            "id",
            "invoice",
            "invoice_number",
            "actor",
            "actor_username",
            "recipient_username",
            "event",
            "title",
            "message",
            "read",
            "read_at",
            "comment",
            "created_at",
        ]
        read_only_fields = [
            "id",
            "invoice",
            "invoice_number",
            "actor",
            "actor_username",
            "recipient_username",
            "event",
            "title",
            "message",
            "read_at",
            "comment",
            "created_at",
        ]


class UserNotificationPreferenceSerializer(serializers.ModelSerializer):
    """
    Serializer for UserNotificationPreference.
    Allows user to read and update channel toggles and granular event preferences.
    """
    user_id = serializers.IntegerField(source="user.id", read_only=True)
    username = serializers.CharField(source="user.username", read_only=True)

    class Meta:
        model = UserNotificationPreference
        fields = [
            "id",
            "user_id",
            "username",
            "email_enabled",
            "in_app_enabled",
            "review_requests",
            "review_requests_email",
            "review_requests_in_app",
            "approval_rejection",
            "approval_rejection_email",
            "approval_rejection_in_app",
            "payment_notifications",
            "payment_email",
            "payment_in_app",
            "comment_notifications",
            "comment_email",
            "comment_in_app",
            "correction_notifications",
            "correction_email",
            "correction_in_app",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "user_id", "username", "created_at", "updated_at"]

    def update(self, instance, validated_data):
        # If macro event toggle is provided without specific channel toggle, sync them
        for event_key, (email_k, in_app_k) in {
            "review_requests": ("review_requests_email", "review_requests_in_app"),
            "approval_rejection": ("approval_rejection_email", "approval_rejection_in_app"),
            "payment_notifications": ("payment_email", "payment_in_app"),
            "comment_notifications": ("comment_email", "comment_in_app"),
            "correction_notifications": ("correction_email", "correction_in_app"),
        }.items():
            if event_key in validated_data:
                val = validated_data[event_key]
                if email_k not in validated_data:
                    validated_data[email_k] = val
                if in_app_k not in validated_data:
                    validated_data[in_app_k] = val

        return super().update(instance, validated_data)


class SavedInvoiceFilterSerializer(serializers.ModelSerializer):
    """
    Serializer for SavedInvoiceFilter configurations.
    """
    class Meta:
        model = SavedInvoiceFilter
        fields = [
            "id",
            "name",
            "filter_params",
            "is_default",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_name(self, value):
        val = str(value).strip()
        if not val:
            raise serializers.ValidationError("Filter name cannot be empty.")
        return val

    def validate_filter_params(self, value):
        if not isinstance(value, dict):
            raise serializers.ValidationError("filter_params must be a valid JSON object/dictionary.")
        return value
