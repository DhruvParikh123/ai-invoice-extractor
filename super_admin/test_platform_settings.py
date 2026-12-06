"""
Comprehensive automated test suite for Super Admin Platform Settings.
Tests:
1. Authorization boundaries (Super Admin vs Company Admin vs unauthenticated)
2. Settings retrieval and secret masking
3. Settings persistence and server-side validation
4. Secret preservation when left blank
5. Audit logging upon setting changes
6. Live email connection test endpoint
7. Runtime enforcement in application services (file upload limits, AI models)
"""

import io
from decimal import Decimal
from django.test import TestCase
from django.urls import reverse
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient
from rest_framework import status
from rest_framework.exceptions import ValidationError

from accounts.models import User
from companies.models import Company
from super_admin.models import PlatformSetting, PlatformAuditLog
from documents.file_security import validate_uploaded_file
from documents.services.ai_service import get_runtime_gemini_models


class PlatformSettingsTestCase(TestCase):
    """Test suite for Platform Configuration Module."""

    def setUp(self):
        self.client = APIClient()

        # 1. Company and Users
        self.company = Company.objects.create(name="Acme Corp", default_currency="USD")

        # Super Admin
        self.super_admin = User.objects.create_user(
            username="super_admin_user",
            email="superadmin@platform.com",
            password="Password123!",
            role=User.Role.SUPER_ADMIN,
            is_superuser=True,
            is_staff=True,
        )

        # Company Admin (Should be forbidden from platform settings)
        self.company_admin = User.objects.create_user(
            username="company_admin_user",
            email="admin@acme.com",
            password="Password123!",
            role=User.Role.ADMIN,
            company=self.company,
        )

        # Standard Company User
        self.company_user = User.objects.create_user(
            username="standard_user",
            email="user@acme.com",
            password="Password123!",
            role=User.Role.ACCOUNTANT,
            company=self.company,
        )

        # Initialize or clean PlatformSetting
        PlatformSetting.objects.all().delete()
        self.settings_obj = PlatformSetting.objects.create(
            platform_name="AI Invoice Assistant Test",
            support_email="support@test.com",
            gemini_model="gemini-3.5-flash",
            min_confidence_threshold=Decimal("75.00"),
            auto_flag_anomalies=True,
            max_upload_size_mb=20,
            smtp_host="smtp.test.com",
            smtp_port=587,
            smtp_username="test_mailer",
            smtp_password="SuperSecretPassword123",
            default_from_email="noreply@test.com",
        )

    # -------------------------------------------------------------------------
    # 1. AUTHORIZATION TESTS
    # -------------------------------------------------------------------------
    def test_super_admin_can_access_settings_page(self):
        """Super Admin can access /super-admin/settings/ HTML page."""
        self.client.force_login(self.super_admin)
        response = self.client.get(reverse("super_admin:settings"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertContains(response, "Platform Settings")
        self.assertContains(response, "General Platform")
        self.assertContains(response, "AI & OCR Engine")
        self.assertContains(response, "Security Policies")
        self.assertContains(response, "Email & Notifications")
        self.assertContains(response, "Documents & Storage")

    def test_company_admin_forbidden_from_settings_page(self):
        """Company Admin cannot access /super-admin/settings/ (403 Forbidden)."""
        self.client.force_login(self.company_admin)
        response = self.client.get(reverse("super_admin:settings"))
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_company_user_forbidden_from_settings_page(self):
        """Standard User cannot access /super-admin/settings/ (403 Forbidden)."""
        self.client.force_login(self.company_user)
        response = self.client.get(reverse("super_admin:settings"))
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_unauthenticated_user_redirected(self):
        """Unauthenticated user is redirected to login."""
        response = self.client.get(reverse("super_admin:settings"))
        self.assertEqual(response.status_code, status.HTTP_302_FOUND)

    def test_company_admin_forbidden_from_settings_api(self):
        """Company Admin cannot access settings REST API (403 Forbidden)."""
        self.client.force_authenticate(user=self.company_admin)
        response = self.client.get(reverse("super_admin:api_settings"))
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        response_put = self.client.put(
            reverse("super_admin:api_settings"),
            {"platform_name": "Hacked Name"},
            format="json",
        )
        self.assertEqual(response_put.status_code, status.HTTP_403_FORBIDDEN)

    # -------------------------------------------------------------------------
    # 2. SETTINGS RETRIEVAL & SECRET MASKING
    # -------------------------------------------------------------------------
    def test_get_settings_api_masks_password(self):
        """GET /super-admin/api/settings/ returns settings with masked SMTP password."""
        self.client.force_authenticate(user=self.super_admin)
        response = self.client.get(reverse("super_admin:api_settings"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data.get("settings", {})
        self.assertEqual(data.get("platform_name"), "AI Invoice Assistant Test")
        self.assertEqual(data.get("smtp_username"), "test_mailer")
        # Password must be masked as bullet dots and NEVER the plain text secret
        self.assertEqual(data.get("smtp_password"), "••••••••")
        self.assertNotIn("SuperSecretPassword123", str(response.data))

    # -------------------------------------------------------------------------
    # 3. SETTINGS PERSISTENCE & AUDIT LOGGING
    # -------------------------------------------------------------------------
    def test_update_settings_via_api_and_audit_log(self):
        """Super Admin can update settings via API and an audit log entry is created."""
        self.client.force_authenticate(user=self.super_admin)

        initial_log_count = PlatformAuditLog.objects.filter(
            action=PlatformAuditLog.Action.SETTINGS_UPDATED
        ).count()

        payload = {
            "platform_name": "Updated Enterprise Assistant",
            "gemini_model": "gemini-3.8-flash",
            "min_confidence_threshold": "85.50",
            "max_upload_size_mb": 50,
            "session_timeout_minutes": 120,
            "category": "AI & OCR",
        }

        response = self.client.put(reverse("super_admin:api_settings"), payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Verify DB persistence
        self.settings_obj.refresh_from_db()
        self.assertEqual(self.settings_obj.platform_name, "Updated Enterprise Assistant")
        self.assertEqual(self.settings_obj.gemini_model, "gemini-3.8-flash")
        self.assertEqual(self.settings_obj.min_confidence_threshold, Decimal("85.50"))
        self.assertEqual(self.settings_obj.max_upload_size_mb, 50)
        self.assertEqual(self.settings_obj.session_timeout_minutes, 120)

        # Verify Audit Log
        new_log_count = PlatformAuditLog.objects.filter(
            action=PlatformAuditLog.Action.SETTINGS_UPDATED
        ).count()
        self.assertEqual(new_log_count, initial_log_count + 1)

        latest_log = PlatformAuditLog.objects.filter(
            action=PlatformAuditLog.Action.SETTINGS_UPDATED
        ).first()
        self.assertEqual(latest_log.actor, self.super_admin)
        self.assertEqual(latest_log.target_type, "PlatformSetting")
        self.assertIn("category", latest_log.details)

    # -------------------------------------------------------------------------
    # 4. SECRET PRESERVATION WHEN LEFT BLANK
    # -------------------------------------------------------------------------
    def test_password_preserved_when_empty_or_masked(self):
        """If password is submitted empty or as masked bullets, existing password is retained."""
        self.client.force_authenticate(user=self.super_admin)

        # 1. Submit masked bullets
        response = self.client.put(
            reverse("super_admin:api_settings"),
            {"smtp_password": "••••••••", "smtp_host": "smtp.updated.com"},
            format="json",
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.settings_obj.refresh_from_db()
        self.assertEqual(self.settings_obj.smtp_host, "smtp.updated.com")
        self.assertEqual(self.settings_obj.smtp_password, "SuperSecretPassword123")

        # 2. Submit empty string
        response2 = self.client.put(
            reverse("super_admin:api_settings"),
            {"smtp_password": "", "smtp_port": 465},
            format="json",
        )
        self.assertEqual(response2.status_code, status.HTTP_200_OK)
        self.settings_obj.refresh_from_db()
        self.assertEqual(self.settings_obj.smtp_port, 465)
        self.assertEqual(self.settings_obj.smtp_password, "SuperSecretPassword123")

        # 3. Submit a new real password
        response3 = self.client.put(
            reverse("super_admin:api_settings"),
            {"smtp_password": "BrandNewSecretPassword999"},
            format="json",
        )
        self.assertEqual(response3.status_code, status.HTTP_200_OK)
        self.settings_obj.refresh_from_db()
        self.assertEqual(self.settings_obj.smtp_password, "BrandNewSecretPassword999")

    # -------------------------------------------------------------------------
    # 5. SERVER-SIDE VALIDATION BOUNDARIES
    # -------------------------------------------------------------------------
    def test_validation_rejects_out_of_bounds_values(self):
        """Server-side validation rejects invalid thresholds, ports, and sizes."""
        self.client.force_authenticate(user=self.super_admin)

        # Invalid Confidence (> 100%)
        res1 = self.client.put(
            reverse("super_admin:api_settings"),
            {"min_confidence_threshold": "150.00"},
            format="json",
        )
        self.assertEqual(res1.status_code, status.HTTP_400_BAD_REQUEST)

        # Invalid Max Upload Size (> 100 MB)
        res2 = self.client.put(
            reverse("super_admin:api_settings"),
            {"max_upload_size_mb": 500},
            format="json",
        )
        self.assertEqual(res2.status_code, status.HTTP_400_BAD_REQUEST)

        # Invalid Port (> 65535)
        res3 = self.client.put(
            reverse("super_admin:api_settings"),
            {"smtp_port": 99999},
            format="json",
        )
        self.assertEqual(res3.status_code, status.HTTP_400_BAD_REQUEST)

        # Invalid Email
        res4 = self.client.put(
            reverse("super_admin:api_settings"),
            {"support_email": "not-an-email"},
            format="json",
        )
        self.assertEqual(res4.status_code, status.HTTP_400_BAD_REQUEST)

        # Invalid file extension (missing leading dot)
        res5 = self.client.put(
            reverse("super_admin:api_settings"),
            {"allowed_file_extensions": "pdf, png"},
            format="json",
        )
        self.assertEqual(res5.status_code, status.HTTP_400_BAD_REQUEST)

    # -------------------------------------------------------------------------
    # 6. FORM POST SUBMISSION TEST
    # -------------------------------------------------------------------------
    def test_form_post_submission(self):
        """HTML Form POST updates settings and redirects with message."""
        self.client.force_login(self.super_admin)

        post_data = {
            "category": "General",
            "active_tab": "general",
            "platform_name": "AI Portal Direct Form",
            "support_email": "direct@portal.com",
            "support_phone": "+1 800 555 1234",
            "default_timezone": "UTC",
            "date_format": "YYYY-MM-DD",
            "default_currency": "EUR",
        }

        response = self.client.post(reverse("super_admin:settings"), post_data)
        self.assertEqual(response.status_code, status.HTTP_302_FOUND)

        self.settings_obj.refresh_from_db()
        self.assertEqual(self.settings_obj.platform_name, "AI Portal Direct Form")
        self.assertEqual(self.settings_obj.support_email, "direct@portal.com")
        self.assertEqual(self.settings_obj.default_currency, "EUR")

    # -------------------------------------------------------------------------
    # 7. LIVE EMAIL CONNECTION TEST
    # -------------------------------------------------------------------------
    def test_email_connection_test_console_backend(self):
        """Testing email connection for CONSOLE backend returns success."""
        self.client.force_authenticate(user=self.super_admin)

        res = self.client.post(
            reverse("super_admin:api_settings_test_email"),
            {"email_backend_type": "CONSOLE"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data.get("status"), "success")
        self.assertIn("Active backend is 'CONSOLE'", res.data.get("message", ""))

    def test_email_connection_test_requires_host(self):
        """Testing email connection without host returns 400 error."""
        self.client.force_authenticate(user=self.super_admin)

        res = self.client.post(
            reverse("super_admin:api_settings_test_email"),
            {"email_backend_type": "SMTP", "smtp_host": ""},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    # -------------------------------------------------------------------------
    # 8. RUNTIME ENFORCEMENT IN SERVICES
    # -------------------------------------------------------------------------
    def test_dynamic_upload_size_limit_enforced_in_file_security(self):
        """Changes to max_upload_size_mb are genuinely enforced by file security."""
        # Set max upload size to 2 MB
        self.settings_obj.max_upload_size_mb = 2
        self.settings_obj.save()

        # Create a mock 3 MB file
        large_content = b"%PDF-1.4 " + b"0" * (3 * 1024 * 1024)
        large_file = SimpleUploadedFile("invoice_3mb.pdf", large_content, content_type="application/pdf")

        # Must raise ValidationError because 3 MB > 2 MB
        with self.assertRaises(ValidationError) as ctx:
            validate_uploaded_file(large_file)
        self.assertIn("exceeds maximum permitted limit of 2 MB", str(ctx.exception))

        # Now increase limit to 10 MB
        self.settings_obj.max_upload_size_mb = 10
        self.settings_obj.save()

        # Same 3 MB file must now pass validation without error!
        sanitized = validate_uploaded_file(large_file)
        self.assertEqual(sanitized, "invoice_3mb.pdf")

    def test_dynamic_gemini_model_selection_in_ai_service(self):
        """Changes to gemini_model place the selected model first in candidate sequence."""
        self.settings_obj.gemini_model = "gemini-2.5-pro"
        self.settings_obj.save()

        models = get_runtime_gemini_models()
        self.assertEqual(models[0], "gemini-2.5-pro")

        self.settings_obj.gemini_model = "gemini-3.8-flash"
        self.settings_obj.save()

        models2 = get_runtime_gemini_models()
        self.assertEqual(models2[0], "gemini-3.8-flash")

    def test_all_13_gemini_models_switch_and_persist(self):
        """Verify all 13 Gemini models can be selected, saved, and prioritized in runtime candidate sequence."""
        requested_models = [
            "gemini-3.8-flash",
            "gemini-3.6-flash",
            "gemini-2-flash",
            "gemini-2-flash-lite",
            "gemini-2.5-flash",
            "gemini-2.5-flash-lite",
            "gemini-2.5-pro",
            "gemini-3-flash",
            "gemini-3.1-pro",
            "gemini-3.1-flash-lite",
            "gemini-3.5-flash-lite",
            "gemini-3.7-flash",
            "gemini-4-argon",
        ]
        self.client.force_authenticate(user=self.super_admin)

        for model_name in requested_models:
            response = self.client.put(
                reverse("super_admin:api_settings"),
                {"gemini_model": model_name, "category": "AI & OCR"},
                format="json",
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK, f"Failed updating {model_name}")
            self.settings_obj.refresh_from_db()
            self.assertEqual(self.settings_obj.gemini_model, model_name)

            runtime_candidates = get_runtime_gemini_models()
            self.assertEqual(runtime_candidates[0], model_name)

    def test_ai_settings_web_form_submission_ajax_and_redirect(self):
        """Verify the AI & OCR HTML form submits via AJAX and standard POST."""
        self.client.force_login(self.super_admin)

        # 1. AJAX submission
        ajax_payload = {
            "category": "AI & OCR",
            "active_tab": "ai",
            "gemini_model": "gemini-3.7-flash",
            "min_confidence_threshold": "78.50",
            "max_ai_retries": "4",
            "auto_flag_anomalies": "on",
        }
        resp = self.client.post(
            reverse("super_admin:settings") + "?tab=ai",
            data=ajax_payload,
            HTTP_X_REQUESTED_WITH="XMLHttpRequest",
        )
        self.assertEqual(resp.status_code, 200)
        json_data = resp.json()
        self.assertEqual(json_data["status"], "success")
        self.assertEqual(json_data["gemini_model"], "gemini-3.7-flash")

        self.settings_obj.refresh_from_db()
        self.assertEqual(self.settings_obj.gemini_model, "gemini-3.7-flash")
        self.assertEqual(self.settings_obj.min_confidence_threshold, Decimal("78.50"))
        self.assertEqual(self.settings_obj.max_ai_retries, 4)
        self.assertTrue(self.settings_obj.auto_flag_anomalies)

        # 2. Standard POST redirect submission
        std_payload = {
            "category": "AI & OCR",
            "active_tab": "ai",
            "gemini_model": "gemini-4-argon",
            "min_confidence_threshold": "82.00",
            "max_ai_retries": "2",
        }
        std_resp = self.client.post(
            reverse("super_admin:settings") + "?tab=ai",
            data=std_payload,
        )
        self.assertEqual(std_resp.status_code, 302)
        self.assertIn("tab=ai", std_resp.url)

        self.settings_obj.refresh_from_db()
        self.assertEqual(self.settings_obj.gemini_model, "gemini-4-argon")
        self.assertFalse(self.settings_obj.auto_flag_anomalies)

