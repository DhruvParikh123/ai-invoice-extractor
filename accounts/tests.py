from django.test import TestCase, Client
from django.urls import reverse
from django.core.files.uploadedfile import SimpleUploadedFile
from django.contrib.auth import get_user_model
from companies.models import Company
from invoices.models import Invoice
from documents.models import InvoiceDocument
from vendors.models import Vendor

User = get_user_model()


class DashboardDocumentsTestCase(TestCase):
    def setUp(self):
        self.client = Client()
        self.company = Company.objects.create(name="Acme Corp")
        self.user = User.objects.create_user(
            username="testuser",
            email="testuser@acme.com",
            password="password123",
            company=self.company,
        )
        self.vendor = Vendor.objects.create(name="Vendor One", company=self.company)
        self.invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-2026-999",
            invoice_date="2026-10-01",
            total_amount=1500.00,
            status="DRAFT",
            created_by=self.user,
        )
        self.document = InvoiceDocument.objects.create(
            invoice=self.invoice,
            uploaded_by=self.user,
            file=SimpleUploadedFile("receipt_test.pdf", b"%PDF-1.4 test receipt", content_type="application/pdf"),
            file_name="receipt_test.pdf",
            file_type="PDF",
            document_type=InvoiceDocument.DocumentType.RECEIPT,
            description="Office supplies receipt",
        )

    def test_dashboard_requires_login(self):
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 302)

    def test_dashboard_overview_renders(self):
        self.client.login(username="testuser", password="password123")
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "AI Invoice")
        self.assertContains(response, "Overview")
        self.assertContains(response, "Documents")
        self.assertContains(response, "INV-2026-999")

    def test_dashboard_documents_tab_renders(self):
        self.client.login(username="testuser", password="password123")
        response = self.client.get(reverse("dashboard") + "?tab=documents")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "receipt_test.pdf")
        self.assertContains(response, "Receipt")
        self.assertContains(response, "Office supplies receipt")
        self.assertContains(response, "INV-2026-999")
        self.assertContains(response, "Download")
        self.assertContains(response, "Delete")
        self.assertContains(response, "View")

    def test_dashboard_with_document_having_no_file(self):
        InvoiceDocument.objects.create(
            invoice=self.invoice,
            uploaded_by=self.user,
            file_name="nofile.pdf",
            file_type="PDF",
            document_type=InvoiceDocument.DocumentType.OTHER,
        )
        self.client.login(username="testuser", password="password123")
        response = self.client.get(reverse("dashboard") + "?tab=documents")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "nofile.pdf")
        self.assertContains(response, "No file")

    def test_document_upload_page_get(self):
        self.client.login(username="testuser", password="password123")
        response = self.client.get(reverse("document_upload_page"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Upload Document & Attachments")
        self.assertContains(response, "Document Classification")
        self.assertContains(response, "Attach to Invoice")
        self.assertContains(response, "INV-2026-999")

    def test_document_upload_page_post_success(self):
        self.client.login(username="testuser", password="password123")
        test_file = SimpleUploadedFile("po_upload_test.pdf", b"%PDF-1.4 test po content", content_type="application/pdf")
        response = self.client.post(reverse("document_upload_page"), {
            "file": test_file,
            "document_type": InvoiceDocument.DocumentType.PURCHASE_ORDER,
            "invoice_id": str(self.invoice.id),
            "description": "Signed purchase order",
        })
        self.assertRedirects(response, "/documents/")
        
        # Verify in DB
        doc = InvoiceDocument.objects.filter(file_name="po_upload_test.pdf").first()
        self.assertIsNotNone(doc)
        self.assertEqual(doc.document_type, InvoiceDocument.DocumentType.PURCHASE_ORDER)
        self.assertEqual(doc.invoice, self.invoice)
        self.assertEqual(doc.description, "Signed purchase order")
        self.assertEqual(doc.uploaded_by, self.user)

    def test_document_upload_page_post_no_file(self):
        self.client.login(username="testuser", password="password123")
        response = self.client.post(reverse("document_upload_page"), {
            "document_type": InvoiceDocument.DocumentType.OTHER,
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Please select a file to upload.")


class DashboardInvoicesTestCase(TestCase):
    def setUp(self):
        self.client = Client()
        self.company_a = Company.objects.create(name="Company A")
        self.company_b = Company.objects.create(name="Company B")

        self.user_a = User.objects.create_user(
            username="user_a",
            email="user_a@companya.com",
            password="password123",
            company=self.company_a,
        )
        self.user_b = User.objects.create_user(
            username="user_b",
            email="user_b@companyb.com",
            password="password123",
            company=self.company_b,
        )

        self.vendor_a = Vendor.objects.create(name="Vendor A", company=self.company_a)
        self.vendor_b = Vendor.objects.create(name="Vendor B", company=self.company_b)

        self.inv_a1 = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor_a,
            invoice_number="INV-A-001",
            invoice_date="2026-09-15",
            total_amount=500.00,
            status=Invoice.Status.DRAFT,
            ai_confidence_score=94.50,
            ai_anomaly_detected=False,
            notes="Standard stationery supplies",
            created_by=self.user_a,
        )
        self.inv_a2 = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor_a,
            invoice_number="INV-A-002",
            invoice_date="2026-10-01",
            total_amount=12000.00,
            status=Invoice.Status.PENDING_APPROVAL,
            ai_confidence_score=72.00,
            ai_anomaly_detected=True,
            notes="High amount machinery purchase",
            created_by=self.user_a,
        )
        self.inv_b1 = Invoice.objects.create(
            company=self.company_b,
            vendor=self.vendor_b,
            invoice_number="INV-B-999",
            invoice_date="2026-10-01",
            total_amount=888.00,
            status=Invoice.Status.PENDING_APPROVAL,
            created_by=self.user_b,
        )

    def test_dashboard_invoices_tab_renders(self):
        self.client.login(username="user_a", password="password123")
        response = self.client.get(reverse("dashboard") + "?tab=invoices")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Invoices")
        self.assertContains(response, "INV-A-001")
        self.assertContains(response, "INV-A-002")
        self.assertContains(response, "AI Anomalies Only")
        self.assertContains(response, "Vendor A")

    def test_dashboard_invoices_tab_company_isolation(self):
        self.client.login(username="user_a", password="password123")
        response = self.client.get(reverse("dashboard") + "?tab=invoices")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "INV-A-001")
        self.assertNotContains(response, "INV-B-999")
        self.assertNotContains(response, "Vendor B")

    def test_dashboard_invoices_filter_by_status(self):
        self.client.login(username="user_a", password="password123")
        response = self.client.get(reverse("dashboard") + "?tab=invoices&status=PENDING_APPROVAL")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "INV-A-002")
        self.assertNotContains(response, "INV-A-001")

    def test_dashboard_invoices_filter_by_search(self):
        self.client.login(username="user_a", password="password123")
        response = self.client.get(reverse("dashboard") + "?tab=invoices&search=machinery")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "INV-A-002")
        self.assertNotContains(response, "INV-A-001")

    def test_dashboard_invoices_filter_by_anomaly(self):
        self.client.login(username="user_a", password="password123")
        response = self.client.get(reverse("dashboard") + "?tab=invoices&anomaly=true")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "INV-A-002")
        self.assertNotContains(response, "INV-A-001")

    def test_dashboard_invoices_filter_by_amount_range(self):
        self.client.login(username="user_a", password="password123")
        response = self.client.get(reverse("dashboard") + "?tab=invoices&min_amount=1000")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "INV-A-002")
        self.assertNotContains(response, "INV-A-001")

    def test_dashboard_invoices_view_button_links_to_invoice_details(self):
        self.client.login(username="user_a", password="password123")
        response = self.client.get(reverse("dashboard") + "?tab=invoices")
        self.assertEqual(response.status_code, 200)
        # Verify [View] button links directly to /invoices/{invoice_id}
        self.assertContains(response, f'href="/invoices/{self.inv_a1.id}"')
        self.assertContains(response, f'href="/invoices/{self.inv_a2.id}"')
        self.assertContains(response, "View")

    def test_invoice_detail_page_get(self):
        self.client.login(username="user_a", password="password123")
        response = self.client.get(f"/invoices/{self.inv_a1.id}")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "INV-A-001")
        self.assertContains(response, "Vendor A")
        self.assertContains(response, "Company A")
        self.assertContains(response, "Back to Invoices")

    def test_invoice_detail_page_requires_login(self):
        response = self.client.get(f"/invoices/{self.inv_a1.id}")
        self.assertEqual(response.status_code, 302)

    def test_invoice_detail_page_company_isolation(self):
        # User A cannot view Company B's invoice
        self.client.login(username="user_a", password="password123")
        response = self.client.get(f"/invoices/{self.inv_b1.id}")
        self.assertEqual(response.status_code, 404)

    def test_standalone_invoices_page_renders(self):
        self.client.login(username="user_a", password="password123")
        response = self.client.get(reverse("invoices_page"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Invoices")
        self.assertContains(response, "INV-A-001")
        self.assertContains(response, "Vendor A")

    def test_standalone_documents_page_renders(self):
        self.client.login(username="user_a", password="password123")
        response = self.client.get(reverse("documents_page"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Documents")

    def test_standalone_analytics_page_renders(self):
        self.client.login(username="user_a", password="password123")
        response = self.client.get(reverse("analytics_page"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Analytics")

    def test_standalone_reports_page_renders(self):
        self.client.login(username="user_a", password="password123")
        response = self.client.get(reverse("reports_page"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Reports & Export")

    def test_standalone_settings_page_renders(self):
        self.client.login(username="user_a", password="password123")
        response = self.client.get(reverse("settings_page"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Settings")



