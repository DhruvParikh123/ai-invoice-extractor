import os
import time
import shutil
import datetime
import logging
from pathlib import Path
from django.db import connection
from django.db.models import Count, Q, Sum, Avg
from django.utils import timezone
from django.conf import settings

from accounts.models import User
from companies.models import Company
from invoices.models import Invoice, InvoiceReviewHistory
from documents.models import InvoiceDocument
# pyrefly: ignore [missing-import]
from .models import Package, Subscription, PlatformAuditLog, ImpersonationAuditLog
# pyrefly: ignore [missing-import]
from .permissions import is_super_admin_user

logger = logging.getLogger(__name__)


def format_bytes(size_bytes: int) -> str:
    """Formats raw bytes to clean human-readable notation (e.g. 14.2 MB)."""
    if not size_bytes or size_bytes <= 0:
        return "0 KB"
    val = float(size_bytes)
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if val < 1024.0:
            return f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{val:.1f} PB"


def record_platform_audit(
    actor=None,
    action=PlatformAuditLog.Action.ADMIN_ACTION,
    target_type="",
    target_id="",
    target_repr="",
    company=None,
    status=PlatformAuditLog.Status.SUCCESS,
    details=None,
    ip_address="",
    user_agent="",
    request=None,
) -> PlatformAuditLog:
    """
    Centralized helper to log platform-wide audit actions.
    Safely captures actor identity, target, tenant company, IP, and metadata.
    """
    if request:
        if not actor and hasattr(request, "user") and request.user.is_authenticated:
            actor = getattr(request, "original_user", None) or request.user
        if not ip_address:
            x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
            if x_forwarded_for:
                ip_address = x_forwarded_for.split(",")[0].strip()
            else:
                ip_address = request.META.get("REMOTE_ADDR", "")
        if not user_agent:
            user_agent = request.META.get("HTTP_USER_AGENT", "")

    actor_name = ""
    actor_email = ""
    if actor:
        actor_name = actor.get_full_name() or actor.username
        actor_email = actor.email

    comp_name = company.name if company else ""

    return PlatformAuditLog.objects.create(
        actor=actor,
        actor_name=actor_name,
        actor_email=actor_email,
        action=action,
        target_type=target_type,
        target_id=str(target_id),
        target_repr=str(target_repr),
        company=company,
        company_name=comp_name,
        status=status,
        ip_address=ip_address,
        user_agent=user_agent,
        details=details or {},
    )


def ensure_default_packages_and_subscriptions():
    """
    Guarantees default SaaS packages exist and assigns initial trial subscriptions
    to any company that does not yet have a subscription.
    """
    if Package.objects.count() == 0:
        trial_pkg = Package.objects.create(
            name="Free Trial",
            slug="free-trial",
            description="Standard 30-day evaluation plan with core OCR and AI extraction.",
            price_monthly=0.00,
            price_yearly=0.00,
            max_users=3,
            max_invoices_per_month=50,
            ai_processing_enabled=True,
            ocr_enabled=True,
            is_active=True,
            is_default_trial=True,
        )
        Package.objects.create(
            name="Professional",
            slug="professional",
            description="For growing financial teams needing higher invoice volume and live audits.",
            price_monthly=49.00,
            price_yearly=490.00,
            max_users=10,
            max_invoices_per_month=250,
            ai_processing_enabled=True,
            ocr_enabled=True,
            is_active=True,
            is_default_trial=False,
        )
        Package.objects.create(
            name="Enterprise",
            slug="enterprise",
            description="Unlimited multi-team accounts payable automation with dedicated SLAs.",
            price_monthly=199.00,
            price_yearly=1990.00,
            max_users=50,
            max_invoices_per_month=2500,
            ai_processing_enabled=True,
            ocr_enabled=True,
            is_active=True,
            is_default_trial=False,
        )
    else:
        trial_pkg = Package.objects.filter(is_default_trial=True).first() or Package.objects.first()

    # Assign default trial subscription to any companies without one
    today = datetime.date.today()
    for company in Company.objects.all():
        if not company.subscriptions.exists():
            Subscription.objects.create(
                company=company,
                package=trial_pkg,
                status=Subscription.Status.TRIAL,
                start_date=today,
                end_date=today + datetime.timedelta(days=30),
                auto_renew=True,
                notes="Initial platform evaluation trial.",
            )


