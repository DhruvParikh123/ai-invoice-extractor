from django.contrib import admin
from .models import Package, Subscription, PlatformAuditLog, ImpersonationAuditLog, PlatformSetting

@admin.register(PlatformSetting)
class PlatformSettingAdmin(admin.ModelAdmin):
    list_display = ("platform_name", "support_email", "gemini_model", "email_backend_type", "updated_at")
    readonly_fields = ("updated_at",)

@admin.register(Package)
class PackageAdmin(admin.ModelAdmin):
    list_display = ("name", "price_monthly", "is_active", "is_default_trial")

@admin.register(Subscription)
class SubscriptionAdmin(admin.ModelAdmin):
    list_display = ("company", "package", "status", "start_date", "end_date")

@admin.register(PlatformAuditLog)
class PlatformAuditLogAdmin(admin.ModelAdmin):
    list_display = ("timestamp", "actor_name", "action", "target_type", "status")
    readonly_fields = [f.name for f in PlatformAuditLog._meta.fields]

@admin.register(ImpersonationAuditLog)
class ImpersonationAuditLogAdmin(admin.ModelAdmin):
    list_display = ("timestamp", "super_admin", "target_company", "action")

