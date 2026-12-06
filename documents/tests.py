import os
import io
import tempfile
import shutil
from PIL import Image, ImageDraw
from django.test import TestCase, override_settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework import status
# pyrefly: ignore [missing-import]
from .models import InvoiceDocument
# pyrefly: ignore [missing-import]
from .ocr_service import PaddleOCRService, paddle_ocr_service, process_document_ocr
# pyrefly: ignore [missing-import]
from .services import process_document_text_extraction


def create_test_invoice_image(text_lines=None) -> Image.Image:
    """Helper to generate a clean synthetic invoice image with legible text."""
    if text_lines is None:
        text_lines = [
            "TAX INVOICE",
            "Invoice Number: INV-2026-001",
            "Vendor: Global Logistics Ltd",
            "Total Amount: $4,500.00",
            "Due Date: 2026-10-30",
        ]

    width, height = 700, 300
    img = Image.new("RGB", (width, height), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)

    y_offset = 30
    for line in text_lines:
        draw.text((30, y_offset), line, fill=(0, 0, 0))
        y_offset += 45

    return img


def create_test_image_bytes(text_lines=None) -> bytes:
    """Helper to generate PNG image bytes."""
    img = create_test_invoice_image(text_lines)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def create_scanned_pdf_bytes(text_lines=None) -> bytes:
    """
    Helper to generate a scanned PDF (pure raster image embedded in PDF with no text stream).
    pypdf will extract 0 text characters from this, forcing OCR.
    """
    img = create_test_invoice_image(text_lines)
    buf = io.BytesIO()
    img.save(buf, format="PDF")
    return buf.getvalue()


def create_text_pdf_bytes() -> bytes:
    """Helper to generate a native text-based PDF using reportlab."""
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(100, 750, "INVOICE #TXT-100")
    c.drawString(100, 700, "Native Text Invoice Content for PyPDF Extraction Test")
    c.drawString(100, 650, "Total Due: $999.00")
    c.showPage()
    c.save()
    return buf.getvalue()


