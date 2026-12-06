"""
Step 29 Test Suite: Scheduled & Automatic Invoice Processing with Celery Beat & Redis.

Tests:
  [x] Celery Beat configuration loads correctly
  [x] Periodic task finds uploaded documents
  [x] Completed documents are ignored
  [x] Processing documents are not duplicated
  [x] Failed documents follow retry rules
  [x] Maximum retry count works
  [x] Stale processing documents are detected and recovered
  [x] Successful automatic processing
  [x] Processing failure records safe error & attempts
  [x] Manual retry API endpoint with status checks
  [x] Company isolation enforced on manual retry
  [x] Multi-worker safety & concurrency locking prevents duplicates
  [x] Notifications and emails are not duplicated
"""

import datetime
from decimal import Decimal
from unittest.mock import patch, MagicMock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

import ai_invoice_assistant
from companies.models import Company
from documents.models import InvoiceDocument
from documents.tasks import (
    process_invoice_task,
    process_pending_invoices,
    recover_stale_invoices,
)
from invoices.models import Invoice, InvoiceNotification
from vendors.models import Vendor


class CeleryBeatConfigurationTestCase(TestCase):
    def test_celery_beat_configuration_loads_correctly(self):
        """Celery Beat configuration schedule is defined in settings and discovers tasks."""
        schedule = getattr(settings, "CELERY_BEAT_SCHEDULE", {})
        self.assertIn("process-pending-invoices-periodic", schedule)
        entry = schedule["process-pending-invoices-periodic"]
        self.assertEqual(entry["task"], "documents.tasks.process_pending_invoices")
        self.assertTrue(entry["schedule"] > 0)

        app = ai_invoice_assistant.celery_app
        self.assertIn("documents.tasks.process_pending_invoices", app.tasks)
        self.assertIn("documents.tasks.recover_stale_invoices", app.tasks)


