"""
Tests for UI/UX Step 1 - Simplified Overview Dashboard:
- Header and user welcome preserved.
- Primary KPI row (Total Invoices, Pending Approval, Paid, Overdue).
- "Needs Your Attention" actionable section.
- "Recent Invoices" table with required columns (Invoice #, Vendor, Date, Status, AI Confidence, Total, Action).
- "Quick Actions" bar (Add Invoice, Upload Document, View Invoices).
- Feature showcase cards removed from Overview.
- All module navigation tabs preserved.
"""

from decimal import Decimal
from django.test import TestCase, Client
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from companies.models import Company
from vendors.models import Vendor
from invoices.models import Invoice

User = get_user_model()


class OverviewDashboardUITestCase(TestCase):
    def setUp(self):
        self.client = Client()
        self.company = Company.objects.create(name="Acme Finance Corp")
        self.user = User.objects.create_user(
            username="finance_lead",
            email="lead@acmefinance.com",
            first_name="Jane",
            password="testpassword123",
            company=self.company,
        )
        self.vendor = Vendor.objects.create(name="Global Supplies Inc", company=self.company)
        self.invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-2026-001",
            invoice_date=timezone.now().date(),
            due_date=timezone.now().date(),
            total_amount=Decimal("1250.00"),
            currency="USD",
            status=Invoice.Status.PENDING_APPROVAL,
            ai_confidence_score=94.5,
            created_by=self.user,
        )
        self.client.force_login(self.user)

    def test_overview_dashboard_structure_and_hierarchy(self):
        """Verify the simplified Overview structure and visual hierarchy."""
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        # 1. Header elements
        self.assertIn("Welcome,", content)
        self.assertIn("Jane", content)
        self.assertIn("Sign Out", content)
        self.assertIn("Notifications", content)

        # 2. Primary KPI Row
        self.assertIn("overview-kpi-grid", content)
        self.assertIn("Total Invoices", content)
        self.assertIn("Pending Approval", content)
        self.assertIn("Paid", content)
        self.assertIn("Overdue", content)
        self.assertIn("ovKpiTotal", content)
        self.assertIn("ovKpiPending", content)
        self.assertIn("ovKpiPaid", content)
        self.assertIn("ovKpiOverdue", content)

        # 3. Needs Your Attention Section
        self.assertIn("Needs Your Attention", content)
        self.assertIn("overview-attention-section", content)
        self.assertIn("attCardPending", content)
        self.assertIn("attCardAnomalies", content)
        self.assertIn("attCardWarnings", content)
        self.assertIn("attCardOverdue", content)
        self.assertIn("attentionAllClear", content)
        self.assertIn("Review", content)

        # 4. Recent Invoices Table
        self.assertIn("Recent Invoices", content)
        self.assertIn("overview-recent-card", content)
        self.assertIn("INV-2026-001", content)
        self.assertIn("Global Supplies Inc", content)
        self.assertIn("AI Confidence", content)
        self.assertIn("Action", content)
        self.assertIn("View", content)

        # 5. Quick actions bar was removed to keep dashboard focused on Attention and Recent activity

        # 6. Large promotional cards removed from Overview
        self.assertNotIn("app-module-card", content)
        self.assertNotIn("Live Telemetry", content)
        self.assertNotIn("Audit Vault", content)

    def test_all_navigation_tabs_preserved(self):
        """Verify navigation to other modules remains intact in the tab bar."""
        response = self.client.get(reverse("dashboard"))
        content = response.content.decode("utf-8")

        for tab_id in [
            "tabBtnOverview",
            "tabBtnInvoices",
            "tabBtnDocuments",
            "tabBtnAnalytics",
            "tabBtnReports",
            "tabBtnSettings",
        ]:
            self.assertIn(tab_id, content)

    def test_analytics_api_returns_data_for_overview(self):
        """Verify the existing analytics API provides required counts for the overview dashboard."""
        response = self.client.get("/api/invoices/dashboard/analytics/?period=all")
        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertIn("summary", data)
        self.assertIn("ai_insights", data)
        self.assertIn("overdue", data)

        summary = data["summary"]
        self.assertEqual(summary["total_invoices"], 1)
        self.assertEqual(summary["pending_approval"]["count"], 1)

    def test_empty_state_when_no_invoices(self):
        """Verify positive empty state when company has zero invoices."""
        Invoice.objects.all().delete()
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        self.assertIn("No recent invoices", content)
        self.assertIn("Add Invoice", content)
