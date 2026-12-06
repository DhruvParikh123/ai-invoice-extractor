import datetime
from rest_framework import serializers
from django.db.models import Count, Q

import os
from decimal import Decimal
from accounts.models import User
from companies.models import Company
from .models import Package, Subscription, PlatformSetting
from .permissions import is_super_admin_user


class PackageSerializer(serializers.ModelSerializer):
    subscription_count = serializers.SerializerMethodField()

    class Meta:
        model = Package
        fields = [
            "id",
            "name",
            "slug",
            "description",
            "price_monthly",
            "price_yearly",
            "max_users",
            "max_invoices_per_month",
            "ai_processing_enabled",
            "ocr_enabled",
            "is_active",
            "is_default_trial",
            "subscription_count",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at", "subscription_count"]

    def get_subscription_count(self, obj) -> int:
        return obj.subscriptions.count()

    def validate_name(self, value):
        val = value.strip()
        if not val:
            raise serializers.ValidationError("Package name cannot be empty.")
        return val


class SubscriptionSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source="company.name", read_only=True)
    package_name = serializers.CharField(source="package.name", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)
    is_current = serializers.BooleanField(read_only=True)
    is_trial = serializers.BooleanField(read_only=True)
    days_remaining = serializers.IntegerField(read_only=True)

    class Meta:
        model = Subscription
        fields = [
            "id",
            "company",
            "company_name",
            "package",
            "package_name",
            "status",
            "status_display",
            "start_date",
            "end_date",
            "auto_renew",
            "notes",
            "is_current",
            "is_trial",
            "days_remaining",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at", "company_name", "package_name", "status_display", "is_current", "is_trial", "days_remaining"]

    def validate(self, attrs):
        start = attrs.get("start_date") or getattr(self.instance, "start_date", None)
        end = attrs.get("end_date") or getattr(self.instance, "end_date", None)
        if start and end and end < start:
            raise serializers.ValidationError({"end_date": "Subscription end date cannot be earlier than start date."})
        return attrs


class SuperAdminCompanyListSerializer(serializers.ModelSerializer):
    user_count = serializers.IntegerField(read_only=True)
    invoice_count = serializers.IntegerField(read_only=True)
    current_subscription = serializers.SerializerMethodField()

    class Meta:
        model = Company
        fields = [
            "id",
            "name",
            "legal_name",
            "tax_id",
            "email",
            "phone",
            "city",
            "country",
            "default_currency",
            "is_active",
            "user_count",
            "invoice_count",
            "current_subscription",
            "created_at",
            "updated_at",
        ]

    def get_current_subscription(self, obj):
        sub = obj.subscriptions.order_by("-created_at").first()
        if not sub:
            return None
        return {
            "id": sub.id,
            "package_name": sub.package.name,
            "status": sub.status,
            "status_display": sub.get_status_display(),
            "end_date": sub.end_date.strftime("%Y-%m-%d") if sub.end_date else None,
            "is_trial": sub.is_trial,
        }


class SuperAdminCompanyDetailSerializer(serializers.ModelSerializer):
    current_subscription = serializers.SerializerMethodField()
    all_subscriptions = serializers.SerializerMethodField()
    stats = serializers.SerializerMethodField()

    class Meta:
        model = Company
        fields = [
            "id",
            "name",
            "legal_name",
            "tax_id",
            "email",
            "phone",
            "website",
            "address_line1",
            "address_line2",
            "city",
            "state",
            "postal_code",
            "country",
            "default_currency",
            "logo",
            "is_active",
            "created_at",
            "updated_at",
            "current_subscription",
            "all_subscriptions",
            "stats",
        ]

    def get_current_subscription(self, obj):
        sub = obj.subscriptions.order_by("-created_at").first()
        if not sub:
            return None
        return SubscriptionSerializer(sub).data

    def get_all_subscriptions(self, obj):
        subs = obj.subscriptions.order_by("-created_at")[:10]
        return SubscriptionSerializer(subs, many=True).data

    def get_stats(self, obj):
        from .services import get_company_detail_metrics
        return get_company_detail_metrics(obj.id)


class SuperAdminUserListSerializer(serializers.ModelSerializer):
    company_name = serializers.SerializerMethodField()
    role_display = serializers.CharField(source="get_role_display", read_only=True)
    full_name = serializers.SerializerMethodField()
    last_login_formatted = serializers.SerializerMethodField()
    date_joined_formatted = serializers.SerializerMethodField()
    is_super_admin = serializers.BooleanField(read_only=True)

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "email",
            "first_name",
            "last_name",
            "full_name",
            "phone",
            "company",
            "company_name",
            "role",
            "role_display",
            "is_active",
            "is_super_admin",
            "last_login",
            "last_login_formatted",
            "date_joined",
            "date_joined_formatted",
        ]

    def get_company_name(self, obj) -> str:
        if obj.company:
            return obj.company.name
        return "Platform / Global" if (obj.is_superuser or obj.role == User.Role.SUPER_ADMIN) else "Unassigned"

    def get_full_name(self, obj) -> str:
        name = obj.get_full_name().strip()
        return name if name else obj.username

    def get_last_login_formatted(self, obj) -> str:
        return obj.last_login.strftime("%b %d, %Y %I:%M %p") if obj.last_login else "Never"

    def get_date_joined_formatted(self, obj) -> str:
        return obj.date_joined.strftime("%b %d, %Y") if obj.date_joined else ""


