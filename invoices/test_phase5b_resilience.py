"""
Phase 5B — Load, Concurrency, and Resilience Test Suite.

Automated validation for Stage 5 Failure and Recovery scenarios:
  1. Temporary task-processing exception (transient retry, safe error, no traceback leak).
  2. Permanent document-processing failure (terminal FAILED status, no infinite loop).
  3. Worker interruption while documents are queued (scheduler drains backlog).
  4. Worker interruption while document is PROCESSING (stale recovery re-queues).
  5. Temporary Redis broker interruption (upload fallback, graceful recovery).
  6. Stale document beyond recovery threshold and max retries (terminal timeout).
  7. Duplicate task delivery (idempotency, duplicate execution skipped, zero double billing).
  8. Concurrent execution and DB locking safety (select_for_update, row-level protection).
"""

import datetime
from decimal import Decimal
from unittest.mock import patch, MagicMock

from django.test import TestCase, override_settings
from django.utils import timezone
from django.core.files.uploadedfile import SimpleUploadedFile
from kombu.exceptions import OperationalError
from rest_framework.test import APIClient
from rest_framework import status

from accounts.models import User
from companies.models import Company
from vendors.models import Vendor
from documents.models import InvoiceDocument
from invoices.models import Invoice, InvoiceItem
from documents.tasks import (
    process_invoice_task,
    process_pending_invoices,
    recover_stale_invoices,
)
from documents.views import safe_dispatch_invoice_task
from documents.services.ai_service import GeminiAIServiceError


