from decimal import Decimal, InvalidOperation
from django.conf import settings
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db.models import Q
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from companies.models import Company
from vendors.models import Vendor
from invoices.models import Invoice, SavedInvoiceFilter
from invoices.filters import apply_advanced_invoice_filters
from documents.models import InvoiceDocument
from accounts.models import User

def login_view(request):
    if request.user.is_authenticated:
        if request.user.is_super_admin and not request.session.get("is_impersonating"):
            return redirect("super_admin:dashboard")
        return redirect("dashboard")

    next_url = request.GET.get("next") or request.POST.get("next") or ""

    if request.method == "POST":
        username = request.POST.get("username", "").strip()
        password = request.POST.get("password", "")
        remember_me = request.POST.get("remember_me")

        if not username or not password:
            messages.error(request, "Please enter both username and password.")
            return render(request, "accounts/login.html", {
                "username": username,
                "next": next_url,
            })

        user = authenticate(request, username=username, password=password)
        if user is not None:
            if not user.is_active:
                messages.error(request, "This account is inactive. Please contact support.")
                return render(request, "accounts/login.html", {
                    "username": username,
                    "next": next_url,
                })

            if not user.is_super_admin and user.company and not user.company.is_active:
                messages.error(request, "This organization has been deactivated. Please contact platform support.")
                return render(request, "accounts/login.html", {
                    "username": username,
                    "next": next_url,
                })

            login(request, user)

            if remember_me:
                # 30 days
                request.session.set_expiry(60 * 60 * 24 * 30)
            else:
                try:
                    from super_admin.models import PlatformSetting
                    timeout_mins = PlatformSetting.get_settings().session_timeout_minutes or 60
                    request.session.set_expiry(timeout_mins * 60)
                except Exception:
                    request.session.set_expiry(0)

            # Role-based default destination:
            # Super Admin goes to /super-admin/, Company users go to /dashboard/
            if user.is_super_admin:
                try:
                    from super_admin.models import PlatformAuditLog
                    from super_admin.services import record_platform_audit
                    record_platform_audit(
                        actor=user,
                        action=PlatformAuditLog.Action.SUPER_ADMIN_LOGIN,
                        target_type="User",
                        target_id=user.id,
                        target_repr=f"{user.username} ({user.email})",
                        status="SUCCESS",
                        details={"ip": request.META.get("REMOTE_ADDR")},
                        request=request,
                    )
                except Exception:
                    pass
                messages.success(request, f"Welcome back, Platform Administrator {user.first_name or user.username}!")
                if next_url and next_url.startswith("/super-admin/") and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
                    return redirect(next_url)
                return redirect("super_admin:dashboard")
            else:
                messages.success(request, f"Welcome back, {user.first_name or user.username}!")
                if next_url and not next_url.startswith("/super-admin/") and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}):
                    return redirect(next_url)
                return redirect("dashboard")
        else:
            messages.error(request, "Invalid username or password. Please verify and try again.")
            return render(request, "accounts/login.html", {
                "username": username,
                "next": next_url,
            })

    return render(request, "accounts/login.html", {"next": next_url})

from django.db.models import Q