class PlatformSettingSerializer(serializers.ModelSerializer):
    """
    Serializer for platform-wide settings with secret masking and validation.
    Protects sensitive credentials and validates range boundaries.
    """
    gemini_api_key_configured = serializers.SerializerMethodField()
    gemini_api_key_masked = serializers.SerializerMethodField()
    ocr_engine_status = serializers.SerializerMethodField()
    smtp_password_configured = serializers.SerializerMethodField()
    gemini_model = serializers.CharField(max_length=60, required=False)

    class Meta:
        model = PlatformSetting
        fields = [
            "id",
            # Category 1: General
            "platform_name",
            "support_email",
            "support_phone",
            "default_timezone",
            "date_format",
            "default_currency",
            # Category 2: AI & OCR
            "gemini_model",
            "min_confidence_threshold",
            "auto_flag_anomalies",
            "max_ai_retries",
            "gemini_api_key_configured",
            "gemini_api_key_masked",
            "ocr_engine_status",
            # Category 3: Security
            "session_timeout_minutes",
            "max_login_attempts",
            "require_strong_passwords",
            "require_mfa_for_admins",
            # Category 4: Email
            "email_backend_type",
            "smtp_host",
            "smtp_port",
            "smtp_username",
            "smtp_password",
            "smtp_password_configured",
            "smtp_use_tls",
            "smtp_use_ssl",
            "default_from_email",
            # Category 5: Documents & Storage
            "max_upload_size_mb",
            "allowed_file_extensions",
            "document_retention_days",
            "storage_backend_type",
            "updated_at",
        ]
        read_only_fields = [
            "id",
            "updated_at",
            "gemini_api_key_configured",
            "gemini_api_key_masked",
            "ocr_engine_status",
            "smtp_password_configured",
        ]

    def get_gemini_api_key_configured(self, obj) -> bool:
        key = os.environ.get("GEMINI_API_KEY", "").strip()
        return bool(key)

    def get_gemini_api_key_masked(self, obj) -> str:
        key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not key:
            return "Not Configured"
        suffix = key[-4:] if len(key) >= 4 else "••••"
        return f"••••••••••••{suffix}"

    def get_ocr_engine_status(self, obj) -> str:
        return "PaddleOCR 3.x (Active OCR Pipeline)"

    def get_smtp_password_configured(self, obj) -> bool:
        return bool(obj.smtp_password or os.environ.get("EMAIL_HOST_PASSWORD", ""))

    def to_representation(self, instance):
        ret = super().to_representation(instance)
        # Always mask SMTP password in JSON response
        if instance.smtp_password or os.environ.get("EMAIL_HOST_PASSWORD"):
            ret["smtp_password"] = "••••••••"
        else:
            ret["smtp_password"] = ""
        return ret

    def validate_platform_name(self, value):
        v = (value or "").strip()
        if not v:
            raise serializers.ValidationError("Platform name cannot be empty.")
        return v

    def validate_gemini_model(self, value):
        v = (value or "").strip()
        if not v:
            raise serializers.ValidationError("Active Gemini AI model selection cannot be empty.")
        return v

    def validate_min_confidence_threshold(self, value):
        if value < Decimal("0") or value > Decimal("100"):
            raise serializers.ValidationError("Confidence threshold must be between 0.00% and 100.00%.")
        return value

    def validate_max_upload_size_mb(self, value):
        if value < 1 or value > 100:
            raise serializers.ValidationError("Maximum upload file size must be between 1 MB and 100 MB.")
        return value

    def validate_session_timeout_minutes(self, value):
        if value < 15 or value > 1440:
            raise serializers.ValidationError("Session timeout must be between 15 and 1440 minutes (24 hours).")
        return value

    def validate_max_login_attempts(self, value):
        if value < 1 or value > 20:
            raise serializers.ValidationError("Maximum login attempts must be between 1 and 20.")
        return value

    def validate_smtp_port(self, value):
        if value < 1 or value > 65535:
            raise serializers.ValidationError("SMTP port must be a valid port number between 1 and 65535.")
        return value

    def validate_allowed_file_extensions(self, value):
        raw = (value or "").strip()
        if not raw:
            raise serializers.ValidationError("At least one allowed file extension must be specified.")
        exts = [e.strip().lower() for e in raw.split(",") if e.strip()]
        for ext in exts:
            if not ext.startswith("."):
                raise serializers.ValidationError(f"Invalid extension '{ext}'. Extensions must start with a dot (e.g. .pdf).")
        return ", ".join(exts)

    def update(self, instance, validated_data):
        # Handle password masking preservation:
        # If smtp_password is empty string or masked placeholder, do not overwrite existing!
        submitted_pw = validated_data.get("smtp_password")
        if submitted_pw in (None, "", "••••••••"):
            validated_data.pop("smtp_password", None)
        return super().update(instance, validated_data)

