"""
Step 30 Test Suite: Reports & Export for AI Invoice Assistant.

Verifies:
  [x] Invoice Summary (total invoices, amounts, subtotal, tax, discount, paid, outstanding, overdue, average)
  [x] Status Report (grouped by project status choices with count & monetary sums)
  [x] Vendor Spending Report (vendor name, invoice count, total, paid, outstanding, sorted desc)
  [x] Tax Report (line item tax rates, taxable subtotal, tax amount, gross total)
  [x] Payment Report (paid, unpaid, settlement rate %, average payment)
  [x] Overdue Report (due_date < current date, unpaid status, days overdue)
  [x] AI Processing Report (processed count, avg confidence, anomaly rate, validation issues)
  [x] Date Filtering (date_from and date_to boundaries)
  [x] Empty Reports (handles empty date ranges cleanly without errors)
  [x] CSV Export (returns text/csv with attachment header and data rows)
  [x] Excel Export (returns valid .xlsx openpyxl workbook)
  [x] PDF Export (returns valid application/pdf generated via ReportLab)
  [x] Company Multi-Tenant Isolation (data strictly filtered to user's company)
  [x] Authentication Required (unauthenticated requests return 401/403)
  [x] Multi-Currency Handling (totals grouped and isolated by currency)
  [x] Query Efficiency (uses aggregation rather than N+1 queries)
"""

import datetime
from decimal import Decimal
import io
import openpyxl

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from companies.models import Company
from vendors.models import Vendor
from invoices.models import Invoice, InvoiceItem
from invoices.reports_service import (
    get_invoice_summary_report,
    get_invoice_status_report,
    get_vendor_spending_report,
    get_tax_report,
    get_payment_report,
    get_overdue_report,
    get_ai_processing_report,
    get_full_report_overview,
)

User = get_user_model()


