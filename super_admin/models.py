import datetime
from decimal import Decimal
from django.db import models
from django.utils import timezone
from django.utils.text import slugify


class PlatformSetting(models.Model):
    """
    Platform-wide Global Configuration Settings (Singleton Model).
    Stores runtime-configurable settings across 5 core categories:
    1. General Platform Settings
    2. AI & OCR Configuration
    3. Security Policies
    4. Email & Notification Providers
    5. Document & Storage Settings
    """
    # 1. General Platform Settings
    platform_name = models.CharField(
        max_length=150,
        default="AI Invoice Assistant",
        help_text="Global platform brand / display name shown in navigation and system emails.",
    )
    support_email = models.EmailField(
        default="support@ai-invoice-assistant.com",
        help_text="Primary support email address for user assistance and contact inquiries.",
    )
    support_phone = models.CharField(
        max_length=50,
        blank=True,
        default="+1 (555) 019-2834",
        help_text="Public support or helpline contact number.",
    )
    default_timezone = models.CharField(
        max_length=60,
        default="UTC",
        help_text="Default platform timezone for audit logs and system date-time displays.",
    )
    date_format = models.CharField(
        max_length=30,
        default="YYYY-MM-DD",
        choices=[
            ("YYYY-MM-DD", "YYYY-MM-DD (2026-10-09)"),
            ("DD/MM/YYYY", "DD/MM/YYYY (09/10/2026)"),
            ("MM/DD/YYYY", "MM/DD/YYYY (10/09/2026)"),
            ("DD-MMM-YYYY", "DD-MMM-YYYY (09-Oct-2026)"),
        ],
        help_text="System-wide standard date format preference.",
    )
    default_currency = models.CharField(
        max_length=10,
        default="USD",
        choices=[
            ("USD", "USD ($) - US Dollar"),
            ("EUR", "EUR (€) - Euro"),
            ("GBP", "GBP (£) - British Pound"),
            ("INR", "INR (₹) - Indian Rupee"),
            ("CAD", "CAD ($) - Canadian Dollar"),
            ("AUD", "AUD ($) - Australian Dollar"),
        ],
        help_text="Default baseline currency code for newly provisioned tenant organizations.",
    )

    GEMINI_MODEL_CHOICES = [
        ("gemini-3.8-flash", "Gemini 3.8 Flash"),
        ("gemini-3.7-flash", "Gemini 3.7 Flash"),
        ("gemini-3.6-flash", "Gemini 3.6 Flash"),
        ("gemini-3.5-flash", "Gemini 3.5 Flash"),
        ("gemini-3.5-flash-lite", "Gemini 3.5 Flash Lite"),
        ("gemini-3.1-pro", "Gemini 3.1 Pro"),
        ("gemini-3.1-flash-lite", "Gemini 3.1 Flash Lite"),
        ("gemini-3-flash", "Gemini 3 Flash"),
        ("gemini-2.5-pro", "Gemini 2.5 Pro"),
        ("gemini-2.5-flash", "Gemini 2.5 Flash"),
        ("gemini-2.5-flash-lite", "Gemini 2.5 Flash Lite"),
        ("gemini-2-flash", "Gemini 2 Flash"),
        ("gemini-2-flash-lite", "Gemini 2 Flash Lite"),
        ("gemini-4-argon", "Gemini 4 Argon"),
        ("gemini-2.0-flash", "Gemini 2.0 Flash"),
        ("gemini-2.0-flash-lite", "Gemini 2.0 Flash Lite"),
        ("gemini-flash-latest", "Gemini Flash Latest"),
    ]

    # 2. AI & OCR Configuration
    gemini_model = models.CharField(
        max_length=60,
        default="gemini-3.5-flash",
        choices=GEMINI_MODEL_CHOICES,
        help_text="Primary Google GenAI model used by background workers to parse invoice OCR text.",
    )
    min_confidence_threshold = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("70.00"),
        help_text="Minimum validation confidence percentage (0-100) below which an invoice is flagged for review.",
    )
    auto_flag_anomalies = models.BooleanField(
        default=True,
        help_text="Automatically flag invoices when math discrepancies or missing required fields are identified.",
    )
    max_ai_retries = models.PositiveIntegerField(
        default=3,
        help_text="Maximum candidate model fallback attempts before marking an extraction task failed.",
    )

    # 3. Security Policies
    session_timeout_minutes = models.PositiveIntegerField(
        default=60,
        help_text="Inactivity session lifetime in minutes for web portal users (15 - 1440 mins).",
    )
    max_login_attempts = models.PositiveIntegerField(
        default=5,
        help_text="Maximum consecutive failed login attempts before rate-limiting applies.",
    )
    require_strong_passwords = models.BooleanField(
        default=True,
        help_text="Enforce complex password requirements (minimum 8 characters with mixed characters).",
    )
    require_mfa_for_admins = models.BooleanField(
        default=False,
        help_text="Enforce multi-factor authentication (MFA) verification for Tenant Administrators.",
    )

    # 4. Email & Notification Providers
    email_backend_type = models.CharField(
        max_length=30,
        default="SMTP",
        choices=[
            ("SMTP", "SMTP Server (Standard Delivery)"),
            ("CONSOLE", "Console Log (Development / Debugging)"),
            ("IN_MEMORY", "In-Memory / Dummy Backend (Automated Testing)"),
        ],
        help_text="Active email transport engine. Takes effect immediately for new notifications.",
    )
    smtp_host = models.CharField(
        max_length=255,
        default="smtp.gmail.com",
        help_text="Outbound SMTP hostname or server IP address.",
    )
    smtp_port = models.PositiveIntegerField(
        default=587,
        help_text="SMTP port (typically 587 for TLS, 465 for SSL, or 25).",
    )
    smtp_username = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="SMTP authentication username / sender account.",
    )
    smtp_password = models.CharField(
        max_length=255,
        blank=True,
        default="",
        help_text="SMTP account password or app password (stored securely, masked in UI).",
    )
    smtp_use_tls = models.BooleanField(
        default=True,
        help_text="Enable STARTTLS encryption connection protocol.",
    )
    smtp_use_ssl = models.BooleanField(
        default=False,
        help_text="Enable direct SSL/TLS encryption protocol.",
    )
    default_from_email = models.CharField(
        max_length=255,
        default="AI Invoice Assistant <noreply@ai-invoice-assistant.local>",
        help_text="Default 'From' address displayed in recipient mail clients.",
    )

    # 5. Document & Storage Settings
    max_upload_size_mb = models.PositiveIntegerField(
        default=25,
        help_text="Maximum allowable file size per uploaded invoice document in Megabytes (1 - 100 MB).",
    )
    allowed_file_extensions = models.CharField(
        max_length=255,
        default=".pdf, .png, .jpg, .jpeg, .tiff, .tif",
        help_text="Comma-separated allowed file extensions (must begin with a dot, e.g. .pdf, .png).",
    )
    document_retention_days = models.PositiveIntegerField(
        default=365,
        help_text="Automated document retention archive period in days (0 for permanent retention).",
    )
    storage_backend_type = models.CharField(
        max_length=30,
        default="LOCAL",
        choices=[
            ("LOCAL", "Local File Storage (Default System Media Directory)"),
            ("S3_COMPATIBLE", "Amazon S3 / S3-Compatible Cloud Storage"),
        ],
        help_text="Document file storage destination.",
    )

    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Platform Setting"
        verbose_name_plural = "Platform Settings"

    def __str__(self):
        return f"Platform Settings ({self.platform_name}) - Updated {self.updated_at.strftime('%Y-%m-%d %H:%M') if self.updated_at else 'Never'}"

    def save(self, *args, **kwargs):
        is_new = self.pk is None
        old_currency = None
        if not is_new:
            try:
                old_currency = PlatformSetting.objects.filter(pk=self.pk).values_list("default_currency", flat=True).first()
            except Exception:
                pass
        super().save(*args, **kwargs)
        if self.default_currency and (is_new or old_currency != self.default_currency):
            try:
                from companies.models import Company
                Company.objects.all().update(default_currency=self.default_currency)
            except Exception:
                pass

    @classmethod
    def get_settings(cls):
        """
        Singleton accessor: returns the active PlatformSetting instance,
        creating one with system defaults if none exists.
        """
        instance = cls.objects.first()
        if not instance:
            instance = cls.objects.create()
        return instance



