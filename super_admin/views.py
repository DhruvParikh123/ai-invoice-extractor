import os
import datetime
import logging
from django.shortcuts import render, get_object_or_404, redirect
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.contrib import messages
from django.utils import timezone

from accounts.models import User
from companies.models import Company
from documents.models import InvoiceDocument
# pyrefly: ignore [missing-import]
from .models import Package, Subscription, PlatformAuditLog, ImpersonationAuditLog, PlatformSetting
# pyrefly: ignore [missing-import]
from .serializers import PlatformSettingSerializer
# pyrefly: ignore [missing-import]
from .permissions import super_admin_required
# pyrefly: ignore [missing-import]
from .services import (
    get_platform_metrics,
    get_platform_system_health,
    get_recent_platform_activity,
    get_platform_companies_summary,
    get_company_detail_metrics,
    get_user_detail_metrics,
    is_last_active_super_admin,
    ensure_default_packages_and_subscriptions,
    get_platform_usage_metrics,
    get_background_jobs,
    retry_document_job,
    record_platform_audit,
)

logger = logging.getLogger(__name__)


@super_admin_required
def dashboard_view(request):
    """
    Platform Super Admin Overview Dashboard.
    Presents platform-wide metrics, system telemetry, company distribution,
    document/invoice processing aggregates, and recent activity.
    """
    ensure_default_packages_and_subscriptions()
    metrics = get_platform_metrics()
    health = get_platform_system_health()
    recent_activity = get_recent_platform_activity(limit=5)
    companies_summary = get_platform_companies_summary(limit=5)

    context = {
        "active_nav": "overview",
        "page_title": "Platform Overview",
        "metrics": metrics,
        "health": health,
        "recent_activity": recent_activity,
        "companies_summary": companies_summary,
    }
    return render(request, "super_admin/dashboard.html", context)


# =========================================================================
# COMPANIES MANAGEMENT
# =========================================================================

@super_admin_required
def companies_list_view(request):
    """
    Platform Companies Management Workspace.
    Search, filter by status, package, pagination, and platform actions.
    """
    ensure_default_packages_and_subscriptions()

    qs = Company.objects.annotate(
        user_count=Count("users", distinct=True),
        invoice_count=Count("invoices", distinct=True),
    ).prefetch_related("subscriptions__package").order_by("-created_at")

    search_query = request.GET.get("search", "").strip()
    if search_query:
        qs = qs.filter(
            Q(name__icontains=search_query) |
            Q(legal_name__icontains=search_query) |
            Q(tax_id__icontains=search_query) |
            Q(email__icontains=search_query)
        )

    status_filter = request.GET.get("status", "").strip()
    if status_filter == "active":
        qs = qs.filter(is_active=True)
    elif status_filter == "inactive":
        qs = qs.filter(is_active=False)

    package_filter = request.GET.get("package", "").strip()
    if package_filter:
        qs = qs.filter(subscriptions__package__slug=package_filter)

    # Pagination
    paginator = Paginator(qs, 12)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    # Compute quick counters
    total_companies = Company.objects.count()
    active_companies = Company.objects.filter(is_active=True).count()
    inactive_companies = Company.objects.filter(is_active=False).count()
    packages = Package.objects.filter(is_active=True)

    context = {
        "active_nav": "companies",
        "page_title": "Companies Management",
        "companies": page_obj,
        "page_obj": page_obj,
        "total_companies": total_companies,
        "active_companies": active_companies,
        "inactive_companies": inactive_companies,
        "packages": packages,
        "search_query": search_query,
        "status_filter": status_filter,
        "package_filter": package_filter,
    }
    return render(request, "super_admin/companies_list.html", context)


@super_admin_required
def company_detail_view(request, company_id):
    """
    Platform Company Details Workspace.
    Company information, platform statistics, subscription status, and recent activity.
    """
    ensure_default_packages_and_subscriptions()
    company = get_object_or_404(Company, id=company_id)
    stats = get_company_detail_metrics(company.id)
    subscriptions = company.subscriptions.select_related("package").order_by("-created_at")
    current_subscription = subscriptions.first()
    packages = Package.objects.filter(is_active=True)

    context = {
        "active_nav": "companies",
        "page_title": f"Company: {company.name}",
        "company": company,
        "stats": stats,
        "current_subscription": current_subscription,
        "all_subscriptions": subscriptions,
        "packages": packages,
    }
    return render(request, "super_admin/company_detail.html", context)


