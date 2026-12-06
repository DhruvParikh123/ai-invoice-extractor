from rest_framework import serializers
from django.utils import timezone
from django.db.models import Sum, Q

# pyrefly: ignore [missing-import]
from .models import Company
from invoices.models import Invoice
from vendors.models import Vendor
from documents.models import InvoiceDocument
from accounts.models import User


SUPPORTED_CURRENCIES = [
    {"code": "USD", "name": "USD - US Dollar ($)"},
    {"code": "EUR", "name": "EUR - Euro (€)"},
    {"code": "GBP", "name": "GBP - British Pound (£)"},
    {"code": "INR", "name": "INR - Indian Rupee (₹)"},
    {"code": "CAD", "name": "CAD - Canadian Dollar (CA$)"},
    {"code": "AUD", "name": "AUD - Australian Dollar (A$)"},
    {"code": "JPY", "name": "JPY - Japanese Yen (¥)"},
    {"code": "SGD", "name": "SGD - Singapore Dollar (SG$)"},
    {"code": "CHF", "name": "CHF - Swiss Franc (CHF)"},
    {"code": "AED", "name": "AED - UAE Dirham (AED)"},
]


class CompanySerializer(serializers.ModelSerializer):
    financial_summary = serializers.SerializerMethodField()
    activity_overview = serializers.SerializerMethodField()
    user_permissions = serializers.SerializerMethodField()
    supported_currencies = serializers.SerializerMethodField()
    logo_url = serializers.SerializerMethodField()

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
            "logo_url",
            "is_active",
            "created_at",
            "updated_at",
            "financial_summary",
            "activity_overview",
            "user_permissions",
            "supported_currencies",
        ]
        read_only_fields = ["id", "created_at", "updated_at", "logo_url"]

    def to_internal_value(self, data):
        if hasattr(data, "copy"):
            data = data.copy()
        elif isinstance(data, dict):
            data = dict(data)

        # Auto-prefix https:// if user entered website without protocol
        website = data.get("website")
        if website and isinstance(website, str):
            clean_site = website.strip()
            if clean_site and not clean_site.startswith(("http://", "https://")):
                data["website"] = f"https://{clean_site}"
            else:
                data["website"] = clean_site

        # Strip whitespace from email
        email = data.get("email")
        if email and isinstance(email, str):
            data["email"] = email.strip()

        return super().to_internal_value(data)

    def get_logo_url(self, obj) -> str:
        if obj.logo and hasattr(obj.logo, "url"):
            request = self.context.get("request")
            if request:
                return request.build_absolute_uri(obj.logo.url)
            return obj.logo.url
        return ""

    def get_financial_summary(self, obj) -> dict:
        today = timezone.now().date()
        invoices = Invoice.objects.filter(company=obj)
        total_count = invoices.count()

        total_amount = invoices.aggregate(s=Sum("total_amount"))["s"] or 0
        paid_amount = (
            invoices.filter(status=Invoice.Status.PAID).aggregate(s=Sum("total_amount"))["s"]
            or 0
        )
        outstanding_amount = (
            invoices.exclude(status__in=[Invoice.Status.PAID, Invoice.Status.REJECTED]).aggregate(
                s=Sum("total_amount")
            )["s"]
            or 0
        )
        overdue_amount = (
            invoices.exclude(status__in=[Invoice.Status.PAID, Invoice.Status.REJECTED])
            .filter(due_date__lt=today, due_date__isnull=False)
            .aggregate(s=Sum("total_amount"))["s"]
            or 0
        )

        return {
            "total_invoices": total_count,
            "total_amount": float(total_amount),
            "paid_amount": float(paid_amount),
            "outstanding_amount": float(outstanding_amount),
            "overdue_amount": float(overdue_amount),
            "currency": obj.default_currency or "USD",
        }

    def get_activity_overview(self, obj) -> dict:
        vendor_count = Vendor.objects.filter(company=obj).count()
        doc_count = (
            InvoiceDocument.objects.filter(
                Q(invoice__company=obj) | Q(uploaded_by__company=obj)
            )
            .distinct()
            .count()
        )
        pending_approvals = Invoice.objects.filter(
            company=obj, status=Invoice.Status.PENDING_APPROVAL
        ).count()

        return {
            "total_vendors": vendor_count,
            "total_documents": doc_count,
            "pending_approvals": pending_approvals,
        }

    def get_user_permissions(self, obj) -> dict:
        request = self.context.get("request")
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return {
                "can_edit": False,
                "can_manage_logo": False,
                "can_toggle_status": False,
            }

        is_admin = (
            user.is_superuser
            or getattr(user, "role", None) == User.Role.ADMIN
        )

        return {
            "can_edit": is_admin,
            "can_manage_logo": is_admin,
            "can_toggle_status": is_admin,
        }

    def get_supported_currencies(self, obj) -> list:
        return SUPPORTED_CURRENCIES
