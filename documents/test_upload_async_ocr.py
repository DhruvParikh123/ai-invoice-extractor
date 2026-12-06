"""
Regression Test Suite for Asynchronous OCR Ingestion (Stage 2).

Proves that:
1. Scanned PDFs (0 or negligible native text) do NOT run expensive PaddleOCR during HTTP upload.
2. Invoice images (PNG, JPG) do NOT run expensive PaddleOCR during HTTP upload.
3. Native text PDFs run fast pypdf extraction without blocking HTTP response.
4. Corrupted PDFs do not crash the upload endpoint and are safely scheduled for background processing.
5. Background Celery task executes full OCR asynchronously when needed.
"""

from decimal import Decimal
from unittest.mock import patch, MagicMock

from django.test import TestCase, override_settings
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient
from rest_framework import status

from accounts.models import User
from companies.models import Company
from documents.models import InvoiceDocument
from documents.tasks import process_invoice_task


class UploadAsyncOCRRegressionTestCase(TestCase):
    """
    Verifies that the upload endpoint stores documents and schedules background processing
    WITHOUT executing synchronous PaddleOCR during the HTTP upload request.
    """

    def setUp(self):
        self.company = Company.objects.create(
            name="Upload Concurrency Corp",
            default_currency="USD",
            is_active=True,
        )
        self.user = User.objects.create_user(
            username="upload_tester",
            email="upload@tester.local",
            password="testpassword123",
            company=self.company,
            role=User.Role.ADMIN,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def _create_minimal_pdf_bytes(self) -> bytes:
        """Returns minimal valid PDF without extractable font/text (simulating scanned PDF)."""
        return (
            b"%PDF-1.4\n"
            b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
            b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
            b"3 0 obj<</Type/Page/MediaBox[0 0 100 100]/Parent 2 0 R>>endobj\n"
            b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000052 00000 n \n0000000101 00000 n \n"
            b"trailer<</Size 4/Root 1 0 R>>\nstartxref\n160\n%%EOF\n"
        )

    def _create_native_text_pdf_bytes(self) -> bytes:
        """Returns valid PDF with rich extractable text using ReportLab."""
        from scripts.load_test_harness import generate_synthetic_pdf
        return generate_synthetic_pdf(
            invoice_number="INV-TEXT-001",
            subtotal=Decimal("200.00"),
            tax=Decimal("20.00"),
            total=Decimal("220.00"),
        )

    def _create_sample_png_bytes(self) -> bytes:
        """Returns minimal 1x1 valid PNG image bytes."""
        return (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc`\x00\x00\x00"
            b"\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
        )

    @override_settings(CELERY_TASK_ALWAYS_EAGER=False, INVOICE_AUTO_PROCESS_ENABLED=True)
    def test_scanned_pdf_upload_does_not_execute_synchronous_ocr(self):
        """
        Uploading a scanned PDF (negligible text) must NOT execute PaddleOCR during HTTP POST.
        It must immediately return HTTP 201 Created and enqueue background processing.
        """
        pdf_bytes = self._create_minimal_pdf_bytes()
        file_obj = SimpleUploadedFile("scanned_invoice.pdf", pdf_bytes, content_type="application/pdf")

        with patch("documents.services.process_document_ocr") as mock_ocr, \
             patch("documents.views.safe_dispatch_invoice_task") as mock_dispatch:
            mock_dispatch.return_value = ("task-scanned-01", True, None)

            response = self.client.post("/api/documents/upload/", {"file": file_obj}, format="multipart")

            # 1. Must return HTTP 201 Created immediately
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            # 2. Synchronous OCR must NEVER be called
            mock_ocr.assert_not_called()
            # 3. Background task must be dispatched
            mock_dispatch.assert_called_once()

            doc_id = response.data["document"]["id"]
            doc = InvoiceDocument.objects.get(pk=doc_id)
            # 4. Document status remains UPLOADED (ready for Celery worker)
            self.assertEqual(doc.status, InvoiceDocument.ProcessingStatus.UPLOADED)
            self.assertEqual(doc.ocr_extracted_text or "", "")

    @override_settings(CELERY_TASK_ALWAYS_EAGER=False, INVOICE_AUTO_PROCESS_ENABLED=True)
    def test_invoice_image_upload_does_not_execute_synchronous_ocr(self):
        """
        Uploading an image (PNG/JPG) must NOT execute PaddleOCR during HTTP POST.
        """
        png_bytes = self._create_sample_png_bytes()
        file_obj = SimpleUploadedFile("receipt_photo.png", png_bytes, content_type="image/png")

        with patch("documents.services.process_document_ocr") as mock_ocr, \
             patch("documents.views.safe_dispatch_invoice_task") as mock_dispatch:
            mock_dispatch.return_value = ("task-img-01", True, None)

            response = self.client.post("/api/documents/upload/", {"file": file_obj}, format="multipart")

            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            mock_ocr.assert_not_called()
            mock_dispatch.assert_called_once()

            doc_id = response.data["document"]["id"]
            doc = InvoiceDocument.objects.get(pk=doc_id)
            self.assertEqual(doc.status, InvoiceDocument.ProcessingStatus.UPLOADED)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=False, INVOICE_AUTO_PROCESS_ENABLED=True)
    def test_native_text_pdf_upload_extracts_text_fast_without_ocr(self):
        """
        Uploading a native text PDF extracts text via pypdf quickly and leaves status as UPLOADED.
        """
        pdf_bytes = self._create_native_text_pdf_bytes()
        file_obj = SimpleUploadedFile("native_invoice.pdf", pdf_bytes, content_type="application/pdf")

        with patch("documents.services.process_document_ocr") as mock_ocr, \
             patch("documents.views.safe_dispatch_invoice_task") as mock_dispatch:
            mock_dispatch.return_value = ("task-text-01", True, None)

            response = self.client.post("/api/documents/upload/", {"file": file_obj}, format="multipart")

            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            mock_ocr.assert_not_called()
            mock_dispatch.assert_called_once()

            doc_id = response.data["document"]["id"]
            doc = InvoiceDocument.objects.get(pk=doc_id)
            # Text was extracted natively
            self.assertIn("INV-TEXT-001", doc.ocr_extracted_text)
            self.assertEqual(doc.status, InvoiceDocument.ProcessingStatus.UPLOADED)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=False, INVOICE_AUTO_PROCESS_ENABLED=True)
    def test_corrupted_pdf_upload_handled_gracefully(self):
        """
        Uploading a corrupted PDF file does not cause unhandled HTTP 500 error;
        it accepts the file and delegates error handling to background pipeline.
        """
        corrupted_bytes = b"%PDF-corrupted-stream-garbage-bytes-1234567890"
        file_obj = SimpleUploadedFile("corrupt_invoice.pdf", corrupted_bytes, content_type="application/pdf")

        with patch("documents.services.process_document_ocr") as mock_ocr, \
             patch("documents.views.safe_dispatch_invoice_task") as mock_dispatch:
            mock_dispatch.return_value = ("task-corrupt-01", True, None)

            response = self.client.post("/api/documents/upload/", {"file": file_obj}, format="multipart")

            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            mock_ocr.assert_not_called()
            mock_dispatch.assert_called_once()

    def test_background_worker_executes_ocr_when_ocr_text_missing(self):
        """
        Proves that when Celery worker executes process_invoice_task on a document with missing
        ocr_extracted_text (e.g. Scanned PDF or Image), it executes OCR asynchronously.
        """
        pdf_bytes = self._create_minimal_pdf_bytes()
        file_obj = SimpleUploadedFile("async_scanned.pdf", pdf_bytes, content_type="application/pdf")
        doc = InvoiceDocument.objects.create(
            file=file_obj,
            file_name="async_scanned.pdf",
            file_type="PDF",
            uploaded_by=self.user,
            status=InvoiceDocument.ProcessingStatus.UPLOADED,
            ocr_extracted_text="",  # Empty text triggers asynchronous OCR in worker
        )

        with patch("documents.services.ocr_service.paddle_ocr_service.extract_text_and_layout") as mock_ocr_extract, \
             patch("documents.services.ai_service.gemini_ai_service.extract_from_ocr_text") as mock_ai_extract:
            
            mock_ocr_extract.return_value = {
                "full_text": "### SYNTHETIC LOAD TEST INVOICE ###\nINVOICE NUMBER: INV-ASYNC-OCR-01\nSUBTOTAL: $100.00\nTAX: $10.00\nTOTAL: $110.00\n",
                "page_count": 1,
                "total_lines": 5,
                "average_confidence": 0.95,
            }

            from documents.services.mock_ai_extractor import extract_mock_invoice_schema
            mock_ai_extract.return_value = extract_mock_invoice_schema(mock_ocr_extract.return_value["full_text"])

            result = process_invoice_task.apply(args=[doc.id], kwargs={"company_id": self.company.id}).result

            self.assertTrue(result["success"])
            mock_ocr_extract.assert_called_once()
            doc.refresh_from_db()
            self.assertEqual(doc.status, InvoiceDocument.ProcessingStatus.COMPLETED)
            self.assertIsNotNone(doc.invoice)
            self.assertEqual(doc.invoice.invoice_number, "INV-ASYNC-OCR-01")