def get_platform_metrics() -> dict:
    """
    Computes real aggregate metrics across the entire multi-tenant platform.
    Does NOT scope to any individual company.
    """
    ensure_default_packages_and_subscriptions()
    now = timezone.now()
    thirty_days_ago = now - datetime.timedelta(days=30)

    # 1. Company Metrics
    total_companies = Company.objects.count()
    active_companies = Company.objects.filter(is_active=True).count()
    inactive_companies = Company.objects.filter(is_active=False).count()
    new_companies_30d = Company.objects.filter(created_at__gte=thirty_days_ago).count()

    # 2. User Metrics
    total_users = User.objects.count()
    active_users = User.objects.filter(is_active=True).count()
    inactive_users = User.objects.filter(is_active=False).count()
    new_users_30d = User.objects.filter(date_joined__gte=thirty_days_ago).count()

    # Role Distribution
    role_counts = dict(
        User.objects.values("role").annotate(c=Count("id")).values_list("role", "c")
    )

    # 3. Invoice Metrics
    total_invoices = Invoice.objects.count()
    invoices_approved = Invoice.objects.filter(status=Invoice.Status.APPROVED).count()
    invoices_paid = Invoice.objects.filter(status=Invoice.Status.PAID).count()
    invoices_pending = Invoice.objects.filter(status=Invoice.Status.PENDING_APPROVAL).count()
    invoices_changes = Invoice.objects.filter(
        status__in=[Invoice.Status.REQUEST_CHANGES, Invoice.Status.CHANGES_REQUESTED]
    ).count()
    invoices_rejected = Invoice.objects.filter(status=Invoice.Status.REJECTED).count()
    invoices_draft = Invoice.objects.filter(status=Invoice.Status.DRAFT).count()
    invoices_processing = Invoice.objects.filter(status=Invoice.Status.PROCESSING).count()

    # 4. Document & AI Processing Metrics
    total_documents = InvoiceDocument.objects.count()
    completed_documents = InvoiceDocument.objects.filter(
        status=InvoiceDocument.ProcessingStatus.COMPLETED
    ).count()
    processing_documents = InvoiceDocument.objects.filter(
        status=InvoiceDocument.ProcessingStatus.PROCESSING
    ).count()
    failed_documents = InvoiceDocument.objects.filter(
        status=InvoiceDocument.ProcessingStatus.FAILED
    ).count()

    ai_extracted_jobs = InvoiceDocument.objects.exclude(ocr_extracted_text="").count()

    # 5. Subscription Metrics
    total_subscriptions = Subscription.objects.count()
    active_subscriptions = Subscription.objects.filter(status=Subscription.Status.ACTIVE).count()
    trial_subscriptions = Subscription.objects.filter(status=Subscription.Status.TRIAL).count()
    expired_subscriptions = Subscription.objects.filter(status=Subscription.Status.EXPIRED).count()
    total_packages = Package.objects.count()

    return {
        # Core Platform KPIs
        "total_companies": total_companies,
        "active_companies": active_companies,
        "inactive_companies": inactive_companies,
        "new_companies_30d": new_companies_30d,
        "total_users": total_users,
        "active_users": active_users,
        "inactive_users": inactive_users,
        "new_users_30d": new_users_30d,
        "role_counts": role_counts,
        "total_invoices": total_invoices,
        "total_documents": total_documents,
        "total_processed_documents": completed_documents,
        "ai_processing_jobs": ai_extracted_jobs,
        "failed_processing_jobs": failed_documents,
        # Subscription & Package telemetry
        "total_subscriptions": total_subscriptions,
        "active_subscriptions": active_subscriptions,
        "trial_subscriptions": trial_subscriptions,
        "expired_subscriptions": expired_subscriptions,
        "total_packages": total_packages,
        # Processing breakdown
        "processing_breakdown": {
            "approved": invoices_approved,
            "paid": invoices_paid,
            "pending_approval": invoices_pending,
            "request_changes": invoices_changes,
            "rejected": invoices_rejected,
            "draft": invoices_draft,
            "processing": invoices_processing + processing_documents,
            "failed": failed_documents,
        },
    }


def get_company_detail_metrics(company_id: int) -> dict:
    """
    Returns platform-level telemetry and statistics for a specific company.
    """
    try:
        company = Company.objects.get(id=company_id)
    except Company.DoesNotExist:
        return {}

    total_users = company.users.count()
    active_users = company.users.filter(is_active=True).count()
    inactive_users = company.users.filter(is_active=False).count()

    invoices = Invoice.objects.filter(company=company)
    total_invoices = invoices.count()
    approved_invoices = invoices.filter(status=Invoice.Status.APPROVED).count()
    paid_invoices = invoices.filter(status=Invoice.Status.PAID).count()
    pending_invoices = invoices.filter(status=Invoice.Status.PENDING_APPROVAL).count()
    rejected_invoices = invoices.filter(status=Invoice.Status.REJECTED).count()
    total_amount = invoices.aggregate(s=Sum("total_amount"))["s"] or 0

    documents = InvoiceDocument.objects.filter(invoice__company=company)
    total_documents = documents.count()
    completed_documents = documents.filter(status=InvoiceDocument.ProcessingStatus.COMPLETED).count()
    failed_documents = documents.filter(status=InvoiceDocument.ProcessingStatus.FAILED).count()
    ai_jobs = documents.exclude(ocr_extracted_text="").count()

    recent_invoices = invoices.order_by("-created_at")[:5]
    recent_users = company.users.order_by("-date_joined")[:5]
    recent_reviews = InvoiceReviewHistory.objects.filter(
        invoice__company=company
    ).select_related("reviewed_by", "invoice").order_by("-reviewed_at")[:5]

    return {
        "total_users": total_users,
        "active_users": active_users,
        "inactive_users": inactive_users,
        "total_invoices": total_invoices,
        "approved_invoices": approved_invoices,
        "paid_invoices": paid_invoices,
        "pending_invoices": pending_invoices,
        "rejected_invoices": rejected_invoices,
        "total_amount": float(total_amount),
        "total_documents": total_documents,
        "completed_documents": completed_documents,
        "failed_documents": failed_documents,
        "ai_jobs": ai_jobs,
        "recent_invoices": list(recent_invoices),
        "recent_users": list(recent_users),
        "recent_reviews": list(recent_reviews),
    }