def logout_view(request):
    # Check if impersonation was active upon logout and audit its termination
    if request.session.get("is_impersonating"):
        original_user_id = request.session.get("original_user_id")
        impersonated_user_id = request.session.get("impersonated_user_id")
        impersonated_company_id = request.session.get("impersonated_company_id")

        super_admin = User.objects.filter(id=original_user_id).first() if original_user_id else None
        target_company = Company.objects.filter(id=impersonated_company_id).first() if impersonated_company_id else None
        target_user = User.objects.filter(id=impersonated_user_id).first() if impersonated_user_id else None

        if super_admin and target_company:
            try:
                from super_admin.models import ImpersonationAuditLog, PlatformAuditLog
                from super_admin.services import record_platform_audit
                from super_admin.api_views import get_client_ip
                ImpersonationAuditLog.objects.create(
                    super_admin=super_admin,
                    target_company=target_company,
                    target_user=target_user,
                    action=ImpersonationAuditLog.Action.ENDED,
                    ip_address=get_client_ip(request),
                    user_agent=request.META.get("HTTP_USER_AGENT", ""),
                    notes=f"Super Admin ended impersonation via logout for {target_company.name}",
                )
                record_platform_audit(
                    actor=super_admin,
                    action=PlatformAuditLog.Action.IMPERSONATION_ENDED,
                    target_type="User",
                    target_id=target_user.id if target_user else None,
                    target_repr=f"{target_user.username} ({target_user.email})" if target_user else "Company Admin",
                    company=target_company,
                    status="SUCCESS",
                    details={"company_name": target_company.name, "reason": "logout"},
                    request=request,
                )
            except Exception:
                pass

        for k in [
            "is_impersonating",
            "impersonated_user_id",
            "impersonated_company_id",
            "original_user_id",
            "impersonation_start",
        ]:
            request.session.pop(k, None)

    original_user = getattr(request, "original_user", None) or request.user
    if original_user and original_user.is_authenticated and getattr(original_user, "is_super_admin", False):
        try:
            from super_admin.models import PlatformAuditLog
            from super_admin.services import record_platform_audit
            record_platform_audit(
                actor=original_user,
                action=PlatformAuditLog.Action.SUPER_ADMIN_LOGOUT,
                target_type="User",
                target_id=original_user.id,
                target_repr=f"{original_user.username} ({original_user.email})",
                status="SUCCESS",
                request=request,
            )
        except Exception:
            pass
    logout(request)
    messages.info(request, "You have been logged out securely.")
    response = redirect("login")
    response["Cache-Control"] = "no-cache, no-store, must-revalidate, max-age=0"
    response["Pragma"] = "no-cache"
    response["Expires"] = "0"
    return response


def _get_user_scope(user):
    company = getattr(user, "company", None)
    if user.is_superuser:
        invoices_qs = Invoice.objects.select_related("vendor", "company").all()
        documents_qs = InvoiceDocument.objects.select_related("invoice", "uploaded_by").all()
        vendors_qs = Vendor.objects.all()
    else:
        if company:
            invoices_qs = Invoice.objects.filter(company=company).select_related("vendor", "company")
            documents_qs = InvoiceDocument.objects.filter(
                Q(invoice__company=company) | Q(uploaded_by__company=company)
            ).select_related("invoice", "uploaded_by")
            vendors_qs = Vendor.objects.filter(company=company)
        else:
            invoices_qs = Invoice.objects.filter(created_by=user).select_related("vendor", "company")
            documents_qs = InvoiceDocument.objects.filter(uploaded_by=user).select_related("invoice", "uploaded_by")
            vendors_qs = Vendor.objects.none()

    stats = {
        "invoice_count": invoices_qs.count(),
        "document_count": documents_qs.count(),
        "vendor_count": vendors_qs.count(),
        "company_count": Company.objects.count() if user.is_superuser else (1 if company else 0),
        "user_count": User.objects.count() if user.is_superuser else (User.objects.filter(company=company).exclude(is_superuser=True).exclude(role=User.Role.SUPER_ADMIN).count() if company else 1),
    }
    return invoices_qs, documents_qs, vendors_qs, stats


def _redirect_super_admin_if_no_company(request):
    """
    If a platform Super Admin accesses company portal views without an active impersonation
    session, redirect to the Super Admin platform dashboard.
    """
    if getattr(request.user, "is_super_admin", False) and not getattr(request, "is_impersonating", False):
        return redirect("super_admin:dashboard")
    return None


