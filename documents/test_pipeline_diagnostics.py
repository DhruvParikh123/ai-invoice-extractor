"""
Test Suite: Invoice Processing Diagnostics, Reliability, and Speed Improvements.

Covers all 10 verification requirements:
1. Successful invoice-processing run
2. OCR or Gemini failure handling
3. Redis disconnection resilience
4. Task retry exhaustion & terminal status
5. Duplicate task submission prevention
6. Worker restart during processing recovery
7. Stale PROCESSING document recovery
8. Duplicate invoice prevention (idempotency)
9. Correct terminal status updates
10. Frontend status polling after completion or failure
11. Celery worker not blocked by debug delay
12. Native PDF text extraction bypassing unnecessary OCR
"""

import io
import datetime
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
from documents.services.ocr_service import paddle_ocr_service, PaddleOCRError
from documents.tasks import (
    process_invoice_task,
    process_pending_invoices,
    recover_stale_invoices,
)
from documents.views import safe_dispatch_invoice_task, sanitize_error_message
from invoices.invoice_saver import invoice_saver
from invoices.models import Invoice, InvoiceItem
from invoices.po_service import apply_debug_delay, is_running_in_celery
from invoices.schemas import InvoiceExtractionSchema
from invoices.invoice_validator import invoice_validator
from vendors.models import Vendor