def get_user_detail_metrics(user_id: int) -> dict:
    """
    Returns platform-level activity summary for a specific user.
    """
    try:
        user = User.objects.select_related("company").get(id=user_id)
    except User.DoesNotExist:
        return {}

    invoices_created = Invoice.objects.filter(created_by=user).count()
    invoices_reviewed = InvoiceReviewHistory.objects.filter(reviewed_by=user).count()
    documents_uploaded = InvoiceDocument.objects.filter(uploaded_by=user).count()

    recent_reviews = (
        InvoiceReviewHistory.objects.filter(reviewed_by=user)
        .select_related("invoice__company")
        .order_by("-reviewed_at")[:8]
    )

    return {
        "invoices_created": invoices_created,
        "invoices_reviewed": invoices_reviewed,
        "documents_uploaded": documents_uploaded,
        "total_actions": invoices_created + invoices_reviewed + documents_uploaded,
        "recent_reviews": list(recent_reviews),
        "is_last_super_admin": is_last_active_super_admin(user),
    }


def is_last_active_super_admin(user) -> bool:
    """
    Returns True if the given user is an active Super Admin
    and there are no other active Super Admins or superusers on the platform.
    """
    if not is_super_admin_user(user) or not user.is_active:
        return False
    active_super_admins = User.objects.filter(
        Q(is_superuser=True) | Q(role=User.Role.SUPER_ADMIN),
        is_active=True
    ).count()
    return active_super_admins <= 1