@login_required
def dashboard_view(request):
    """
    Dedicated Dashboard / Overview page.
    Renders strictly the Overview KPIs, Attention items, and Recent Invoices.
    Supports backward compatibility if called with ?tab= by legacy callers/tests.
    """
    redirect_resp = _redirect_super_admin_if_no_company(request)
    if redirect_resp:
        return redirect_resp

    tab = request.GET.get("tab")
    if tab == "invoices":
        return invoices_page_view(request)
    elif tab == "documents":
        return documents_page_view(request)
    elif tab == "vendors":
        return vendors_page_view(request)
    elif tab == "analytics":
        return analytics_page_view(request)
    elif tab == "reports":
        return reports_page_view(request)
    elif tab == "company":
        return company_page_view(request)
    elif tab == "settings":
        return settings_page_view(request)

    user = request.user
    invoices_qs, _, _, stats = _get_user_scope(user)
    recent_invoices = invoices_qs.order_by("-invoice_date", "-created_at")[:5]

    return render(request, "accounts/dashboard.html", {
        "user": user,
        "stats": stats,
        "recent_invoices": recent_invoices,
        "active_nav": "dashboard",
        "page_title": "Dashboard",
    })


@login_required
def invoices_page_view(request):
    """
    Dedicated Invoices page (/invoices/):
    Full invoice pipeline with multi-filter search, anomaly badges, pagination,
    and integrated Add Invoice modal.
    """
    redirect_resp = _redirect_super_admin_if_no_company(request)
    if redirect_resp:
        return redirect_resp

    user = request.user
    invoices_qs, _, vendors_qs, stats = _get_user_scope(user)

    all_invoices = apply_advanced_invoice_filters(invoices_qs, user=user, params=request.GET)

    used_currencies = sorted(list(set(c for c in invoices_qs.values_list("currency", flat=True) if c)))
    if not used_currencies:
        used_currencies = ["USD"]

    saved_filters = []
    if user.is_authenticated:
        saved_filters = list(SavedInvoiceFilter.objects.filter(user=user).order_by("-is_default", "name"))

    current_filters = {
        "search": request.GET.get("search", "").strip(),
        "status": request.GET.get("status", "").strip(),
        "vendor": request.GET.get("vendor", "").strip() or request.GET.get("vendor_id", "").strip(),
        "date_from": request.GET.get("date_from", "").strip(),
        "date_to": request.GET.get("date_to", "").strip(),
        "date_preset": request.GET.get("date_preset", "").strip(),
        "due_date_from": request.GET.get("due_date_from", "").strip(),
        "due_date_to": request.GET.get("due_date_to", "").strip(),
        "min_amount": request.GET.get("min_amount", "").strip(),
        "max_amount": request.GET.get("max_amount", "").strip(),
        "currency": request.GET.get("currency", "").strip(),
        "min_confidence": request.GET.get("min_confidence", "").strip(),
        "max_confidence": request.GET.get("max_confidence", "").strip(),
        "confidence_tier": request.GET.get("confidence_tier", "").strip(),
        "anomaly": request.GET.get("anomaly", "").strip(),
        "validation_status": request.GET.get("validation_status", "").strip(),
        "payment_status": request.GET.get("payment_status", "").strip(),
        "sort": request.GET.get("sort", "-invoice_date").strip(),
    }

    return render(request, "invoices/invoices_page.html", {
        "user": user,
        "stats": stats,
        "all_invoices": all_invoices,
        "vendors": vendors_qs.order_by("name"),
        "invoice_statuses": Invoice.Status.choices,
        "current_filters": current_filters,
        "used_currencies": used_currencies,
        "saved_filters": saved_filters,
        "today_date": timezone.now().date(),
        "active_nav": "invoices",
        "page_title": "Invoices",
        "action": request.GET.get("action", ""),
    })