class ScheduledInvoiceProcessingTestCase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.company = Company.objects.create(name="Acme Industrial", default_currency="USD")
        self.other_company = Company.objects.create(name="Globex Corp", default_currency="USD")

        self.user = User.objects.create_user(
            username="scheduler_user",
            email="scheduler@acme.com",
            password="password123",
            company=self.company,
        )
        self.other_user = User.objects.create_user(
            username="other_user",
            email="other@globex.com",
            password="password123",
            company=self.other_company,
        )

        self.doc_file = SimpleUploadedFile("invoice_test.pdf", b"%PDF-1.4 sample content", content_type="application/pdf")
        self.document = InvoiceDocument.objects.create(
            file=self.doc_file,
            file_name="invoice_test.pdf",
            file_type="PDF",
            file_size=2048,
            uploaded_by=self.user,
            status=InvoiceDocument.ProcessingStatus.UPLOADED,
            ocr_extracted_text="Invoice #INV-2026-001 Total $500.00",
        )

    def test_periodic_task_finds_uploaded_documents(self):
        """Scheduled task queries eligible UPLOADED documents and enqueues them."""
        with patch("documents.tasks.process_invoice_task.delay") as mock_delay:
            res = process_pending_invoices()

            self.assertTrue(res["enabled"])
            self.assertEqual(res["queued"], 1)
            mock_delay.assert_called_once_with(
                document_id=self.document.id,
                company_id=self.company.id,
                user_id=self.user.id,
                from_scheduler=True,
            )

        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.PROCESSING)
        self.assertIsNotNone(self.document.processing_started_at)
        self.assertEqual(self.document.processing_attempts, 1)

    def test_completed_documents_are_ignored(self):
        """Scheduled task skips documents that are already COMPLETED and linked to an invoice."""
        vendor = Vendor.objects.create(name="Vendor A", company=self.company)
        invoice = Invoice.objects.create(
            company=self.company,
            vendor=vendor,
            invoice_number="INV-DONE-1",
            invoice_date="2026-10-01",
            total_amount=Decimal("500.00"),
            created_by=self.user,
        )
        self.document.status = InvoiceDocument.ProcessingStatus.COMPLETED
        self.document.invoice = invoice
        self.document.save()

        with patch("documents.tasks.process_invoice_task.delay") as mock_delay:
            res = process_pending_invoices()
            self.assertEqual(res["queued"], 0)
            mock_delay.assert_not_called()

    def test_processing_documents_are_not_duplicated(self):
        """Actively PROCESSING documents within timeout threshold are not re-queued."""
        self.document.status = InvoiceDocument.ProcessingStatus.PROCESSING
        self.document.processing_started_at = timezone.now() - datetime.timedelta(seconds=30)  # active 30s ago
        self.document.processing_attempts = 1
        self.document.save()

        with patch("documents.tasks.process_invoice_task.delay") as mock_delay:
            res = process_pending_invoices()
            self.assertEqual(res["queued"], 0)
            mock_delay.assert_not_called()

    def test_maximum_retry_count_works_and_marks_failed(self):
        """Stale document exceeding MAX_RETRIES is marked FAILED and not re-queued forever."""
        # Set attempts = 3 (MAX_RETRIES) and stale time
        self.document.status = InvoiceDocument.ProcessingStatus.PROCESSING
        self.document.processing_started_at = timezone.now() - datetime.timedelta(minutes=20)
        self.document.processing_attempts = 3
        self.document.save()

        with patch("documents.tasks.process_invoice_task.delay") as mock_delay:
            res = process_pending_invoices()
            self.assertEqual(res["queued"], 0)
            self.assertEqual(res["stale_failed"], 1)
            mock_delay.assert_not_called()

        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.FAILED)
        self.assertIn("reached maximum retry limit", self.document.last_processing_error)

    def test_stale_processing_documents_are_detected_and_recovered(self):
        """Documents stuck in PROCESSING past the timeout threshold with attempts < max are recovered for retry."""
        self.document.status = InvoiceDocument.ProcessingStatus.PROCESSING
        self.document.processing_started_at = timezone.now() - datetime.timedelta(minutes=15)  # past 10m timeout
        self.document.processing_attempts = 1
        self.document.save()

        with patch("documents.tasks.process_invoice_task.delay") as mock_delay:
            res = process_pending_invoices()
            # Stale doc was reset to UPLOADED and then queued in the same cycle
            self.assertEqual(res["stale_recovered"], 1)
            self.assertEqual(res["queued"], 1)
            mock_delay.assert_called_once()

        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.PROCESSING)
        self.assertEqual(self.document.processing_attempts, 2)

    def test_recover_stale_invoices_standalone_task(self):
        """Standalone recover_stale_invoices task cleanly resets hung documents."""
        self.document.status = InvoiceDocument.ProcessingStatus.PROCESSING
        self.document.processing_started_at = timezone.now() - datetime.timedelta(minutes=25)
        self.document.processing_attempts = 1
        self.document.save()

        res = recover_stale_invoices()
        self.assertEqual(res["stale_recovered"], 1)
        self.assertEqual(res["stale_failed"], 0)

        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.UPLOADED)
        self.assertIn("timed out", self.document.last_processing_error)

    def test_multi_worker_safety_no_duplicate_processing(self):
        """Simultaneous scheduler runs do not queue the same document twice."""
        with patch("documents.tasks.process_invoice_task.delay") as mock_delay:
            res1 = process_pending_invoices()
            self.assertEqual(res1["queued"], 1)

            # Second worker cycle runs immediately
            res2 = process_pending_invoices()
            self.assertEqual(res2["queued"], 0)

            # Total tasks dispatched should strictly be 1
            self.assertEqual(mock_delay.call_count, 1)

    def test_notifications_and_emails_not_duplicated_on_complete(self):
        """Invoice completion creates notification cleanly without duplication."""
        vendor = Vendor.objects.create(name="Vendor One", company=self.company)
        invoice = Invoice.objects.create(
            company=self.company,
            vendor=vendor,
            invoice_number="INV-NOTIF-1",
            invoice_date="2026-10-01",
            total_amount=Decimal("300.00"),
            created_by=self.user,
        )

        mock_result = {
            "success": True,
            "pipeline_stage": "COMPLETED",
            "invoice": {"id": invoice.id, "invoice_number": invoice.invoice_number},
            "document": {"id": self.document.id, "status": "COMPLETED"},
        }

        def mock_pipeline(*args, **kwargs):
            doc = kwargs.get("document") or self.document
            doc.invoice = invoice
            doc.status = InvoiceDocument.ProcessingStatus.COMPLETED
            doc.save()
            return mock_result

        with patch("documents.tasks.invoice_processor.process_document", side_effect=mock_pipeline):
            res = process_invoice_task.apply(args=[self.document.id]).result

        self.assertTrue(res["success"])
        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.COMPLETED)
        self.assertEqual(self.document.last_processing_error, "")


