from django.contrib import admin
# pyrefly: ignore [missing-import]
from .models import Company


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ("name", "tax_id", "email", "phone", "default_currency", "is_active", "created_at")
    list_filter = ("is_active", "default_currency", "country")
    search_fields = ("name", "legal_name", "tax_id", "email")