# =========================================================================
# USERS MANAGEMENT
# =========================================================================

@super_admin_required
def users_list_view(request):
    """
    Platform User Management Workspace across all companies.
    Search, filter by company, role, status, and pagination.
    """
    qs = User.objects.select_related("company").order_by("-date_joined")

    search_query = request.GET.get("search", "").strip()
    if search_query:
        qs = qs.filter(
            Q(username__icontains=search_query) |
            Q(email__icontains=search_query) |
            Q(first_name__icontains=search_query) |
            Q(last_name__icontains=search_query)
        )

    role_filter = request.GET.get("role", "").strip()
    if role_filter:
        qs = qs.filter(role=role_filter)

    status_filter = request.GET.get("status", "").strip()
    if status_filter == "active":
        qs = qs.filter(is_active=True)
    elif status_filter == "inactive":
        qs = qs.filter(is_active=False)

    company_filter = request.GET.get("company", "").strip()
    if company_filter.isdigit():
        qs = qs.filter(company_id=int(company_filter))

    # Pagination
    paginator = Paginator(qs, 15)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    # Stats
    total_users = User.objects.count()
    active_users = User.objects.filter(is_active=True).count()
    super_admins_count = User.objects.filter(Q(is_superuser=True) | Q(role=User.Role.SUPER_ADMIN)).count()
    companies = Company.objects.filter(is_active=True).order_by("name")

    context = {
        "active_nav": "users",
        "page_title": "Platform Users",
        "users": page_obj,
        "page_obj": page_obj,
        "total_users": total_users,
        "active_users": active_users,
        "super_admins_count": super_admins_count,
        "companies": companies,
        "roles": User.Role.choices,
        "search_query": search_query,
        "role_filter": role_filter,
        "status_filter": status_filter,
        "company_filter": company_filter,
    }
    return render(request, "super_admin/users_list.html", context)


@super_admin_required
def user_detail_view(request, user_id):
    """
    Platform User Detail Workspace.
    Personal info, organization assignment, platform activity metrics, and role history.
    """
    user_obj = get_object_or_404(User.objects.select_related("company"), id=user_id)
    stats = get_user_detail_metrics(user_obj.id)
    companies = Company.objects.filter(is_active=True).order_by("name")

    context = {
        "active_nav": "users",
        "page_title": f"User: {user_obj.username}",
        "target_user": user_obj,
        "stats": stats,
        "companies": companies,
        "roles": User.Role.choices,
    }
    return render(request, "super_admin/user_detail.html", context)


# =========================================================================
# SUBSCRIPTIONS MANAGEMENT
# =========================================================================

@super_admin_required
def subscriptions_list_view(request):
    """
    Platform Subscriptions Workspace.
    Lists active, trial, and historical tenant subscriptions with plan filters.
    """
    ensure_default_packages_and_subscriptions()
    qs = Subscription.objects.select_related("company", "package").order_by("-created_at")

    search_query = request.GET.get("search", "").strip()
    if search_query:
        qs = qs.filter(company__name__icontains=search_query)

    status_filter = request.GET.get("status", "").strip().upper()
    if status_filter:
        qs = qs.filter(status=status_filter)

    package_filter = request.GET.get("package", "").strip()
    if package_filter:
        qs = qs.filter(package__slug=package_filter)

    paginator = Paginator(qs, 15)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    # Metrics
    total_subscriptions = Subscription.objects.count()
    active_subscriptions = Subscription.objects.filter(status=Subscription.Status.ACTIVE).count()
    trial_subscriptions = Subscription.objects.filter(status=Subscription.Status.TRIAL).count()
    expired_subscriptions = Subscription.objects.filter(status__in=[Subscription.Status.EXPIRED, Subscription.Status.CANCELLED]).count()

    companies = Company.objects.filter(is_active=True).order_by("name")
    packages = Package.objects.filter(is_active=True).order_by("price_monthly")

    context = {
        "active_nav": "subscriptions",
        "page_title": "Subscriptions & Billing",
        "subscriptions": page_obj,
        "page_obj": page_obj,
        "total_subscriptions": total_subscriptions,
        "active_subscriptions": active_subscriptions,
        "trial_subscriptions": trial_subscriptions,
        "expired_subscriptions": expired_subscriptions,
        "companies": companies,
        "packages": packages,
        "statuses": Subscription.Status.choices,
        "search_query": search_query,
        "status_filter": status_filter,
        "package_filter": package_filter,
    }
    return render(request, "super_admin/subscriptions_list.html", context)