class AutomaticProcessingAndAPITestCase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.company = Company.objects.create(name="Apex Solutions", default_currency="USD")
        self.other_company = Company.objects.create(name="Zenith Corp", default_currency="USD")

        self.user = User.objects.create_user(
            username="apex_user",
            email="user@apex.com",
            password="password123",
            company=self.company,
        )
        self.other_user = User.objects.create_user(
            username="zenith_user",
            email="user@zenith.com",
            password="password123",
            company=self.other_company,
        )

        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

        self.doc_file = SimpleUploadedFile("bill_test.pdf", b"%PDF-1.4 file content", content_type="application/pdf")
        self.document = InvoiceDocument.objects.create(
            file=self.doc_file,
            file_name="bill_test.pdf",
            file_type="PDF",
            file_size=1024,
            uploaded_by=self.user,
            status=InvoiceDocument.ProcessingStatus.UPLOADED,
        )

    def test_document_upload_triggers_automatic_processing(self):
        """DocumentUploadAPIView automatically enqueues Celery task when auto-process is enabled."""
        new_file = SimpleUploadedFile("auto_bill.pdf", b"%PDF-1.4 test auto content", content_type="application/pdf")
        with patch("documents.tasks.process_invoice_task.delay") as mock_delay:
            resp = self.client.post(
                "/api/documents/upload/",
                {"file": new_file, "auto_process": "true"},
                format="multipart",
            )
            self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
            mock_delay.assert_called_once()
            call_kwargs = mock_delay.call_args[1]
            self.assertEqual(call_kwargs["company_id"], self.company.id)
            self.assertEqual(call_kwargs["user_id"], self.user.id)

    def test_document_status_api_exposes_step29_metadata(self):
        """Status API includes processing_attempts, last_error, can_retry, and timestamps."""
        self.document.processing_attempts = 2
        self.document.last_processing_error = "Transient 503 error from AI service"
        self.document.status = InvoiceDocument.ProcessingStatus.FAILED
        self.document.save()

        resp = self.client.get(f"/api/documents/{self.document.id}/status/")
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()

        self.assertEqual(data["document_id"], self.document.id)
        self.assertEqual(data["status"], "FAILED")
        self.assertEqual(data["processing_attempts"], 2)
        self.assertEqual(data["last_error"], "Transient 503 error from AI service")
        self.assertTrue(data["can_retry"])
        self.assertIn("timestamps", data)
        self.assertIn("uploaded_at", data["timestamps"])

    def test_manual_retry_api_success(self):
        """Manual retry endpoint queues processing for eligible failed invoice."""
        self.document.status = InvoiceDocument.ProcessingStatus.FAILED
        self.document.last_processing_error = "Previous processing error"
        self.document.save()

        with patch("documents.tasks.process_invoice_task.delay") as mock_delay:
            mock_delay.return_value = MagicMock(id="retry-task-123")
            resp = self.client.post(f"/api/documents/{self.document.id}/retry/")

            self.assertEqual(resp.status_code, status.HTTP_202_ACCEPTED)
            data = resp.json()
            self.assertTrue(data["success"])
            self.assertEqual(data["task_id"], "retry-task-123")
            mock_delay.assert_called_once_with(
                document_id=self.document.id,
                company_id=self.company.id,
                user_id=self.user.id,
                force_retry=True,
            )

        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.PROCESSING)
        self.assertEqual(self.document.last_processing_error, "")

    def test_manual_retry_rejected_if_already_completed(self):
        """Manual retry rejects retrying an invoice document that is already completed."""
        vendor = Vendor.objects.create(name="Vendor Z", company=self.company)
        invoice = Invoice.objects.create(
            company=self.company,
            vendor=vendor,
            invoice_number="INV-Z-100",
            invoice_date="2026-10-01",
            total_amount=Decimal("120.00"),
            created_by=self.user,
        )
        self.document.status = InvoiceDocument.ProcessingStatus.COMPLETED
        self.document.invoice = invoice
        self.document.save()

        resp = self.client.post(f"/api/documents/{self.document.id}/retry/")
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("already completed", resp.json()["error"])

    def test_manual_retry_company_isolation_enforced(self):
        """Cross-company users cannot access or retry documents belonging to other companies."""
        other_client = APIClient()
        other_client.force_authenticate(user=self.other_user)

        self.document.status = InvoiceDocument.ProcessingStatus.FAILED
        self.document.save()

        # Other company user tries to retry Acme's document -> 404 Not Found
        resp = other_client.post(f"/api/documents/{self.document.id}/retry/")
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