class Package(models.Model):
    """
    SaaS Subscription Package / Plan Model.
    Defines tier limits, feature flags, and pricing.
    """
    name = models.CharField(max_length=100, unique=True, help_text="Package name (e.g. Starter, Professional, Enterprise)")
    slug = models.SlugField(max_length=120, unique=True, blank=True)
    description = models.TextField(blank=True, help_text="Summary of plan benefits and target organization size.")
    price_monthly = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, help_text="Monthly billing price in USD.")
    price_yearly = models.DecimalField(max_digits=10, decimal_places=2, default=0.00, help_text="Annual billing price in USD.")

    # Platform limits supported by existing architecture
    max_users = models.PositiveIntegerField(default=5, help_text="Maximum allowed active users for the tenant.")
    max_invoices_per_month = models.PositiveIntegerField(default=100, help_text="Monthly invoice volume cap.")
    ai_processing_enabled = models.BooleanField(default=True, help_text="Whether Gemini AI extraction is available.")
    ocr_enabled = models.BooleanField(default=True, help_text="Whether PaddleOCR/PDF extraction is enabled.")

    # Status & Trial flags
    is_active = models.BooleanField(default=True, help_text="Available for assignment.")
    is_default_trial = models.BooleanField(default=False, help_text="Protected default trial package assigned to new organizations.")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Package"
        verbose_name_plural = "Packages"
        ordering = ["price_monthly", "name"]

    def __str__(self):
        return f"{self.name} (${self.price_monthly}/mo)"

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        if self.is_default_trial:
            # Ensure only one default trial package exists
            Package.objects.filter(is_default_trial=True).exclude(pk=self.pk).update(is_default_trial=False)
        super().save(*args, **kwargs)