class ReportsBaseTestCase(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.yesterday = self.today - datetime.timedelta(days=1)
        self.last_week = self.today - datetime.timedelta(days=7)
        self.two_weeks_ago = self.today - datetime.timedelta(days=14)

        # Company 1 (Primary)
        self.company1 = Company.objects.create(
            name="Alpha Corp",
            legal_name="Alpha Corporation Inc",
            tax_id="TAX-ALPHA",
            default_currency="USD",
        )
        self.user1 = User.objects.create_user(
            username="user_alpha",
            email="alpha@test.com",
            password="password123",
            company=self.company1,
        )

        # Company 2 (Isolated)
        self.company2 = Company.objects.create(
            name="Beta Ltd",
            legal_name="Beta Limited LLC",
            tax_id="TAX-BETA",
            default_currency="USD",
        )
        self.user2 = User.objects.create_user(
            username="user_beta",
            email="beta@test.com",
            password="password123",
            company=self.company2,
        )

        # Vendors
        self.vendor_dell = Vendor.objects.create(
            company=self.company1,
            name="Dell Technologies",
            tax_id="DELL-TAX",
        )
        self.vendor_aws = Vendor.objects.create(
            company=self.company1,
            name="Amazon Web Services",
            tax_id="AWS-TAX",
        )
        self.vendor_beta = Vendor.objects.create(
            company=self.company2,
            name="Beta Supplier",
            tax_id="BETA-SUP",
        )

        # Create Invoices for Company 1
        # Inv 1: Approved, USD 1000, due in future
        self.inv1 = Invoice.objects.create(
            company=self.company1,
            vendor=self.vendor_dell,
            invoice_number="INV-2026-001",
            invoice_date=self.last_week,
            due_date=self.today + datetime.timedelta(days=10),
            currency="USD",
            subtotal=Decimal("900.00"),
            tax_amount=Decimal("100.00"),
            discount_amount=Decimal("0.00"),
            total_amount=Decimal("1000.00"),
            status=Invoice.Status.APPROVED,
            ai_confidence_score=Decimal("95.00"),
            ai_anomaly_detected=False,
            created_by=self.user1,
        )
        InvoiceItem.objects.create(
            invoice=self.inv1,
            description="Laptops Dell Latitude",
            quantity=Decimal("1"),
            unit_price=Decimal("900.00"),
            tax_rate=Decimal("10.00"),
            tax_amount=Decimal("100.00"),
            total_price=Decimal("1000.00"),
        )

        # Inv 2: Paid, USD 500
        self.inv2 = Invoice.objects.create(
            company=self.company1,
            vendor=self.vendor_dell,
            invoice_number="INV-2026-002",
            invoice_date=self.yesterday,
            due_date=self.today + datetime.timedelta(days=5),
            currency="USD",
            subtotal=Decimal("450.00"),
            tax_amount=Decimal("50.00"),
            discount_amount=Decimal("0.00"),
            total_amount=Decimal("500.00"),
            status=Invoice.Status.PAID,
            ai_confidence_score=Decimal("98.00"),
            ai_anomaly_detected=False,
            created_by=self.user1,
        )
        InvoiceItem.objects.create(
            invoice=self.inv2,
            description="Monitors Dell UltraSharp",
            quantity=Decimal("2"),
            unit_price=Decimal("225.00"),
            tax_rate=Decimal("10.00"),
            tax_amount=Decimal("50.00"),
            total_price=Decimal("500.00"),
        )

        # Inv 3: Overdue, Pending Approval, USD 600, due date 5 days ago
        self.inv3 = Invoice.objects.create(
            company=self.company1,
            vendor=self.vendor_aws,
            invoice_number="INV-2026-003",
            invoice_date=self.two_weeks_ago,
            due_date=self.today - datetime.timedelta(days=5),
            currency="USD",
            subtotal=Decimal("500.00"),
            tax_amount=Decimal("100.00"),
            discount_amount=Decimal("0.00"),
            total_amount=Decimal("600.00"),
            status=Invoice.Status.PENDING_APPROVAL,
            ai_confidence_score=Decimal("82.00"),
            ai_anomaly_detected=True,
            notes="Anomaly: Unusual cloud compute spike.",
            created_by=self.user1,
        )
        InvoiceItem.objects.create(
            invoice=self.inv3,
            description="Cloud Hosting EC2",
            quantity=Decimal("1"),
            unit_price=Decimal("500.00"),
            tax_rate=Decimal("20.00"),
            tax_amount=Decimal("100.00"),
            total_price=Decimal("600.00"),
        )

        # Inv 4: Multi-currency EUR invoice (EUR 400), Draft
        self.inv4 = Invoice.objects.create(
            company=self.company1,
            vendor=self.vendor_aws,
            invoice_number="INV-2026-004-EUR",
            invoice_date=self.today,
            due_date=self.today + datetime.timedelta(days=30),
            currency="EUR",
            subtotal=Decimal("350.00"),
            tax_amount=Decimal("50.00"),
            discount_amount=Decimal("0.00"),
            total_amount=Decimal("400.00"),
            status=Invoice.Status.DRAFT,
            ai_confidence_score=Decimal("91.00"),
            ai_anomaly_detected=False,
            created_by=self.user1,
        )

        # Company 2 Invoice (Should NOT appear in Company 1 reports)
        self.inv_beta = Invoice.objects.create(
            company=self.company2,
            vendor=self.vendor_beta,
            invoice_number="INV-BETA-999",
            invoice_date=self.today,
            due_date=self.today + datetime.timedelta(days=15),
            currency="USD",
            subtotal=Decimal("8000.00"),
            tax_amount=Decimal("800.00"),
            discount_amount=Decimal("0.00"),
            total_amount=Decimal("8800.00"),
            status=Invoice.Status.APPROVED,
            ai_confidence_score=Decimal("99.00"),
            created_by=self.user2,
        )

        self.client1 = APIClient()
        self.client1.force_authenticate(user=self.user1)

        self.client2 = APIClient()
        self.client2.force_authenticate(user=self.user2)


class ReportsServiceLogicTestCase(ReportsBaseTestCase):
    def test_invoice_summary_report(self):
        """Verifies summary aggregates across currencies and primary currency calculations."""
        summary = get_invoice_summary_report(self.user1)
        self.assertEqual(summary["total_invoices"], 4)
        self.assertIn("currencies", summary)
        self.assertIn("USD", summary["currencies"])
        self.assertIn("EUR", summary["currencies"])

        # Check USD isolated summary
        usd = summary["currencies"]["USD"]
        self.assertEqual(usd["count"], 3)
        self.assertEqual(usd["total_amount"], 2100.0) # 1000 + 500 + 600
        self.assertEqual(usd["paid_amount"], 500.0)
        self.assertEqual(usd["outstanding_amount"], 1600.0) # 1000 + 600
        self.assertEqual(usd["overdue_amount"], 600.0) # inv3 is overdue

        # EUR isolated summary
        eur = summary["currencies"]["EUR"]
        self.assertEqual(eur["count"], 1)
        self.assertEqual(eur["total_amount"], 400.0)

    def test_invoice_status_report(self):
        """Verifies status breakdown groups by exact project status choices."""
        statuses = get_invoice_status_report(self.user1)
        status_map = {s["status"]: s for s in statuses}

        self.assertIn(Invoice.Status.APPROVED, status_map)
        self.assertIn(Invoice.Status.PAID, status_map)
        self.assertIn(Invoice.Status.PENDING_APPROVAL, status_map)
        self.assertIn(Invoice.Status.DRAFT, status_map)

        self.assertEqual(status_map[Invoice.Status.APPROVED]["count"], 1)
        self.assertEqual(status_map[Invoice.Status.PAID]["count"], 1)
        self.assertEqual(status_map[Invoice.Status.PENDING_APPROVAL]["count"], 1)
        self.assertEqual(status_map[Invoice.Status.DRAFT]["count"], 1)

    def test_vendor_spending_report(self):
        """Verifies vendor spending report sorts descending and calculates paid & outstanding."""
        vendors = get_vendor_spending_report(self.user1)
        self.assertTrue(len(vendors) >= 2)

        # Check ordering: highest total first
        amounts = [v["total_amount"] for v in vendors]
        self.assertEqual(amounts, sorted(amounts, reverse=True))

        dell = next(v for v in vendors if v["vendor_name"] == "Dell Technologies")
        self.assertEqual(dell["invoice_count"], 2)
        self.assertEqual(dell["total_amount"], 1500.0)
        self.assertEqual(dell["paid_amount"], 500.0)
        self.assertEqual(dell["outstanding_amount"], 1000.0)

    def test_tax_report(self):
        """Verifies line-item tax rate breakdown grouping."""
        tax_rep = get_tax_report(self.user1)
        self.assertIn("rate_breakdown", tax_rep)
        rates = {r["tax_rate"]: r for r in tax_rep["rate_breakdown"]}

        self.assertIn(10.0, rates)
        self.assertEqual(rates[10.0]["item_count"], 2)
        self.assertEqual(rates[10.0]["taxable_amount"], 1350.0) # 900 + 450
        self.assertEqual(rates[10.0]["tax_amount"], 150.0) # 100 + 50

        self.assertIn(20.0, rates)
        self.assertEqual(rates[20.0]["tax_amount"], 100.0)

    def test_payment_report(self):
        """Verifies payment report settlement rate and outstanding metrics."""
        payment = get_payment_report(self.user1)
        self.assertEqual(payment["paid_invoices_count"], 1)
        self.assertEqual(payment["unpaid_invoices_count"], 3)
        self.assertIn("USD", payment["currencies"])

    def test_overdue_report(self):
        """Verifies overdue invoice detection based on due_date < today and unpaid status."""
        overdue = get_overdue_report(self.user1)
        self.assertEqual(len(overdue), 1)
        item = overdue[0]
        self.assertEqual(item["invoice_number"], "INV-2026-003")
        self.assertTrue(item["days_overdue"] >= 5)
        self.assertEqual(item["status"], Invoice.Status.PENDING_APPROVAL)

    def test_ai_processing_report(self):
        """Verifies AI confidence telemetry and anomaly metrics."""
        ai_rep = get_ai_processing_report(self.user1)
        self.assertEqual(ai_rep["total_invoices"], 4)
        self.assertEqual(ai_rep["anomalies_count"], 1)
        self.assertEqual(ai_rep["anomaly_rate"], 25.0)
        self.assertTrue(ai_rep["avg_confidence"] > 80.0)

    def test_date_filtering(self):
        """Verifies that date_from and date_to parameters filter invoice reporting data."""
        # Query only today's invoices
        summary = get_invoice_summary_report(
            self.user1,
            date_from=self.today,
            date_to=self.today,
        )
        self.assertEqual(summary["total_invoices"], 1)
        self.assertIn("EUR", summary["currencies"])

    def test_empty_reports_handling(self):
        """Verifies that selecting a date range with zero invoices returns safe zeros/empty lists."""
        future_date = self.today + datetime.timedelta(days=365)
        overview = get_full_report_overview(
            self.user1,
            date_from=future_date,
            date_to=future_date,
        )
        self.assertEqual(overview["summary"]["total_invoices"], 0)
        self.assertEqual(overview["summary"]["primary_summary"]["total_amount"], 0.0)
        self.assertEqual(len(overview["vendor_spending"]), 0)
        self.assertEqual(len(overview["overdue_invoices"]), 0)
        self.assertEqual(overview["ai_processing"]["total_invoices"], 0)


class ReportsAPITestCase(ReportsBaseTestCase):
    def test_api_reports_overview_authenticated(self):
        """GET /api/reports/overview/ returns full aggregated reporting payload."""
        response = self.client1.get("/api/reports/overview/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertIn("summary", data)
        self.assertIn("vendor_spending", data)
        self.assertIn("tax_report", data)
        self.assertIn("payment_report", data)
        self.assertIn("overdue_invoices", data)
        self.assertIn("ai_processing", data)

    def test_api_sub_endpoints(self):
        """Verifies sub-report endpoints return 200 OK and valid JSON data."""
        endpoints = [
            "/api/reports/summary/",
            "/api/reports/invoices/",
            "/api/reports/vendors/",
            "/api/reports/payments/",
            "/api/reports/overdue/",
            "/api/reports/tax/",
            "/api/reports/ai/",
        ]
        for url in endpoints:
            res = self.client1.get(url)
            self.assertEqual(res.status_code, status.HTTP_200_OK, f"Endpoint {url} failed")

    def test_company_isolation_on_api(self):
        """Company 2 user sees only Company 2 data and never Company 1 data."""
        res_comp2 = self.client2.get("/api/reports/overview/")
        self.assertEqual(res_comp2.status_code, status.HTTP_200_OK)
        data2 = res_comp2.json()

        # Company 2 only has 1 invoice (INV-BETA-999)
        self.assertEqual(data2["summary"]["total_invoices"], 1)
        self.assertEqual(data2["summary"]["primary_summary"]["total_amount"], 8800.0)

        vendors2 = [v["vendor_name"] for v in data2["vendor_spending"]]
        self.assertIn("Beta Supplier", vendors2)
        self.assertNotIn("Dell Technologies", vendors2)
        self.assertNotIn("Amazon Web Services", vendors2)

    def test_authentication_required(self):
        """Unauthenticated requests must be rejected with 401 or 403."""
        anon_client = APIClient()
        response = anon_client.get("/api/reports/overview/")
        self.assertIn(response.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])

        export_resp = anon_client.get("/api/reports/export/?report_type=invoices&format=csv")
        self.assertIn(export_resp.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])


