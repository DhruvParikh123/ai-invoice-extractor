from functools import wraps
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect
from rest_framework import permissions

from accounts.models import User


def is_super_admin_user(user) -> bool:
    """
    Returns True only for platform-level Super Admins.
    A Company Administrator (role='ADMIN') is NOT a platform Super Admin.
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return getattr(user, "role", None) == User.Role.SUPER_ADMIN


def super_admin_required(view_func):
    """
    Decorator for views that require platform Super Admin privileges.
    Raises PermissionDenied (HTTP 403) for non-superadmin users.
    Redirects unauthenticated users to the login page.
    """
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect("login")
        if not is_super_admin_user(request.user):
            raise PermissionDenied("Access denied. Platform Super Admin privileges required.")
        return view_func(request, *args, **kwargs)
    return _wrapped_view


class IsSuperAdminPermission(permissions.BasePermission):
    """
    DRF permission class restricting access exclusively to platform Super Admins.
    """
    message = "Access denied. Platform Super Admin privileges required."

    def has_permission(self, request, view):
        return is_super_admin_user(request.user)
