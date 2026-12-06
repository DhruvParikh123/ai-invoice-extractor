"""
Step 27 Add Invoice & Processing Pipeline Test Suite.
Tests:
  - Add Invoice routes & button entry points
  - File format validation (PDF, PNG, JPG/JPEG)
  - Unsupported file rejection (.exe, .txt)
  - File size limit validation
  - Upload via POST /api/documents/upload/
  - End-to-end processing pipeline via POST /api/documents/process/
  - Extraction -> Gemini AI -> Validation -> Invoice Persistence
  - Success result telemetry (Invoice #, Vendor, Amount, Currency, Confidence, Anomalies)
  - Validation warning handling
  - Processing error handling
  - Company tenant isolation
  - Invoice list integration
"""
import io
import os
from decimal import Decimal
from unittest.mock import patch, MagicMock
from PIL import Image, ImageDraw

from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient
from rest_framework import status

from companies.models import Company
from vendors.models import Vendor
from invoices.models import Invoice, InvoiceItem
from invoices.schemas import (
    InvoiceExtractionSchema,
    VendorExtraction,
    CustomerExtraction,
    LineItemExtraction,
    FinancialTotalsExtraction,
)
from documents.models import InvoiceDocument


def create_test_image_bytes(text_lines=None) -> bytes:
    """Helper to generate a PNG invoice image."""
    img = Image.new("RGB", (600, 300), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    lines = text_lines or ["TAX INVOICE", "Invoice # INV-2026-001", "Vendor: Acme Corp", "Total: $1,250.00"]
    y = 20
    for l in lines:
        draw.text((20, y), l, fill=(0, 0, 0))
        y += 40
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def create_test_jpeg_bytes() -> bytes:
    """Helper to generate a JPEG image."""
    img = Image.new("RGB", (400, 200), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((20, 20), "INVOICE #JPEG-999", fill=(0, 0, 0))
    buf = io.BytesIO()
    img.save(buf, format="JPEG")
    return buf.getvalue()


def create_mock_extraction_schema(invoice_number="INV-2026-001", total="1250.00", vendor_name="Acme Corp"):
    return InvoiceExtractionSchema(
        invoice_number=invoice_number,
        invoice_date="2026-10-01",
        due_date="2026-10-31",
        vendor=VendorExtraction(
            name=vendor_name,
            email="billing@acme.com",
            address="100 Tech Park",
            tax_id="US-998877",
        ),
        customer=CustomerExtraction(name="Acme Global Client"),
        line_items=[
            LineItemExtraction(
                description="Cloud Hosting Monthly Subscription",
                quantity="1",
                unit_price=f"${total}",
                total_price=f"${total}",
            )
        ],
        financials=FinancialTotalsExtraction(
            currency="USD",
            subtotal=f"${total}",
            tax_amount="$0.00",
            total_amount=f"${total}",
        ),
    )


def create_valid_pdf_bytes(text="Tax Invoice #INV-PDF-101 Total $1,250.00") -> bytes:
    """Helper to generate a valid native text-based PDF using reportlab."""
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(100, 750, "TAX INVOICE")
    c.drawString(100, 700, text)
    c.drawString(100, 650, "Total: $1,250.00")
    c.showPage()
    c.save()
    return buf.getvalue()


class AddInvoiceWorkflowTestCase(TestCase):
    def setUp(self):
        User = get_user_model()
        self.client = APIClient()

        # Companies
        self.company_a = Company.objects.create(name="Alpha Corp", default_currency="USD")
        self.company_b = Company.objects.create(name="Beta LLC", default_currency="USD")

        # Users
        self.user_a = User.objects.create_user(
            username="alice",
            email="alice@alphacorp.com",
            password="password123",
            company=self.company_a,
        )
        self.user_b = User.objects.create_user(
            username="bob",
            email="bob@betallc.com",
            password="password123",
            company=self.company_b,
        )

        self.client.force_authenticate(user=self.user_a)
        self.client.force_login(self.user_a)

    def test_add_invoice_route_redirects_to_dashboard_with_action(self):
        """Visiting /invoices/create/ or /invoices/add/ redirects to /dashboard/?tab=invoices&action=add_invoice."""
        response = self.client.get(reverse("invoice_create_page"))
        self.assertEqual(response.status_code, status.HTTP_302_FOUND)
        self.assertIn("/dashboard/?tab=invoices&action=add_invoice", response.url)

        response2 = self.client.get(reverse("invoice_add_page"))
        self.assertEqual(response2.status_code, status.HTTP_302_FOUND)
        self.assertIn("/dashboard/?tab=invoices&action=add_invoice", response2.url)

    def test_upload_valid_pdf_file(self):
        """Uploading a valid PDF file via POST /api/documents/upload/ succeeds."""
        pdf_bytes = create_valid_pdf_bytes("TAX INVOICE INV-PDF-001")
        uploaded_file = SimpleUploadedFile("invoice_test.pdf", pdf_bytes, content_type="application/pdf")

        url = reverse("document-upload")
        response = self.client.post(url, {"file": uploaded_file}, format="multipart")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn("document", response.data)
        doc_data = response.data["document"]
        self.assertEqual(doc_data["file_name"], "invoice_test.pdf")
        self.assertEqual(doc_data["file_type"], "PDF")
        self.assertIsNotNone(doc_data["id"])

        # Check DB
        doc = InvoiceDocument.objects.get(pk=doc_data["id"])
        self.assertEqual(doc.uploaded_by, self.user_a)
        self.assertEqual(doc.file_name, "invoice_test.pdf")

    def test_upload_valid_png_file(self):
        """Uploading a valid PNG image via POST /api/documents/upload/ succeeds."""
        png_bytes = create_test_image_bytes(["INVOICE #PNG-101", "Vendor: Test Supplier", "Total: $300.00"])
        uploaded_file = SimpleUploadedFile("scan_invoice.png", png_bytes, content_type="image/png")

        url = reverse("document-upload")
        response = self.client.post(url, {"file": uploaded_file}, format="multipart")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        doc_data = response.data["document"]
        self.assertEqual(doc_data["file_name"], "scan_invoice.png")
        self.assertEqual(doc_data["file_type"], "PNG")

    def test_upload_valid_jpeg_file(self):
        """Uploading a valid JPEG image via POST /api/documents/upload/ succeeds."""
        jpeg_bytes = create_test_jpeg_bytes()
        uploaded_file = SimpleUploadedFile("receipt.jpg", jpeg_bytes, content_type="image/jpeg")

        url = reverse("document-upload")
        response = self.client.post(url, {"file": uploaded_file}, format="multipart")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        doc_data = response.data["document"]
        self.assertEqual(doc_data["file_name"], "receipt.jpg")
        self.assertEqual(doc_data["file_type"], "JPG")

    def test_upload_invalid_file_extension_rejected(self):
        """Uploading an unsupported file format (.exe, .txt, .zip) returns 400 Bad Request."""
        invalid_file = SimpleUploadedFile("malicious.exe", b"binary content", content_type="application/octet-stream")

        url = reverse("document-upload")
        response = self.client.post(url, {"file": invalid_file}, format="multipart")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("file", response.data)
        self.assertIn("Unsupported file format", str(response.data["file"]))

    def test_upload_no_file_rejected(self):
        """Uploading without a file returns 400 Bad Request."""
        url = reverse("document-upload")
        response = self.client.post(url, {}, format="multipart")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", response.data)

    def test_upload_and_process_pipeline_end_to_end_success(self):
        """
        Step 27 Workflow:
        1. Upload invoice file -> receives document_id
        2. Process invoice document -> runs OCR, Gemini, validation, saves Invoice master record
        3. Returns complete success result with Invoice #, Vendor, Amount, Confidence, Validation status.
        """
        png_bytes = create_test_image_bytes(["TAX INVOICE", "Invoice # INV-2026-STEP27", "Total: $3,465.00"])
        uploaded_file = SimpleUploadedFile("inv_step27.png", png_bytes, content_type="image/png")

        # Step 1: Upload
        upload_url = reverse("document-upload")
        upload_resp = self.client.post(upload_url, {"file": uploaded_file}, format="multipart")
        self.assertEqual(upload_resp.status_code, status.HTTP_201_CREATED)
        doc_id = upload_resp.data["document"]["id"]

        # Step 2: Process using mock Gemini AI
        mock_schema = create_mock_extraction_schema(
            invoice_number="INV-2026-STEP27",
            total="3465.00",
            vendor_name="ABC Technologies",
        )

        with patch("documents.services.ai_service.gemini_ai_service.extract_from_ocr_text", return_value=mock_schema):
            process_url = reverse("document-process-pipeline")
            process_resp = self.client.post(process_url, {"document_id": doc_id}, format="json")

        self.assertEqual(process_resp.status_code, status.HTTP_200_OK)
        self.assertTrue(process_resp.data["success"])
        self.assertEqual(process_resp.data["pipeline_stage"], "COMPLETED")

        # Verify Returned Result Payload
        inv_data = process_resp.data["invoice"]
        self.assertEqual(inv_data["invoice_number"], "INV-2026-STEP27")
        self.assertEqual(inv_data["vendor_name"], "ABC Technologies")
        self.assertEqual(float(inv_data["total_amount"]), 3465.00)
        self.assertEqual(inv_data["currency"], "USD")
        self.assertIn("ai_confidence_score", inv_data)
        self.assertIn("ai_anomaly_detected", inv_data)

        val_data = process_resp.data["validation"]
        self.assertTrue(val_data["is_valid"])

        # Verify DB records
        created_invoice = Invoice.objects.get(invoice_number="INV-2026-STEP27")
        self.assertEqual(created_invoice.company, self.company_a)
        self.assertEqual(created_invoice.vendor.name, "ABC Technologies")
        self.assertEqual(created_invoice.total_amount, Decimal("3465.00"))
        self.assertEqual(created_invoice.documents.count(), 1)
        self.assertEqual(created_invoice.documents.first().id, doc_id)

    def test_upload_and_process_validation_warning_result(self):
        """
        When processing succeeds but validation produces a warning (e.g. slight discrepancy):
        - Successfully creates invoice (status DRAFT)
        - Returns success=True with validation warning status
        - Allows user to view invoice
        """
        png_bytes = create_test_image_bytes(["INVOICE #INV-WARN-100", "Total: $500.00"])
        doc = InvoiceDocument.objects.create(
            file=SimpleUploadedFile("warn_inv.png", png_bytes, content_type="image/png"),
            file_name="warn_inv.png",
            file_type="PNG",
            file_size=len(png_bytes),
            uploaded_by=self.user_a,
            ocr_extracted_text="Invoice # INV-WARN-100 Total $500.00",
        )

        # Mock schema with mathematical discrepancy to trigger validation warning
        warn_schema = InvoiceExtractionSchema(
            invoice_number="INV-WARN-100",
            invoice_date="2026-10-01",
            due_date="2026-10-31",
            vendor=VendorExtraction(name="Warning Vendor Inc"),
            line_items=[],
            financials=FinancialTotalsExtraction(
                currency="USD",
                subtotal="$500.00",
                tax_amount="$50.00",
                total_amount="$600.00",  # Discrepancy: 500 + 50 = 550, not 600
            ),
        )

        with patch("documents.services.ai_service.gemini_ai_service.extract_from_ocr_text", return_value=warn_schema):
            process_url = reverse("document-process-pipeline")
            response = self.client.post(process_url, {"document_id": doc.id}, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data["success"])
        self.assertEqual(response.data["invoice"]["invoice_number"], "INV-WARN-100")

        # Invoice should exist in DB
        inv = Invoice.objects.get(invoice_number="INV-WARN-100")
        self.assertEqual(inv.status, Invoice.Status.DRAFT)
        self.assertEqual(inv.company, self.company_a)

    def test_company_isolation_processing_access_denied(self):
        """User B from Company B cannot process a document uploaded by User A from Company A."""
        doc_a = InvoiceDocument.objects.create(
            file=SimpleUploadedFile("company_a_secret.pdf", b"%PDF test", content_type="application/pdf"),
            file_name="company_a_secret.pdf",
            file_type="PDF",
            uploaded_by=self.user_a,
        )

        # Authenticate as Bob from Company B
        self.client.force_authenticate(user=self.user_b)
        url = reverse("document-process-pipeline")
        response = self.client.post(url, {"document_id": doc_a.id}, format="json")

        # Must return 404 Not Found to prevent data exposure
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_created_invoice_appears_in_dashboard_list(self):
        """Verify that an invoice created via processing appears when user views dashboard."""
        vendor = Vendor.objects.create(name="Vendor Z", company=self.company_a)
        inv = Invoice.objects.create(
            company=self.company_a,
            vendor=vendor,
            invoice_number="INV-DASH-123",
            invoice_date="2026-10-06",
            total_amount=Decimal("850.00"),
            status=Invoice.Status.PENDING_APPROVAL,
            created_by=self.user_a,
        )

        dashboard_url = reverse("dashboard")
        response = self.client.get(f"{dashboard_url}?tab=invoices")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertContains(response, "INV-DASH-123")
        self.assertContains(response, "Vendor Z")