class Subscription(models.Model):
    """
    Tenant Subscription Model.
    Tracks active SaaS plan, status lifecycle, start/end dates, and trial state.
    """
    class Status(models.TextChoices):
        TRIAL = "TRIAL", "Trial"
        ACTIVE = "ACTIVE", "Active"
        EXPIRED = "EXPIRED", "Expired"
        SUSPENDED = "SUSPENDED", "Suspended"
        CANCELLED = "CANCELLED", "Cancelled"

    company = models.ForeignKey(
        "companies.Company",
        on_delete=models.CASCADE,
        related_name="subscriptions",
        help_text="The organization subscribed to this package.",
    )
    package = models.ForeignKey(
        Package,
        on_delete=models.PROTECT,
        related_name="subscriptions",
        help_text="The subscription tier/package.",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.TRIAL,
        help_text="Current subscription lifecycle status.",
    )
    start_date = models.DateField(default=datetime.date.today)
    end_date = models.DateField(null=True, blank=True, help_text="Expiry or renewal date. Null for indefinite plans.")
    auto_renew = models.BooleanField(default=True)
    notes = models.TextField(blank=True, help_text="Super Admin billing or administrative notes.")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Subscription"
        verbose_name_plural = "Subscriptions"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.company.name} - {self.package.name} ({self.get_status_display()})"

    @property
    def is_current(self) -> bool:
        """Returns True if subscription is currently valid (Active or in Trial)."""
        if self.status not in [self.Status.ACTIVE, self.Status.TRIAL]:
            return False
        if self.end_date:
            ed = self.end_date
            if isinstance(ed, str):
                try:
                    ed = datetime.date.fromisoformat(ed)
                except ValueError:
                    return True
            if ed < datetime.date.today():
                return False
        return True

    @property
    def is_trial(self) -> bool:
        return self.status == self.Status.TRIAL

    @property
    def days_remaining(self) -> int:
        if not self.end_date:
            return 999
        ed = self.end_date
        if isinstance(ed, str):
            try:
                ed = datetime.date.fromisoformat(ed)
            except ValueError:
                return 999
        delta = ed - datetime.date.today()
        return max(0, delta.days)


class ImpersonationAuditLog(models.Model):
    """
    Audit Log for tracking all Super Admin company impersonation events and
    on-demand Company Admin creation.
    """
    class Action(models.TextChoices):
        STARTED = "STARTED", "Impersonation Started"
        ENDED = "ENDED", "Impersonation Ended"
        ADMIN_CREATED = "ADMIN_CREATED", "Company Admin Created"

    super_admin = models.ForeignKey(
        "accounts.User",
        on_delete=models.CASCADE,
        related_name="impersonation_logs",
        help_text="The Super Admin initiating the impersonation.",
    )
    target_company = models.ForeignKey(
        "companies.Company",
        on_delete=models.CASCADE,
        related_name="impersonation_logs",
        help_text="The tenant company context.",
    )
    target_user = models.ForeignKey(
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="target_impersonation_logs",
        help_text="The Company Admin being impersonated or created.",
    )
    action = models.CharField(max_length=30, choices=Action.choices, default=Action.STARTED)
    ip_address = models.CharField(max_length=45, blank=True)
    user_agent = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)
    notes = models.TextField(blank=True)

    class Meta:
        verbose_name = "Impersonation Audit Log"
        verbose_name_plural = "Impersonation Audit Logs"
        ordering = ["-timestamp"]

    def __str__(self):
        target_name = self.target_user.username if self.target_user else "N/A"
        return f"{self.super_admin.username} -> {target_name} @ {self.target_company.name} ({self.get_action_display()})"