@login_required
def documents_page_view(request):
    """
    Dedicated Documents page (/documents/):
    Company document vault with document type filters, search, previews, and deletion.
    """
    redirect_resp = _redirect_super_admin_if_no_company(request)
    if redirect_resp:
        return redirect_resp

    user = request.user
    _, documents_qs, _, stats = _get_user_scope(user)
    documents = documents_qs.order_by("-uploaded_at")

    return render(request, "documents/documents_page.html", {
        "user": user,
        "stats": stats,
        "documents": documents,
        "document_types": InvoiceDocument.DocumentType.choices,
        "active_nav": "documents",
        "page_title": "Documents",
    })


@login_required
def vendors_page_view(request):
    """
    Dedicated Vendors page (/vendors/):
    Manage suppliers, payment information, and vendor invoice activity.
    """
    redirect_resp = _redirect_super_admin_if_no_company(request)
    if redirect_resp:
        return redirect_resp

    user = request.user
    _, _, vendors_qs, stats = _get_user_scope(user)

    return render(request, "vendors/vendors_page.html", {
        "user": user,
        "stats": stats,
        "active_nav": "vendors",
        "page_title": "Vendors",
    })


@login_required
def company_page_view(request):
    """
    Dedicated Company page (/company/):
    Manage company profile, contact details, tax info, default currency, and invoice defaults.
    """
    redirect_resp = _redirect_super_admin_if_no_company(request)
    if redirect_resp:
        return redirect_resp

    user = request.user
    _, _, _, stats = _get_user_scope(user)

    company = getattr(user, "company", None)

    return render(request, "companies/company_page.html", {
        "user": user,
        "company": company,
        "stats": stats,
        "active_nav": "company",
        "page_title": "Company",
    })


@login_required
def users_page_view(request):
    """
    Dedicated Users & Roles page (/users/):
    Manage users, roles, and access to company workspace.
    """
    redirect_resp = _redirect_super_admin_if_no_company(request)
    if redirect_resp:
        return redirect_resp

    user = request.user
    from accounts.api_views import _can_view_users, _can_manage_users
    if not _can_view_users(user):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You do not have permission to access Users & Roles.")

    _, _, _, stats = _get_user_scope(user)

    return render(request, "accounts/users_page.html", {
        "user": user,
        "stats": stats,
        "can_manage_users": _can_manage_users(user),
        "active_nav": "users",
        "page_title": "Users & Roles",
    })


@login_required
def profile_page_view(request):
    """
    Dedicated Profile & Account page (/profile/):
    Manage personal profile, view workspace access, and manage account security.
    """
    user = request.user
    if user.is_superuser and not request.GET.get("company_view"):
        return redirect("super_admin:profile")

    _, _, _, stats = _get_user_scope(user)

    can_view_company = bool(user.company_id or user.is_superuser)
    can_edit_company = user.is_superuser or (getattr(user, "role", None) == User.Role.ADMIN)

    return render(request, "accounts/profile_page.html", {
        "user": user,
        "stats": stats,
        "can_view_company": can_view_company,
        "can_edit_company": can_edit_company,
        "active_nav": "profile",
        "page_title": "Profile & Account",
    })


@login_required
def analytics_page_view(request):
    """
    Dedicated Analytics page (/analytics/):
    Interactive spend metrics, status distribution, vendor breakdown, and AI telemetry.
    """
    redirect_resp = _redirect_super_admin_if_no_company(request)
    if redirect_resp:
        return redirect_resp

    user = request.user
    invoices_qs, _, _, stats = _get_user_scope(user)
    all_invoices = invoices_qs.order_by("-invoice_date")

    used_currencies = sorted(list(set(c for c in invoices_qs.values_list("currency", flat=True) if c)))
    if not used_currencies:
        used_currencies = ["USD"]

    return render(request, "analytics/analytics_page.html", {
        "user": user,
        "stats": stats,
        "all_invoices": all_invoices,
        "used_currencies": used_currencies,
        "active_nav": "analytics",
        "page_title": "Analytics",
    })


