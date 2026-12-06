from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
# pyrefly: ignore [missing-import]
from .models import User


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    list_display = ("username", "email", "role", "company", "is_staff", "is_active")
    list_filter = ("role", "is_staff", "is_active", "company")
    fieldsets = UserAdmin.fieldsets + (
        ("Invoice Assistant Profile", {"fields": ("role", "company", "phone", "avatar")}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        ("Invoice Assistant Profile", {"fields": ("role", "company", "phone", "avatar")}),
    )

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        if not (request.user.is_superuser or getattr(request.user, "is_super_admin", False)):
            qs = qs.exclude(is_superuser=True).exclude(role=User.Role.SUPER_ADMIN)
        return qs

    def has_view_permission(self, request, obj=None):
        if obj and (obj.is_superuser or obj.role == User.Role.SUPER_ADMIN or getattr(obj, "is_super_admin", False)):
            if not (request.user.is_superuser or getattr(request.user, "is_super_admin", False)):
                return False
        return super().has_view_permission(request, obj=obj)

    def has_change_permission(self, request, obj=None):
        if obj and (obj.is_superuser or obj.role == User.Role.SUPER_ADMIN or getattr(obj, "is_super_admin", False)):
            if not (request.user.is_superuser or getattr(request.user, "is_super_admin", False)):
                return False
        return super().has_change_permission(request, obj=obj)

    def has_delete_permission(self, request, obj=None):
        if obj and obj.pk == request.user.pk:
            # Super Admin cannot delete itself
            if obj.is_superuser or obj.role == User.Role.SUPER_ADMIN or getattr(obj, "is_super_admin", False):
                return False
        if obj and (obj.is_superuser or obj.role == User.Role.SUPER_ADMIN or getattr(obj, "is_super_admin", False)):
            if not (request.user.is_superuser or getattr(request.user, "is_super_admin", False)):
                return False
        return super().has_delete_permission(request, obj=obj)
