"""
Step 28 Test Suite: Celery + Redis Background Processing.

Tests:
  - Celery configuration loads and registers tasks
  - Redis broker configuration works
  - Background invoice processing Celery task runs
  - Document status transitions (UPLOADED -> PROCESSING -> COMPLETED / FAILED)
  - Duplicate processing prevention (completed & concurrent)
  - Gemini transient failure retry & retry limit
  - Safe error storage without leaking tracebacks
  - Email notification Celery task and error isolation
  - Company tenancy and security validation
  - Document status polling API endpoint
  - Async API enqueue response (HTTP 202 Accepted)
"""

import io
from decimal import Decimal
from unittest.mock import patch, MagicMock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from companies.models import Company
from documents.models import InvoiceDocument
from documents.services.ai_service import GeminiAIServiceError
from documents.tasks import process_invoice_task
from invoices.models import Invoice
from vendors.models import Vendor
from invoices.tasks import send_invoice_notification_email_task


class CeleryRedisConfigurationTestCase(TestCase):
    def test_celery_configuration_loads(self):
        """Celery application is configured and discovers project tasks."""
        import ai_invoice_assistant
        app = ai_invoice_assistant.celery_app

        self.assertIsNotNone(app)
        self.assertEqual(app.main, "ai_invoice_assistant")
        self.assertIn("documents.tasks.process_invoice_task", app.tasks)
        self.assertIn("invoices.tasks.send_invoice_notification_email_task", app.tasks)

    def test_redis_broker_settings_configured(self):
        """Redis broker and result backend URLs are configured in Django settings."""
        broker_url = getattr(settings, "CELERY_BROKER_URL", None)
        backend_url = getattr(settings, "CELERY_RESULT_BACKEND", None)

        self.assertIsNotNone(broker_url)
        self.assertTrue(broker_url.startswith("redis://"))
        self.assertIsNotNone(backend_url)
        self.assertTrue(backend_url.startswith("redis://"))