@login_required
def reports_page_view(request):
    """
    Dedicated Reports & Export page (/reports/):
    AP summary, vendor spending, tax audits, and CSV/JSON export capabilities.
    """
    redirect_resp = _redirect_super_admin_if_no_company(request)
    if redirect_resp:
        return redirect_resp

    user = request.user
    invoices_qs, _, vendors_qs, stats = _get_user_scope(user)
    all_invoices = invoices_qs.order_by("-invoice_date")

    used_currencies = sorted(list(set(c for c in invoices_qs.values_list("currency", flat=True) if c)))
    if not used_currencies:
        used_currencies = ["USD"]

    return render(request, "reports/reports_page.html", {
        "user": user,
        "stats": stats,
        "all_invoices": all_invoices,
        "vendors": vendors_qs.order_by("name"),
        "used_currencies": used_currencies,
        "active_nav": "reports",
        "page_title": "Reports & Export",
    })


@login_required
def settings_page_view(request):
    """
    Dedicated Settings page (/settings/):
    Notification channels, preferences matrix, and alert configuration.
    """
    redirect_resp = _redirect_super_admin_if_no_company(request)
    if redirect_resp:
        return redirect_resp

    user = request.user
    _, _, _, stats = _get_user_scope(user)

    return render(request, "accounts/settings_page.html", {
        "user": user,
        "stats": stats,
        "active_nav": "settings",
        "page_title": "Settings",
    })


@login_required
def document_upload_page_view(request):
    """
    Dedicated Upload Document page:
    Supports file selection, document type classification, linking to an invoice,
    description notes, and optional OCR triggering.
    """
    redirect_resp = _redirect_super_admin_if_no_company(request)
    if redirect_resp:
        return redirect_resp

    user = request.user
    from invoices.permissions import can_user_upload_or_process_document
    if not can_user_upload_or_process_document(user):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You do not have permission to upload documents.")

    company = getattr(user, "company", None)

    if user.is_superuser:
        invoices = Invoice.objects.select_related("vendor").order_by("-invoice_date", "-created_at")[:100]
    elif company:
        invoices = Invoice.objects.filter(company=company).select_related("vendor").order_by("-invoice_date", "-created_at")[:100]
    else:
        invoices = Invoice.objects.filter(created_by=user).select_related("vendor").order_by("-invoice_date", "-created_at")[:100]

    preselected_invoice_id = request.GET.get("invoice_id")

    if request.method == "POST":
        file_obj = request.FILES.get("file")
        if not file_obj:
            messages.error(request, "Please select a file to upload.")
            return render(request, "documents/upload.html", {
                "user": user,
                "invoices": invoices,
                "document_types": InvoiceDocument.DocumentType.choices,
                "preselected_invoice_id": preselected_invoice_id,
            })

        # File security validation
        try:
            from documents.file_security import validate_uploaded_file, sanitize_filename
            clean_name = validate_uploaded_file(file_obj)
        except Exception as ve:
            messages.error(request, str(ve))
            return render(request, "documents/upload.html", {
                "user": user,
                "invoices": invoices,
                "document_types": InvoiceDocument.DocumentType.choices,
                "preselected_invoice_id": preselected_invoice_id,
            })

        document_type = request.POST.get("document_type") or InvoiceDocument.DocumentType.ORIGINAL_INVOICE
        description = request.POST.get("description", "").strip()
        invoice_id = request.POST.get("invoice_id")
        run_ocr = request.POST.get("run_ocr") in ("true", "1", "on", "yes")

        selected_invoice = None
        if invoice_id and invoice_id.isdigit():
            try:
                if user.is_superuser:
                    selected_invoice = Invoice.objects.get(pk=int(invoice_id))
                elif company:
                    selected_invoice = Invoice.objects.get(pk=int(invoice_id), company=company)
                else:
                    selected_invoice = Invoice.objects.get(pk=int(invoice_id), created_by=user)
            except Invoice.DoesNotExist:
                selected_invoice = None

        import os
        ext = os.path.splitext(clean_name)[1].lstrip(".").upper() or "IMAGE"

        doc = InvoiceDocument.objects.create(
            file=file_obj,
            file_name=clean_name,
            file_type=ext,
            file_size=file_obj.size,
            document_type=document_type,
            description=description,
            invoice=selected_invoice,
            uploaded_by=user,
            status=InvoiceDocument.ProcessingStatus.UPLOADED,
        )

        if run_ocr:
            try:
                from documents.services import process_document_text_extraction
                process_document_text_extraction(doc)
            except Exception:
                pass

        messages.success(request, f"Document '{doc.file_name}' uploaded successfully as {doc.get_document_type_display()}!")
        return redirect("documents_page")

    return render(request, "documents/upload.html", {
        "user": user,
        "invoices": invoices,
        "document_types": InvoiceDocument.DocumentType.choices,
        "preselected_invoice_id": preselected_invoice_id,
    })