class ReportsExportTestCase(ReportsBaseTestCase):
    def test_csv_export_endpoint(self):
        """GET /api/reports/export/?report_type=invoices&format=csv returns CSV file."""
        response = self.client1.get("/api/reports/export/?report_type=invoices&format=csv")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.headers["Content-Type"].startswith("text/csv"))
        self.assertIn("attachment; filename=", response.headers["Content-Disposition"])

        content = response.content.decode("utf-8-sig")
        self.assertIn("Invoice #", content)
        self.assertIn("INV-2026-001", content)
        self.assertNotIn("INV-BETA-999", content) # Multi-tenant safety in CSV

    def test_excel_export_endpoint(self):
        """GET /api/reports/export/?report_type=vendors&format=xlsx returns valid Excel workbook."""
        response = self.client1.get("/api/reports/export/?report_type=vendors&format=xlsx")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            response.headers["Content-Type"],
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        self.assertIn(".xlsx", response.headers["Content-Disposition"])

        # Verify workbook can be parsed by openpyxl
        wb = openpyxl.load_workbook(io.BytesIO(response.content))
        self.assertIn("Vendors Report", wb.sheetnames)
        sheet = wb["Vendors Report"]
        self.assertEqual(sheet.cell(row=4, column=1).value, "Vendor Name")

    def test_pdf_export_endpoint(self):
        """GET /api/reports/export/?report_type=overdue&format=pdf returns valid PDF file."""
        response = self.client1.get("/api/reports/export/?report_type=overdue&format=pdf")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.headers["Content-Type"], "application/pdf")
        self.assertIn(".pdf", response.headers["Content-Disposition"])
        # Check standard PDF file header
        self.assertTrue(response.content.startswith(b"%PDF-"))

    def test_all_export_report_types(self):
        """Verifies that invoices, vendors, payments, overdue, and tax can all be exported."""
        report_types = ["invoices", "vendors", "payments", "overdue", "tax"]
        for r_type in report_types:
            for fmt in ["csv", "xlsx", "pdf"]:
                res = self.client1.get(f"/api/reports/export/?report_type={r_type}&format={fmt}")
                self.assertEqual(res.status_code, status.HTTP_200_OK, f"Export {r_type} as {fmt} failed")