# =========================================================================
# PACKAGES MANAGEMENT
# =========================================================================

@super_admin_required
def packages_list_view(request):
    """
    Platform Package & Plan Tier Management Workspace.
    Create, edit, and configure plan limits and feature flags.
    """
    ensure_default_packages_and_subscriptions()
    packages = Package.objects.annotate(sub_count=Count("subscriptions")).order_by("price_monthly")

    context = {
        "active_nav": "packages",
        "page_title": "Packages & Plan Tiers",
        "packages": packages,
    }
    return render(request, "super_admin/packages_list.html", context)


# =========================================================================
# PLACEHOLDER FOR UPCOMING STEPS (STEP 14)
# =========================================================================

@super_admin_required
def placeholder_view(request, section_key: str = "usage"):
    """
    Placeholder view for Step 14 monitoring & settings routes.
    """
    sections = {
        "usage": {
            "title": "Usage & Telemetry",
            "badge": "Coming in Step 14",
            "description": "Aggregated Gemini AI token consumption, OCR page counts, and storage metrics across tenants.",
            "icon": "bi-speedometer2",
            "nav": "usage",
        },
        "system": {
            "title": "System Health & Diagnostics",
            "badge": "Coming in Step 14",
            "description": "Comprehensive diagnostics, worker queue performance, latency probes, and database health.",
            "icon": "bi-heart-pulse",
            "nav": "system",
        },
        "audit-logs": {
            "title": "Platform Audit Logs",
            "badge": "Coming in Step 14",
            "description": "Platform-wide audit trail for security events, authentication attempts, and tenant modifications.",
            "icon": "bi-shield-check",
            "nav": "audit_logs",
        },
        "settings": {
            "title": "Platform Settings",
            "badge": "Coming in Step 14",
            "description": "Global SaaS configuration, AI engine defaults, security policies, and notification providers.",
            "icon": "bi-gear",
            "nav": "settings",
        },
    }

    sec_data = sections.get(section_key, {
        "title": section_key.replace("-", " ").title(),
        "badge": "Coming in Step 15",
        "description": "Platform administration module.",
        "icon": "bi-layers",
        "nav": section_key,
    })

    context = {
        "active_nav": sec_data.get("nav", section_key),
        "page_title": sec_data["title"],
        "section": sec_data,
        "section_key": section_key,
    }
    return render(request, "super_admin/placeholder.html", context)


