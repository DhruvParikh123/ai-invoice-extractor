import logging
from django.shortcuts import redirect
from django.contrib import messages
from accounts.models import User
from companies.models import Company

logger = logging.getLogger(__name__)


class ImpersonationMiddleware:
    """
    Middleware that manages Super Admin company impersonation.
    When a Super Admin enters a company context:
    - request.user is dynamically scoped to the target Company Admin.
    - request.original_user retains the Super Admin identity.
    - request.is_impersonating is set to True.
    - request.impersonated_company holds the active tenant Company.
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.is_impersonating = False
        request.original_user = None
        request.impersonated_user = None
        request.impersonated_company = None

        if hasattr(request, "user") and request.user.is_authenticated:
            if request.session.get("is_impersonating"):
                original_user_id = request.session.get("original_user_id")
                # Strictly enforce that only the original Super Admin user can impersonate
                if original_user_id != request.user.id or not getattr(request.user, "is_super_admin", False):
                    for k in [
                        "is_impersonating",
                        "impersonated_user_id",
                        "impersonated_company_id",
                        "original_user_id",
                        "impersonation_start",
                    ]:
                        request.session.pop(k, None)
                    return self.get_response(request)

                impersonated_user_id = request.session.get("impersonated_user_id")
                impersonated_company_id = request.session.get("impersonated_company_id")

                target_user = (
                    User.objects.filter(
                        id=impersonated_user_id,
                        is_active=True,
                        company_id=impersonated_company_id
                    )
                    .select_related("company")
                    .first()
                )

                if target_user and target_user.company:
                    # Requirement 10: Prevent nested impersonation and block access to
                    # Super Admin management while actively impersonating
                    if request.path.startswith("/super-admin/"):
                        if not request.path.startswith("/super-admin/impersonate/exit/"):
                            if hasattr(request, "_messages"):
                                messages.warning(
                                    request,
                                    "You are currently impersonating an organization. Please click 'Return to Super Admin' before accessing platform management."
                                )
                            return redirect("dashboard")

                    # Apply impersonation context
                    request.original_user = request.user
                    request.is_impersonating = True
                    request.impersonated_user = target_user
                    request.impersonated_company = target_user.company
                    request.user = target_user
                else:
                    # Target user no longer valid; clear session keys
                    for k in [
                        "is_impersonating",
                        "impersonated_user_id",
                        "impersonated_company_id",
                        "original_user_id",
                        "impersonation_start",
                    ]:
                        request.session.pop(k, None)

        response = self.get_response(request)
        return response


class PlatformSettingsMiddleware:
    """
    Middleware that activates Platform Settings across the whole website in real-time:
    - Attaches request.platform_settings
    - Activates the configured platform timezone dynamically
    - Enforces real-time session inactivity timeout
    """
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        from django.utils import timezone
        from super_admin.models import PlatformSetting

        try:
            settings_obj = PlatformSetting.get_settings()
            request.platform_settings = settings_obj

            # 1. Real-time Timezone Activation
            tz_name = (settings_obj.default_timezone or "UTC").strip()
            if tz_name:
                try:
                    timezone.activate(tz_name)
                except Exception:
                    timezone.deactivate()

            # 2. Real-time Session Expiry Enforcement
            if hasattr(request, "user") and request.user.is_authenticated:
                # If session has no explicit long-lived remember_me cookie
                if not request.session.get("remember_me"):
                    timeout_mins = settings_obj.session_timeout_minutes or 60
                    request.session.set_expiry(timeout_mins * 60)
        except Exception as exc:
            logger.debug("PlatformSettingsMiddleware error: %s", exc)

        response = self.get_response(request)
        return response