@login_required
def invoice_create_page_view(request):
    """
    Dedicated Add Invoice entry point.
    Redirects to the clean invoices page with action=add_invoice
    to trigger the Add Invoice modal interface.
    """
    redirect_resp = _redirect_super_admin_if_no_company(request)
    if redirect_resp:
        return redirect_resp

    from invoices.permissions import can_user_create_or_edit_invoice
    if not can_user_create_or_edit_invoice(request.user):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You do not have permission to create invoices.")
    return redirect("/dashboard/?tab=invoices&action=add_invoice")


@login_required
def invoice_detail_page_view(request, invoice_id):
    """
    Invoice Details page view connecting Step 20 (Invoice List) to Step 21 (Invoice Details).
    Enforces company tenant isolation and retrieves invoice header, vendor, items, and audit data.
    """
    redirect_resp = _redirect_super_admin_if_no_company(request)
    if redirect_resp:
        return redirect_resp

    user = request.user
    company = getattr(user, "company", None)

    prefetch_args = [
        "items",
        "documents__uploaded_by",
        "comments__user",
        "comments__resolved_by",
        "comments__mentioned_users",
        "comments__replies__user",
        "review_history__reviewed_by",
    ]

    if user.is_superuser:
        invoice = get_object_or_404(
            Invoice.objects.select_related("vendor", "company", "created_by").prefetch_related(*prefetch_args),
            pk=invoice_id
        )
    elif company:
        invoice = get_object_or_404(
            Invoice.objects.filter(company=company).select_related("vendor", "company", "created_by").prefetch_related(*prefetch_args),
            pk=invoice_id
        )
    else:
        invoice = get_object_or_404(
            Invoice.objects.filter(created_by=user).select_related("vendor", "company", "created_by").prefetch_related(*prefetch_args),
            pk=invoice_id
        )

    from invoices.models import get_allowed_actions
    from invoices.permissions import can_user_correct_invoice
    from invoices.serializers import build_invoice_ai_analysis, build_invoice_timeline

    allowed_actions = list(get_allowed_actions(invoice, user=user))
    if invoice.status in [Invoice.Status.REQUEST_CHANGES, Invoice.Status.CHANGES_REQUESTED]:
        if can_user_correct_invoice(user) and "CORRECT" not in allowed_actions:
            allowed_actions.insert(0, "CORRECT")
    ai_analysis = build_invoice_ai_analysis(invoice)
    timeline_events = build_invoice_timeline(invoice)
    review_histories = invoice.review_history.select_related("reviewed_by").order_by("-reviewed_at")
    comments = invoice.comments.filter(parent__isnull=True).select_related("user", "resolved_by").prefetch_related("replies__user", "mentioned_users")
    documents = invoice.documents.all()
    primary_doc = documents.first() if documents.exists() else None
    from invoices.models import PurchaseOrder
    po_match = getattr(invoice, "po_match", None)
    available_pos = PurchaseOrder.objects.filter(company=invoice.company).order_by("-po_date") if invoice.company else []

    return render(request, "invoices/detail.html", {
        "invoice": invoice,
        "items": invoice.items.all(),
        "documents": documents,
        "primary_doc": primary_doc,
        "comments": comments,
        "review_histories": review_histories,
        "allowed_actions": allowed_actions,
        "ai_analysis": ai_analysis,
        "timeline_events": timeline_events,
        "user": user,
        "po_match": po_match,
        "available_pos": available_pos,
        "debug_processing_delay": getattr(settings, "DEBUG_PROCESSING_DELAY_SECONDS", 0),
    })