@super_admin_required
def settings_view(request):
    """
    Super Admin Platform Settings View (/super-admin/settings/).
    Handles reading platform settings, rendering the 5 configuration categories,
    and processing form submissions with server-side validation and audit logging.
    """
    settings_obj = PlatformSetting.get_settings()
    active_tab = request.GET.get("tab") or request.POST.get("active_tab") or "general"

    if request.method == "POST":
        data = request.POST.dict()
        category = data.get("category", "General")

        # Explicitly parse checkbox boolean values based on category
        if category == "AI & OCR":
            data["auto_flag_anomalies"] = "auto_flag_anomalies" in request.POST
        elif category == "Security":
            data["require_strong_passwords"] = "require_strong_passwords" in request.POST
            data["require_mfa_for_admins"] = "require_mfa_for_admins" in request.POST
        elif category == "Email":
            data["smtp_use_tls"] = "smtp_use_tls" in request.POST
            data["smtp_use_ssl"] = "smtp_use_ssl" in request.POST

        serializer = PlatformSettingSerializer(settings_obj, data=data, partial=True)
        if serializer.is_valid():
            changed_fields = []
            old_data = {f: getattr(settings_obj, f) for f in serializer.validated_data.keys()}
            updated_obj = serializer.save()
            if "default_currency" in serializer.validated_data and updated_obj.default_currency:
                from companies.models import Company
                Company.objects.all().update(default_currency=updated_obj.default_currency)

            for field, old_val in old_data.items():
                new_val = getattr(updated_obj, field)
                if old_val != new_val:
                    if "password" in field.lower() or "secret" in field.lower():
                        changed_fields.append({"field": field, "old": "••••••••", "new": "••••••••"})
                    else:
                        changed_fields.append({"field": field, "old": str(old_val), "new": str(new_val)})

            if changed_fields:
                record_platform_audit(
                    actor=request.user,
                    action=PlatformAuditLog.Action.SETTINGS_UPDATED,
                    target_type="PlatformSetting",
                    target_id=str(updated_obj.id),
                    target_repr=f"Platform Settings ({category})",
                    status=PlatformAuditLog.Status.SUCCESS,
                    details={
                        "category": category,
                        "changed_fields_count": len(changed_fields),
                        "changes": changed_fields[:15],
                    },
                    request=request,
                )

            if request.headers.get("x-requested-with") == "XMLHttpRequest":
                from django.http import JsonResponse
                return JsonResponse({
                    "status": "success",
                    "message": f"{category} settings saved successfully.",
                    "gemini_model": getattr(updated_obj, "gemini_model", ""),
                    "active_tab": active_tab,
                    "changed_fields_count": len(changed_fields),
                })

            messages.success(request, f"{category} settings saved successfully.")
            return redirect(f"{request.path}?tab={active_tab}")
        else:
            first_err_field, first_err_list = next(iter(serializer.errors.items()))
            first_err_msg = first_err_list[0] if isinstance(first_err_list, list) else str(first_err_list)
            if request.headers.get("x-requested-with") == "XMLHttpRequest":
                from django.http import JsonResponse
                return JsonResponse({
                    "status": "error",
                    "message": f"Validation failed ({first_err_field}): {first_err_msg}",
                    "errors": serializer.errors,
                }, status=400)
            messages.error(request, f"Validation failed ({first_err_field}): {first_err_msg}")

    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    gemini_key_configured = bool(gemini_key)
    gemini_key_masked = f"••••••••••••{gemini_key[-4:]}" if gemini_key_configured else "Not Configured"

    context = {
        "active_nav": "settings",
        "page_title": "Platform Settings",
        "settings": settings_obj,
        "active_tab": active_tab,
        "gemini_key_configured": gemini_key_configured,
        "gemini_key_masked": gemini_key_masked,
    }
    return render(request, "super_admin/settings.html", context)



# =========================================================================
# MONITORING VIEWS (STEP 14)
# =========================================================================

@super_admin_required
def usage_view(request):
    """
    Platform-wide AI, OCR, Invoices, and Storage usage dashboard.
    Aggregates metrics and time-series activity across all tenant companies.
    """
    preset = request.GET.get("period", "").strip()
    start_date = request.GET.get("start_date", "").strip()
    end_date = request.GET.get("end_date", "").strip()

    if not preset:
        preset = "custom" if (start_date and end_date) else "30d"

    usage_data = get_platform_usage_metrics(
        date_range_preset=preset,
        start_date_str=start_date if start_date else None,
        end_date_str=end_date if end_date else None,
    )

    selected_period = usage_data.get("active_preset", preset)

    context = {
        "active_nav": "usage",
        "page_title": "Platform Usage",
        "usage": usage_data,
        "selected_period": selected_period,
        "start_date": usage_data.get("start_date"),
        "end_date": usage_data.get("end_date"),
    }
    return render(request, "super_admin/usage.html", context)


