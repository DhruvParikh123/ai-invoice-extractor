from django.contrib import admin
# pyrefly: ignore [missing-import]
from .models import Vendor


@admin.register(Vendor)
class VendorAdmin(admin.ModelAdmin):
    list_display = ("name", "company", "vendor_code", "tax_id", "email", "payment_terms_days", "is_verified", "is_active")
    list_filter = ("is_verified", "is_active", "company")
    search_fields = ("name", "vendor_code", "tax_id", "email")
