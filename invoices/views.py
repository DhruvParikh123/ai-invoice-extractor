from datetime import datetime, timedelta, date
from decimal import Decimal
from django.db import models, transaction
from django.utils import timezone
from rest_framework import generics, filters, status, permissions
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.exceptions import PermissionDenied, ValidationError, NotAuthenticated, NotFound
from django.shortcuts import get_object_or_404
# pyrefly: ignore [missing-import]
from .models import (
    Invoice,
    InvoiceItem,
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
# pyrefly: ignore [missing-import]
from .serializers import (
    InvoiceSerializer,
    InvoiceItemSerializer,
    InvoiceReviewActionSerializer,
    InvoiceReviewDetailSerializer,
    InvoiceReviewHistorySerializer,
    InvoiceCorrectionSerializer,
    InvoiceCommentSerializer,
    InvoiceCommentReplySerializer,
    InvoiceNotificationSerializer,
    UserNotificationPreferenceSerializer,
    SavedInvoiceFilterSerializer,
    PurchaseOrderSerializer,
    PurchaseOrderItemSerializer,
    InvoicePOMatchSerializer,
    link_comment_mentions,
)
from accounts.models import User
from .filters import apply_advanced_invoice_filters
from .permissions import (
    can_user_review_action,
    can_user_correct_invoice,
    can_user_delete_invoice,
    can_user_create_or_edit_invoice,
    can_user_override_po_discrepancies,
)
# pyrefly: ignore [missing-import]
from .invoice_validator import validate_invoice
# pyrefly: ignore [missing-import]
from .notification_service import notify_invoice_event, InvoiceNotificationService
from .currency_converter import convert_currency, get_working_currency



def recompute_invoice_totals(invoice):
    """Utility to recalculate subtotal, taxable_amount, tax_amount, and total_amount from items and invoice-level components."""
    from decimal import Decimal, ROUND_HALF_UP

    items = list(invoice.items.all())
    if items:
        gross_subtotal = sum((item.quantity * item.unit_price).quantize(Decimal("0.01")) for item in items).quantize(Decimal("0.01"))
        line_disc_sum = sum((item.discount_amount or Decimal("0.00")) for item in items).quantize(Decimal("0.01"))
        net_items_sum = max(gross_subtotal - line_disc_sum, Decimal("0.00"))
        if invoice.subtotal and gross_subtotal == Decimal("0.00"):
            subtotal = invoice.subtotal
        else:
            subtotal = gross_subtotal
    else:
        subtotal = invoice.subtotal or Decimal("0.00")
        line_disc_sum = Decimal("0.00")
        net_items_sum = subtotal

    invoice.subtotal = subtotal

    # Item subtotal after applicable line-level adjustments
    if line_disc_sum > Decimal("0.00") and gross_subtotal > Decimal("0.00") and abs(subtotal - gross_subtotal) <= Decimal("0.05"):
        item_subtotal_after_line_disc = net_items_sum
    else:
        item_subtotal_after_line_disc = subtotal

    # 1. Invoice-level discount calculation (applied only once)
    disc_type = invoice.discount_type or "FIXED"
    disc_rate = invoice.discount_rate
    disc_amt = invoice.discount_amount or Decimal("0.00")

    if disc_type == "PERCENTAGE" and disc_rate and disc_rate > Decimal("0.00"):
        disc_amt = (item_subtotal_after_line_disc * (disc_rate / Decimal("100.00"))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    elif disc_amt > Decimal("0.00") and item_subtotal_after_line_disc > Decimal("0.00") and disc_rate is None:
        disc_rate = ((disc_amt / item_subtotal_after_line_disc) * Decimal("100.00")).quantize(Decimal("0.01"))

    disc_amt = min(disc_amt, item_subtotal_after_line_disc) if item_subtotal_after_line_disc > Decimal("0.00") else disc_amt
    invoice.discount_amount = disc_amt
    invoice.discount_rate = disc_rate
    invoice.discount_type = disc_type

    # 2. Tax calculation position & Taxable base
    pos = invoice.tax_calculation_position or "AFTER_DISCOUNT"
    if pos == "AFTER_DISCOUNT":
        taxable_base = max(item_subtotal_after_line_disc - disc_amt, Decimal("0.00"))
    elif pos == "BEFORE_DISCOUNT":
        taxable_base = item_subtotal_after_line_disc
    elif pos == "LINE_LEVEL":
        taxable_base = net_items_sum
    else:  # AMBIGUOUS
        taxable_base = max(item_subtotal_after_line_disc - disc_amt, Decimal("0.00"))

    invoice.taxable_amount = taxable_base
    invoice.tax_calculation_position = pos

    # 3. Tax lines and multi-component calculation
    tax_lines = list(invoice.tax_lines.all())
    if tax_lines:
        for tl in tax_lines:
            if tl.tax_rate is not None and tl.tax_rate > Decimal("0.00"):
                tl.taxable_amount = taxable_base
                if not tl.is_inclusive:
                    tl.tax_amount = (taxable_base * (tl.tax_rate / Decimal("100.00"))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                else:
                    inc_base = (taxable_base / (Decimal("1.00") + (tl.tax_rate / Decimal("100.00")))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                    tl.tax_amount = taxable_base - inc_base
                tl.calculated_amount = tl.tax_amount
                tl.save(update_fields=["taxable_amount", "tax_amount", "calculated_amount"])

        # Prevent duplicate taxation: omit generic GST row when specific components sum to it
        spec_comps = [tl for tl in tax_lines if tl.tax_type in ("CGST", "SGST", "IGST", "VAT", "SALES_TAX")]
        if spec_comps:
            spec_sum = sum(tl.tax_amount for tl in spec_comps)
            active_tax_lines = [tl for tl in tax_lines if not (tl.tax_type in ("GST", "OTHER") and abs(tl.tax_amount - spec_sum) <= Decimal("0.05"))]
        else:
            active_tax_lines = tax_lines

        tax_amount = sum(tl.tax_amount for tl in active_tax_lines).quantize(Decimal("0.01"))
    elif items and any(item.tax_amount > Decimal("0.00") for item in items):
        tax_amount = sum((item.tax_amount or Decimal("0.00")) for item in items).quantize(Decimal("0.01"))
    else:
        tax_amount = invoice.tax_amount or Decimal("0.00")

    invoice.tax_amount = tax_amount
    shipping = invoice.shipping_amount if invoice.shipping_amount is not None else Decimal("0.00")
    charges = invoice.additional_charges if invoice.additional_charges is not None else Decimal("0.00")

    # 4. Final payable total
    if invoice.is_tax_inclusive:
        invoice.total_amount = (taxable_base + shipping + charges).quantize(Decimal("0.01"))
    elif pos == "BEFORE_DISCOUNT":
        invoice.total_amount = (taxable_base - disc_amt + tax_amount + shipping + charges).quantize(Decimal("0.01"))
    else:
        # AFTER_DISCOUNT or LINE_LEVEL
        invoice.total_amount = (taxable_base + tax_amount + shipping + charges).quantize(Decimal("0.01"))

    invoice.save(update_fields=["subtotal", "taxable_amount", "tax_amount", "discount_amount", "discount_rate", "discount_type", "tax_calculation_position", "shipping_amount", "additional_charges", "total_amount"])


def revalidate_invoice(invoice):
    """
    Revalidates the current invoice state using the existing validation service (validate_invoice).
    Updates ai_confidence_score and ai_anomaly_detected on the invoice.
    NEVER touches InvoiceDocument.ai_raw_data or InvoiceDocument.ocr_extracted_text.
    """
    items_payload = []
    for it in InvoiceItem.objects.filter(invoice=invoice):
        line_total = (it.quantity * it.unit_price).quantize(Decimal("0.01"))
        items_payload.append({
            "description": it.description,
            "item_code": it.item_code or "",
            "quantity": str(it.quantity),
            "unit_price": str(it.unit_price),
            "discount_amount": str(it.discount_amount or Decimal("0.00")),
            "discount_rate": str(it.discount_rate) if it.discount_rate is not None else None,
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
        "invoice_date": invoice.invoice_date.isoformat() if hasattr(invoice.invoice_date, "isoformat") else str(invoice.invoice_date),
        "due_date": invoice.due_date.isoformat() if hasattr(invoice.due_date, "isoformat") else (str(invoice.due_date) if invoice.due_date else None),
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
            "taxable_amount": str(invoice.taxable_amount) if invoice.taxable_amount is not None else None,
            "tax_calculation_position": invoice.tax_calculation_position,
            "discount_amount": str(invoice.discount_amount),
            "discount_rate": str(invoice.discount_rate) if invoice.discount_rate is not None else None,
            "discount_type": invoice.discount_type,
            "shipping_amount": str(invoice.shipping_amount or Decimal("0.00")),
            "additional_charges": str(invoice.additional_charges or Decimal("0.00")),
            "total_amount": str(invoice.total_amount),
            "is_tax_inclusive": invoice.is_tax_inclusive,
            "tax_components": tax_components_payload,
        },
        "is_tax_inclusive": invoice.is_tax_inclusive,
        "tax_components": tax_components_payload,
        "line_items": items_payload,
        "notes": invoice.notes or "",
    }

    result = validate_invoice(validation_payload)

    try:
        from super_admin.models import PlatformSetting
        setting = PlatformSetting.get_settings()
        min_conf = float(setting.min_confidence_threshold)
        auto_flag = setting.auto_flag_anomalies
    except Exception:
        min_conf = 70.0
        auto_flag = True

    invoice.ai_confidence_score = Decimal(str(round(result.confidence_score, 2)))
    if auto_flag and (result.confidence_score < min_conf or result.anomalies_detected):
        invoice.ai_anomaly_detected = True
    else:
        invoice.ai_anomaly_detected = result.anomalies_detected
    invoice.save(update_fields=["ai_confidence_score", "ai_anomaly_detected", "updated_at"])

    return result


def check_invoice_company_access(user, invoice):
    """
    Enforces multi-company isolation:
    - If unauthenticated, raises NotAuthenticated (401).
    - If superuser or platform super admin, cross-company access allowed.
    - If non-superuser attempts to access another company's invoice, raises NotFound (404)
      to prevent resource discovery or enumeration.
    """
    if not user or not user.is_authenticated:
        raise NotAuthenticated("Authentication credentials were not provided.")
    if user.is_superuser or getattr(user, "is_super_admin", False):
        return
    user_company_id = getattr(user, "company_id", None)
    invoice_company_id = getattr(invoice, "company_id", None)
    if not user_company_id:
        if invoice.created_by_id != user.id or invoice_company_id is not None:
            raise NotFound("Invoice not found.")
        return
    if user_company_id != invoice_company_id:
        raise NotFound("Invoice not found.")


class InvoicePagination(PageNumberPagination):
    page_size = 10
    page_size_query_param = "page_size"
    max_page_size = 100


class InvoiceListCreateAPIView(generics.ListCreateAPIView):
    """
    API endpoint to list invoices or create a new invoice.
    GET /api/invoices/
    POST /api/invoices/

    Supports combined filters:
      - search: searches invoice_number, vendor name, company name, notes
      - status: exact status (e.g. PENDING_APPROVAL) or comma-separated list
      - vendor / vendor_name / vendor_id: filter by vendor ID or vendor name
      - date_from / date_to (or invoice_date_after / invoice_date_before)
      - min_amount / max_amount (or amount_min / amount_max)
      - anomaly: boolean filter (true / false / 1 / 0) for ai_anomaly_detected
      - ordering: sorting by invoice_date, total_amount, created_at, ai_confidence_score, etc.
      - company isolation: non-superusers can only access invoices belonging to their company
      - pagination: PageNumberPagination with page and page_size query parameters
    """
    queryset = Invoice.objects.select_related("company", "vendor", "created_by").prefetch_related("items").all()
    serializer_class = InvoiceSerializer
    pagination_class = InvoicePagination
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = []

    def get_queryset(self):
        queryset = super().get_queryset()
        user = getattr(self.request, "user", None)
        return apply_advanced_invoice_filters(queryset, user=user, params=self.request.query_params)

    def create(self, request, *args, **kwargs):
        if not can_user_create_or_edit_invoice(request.user):
            raise PermissionDenied("You do not have permission to create invoices.")
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        if not can_user_create_or_edit_invoice(self.request.user):
            raise PermissionDenied("You do not have permission to create invoices.")
        user = self.request.user
        company = getattr(user, "company", None) if not user.is_superuser else None
        if company:
            serializer.save(created_by=user, company=company)
        else:
            serializer.save(created_by=user)


class InvoiceListAPIView(generics.ListAPIView):
    """
    Dedicated List API endpoint for invoices with all combined filters.
    GET /api/invoices/
    """
    queryset = Invoice.objects.select_related("company", "vendor", "created_by").prefetch_related("items").all()
    serializer_class = InvoiceSerializer
    pagination_class = InvoicePagination
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = []

    def get_queryset(self):
        queryset = super().get_queryset()
        user = getattr(self.request, "user", None)
        return apply_advanced_invoice_filters(queryset, user=user, params=self.request.query_params)


class InvoiceDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    """
    API endpoint to view, update, partially update, or delete a particular invoice.
    GET /api/invoices/<id>/
    PUT /api/invoices/<id>/
    PATCH /api/invoices/<id>/
    DELETE /api/invoices/<id>/

    Enforces Company Isolation & Role Checks:
    - Cross-company access is blocked (raises 404 Not Found).
    - DELETE requires Administrator role (raises 403 Forbidden).
    - GET returns InvoiceReviewDetailSerializer containing items, allowed_actions,
      documents, comments, review_history, and ai_analysis.
    """
    permission_classes = [permissions.IsAuthenticated]
    lookup_field = "pk"

    def get_serializer_class(self):
        if self.request.method == "GET":
            return InvoiceReviewDetailSerializer
        return InvoiceSerializer

    def get_queryset(self):
        qs = Invoice.objects.select_related("company", "vendor", "created_by").prefetch_related(
            "items",
            "documents",
            "review_history__reviewed_by",
            "comments__user",
            "comments__replies__user",
        ).all()
        user = getattr(self.request, "user", None)
        if user and user.is_authenticated and not (user.is_superuser or getattr(user, "is_super_admin", False)):
            user_company_id = getattr(user, "company_id", None)
            if user_company_id:
                qs = qs.filter(company_id=user_company_id)
            else:
                qs = qs.filter(created_by=user)
        return qs

    def check_object_permissions(self, request, obj):
        super().check_object_permissions(request, obj)
        check_invoice_company_access(request.user, obj)

    def get_object(self):
        obj = super().get_object()
        check_invoice_company_access(self.request.user, obj)
        return obj

    def perform_update(self, serializer):
        check_invoice_company_access(self.request.user, serializer.instance)
        if not can_user_create_or_edit_invoice(self.request.user):
            raise PermissionDenied("You do not have permission to edit invoices.")
        serializer.save()

    def perform_destroy(self, instance):
        check_invoice_company_access(self.request.user, instance)
        if not can_user_delete_invoice(self.request.user):
            raise PermissionDenied("Only Administrators can delete invoices.")
        instance.delete()


class InvoiceItemListCreateAPIView(generics.ListCreateAPIView):
    """
    API endpoint to list items or add an item to an invoice.
    GET /api/invoices/<invoice_id>/items/ or GET /api/items/
    POST /api/invoices/<invoice_id>/items/ or POST /api/items/
    """
    serializer_class = InvoiceItemSerializer
    permission_classes = [permissions.IsAuthenticated]
    queryset = InvoiceItem.objects.select_related("invoice__company").all()
    filter_backends = [filters.SearchFilter]
    search_fields = ["description", "item_code"]

    def get_invoice(self):
        invoice_id = self.kwargs.get("invoice_id")
        if invoice_id:
            invoice = get_object_or_404(Invoice.objects.select_related("company"), pk=invoice_id)
            check_invoice_company_access(self.request.user, invoice)
            return invoice
        inv_query = self.request.query_params.get("invoice")
        if inv_query:
            invoice = get_object_or_404(Invoice.objects.select_related("company"), pk=inv_query)
            check_invoice_company_access(self.request.user, invoice)
            return invoice
        return None

    def get_queryset(self):
        invoice = self.get_invoice()
        if invoice:
            return InvoiceItem.objects.filter(invoice=invoice)
        queryset = super().get_queryset()
        user = getattr(self.request, "user", None)
        if user and user.is_authenticated and not user.is_superuser:
            user_company_id = getattr(user, "company_id", None)
            if user_company_id:
                queryset = queryset.filter(invoice__company_id=user_company_id)
        return queryset

    def create(self, request, *args, **kwargs):
        self.get_invoice()
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        if not can_user_correct_invoice(self.request.user):
            raise PermissionDenied("You do not have permission to add invoice line items.")
        invoice = self.get_invoice()
        if invoice:
            item = serializer.save(invoice=invoice)
        else:
            item = serializer.save()
            if item.invoice:
                check_invoice_company_access(self.request.user, item.invoice)
        recompute_invoice_totals(item.invoice)


class InvoiceItemDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    """
    API endpoint to view, update, partially update, or delete an invoice item.
    GET /api/invoices/<invoice_id>/items/<id>/ or GET /api/items/<id>/
    PUT /api/invoices/<invoice_id>/items/<id>/ or PUT /api/items/<id>/
    PATCH /api/invoices/<invoice_id>/items/<id>/ or PATCH /api/items/<id>/
    DELETE /api/invoices/<invoice_id>/items/<id>/ or DELETE /api/items/<id>/
    """
    serializer_class = InvoiceItemSerializer
    permission_classes = [permissions.IsAuthenticated]
    lookup_field = "pk"

    def get_invoice(self):
        invoice_id = self.kwargs.get("invoice_id")
        if invoice_id:
            invoice = get_object_or_404(Invoice.objects.select_related("company"), pk=invoice_id)
            check_invoice_company_access(self.request.user, invoice)
            return invoice
        return None

    def get_queryset(self):
        invoice = self.get_invoice()
        if invoice:
            return InvoiceItem.objects.filter(invoice=invoice)
        return InvoiceItem.objects.select_related("invoice__company").all()

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        self.get_invoice()

    def check_object_permissions(self, request, obj):
        super().check_object_permissions(request, obj)
        check_invoice_company_access(request.user, obj.invoice)

    def perform_update(self, serializer):
        check_invoice_company_access(self.request.user, serializer.instance.invoice)
        if not can_user_correct_invoice(self.request.user):
            raise PermissionDenied("You do not have permission to edit invoice line items.")
        item = serializer.save()
        recompute_invoice_totals(item.invoice)

    def perform_destroy(self, instance):
        check_invoice_company_access(self.request.user, instance.invoice)
        if not can_user_correct_invoice(self.request.user):
            raise PermissionDenied("You do not have permission to delete invoice line items.")
        invoice = instance.invoice
        instance.delete()
        recompute_invoice_totals(invoice)


class InvoiceReviewAPIView(APIView):
    """
    Dedicated Human Review API for an individual Invoice.

    GET /api/invoices/<id>/review/
      Retrieves full invoice review payload:
        - Invoice header fields, dates, financial breakdown
        - Line items
        - Attached document files (URLs, status, OCR text info)
        - AI audit telemetry (confidence score, anomalies detected, internal notes)
        - Permitted review actions (APPROVE, REJECT, REQUEST_CHANGES, MARK_PAID)

    POST /api/invoices/<id>/review/
      Applies human review decision:
        - action: "APPROVE", "REJECT", "REQUEST_CHANGES", "MARK_PAID"
        - notes: Optional feedback / audit remarks
        - rejection_reason: Reason if rejected
        - clear_anomalies: Boolean to clear AI anomaly flag upon human approval
        - Optional header overrides (subtotal, tax_amount, total_amount, invoice_number, invoice_date, due_date)
        - Optional items list for line-item corrections
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk, *args, **kwargs):
        invoice = get_object_or_404(
            Invoice.objects.select_related("company", "vendor", "created_by").prefetch_related("items", "documents"),
            pk=pk,
        )
        check_invoice_company_access(request.user, invoice)
        serializer = InvoiceReviewDetailSerializer(invoice, context={"request": request})
        data = serializer.data
        data["allowed_actions"] = get_allowed_actions(invoice, user=request.user)
        return Response(data, status=status.HTTP_200_OK)

    def post(self, request, pk, *args, **kwargs):
        invoice = get_object_or_404(
            Invoice.objects.select_related("company", "vendor", "created_by").prefetch_related("items", "documents"),
            pk=pk,
        )
        check_invoice_company_access(request.user, invoice)
        serializer = InvoiceReviewActionSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        action = data["action"].upper()
        if not can_user_review_action(request.user, action):
            raise PermissionDenied(f"You do not have permission to execute action '{action}' on invoices.")
        notes = data.get("notes", "").strip()
        rejection_reason = data.get("rejection_reason", "").strip()
        requested_changes = data.get("requested_changes", "").strip()
        payment_reference = data.get("payment_reference", "").strip()
        payment_method = data.get("payment_method", "").strip()
        clear_anomalies = data.get("clear_anomalies", False)

        # Strict workflow transitions mapping:
        # DRAFT            -> APPROVE, REJECT, REQUEST_CHANGES
        # PENDING_APPROVAL -> APPROVE, REJECT, REQUEST_CHANGES
        # REQUEST_CHANGES  -> SUBMIT_FOR_REVIEW
        # APPROVED         -> MARK_PAID
        WORKFLOW_TRANSITION_MAP = {
            Invoice.Status.DRAFT: {
                "SUBMIT_FOR_REVIEW": Invoice.Status.PENDING_APPROVAL,
                "APPROVE": Invoice.Status.APPROVED,
                "REJECT": Invoice.Status.REJECTED,
                "REQUEST_CHANGES": Invoice.Status.REQUEST_CHANGES,
            },
            Invoice.Status.PENDING_APPROVAL: {
                "APPROVE": Invoice.Status.APPROVED,
                "REJECT": Invoice.Status.REJECTED,
                "REQUEST_CHANGES": Invoice.Status.REQUEST_CHANGES,
            },
            Invoice.Status.REQUEST_CHANGES: {
                "SUBMIT_FOR_REVIEW": Invoice.Status.PENDING_APPROVAL,
            },
            Invoice.Status.CHANGES_REQUESTED: {
                "SUBMIT_FOR_REVIEW": Invoice.Status.PENDING_APPROVAL,
            },
            Invoice.Status.APPROVED: {
                "MARK_PAID": Invoice.Status.PAID,
            },
        }

        allowed_actions_list = get_allowed_actions(invoice, user=request.user)
        if action not in allowed_actions_list:
            if action == "MARK_PAID" and invoice.status != Invoice.Status.APPROVED:
                err_msg = "Only APPROVED invoices can be marked as paid."
            elif action == "SUBMIT_FOR_REVIEW" and invoice.status not in (Invoice.Status.REQUEST_CHANGES, Invoice.Status.CHANGES_REQUESTED):
                err_msg = "Only invoices with requested changes can be submitted for review."
            else:
                err_msg = f"Action '{action}' is not permitted for invoice with status '{invoice.status}'."

            return Response(
                {
                    "error": err_msg,
                    "current_status": invoice.status,
                    "allowed_actions": allowed_actions_list,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 1. Capture previous status before changing the invoice status
        previous_status = invoice.status

        # 2. Determine the new status from state machine transition
        new_status = WORKFLOW_TRANSITION_MAP[invoice.status][action]

        if action == "APPROVE":
            po_match = getattr(invoice, "po_match", None)
            if po_match and po_match.match_status == InvoicePOMatch.MatchStatus.MISMATCH and not po_match.is_overridden:
                override_flag = request.data.get("override_po_discrepancies", False)
                override_reason = (request.data.get("override_reason") or notes or "").strip()
                if not override_flag:
                    return Response(
                        {
                            "error": "Cannot approve invoice with unresolved Purchase Order discrepancies. An authorized override with reason is required.",
                            "po_match_status": po_match.match_status,
                            "discrepancies": po_match.discrepancies,
                            "allowed_actions": allowed_actions_list,
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if not can_user_override_po_discrepancies(request.user):
                    return Response(
                        {"error": "Unauthorized: Only Administrators and Finance Managers can override Purchase Order discrepancies."},
                        status=status.HTTP_403_FORBIDDEN,
                    )
                if not override_reason:
                    return Response(
                        {"error": "An override reason is required to approve an invoice with Purchase Order discrepancies."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                po_match.is_overridden = True
                po_match.override_reason = override_reason
                po_match.overridden_by = request.user if request.user.is_authenticated else None
                po_match.overridden_at = timezone.now()
                po_match.save(update_fields=["is_overridden", "override_reason", "overridden_by", "overridden_at"])

            if clear_anomalies or request.data.get("clear_anomalies") is None:
                invoice.ai_anomaly_detected = False
        elif action == "REJECT":
            if not rejection_reason and notes:
                rejection_reason = notes
            if not rejection_reason:
                return Response(
                    {"error": "Reason for rejection is required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        elif action == "REQUEST_CHANGES":
            if not requested_changes and notes:
                requested_changes = notes
            if not requested_changes:
                return Response(
                    {"error": "A clear explanation of the requested changes is required."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
        elif action == "SUBMIT_FOR_REVIEW":
            # Improve SUBMIT_FOR_REVIEW Validation:
            if not invoice.invoice_number or not invoice.invoice_number.strip():
                return Response(
                    {"error": "Invoice number cannot be empty when submitting for review."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if not invoice.invoice_date:
                return Response(
                    {"error": "Invoice date is required when submitting for review."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if invoice.due_date and invoice.invoice_date and invoice.due_date < invoice.invoice_date:
                return Response(
                    {"error": f"Due date ({invoice.due_date}) cannot be before invoice date ({invoice.invoice_date})."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            if invoice.total_amount <= Decimal("0.00"):
                return Response(
                    {"error": "Total amount must be greater than zero when submitting for review."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            # Revalidate using existing validation service to update confidence score and anomalies
            val_result = revalidate_invoice(invoice)

        invoice.status = new_status

        with transaction.atomic():
            changes_made = {}

            # Apply any optional header field corrections
            updatable_fields = [
                "invoice_number",
                "invoice_date",
                "due_date",
                "subtotal",
                "tax_amount",
                "discount_amount",
                "total_amount",
            ]
            for field in updatable_fields:
                if field in data and data[field] is not None:
                    old_val = getattr(invoice, field)
                    new_val = data[field]
                    if str(old_val) != str(new_val):
                        changes_made[field] = {
                            "from": str(old_val) if old_val is not None else None,
                            "to": str(new_val),
                        }
                    setattr(invoice, field, new_val)

            # Apply any line item replacements / corrections if sent
            items_payload = request.data.get("items")
            if isinstance(items_payload, list) and items_payload:
                changes_made["items_replaced"] = len(items_payload)
                invoice.items.all().delete()
                for item_dict in items_payload:
                    desc = str(item_dict.get("description", "Item")).strip()
                    code = str(item_dict.get("item_code", "")).strip()
                    qty = Decimal(str(item_dict.get("quantity", "1.00")))
                    price = Decimal(str(item_dict.get("unit_price", "0.00")))
                    rate = Decimal(str(item_dict.get("tax_rate", "0.00")))
                    t_amt = Decimal(str(item_dict.get("tax_amount", "0.00")))
                    t_price = Decimal(str(item_dict.get("total_price", "0.00")))

                    InvoiceItem.objects.create(
                        invoice=invoice,
                        description=desc,
                        item_code=code,
                        quantity=qty,
                        unit_price=price,
                        tax_rate=rate,
                        tax_amount=t_amt,
                        total_price=t_price,
                    )
                if "total_amount" not in data:
                    recompute_invoice_totals(invoice)

            if action == "MARK_PAID":
                if payment_reference:
                    changes_made["payment_reference"] = payment_reference
                if payment_method:
                    changes_made["payment_method"] = payment_method

            reviewer_user = request.user if getattr(request, "user", None) and request.user.is_authenticated else None
            user_name = reviewer_user.username if reviewer_user else "Reviewer"

            po_match_obj = getattr(invoice, "po_match", None)
            if action == "APPROVE" and po_match_obj and po_match_obj.is_overridden and request.data.get("override_po_discrepancies"):
                changes_made["po_discrepancy_override"] = {
                    "overridden_by": user_name,
                    "reason": po_match_obj.override_reason,
                    "po_number": po_match_obj.purchase_order.po_number if po_match_obj.purchase_order else None,
                }

            # Record reviewer audit trail in notes
            timestamp = timezone.now().strftime("%Y-%m-%d %H:%M:%S UTC")
            audit_entry = f"[{timestamp}] {action} by {user_name}"
            if notes:
                audit_entry += f" | Note: {notes}"
            if action == "APPROVE" and po_match_obj and po_match_obj.is_overridden and request.data.get("override_po_discrepancies"):
                audit_entry += f" | PO Discrepancies Overridden (Reason: {po_match_obj.override_reason})"
            if rejection_reason and action == "REJECT":
                audit_entry += f" | Reason: {rejection_reason}"
            if requested_changes and action in ("REQUEST_CHANGES", "CHANGES_REQUESTED"):
                audit_entry += f" | Requested Changes: {requested_changes}"
            if action == "MARK_PAID":
                if payment_reference:
                    audit_entry += f" | Payment Ref: {payment_reference}"
                if payment_method:
                    audit_entry += f" | Payment Method: {payment_method}"

            if invoice.notes:
                invoice.notes = f"{invoice.notes}\n{audit_entry}"
            else:
                invoice.notes = audit_entry

            invoice.save()

            # 3. Create the history record after determining the new status
            history_record = InvoiceReviewHistory.objects.create(
                invoice=invoice,
                reviewed_by=reviewer_user,
                action=action,
                previous_status=previous_status,
                new_status=new_status,
                notes=notes,
                rejection_reason=rejection_reason,
                requested_changes=requested_changes,
                changes=changes_made,
                changes_made=changes_made,
            )

            # 4. Dispatch notification to relevant roles / users
            notify_invoice_event(
                event_type=action,
                invoice=invoice,
                actor=reviewer_user,
                notes=notes,
                remarks=requested_changes or notes,
                reason=rejection_reason,
                previous_status=previous_status,
                new_status=new_status,
            )

        response_serializer = InvoiceReviewDetailSerializer(invoice, context={"request": request})
        return Response(
            {
                "message": f"Invoice #{invoice.invoice_number} successfully reviewed with action '{action}'.",
                "action": action,
                "previous_status": previous_status,
                "new_status": new_status,
                "history_id": history_record.id,
                "allowed_actions": get_allowed_actions(invoice),
                "invoice": response_serializer.data,
            },
            status=status.HTTP_200_OK,
        )


class InvoiceReviewQueueAPIView(generics.ListAPIView):
    """
    API endpoint to list invoices requiring human review.
    GET /api/invoices/review/
    Defaults to invoices with status PENDING_APPROVAL, DRAFT, or with AI anomaly flagged.
    Query parameters:
      - status: Filter by specific status (e.g. PENDING_APPROVAL, DRAFT)
      - anomalies_only: 'true' / '1' to filter only invoices with flagged anomalies
      - vendor: Filter by vendor ID
      - company: Filter by company ID
    """
    serializer_class = InvoiceReviewDetailSerializer
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["invoice_number", "vendor__name", "company__name"]
    ordering_fields = ["invoice_date", "total_amount", "created_at", "ai_confidence_score"]
    ordering = ["-created_at"]

    def get_queryset(self):
        user = getattr(self.request, "user", None)
        if not user or not user.is_authenticated:
            return Invoice.objects.none()

        queryset = Invoice.objects.select_related("company", "vendor", "created_by").prefetch_related("items", "documents")
        if not user.is_superuser:
            user_company_id = getattr(user, "company_id", None)
            if user_company_id:
                queryset = queryset.filter(company_id=user_company_id)
            else:
                queryset = queryset.filter(created_by=user)
        else:
            company_id = self.request.query_params.get("company")
            if company_id:
                queryset = queryset.filter(company_id=company_id)
        
        status_param = self.request.query_params.get("status")
        if status_param:
            queryset = queryset.filter(status=status_param)
        else:
            queryset = queryset.filter(
                models.Q(
                    status__in=[
                        Invoice.Status.PENDING_APPROVAL,
                        Invoice.Status.DRAFT,
                        Invoice.Status.REQUEST_CHANGES,
                        Invoice.Status.CHANGES_REQUESTED,
                    ]
                )
                | models.Q(ai_anomaly_detected=True)
            )

        anomalies_only = str(self.request.query_params.get("anomalies_only", "")).lower() in ("true", "1", "yes")
        if anomalies_only:
            queryset = queryset.filter(ai_anomaly_detected=True)

        vendor_id = self.request.query_params.get("vendor")
        if vendor_id:
            queryset = queryset.filter(vendor_id=vendor_id)

        return queryset


class InvoiceCorrectionAPIView(APIView):
    """
    Invoice Correction API.
    POST /api/invoices/<id>/correct/
    PATCH /api/invoices/<id>/correct/
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk, *args, **kwargs):
        invoice = get_object_or_404(
            Invoice.objects.select_related("company", "vendor", "created_by").prefetch_related("documents"),
            pk=pk,
        )
        check_invoice_company_access(request.user, invoice)
        if not can_user_correct_invoice(request.user):
            raise PermissionDenied("You do not have permission to correct invoices.")

        # 1. Restrict Correction to REQUEST_CHANGES and DRAFT
        allowed_correction_statuses = [
            Invoice.Status.REQUEST_CHANGES,
            Invoice.Status.CHANGES_REQUESTED,
            Invoice.Status.DRAFT,
        ]
        if invoice.status not in allowed_correction_statuses:
            return Response(
                {
                    "error": f"Invoice correction is only allowed for invoices in 'REQUEST_CHANGES' or 'DRAFT' status.",
                    "current_status": invoice.status,
                    "allowed_statuses": ["REQUEST_CHANGES", "DRAFT"],
                },
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = InvoiceCorrectionSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        data = serializer.validated_data
        previous_status = invoice.status
        reviewer_user = request.user if getattr(request, "user", None) and request.user.is_authenticated else None

        field_changes = {}
        items_added = []
        items_updated = []
        items_removed = []

        totals_before = {
            "subtotal": str(invoice.subtotal),
            "tax_amount": str(invoice.tax_amount),
            "discount_amount": str(invoice.discount_amount),
            "total_amount": str(invoice.total_amount),
        }

        with transaction.atomic():
            # 2. Invoice fields: Only update fields that are actually provided
            header_fields = [
                "invoice_number",
                "invoice_date",
                "due_date",
                "currency",
                "subtotal",
                "discount_amount",
                "discount_rate",
                "discount_type",
                "taxable_amount",
                "tax_calculation_position",
                "shipping_amount",
                "additional_charges",
                "notes",
            ]
            for field in header_fields:
                if field in data and data[field] is not None:
                    old_val = getattr(invoice, field)
                    new_val = data[field]
                    if str(old_val) != str(new_val):
                        field_changes[field] = {
                            "from": str(old_val) if old_val is not None else None,
                            "to": str(new_val),
                        }
                    setattr(invoice, field, new_val)

            if "vendor_id" in data and data["vendor_id"] is not None:
                from vendors.models import Vendor
                new_vendor = get_object_or_404(Vendor, pk=data["vendor_id"])
                if invoice.vendor != new_vendor:
                    field_changes["vendor"] = {
                        "from": invoice.vendor.name if invoice.vendor else None,
                        "to": new_vendor.name,
                    }
                    invoice.vendor = new_vendor

            invoice.save()

            # 3. Support Removing an Invoice Item: {"remove_item_ids": [12, 15]}
            remove_item_ids = data.get("remove_item_ids", [])
            if remove_item_ids:
                to_delete = invoice.items.filter(id__in=remove_item_ids)
                for itm in to_delete:
                    items_removed.append({
                        "id": itm.id,
                        "description": itm.description,
                        "quantity": str(itm.quantity),
                        "unit_price": str(itm.unit_price),
                        "total_price": str(itm.total_price),
                    })
                to_delete.delete()

            # 4. Invoice Item Correction & Support Adding a New Invoice Item (without ID)
            items_payload = data.get("items")
            if items_payload is not None:
                for item_dict in items_payload:
                    item_id = item_dict.get("id")
                    if item_id:
                        # Existing item update
                        item_obj = invoice.items.filter(id=item_id).first()
                        if not item_obj:
                            return Response(
                                {"error": f"Invoice item #{item_id} does not exist on this invoice."},
                                status=status.HTTP_400_BAD_REQUEST,
                            )
                        item_snapshot = {
                            "id": item_obj.id,
                            "description": item_obj.description,
                            "quantity": str(item_obj.quantity),
                            "unit_price": str(item_obj.unit_price),
                            "discount_amount": str(item_obj.discount_amount),
                            "tax_rate": str(item_obj.tax_rate),
                            "tax_amount": str(item_obj.tax_amount),
                            "total_price": str(item_obj.total_price),
                        }

                        if "description" in item_dict and item_dict["description"] is not None:
                            item_obj.description = item_dict["description"]
                        if "item_code" in item_dict and item_dict["item_code"] is not None:
                            item_obj.item_code = item_dict["item_code"]
                        if "quantity" in item_dict and item_dict["quantity"] is not None:
                            item_obj.quantity = item_dict["quantity"]
                        if "unit_price" in item_dict and item_dict["unit_price"] is not None:
                            item_obj.unit_price = item_dict["unit_price"]
                        if "discount_amount" in item_dict and item_dict["discount_amount"] is not None:
                            item_obj.discount_amount = item_dict["discount_amount"]
                        if "discount_rate" in item_dict and item_dict["discount_rate"] is not None:
                            item_obj.discount_rate = item_dict["discount_rate"]
                        if "tax_rate" in item_dict and item_dict["tax_rate"] is not None:
                            item_obj.tax_rate = item_dict["tax_rate"]

                        # Recalculate Invoice Item Totals (do not trust client)
                        qty = Decimal(str(item_obj.quantity))
                        u_price = Decimal(str(item_obj.unit_price))
                        rate = Decimal(str(item_obj.tax_rate or Decimal("0.00")))
                        base = (qty * u_price).quantize(Decimal("0.01"))
                        disc = Decimal(str(item_obj.discount_amount or Decimal("0.00")))
                        if disc == Decimal("0.00") and item_obj.discount_rate and item_obj.discount_rate > Decimal("0.00"):
                            disc = (base * (Decimal(str(item_obj.discount_rate)) / Decimal("100.00"))).quantize(Decimal("0.01"))
                            item_obj.discount_amount = disc
                        taxable_base = max(base - disc, Decimal("0.00"))

                        if rate > Decimal("0.00"):
                            tax_amount = (taxable_base * (rate / Decimal("100.00"))).quantize(Decimal("0.01"))
                        elif "tax_amount" in item_dict and item_dict["tax_amount"] is not None:
                            tax_amount = Decimal(str(item_dict["tax_amount"])).quantize(Decimal("0.01"))
                        else:
                            tax_amount = Decimal("0.00")

                        item_obj.tax_amount = tax_amount
                        item_obj.total_price = taxable_base + tax_amount
                        item_obj.save()

                        items_updated.append({
                            "id": item_obj.id,
                            "before": item_snapshot,
                            "after": {
                                "description": item_obj.description,
                                "quantity": str(item_obj.quantity),
                                "unit_price": str(item_obj.unit_price),
                                "discount_amount": str(item_obj.discount_amount),
                                "tax_rate": str(item_obj.tax_rate),
                                "tax_amount": str(item_obj.tax_amount),
                                "total_price": str(item_obj.total_price),
                            },
                        })
                    else:
                        # Adding a new invoice item without ID
                        qty = Decimal(str(item_dict.get("quantity", "1.00")))
                        u_price = Decimal(str(item_dict.get("unit_price", "0.00")))
                        rate = Decimal(str(item_dict.get("tax_rate", "0.00")))
                        disc = Decimal(str(item_dict.get("discount_amount", "0.00")))
                        disc_rate = Decimal(str(item_dict.get("discount_rate"))) if item_dict.get("discount_rate") is not None else None
                        base = (qty * u_price).quantize(Decimal("0.01"))
                        if disc == Decimal("0.00") and disc_rate and disc_rate > Decimal("0.00"):
                            disc = (base * (disc_rate / Decimal("100.00"))).quantize(Decimal("0.01"))
                        taxable_base = max(base - disc, Decimal("0.00"))

                        if rate > Decimal("0.00"):
                            tax_amount = (taxable_base * (rate / Decimal("100.00"))).quantize(Decimal("0.01"))
                        elif "tax_amount" in item_dict and item_dict["tax_amount"] is not None:
                            tax_amount = Decimal(str(item_dict["tax_amount"])).quantize(Decimal("0.01"))
                        else:
                            tax_amount = Decimal("0.00")
                        tot_price = taxable_base + tax_amount

                        new_item = InvoiceItem.objects.create(
                            invoice=invoice,
                            description=item_dict.get("description", "Item"),
                            item_code=item_dict.get("item_code", ""),
                            quantity=qty,
                            unit_price=u_price,
                            discount_amount=disc,
                            discount_rate=disc_rate,
                            tax_rate=rate,
                            tax_amount=tax_amount,
                            total_price=tot_price,
                        )
                        items_added.append({
                            "id": new_item.id,
                            "description": new_item.description,
                            "quantity": str(new_item.quantity),
                            "unit_price": str(new_item.unit_price),
                            "discount_amount": str(new_item.discount_amount),
                            "tax_rate": str(new_item.tax_rate),
                            "tax_amount": str(new_item.tax_amount),
                            "total_price": str(new_item.total_price),
                        })

            # 5. Handle Tax Lines & Recalculate Invoice Totals
            tax_lines_payload = data.get("tax_lines")
            if tax_lines_payload is not None:
                from .models import InvoiceTaxLine
                invoice.tax_lines.all().delete()
                for tl_dict in tax_lines_payload:
                    tl_rate = Decimal(str(tl_dict["tax_rate"])) if tl_dict.get("tax_rate") is not None else None
                    tl_taxable = Decimal(str(tl_dict["taxable_amount"])) if tl_dict.get("taxable_amount") is not None else None
                    tl_amt = Decimal(str(tl_dict.get("tax_amount") or "0.00"))
                    tl_calc = Decimal(str(tl_dict["calculated_amount"])) if tl_dict.get("calculated_amount") is not None else None
                    InvoiceTaxLine.objects.create(
                        invoice=invoice,
                        tax_type=tl_dict.get("tax_type", "OTHER"),
                        name=tl_dict.get("name") or tl_dict.get("tax_type", "Tax"),
                        tax_rate=tl_rate,
                        taxable_amount=tl_taxable,
                        tax_amount=tl_amt,
                        calculated_amount=tl_calc,
                        source="USER_CORRECTED",
                        is_inclusive=bool(tl_dict.get("is_inclusive", invoice.is_tax_inclusive)),
                    )

            if "is_tax_inclusive" in data and data["is_tax_inclusive"] is not None:
                invoice.is_tax_inclusive = data["is_tax_inclusive"]

            # If user explicitly updated subtotal via invoice-level adjustments and did not submit items
            if "subtotal" in data and data["subtotal"] is not None and not items_payload:
                invoice.subtotal = Decimal(str(data["subtotal"])).quantize(Decimal("0.01"))

            # Authoritative server-side financial recalculation
            recompute_invoice_totals(invoice)

            # 6. Revalidate After Correction (Call existing validation service, update AI metrics, preserve raw OCR & doc AI data)
            val_result = revalidate_invoice(invoice)

            # 7. Submit Corrected Invoice & Improved SUBMIT_FOR_REVIEW Validation
            submit_for_review = data.get("submit_for_review", False)
            new_status = invoice.status
            action_label = "CORRECTION"

            if submit_for_review:
                if not invoice.invoice_number or not invoice.invoice_number.strip():
                    return Response(
                        {"error": "Invoice number cannot be empty when submitting for review."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if not invoice.invoice_date:
                    return Response(
                        {"error": "Invoice date is required when submitting for review."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if invoice.due_date and invoice.invoice_date and invoice.due_date < invoice.invoice_date:
                    return Response(
                        {"error": f"Due date ({invoice.due_date}) cannot be before invoice date ({invoice.invoice_date})."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if invoice.total_amount <= Decimal("0.00"):
                    return Response(
                        {"error": "Total amount must be greater than zero when submitting for review."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )


                new_status = Invoice.Status.PENDING_APPROVAL
                invoice.status = new_status
                invoice.save(update_fields=["status", "updated_at"])
                action_label = "SUBMIT_FOR_REVIEW"

            # 8. Create Correction History: changes = models.JSONField
            changes_dict = {
                "fields_updated": field_changes,
                "items_added": items_added,
                "items_updated": items_updated,
                "items_removed": items_removed,
                "totals_before": totals_before,
                "totals_after": {
                    "subtotal": str(invoice.subtotal),
                    "discount_amount": str(invoice.discount_amount),
                    "taxable_amount": str(invoice.taxable_amount) if invoice.taxable_amount is not None else None,
                    "tax_amount": str(invoice.tax_amount),
                    "total_amount": str(invoice.total_amount),
                },
                "validation_after_correction": {
                    "status": val_result.status,
                    "confidence_score": float(val_result.confidence_score),
                    "anomalies_detected": val_result.anomalies_detected,
                    "anomalies_count": len(val_result.anomalies),
                },
            }

            correction_notes = data.get("correction_notes", "").strip()
            history_record = InvoiceReviewHistory.objects.create(
                invoice=invoice,
                reviewed_by=reviewer_user,
                action=action_label,
                previous_status=previous_status,
                new_status=new_status,
                notes=correction_notes,
                changes=changes_dict,
                changes_made=changes_dict,
            )

            # Dispatch notification
            if submit_for_review:
                notify_invoice_event(
                    InvoiceNotification.Event.SUBMIT_FOR_REVIEW,
                    invoice,
                    actor=reviewer_user,
                    previous_status=previous_status,
                    new_status=new_status,
                )
            else:
                notify_invoice_event(
                    InvoiceNotification.Event.CORRECTION,
                    invoice,
                    actor=reviewer_user,
                    notes=correction_notes,
                    previous_status=previous_status,
                    new_status=new_status,
                )

        detail_serializer = InvoiceReviewDetailSerializer(invoice, context={"request": request})
        return Response(
            {
                "message": (
                    f"Invoice #{invoice.invoice_number} corrected and submitted for review."
                    if submit_for_review
                    else f"Invoice #{invoice.invoice_number} corrections saved successfully."
                ),
                "action": action_label,
                "previous_status": previous_status,
                "new_status": new_status,
                "history_id": history_record.id,
                "allowed_actions": get_allowed_actions(invoice),
                "changes": changes_dict,
                "validation_summary": {
                    "status": val_result.status,
                    "confidence_score": round(val_result.confidence_score, 2),
                    "anomalies_detected": val_result.anomalies_detected,
                    "anomalies": [a.to_dict() for a in val_result.anomalies],
                    "warnings": val_result.warnings,
                    "checks_passed": val_result.checks_passed,
                },
                "invoice": detail_serializer.data,
            },
            status=status.HTTP_200_OK,
        )

    def patch(self, request, pk, *args, **kwargs):
        return self.post(request, pk, *args, **kwargs)


class InvoiceCommentListCreateAPIView(generics.ListCreateAPIView):
    """
    GET  /api/invoices/<id>/comments/ - Get comments (requires auth, enforces company isolation)
    POST /api/invoices/<id>/comments/ - Add comment (requires auth, enforces company isolation)
    Does NOT modify the invoice.
    """
    serializer_class = InvoiceCommentSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_invoice(self):
        inv_id = self.kwargs.get("id") or self.kwargs.get("invoice_id") or self.kwargs.get("pk")
        invoice = get_object_or_404(Invoice.objects.select_related("company"), pk=inv_id)
        if not self.request.user or not self.request.user.is_authenticated:
            raise NotAuthenticated("Authentication is required to view or participate in invoice comments.")
        check_invoice_company_access(self.request.user, invoice)
        return invoice

    def get_queryset(self):
        invoice = self.get_invoice()
        queryset = (
            InvoiceComment.objects.filter(invoice=invoice)
            .select_related("user", "parent", "resolved_by")
            .prefetch_related("replies__user", "replies__mentioned_users", "mentioned_users", "history__user")
        )

        root_only = self.request.query_params.get("root_only", "true").lower() in ("true", "1", "yes")
        if root_only:
            queryset = queryset.filter(parent__isnull=True)

        resolved_param = self.request.query_params.get("resolved")
        if resolved_param is not None:
            resolved_bool = resolved_param.lower() in ("true", "1", "yes")
            queryset = queryset.filter(resolved=resolved_bool)

        return queryset

    def perform_create(self, serializer):
        invoice = self.get_invoice()
        parent = serializer.validated_data.get("parent")
        if parent and parent.invoice_id != invoice.id:
            raise ValidationError({"parent": "Parent comment must belong to the same invoice."})

        comment = serializer.save(invoice=invoice, user=self.request.user)

        # Audit comment history
        action_type = InvoiceCommentHistory.Action.REPLIED if parent else InvoiceCommentHistory.Action.CREATED
        note = f"Reply added to comment #{parent.id}." if parent else "Top-level comment created."
        InvoiceCommentHistory.objects.create(
            comment=comment,
            user=self.request.user,
            action=action_type,
            note=note,
        )
        if parent:
            InvoiceCommentHistory.objects.create(
                comment=parent,
                user=self.request.user,
                action=InvoiceCommentHistory.Action.REPLIED,
                note=f"Reply #{comment.id} posted by {self.request.user.username}.",
            )

        # Dispatch notification
        notify_invoice_event(
            InvoiceNotification.Event.COMMENT,
            invoice,
            actor=self.request.user,
            comment=comment,
        )


class InvoiceCommentReplyAPIView(APIView):
    """
    POST /api/invoices/comments/<id>/reply/
    Replies to a specific comment. Enforces authentication and company isolation.
    Does NOT modify the invoice.
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk=None, id=None, *args, **kwargs):
        comment_id = pk or id or kwargs.get("id") or kwargs.get("pk")
        parent_comment = get_object_or_404(
            InvoiceComment.objects.select_related("invoice__company"),
            pk=comment_id,
        )
        invoice = parent_comment.invoice
        check_invoice_company_access(request.user, invoice)

        message = request.data.get("message", "").strip()
        if not message:
            return Response(
                {"message": ["This field is required and cannot be blank."]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        reply = InvoiceComment.objects.create(
            invoice=invoice,
            parent=parent_comment,
            user=request.user,
            message=message,
        )
        link_comment_mentions(reply)

        # Log history
        InvoiceCommentHistory.objects.create(
            comment=reply,
            user=request.user,
            action=InvoiceCommentHistory.Action.CREATED,
            note=f"Reply to comment #{parent_comment.id}.",
        )
        InvoiceCommentHistory.objects.create(
            comment=parent_comment,
            user=request.user,
            action=InvoiceCommentHistory.Action.REPLIED,
            note=f"Reply #{reply.id} posted by {request.user.username}.",
        )

        # Dispatch notification
        notify_invoice_event(
            InvoiceNotification.Event.COMMENT,
            invoice,
            actor=request.user,
            comment=reply,
        )

        serializer = InvoiceCommentSerializer(reply, context={"request": request})
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class InvoiceCommentResolveAPIView(APIView):
    """
    PATCH /api/invoices/comments/<id>/resolve/
    Marks comment as resolved. Records user and timestamp.
    Enforces authentication and company isolation.
    Does NOT modify the invoice.
    """
    permission_classes = [permissions.IsAuthenticated]

    def patch(self, request, pk=None, id=None, *args, **kwargs):
        comment_id = pk or id or kwargs.get("id") or kwargs.get("pk")
        comment = get_object_or_404(
            InvoiceComment.objects.select_related("invoice__company"),
            pk=comment_id,
        )
        check_invoice_company_access(request.user, comment.invoice)

        comment.resolved = True
        comment.resolved_by = request.user
        comment.resolved_at = timezone.now()
        comment.save(update_fields=["resolved", "resolved_by", "resolved_at", "updated_at"])

        note = request.data.get("note", "").strip()
        history_note = f"Resolved by {request.user.username}."
        if note:
            history_note += f" Note: {note}"
        InvoiceCommentHistory.objects.create(
            comment=comment,
            user=request.user,
            action=InvoiceCommentHistory.Action.RESOLVED,
            note=history_note,
        )

        serializer = InvoiceCommentSerializer(comment, context={"request": request})
        return Response(
            {
                "message": f"Comment #{comment.id} successfully marked as resolved.",
                "comment": serializer.data,
            },
            status=status.HTTP_200_OK,
        )

    def post(self, request, *args, **kwargs):
        return self.patch(request, *args, **kwargs)


class InvoiceCommentUnresolveAPIView(APIView):
    """
    PATCH /api/invoices/comments/<id>/unresolve/
    Reopens a resolved comment thread.
    Enforces authentication and company isolation.
    Does NOT modify the invoice.
    """
    permission_classes = [permissions.IsAuthenticated]

    def patch(self, request, pk=None, id=None, *args, **kwargs):
        comment_id = pk or id or kwargs.get("id") or kwargs.get("pk")
        comment = get_object_or_404(
            InvoiceComment.objects.select_related("invoice__company"),
            pk=comment_id,
        )
        check_invoice_company_access(request.user, comment.invoice)

        comment.resolved = False
        comment.resolved_by = None
        comment.resolved_at = None
        comment.save(update_fields=["resolved", "resolved_by", "resolved_at", "updated_at"])

        note = request.data.get("note", "").strip()
        history_note = f"Reopened by {request.user.username}."
        if note:
            history_note += f" Note: {note}"
        InvoiceCommentHistory.objects.create(
            comment=comment,
            user=request.user,
            action=InvoiceCommentHistory.Action.UNRESOLVED,
            note=history_note,
        )

        serializer = InvoiceCommentSerializer(comment, context={"request": request})
        return Response(
            {
                "message": f"Comment #{comment.id} successfully reopened.",
                "comment": serializer.data,
            },
            status=status.HTTP_200_OK,
        )

    def post(self, request, *args, **kwargs):
        return self.patch(request, *args, **kwargs)


class InvoiceCommentDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    """
    Invoice Comment Detail API.
    GET    /api/invoices/<invoice_id>/comments/<int:pk>/ - Retrieve comment details.
    PATCH  /api/invoices/<invoice_id>/comments/<int:pk>/ - Update message or resolve comment.
    DELETE /api/invoices/<invoice_id>/comments/<int:pk>/ - Remove comment.
    """
    serializer_class = InvoiceCommentSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        inv_id = self.kwargs.get("id") or self.kwargs.get("invoice_id")
        return (
            InvoiceComment.objects.filter(invoice_id=inv_id)
            .select_related("user", "parent", "resolved_by")
            .prefetch_related("replies__user", "replies__mentioned_users", "mentioned_users", "history__user")
        )

    def perform_update(self, serializer):
        comment = self.get_object()
        if comment.user != self.request.user and not self.request.user.is_superuser:
            raise PermissionDenied("You can only edit your own comments.")
        comment = serializer.save()
        InvoiceCommentHistory.objects.create(
            comment=comment,
            user=self.request.user,
            action=InvoiceCommentHistory.Action.EDITED,
            note=f"Comment edited by {self.request.user.username}.",
        )

    def perform_destroy(self, instance):
        from accounts.models import User
        user = self.request.user
        if instance.user != user and getattr(user, "role", "") != User.Role.ADMIN and not user.is_superuser:
            raise PermissionDenied("You do not have permission to delete this comment.")
        instance.delete()


class InvoiceNotificationListAPIView(generics.ListAPIView):
    """
    GET /api/invoices/notifications/
    Returns list of notifications for the authenticated user.
    Query parameters:
      - unread: 'true' / '1' to return only unread notifications
      - read: 'true' / 'false'
      - event: Filter by event type (e.g. REQUEST_CHANGES, APPROVED)
      - invoice: Filter by invoice ID
    """
    serializer_class = InvoiceNotificationSerializer
    permission_classes = [permissions.IsAuthenticated]
    filter_backends = [filters.SearchFilter, filters.OrderingFilter]
    search_fields = ["title", "message", "invoice__invoice_number", "actor__username"]
    ordering_fields = ["created_at", "read"]
    ordering = ["-created_at"]

    def get_queryset(self):
        user = self.request.user
        queryset = InvoiceNotification.objects.filter(user=user).select_related("invoice", "actor", "comment")

        unread_param = self.request.query_params.get("unread")
        if unread_param is not None:
            is_unread = unread_param.lower() in ("true", "1", "yes")
            queryset = queryset.filter(read=(not is_unread))

        read_param = self.request.query_params.get("read")
        if read_param is not None:
            is_read = read_param.lower() in ("true", "1", "yes")
            queryset = queryset.filter(read=is_read)

        event_param = self.request.query_params.get("event")
        if event_param:
            queryset = queryset.filter(event=event_param.upper())

        invoice_id = self.request.query_params.get("invoice")
        if invoice_id:
            queryset = queryset.filter(invoice_id=invoice_id)

        return queryset


class InvoiceNotificationMarkReadAPIView(APIView):
    """
    PATCH /api/invoices/notifications/<id>/read/
    Marks a single notification as read.
    """
    permission_classes = [permissions.IsAuthenticated]

    def patch(self, request, pk=None, id=None, *args, **kwargs):
        notif_id = pk or id or kwargs.get("id") or kwargs.get("pk")
        notification = get_object_or_404(
            InvoiceNotification.objects.select_related("invoice", "actor"),
            pk=notif_id,
            user=request.user,
        )
        notification.mark_as_read()
        serializer = InvoiceNotificationSerializer(notification, context={"request": request})
        return Response(
            {
                "message": f"Notification #{notification.id} marked as read.",
                "notification": serializer.data,
            },
            status=status.HTTP_200_OK,
        )

    def post(self, request, *args, **kwargs):
        return self.patch(request, *args, **kwargs)


class InvoiceNotificationMarkAllReadAPIView(APIView):
    """
    PATCH /api/invoices/notifications/read-all/
    POST  /api/invoices/notifications/read-all/
    Marks all unread notifications for the authenticated user as read.
    """
    permission_classes = [permissions.IsAuthenticated]

    def patch(self, request, *args, **kwargs):
        now = timezone.now()
        updated_count = InvoiceNotification.objects.filter(
            user=request.user,
            read=False,
        ).update(read=True, read_at=now)

        return Response(
            {
                "message": "All notifications marked as read.",
                "marked_count": updated_count,
            },
            status=status.HTTP_200_OK,
        )

    def post(self, request, *args, **kwargs):
        return self.patch(request, *args, **kwargs)


class UserNotificationPreferenceAPIView(APIView):
    """
    GET   /api/invoices/notification-preferences/
    PATCH /api/invoices/notification-preferences/
    Retrieves or updates notification delivery preferences for the authenticated user.
    Strictly isolated: users can ONLY access and modify their own preferences.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, *args, **kwargs):
        prefs = UserNotificationPreference.get_or_create_for_user(request.user)
        serializer = UserNotificationPreferenceSerializer(prefs, context={"request": request})
        return Response(serializer.data, status=status.HTTP_200_OK)

    def patch(self, request, *args, **kwargs):
        prefs = UserNotificationPreference.get_or_create_for_user(request.user)
        serializer = UserNotificationPreferenceSerializer(
            prefs,
            data=request.data,
            partial=True,
            context={"request": request},
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(
            {
                "message": "Notification preferences updated successfully.",
                "preferences": serializer.data,
            },
            status=status.HTTP_200_OK,
        )

    def put(self, request, *args, **kwargs):
        return self.patch(request, *args, **kwargs)


def _parse_safe_date(val):
    """Utility to parse date string in ISO or standard format."""
    if not val:
        return None
    val_str = str(val).strip()
    try:
        return datetime.strptime(val_str[:10], "%Y-%m-%d").date()
    except Exception:
        pass
    try:
        from .invoice_validator import parse_date
        return parse_date(val_str)
    except Exception:
        return None


class InvoiceDashboardAnalyticsAPIView(APIView):
    """
    GET /api/invoices/dashboard/analytics/

    Provides high-performance, management-level invoice analytics aggregated in SQL:
    1. Summary (total invoices, total amount, pending approval, paid, overdue)
    2. Status distribution (project-defined status counts)
    3. Monthly trend (invoice count & total amount per month)
    4. AI insights (avg confidence, anomalies, validation passed/warning/failed)
    5. Vendor spending (top vendors by total amount)
    6. Recent invoices (latest invoices in pipeline)
    7. Overdue metrics (count & amount for invoices past due date)
    8. Strict multi-company isolation: restricted to request.user.company
    9. Multi-currency safe: aggregates grouped by currency, primary company currency reported cleanly
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, *args, **kwargs):
        user = request.user
        today = timezone.now().date()

        # 1. Company Isolation
        # Every analytics query MUST be restricted to: request.user.company
        user_company_id = getattr(user, "company_id", None)
        base_qs = Invoice.objects.all()
        if user_company_id:
            base_qs = base_qs.filter(company_id=user_company_id)
        elif not (user.is_superuser or getattr(user, "is_super_admin", False)):
            base_qs = base_qs.filter(created_by=user)
        else:
            company_param = request.query_params.get("company")
            if company_param:
                base_qs = base_qs.filter(company_id=company_param)

        # Determine primary/company working currency
        company_obj = getattr(user, "company", None)
        default_currency = get_working_currency(user=user, company=company_obj)
        primary_currency = default_currency

        # 2. Date Filtering
        period = request.query_params.get("period", "30d").lower().strip()
        date_from_str = request.query_params.get("date_from")
        date_to_str = request.query_params.get("date_to")

        start_date = None
        end_date = None

        if date_from_str:
            start_date = _parse_safe_date(date_from_str)
        if date_to_str:
            end_date = _parse_safe_date(date_to_str)

        trend_months_count = 6
        if not start_date and not end_date:
            if period == "7d":
                start_date = today - timedelta(days=7)
                trend_months_count = 2
            elif period == "30d":
                start_date = today - timedelta(days=30)
                trend_months_count = 3
            elif period == "3m":
                start_date = today - timedelta(days=90)
                trend_months_count = 3
            elif period == "6m":
                start_date = today - timedelta(days=180)
                trend_months_count = 6
            elif period == "12m":
                start_date = today - timedelta(days=365)
                trend_months_count = 12
            elif period in ("this_year", "ytd", "1y"):
                start_date = date(today.year, 1, 1)
                trend_months_count = max(today.month, 3)
            elif period == "all":
                start_date = None
                trend_months_count = 12
            else:
                start_date = today - timedelta(days=30)
                period = "30d"
                trend_months_count = 3

        filtered_qs = base_qs
        if start_date:
            filtered_qs = filtered_qs.filter(invoice_date__gte=start_date)
        if end_date:
            filtered_qs = filtered_qs.filter(invoice_date__lte=end_date)

        # 3. Currency breakdown & multi-currency conversion
        currency_breakdown = list(
            filtered_qs.values("currency")
            .annotate(
                total_amount=models.Sum("total_amount"),
                count=models.Count("id")
            )
            .order_by("-total_amount")
        )
        for cb in currency_breakdown:
            c_code = (cb.get("currency") or primary_currency).upper()
            cb["currency"] = c_code
            cb["invoice_count"] = cb["count"]
            cb["total_amount"] = float(cb["total_amount"] or 0)
            cb["converted_amount"] = convert_currency(cb["total_amount"], c_code, primary_currency)
            cb["base_currency"] = primary_currency

        # Query all invoices in the filtered range to accurately convert each to primary_currency
        invoices_list = list(
            filtered_qs.values(
                "id", "currency", "total_amount", "status", "due_date", "invoice_date",
                "vendor_id", "vendor__name", "ai_anomaly_detected", "ai_confidence_score"
            )
        )

        total_invoices = len(invoices_list)
        total_converted_amount = 0.0
        paid_count = 0
        paid_converted_amount = 0.0
        pending_count = 0
        pending_converted_amount = 0.0
        overdue_count = 0
        overdue_converted_amount = 0.0

        status_counts = {s_code: 0 for s_code, _ in Invoice.Status.choices}
        status_converted_amounts = {s_code: 0.0 for s_code, _ in Invoice.Status.choices}
        status_original_amounts = {s_code: 0.0 for s_code, _ in Invoice.Status.choices}
        status_currencies = {}
        status_has_conversions = {s_code: False for s_code, _ in Invoice.Status.choices}

        vendor_spend_map = {}

        for inv in invoices_list:
            raw_amt = float(inv["total_amount"] or 0.0)
            inv_curr = (inv.get("currency") or primary_currency).upper()
            conv_amt = convert_currency(raw_amt, inv_curr, primary_currency)
            inv_status = inv.get("status")
            due_dt = inv.get("due_date")

            total_converted_amount += conv_amt

            if inv_status == Invoice.Status.PAID:
                paid_count += 1
                paid_converted_amount += conv_amt
            elif inv_status == Invoice.Status.PENDING_APPROVAL:
                pending_count += 1
                pending_converted_amount += conv_amt

            is_overdue = bool(due_dt and due_dt < today and inv_status not in [Invoice.Status.PAID, Invoice.Status.REJECTED])
            if is_overdue:
                overdue_count += 1
                overdue_converted_amount += conv_amt

            if inv_status in status_counts:
                status_counts[inv_status] += 1
                status_converted_amounts[inv_status] += conv_amt
                status_original_amounts[inv_status] += raw_amt

                if inv_curr != primary_currency:
                    status_has_conversions[inv_status] = True

                if inv_status not in status_currencies:
                    status_currencies[inv_status] = inv_curr
                elif status_currencies[inv_status] != inv_curr:
                    status_currencies[inv_status] = primary_currency

            v_id = inv.get("vendor_id")
            v_name = inv.get("vendor__name") or "Unknown Vendor"
            if v_id:
                if v_id not in vendor_spend_map:
                    vendor_spend_map[v_id] = {
                        "vendor_id": v_id,
                        "vendor_name": v_name,
                        "invoice_count": 0,
                        "total_amount": 0.0,
                        "currency": primary_currency,
                    }
                vendor_spend_map[v_id]["invoice_count"] += 1
                vendor_spend_map[v_id]["total_amount"] += conv_amt

        outstanding_converted_amount = max(0.0, total_converted_amount - paid_converted_amount)

        STATUS_COLOR_MAP = {
            Invoice.Status.DRAFT: "#94a3b8",
            Invoice.Status.PROCESSING: "#0ea5e9",
            Invoice.Status.PENDING_APPROVAL: "#f59e0b",
            Invoice.Status.APPROVED: "#6366f1",
            Invoice.Status.PAID: "#10b981",
            Invoice.Status.REJECTED: "#ef4444",
            Invoice.Status.REQUEST_CHANGES: "#ec4899",
            Invoice.Status.CHANGES_REQUESTED: "#d946ef",
        }
        status_distribution = []
        for s_code, s_label in Invoice.Status.choices:
            s_conv = round(status_converted_amounts.get(s_code, 0.0), 2)
            s_orig = round(status_original_amounts.get(s_code, 0.0), 2)
            has_conv = status_has_conversions.get(s_code, False)
            status_distribution.append({
                "status": s_code,
                "label": str(s_label),
                "count": status_counts.get(s_code, 0),
                "amount": s_conv,
                "currency": primary_currency,
                "original_amount": s_orig,
                "original_currency": status_currencies.get(s_code, primary_currency),
                "has_conversion": has_conv,
                "color": STATUS_COLOR_MAP.get(s_code, "#64748b"),
            })

        # 6. Monthly Trend (Converted to primary currency)
        from dateutil.relativedelta import relativedelta

        if start_date:
            trend_start = start_date.replace(day=1)
        elif period == "all":
            earliest_inv = base_qs.order_by("invoice_date").first()
            if earliest_inv and earliest_inv.invoice_date:
                trend_start = earliest_inv.invoice_date.replace(day=1)
            else:
                trend_start = (today.replace(day=1) - relativedelta(months=5))
        else:
            trend_months = max(trend_months_count, 6)
            trend_start = (today.replace(day=1) - relativedelta(months=trend_months - 1))

        if end_date:
            trend_end = end_date.replace(day=1)
        else:
            trend_end = today.replace(day=1)

        if trend_start > trend_end:
            trend_start = trend_end

        trend_qs = base_qs.filter(
            invoice_date__gte=start_date if start_date else trend_start,
            invoice_date__lte=end_date if end_date else today
        ).values("invoice_date", "total_amount", "currency")

        monthly_map = {}
        for r in trend_qs:
            inv_d = r.get("invoice_date")
            if not inv_d:
                continue
            month_key = inv_d.strftime("%Y-%m")
            raw_val = float(r.get("total_amount") or 0.0)
            curr = (r.get("currency") or primary_currency).upper()
            conv_val = convert_currency(raw_val, curr, primary_currency)

            if month_key not in monthly_map:
                monthly_map[month_key] = {"count": 0, "amount": 0.0}
            monthly_map[month_key]["count"] += 1
            monthly_map[month_key]["amount"] += conv_val

        monthly_trend = []
        cur_cursor = trend_start
        while cur_cursor <= trend_end:
            key = cur_cursor.strftime("%Y-%m")
            label = cur_cursor.strftime("%b %Y")
            data = monthly_map.get(key, {"count": 0, "amount": 0.0})
            monthly_trend.append({
                "month": key,
                "label": label,
                "invoice_count": data["count"],
                "total_amount": round(data["amount"], 2),
            })
            cur_cursor += relativedelta(months=1)

        # 7. AI Insights
        ai_agg = filtered_qs.aggregate(
            avg_confidence=models.Avg("ai_confidence_score"),
            anomalies_detected=models.Count("id", filter=models.Q(ai_anomaly_detected=True)),
            validation_passed=models.Count(
                "id",
                filter=models.Q(ai_anomaly_detected=False) & (models.Q(ai_confidence_score__gte=70) | models.Q(ai_confidence_score__isnull=True)),
            ),
            validation_warnings=models.Count(
                "id",
                filter=models.Q(ai_anomaly_detected=True) | (models.Q(ai_confidence_score__lt=70) & models.Q(ai_confidence_score__gte=50)),
            ),
            validation_failed=models.Count(
                "id",
                filter=models.Q(ai_confidence_score__lt=50) | models.Q(status=Invoice.Status.REJECTED),
            ),
        )

        avg_conf = ai_agg.get("avg_confidence")
        conf_val = round(float(avg_conf), 1) if avg_conf is not None else 0.0
        ai_insights = {
            "average_ai_confidence": conf_val,
            "average_confidence": conf_val,
            "anomalies_detected": ai_agg.get("anomalies_detected") or 0,
            "validation_passed": ai_agg.get("validation_passed") or 0,
            "validation_warnings": ai_agg.get("validation_warnings") or 0,
            "validation_failed": ai_agg.get("validation_failed") or 0,
        }

        # 8. Vendor Spending (Top 10 Converted to primary currency)
        top_vendors = sorted(
            vendor_spend_map.values(),
            key=lambda x: x["total_amount"],
            reverse=True
        )[:10]
        for v in top_vendors:
            v["total_amount"] = round(v["total_amount"], 2)

        # 9. Recent Invoices (Latest 10)
        recent_qs = filtered_qs.select_related("vendor").order_by("-invoice_date", "-created_at")[:10]
        recent_invoices = [
            {
                "id": inv.id,
                "invoice_number": inv.invoice_number,
                "vendor": inv.vendor.name if inv.vendor else "Unknown Vendor",
                "vendor_name": inv.vendor.name if inv.vendor else "Unknown Vendor",
                "vendor_id": inv.vendor_id,
                "amount": float(inv.total_amount),
                "currency": inv.currency,
                "converted_amount": convert_currency(inv.total_amount, inv.currency, primary_currency),
                "is_converted": (inv.currency or "").upper() != primary_currency.upper(),
                "base_currency": primary_currency,
                "status": inv.status,
                "status_display": inv.get_status_display(),
                "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
                "due_date": inv.due_date.isoformat() if inv.due_date else None,
                "is_overdue": bool(inv.due_date and inv.due_date < today and inv.status not in (Invoice.Status.PAID, Invoice.Status.REJECTED)),
                "ai_anomaly_detected": inv.ai_anomaly_detected,
                "ai_confidence_score": float(inv.ai_confidence_score) if inv.ai_confidence_score is not None else None,
                "detail_url": f"/invoices/{inv.id}/",
            }
            for inv in recent_qs
        ]

        # 10. Overdue summary & details
        overdue_invoices_qs = (
            filtered_qs.filter(
                due_date__isnull=False,
                due_date__lt=today
            )
            .exclude(status__in=[Invoice.Status.PAID, Invoice.Status.REJECTED])
            .select_related("vendor")
            .order_by("due_date")[:10]
        )
        overdue_items = [
            {
                "id": inv.id,
                "invoice_number": inv.invoice_number,
                "vendor": inv.vendor.name if inv.vendor else "Unknown Vendor",
                "vendor_name": inv.vendor.name if inv.vendor else "Unknown Vendor",
                "vendor_id": inv.vendor_id,
                "amount": float(inv.total_amount),
                "currency": inv.currency,
                "converted_amount": convert_currency(inv.total_amount, inv.currency, primary_currency),
                "is_converted": (inv.currency or "").upper() != primary_currency.upper(),
                "base_currency": primary_currency,
                "status": inv.status,
                "status_display": inv.get_status_display(),
                "due_date": inv.due_date.isoformat() if inv.due_date else None,
                "days_overdue": (today - inv.due_date).days if inv.due_date else 0,
                "detail_url": f"/invoices/{inv.id}/",
            }
            for inv in overdue_invoices_qs
        ]
        overdue_data = {
            "count": overdue_count,
            "amount": round(overdue_converted_amount, 2),
            "overdue_count": overdue_count,
            "overdue_amount": round(overdue_converted_amount, 2),
            "currency": primary_currency,
            "invoices": overdue_items,
            "items": overdue_items,
        }


        return Response(
            {
                "company": {
                    "id": user_company_id,
                    "name": getattr(company_obj, "name", "My Company") if company_obj else "Company",
                    "default_currency": default_currency,
                },
                "period": period,
                "date_from": start_date.isoformat() if start_date else None,
                "date_to": end_date.isoformat() if end_date else today.isoformat(),
                "currency": primary_currency,
                "has_multi_currency": len(currency_breakdown) > 1,
                "currency_breakdown": currency_breakdown,
                "summary": {
                    "total_invoices": total_invoices,
                    "total_amount": round(total_converted_amount, 2),
                    "currency": primary_currency,
                    "pending_approval": {
                        "count": pending_count,
                        "amount": round(pending_converted_amount, 2),
                    },
                    "paid": {
                        "count": paid_count,
                        "amount": round(paid_converted_amount, 2),
                    },
                    "outstanding": {
                        "amount": round(outstanding_converted_amount, 2),
                    },
                    "overdue": {
                        "count": overdue_count,
                        "amount": round(overdue_converted_amount, 2),
                    },
                },
                "status_distribution": status_distribution,
                "monthly_trend": monthly_trend,
                "ai_insights": ai_insights,
                "top_vendors": top_vendors,
                "vendor_spending": top_vendors,
                "recent_invoices": recent_invoices,
                "overdue": overdue_data,
            },
            status=status.HTTP_200_OK,
        )


# ==============================================================================
# STEP 30 — REPORTS & EXPORT APIS
# ==============================================================================
from django.http import HttpResponse
from .reports_service import (
    parse_safe_date,
    get_reporting_base_queryset,
    get_invoice_summary_report,
    get_invoice_status_report,
    get_vendor_spending_report,
    get_tax_report,
    get_payment_report,
    get_overdue_report,
    get_ai_processing_report,
    get_full_report_overview,
)
from .reports_exporter import (
    export_report_csv,
    export_report_excel,
    export_report_pdf,
)


class InvoiceReportsOverviewAPIView(APIView):
    """
    GET /api/reports/overview/
    Returns full reporting dashboard data including summary, statuses, vendors,
    taxes, payments, overdue invoices, and AI telemetry, with company isolation.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, *args, **kwargs):
        d_from = parse_safe_date(request.query_params.get("date_from"))
        d_to = parse_safe_date(request.query_params.get("date_to"))
        overview = get_full_report_overview(request.user, date_from=d_from, date_to=d_to)
        return Response(overview, status=status.HTTP_200_OK)


class InvoiceSummaryReportAPIView(APIView):
    """
    GET /api/reports/invoices/
    GET /api/reports/summary/
    Returns invoice summary metrics and status distributions.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, *args, **kwargs):
        d_from = parse_safe_date(request.query_params.get("date_from"))
        d_to = parse_safe_date(request.query_params.get("date_to"))
        summary = get_invoice_summary_report(request.user, date_from=d_from, date_to=d_to, extra_filters=request.query_params)
        status_rep = get_invoice_status_report(request.user, date_from=d_from, date_to=d_to, extra_filters=request.query_params)
        return Response(
            {
                "summary": summary,
                "status_breakdown": status_rep,
                "date_from": d_from.isoformat() if d_from else None,
                "date_to": d_to.isoformat() if d_to else None,
            },
            status=status.HTTP_200_OK,
        )


class VendorSpendingReportAPIView(APIView):
    """
    GET /api/reports/vendors/
    Returns vendor spending report sorted by total spend descending.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, *args, **kwargs):
        d_from = parse_safe_date(request.query_params.get("date_from"))
        d_to = parse_safe_date(request.query_params.get("date_to"))
        vendors = get_vendor_spending_report(request.user, date_from=d_from, date_to=d_to, extra_filters=request.query_params)
        return Response(
            {
                "vendors": vendors,
                "count": len(vendors),
                "date_from": d_from.isoformat() if d_from else None,
                "date_to": d_to.isoformat() if d_to else None,
            },
            status=status.HTTP_200_OK,
        )


class PaymentReportAPIView(APIView):
    """
    GET /api/reports/payments/
    Returns paid vs unpaid invoices, totals, and averages.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, *args, **kwargs):
        d_from = parse_safe_date(request.query_params.get("date_from"))
        d_to = parse_safe_date(request.query_params.get("date_to"))
        payments = get_payment_report(request.user, date_from=d_from, date_to=d_to, extra_filters=request.query_params)
        return Response(payments, status=status.HTTP_200_OK)


class OverdueReportAPIView(APIView):
    """
    GET /api/reports/overdue/
    Returns overdue invoices with days overdue and status.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, *args, **kwargs):
        d_from = parse_safe_date(request.query_params.get("date_from"))
        d_to = parse_safe_date(request.query_params.get("date_to"))
        overdue = get_overdue_report(request.user, date_from=d_from, date_to=d_to, extra_filters=request.query_params)
        return Response(
            {
                "overdue_invoices": overdue,
                "count": len(overdue),
                "date_from": d_from.isoformat() if d_from else None,
                "date_to": d_to.isoformat() if d_to else None,
            },
            status=status.HTTP_200_OK,
        )


class TaxReportAPIView(APIView):
    """
    GET /api/reports/tax/
    Returns header tax summaries and item-level tax rate breakdowns.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, *args, **kwargs):
        d_from = parse_safe_date(request.query_params.get("date_from"))
        d_to = parse_safe_date(request.query_params.get("date_to"))
        tax_data = get_tax_report(request.user, date_from=d_from, date_to=d_to, extra_filters=request.query_params)
        return Response(tax_data, status=status.HTTP_200_OK)


class AIProcessingReportAPIView(APIView):
    """
    GET /api/reports/ai/
    Returns AI confidence, anomaly flags, and pipeline health telemetry.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, *args, **kwargs):
        d_from = parse_safe_date(request.query_params.get("date_from"))
        d_to = parse_safe_date(request.query_params.get("date_to"))
        ai_data = get_ai_processing_report(request.user, date_from=d_from, date_to=d_to, extra_filters=request.query_params)
        return Response(ai_data, status=status.HTTP_200_OK)


class ReportExportAPIView(APIView):
    """
    GET /api/reports/export/
    GET /api/reports/<report_type>/export/

    Exports reports securely in CSV, Excel (.xlsx), or PDF format.
    Params:
      - report_type: invoices | vendors | payments | overdue | tax (default: invoices)
      - format: csv | xlsx | pdf (default: csv)
      - date_from: YYYY-MM-DD
      - date_to: YYYY-MM-DD
    """
    permission_classes = [permissions.IsAuthenticated]

    def perform_content_negotiation(self, request, force=False):
        # Prevent DRF from interpreting ?format=csv|xlsx|pdf as renderer negotiation format
        from rest_framework import renderers
        return (renderers.JSONRenderer(), "application/json")

    def get(self, request, report_type=None, *args, **kwargs):
        user = request.user
        role = getattr(user, "role", None)
        if role == User.Role.VIEWER and not user.is_superuser:
            raise PermissionDenied("Viewers do not have permission to export reports.")

        company = getattr(user, "company", None)
        company_name = getattr(company, "name", "AI Invoice Assistant") if company else "AI Invoice Assistant"

        rpt_type = (report_type or request.query_params.get("report_type") or "invoices").lower().strip()
        export_fmt = (request.query_params.get("format") or "csv").lower().strip()

        if rpt_type not in ("invoices", "vendors", "payments", "overdue", "tax"):
            return Response(
                {"error": f"Invalid report_type '{rpt_type}'. Supported: invoices, vendors, payments, overdue, tax."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if export_fmt not in ("csv", "xlsx", "pdf"):
            return Response(
                {"error": f"Invalid format '{export_fmt}'. Supported: csv, xlsx, pdf."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        d_from = parse_safe_date(request.query_params.get("date_from"))
        d_to = parse_safe_date(request.query_params.get("date_to"))

        # Fetch underlying data based on report type
        if rpt_type in ("invoices", "payments"):
            qs = get_reporting_base_queryset(user, company, d_from, d_to, extra_filters=request.query_params)
            data = list(qs)
        elif rpt_type == "vendors":
            data = get_vendor_spending_report(user, company, d_from, d_to, extra_filters=request.query_params)
        elif rpt_type == "overdue":
            data = get_overdue_report(user, company, d_from, d_to, extra_filters=request.query_params)
        elif rpt_type == "tax":
            data = get_tax_report(user, company, d_from, d_to, extra_filters=request.query_params)
        else:
            data = []

        now_str = timezone.now().strftime("%Y-%m-%d %H:%M UTC")
        meta = {
            "company_name": company_name,
            "date_from": d_from.isoformat() if d_from else "All Time",
            "date_to": d_to.isoformat() if d_to else timezone.now().date().isoformat(),
            "generated_at": now_str,
        }

        # Date range slug for filename
        slug_from = d_from.isoformat() if d_from else "all"
        slug_to = d_to.isoformat() if d_to else timezone.now().date().isoformat()
        base_filename = f"{rpt_type}_report_{slug_from}_to_{slug_to}"

        if export_fmt == "csv":
            file_bytes = export_report_csv(rpt_type, data, meta)
            content_type = "text/csv; charset=utf-8"
            filename = f"{base_filename}.csv"
        elif export_fmt == "xlsx":
            file_bytes = export_report_excel(rpt_type, data, meta)
            content_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            filename = f"{base_filename}.xlsx"
        elif export_fmt == "pdf":
            file_bytes = export_report_pdf(rpt_type, data, meta)
            content_type = "application/pdf"
            filename = f"{base_filename}.pdf"

        response = HttpResponse(file_bytes, content_type=content_type)
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response["Cache-Control"] = "no-cache, no-store, must-revalidate"
        return response


class InvoiceExportExcelAPIView(APIView):
    """
    GET /api/invoices/<pk>/export/excel/
    GET /invoices/<pk>/export/excel/

    Exports an individual invoice as a beautifully styled, human data-entered Excel workbook.
    """
    permission_classes = [permissions.IsAuthenticated]

    def perform_content_negotiation(self, request, force=False):
        from rest_framework import renderers
        return (renderers.JSONRenderer(), "application/json")

    def get(self, request, pk, *args, **kwargs):
        user = request.user
        company = getattr(user, "company", None)
        prefetch_args = ["items", "tax_lines", "review_history__reviewed_by", "documents"]

        if user.is_superuser:
            invoice = get_object_or_404(
                Invoice.objects.select_related("vendor", "company", "created_by").prefetch_related(*prefetch_args),
                pk=pk
            )
        elif company:
            invoice = get_object_or_404(
                Invoice.objects.filter(company=company).select_related("vendor", "company", "created_by").prefetch_related(*prefetch_args),
                pk=pk
            )
        else:
            invoice = get_object_or_404(
                Invoice.objects.filter(created_by=user).select_related("vendor", "company", "created_by").prefetch_related(*prefetch_args),
                pk=pk
            )

        from invoices.reports_exporter import export_invoice_excel

        excel_bytes = export_invoice_excel(invoice)
        safe_inv_num = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in str(invoice.invoice_number))
        filename = f"Invoice_{safe_inv_num}_{invoice.currency}_{invoice.invoice_date or 'draft'}.xlsx"

        response = HttpResponse(
            excel_bytes,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        response["Content-Disposition"] = f'attachment; filename="{filename}"'
        response["Cache-Control"] = "no-cache, no-store, must-revalidate"
        return response


class SavedInvoiceFilterListCreateAPIView(generics.ListCreateAPIView):
    """
    API endpoint for listing and saving invoice filter configurations.
    GET /api/invoices/saved-filters/
    POST /api/invoices/saved-filters/
    """
    serializer_class = SavedInvoiceFilterSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        qs = SavedInvoiceFilter.objects.filter(user=user)
        user_company_id = getattr(user, "company_id", None)
        if user_company_id:
            qs = qs.filter(company_id=user_company_id)
        return qs.order_by("-is_default", "name")

    def perform_create(self, serializer):
        user = self.request.user
        company = getattr(user, "company", None)
        if not company:
            from companies.models import Company
            company = Company.objects.first()

        is_default = serializer.validated_data.get("is_default", False)
        if is_default:
            SavedInvoiceFilter.objects.filter(user=user, is_default=True).update(is_default=False)

        serializer.save(user=user, company=company)


class SavedInvoiceFilterDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    """
    API endpoint for retrieving, updating, or deleting a saved filter.
    GET /api/invoices/saved-filters/<id>/
    PUT /api/invoices/saved-filters/<id>/
    PATCH /api/invoices/saved-filters/<id>/
    DELETE /api/invoices/saved-filters/<id>/
    """
    serializer_class = SavedInvoiceFilterSerializer
    permission_classes = [permissions.IsAuthenticated]
    lookup_field = "pk"

    def get_queryset(self):
        user = self.request.user
        qs = SavedInvoiceFilter.objects.filter(user=user)
        user_company_id = getattr(user, "company_id", None)
        if user_company_id:
            qs = qs.filter(company_id=user_company_id)
        return qs

    def perform_update(self, serializer):
        is_default = serializer.validated_data.get("is_default", False)
        if is_default:
            SavedInvoiceFilter.objects.filter(user=self.request.user, is_default=True).exclude(pk=self.get_object().pk).update(is_default=False)
        serializer.save()


# ---------------------------------------------------------------------------
# Purchase Order & PO–Invoice 3-Way Matching API Views
# ---------------------------------------------------------------------------

from .po_service import (
    po_matching_service,
    extract_po_data_from_ocr_text,
    save_or_update_purchase_order,
    apply_debug_delay,
)


class InvoicePOAssociationAPIView(APIView):
    """
    API endpoint for associating a Purchase Order with an invoice or disassociating it.
    POST /api/invoices/<pk>/po/
    DELETE /api/invoices/<pk>/po/
    """
    permission_classes = [permissions.IsAuthenticated]

    def _get_invoice(self, pk, user):
        invoice = get_object_or_404(Invoice, pk=pk)
        if not user.is_superuser and invoice.company_id != getattr(user, "company_id", None):
            raise PermissionDenied("You do not have permission to access invoices for this company.")
        return invoice

    def post(self, request, pk):
        invoice = self._get_invoice(pk, request.user)
        po_id = request.data.get("po_id")
        document_id = request.data.get("document_id")
        po_data_payload = request.data.get("po_data")
        uploaded_file = request.FILES.get("file")

        if isinstance(po_data_payload, str):
            import json
            try:
                po_data_payload = json.loads(po_data_payload)
            except Exception:
                pass

        # Stage 1: Purchase Order document upload and processing start
        apply_debug_delay("Purchase Order document upload and processing start...")

        po = None

        if po_id:
            # Associate existing PO
            po = get_object_or_404(PurchaseOrder, pk=po_id)
            if po.company_id != invoice.company_id:
                raise PermissionDenied("Cross-company Purchase Order association is prohibited.")
        elif uploaded_file:
            from documents.models import InvoiceDocument
            from documents.views import process_document_text_extraction
            ext = uploaded_file.name.split(".")[-1].upper() if "." in uploaded_file.name else "PDF"
            doc = InvoiceDocument.objects.create(
                invoice=invoice,
                document_type=InvoiceDocument.DocumentType.PURCHASE_ORDER,
                uploaded_by=request.user,
                file=uploaded_file,
                file_name=uploaded_file.name,
                file_type=ext,
                file_size=uploaded_file.size,
                status=InvoiceDocument.ProcessingStatus.PROCESSING,
            )
            # Stage 2: OCR extraction completed and AI extraction started
            apply_debug_delay("OCR extraction completed and AI extraction started...")
            try:
                process_document_text_extraction(doc)
                doc.refresh_from_db()
            except Exception as ocr_err:
                logger.warning(f"Error during OCR extraction for PO doc {doc.id}: {ocr_err}")

            ocr_text = doc.ocr_extracted_text or ""
            extracted_schema = extract_po_data_from_ocr_text(ocr_text)
            po = save_or_update_purchase_order(
                company=invoice.company,
                po_data=extracted_schema,
                document=doc,
                user=request.user,
                vendor=None,
            )
        elif document_id:
            from documents.models import InvoiceDocument
            from invoices.permissions import check_document_company_access
            doc = get_object_or_404(InvoiceDocument, pk=document_id)
            check_document_company_access(request.user, doc)

            # Stage 2: OCR extraction completed and AI extraction started
            apply_debug_delay("OCR extraction completed and AI extraction started...")

            ocr_text = doc.ocr_extracted_text or ""
            extracted_schema = extract_po_data_from_ocr_text(ocr_text)
            po = save_or_update_purchase_order(
                company=invoice.company,
                po_data=extracted_schema,
                document=doc,
                user=request.user,
                vendor=None,
            )
        elif po_data_payload and isinstance(po_data_payload, dict):
            # Stage 2: Extraction from payload
            apply_debug_delay("OCR extraction completed and AI extraction started...")
            po = save_or_update_purchase_order(
                company=invoice.company,
                po_data=po_data_payload,
                user=request.user,
                vendor=None,
            )
        else:
            return Response(
                {"error": "Please provide either po_id, document_id, file upload, or po_data payload."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Stage 3: AI extraction completed and PO-Invoice matching started
        apply_debug_delay("AI extraction completed and PO–Invoice matching started...")

        # Execute 3-Way Matching (Stages 4, 5, 6 inside)
        match_result = po_matching_service.match_invoice_to_po(invoice, po, apply_delays=True)

        return Response(
            {
                "message": "Purchase order associated and matched successfully.",
                "purchase_order": PurchaseOrderSerializer(po).data,
                "po_match": InvoicePOMatchSerializer(match_result).data,
            },
            status=status.HTTP_200_OK,
        )

    def delete(self, request, pk):
        invoice = self._get_invoice(pk, request.user)
        match_obj = getattr(invoice, "po_match", None)
        if match_obj:
            match_obj.delete()
            return Response(
                {"message": "Purchase order disassociated from invoice successfully."},
                status=status.HTTP_200_OK,
            )
        return Response(
            {"message": "No purchase order was associated with this invoice."},
            status=status.HTTP_200_OK,
        )


class InvoicePOMatchRerunAPIView(APIView):
    """
    Reruns the 3-Way matching engine for an invoice and its associated Purchase Order.
    POST /api/invoices/<pk>/po/match/
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        invoice = get_object_or_404(Invoice, pk=pk)
        if not request.user.is_superuser and invoice.company_id != getattr(request.user, "company_id", None):
            raise PermissionDenied("You do not have permission to access invoices for this company.")

        match_obj = getattr(invoice, "po_match", None)
        if not match_obj or not match_obj.purchase_order:
            return Response(
                {"error": "Invoice does not have an associated Purchase Order to match."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        updated_match = po_matching_service.match_invoice_to_po(
            invoice, match_obj.purchase_order, apply_delays=True
        )

        return Response(
            {
                "message": "Matching rerun completed.",
                "po_match": InvoicePOMatchSerializer(updated_match).data,
            },
            status=status.HTTP_200_OK,
        )


class InvoicePOOverrideAPIView(APIView):
    """
    Authorized override of PO discrepancies by ADMIN or FINANCE_MANAGER.
    POST /api/invoices/<pk>/po/override/
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        invoice = get_object_or_404(Invoice, pk=pk)
        if not request.user.is_superuser and invoice.company_id != getattr(request.user, "company_id", None):
            raise PermissionDenied("You do not have permission to access invoices for this company.")

        if not can_user_override_po_discrepancies(request.user):
            return Response(
                {"error": "Unauthorized: Only Administrators and Finance Managers can override Purchase Order discrepancies."},
                status=status.HTTP_403_FORBIDDEN,
            )

        match_obj = getattr(invoice, "po_match", None)
        if not match_obj:
            return Response(
                {"error": "Invoice does not have a Purchase Order match to override."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        reason = (request.data.get("override_reason") or request.data.get("reason") or "").strip()
        if not reason:
            return Response(
                {"error": "A valid reason is required to override Purchase Order discrepancies."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        match_obj.is_overridden = True
        match_obj.override_reason = reason
        match_obj.overridden_by = request.user
        match_obj.overridden_at = timezone.now()
        match_obj.save(update_fields=["is_overridden", "override_reason", "overridden_by", "overridden_at"])

        # Record in review history audit
        InvoiceReviewHistory.objects.create(
            invoice=invoice,
            reviewed_by=request.user,
            action="OVERRIDE_PO_DISCREPANCIES",
            previous_status=invoice.status,
            new_status=invoice.status,
            notes=f"PO discrepancies overridden: {reason}",
            changes_made={
                "po_discrepancy_override": {
                    "overridden_by": request.user.username,
                    "reason": reason,
                    "po_number": match_obj.purchase_order.po_number if match_obj.purchase_order else None,
                    "discrepancies_count": len(match_obj.discrepancies or []),
                }
            },
        )

        return Response(
            {
                "message": "Purchase order discrepancies overridden successfully.",
                "po_match": InvoicePOMatchSerializer(match_obj).data,
            },
            status=status.HTTP_200_OK,
        )


class PurchaseOrderListCreateAPIView(generics.ListCreateAPIView):
    """
    List and create Purchase Orders for the user's company.
    GET /api/purchase-orders/
    POST /api/purchase-orders/
    """
    serializer_class = PurchaseOrderSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        qs = PurchaseOrder.objects.all()
        if not user.is_superuser:
            company_id = getattr(user, "company_id", None)
            if company_id:
                qs = qs.filter(company_id=company_id)
            else:
                return qs.none()

        vendor_id = self.request.query_params.get("vendor")
        if vendor_id:
            qs = qs.filter(vendor_id=vendor_id)

        po_number = self.request.query_params.get("po_number")
        if po_number:
            qs = qs.filter(po_number__icontains=po_number)

        status_param = self.request.query_params.get("status")
        if status_param:
            qs = qs.filter(status=status_param)

        return qs.order_by("-po_date", "-id")

    def perform_create(self, serializer):
        user = self.request.user
        company = getattr(user, "company", None)
        if not company:
            from companies.models import Company
            company = Company.objects.first()
        serializer.save(company=company, created_by=user)


class PurchaseOrderDetailAPIView(generics.RetrieveUpdateDestroyAPIView):
    """
    Retrieve, update, or delete a Purchase Order.
    GET /api/purchase-orders/<pk>/
    PUT /api/purchase-orders/<pk>/
    PATCH /api/purchase-orders/<pk>/
    DELETE /api/purchase-orders/<pk>/
    """
    serializer_class = PurchaseOrderSerializer
    permission_classes = [permissions.IsAuthenticated]
    lookup_field = "pk"

    def get_queryset(self):
        user = self.request.user
        qs = PurchaseOrder.objects.all()
        if not user.is_superuser:
            company_id = getattr(user, "company_id", None)
            if company_id:
                qs = qs.filter(company_id=company_id)
            else:
                return qs.none()
        return qs