@super_admin_required
def system_health_view(request):
    """
    Real-time platform subsystem diagnostic dashboard.
    Verifies Django API, Database, Redis, Celery, Celery Beat, OCR, Gemini, and File Storage.
    """
    health_data = get_platform_system_health()

    context = {
        "active_nav": "system",
        "page_title": "System Health",
        "health": health_data,
        "services": health_data.get("service_list", []),
        "last_checked": health_data.get("last_checked"),
    }
    return render(request, "super_admin/system_health.html", context)


@super_admin_required
def background_jobs_view(request):
    """
    Platform Background Job Processing Activity & Inspection workspace.
    Monitors Celery tasks, document ingestion queues, retry attempts, and failures.
    """
    status_filter = request.GET.get("status", "").strip()
    search_query = request.GET.get("search", "").strip()

    all_jobs = get_background_jobs(
        status_filter=status_filter if status_filter and status_filter != "all" else None,
        search_query=search_query,
    )

    total_jobs = InvoiceDocument.objects.count()
    completed_jobs = InvoiceDocument.objects.filter(status=InvoiceDocument.ProcessingStatus.COMPLETED).count()
    processing_jobs = InvoiceDocument.objects.filter(status=InvoiceDocument.ProcessingStatus.PROCESSING).count()
    failed_jobs = InvoiceDocument.objects.filter(status=InvoiceDocument.ProcessingStatus.FAILED).count()
    uploaded_jobs = InvoiceDocument.objects.filter(status=InvoiceDocument.ProcessingStatus.UPLOADED).count()
    retries_count = InvoiceDocument.objects.filter(processing_attempts__gt=1).count()

    system_health = get_platform_system_health()
    celery_health = system_health.get("celery", {})
    redis_health = system_health.get("redis", {})

    paginator = Paginator(all_jobs, 10)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    context = {
        "active_nav": "jobs",
        "page_title": "Background Jobs",
        "jobs": page_obj,
        "page_obj": page_obj,
        "status_filter": status_filter,
        "search_query": search_query,
        "total_jobs": total_jobs,
        "completed_jobs": completed_jobs,
        "processing_jobs": processing_jobs,
        "failed_jobs": failed_jobs,
        "uploaded_jobs": uploaded_jobs,
        "retries_count": retries_count,
        "celery_health": celery_health,
        "redis_health": redis_health,
    }
    return render(request, "super_admin/jobs.html", context)


@super_admin_required
def audit_logs_view(request):
    """
    Platform-wide Administrative & Security Audit Trail.
    Logs Super Admin logins, impersonations, user/company lifecycle events,
    and SaaS package/subscription changes.
    """
    qs = PlatformAuditLog.objects.select_related("actor", "company").order_by("-timestamp")

    search_query = request.GET.get("search", "").strip()
    if search_query:
        qs = qs.filter(
            Q(target_repr__icontains=search_query)
            | Q(actor_name__icontains=search_query)
            | Q(company_name__icontains=search_query)
        )

    action_filter = request.GET.get("action", "").strip()
    if action_filter:
        qs = qs.filter(action=action_filter)

    status_filter = request.GET.get("status", "").strip()
    if status_filter:
        qs = qs.filter(status=status_filter)

    company_filter = request.GET.get("company", "").strip()
    if company_filter and company_filter.isdigit():
        qs = qs.filter(company_id=int(company_filter))

    start_date = request.GET.get("start_date", "").strip()
    end_date = request.GET.get("end_date", "").strip()
    if start_date:
        try:
            s_dt = timezone.make_aware(datetime.datetime.strptime(start_date, "%Y-%m-%d"))
            qs = qs.filter(timestamp__gte=s_dt)
        except ValueError:
            pass
    if end_date:
        try:
            e_dt = timezone.make_aware(
                datetime.datetime.strptime(end_date, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
            )
            qs = qs.filter(timestamp__lte=e_dt)
        except ValueError:
            pass

    paginator = Paginator(qs, 10)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)

    all_companies = Company.objects.only("id", "name").order_by("name")
    action_choices = PlatformAuditLog.Action.choices

    total_logs = PlatformAuditLog.objects.count()
    impersonation_logs = PlatformAuditLog.objects.filter(
        action__in=[
            PlatformAuditLog.Action.IMPERSONATION_STARTED,
            PlatformAuditLog.Action.IMPERSONATION_ENDED,
        ]
    ).count()
    admin_logs = PlatformAuditLog.objects.filter(
        action__in=[
            PlatformAuditLog.Action.COMPANY_ADMIN_CREATED,
            PlatformAuditLog.Action.USER_ROLE_CHANGED,
            PlatformAuditLog.Action.USER_CREATED,
            PlatformAuditLog.Action.SUBSCRIPTION_ASSIGNED,
            PlatformAuditLog.Action.SUBSCRIPTION_UPDATED,
            PlatformAuditLog.Action.PACKAGE_CREATED,
            PlatformAuditLog.Action.PACKAGE_UPDATED,
        ]
    ).count()
    failed_logs = PlatformAuditLog.objects.filter(status=PlatformAuditLog.Status.FAILED).count()

    context = {
        "active_nav": "audit_logs",
        "page_title": "Platform Audit Logs",
        "audit_logs": page_obj,
        "page_obj": page_obj,
        "search_query": search_query,
        "action_filter": action_filter,
        "status_filter": status_filter,
        "company_filter": company_filter,
        "start_date": start_date,
        "end_date": end_date,
        "companies": all_companies,
        "action_choices": action_choices,
        "total_logs": total_logs,
        "impersonation_logs": impersonation_logs,
        "admin_logs": admin_logs,
        "failed_logs": failed_logs,
    }
    return render(request, "super_admin/audit_logs.html", context)


