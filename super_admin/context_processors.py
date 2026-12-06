"""
Global Context Processors for Super Admin & Platform Configuration.
Injects real-time platform settings into all rendered templates across the site.
"""
from super_admin.models import PlatformSetting


def platform_settings_context(request):
    """
    Injects active PlatformSetting values into every template context in real-time.
    Changes made in /super-admin/settings/ take effect immediately without server restart.
    """
    try:
        s = getattr(request, "platform_settings", None)
        if not s:
            s = PlatformSetting.get_settings()

        return {
            "platform_settings": s,
            "platform_name": s.platform_name or "AI Invoice Assistant",
            "support_email": s.support_email or "support@ai-invoice-assistant.com",
            "support_phone": s.support_phone or "+1 (555) 019-2834",
            "default_timezone": s.default_timezone or "UTC",
            "date_format": s.date_format or "YYYY-MM-DD",
            "default_currency": s.default_currency or "USD",
            "max_upload_size_mb": s.max_upload_size_mb or 25,
            "allowed_file_extensions": s.allowed_file_extensions or ".pdf, .png, .jpg, .jpeg, .tiff, .tif",
            "min_confidence_threshold": float(s.min_confidence_threshold or 70.0),
            "gemini_model": s.gemini_model or "gemini-3.5-flash",
            "auto_flag_anomalies": s.auto_flag_anomalies,
        }
    except Exception:
        return {
            "platform_name": "AI Invoice Assistant",
            "support_email": "support@ai-invoice-assistant.com",
            "support_phone": "+1 (555) 019-2834",
            "default_timezone": "UTC",
            "date_format": "YYYY-MM-DD",
            "default_currency": "USD",
            "max_upload_size_mb": 25,
            "allowed_file_extensions": ".pdf, .png, .jpg, .jpeg, .tiff, .tif",
            "min_confidence_threshold": 70.0,
            "gemini_model": "gemini-3.5-flash",
            "auto_flag_anomalies": True,
        }
