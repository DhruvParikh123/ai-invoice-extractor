from rest_framework import serializers
from django.utils import timezone
from .models import Vendor
from invoices.models import Invoice
from invoices.currency_converter import convert_currency


class VendorSerializer(serializers.ModelSerializer):
    invoice_count = serializers.SerializerMethodField()
    total_amount = serializers.SerializerMethodField()
    paid_amount = serializers.SerializerMethodField()
    outstanding_amount = serializers.SerializerMethodField()
    overdue_amount = serializers.SerializerMethodField()

    class Meta:
        model = Vendor
        fields = [
            "id",
            "company",
            "name",
            "vendor_code",
            "tax_id",
            "email",
            "phone",
            "address",
            "bank_name",
            "bank_account_number",
            "iban",
            "swift_code",
            "payment_terms_days",
            "is_verified",
            "is_active",
            "created_at",
            "updated_at",
            "invoice_count",
            "total_amount",
            "paid_amount",
            "outstanding_amount",
            "overdue_amount",
        ]
        read_only_fields = ["id", "company", "created_at", "updated_at"]

    def get_invoice_count(self, obj) -> int:
        return obj.invoices.count()

    def _get_base_currency(self, obj) -> str:
        if obj.company and getattr(obj.company, "default_currency", None):
            return obj.company.default_currency
        return "USD"

    def get_total_amount(self, obj) -> float:
        base_curr = self._get_base_currency(obj)
        total = sum(
            convert_currency(inv.total_amount, inv.currency, base_curr)
            for inv in obj.invoices.all()
        )
        return round(float(total), 2)

    def get_paid_amount(self, obj) -> float:
        base_curr = self._get_base_currency(obj)
        paid = sum(
            convert_currency(inv.total_amount, inv.currency, base_curr)
            for inv in obj.invoices.filter(status=Invoice.Status.PAID)
        )
        return round(float(paid), 2)

    def get_outstanding_amount(self, obj) -> float:
        base_curr = self._get_base_currency(obj)
        unpaid = sum(
            convert_currency(inv.total_amount, inv.currency, base_curr)
            for inv in obj.invoices.exclude(status__in=[Invoice.Status.PAID, Invoice.Status.REJECTED])
        )
        return round(float(unpaid), 2)

    def get_overdue_amount(self, obj) -> float:
        base_curr = self._get_base_currency(obj)
        today = timezone.now().date()
        overdue = sum(
            convert_currency(inv.total_amount, inv.currency, base_curr)
            for inv in obj.invoices.exclude(
                status__in=[Invoice.Status.PAID, Invoice.Status.REJECTED]
            ).filter(due_date__lt=today)
        )
        return round(float(overdue), 2)


class VendorDetailSerializer(VendorSerializer):
    recent_invoices = serializers.SerializerMethodField()

    class Meta(VendorSerializer.Meta):
        fields = VendorSerializer.Meta.fields + ["recent_invoices"]

    def get_recent_invoices(self, obj):
        invoices = obj.invoices.order_by("-invoice_date", "-id")[:10]
        result = []
        for inv in invoices:
            result.append({
                "id": inv.id,
                "invoice_number": inv.invoice_number,
                "invoice_date": str(inv.invoice_date) if inv.invoice_date else None,
                "due_date": str(inv.due_date) if inv.due_date else None,
                "total_amount": float(inv.total_amount),
                "currency": inv.currency or "USD",
                "status": inv.status,
                "status_display": inv.get_status_display(),
                "detail_url": f"/invoices/{inv.id}/",
            })
        return result