class Phase5BResilienceTestCase(TestCase):
    """
    Validates failure resilience, concurrency isolation, and self-healing mechanisms.
    """

    def setUp(self):
        self.company = Company.objects.create(
            name="Resilience Enterprise Corp",
            default_currency="USD",
            is_active=True,
        )
        self.user = User.objects.create_user(
            username="resilience_admin",
            email="admin@resilience.local",
            password="testpassword123",
            company=self.company,
            role=User.Role.ADMIN,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create_sample_document(self, filename="resilience_inv.pdf", status=InvoiceDocument.ProcessingStatus.UPLOADED):
        from scripts.load_test_harness import generate_synthetic_pdf
        pdf_bytes = generate_synthetic_pdf(
            invoice_number="INV-RESIL-001",
            subtotal=Decimal("150.00"),
            tax=Decimal("15.00"),
            total=Decimal("165.00"),
        )
        file_obj = SimpleUploadedFile(filename, pdf_bytes, content_type="application/pdf")
        doc = InvoiceDocument.objects.create(
            file=file_obj,
            file_name=filename,
            file_type="PDF",
            uploaded_by=self.user,
            status=status,
            ocr_extracted_text="### SYNTHETIC LOAD TEST INVOICE ###\nINVOICE NUMBER: INV-RESIL-001\nSUBTOTAL: $150.00\nTAX: $15.00\nTOTAL: $165.00\n",
        )
        return doc

    def test_01_temporary_task_processing_exception(self):
        """
        Scenario 1: Simulate transient API exception (e.g. Gemini network timeout).
        Expected: Controlled retry countdown scheduled, safe error message, no traceback leaked.
        """
        doc = self._create_sample_document(status=InvoiceDocument.ProcessingStatus.UPLOADED)

        with patch("documents.tasks.invoice_processor.process_document", side_effect=ConnectionError("Upstream connection reset")):
            with patch.object(process_invoice_task, "retry") as mock_retry:
                mock_retry.side_effect = Exception("CeleryRetryScheduled")
                with self.assertRaises(Exception):
                    process_invoice_task.apply(args=[doc.id], kwargs={"company_id": self.company.id}, retries=0)

                self.assertTrue(mock_retry.called)
                retry_kwargs = mock_retry.call_args[1]
                self.assertIn("countdown", retry_kwargs)
                self.assertGreater(retry_kwargs["countdown"], 0)

        doc.refresh_from_db()
        self.assertNotIn("Traceback (most recent call last)", doc.last_processing_error or "")
        self.assertIn("Upstream connection reset", doc.last_processing_error or "")

    def test_02_permanent_document_processing_failure(self):
        """
        Scenario 2: Simulate permanent validation/parsing failure (corrupted invoice).
        Expected: Document marked FAILED immediately without retry.
        """
        doc = self._create_sample_document(status=InvoiceDocument.ProcessingStatus.UPLOADED)

        with patch("documents.tasks.invoice_processor.process_document") as mock_proc:
            mock_proc.return_value = {
                "success": False,
                "error": "Corrupted invoice structure: missing mandatory header and total fields.",
                "is_transient": False,
            }
            with patch.object(process_invoice_task, "retry") as mock_retry:
                result = process_invoice_task.apply(args=[doc.id], kwargs={"company_id": self.company.id}).result

                self.assertFalse(mock_retry.called)
                self.assertFalse(result["success"])
                doc.refresh_from_db()
                self.assertEqual(doc.status, InvoiceDocument.ProcessingStatus.FAILED)
                self.assertIn("Corrupted invoice structure", doc.last_processing_error)

    def test_03_celery_worker_interruption_while_documents_queued(self):
        """
        Scenario 3: Worker interruption while documents are in UPLOADED status.
        Expected: Scheduled recovery task process_pending_invoices identifies and queues pending docs.
        """
        doc1 = self._create_sample_document(filename="backlog1.pdf", status=InvoiceDocument.ProcessingStatus.UPLOADED)
        doc2 = self._create_sample_document(filename="backlog2.pdf", status=InvoiceDocument.ProcessingStatus.UPLOADED)

        with patch("documents.tasks.process_invoice_task.delay") as mock_delay:
            summary = process_pending_invoices()
            self.assertGreaterEqual(summary.get("queued", 0), 2)
            self.assertGreaterEqual(mock_delay.call_count, 2)

    def test_04_worker_interruption_while_document_processing(self):
        """
        Scenario 4: Worker interruption while a document is in PROCESSING status.
        Expected: Stale document exceeding timeout window is recovered and re-queued by process_pending_invoices.
        """
        doc = self._create_sample_document(status=InvoiceDocument.ProcessingStatus.PROCESSING)
        # Simulate worker died 15 minutes ago
        doc.processing_started_at = timezone.now() - datetime.timedelta(minutes=15)
        doc.processing_attempts = 1
        doc.save(update_fields=["status", "processing_started_at", "processing_attempts"])

        with patch("documents.tasks.process_invoice_task.delay") as mock_delay:
            summary = process_pending_invoices()
            self.assertGreaterEqual(summary.get("stale_recovered", 0), 1)
            mock_delay.assert_called_once()
            called_kwargs = mock_delay.call_args[1]
            self.assertEqual(called_kwargs["document_id"], doc.id)
            self.assertTrue(called_kwargs.get("from_scheduler"))

    def test_05_temporary_redis_broker_interruption(self):
        """
        Scenario 5: Temporary Redis broker interruption during document upload.
        Expected: safe_dispatch_invoice_task engages graceful fallback, HTTP 201/202 preserved.
        """
        from scripts.load_test_harness import generate_synthetic_pdf
        pdf_bytes = generate_synthetic_pdf("INV-BROKER-01", Decimal("100.00"), Decimal("10.00"), Decimal("110.00"))
        file_obj = SimpleUploadedFile("broker_test.pdf", pdf_bytes, content_type="application/pdf")

        with patch("documents.views.safe_dispatch_invoice_task", return_value=(None, False, "Redis connection timed out")):
            response = self.client.post(
                "/api/documents/upload/",
                {"file": file_obj, "auto_process": "true"},
                format="multipart",
            )
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            self.assertFalse(response.data.get("queued"))
            self.assertIn("Background processing will begin automatically", response.data.get("message", ""))

    def test_06_stale_document_exceeding_max_retries(self):
        """
        Scenario 6: Document in PROCESSING that has exceeded both stale window and max retries.
        Expected: Marked FAILED permanently, not retried infinitely.
        """
        doc = self._create_sample_document(status=InvoiceDocument.ProcessingStatus.PROCESSING)
        doc.processing_started_at = timezone.now() - datetime.timedelta(minutes=30)
        doc.processing_attempts = 4  # Exceeds max_retries = 3
        doc.save(update_fields=["status", "processing_started_at", "processing_attempts"])

        with patch("documents.tasks.process_invoice_task.delay") as mock_delay:
            summary = recover_stale_invoices()
            self.assertEqual(summary.get("stale_failed", 0), 1)
            doc.refresh_from_db()
            self.assertEqual(doc.status, InvoiceDocument.ProcessingStatus.FAILED)
            self.assertIn("maximum retry limit", doc.last_processing_error.lower())
            mock_delay.assert_not_called()

    def test_07_duplicate_task_delivery_prevention(self):
        """
        Scenario 7: Duplicate task delivery (same document dispatched twice concurrently).
        Expected: Second task claim detects active processing and skips execution safely.
        """
        doc = self._create_sample_document(status=InvoiceDocument.ProcessingStatus.PROCESSING)
        doc.processing_started_at = timezone.now() - datetime.timedelta(seconds=10)
        doc.save(update_fields=["status", "processing_started_at"])

        # Second delivery arrives
        res = process_invoice_task.apply(args=[doc.id], kwargs={"company_id": self.company.id}).result
        self.assertFalse(res["success"])
        self.assertTrue(res.get("already_processing"))
        self.assertIn("already being processed", res["error"].lower())

    def test_08_concurrent_retry_idempotency_and_no_duplicate_records(self):
        """
        Scenario 8: Task redelivery after initial completion does not duplicate invoice or items.
        Expected: Existing invoice reused idempotently, item count remains exactly 1.
        """
        doc = self._create_sample_document(status=InvoiceDocument.ProcessingStatus.UPLOADED)

        # First run creates invoice
        process_invoice_task.apply(args=[doc.id], kwargs={"company_id": self.company.id})
        doc.refresh_from_db()
        self.assertEqual(doc.status, InvoiceDocument.ProcessingStatus.COMPLETED)
        initial_invoice = doc.invoice
        self.assertIsNotNone(initial_invoice)
        initial_item_count = initial_invoice.items.count()
        self.assertEqual(initial_item_count, 1)

        # Second run (duplicate redelivery or retry)
        process_invoice_task.apply(args=[doc.id], kwargs={"company_id": self.company.id})
        doc.refresh_from_db()
        self.assertEqual(doc.invoice.id, initial_invoice.id)
        # Verify no second invoice was created
        matching_invoices = Invoice.objects.filter(invoice_number=initial_invoice.invoice_number, company=self.company)
        self.assertEqual(matching_invoices.count(), 1)
        self.assertEqual(initial_invoice.items.count(), 1)