class PlatformAuditLog(models.Model):
    """
    Platform-wide Audit Log tracking all administrative and security actions across the SaaS platform.
    Requirements 19, 20, 21, 22.
    """
    class Action(models.TextChoices):
        SUPER_ADMIN_LOGIN = "SUPER_ADMIN_LOGIN", "Super Admin Login"
        SUPER_ADMIN_LOGOUT = "SUPER_ADMIN_LOGOUT", "Super Admin Logout"
        IMPERSONATION_STARTED = "IMPERSONATION_STARTED", "Impersonation Started"
        IMPERSONATION_ENDED = "IMPERSONATION_ENDED", "Impersonation Ended"
        COMPANY_CREATED = "COMPANY_CREATED", "Company Created"
        COMPANY_UPDATED = "COMPANY_UPDATED", "Company Updated"
        COMPANY_STATUS_TOGGLED = "COMPANY_STATUS_TOGGLED", "Company Status Toggled"
        COMPANY_ADMIN_CREATED = "COMPANY_ADMIN_CREATED", "Company Admin Created"
        USER_CREATED = "USER_CREATED", "User Created"
        USER_UPDATED = "USER_UPDATED", "User Updated"
        USER_STATUS_TOGGLED = "USER_STATUS_TOGGLED", "User Status Toggled"
        USER_ROLE_CHANGED = "USER_ROLE_CHANGED", "User Role Changed"
        SUBSCRIPTION_ASSIGNED = "SUBSCRIPTION_ASSIGNED", "Subscription Assigned"
        SUBSCRIPTION_UPDATED = "SUBSCRIPTION_UPDATED", "Subscription Updated"
        PACKAGE_CREATED = "PACKAGE_CREATED", "Package Created"
        PACKAGE_UPDATED = "PACKAGE_UPDATED", "Package Updated"
        JOB_RETRY = "JOB_RETRY", "Background Job Retried"
        SETTINGS_UPDATED = "SETTINGS_UPDATED", "Platform Settings Updated"
        ADMIN_ACTION = "ADMIN_ACTION", "Administrative Action"

    class Status(models.TextChoices):
        SUCCESS = "SUCCESS", "Success"
        FAILED = "FAILED", "Failed"
        WARNING = "WARNING", "Warning"

    actor = models.ForeignKey(
        "accounts.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="platform_audit_logs",
        help_text="The administrative user performing the action.",
    )
    actor_name = models.CharField(max_length=150, blank=True, help_text="Cached actor display name.")
    actor_email = models.CharField(max_length=254, blank=True, help_text="Cached actor email.")
    action = models.CharField(max_length=40, choices=Action.choices, default=Action.ADMIN_ACTION)
    target_type = models.CharField(max_length=50, blank=True, help_text="e.g. Company, User, Subscription, Job")
    target_id = models.CharField(max_length=100, blank=True, help_text="ID of target resource")
    target_repr = models.CharField(max_length=255, blank=True, help_text="Human-readable identifier of target")
    company = models.ForeignKey(
        "companies.Company",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="platform_audit_logs",
        help_text="Company context if applicable.",
    )
    company_name = models.CharField(max_length=255, blank=True, help_text="Cached company name.")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.SUCCESS)
    ip_address = models.CharField(max_length=45, blank=True)
    user_agent = models.TextField(blank=True)
    details = models.JSONField(default=dict, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Platform Audit Log"
        verbose_name_plural = "Platform Audit Logs"
        ordering = ["-timestamp"]

    def __str__(self):
        actor_str = self.actor_name or (self.actor.username if self.actor else "System")
        return f"[{self.timestamp.strftime('%Y-%m-%d %H:%M')}] {actor_str}: {self.get_action_display()} -> {self.target_repr or 'N/A'}"