@login_required
def invoice_correction_page_view(request, invoice_id):
    """
    Dedicated Invoice Correction UI:
    Allows authorized users to correct invoice header fields and line items for invoices
    in REQUEST_CHANGES (or CHANGES_REQUESTED) and DRAFT status.
    Provides live totals calculation, unsaved changes protection, and revalidation feedback.
    """
    redirect_resp = _redirect_super_admin_if_no_company(request)
    if redirect_resp:
        return redirect_resp

    user = request.user
    from invoices.permissions import can_user_correct_invoice
    if not can_user_correct_invoice(user):
        from django.core.exceptions import PermissionDenied
        raise PermissionDenied("You do not have permission to correct invoices.")

    company = getattr(user, "company", None)

    prefetch_args = ["items", "vendor", "company"]
    if user.is_superuser:
        invoice = get_object_or_404(
            Invoice.objects.select_related("vendor", "company").prefetch_related("items", "tax_lines"),
            pk=invoice_id
        )
        vendors_qs = Vendor.objects.all()
    elif company:
        invoice = get_object_or_404(
            Invoice.objects.filter(company=company).select_related("vendor", "company").prefetch_related("items", "tax_lines"),
            pk=invoice_id
        )
        vendors_qs = Vendor.objects.filter(company=company)
    else:
        invoice = get_object_or_404(
            Invoice.objects.filter(created_by=user).select_related("vendor", "company").prefetch_related("items", "tax_lines"),
            pk=invoice_id
        )
        vendors_qs = Vendor.objects.filter(created_by=user)

    allowed_correction_statuses = [
        Invoice.Status.REQUEST_CHANGES,
        Invoice.Status.CHANGES_REQUESTED,
        Invoice.Status.DRAFT,
    ]
    is_allowed = invoice.status in allowed_correction_statuses

    return render(request, "invoices/correct.html", {
        "invoice": invoice,
        "items": invoice.items.all().order_by("id"),
        "tax_lines": invoice.tax_lines.all().order_by("id"),
        "vendors": vendors_qs.order_by("name"),
        "is_allowed": is_allowed,
        "allowed_statuses": ["REQUEST_CHANGES", "DRAFT"],
        "user": user,
    })


@login_required
def invoice_export_excel_view(request, invoice_id):
    """
    Download Excel (.xlsx) export for a single invoice.
    Enforces tenant company isolation and generates a comprehensive,
    human data-entered style invoice worksheet complete with headers,
    line items, formulas, and audit trail.
    """
    user = request.user
    company = getattr(user, "company", None)
    prefetch_args = ["items", "tax_lines", "review_history__reviewed_by", "documents"]

    if user.is_superuser:
        invoice = get_object_or_404(
            Invoice.objects.select_related("vendor", "company", "created_by").prefetch_related(*prefetch_args),
            pk=invoice_id
        )
    elif company:
        invoice = get_object_or_404(
            Invoice.objects.filter(company=company).select_related("vendor", "company", "created_by").prefetch_related(*prefetch_args),
            pk=invoice_id
        )
    else:
        invoice = get_object_or_404(
            Invoice.objects.filter(created_by=user).select_related("vendor", "company", "created_by").prefetch_related(*prefetch_args),
            pk=invoice_id
        )

    from django.http import HttpResponse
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
