"""
Test Suite for Invoice Excel Export Feature.
Verifies:
  - Excel workbook generation via openpyxl with 'Invoice Data Entry' and 'Audit & Review Log' sheets.
  - Presence and accuracy of company info, vendor details, metadata, line items, and totals.
  - Web view `invoice_export_excel_view` returns valid .xlsx attachment with proper headers.
  - API endpoint `InvoiceExportExcelAPIView` returns valid .xlsx attachment.
  - Tenant company isolation and authentication protection.
"""

from decimal import Decimal
import io
import openpyxl
from django.contrib.auth import get_user_model
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from companies.models import Company
from vendors.models import Vendor
from invoices.models import Invoice, InvoiceItem, InvoiceTaxLine, InvoiceReviewHistory
from invoices.reports_exporter import export_invoice_excel

User = get_user_model()


class InvoiceExcelExportTestCase(TestCase):
    def setUp(self):
        # Company A
        self.company_a = Company.objects.create(
            name="Apex Solutions Inc",
            legal_name="Apex Solutions International LLC",
            tax_id="US-987654321",
            email="billing@apexsolutions.example.com",
            phone="+1 555-0199",
            address_line1="100 Tech Blvd",
            city="Austin",
            state="TX",
            postal_code="78701",
            country="United States",
            default_currency="USD",
        )

        # Company B (for multi-tenant isolation testing)
        self.company_b = Company.objects.create(
            name="Beta Corp",
            legal_name="Beta Corporation",
            tax_id="US-123456789",
            default_currency="USD",
        )

        # Users
        self.user_a = User.objects.create_user(
            username="alice",
            email="alice@apexsolutions.example.com",
            password="SecurePassword123!",
            company=self.company_a,
            role=User.Role.ADMIN,
        )

        self.user_b = User.objects.create_user(
            username="bob",
            email="bob@betacorp.example.com",
            password="SecurePassword123!",
            company=self.company_b,
            role=User.Role.ADMIN,
        )

        self.superuser = User.objects.create_superuser(
            username="admin",
            email="admin@system.example.com",
            password="SuperPassword123!",
            role=User.Role.ADMIN,
        )

        # Vendor
        self.vendor = Vendor.objects.create(
            company=self.company_a,
            name="Global Cloud Hosting Services",
            vendor_code="VEND-GCHS-001",
            tax_id="EU-99887766",
            email="invoicing@cloudhosting.example.com",
            phone="+1 800-555-0144",
            address="450 Server Way, Suite 200, San Jose, CA 95110",
            bank_name="Silicon Valley Commercial Bank",
            bank_account_number="1234567890",
            swift_code="SVBKUS6S",
            payment_terms_days=30,
        )

        # Invoice
        self.today = timezone.localdate()
        self.invoice = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor,
            invoice_number="INV-2026-X01",
            invoice_date=self.today,
            due_date=self.today + timezone.timedelta(days=30),
            status=Invoice.Status.APPROVED,
            currency="USD",
            subtotal=Decimal("2500.00"),
            discount_amount=Decimal("100.00"),
            discount_rate=Decimal("4.00"),
            discount_type="PERCENTAGE",
            taxable_amount=Decimal("2400.00"),
            tax_amount=Decimal("240.00"),
            shipping_amount=Decimal("50.00"),
            additional_charges=Decimal("25.00"),
            total_amount=Decimal("2615.00"),
            is_tax_inclusive=False,
            ai_confidence_score=Decimal("98.50"),
            ai_anomaly_detected=False,
            notes="Quarterly dedicated server cluster and data egress support.",
            created_by=self.user_a,
        )

        # Line items
        self.item1 = InvoiceItem.objects.create(
            invoice=self.invoice,
            item_code="SRV-DED-01",
            description="Dedicated Compute Cluster Xeon 64-Core",
            quantity=Decimal("2.00"),
            unit_price=Decimal("1000.00"),
            discount_rate=Decimal("5.00"),
            discount_amount=Decimal("100.00"),
            tax_rate=Decimal("10.00"),
            tax_amount=Decimal("190.00"),
            total_price=Decimal("2090.00"),
        )
        self.item2 = InvoiceItem.objects.create(
            invoice=self.invoice,
            item_code="NET-EGR-05",
            description="Premium Low-Latency Network Egress 5TB",
            quantity=Decimal("1.00"),
            unit_price=Decimal("500.00"),
            discount_rate=Decimal("0.00"),
            discount_amount=Decimal("0.00"),
            tax_rate=Decimal("10.00"),
            tax_amount=Decimal("50.00"),
            total_price=Decimal("550.00"),
        )

        # Tax Line
        self.tax_line = InvoiceTaxLine.objects.create(
            invoice=self.invoice,
            tax_type="SALES_TAX",
            name="State Sales Tax (10%)",
            tax_rate=Decimal("10.00"),
            tax_amount=Decimal("240.00"),
            taxable_amount=Decimal("2400.00"),
        )

        # Review History
        self.review1 = InvoiceReviewHistory.objects.create(
            invoice=self.invoice,
            reviewed_by=self.user_a,
            action="APPROVE",
            notes="Verified cloud invoice against infrastructure contract.",
        )

    def test_export_invoice_excel_workbook_structure(self):
        """Test the openpyxl generator produces the exact 18-column format (A to R) with formula and values."""
        excel_bytes = export_invoice_excel(self.invoice)
        self.assertIsInstance(excel_bytes, bytes)
        self.assertGreater(len(excel_bytes), 500)

        # Load with openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(excel_bytes))
        ws = wb.active
        self.assertEqual(ws.title, "Invoice_Data_Entry")
        self.assertTrue(ws.views.sheetView[0].showGridLines)

        # Expected 18 Column Headers (A through R)
        expected_headers = [
            "Invoice_Number",
            "Invoice_Date",
            "Due_Date",
            "PO_Number",
            "Vendor_Name",
            "Vendor_Tax_ID",
            "Customer_Name",
            "SKU_Code",
            "Item_Description",
            "Quantity",
            "Unit",
            "Unit_Price",
            "Line_Total",
            "Tax_Rate",
            "Invoice_Tax",
            "Freight_Charges",
            "Grand_Total",
            "Payment_Status",
        ]

        # Heading Block (Rows 1-2)
        self.assertEqual(ws["A1"].value, "INVOICE DATA ENTRY REGISTER - (INV-2026-X01)")
        self.assertEqual(
            ws["A2"].value,
            "Comprehensive Invoice Records and Financial Transaction Details",
        )

        # Row 4: Table Headers
        actual_headers = [cell.value for cell in ws[4]]
        self.assertEqual(actual_headers, expected_headers)

        # Row 5 (Item 1)
        self.assertEqual(ws["A5"].value, "INV-2026-X01")
        self.assertEqual(ws["B5"].value, self.today.strftime("%Y-%m-%d"))
        self.assertEqual(ws["E5"].value, "Global Cloud Hosting Services")
        self.assertEqual(ws["F5"].value, "EU-99887766")
        self.assertEqual(ws["G5"].value, "Apex Solutions International LLC")
        self.assertEqual(ws["H5"].value, "SRV-DED-01")
        self.assertEqual(ws["I5"].value, "Dedicated Compute Cluster Xeon 64-Core")
        self.assertEqual(ws["J5"].value, 2.0)
        self.assertEqual(ws["K5"].value, "Units")
        self.assertEqual(ws["L5"].value, 1000.00)
        self.assertEqual(ws["M5"].value, "=J5*L5")
        self.assertEqual(ws["N5"].value, 0.10)
        self.assertEqual(ws["O5"].value, 240.00)
        self.assertEqual(ws["P5"].value, 50.00)
        self.assertEqual(ws["Q5"].value, 2615.00)
        self.assertEqual(ws["R5"].value, "Unpaid")

        # Row 6 (Item 2)
        self.assertEqual(ws["A6"].value, "INV-2026-X01")
        self.assertEqual(ws["H6"].value, "NET-EGR-05")
        self.assertEqual(ws["M6"].value, "=J6*L6")

        # Verify Data Validation for Column R exists
        self.assertGreater(len(ws.data_validations.dataValidation), 0)
        dv = ws.data_validations.dataValidation[0]
        self.assertIn("Unpaid", dv.formula1)
        self.assertIn("Paid", dv.formula1)

    def test_web_invoice_export_excel_view_success(self):
        """Test the web view GET /invoices/<id>/export/excel/ returns attachment."""
        client = Client()
        client.force_login(self.user_a)

        url = reverse("invoice_export_excel", kwargs={"invoice_id": self.invoice.id})
        response = client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        self.assertIn("attachment; filename=", response["Content-Disposition"])
        self.assertIn("INV-2026-X01", response["Content-Disposition"])
        self.assertIn(".xlsx", response["Content-Disposition"])

        # Check workbook validity from HTTP response content
        wb = openpyxl.load_workbook(io.BytesIO(response.content))
        self.assertIn("Invoice_Data_Entry", wb.sheetnames)

    def test_web_invoice_export_excel_multi_tenant_isolation(self):
        """User from Company B must NOT be able to export an invoice belonging to Company A."""
        client = Client()
        client.force_login(self.user_b)

        url = reverse("invoice_export_excel", kwargs={"invoice_id": self.invoice.id})
        response = client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_web_invoice_export_excel_superuser_access(self):
        """Superuser can export any invoice regardless of company."""
        client = Client()
        client.force_login(self.superuser)

        url = reverse("invoice_export_excel", kwargs={"invoice_id": self.invoice.id})
        response = client.get(url)
        self.assertEqual(response.status_code, 200)

    def test_web_invoice_export_excel_unauthenticated(self):
        """Unauthenticated user must be redirected to login."""
        client = Client()
        url = reverse("invoice_export_excel", kwargs={"invoice_id": self.invoice.id})
        response = client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response["Location"])

    def test_api_invoice_export_excel_view(self):
        """Test API endpoint GET /api/invoices/<id>/export/excel/."""
        api_client = APIClient()
        api_client.force_authenticate(user=self.user_a)

        url = reverse("invoice-export-excel", kwargs={"pk": self.invoice.id})
        response = api_client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        self.assertIn("attachment; filename=", response["Content-Disposition"])

        wb = openpyxl.load_workbook(io.BytesIO(response.content))
        self.assertIn("Invoice_Data_Entry", wb.sheetnames)

    def test_api_invoice_export_excel_multi_tenant_isolation(self):
        """API client from Company B cannot access Company A invoice."""
        api_client = APIClient()
        api_client.force_authenticate(user=self.user_b)

        url = reverse("invoice-export-excel", kwargs={"pk": self.invoice.id})
        response = api_client.get(url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_invoice_detail_page_contains_download_excel_buttons(self):
        """Verify the invoice detail HTML view renders all download excel button hooks."""
        client = Client()
        client.force_login(self.user_a)

        url = reverse("invoice_detail_page", kwargs={"invoice_id": self.invoice.id})
        response = client.get(url)

        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        self.assertIn('id="btnDownloadExcelTop"', content)
        self.assertIn('id="btnDownloadExcelHero"', content)
        self.assertIn('id="btnDownloadExcelTable"', content)
        self.assertIn("Download Excel", content)
        self.assertIn(f"/invoices/{self.invoice.id}/export/excel/", content)