class BackgroundInvoiceProcessingTaskTestCase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.company = Company.objects.create(name="Acme Corp", default_currency="USD")
        self.other_company = Company.objects.create(name="Globex Inc", default_currency="USD")

        self.user = User.objects.create_user(
            username="testuser",
            email="testuser@acme.com",
            password="password123",
            company=self.company,
        )
        self.other_user = User.objects.create_user(
            username="otheruser",
            email="otheruser@globex.com",
            password="password123",
            company=self.other_company,
        )

        self.doc_file = SimpleUploadedFile("invoice_sample.pdf", b"%PDF-1.4 test invoice", content_type="application/pdf")
        self.document = InvoiceDocument.objects.create(
            file=self.doc_file,
            file_name="invoice_sample.pdf",
            file_type="PDF",
            file_size=1024,
            uploaded_by=self.user,
            status=InvoiceDocument.ProcessingStatus.UPLOADED,
            ocr_extracted_text="Invoice #INV-9988 Total $1,500.00",
        )

    def test_task_successful_invoice_processing(self):
        """Celery task processes document, transitions to COMPLETED, and links invoice."""
        vendor = Vendor.objects.create(name="Vendor ABC", company=self.company)
        invoice = Invoice.objects.create(
            company=self.company,
            vendor=vendor,
            invoice_number="INV-9988",
            invoice_date="2026-10-01",
            total_amount=Decimal("1500.00"),
            currency="USD",
            created_by=self.user,
        )

        mock_result = {
            "success": True,
            "pipeline_stage": "COMPLETED",
            "invoice": {"id": invoice.id, "invoice_number": invoice.invoice_number},
            "document": {"id": self.document.id, "status": "COMPLETED"},
        }

        # Set document invoice relation inside mock simulation
        def side_effect(*args, **kwargs):
            doc = kwargs.get("document") or (args[0] if args else self.document)
            doc.invoice = invoice
            doc.status = InvoiceDocument.ProcessingStatus.COMPLETED
            doc.save(update_fields=["invoice", "status"])
            return mock_result

        with patch("documents.tasks.invoice_processor.process_document", side_effect=side_effect):
            res = process_invoice_task.apply(args=[self.document.id]).result

        self.assertTrue(res["success"])
        self.assertEqual(res["document_id"], self.document.id)
        self.assertEqual(res["invoice_id"], invoice.id)

        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.COMPLETED)
        self.assertEqual(self.document.invoice_id, invoice.id)

    def test_task_failed_invoice_processing_safe_error(self):
        """Failed pipeline marks document FAILED, records safe error without exposing tracebacks."""
        mock_result = {
            "success": False,
            "pipeline_stage": "FAILED",
            "error": "OCR extraction yielded no readable text from document.",
        }

        with patch("documents.tasks.invoice_processor.process_document", return_value=mock_result):
            res = process_invoice_task.apply(args=[self.document.id]).result

        self.assertFalse(res["success"])
        self.assertEqual(res["document_id"], self.document.id)
        self.assertIn("OCR extraction yielded no readable text", res["error"])

        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.FAILED)
        self.assertEqual(
            self.document.ai_raw_data.get("pipeline_error"),
            "OCR extraction yielded no readable text from document.",
        )
        # Verify no raw traceback leaked
        self.assertNotIn("Traceback (most recent call last)", str(self.document.ai_raw_data))

    def test_duplicate_processing_prevention_already_completed(self):
        """Task prevents processing an already COMPLETED invoice document."""
        vendor = Vendor.objects.create(name="Vendor Done", company=self.company)
        invoice = Invoice.objects.create(
            company=self.company,
            vendor=vendor,
            invoice_number="INV-DONE",
            invoice_date="2026-10-01",
            total_amount=Decimal("100.00"),
            created_by=self.user,
        )
        self.document.status = InvoiceDocument.ProcessingStatus.COMPLETED
        self.document.invoice = invoice
        self.document.save()

        with patch("documents.tasks.invoice_processor.process_document") as mock_process:
            res = process_invoice_task.apply(args=[self.document.id]).result
            mock_process.assert_not_called()

        self.assertTrue(res["success"])
        self.assertTrue(res.get("already_completed"))
        self.assertEqual(res["invoice_id"], invoice.id)

    def test_duplicate_processing_prevention_already_processing(self):
        """Task prevents duplicate concurrent active execution on initial run."""
        self.document.status = InvoiceDocument.ProcessingStatus.PROCESSING
        self.document.processing_started_at = timezone.now()
        self.document.save()

        with patch("documents.tasks.invoice_processor.process_document") as mock_process:
            res = process_invoice_task.apply(args=[self.document.id]).result
            mock_process.assert_not_called()

        self.assertFalse(res["success"])
        self.assertTrue(res.get("already_processing"))
        self.assertIn("already being processed", res["error"])

    def test_company_isolation_security_validation(self):
        """Task enforces company isolation and rejects processing across company boundaries."""
        with patch("documents.tasks.invoice_processor.process_document") as mock_process:
            res = process_invoice_task.apply(
                kwargs={
                    "document_id": self.document.id,
                    "company_id": self.other_company.id,
                }
            ).result
            mock_process.assert_not_called()

        self.assertFalse(res["success"])
        self.assertIn("company mismatch", res["error"].lower())

    def test_gemini_temporary_failure_retry_and_limit(self):
        """Transient Gemini failure triggers retry, and marks document FAILED when limit is reached."""
        with patch("documents.tasks.invoice_processor.process_document", side_effect=GeminiAIServiceError("503 Service Unavailable")):
            # Simulate call at max retry limit (request.retries = 3)
            res = process_invoice_task.apply(args=[self.document.id], retries=3).result

        self.assertFalse(res["success"])
        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.FAILED)
        self.assertIn("Processing failed after 3 attempts", self.document.ai_raw_data.get("pipeline_error", ""))


class BackgroundEmailTaskTestCase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.company = Company.objects.create(name="Email Corp")
        self.user = User.objects.create_user(
            username="emailuser",
            email="recipient@example.com",
            password="pass",
            company=self.company,
        )
        self.vendor = Vendor.objects.create(name="Email Vendor", company=self.company)
        self.invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-EMAIL-01",
            invoice_date="2026-10-01",
            total_amount=Decimal("250.00"),
            created_by=self.user,
        )

    def test_send_invoice_notification_email_task_success(self):
        """Email Celery task dispatches email cleanly via InvoiceEmailService."""
        with patch("invoices.tasks.InvoiceEmailService.send_notification_email", return_value=True) as mock_send:
            res = send_invoice_notification_email_task.apply(
                kwargs={
                    "recipient_id": self.user.id,
                    "invoice_id": self.invoice.id,
                    "event": "SUBMIT_FOR_REVIEW",
                    "title": "Invoice Submitted",
                    "message": "Invoice INV-EMAIL-01 submitted for review.",
                }
            ).result

            mock_send.assert_called_once()
            self.assertTrue(res["success"])
            self.assertEqual(res["recipient_id"], self.user.id)
            self.assertEqual(res["invoice_id"], self.invoice.id)

    def test_email_failure_does_not_break_caller(self):
        """Email task failure logs safely and returns False without raising unhandled errors."""
        with patch("invoices.tasks.InvoiceEmailService.send_notification_email", side_effect=Exception("SMTP down")):
            res = send_invoice_notification_email_task.apply(
                kwargs={
                    "recipient_id": self.user.id,
                    "invoice_id": self.invoice.id,
                    "event": "SUBMIT_FOR_REVIEW",
                    "title": "Invoice Submitted",
                    "message": "Test message",
                },
                retries=3,
            ).result

        self.assertFalse(res["success"])
        self.assertIn("SMTP down", res["error"])