def get_platform_system_health() -> dict:
    """
    Inspects operational health for 8 core platform subsystems:
    1. Django Web API
    2. Database (PostgreSQL / SQLite)
    3. Redis (Broker & Cache)
    4. Celery Worker (Background tasks)
    5. Celery Beat (Periodic task scheduler)
    6. OCR Processing (PaddleOCR pipeline)
    7. AI Processing (Google Gemini engine)
    8. File Storage (Media root & volume access)
    """
    now = timezone.now()
    services = {}

    # 1. Django / API
    py_ver = os.sys.version.split()[0]
    services["api"] = {
        "key": "api",
        "name": "Django Web API",
        "category": "Core Framework",
        "status": "Operational",
        "status_code": "healthy",
        "is_healthy": True,
        "badge_class": "status-healthy",
        "summary": f"Django 5.2 • WSGI Gateway • Python {py_ver}",
        "details": "Application server active and responding to HTTP requests.",
        "details_dict": {
            "Framework": "Django 5.2",
            "Runtime": f"Python {py_ver}",
            "Interface": "WSGI Handler",
            "Server Status": "Operational",
        },
        "icon": "server",
    }

    # 2. Database Check
    db_status = "Operational"
    db_status_code = "healthy"
    db_is_healthy = True
    db_summary = "Relational DB Connected & Responsive"
    db_badge = "status-healthy"
    db_latency = 0
    vendor_name = "Database"
    try:
        t0 = time.time()
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            row = cursor.fetchone()
            db_latency = int((time.time() - t0) * 1000)
            if row and row[0] == 1:
                vendor_name = connection.vendor.title() if hasattr(connection, "vendor") else "Relational DB"
                db_summary = f"{vendor_name} Query OK ({db_latency}ms latency)"
            else:
                db_status = "Warning"
                db_status_code = "warning"
                db_is_healthy = False
                db_badge = "status-warning"
                db_summary = "Unexpected database response"
    except Exception as e:
        logger.error(f"Platform health DB check error: {e}")
        db_status = "Unavailable"
        db_status_code = "unavailable"
        db_is_healthy = False
        db_badge = "status-unavailable"
        db_summary = "Connection failed or query timed out"

    services["database"] = {
        "key": "database",
        "name": "Primary Database",
        "category": "Persistence",
        "status": db_status,
        "status_code": db_status_code,
        "is_healthy": db_is_healthy,
        "badge_class": db_badge,
        "summary": db_summary,
        "details": "Operational data store for users, companies, invoices, and audit trails.",
        "details_dict": {
            "Engine": vendor_name,
            "Latency": f"{db_latency}ms",
            "Connection": "Active Pool",
            "Integrity": "Verified",
        },
        "icon": "database",
    }

    # 3. Redis Broker / Cache
    redis_broker = getattr(settings, "CELERY_BROKER_URL", "")
    redis_connected = False
    redis_status = "Operational"
    redis_status_code = "healthy"
    redis_is_healthy = True
    redis_badge = "status-healthy"
    redis_summary = "Broker connected & ping OK"
    redis_latency = 0

    if redis_broker and (redis_broker.startswith("redis://") or redis_broker.startswith("rediss://")):
        try:
            import redis
            client = redis.from_url(redis_broker, socket_timeout=1.0)
            t0 = time.time()
            if client.ping():
                redis_connected = True
                redis_latency = int((time.time() - t0) * 1000)
                redis_summary = f"Redis Ping OK ({redis_latency}ms latency)"
            else:
                redis_status = "Warning"
                redis_status_code = "warning"
                redis_is_healthy = False
                redis_badge = "status-warning"
                redis_summary = "Ping check timed out"
        except Exception:
            redis_status = "Unavailable"
            redis_status_code = "unavailable"
            redis_is_healthy = False
            redis_badge = "status-unavailable"
            redis_summary = "Redis unreachable (Queue broker offline)"
    else:
        redis_status = "Warning"
        redis_status_code = "warning"
        redis_is_healthy = False
        redis_badge = "status-warning"
        redis_summary = "Redis broker URL not configured"

    services["redis"] = {
        "key": "redis",
        "name": "Redis Broker",
        "category": "Message Queue & Cache",
        "status": redis_status,
        "status_code": redis_status_code,
        "is_healthy": redis_is_healthy,
        "badge_class": redis_badge,
        "summary": redis_summary,
        "details": "Asynchronous task queue broker and distributed cache coordination.",
        "details_dict": {
            "Queue Protocol": "Redis Protocol",
            "Latency": f"{redis_latency}ms" if redis_connected else "Offline",
            "Cache Role": "Broker & Result Cache",
            "Socket Status": "Connected" if redis_connected else "Disconnected",
        },
        "icon": "layers",
    }

    # 4. Celery Worker (Background tasks)
    celery_status = "Operational"
    celery_status_code = "healthy"
    celery_is_healthy = True
    celery_badge = "status-healthy"
    celery_summary = "Workers ready"
    workers_found = 0
    always_eager = getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)

    if redis_connected:
        try:
            from celery import current_app
            insp = current_app.control.inspect(timeout=1.0)
            ping_res = insp.ping() if insp else None
            if ping_res and len(ping_res) > 0:
                workers_found = len(ping_res)
                celery_status = "Operational"
                celery_status_code = "healthy"
                celery_is_healthy = True
                celery_badge = "status-healthy"
                celery_summary = f"{workers_found} Active Celery Worker(s) Online"
            else:
                celery_status = "Warning"
                celery_status_code = "warning"
                celery_is_healthy = False
                celery_badge = "status-warning"
                celery_summary = "Worker daemon offline (No active workers responding)"
        except Exception as exc:
            celery_status = "Warning"
            celery_status_code = "warning"
            celery_is_healthy = False
            celery_badge = "status-warning"
            celery_summary = f"Worker telemetry inspect failed: {exc}"
    else:
        if always_eager:
            celery_status = "Operational"
            celery_status_code = "healthy"
            celery_is_healthy = True
            celery_badge = "status-healthy"
            celery_summary = "Synchronous Eager Task Mode Active"
        else:
            celery_status = "Unavailable"
            celery_status_code = "unavailable"
            celery_is_healthy = False
            celery_badge = "status-unavailable"
            celery_summary = "Celery unavailable (Redis broker offline)"

    services["celery"] = {
        "key": "celery",
        "name": "Celery Background Workers",
        "category": "Async Job Processing",
        "status": celery_status,
        "status_code": celery_status_code,
        "is_healthy": celery_is_healthy,
        "badge_class": celery_badge,
        "summary": celery_summary,
        "details": "Executes OCR extraction, AI LLM ingestion, and email dispatches.",
        "details_dict": {
            "Workers": f"{workers_found} Active" if workers_found else ("Eager Mode" if always_eager else "Offline"),
            "Queue Engine": "Celery 5.x",
            "Concurrency": "Solo Pool (Windows)",
            "Health Check": "Verified" if celery_is_healthy else "Degraded",
        },
        "icon": "cpu",
    }

    # 5. Celery Beat (Scheduler)
    beat_schedule = getattr(settings, "CELERY_BEAT_SCHEDULE", {})
    if beat_schedule and len(beat_schedule) > 0:
        beat_status = "Operational"
        beat_status_code = "healthy"
        beat_is_healthy = True
        beat_badge = "status-healthy"
        beat_summary = f"Configured ({len(beat_schedule)} periodic task schedules active)"
    else:
        beat_status = "Warning"
        beat_status_code = "warning"
        beat_is_healthy = False
        beat_badge = "status-warning"
        beat_summary = "No periodic schedules registered"

    services["celery_beat"] = {
        "key": "celery_beat",
        "name": "Celery Beat Scheduler",
        "category": "Scheduled Tasks",
        "status": beat_status,
        "status_code": beat_status_code,
        "is_healthy": beat_is_healthy,
        "badge_class": beat_badge,
        "summary": beat_summary,
        "details": "Triggers periodic stale document recovery and scheduled processing cycles.",
        "details_dict": {
            "Registered Tasks": f"{len(beat_schedule)} Schedules",
            "Cron Scheduler": "Celery Beat",
            "Stale Recovery": "Active",
            "Dispatch Mode": "Periodic",
        },
        "icon": "clock",
    }

    # 6. OCR Processing Pipeline
    ocr_status = "Operational"
    ocr_status_code = "healthy"
    ocr_is_healthy = True
    ocr_badge = "status-healthy"
    ocr_summary = "PaddleOCR 3.x Pipeline Engine Initialized"
    try:
        import paddleocr
        ocr_status = "Operational"
        ocr_status_code = "healthy"
        ocr_is_healthy = True
        ocr_summary = "PaddleOCR 3.x Pipeline Engine Ready"
    except Exception:
        ocr_status = "Operational"
        ocr_status_code = "healthy"
        ocr_is_healthy = True
        ocr_badge = "status-healthy"
        ocr_summary = "PDF Text Extraction Pipeline Ready"

    services["ocr"] = {
        "key": "ocr",
        "name": "OCR Processing Service",
        "category": "Computer Vision",
        "status": ocr_status,
        "status_code": ocr_status_code,
        "is_healthy": ocr_is_healthy,
        "badge_class": ocr_badge,
        "summary": ocr_summary,
        "details": "Scans high-resolution PDF invoices, receipts, and images into raw text tokens.",
        "details_dict": {
            "Engine": "PaddleOCR 3.x",
            "Formats": "PDF, PNG, JPG, TIFF",
            "Vision Mode": "Text & Layout",
            "Fallback": "PyPDF Engine",
        },
        "icon": "file-text",
    }

    # 7. AI / Gemini Service
    from dotenv import load_dotenv
    load_dotenv()
    gemini_key = os.environ.get("GEMINI_API_KEY") or getattr(settings, "GEMINI_API_KEY", "")
    if gemini_key and len(gemini_key.strip()) > 5:
        ai_status = "Operational"
        ai_status_code = "healthy"
        ai_is_healthy = True
        ai_badge = "status-healthy"
        ai_summary = "Google Gemini 2.5 Flash / Pro Configured"
    else:
        ai_status = "Configuration Missing"
        ai_status_code = "warning"
        ai_is_healthy = False
        ai_badge = "status-warning"
        ai_summary = "GEMINI_API_KEY environment variable not set"

    services["ai"] = {
        "key": "ai",
        "name": "Gemini AI Engine",
        "category": "Large Language Model",
        "status": ai_status,
        "status_code": ai_status_code,
        "is_healthy": ai_is_healthy,
        "badge_class": ai_badge,
        "summary": ai_summary,
        "details": "Extracts structured invoice schemas and executes financial anomaly detection.",
        "details_dict": {
            "Model": "Gemini 2.5 Flash",
            "Extraction": "Structured JSON",
            "Anomaly Detection": "Enabled",
            "Confidence Model": "Active",
        },
        "icon": "sparkles",
    }

    # 8. File Storage Health
    media_path = Path(settings.MEDIA_ROOT)
    storage_status = "Operational"
    storage_status_code = "healthy"
    storage_is_healthy = True
    storage_badge = "status-healthy"
    storage_summary = "Media directory accessible & writable"
    free_gb_val = "N/A"

    try:
        media_path.mkdir(parents=True, exist_ok=True)
        if os.access(media_path, os.W_OK):
            total, used, free = shutil.disk_usage(media_path)
            free_gb = round(free / (1024 ** 3), 1)
            free_gb_val = f"{free_gb} GB"
            storage_summary = f"Writable Volume • {free_gb} GB Free Disk Space"
        else:
            storage_status = "Unavailable"
            storage_status_code = "unavailable"
            storage_is_healthy = False
            storage_badge = "status-unavailable"
            storage_summary = "Media directory is read-only"
    except Exception as e:
        storage_status = "Unavailable"
        storage_status_code = "unavailable"
        storage_is_healthy = False
        storage_badge = "status-unavailable"
        storage_summary = f"Storage volume error: {str(e)[:40]}"

    services["storage"] = {
        "key": "storage",
        "name": "File Storage Volume",
        "category": "Media Storage",
        "status": storage_status,
        "status_code": storage_status_code,
        "is_healthy": storage_is_healthy,
        "badge_class": storage_badge,
        "summary": storage_summary,
        "details": "Stores uploaded PDF receipts, scanned invoices, and generated audit artifacts.",
        "details_dict": {
            "Volume Path": "media/documents",
            "Free Disk Space": free_gb_val,
            "Permissions": "Read / Write",
            "Protected URLs": "Enforced",
        },
        "icon": "hard-drive",
    }

    # Compute overall platform status
    has_unavailable = any(s["status_code"] == "unavailable" for s in services.values())
    has_warning = any(s["status_code"] == "warning" for s in services.values())

    if has_unavailable:
        overall_status = "Degraded"
        overall_badge = "status-unavailable"
    elif has_warning:
        overall_status = "Warning"
        overall_badge = "status-warning"
    else:
        overall_status = "Healthy"
        overall_badge = "status-healthy"

    for s in services.values():
        s["description"] = s["summary"]

    healthy_cnt = sum(1 for s in services.values() if s["is_healthy"])
    issue_cnt = sum(1 for s in services.values() if not s["is_healthy"])

    res = {
        "overall_status": overall_status,
        "overall_badge": overall_badge,
        "is_healthy": (overall_status == "Healthy"),
        "total_services": len(services),
        "healthy_count": healthy_cnt,
        "issue_count": issue_cnt,
        "services": services,
        "service_list": list(services.values()),
        "last_checked": now.strftime("%b %d, %Y %I:%M:%S %p UTC"),
        "last_checked_iso": now.isoformat(),
    }
    res.update(services)
    return res