class InvoiceProcessingDiagnosticsTestCase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.client = APIClient()

        self.company = Company.objects.create(name="Diagnostic Enterprise", default_currency="USD")
        self.user = User.objects.create_user(
            username="diaguser",
            email="diag@example.com",
            password="password123",
            company=self.company,
        )
        self.client.force_authenticate(user=self.user)

        self.sample_pdf = SimpleUploadedFile(
            "test_invoice.pdf",
            b"%PDF-1.4 sample content",
            content_type="application/pdf",
        )
        self.document = InvoiceDocument.objects.create(
            file=self.sample_pdf,
            file_name="test_invoice.pdf",
            file_type="PDF",
            file_size=2048,
            uploaded_by=self.user,
            status=InvoiceDocument.ProcessingStatus.UPLOADED,
            ocr_extracted_text="Invoice #INV-2026-TEST Date: 2026-10-15 Total: $1,250.00",
        )

    # 1. Successful invoice-processing run
    def test_successful_invoice_processing_run(self):
        """Pipeline successfully processes document through all stages and links invoice."""
        mock_raw_json = (
            '{"invoice_number": "INV-2026-TEST", "invoice_date": "2026-10-15", '
            '"vendor": {"name": "Alpha Vendor"}, "financials": {"subtotal": "1000.00", '
            '"total_amount": "1100.00", "tax_amount": "100.00", "currency": "USD"}, '
            '"line_items": [{"description": "Cloud Hosting", "quantity": "1", "unit_price": "1000.00", "total_price": "1000.00"}]}'
        )

        with patch("documents.services.ai_service.gemini_ai_service.client") as mock_client:
            mock_resp = MagicMock()
            mock_resp.text = mock_raw_json
            mock_client.models.generate_content.return_value = mock_resp

            res = process_invoice_task.apply(args=[self.document.id]).result

        self.assertTrue(res["success"])
        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.COMPLETED)
        self.assertIsNotNone(self.document.invoice_id)

        inv = self.document.invoice
        self.assertEqual(inv.invoice_number, "INV-2026-TEST")
        self.assertEqual(inv.vendor.name, "Alpha Vendor")
        self.assertEqual(inv.total_amount, Decimal("1100.00"))
        self.assertEqual(inv.items.count(), 1)

        # Observability check: stages tracked in telemetry
        stages = self.document.ai_raw_data.get("pipeline_stages", [])
        stage_names = [s.get("stage") for s in stages]
        self.assertIn("OCR", stage_names)
        self.assertIn("AI_EXTRACTION", stage_names)
        self.assertIn("VALIDATION", stage_names)
        self.assertIn("SAVING", stage_names)

    # 2. OCR or Gemini failure
    def test_ocr_failure_terminates_gracefully(self):
        """When OCR fails, pipeline terminates with FAILED status and records safe error."""
        self.document.ocr_extracted_text = ""
        self.document.save()

        with patch.object(paddle_ocr_service, "extract_text_and_layout", side_effect=PaddleOCRError("Corrupt PDF file")):
            res = process_invoice_task.apply(args=[self.document.id], kwargs={"force_reprocess_ocr": True}).result

        self.assertFalse(res["success"])
        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.FAILED)
        self.assertIn("Corrupt PDF file", self.document.last_processing_error)
        self.assertNotIn("Traceback", self.document.last_processing_error)

    def test_gemini_permanent_failure_does_not_retry_endlessly(self):
        """Permanent auth / 401 error fails immediately without attempting remaining models."""
        with patch("documents.services.ai_service.gemini_ai_service.client") as mock_client:
            mock_client.models.generate_content.side_effect = Exception("401 UNAUTHENTICATED: API_KEY is invalid")

            res = process_invoice_task.apply(args=[self.document.id]).result

        self.assertFalse(res["success"])
        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.FAILED)
        self.assertIn("credentials error", self.document.last_processing_error.lower())

    # 3. Redis disconnection
    def test_redis_disconnection_resilience(self):
        """safe_dispatch_invoice_task handles broker disconnection without throwing unhandled exceptions."""
        with patch("documents.tasks.process_invoice_task.delay", side_effect=ConnectionError("Error connecting to Redis")):
            task_id, is_queued, err = safe_dispatch_invoice_task(document_id=self.document.id)

        self.assertIsNone(task_id)
        self.assertFalse(is_queued)
        self.assertIn("Error connecting to Redis", err)

    # 4. Task retry exhaustion
    def test_task_retry_exhaustion_marks_failed(self):
        """When retries are exhausted on transient errors, document is marked FAILED and never left PROCESSING."""
        with patch("documents.tasks.invoice_processor.process_document", side_effect=GeminiAIServiceError("503 UNAVAILABLE")):
            res = process_invoice_task.apply(args=[self.document.id], retries=3).result

        self.assertFalse(res["success"])
        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.FAILED)
        self.assertIn("failed after 3 attempts", self.document.last_processing_error.lower())

    # 5. Duplicate task submission
    def test_duplicate_task_submission_prevention(self):
        """Submitting processing task for an actively processing document is safely rejected."""
        self.document.status = InvoiceDocument.ProcessingStatus.PROCESSING
        self.document.processing_started_at = timezone.now()
        self.document.save()

        with patch("documents.tasks.invoice_processor.process_document") as mock_proc:
            res = process_invoice_task.apply(args=[self.document.id]).result
            mock_proc.assert_not_called()

        self.assertFalse(res["success"])
        self.assertTrue(res.get("already_processing"))
        self.assertIn("already being processed", res["error"])

    def test_async_process_api_rejects_concurrent_duplicate(self):
        """API endpoint POST /api/documents/process/ rejects duplicate async processing on active doc."""
        self.document.status = InvoiceDocument.ProcessingStatus.PROCESSING
        self.document.processing_started_at = timezone.now()
        self.document.save()

        url = reverse("document-process-pipeline")
        with patch("documents.tasks.process_invoice_task.delay") as mock_delay:
            resp = self.client.post(url, {"document_id": self.document.id, "async": True}, format="json")
            mock_delay.assert_not_called()

        self.assertEqual(resp.status_code, status.HTTP_202_ACCEPTED)
        self.assertFalse(resp.data["queued"])
        self.assertIn("already being processed", resp.data["message"])

    # 6. Worker restart during processing & 7. Stale PROCESSING recovery
    def test_stale_processing_recovery_resets_for_retry(self):
        """Stale PROCESSING document (< max retries) is recovered and reset to UPLOADED by beat."""
        self.document.status = InvoiceDocument.ProcessingStatus.PROCESSING
        self.document.processing_started_at = timezone.now() - datetime.timedelta(seconds=700)
        self.document.processing_attempts = 1
        self.document.save()

        summary = recover_stale_invoices()
        self.assertEqual(summary["stale_recovered"], 1)

        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.UPLOADED)
        self.assertIn("timed out", self.document.last_processing_error)

    def test_stale_processing_recovery_marks_failed_on_max_retries(self):
        """Stale PROCESSING document that reached max attempts is terminated as FAILED."""
        self.document.status = InvoiceDocument.ProcessingStatus.PROCESSING
        self.document.processing_started_at = timezone.now() - datetime.timedelta(seconds=700)
        self.document.processing_attempts = 3
        self.document.save()

        summary = recover_stale_invoices()
        self.assertEqual(summary["stale_failed"], 1)

        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.FAILED)
        self.assertIn("reached maximum retry limit", self.document.last_processing_error)

    # 8. Duplicate invoice prevention (idempotency)
    def test_idempotent_task_rerun_does_not_create_duplicate_invoices(self):
        """Re-running save on the same document updates existing invoice without duplicate creation."""
        mock_raw_json = (
            '{"invoice_number": "INV-IDEM-01", "invoice_date": "2026-10-15", '
            '"vendor": {"name": "Idempotent Tech"}, "financials": {"subtotal": "500.00", '
            '"total_amount": "550.00", "tax_amount": "50.00", "currency": "USD"}, '
            '"line_items": [{"description": "Database Service", "quantity": "1", "unit_price": "500.00", "total_price": "500.00"}]}'
        )
        schema = InvoiceExtractionSchema.model_validate_json(mock_raw_json)
        val_result = invoice_validator.validate(schema)

        # Run 1
        res1 = invoice_saver.save(
            validation_result=val_result,
            document=self.document,
            company=self.company,
            user=self.user,
            raw_schema=schema,
        )
        first_invoice_id = res1["invoice_id"]

        # Run 2 (Simulate retry or re-processing)
        res2 = invoice_saver.save(
            validation_result=val_result,
            document=self.document,
            company=self.company,
            user=self.user,
            raw_schema=schema,
        )
        second_invoice_id = res2["invoice_id"]

        self.assertEqual(first_invoice_id, second_invoice_id)
        # Total invoices for this vendor + invoice_number must be exactly 1
        total_invoices = Invoice.objects.filter(company=self.company, invoice_number="INV-IDEM-01").count()
        self.assertEqual(total_invoices, 1)

        # Item count must remain 1 (old items deleted before re-creating)
        invoice = Invoice.objects.get(pk=first_invoice_id)
        self.assertEqual(invoice.items.count(), 1)

    # 9. Correct terminal status updates
    def test_terminal_failure_updates_status_cleanly(self):
        """Terminal unrecoverable exception guarantees document status FAILED."""
        with patch("documents.tasks.invoice_processor.process_document", side_effect=RuntimeError("Database corruption")):
            res = process_invoice_task.apply(args=[self.document.id]).result

        self.assertFalse(res["success"])
        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.FAILED)
        self.assertIn("Database corruption", self.document.last_processing_error)

    # 10. Frontend status polling after completion or failure
    def test_frontend_status_polling_terminal_completed(self):
        """Status API returns COMPLETED with invoice payload and is_stale=False."""
        vendor = Vendor.objects.create(name="Vendor Poll", company=self.company)
        invoice = Invoice.objects.create(
            company=self.company,
            vendor=vendor,
            invoice_number="INV-POLL-99",
            invoice_date="2026-10-15",
            total_amount=Decimal("300.00"),
            currency="USD",
        )
        self.document.status = InvoiceDocument.ProcessingStatus.COMPLETED
        self.document.invoice = invoice
        self.document.ai_raw_data = {"current_stage": "COMPLETED", "pipeline_stages": [{"stage": "COMPLETED", "status": "COMPLETED"}]}
        self.document.save()

        url = reverse("document-status", kwargs={"pk": self.document.id})
        resp = self.client.get(url)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "COMPLETED")
        self.assertEqual(resp.data["current_stage"], "COMPLETED")
        self.assertFalse(resp.data["is_stale"])
        self.assertIsNotNone(resp.data["invoice"])
        self.assertEqual(resp.data["invoice"]["id"], invoice.id)

    def test_frontend_status_polling_terminal_failed(self):
        """Status API returns FAILED with sanitized error and can_retry=True."""
        dummy_key = "AIza" + "SyD99999999999999999999999999999999"
        self.document.status = InvoiceDocument.ProcessingStatus.FAILED
        self.document.last_processing_error = f"AI key {dummy_key} expired"
        self.document.save()

        url = reverse("document-status", kwargs={"pk": self.document.id})
        resp = self.client.get(url)

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data["status"], "FAILED")
        self.assertTrue(resp.data["can_retry"])
        # API key is sanitized and not exposed in logs or API
        self.assertNotIn(dummy_key, resp.data["last_error"])
        self.assertIn("[REDACTED_API_KEY]", resp.data["last_error"])

    # 11. Celery worker not blocked by debug delay
    @override_settings(DEBUG_PROCESSING_DELAY_SECONDS=3)
    def test_apply_debug_delay_skipped_inside_celery_worker(self):
        """When executing inside a Celery task, apply_debug_delay avoids blocking worker."""
        with patch("invoices.po_service.is_running_in_celery", return_value=True):
            with patch("time.sleep") as mock_sleep:
                apply_debug_delay("OCR Stage")
                mock_sleep.assert_not_called()

    # 12. Native PDF text extraction bypassing unnecessary OCR
    def test_extract_text_and_layout_bypasses_ocr_on_native_pdf(self):
        """Native digital PDF text skips PaddleOCR engine prediction."""
        dummy_pdf_path = "sample_invoice.pdf"
        fake_text = "INVOICE #99001\nCompany: Acme Labs\nSubtotal: $4,500.00\nTotal Due: $4,950.00\nThank you for your business!"

        with patch("pypdf.PdfReader") as mock_reader_cls, patch("os.path.exists", return_value=True):
            mock_reader = MagicMock()
            mock_page = MagicMock()
            mock_page.extract_text.return_value = fake_text
            mock_reader.pages = [mock_page]
            mock_reader_cls.return_value = mock_reader

            with patch.object(paddle_ocr_service, "predict") as mock_predict:
                result = paddle_ocr_service.extract_text_and_layout(dummy_pdf_path, skip_ocr_if_text_available=True)
                mock_predict.assert_not_called()

        self.assertEqual(result["source"], "native_digital_pdf")
        self.assertIn("INVOICE #99001", result["full_text"])
        self.assertEqual(result["average_confidence"], 1.0)

    # 13. Stale PROCESSING Status & Concurrency Claims (Point 11 Requirements)
    def test_processing_with_missing_timestamp_and_zero_attempts_claims_and_processes(self):
        """Document in PROCESSING with missing timestamp and 0 attempts is treated as inconsistent and claimed."""
        self.document.status = InvoiceDocument.ProcessingStatus.PROCESSING
        self.document.processing_started_at = None
        self.document.processing_attempts = 0
        self.document.save()

        with patch("documents.tasks.invoice_processor.process_document") as mock_proc:
            mock_proc.return_value = {
                "success": True,
                "invoice": {"id": 101, "invoice_number": "INV-CLAIM-01"},
            }
            res = process_invoice_task.apply(args=[self.document.id]).result
            mock_proc.assert_called_once()

        self.assertTrue(res["success"])
        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.COMPLETED)
        self.assertEqual(self.document.processing_attempts, 1)
        self.assertIsNotNone(self.document.processing_started_at)

    def test_processing_with_missing_timestamp_recovered_by_scheduler(self):
        """Scheduler recover_stale_invoices recovers inconsistent PROCESSING document with missing timestamp."""
        self.document.status = InvoiceDocument.ProcessingStatus.PROCESSING
        self.document.processing_started_at = None
        self.document.processing_attempts = 0
        self.document.save()

        summary = recover_stale_invoices()
        self.assertEqual(summary["stale_recovered"], 1)

        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.UPLOADED)
        self.assertIn("inconsistent PROCESSING state", self.document.last_processing_error)

    def test_processing_with_valid_recent_timestamp_preserves_duplicate_protection(self):
        """Document in PROCESSING with recent valid timestamp preserves duplicate execution protection."""
        self.document.status = InvoiceDocument.ProcessingStatus.PROCESSING
        self.document.processing_started_at = timezone.now() - datetime.timedelta(seconds=20)
        self.document.processing_attempts = 1
        self.document.save()

        with patch("documents.tasks.invoice_processor.process_document") as mock_proc:
            res = process_invoice_task.apply(args=[self.document.id]).result
            mock_proc.assert_not_called()

        self.assertFalse(res["success"])
        self.assertTrue(res.get("already_processing"))
        self.assertIn("already being processed", res["error"])

    def test_processing_with_expired_timestamp_at_max_retries_marks_failed(self):
        """Document in PROCESSING with expired timestamp and max retries is terminated as FAILED."""
        self.document.status = InvoiceDocument.ProcessingStatus.PROCESSING
        self.document.processing_started_at = timezone.now() - datetime.timedelta(seconds=700)
        self.document.processing_attempts = 3
        self.document.save()

        with patch("documents.tasks.invoice_processor.process_document") as mock_proc:
            res = process_invoice_task.apply(args=[self.document.id]).result
            mock_proc.assert_not_called()

        self.assertFalse(res["success"])
        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.FAILED)
        self.assertIn("reached maximum retry limit", self.document.last_processing_error)

    def test_concurrent_attempts_to_claim_one_document_blocks_duplicate(self):
        """When Worker 1 claims a document, Worker 2 attempting to claim it is blocked from duplicate processing."""
        # Worker 1 claim
        self.document.status = InvoiceDocument.ProcessingStatus.PROCESSING
        self.document.processing_started_at = timezone.now()
        self.document.ai_raw_data = {"task_id": "worker-1-task-id"}
        self.document.save()

        # Worker 2 attempt
        with patch("documents.tasks.invoice_processor.process_document") as mock_proc:
            res2 = process_invoice_task.apply(args=[self.document.id]).result
            mock_proc.assert_not_called()

        self.assertFalse(res2["success"])
        self.assertTrue(res2.get("already_processing"))

    def test_completed_document_cannot_be_processed_again_without_force_retry(self):
        """Completed document is skipped unless force_retry=True is provided."""
        vendor = Vendor.objects.create(name="Completed Vendor", company=self.company)
        invoice = Invoice.objects.create(
            company=self.company,
            vendor=vendor,
            invoice_number="INV-DONE-99",
            invoice_date="2026-10-15",
            total_amount=Decimal("150.00"),
            currency="USD",
            created_by=self.user,
        )
        self.document.status = InvoiceDocument.ProcessingStatus.COMPLETED
        self.document.invoice = invoice
        self.document.save()

        with patch("documents.tasks.invoice_processor.process_document") as mock_proc:
            res = process_invoice_task.apply(args=[self.document.id], kwargs={"force_retry": False}).result
            mock_proc.assert_not_called()

        self.assertTrue(res["success"])
        self.assertTrue(res.get("already_completed"))
        self.assertEqual(res["invoice_id"], invoice.id)

        # With force_retry=True, it allows re-processing
        with patch("documents.tasks.invoice_processor.process_document") as mock_proc:
            mock_proc.return_value = {"success": True, "invoice": {"id": invoice.id}}
            res_retry = process_invoice_task.apply(args=[self.document.id], kwargs={"force_retry": True}).result
            mock_proc.assert_called_once()

        self.assertTrue(res_retry["success"])