class DocumentStatusAndAsyncApiTestCase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.client = APIClient()

        self.company_a = Company.objects.create(name="Alpha Co")
        self.company_b = Company.objects.create(name="Beta Co")

        self.user_a = User.objects.create_user(
            username="alice",
            email="alice@alphaco.com",
            password="password123",
            company=self.company_a,
        )
        self.user_b = User.objects.create_user(
            username="bob",
            email="bob@betaco.com",
            password="password123",
            company=self.company_b,
        )

        self.client.force_authenticate(user=self.user_a)

        self.doc_file = SimpleUploadedFile("status_test.pdf", b"%PDF-1.4 sample", content_type="application/pdf")
        self.document = InvoiceDocument.objects.create(
            file=self.doc_file,
            file_name="status_test.pdf",
            file_type="PDF",
            file_size=2048,
            uploaded_by=self.user_a,
            status=InvoiceDocument.ProcessingStatus.PROCESSING,
        )

    def test_document_status_endpoint_processing(self):
        """GET /api/documents/<pk>/status/ returns PROCESSING state."""
        url = reverse("document-status", kwargs={"pk": self.document.id})
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["document_id"], self.document.id)
        self.assertEqual(response.data["status"], "PROCESSING")
        self.assertIsNone(response.data["error"])
        self.assertIsNone(response.data["invoice"])

    def test_document_status_endpoint_completed(self):
        """GET /api/documents/<pk>/status/ returns COMPLETED state with invoice details."""
        vendor = Vendor.objects.create(name="Status Vendor", company=self.company_a)
        invoice = Invoice.objects.create(
            company=self.company_a,
            vendor=vendor,
            invoice_number="INV-STAT-100",
            invoice_date="2026-10-01",
            total_amount=Decimal("890.50"),
            currency="USD",
            created_by=self.user_a,
        )
        self.document.status = InvoiceDocument.ProcessingStatus.COMPLETED
        self.document.invoice = invoice
        self.document.save()

        url = reverse("document-status", kwargs={"pk": self.document.id})
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "COMPLETED")
        self.assertEqual(response.data["invoice_id"], invoice.id)
        self.assertIsNotNone(response.data["invoice"])
        self.assertEqual(response.data["invoice"]["invoice_number"], "INV-STAT-100")
        self.assertEqual(response.data["invoice"]["vendor_name"], "Status Vendor")

    def test_document_status_endpoint_failed(self):
        """GET /api/documents/<pk>/status/ returns FAILED state with error message."""
        self.document.status = InvoiceDocument.ProcessingStatus.FAILED
        self.document.ai_raw_data = {"pipeline_error": "Gemini AI model quota exceeded."}
        self.document.save()

        url = reverse("document-status", kwargs={"pk": self.document.id})
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["status"], "FAILED")
        self.assertEqual(response.data["error"], "Gemini AI model quota exceeded.")

    def test_document_status_company_isolation_404(self):
        """User from another company receives 404 Not Found on document status endpoint."""
        self.client.force_authenticate(user=self.user_b)
        url = reverse("document-status", kwargs={"pk": self.document.id})
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_async_process_api_enqueues_celery_task(self):
        """POST /api/documents/process/ with async=True enqueues Celery task and returns 202 Accepted immediately."""
        url = reverse("document-process-pipeline")
        with patch("documents.tasks.process_invoice_task.delay") as mock_delay:
            mock_task = MagicMock()
            mock_task.id = "mock-celery-task-id-123"
            mock_delay.return_value = mock_task

            response = self.client.post(
                url,
                {"document_id": self.document.id, "async": True},
                format="json",
            )

            self.assertEqual(response.status_code, status.HTTP_202_ACCEPTED)
            self.assertTrue(response.data["queued"])
            self.assertEqual(response.data["task_id"], "mock-celery-task-id-123")
            self.assertEqual(response.data["document_id"], self.document.id)
            self.assertEqual(response.data["status"], "PROCESSING")
            mock_delay.assert_called_once()