def impersonate_exit_view(request):
    """
    Terminates the active impersonation session and returns to Super Admin dashboard.
    Preserves original Super Admin authentication session.
    """
    if request.session.get("is_impersonating"):
        original_user_id = request.session.get("original_user_id")
        impersonated_user_id = request.session.get("impersonated_user_id")
        impersonated_company_id = request.session.get("impersonated_company_id")

        super_admin = User.objects.filter(id=original_user_id).first() if original_user_id else None
        target_company = Company.objects.filter(id=impersonated_company_id).first() if impersonated_company_id else None
        target_user = User.objects.filter(id=impersonated_user_id).first() if impersonated_user_id else None

        if super_admin and target_company:
            # pyrefly: ignore [missing-import]
            from .models import ImpersonationAuditLog
            # pyrefly: ignore [missing-import]
            from .api_views import get_client_ip
            ImpersonationAuditLog.objects.create(
                super_admin=super_admin,
                target_company=target_company,
                target_user=target_user,
                action=ImpersonationAuditLog.Action.ENDED,
                ip_address=get_client_ip(request),
                user_agent=request.META.get("HTTP_USER_AGENT", ""),
                notes=f"Super Admin ended impersonation for {target_company.name}",
            )
            record_platform_audit(
                actor=super_admin,
                action=PlatformAuditLog.Action.IMPERSONATION_ENDED,
                target_type="User",
                target_id=target_user.id if target_user else None,
                target_repr=f"{target_user.username} ({target_user.email})" if target_user else "Company Admin",
                company=target_company,
                status="SUCCESS",
                details={"company_name": target_company.name},
                request=request,
            )

        for k in [
            "is_impersonating",
            "impersonated_user_id",
            "impersonated_company_id",
            "original_user_id",
            "impersonation_start",
        ]:
            request.session.pop(k, None)
        request.session.modified = True

        messages.info(request, "Exited company context. Returned to Super Admin Platform.")

    return redirect("super_admin:dashboard")


@super_admin_required
def profile_view(request):
    """
    Dedicated Super Admin Profile & Account management page (/super-admin/profile/).
    Allows super administrators to view their credentials, update personal details,
    manage account security, and review platform superuser privileges within the Super Admin portal.
    """
    user = request.user
    context = {
        "active_nav": "profile",
        "page_title": "Super Admin Profile",
        "user": user,
    }
    return render(request, "super_admin/profile.html", context)