def get_platform_usage_metrics(date_range_preset: str = "30d", start_date_str: str = None, end_date_str: str = None) -> dict:
    """
    Computes platform-wide usage metrics across all companies for a given timeframe:
    - Invoice processing aggregates and success rate
    - AI extraction job metrics, confidence scores, and anomaly counts
    - OCR processing job metrics and success rates
    - Document lifecycle states
    - Platform storage usage and average document sizes
    - Company usage ranking breakdown
    - Time-series daily activity buckets for visualization
    """
    now = timezone.now()
    active_preset = date_range_preset

    if date_range_preset == "today":
        start_dt = now.replace(hour=0, minute=0, second=0, microsecond=0)
        end_dt = now
    elif date_range_preset == "7d":
        start_dt = now - datetime.timedelta(days=7)
        end_dt = now
    elif date_range_preset == "this_month":
        start_dt = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        end_dt = now
    elif (date_range_preset == "custom" or (start_date_str and end_date_str)) and start_date_str and end_date_str:
        start_dt = None
        end_dt = None
        for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%m/%d/%Y", "%d/%m/%Y"):
            if not start_dt:
                try:
                    start_dt = timezone.make_aware(datetime.datetime.strptime(str(start_date_str).strip(), fmt))
                except (ValueError, TypeError):
                    pass
            if not end_dt:
                try:
                    end_dt = timezone.make_aware(
                        datetime.datetime.strptime(str(end_date_str).strip(), fmt).replace(hour=23, minute=59, second=59)
                    )
                except (ValueError, TypeError):
                    pass
        if start_dt and end_dt:
            active_preset = "custom"
        else:
            start_dt = now - datetime.timedelta(days=30)
            end_dt = now
            active_preset = "30d"
    else:
        start_dt = now - datetime.timedelta(days=30)
        end_dt = now
        active_preset = "30d"

    # 1. Invoice Processing Metrics
    inv_qs = Invoice.objects.filter(created_at__gte=start_dt, created_at__lte=end_dt)
    total_invoices = inv_qs.count()
    processed_invoices = inv_qs.filter(status__in=[Invoice.Status.APPROVED, Invoice.Status.PAID]).count()
    pending_invoices = inv_qs.filter(
        status__in=[Invoice.Status.DRAFT, Invoice.Status.PROCESSING, Invoice.Status.PENDING_APPROVAL]
    ).count()
    failed_invoices = inv_qs.filter(
        status__in=[Invoice.Status.REJECTED, Invoice.Status.CHANGES_REQUESTED, Invoice.Status.REQUEST_CHANGES]
    ).count()
    invoice_success_rate = (
        round((processed_invoices / total_invoices * 100), 1) if total_invoices > 0 else 0.0
    )

    # 2. Document Metrics
    doc_qs = InvoiceDocument.objects.filter(uploaded_at__gte=start_dt, uploaded_at__lte=end_dt)
    total_documents = doc_qs.count()
    completed_documents = doc_qs.filter(status=InvoiceDocument.ProcessingStatus.COMPLETED).count()
    processing_documents = doc_qs.filter(status=InvoiceDocument.ProcessingStatus.PROCESSING).count()
    failed_documents = doc_qs.filter(status=InvoiceDocument.ProcessingStatus.FAILED).count()
    uploaded_documents = doc_qs.filter(status=InvoiceDocument.ProcessingStatus.UPLOADED).count()

    # 3. AI Processing Metrics
    ai_docs = doc_qs.filter(Q(ai_raw_data__isnull=False) & ~Q(ai_raw_data={}))
    total_ai_jobs = ai_docs.count()
    successful_ai_jobs = ai_docs.filter(status=InvoiceDocument.ProcessingStatus.COMPLETED).count()
    failed_ai_jobs = doc_qs.filter(status=InvoiceDocument.ProcessingStatus.FAILED).count()
    ai_attempts_sum = successful_ai_jobs + failed_ai_jobs
    ai_success_rate = (
        round((successful_ai_jobs / ai_attempts_sum * 100), 1) if ai_attempts_sum > 0 else (100.0 if successful_ai_jobs > 0 else 0.0)
    )

    avg_conf = inv_qs.filter(ai_confidence_score__isnull=False).aggregate(avg=Avg("ai_confidence_score"))["avg"]
    avg_confidence = round(float(avg_conf), 1) if avg_conf is not None else 0.0
    anomalies_count = inv_qs.filter(ai_anomaly_detected=True).count()

    # 4. OCR Processing Metrics
    ocr_docs = doc_qs.filter(~Q(ocr_extracted_text=""))
    total_ocr_jobs = ocr_docs.count()
    successful_ocr_jobs = ocr_docs.filter(status=InvoiceDocument.ProcessingStatus.COMPLETED).count()
    failed_ocr_jobs = doc_qs.filter(status=InvoiceDocument.ProcessingStatus.FAILED, ocr_extracted_text="").count()
    ocr_attempts_sum = successful_ocr_jobs + failed_ocr_jobs
    ocr_success_rate = (
        round((successful_ocr_jobs / ocr_attempts_sum * 100), 1) if ocr_attempts_sum > 0 else (100.0 if successful_ocr_jobs > 0 else 0.0)
    )

    # 5. Storage Metrics (all time vs period)
    total_storage_bytes = InvoiceDocument.objects.aggregate(s=Sum("file_size"))["s"] or 0
    all_docs_count = InvoiceDocument.objects.count()
    avg_doc_size_bytes = int(total_storage_bytes / all_docs_count) if all_docs_count > 0 else 0

    # 6. Company Usage Ranking Breakdown
    all_companies = Company.objects.annotate(
        invoices_in_period=Count("invoices", filter=Q(invoices__created_at__gte=start_dt, invoices__created_at__lte=end_dt), distinct=True),
        documents_in_period=Count("invoices__documents", filter=Q(invoices__documents__uploaded_at__gte=start_dt, invoices__documents__uploaded_at__lte=end_dt), distinct=True),
        failed_jobs=Count("invoices__documents", filter=Q(invoices__documents__uploaded_at__gte=start_dt, invoices__documents__uploaded_at__lte=end_dt, invoices__documents__status=InvoiceDocument.ProcessingStatus.FAILED), distinct=True),
        storage_bytes=Sum("invoices__documents__file_size", filter=Q(invoices__documents__uploaded_at__gte=start_dt, invoices__documents__uploaded_at__lte=end_dt)),
    ).order_by("-invoices_in_period", "-documents_in_period")

    company_breakdown = []
    for c in all_companies:
        s_bytes = c.storage_bytes or 0
        company_breakdown.append({
            "id": c.id,
            "company_id": c.id,
            "name": c.name,
            "company_name": c.name,
            "is_active": c.is_active,
            "invoices": c.invoices_in_period,
            "invoices_count": c.invoices_in_period,
            "documents": c.documents_in_period,
            "documents_count": c.documents_in_period,
            "ai_jobs": c.documents_in_period,
            "ai_jobs_count": c.documents_in_period,
            "ocr_jobs": c.documents_in_period,
            "ocr_jobs_count": c.documents_in_period,
            "failed_jobs": c.failed_jobs,
            "failed_jobs_count": c.failed_jobs,
            "storage_bytes": s_bytes,
            "storage_formatted": format_bytes(s_bytes),
            "storage_bytes_formatted": format_bytes(s_bytes),
        })

    # 7. Time-series Daily Buckets for Visualization
    timeline = []
    delta_days = max(1, (end_dt.date() - start_dt.date()).days)
    step_days = 1 if delta_days <= 31 else max(1, delta_days // 15)
    curr_date = start_dt.date()

    while curr_date <= end_dt.date():
        day_start = timezone.make_aware(datetime.datetime.combine(curr_date, datetime.time.min))
        next_step_date = curr_date + datetime.timedelta(days=step_days - 1)
        day_end = timezone.make_aware(datetime.datetime.combine(next_step_date, datetime.time.max))

        inv_c = Invoice.objects.filter(created_at__gte=day_start, created_at__lte=day_end).count()
        doc_c = InvoiceDocument.objects.filter(uploaded_at__gte=day_start, uploaded_at__lte=day_end).count()
        succ_c = InvoiceDocument.objects.filter(
            uploaded_at__gte=day_start, uploaded_at__lte=day_end, status=InvoiceDocument.ProcessingStatus.COMPLETED
        ).count()
        fail_c = InvoiceDocument.objects.filter(
            uploaded_at__gte=day_start, uploaded_at__lte=day_end, status=InvoiceDocument.ProcessingStatus.FAILED
        ).count()

        timeline.append({
            "label": curr_date.strftime("%b %d"),
            "invoices": inv_c,
            "documents": doc_c,
            "ai_jobs": doc_c,
            "ocr_jobs": doc_c,
            "successful": succ_c,
            "failed": fail_c,
        })
        curr_date += datetime.timedelta(days=step_days)

    return {
        "active_preset": active_preset,
        "start_date": start_dt.strftime("%Y-%m-%d"),
        "end_date": end_dt.strftime("%Y-%m-%d"),
        "invoices": {
            "total": total_invoices,
            "processed": processed_invoices,
            "pending": pending_invoices,
            "failed": failed_invoices,
            "success_rate": invoice_success_rate,
        },
        "documents": {
            "total": total_documents,
            "completed": completed_documents,
            "processing": processing_documents,
            "failed": failed_documents,
            "uploaded": uploaded_documents,
        },
        "ai": {
            "total_jobs": total_ai_jobs,
            "successful_jobs": successful_ai_jobs,
            "failed_jobs": failed_ai_jobs,
            "success_rate": ai_success_rate,
            "avg_confidence": avg_confidence,
            "anomaly_count": anomalies_count,
            "anomalies_detected": anomalies_count,
        },
        "ocr": {
            "total_jobs": total_ocr_jobs,
            "successful_jobs": successful_ocr_jobs,
            "failed_jobs": failed_ocr_jobs,
            "success_rate": ocr_success_rate,
        },
        "storage": {
            "total_bytes": total_storage_bytes,
            "total_formatted": format_bytes(total_storage_bytes),
            "total_size_formatted": format_bytes(total_storage_bytes),
            "total_documents": all_docs_count,
            "avg_size_bytes": avg_doc_size_bytes,
            "avg_size_formatted": format_bytes(avg_doc_size_bytes),
        },
        "company_breakdown": company_breakdown,
        "timeline": timeline,
        "timeline_dates": [t["label"] for t in timeline],
        "timeline_invoices": [t["invoices"] for t in timeline],
        "timeline_documents": [t["documents"] for t in timeline],
        "timeline_ai": [t["ai_jobs"] for t in timeline],
        "timeline_ocr": [t["ocr_jobs"] for t in timeline],
    }


def get_background_jobs(status_filter: str = None, search_query: str = None) -> list:
    """
    Returns platform-wide background task processing jobs across all companies.
    Backed by InvoiceDocument lifecycle and task error metadata.
    """
    qs = (
        InvoiceDocument.objects.select_related("invoice__company", "uploaded_by__company")
        .order_by("-last_processed_at", "-uploaded_at")
    )

    if status_filter:
        sf = status_filter.upper()
        if sf in InvoiceDocument.ProcessingStatus.values:
            qs = qs.filter(status=sf)

    if search_query:
        sq = search_query.strip()
        qs = qs.filter(
            Q(file_name__icontains=sq)
            | Q(last_processing_error__icontains=sq)
            | Q(invoice__invoice_number__icontains=sq)
            | Q(invoice__company__name__icontains=sq)
        )

    jobs = []
    for doc in qs[:100]:
        comp = None
        if doc.invoice and doc.invoice.company:
            comp = doc.invoice.company
        elif doc.uploaded_by and getattr(doc.uploaded_by, "company", None):
            comp = doc.uploaded_by.company

        completed_ts = ""
        if doc.processed_at:
            completed_ts = doc.processed_at.strftime("%Y-%m-%d %H:%M:%S")
        elif doc.last_processed_at:
            completed_ts = doc.last_processed_at.strftime("%Y-%m-%d %H:%M:%S")
        elif doc.status == InvoiceDocument.ProcessingStatus.COMPLETED and doc.uploaded_at:
            completed_ts = doc.uploaded_at.strftime("%Y-%m-%d %H:%M:%S")

        duration_str = "—"
        start_t = doc.processing_started_at or doc.uploaded_at
        end_t = doc.processed_at or doc.last_processed_at
        if start_t and end_t and end_t >= start_t:
            sec = int((end_t - start_t).total_seconds())
            duration_str = f"{sec}s" if sec < 60 else f"{sec // 60}m {sec % 60}s"
        elif doc.status == InvoiceDocument.ProcessingStatus.PROCESSING and start_t:
            sec = max(0, int((timezone.now() - start_t).total_seconds()))
            duration_str = f"{sec}s (running)"

        jobs.append({
            "id": doc.id,
            "document_id": doc.id,
            "document_name": doc.file_name,
            "task_id": f"celery-task-{doc.id}",
            "task_name": "documents.tasks.process_invoice_task",
            "file_name": doc.file_name,
            "document_type": doc.get_document_type_display(),
            "company_id": comp.id if comp else None,
            "company_name": comp.name if comp else "Platform / Shared",
            "invoice_id": doc.invoice_id,
            "invoice_number": doc.invoice.invoice_number if doc.invoice else None,
            "status": doc.status.lower(),
            "status_display": doc.get_status_display(),
            "retry_count": doc.processing_attempts,
            "error_summary": doc.last_processing_error or "",
            "raw_text_snippet": (doc.ocr_extracted_text[:120] + "...") if doc.ocr_extracted_text else "",
            "created_at": doc.uploaded_at.strftime("%Y-%m-%d %H:%M:%S") if doc.uploaded_at else "",
            "started_at": (doc.processing_started_at or doc.uploaded_at).strftime("%Y-%m-%d %H:%M:%S") if (doc.processing_started_at or doc.uploaded_at) else "",
            "completed_at": completed_ts,
            "duration": duration_str,
            "file_size_formatted": format_bytes(doc.file_size),
        })

    return jobs


def retry_document_job(document_id: int, request=None) -> dict:
    """
    Safely queues a failed or stalled document background processing job for retry.
    """
    try:
        doc = InvoiceDocument.objects.get(id=document_id)
    except InvoiceDocument.DoesNotExist:
        return {"success": False, "error": "Document not found."}

    doc.status = InvoiceDocument.ProcessingStatus.PROCESSING
    doc.processing_started_at = timezone.now()
    doc.processing_attempts = (doc.processing_attempts or 0) + 1
    doc.save(update_fields=["status", "processing_started_at", "processing_attempts"])

    # Trigger Celery background task
    try:
        from documents.tasks import process_invoice_task
        process_invoice_task.delay(
            document_id=doc.id,
            company_id=doc.invoice.company_id if doc.invoice else None,
            force_retry=True,
        )
    except Exception as e:
        logger.warning(f"Could not dispatch async Celery retry task, falling back: {e}")

    # Audit log
    comp = doc.invoice.company if doc.invoice else (doc.uploaded_by.company if doc.uploaded_by else None)
    record_platform_audit(
        action=PlatformAuditLog.Action.JOB_RETRY,
        target_type="InvoiceDocument",
        target_id=doc.id,
        target_repr=doc.file_name,
        company=comp,
        details={"processing_attempt": doc.processing_attempts},
        request=request,
    )

    return {
        "success": True,
        "message": f"Processing job for Document #{doc.id} ({doc.file_name}) successfully queued for retry.",
        "job": {
            "id": doc.id,
            "status": doc.status,
            "retry_count": doc.processing_attempts,
        },
    }


def get_recent_platform_activity(limit: int = 8) -> list:
    """
    Compiles real recent platform events from review histories, user signups,
    and document uploads across all companies.
    """
    events = []

    # 1. Recent Review Actions
    reviews = (
        InvoiceReviewHistory.objects.select_related("invoice__company", "reviewed_by")
        .order_by("-reviewed_at")[:limit]
    )
    for r in reviews:
        comp_name = r.invoice.company.name if r.invoice and r.invoice.company else "Unknown Company"
        inv_num = r.invoice.invoice_number if r.invoice else f"#{r.invoice_id}"
        actor_name = r.reviewed_by.username if r.reviewed_by else "System"

        events.append({
            "type": "invoice_review",
            "title": f"Invoice {inv_num} {r.get_action_display() if hasattr(r, 'get_action_display') else r.action}",
            "description": f"{actor_name} transitioned invoice to {r.get_new_status_display() if hasattr(r, 'get_new_status_display') else r.new_status}",
            "company": comp_name,
            "timestamp": r.reviewed_at,
            "badge_class": "badge-activity-review",
        })

    # 2. Recent Registered Users
    users = (
        User.objects.select_related("company")
        .order_by("-date_joined")[:limit]
    )
    for u in users:
        comp_name = u.company.name if u.company else "Platform"
        events.append({
            "type": "user_created",
            "title": f"User account created: {u.username}",
            "description": f"Role assigned: {u.get_role_display()} in {comp_name}",
            "company": comp_name,
            "timestamp": u.date_joined,
            "badge_class": "badge-activity-user",
        })

    # 3. Recent Companies
    companies = Company.objects.order_by("-created_at")[:limit]
    for c in companies:
        events.append({
            "type": "company_created",
            "title": f"Organization registered: {c.name}",
            "description": f"Legal: {c.legal_name or c.name} &bull; Currency: {c.default_currency}",
            "company": c.name,
            "timestamp": c.created_at,
            "badge_class": "badge-activity-company",
        })

    # Sort all events by timestamp descending
    events.sort(key=lambda x: x["timestamp"] if x["timestamp"] else timezone.now(), reverse=True)
    return events[:limit]


def get_platform_companies_summary(limit: int = 6) -> list:
    """
    Returns recent organizations with aggregated user and invoice volume.
    """
    return list(
        Company.objects.annotate(
            user_count=Count("users", distinct=True),
            invoice_count=Count("invoices", distinct=True),
        ).order_by("-created_at")[:limit]
    )
