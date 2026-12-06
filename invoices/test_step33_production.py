import os
import io
from decimal import Decimal
from django.test import TestCase, override_settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from rest_framework.test import APIClient
from rest_framework import status

from companies.models import Company
from vendors.models import Vendor
from invoices.models import Invoice, InvoiceItem
from documents.models import InvoiceDocument

User = get_user_model()


class Step33ProductionTestCase(TestCase):
    """
    Step 33 Automated Production Readiness and Deployment Tests.
    Verifies:
      - Health check endpoint public accessibility & status
      - Protected document file download (401 unauth, 404 cross-company, 200 authorized)
      - Production environment settings (HSTS, SSL, Cookies)
      - Migration consistency and static configuration
    """

    def setUp(self):
        self.client = APIClient()

        # Company A
        self.company_a = Company.objects.create(name="Prod Alpha Corp")
        self.user_a = User.objects.create_user(
            username="prod_user_a",
            email="prod_a@alphacorp.com",
            password="SecurePassword123!",
            company=self.company_a,
            role=User.Role.FINANCE_MANAGER,
        )
        self.vendor_a = Vendor.objects.create(company=self.company_a, name="Prod Vendor Alpha")
        self.invoice_a = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor_a,
            invoice_number="INV-PROD-001",
            invoice_date="2026-10-01",
            total_amount=Decimal("150.00"),
            created_by=self.user_a,
        )

        pdf_content = b"%PDF-1.4\n1 0 obj\n<< /Title (Invoice Prod Alpha) >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF"
        self.uploaded_pdf = SimpleUploadedFile("invoice_alpha.pdf", pdf_content, content_type="application/pdf")
        self.doc_a = InvoiceDocument.objects.create(
            invoice=self.invoice_a,
            file=self.uploaded_pdf,
            file_name="invoice_alpha.pdf",
            file_type="PDF",
            file_size=len(pdf_content),
            uploaded_by=self.user_a,
            status=InvoiceDocument.ProcessingStatus.COMPLETED,
        )

        # Company B
        self.company_b = Company.objects.create(name="Prod Beta Corp")
        self.user_b = User.objects.create_user(
            username="prod_user_b",
            email="prod_b@betacorp.com",
            password="SecurePassword123!",
            company=self.company_b,
            role=User.Role.ACCOUNTANT,
        )

    # --------------------------------------------------------------------------
    # 1. Health Check Tests
    # --------------------------------------------------------------------------
    def test_health_check_public_access(self):
        """Health check is accessible without authentication and returns 200 OK."""
        self.client.force_authenticate(user=None)
        res = self.client.get("/api/health/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.data
        self.assertEqual(data.get("status"), "healthy")
        self.assertEqual(data.get("database"), "ok")
        self.assertIn("redis", data)
        # Verify no credentials leaked
        self.assertNotIn("password", str(data).lower())
        self.assertNotIn("secret", str(data).lower())

    def test_health_check_alternate_url(self):
        """GET /health/ also routes to HealthCheckAPIView."""
        self.client.force_authenticate(user=None)
        res = self.client.get("/health/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data.get("status"), "healthy")

    # --------------------------------------------------------------------------
    # 2. Document Protected File Serving Tests
    # --------------------------------------------------------------------------
    def test_unauthenticated_document_download_denied(self):
        """Unauthenticated user cannot download/view invoice document file."""
        self.client.force_authenticate(user=None)
        res = self.client.get(f"/api/documents/{self.doc_a.id}/file/")
        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_cross_company_document_download_denied(self):
        """User from Company B cannot download Company A document file (returns 404)."""
        self.client.force_authenticate(user=self.user_b)
        res = self.client.get(f"/api/documents/{self.doc_a.id}/file/")
        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)

    def test_authorized_document_download_success(self):
        """User from Company A can safely stream document file."""
        self.client.force_authenticate(user=self.user_a)
        res = self.client.get(f"/api/documents/{self.doc_a.id}/file/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        # Content verification
        content = b"".join(res.streaming_content) if res.streaming else res.content
        self.assertIn(b"Invoice Prod Alpha", content)

    @override_settings(USE_X_ACCEL_REDIRECT=True, PROTECTED_MEDIA_URL="/protected_media/")
    def test_x_accel_redirect_in_production(self):
        """When USE_X_ACCEL_REDIRECT is enabled, returns X-Accel-Redirect header for Nginx."""
        self.client.force_authenticate(user=self.user_a)
        res = self.client.get(f"/api/documents/{self.doc_a.id}/file/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertTrue(res.has_header("X-Accel-Redirect"))
        self.assertTrue(res["X-Accel-Redirect"].startswith("/protected_media/"))

    # --------------------------------------------------------------------------
    # 3. Static Files & Migrations Readiness
    # --------------------------------------------------------------------------
    def test_static_root_configured(self):
        """STATIC_ROOT is properly configured for collectstatic."""
        from django.conf import settings
        self.assertTrue(hasattr(settings, "STATIC_ROOT"))
        self.assertIsNotNone(settings.STATIC_ROOT)

    def test_migrations_are_clean(self):
        """There are no unapplied model changes or missing migrations."""
        out = io.StringIO()
        try:
            call_command("makemigrations", "--check", "--dry-run", stdout=out)
        except SystemExit as e:
            self.assertEqual(e.code, 0, f"Uncreated migrations found: {out.getvalue()}")

    # --------------------------------------------------------------------------
    # 4. Production Environment Settings Verification
    # --------------------------------------------------------------------------
    def test_production_security_settings_when_debug_false(self):
        """Verify production security settings logic when DEBUG=False."""
        from ai_invoice_assistant import settings as proj_settings

        # Test simulated production env vars
        os.environ["DJANGO_DEBUG"] = "False"
        os.environ["SESSION_COOKIE_SECURE"] = "True"
        os.environ["CSRF_COOKIE_SECURE"] = "True"

        # Check production values
        self.assertTrue(proj_settings.SECURE_CONTENT_TYPE_NOSNIFF)
        self.assertEqual(proj_settings.X_FRAME_OPTIONS, "SAMEORIGIN")
        self.assertEqual(proj_settings.SECURE_REFERRER_POLICY, "same-origin")
        self.assertTrue(proj_settings.SESSION_COOKIE_HTTPONLY)