class PaddleOCRServiceTestCase(TestCase):
    """Test PaddleOCR 3.x service pipeline methods directly."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.temp_dir = tempfile.mkdtemp()
        cls.image_path = os.path.join(cls.temp_dir, "test_invoice.png")
        cls.pdf_path = os.path.join(cls.temp_dir, "test_scanned.pdf")

        # Save test files
        img = create_test_invoice_image()
        img.save(cls.image_path, "PNG")
        img.save(cls.pdf_path, "PDF")

        cls.ocr_service = PaddleOCRService(lang="en")

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(cls.temp_dir, ignore_errors=True)

    def test_paddleocr_predict_image(self):
        """Test PaddleOCR 3.x predict pipeline on an image."""
        results = self.ocr_service.predict(self.image_path)
        self.assertIsInstance(results, list)
        self.assertGreater(len(results), 0)

        first_page = results[0]
        rec_texts = first_page.get("rec_texts", [])
        combined = " ".join(rec_texts)

        self.assertIn("INV-2026-001", combined)
        self.assertIn("Global", combined)

    def test_paddleocr_predict_scanned_pdf(self):
        """Test PaddleOCR 3.x predict pipeline on a scanned PDF."""
        results = self.ocr_service.predict(self.pdf_path)
        self.assertIsInstance(results, list)
        self.assertGreaterEqual(len(results), 1)

        rec_texts = results[0].get("rec_texts", [])
        combined = " ".join(rec_texts)
        self.assertIn("INV-2026-001", combined)

    def test_extract_text_and_layout(self):
        """Test structured text and layout extraction."""
        data = self.ocr_service.extract_text_and_layout(self.image_path)
        self.assertIn("full_text", data)
        self.assertIn("pages", data)
        self.assertEqual(data["page_count"], 1)
        self.assertGreater(data["total_lines"], 0)
        self.assertGreater(data["average_confidence"], 0.7)

        # Check line-level detail
        first_page = data["pages"][0]
        self.assertGreater(len(first_page["lines"]), 0)
        line0 = first_page["lines"][0]
        self.assertIn("text", line0)
        self.assertIn("confidence", line0)


class DocumentOCRProcessTestCase(TestCase):
    """Test InvoiceDocument model processing with PaddleOCR and intelligent fallback."""

    def setUp(self):
        self.temp_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_process_document_ocr_image(self):
        """Test process_document_ocr on an uploaded PNG invoice."""
        image_bytes = create_test_image_bytes()
        doc = InvoiceDocument.objects.create(
            file=SimpleUploadedFile("inv_ocr_test.png", image_bytes, content_type="image/png"),
            file_name="inv_ocr_test.png",
            file_type="PNG",
            file_size=len(image_bytes),
        )

        result = process_document_ocr(doc)
        self.assertTrue(result["success"])
        self.assertEqual(result["engine"], "paddleocr_3.x")

        doc.refresh_from_db()
        self.assertEqual(doc.status, InvoiceDocument.ProcessingStatus.COMPLETED)
        self.assertIn("INV-2026-001", doc.ocr_extracted_text)
        self.assertEqual(doc.ai_raw_data["extraction_engine"], "paddleocr_3.x")
        self.assertEqual(doc.ai_raw_data["extraction_type"], "scanned_ocr")
        self.assertGreater(doc.ai_raw_data["average_confidence"], 0.7)

    def test_smart_text_extraction_scanned_pdf_fallback(self):
        """
        Test process_document_text_extraction on a scanned PDF.
        pypdf extracts < 50 chars -> automatically falls back to PaddleOCR 3.x!
        """
        pdf_bytes = create_scanned_pdf_bytes()
        doc = InvoiceDocument.objects.create(
            file=SimpleUploadedFile("scanned_invoice.pdf", pdf_bytes, content_type="application/pdf"),
            file_name="scanned_invoice.pdf",
            file_type="PDF",
            file_size=len(pdf_bytes),
        )

        result = process_document_text_extraction(doc, auto_fallback_to_ocr=True)
        self.assertTrue(result["success"])
        self.assertEqual(result["engine"], "paddleocr_3.x")

        doc.refresh_from_db()
        self.assertEqual(doc.status, InvoiceDocument.ProcessingStatus.COMPLETED)
        self.assertIn("INV-2026-001", doc.ocr_extracted_text)
        self.assertEqual(doc.ai_raw_data["extraction_engine"], "paddleocr_3.x")

    def test_smart_text_extraction_native_pdf(self):
        """Test process_document_text_extraction on a native text PDF uses pypdf."""
        pdf_bytes = create_text_pdf_bytes()
        doc = InvoiceDocument.objects.create(
            file=SimpleUploadedFile("native_text.pdf", pdf_bytes, content_type="application/pdf"),
            file_name="native_text.pdf",
            file_type="PDF",
            file_size=len(pdf_bytes),
        )

        result = process_document_text_extraction(doc)
        self.assertTrue(result["success"])
        self.assertEqual(result["engine"], "pypdf")

        doc.refresh_from_db()
        self.assertEqual(doc.status, InvoiceDocument.ProcessingStatus.COMPLETED)
        self.assertIn("TXT-100", doc.ocr_extracted_text)
        self.assertEqual(doc.ai_raw_data["extraction_engine"], "pypdf")


class DocumentOCRAPITestCase(TestCase):
    """Test REST API endpoints for upload and OCR triggering."""

    def setUp(self):
        from accounts.models import User
        from companies.models import Company
        self.client = APIClient()
        self.company = Company.objects.create(name="Doc Test Co")
        self.user = User.objects.create_user(
            username="doc_test_runner",
            password="password123",
            company=self.company,
            role=User.Role.ADMIN,
        )
        self.client.force_authenticate(user=self.user)

    def test_upload_image_triggers_automatic_ocr(self):
        """Test that uploading an image ingests document with UPLOADED status for asynchronous OCR processing."""
        image_bytes = create_test_image_bytes()
        uploaded_file = SimpleUploadedFile("api_invoice.png", image_bytes, content_type="image/png")

        url = reverse("document-upload")
        response = self.client.post(url, {"file": uploaded_file}, format="multipart")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        doc_data = response.data["document"]
        self.assertEqual(doc_data["status"], "UPLOADED")

    def test_explicit_ocr_endpoint(self):
        """Test POST /api/documents/<id>/ocr/ endpoint."""
        image_bytes = create_test_image_bytes()
        doc = InvoiceDocument.objects.create(
            file=SimpleUploadedFile("manual_ocr.png", image_bytes, content_type="image/png"),
            file_name="manual_ocr.png",
            file_type="PNG",
            file_size=len(image_bytes),
            status=InvoiceDocument.ProcessingStatus.UPLOADED,
            uploaded_by=self.user,
        )

        url = reverse("document-ocr", kwargs={"pk": doc.id})
        response = self.client.post(url, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["result"]["success"])
        self.assertEqual(response.data["result"]["engine"], "paddleocr_3.x")
        self.assertIn("INV-2026-001", response.data["document"]["ocr_extracted_text"])


class DocumentProcessPipelineAPITestCase(TestCase):
    """Test unified end-to-end pipeline API endpoint (/api/documents/process/)."""

    def setUp(self):
        from accounts.models import User
        from companies.models import Company
        self.client = APIClient()
        self.company = Company.objects.create(name="Pipeline Test Co")
        self.user = User.objects.create_user(
            username="pipe_test_runner",
            password="password123",
            company=self.company,
            role=User.Role.ADMIN,
        )
        self.client.force_authenticate(user=self.user)

    def _get_mock_extraction(self):
        from invoices.schemas import (
            InvoiceExtractionSchema,
            VendorExtraction,
            CustomerExtraction,
            FinancialTotalsExtraction,
            LineItemExtraction,
        )
        return InvoiceExtractionSchema(
            invoice_number="INV-PIPE-777",
            invoice_date="2026-10-01",
            due_date="2026-10-31",
            vendor=VendorExtraction(
                name="Pipeline Test Vendor Inc",
                address="123 Pipeline Way",
                tax_id="US-998877",
            ),
            customer=CustomerExtraction(
                name="Acme Global Client",
            ),
            line_items=[
                LineItemExtraction(
                    description="Cloud Processing Service",
                    quantity="2",
                    unit_price="$50.00",
                    total_price="$100.00",
                ),
            ],
            financial_totals=FinancialTotalsExtraction(
                currency="USD",
                subtotal="$100.00",
                tax_amount="$15.00",
                total_amount="$115.00",
            ),
        )

    def test_process_pipeline_upload_flow(self):
        """Test uploading a file and executing entire pipeline via POST /api/documents/process/."""
        from unittest.mock import patch
        from invoices.models import Invoice, InvoiceItem
        from vendors.models import Vendor

        image_bytes = create_test_image_bytes(["INVOICE", "INV-PIPE-777", "Total: $115.00"])
        uploaded_file = SimpleUploadedFile("pipeline_inv.png", image_bytes, content_type="image/png")

        mock_schema = self._get_mock_extraction()

        with patch("documents.services.ai_service.gemini_ai_service.extract_from_ocr_text", return_value=mock_schema):
            url = reverse("document-process-pipeline")
            response = self.client.post(url, {"file": uploaded_file}, format="multipart")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(response.data["success"])
        self.assertEqual(response.data["pipeline_stage"], "COMPLETED")
        self.assertEqual(response.data["invoice"]["invoice_number"], "INV-PIPE-777")
        self.assertEqual(response.data["invoice"]["vendor_name"], "Pipeline Test Vendor Inc")
        self.assertEqual(response.data["invoice"]["items_count"], 1)

        # Verify DB records created
        inv = Invoice.objects.get(invoice_number="INV-PIPE-777")
        self.assertEqual(inv.vendor.name, "Pipeline Test Vendor Inc")
        self.assertEqual(InvoiceItem.objects.filter(invoice=inv).count(), 1)
        self.assertEqual(inv.documents.count(), 1)
        self.assertEqual(inv.documents.first().status, InvoiceDocument.ProcessingStatus.COMPLETED)

    def test_process_pipeline_existing_document(self):
        """Test processing existing document via POST /api/documents/<pk>/process/."""
        from unittest.mock import patch

        image_bytes = create_test_image_bytes(["INVOICE", "INV-PIPE-777", "Total: $115.00"])
        doc = InvoiceDocument.objects.create(
            file=SimpleUploadedFile("existing_doc.png", image_bytes, content_type="image/png"),
            file_name="existing_doc.png",
            file_type="PNG",
            file_size=len(image_bytes),
            status=InvoiceDocument.ProcessingStatus.UPLOADED,
            uploaded_by=self.user,
        )

        mock_schema = self._get_mock_extraction()

        with patch("documents.services.ai_service.gemini_ai_service.extract_from_ocr_text", return_value=mock_schema):
            url = reverse("document-process-document", kwargs={"pk": doc.id})
            response = self.client.post(url, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["success"])
        self.assertEqual(response.data["invoice"]["invoice_number"], "INV-PIPE-777")

    def test_process_pipeline_document_id_in_body(self):
        """Test processing existing document via POST /api/documents/process/ with JSON document_id."""
        from unittest.mock import patch

        image_bytes = create_test_image_bytes(["INVOICE", "INV-PIPE-777", "Total: $115.00"])
        doc = InvoiceDocument.objects.create(
            file=SimpleUploadedFile("existing_doc2.png", image_bytes, content_type="image/png"),
            file_name="existing_doc2.png",
            file_type="PNG",
            file_size=len(image_bytes),
            status=InvoiceDocument.ProcessingStatus.UPLOADED,
            uploaded_by=self.user,
        )

        mock_schema = self._get_mock_extraction()

        with patch("documents.services.ai_service.gemini_ai_service.extract_from_ocr_text", return_value=mock_schema):
            url = reverse("document-process-pipeline")
            response = self.client.post(url, {"document_id": doc.id}, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["success"])
        self.assertEqual(response.data["invoice"]["invoice_number"], "INV-PIPE-777")

    def test_process_pipeline_missing_payload(self):
        """Test POST /api/documents/process/ returns 400 when neither file nor document_id is supplied."""
        url = reverse("document-process-pipeline")
        response = self.client.post(url, {}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)


class InvoiceDocumentAttachmentAPITestCase(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        from companies.models import Company
        from invoices.models import Invoice
        from vendors.models import Vendor

        User = get_user_model()
        self.client = APIClient()
        self.company_a = Company.objects.create(name="Company A")
        self.company_b = Company.objects.create(name="Company B")

        self.user_a = User.objects.create_user(
            username="alice_doc",
            email="alice_doc@companya.com",
            password="password123",
            company=self.company_a,
            role=User.Role.ADMIN,
        )
        self.user_b = User.objects.create_user(
            username="bob_doc",
            email="bob_doc@companyb.com",
            password="password123",
            company=self.company_b,
        )

        self.vendor_a = Vendor.objects.create(name="Vendor A", company=self.company_a)
        self.invoice_a = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor_a,
            invoice_number="INV-A-100",
            invoice_date="2026-10-01",
            total_amount=500.00,
            status="DRAFT",
        )

        self.vendor_b = Vendor.objects.create(name="Vendor B", company=self.company_b)
        self.invoice_b = Invoice.objects.create(
            company=self.company_b,
            vendor=self.vendor_b,
            invoice_number="INV-B-200",
            invoice_date="2026-10-01",
            total_amount=1000.00,
            status="DRAFT",
        )

    def test_list_invoice_documents(self):
        # Create 2 documents for invoice_a
        doc1 = InvoiceDocument.objects.create(
            invoice=self.invoice_a,
            uploaded_by=self.user_a,
            file_name="original.pdf",
            file_type="PDF",
            document_type=InvoiceDocument.DocumentType.ORIGINAL_INVOICE,
        )
        doc2 = InvoiceDocument.objects.create(
            invoice=self.invoice_a,
            uploaded_by=self.user_a,
            file_name="po.pdf",
            file_type="PDF",
            document_type=InvoiceDocument.DocumentType.PURCHASE_ORDER,
        )

        self.client.force_authenticate(user=self.user_a)
        url = reverse("invoice-document-list", kwargs={"invoice_id": self.invoice_a.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data["results"] if "results" in response.data else response.data
        self.assertEqual(len(results), 2)
        doc_types = [d["document_type"] for d in results]
        self.assertIn("ORIGINAL_INVOICE", doc_types)
        self.assertIn("PURCHASE_ORDER", doc_types)
        self.assertIn("download_url", results[0])
        self.assertIn("preview_url", results[0])
        self.assertIn("document_type_display", results[0])
        self.assertIn("status_display", results[0])

    def test_list_invoice_documents_filter_by_type(self):
        InvoiceDocument.objects.create(
            invoice=self.invoice_a,
            uploaded_by=self.user_a,
            file_name="receipt.pdf",
            file_type="PDF",
            document_type=InvoiceDocument.DocumentType.RECEIPT,
        )
        InvoiceDocument.objects.create(
            invoice=self.invoice_a,
            uploaded_by=self.user_a,
            file_name="challan.pdf",
            file_type="PDF",
            document_type=InvoiceDocument.DocumentType.DELIVERY_CHALLAN,
        )
        self.client.force_authenticate(user=self.user_a)
        url = reverse("invoice-document-list", kwargs={"invoice_id": self.invoice_a.id})
        response = self.client.get(f"{url}?document_type=RECEIPT")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data["results"] if "results" in response.data else response.data
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["document_type"], "RECEIPT")

    def test_upload_attachment(self):
        self.client.force_authenticate(user=self.user_a)
        test_file = SimpleUploadedFile("po_attachment.pdf", b"%PDF-1.4 test po content", content_type="application/pdf")
        url = reverse("invoice-attachment-upload", kwargs={"invoice_id": self.invoice_a.id})
        response = self.client.post(
            url,
            {
                "file": test_file,
                "document_type": InvoiceDocument.DocumentType.PURCHASE_ORDER,
                "description": "Approved PO from procurement",
            },
            format="multipart",
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["message"], "Attachment uploaded successfully.")
        doc_data = response.data["document"]
        self.assertEqual(doc_data["invoice"], self.invoice_a.id)
        self.assertEqual(doc_data["document_type"], "PURCHASE_ORDER")
        self.assertEqual(doc_data["description"], "Approved PO from procurement")
        self.assertEqual(doc_data["file_name"], "po_attachment.pdf")
        self.assertEqual(doc_data["file_type"], "PDF")

        # Verify DB
        doc = InvoiceDocument.objects.get(pk=doc_data["id"])
        self.assertEqual(doc.invoice, self.invoice_a)
        self.assertEqual(doc.uploaded_by, self.user_a)

    def test_delete_attachment(self):
        doc = InvoiceDocument.objects.create(
            invoice=self.invoice_a,
            uploaded_by=self.user_a,
            file_name="delete_me.pdf",
            file_type="PDF",
            document_type=InvoiceDocument.DocumentType.OTHER,
        )
        self.client.force_authenticate(user=self.user_a)
        url = reverse("invoice-document-delete", kwargs={"pk": doc.id})
        response = self.client.delete(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(InvoiceDocument.objects.filter(pk=doc.id).exists())

    def test_company_isolation_access_denied(self):
        # User B should NOT be able to list Company A's invoice documents
        self.client.force_authenticate(user=self.user_b)
        url = reverse("invoice-document-list", kwargs={"invoice_id": self.invoice_a.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

        # User B should NOT be able to upload attachment to Company A's invoice
        test_file = SimpleUploadedFile("malicious.pdf", b"test", content_type="application/pdf")
        upload_url = reverse("invoice-attachment-upload", kwargs={"invoice_id": self.invoice_a.id})
        response = self.client.post(upload_url, {"file": test_file}, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

        # User B should NOT be able to delete Company A's document
        doc_a = InvoiceDocument.objects.create(
            invoice=self.invoice_a,
            uploaded_by=self.user_a,
            file_name="secret_a.pdf",
            document_type=InvoiceDocument.DocumentType.ORIGINAL_INVOICE,
        )
        delete_url = reverse("invoice-document-delete", kwargs={"pk": doc_a.id})
        response = self.client.delete(delete_url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertTrue(InvoiceDocument.objects.filter(pk=doc_a.id).exists())

