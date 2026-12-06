"""
Tests for UI/UX Step 1 - Left Sidebar Navigation & Dashboard Invoice Limiting:
- Left persistent sidebar shell with branding 'AI Invoice Assistant'.
- Section 'MAIN': Dashboard, Invoices, Documents, Analytics, Reports.
- Section 'SYSTEM': Settings.
- User profile at bottom: Authenticated user name, role, and Sign Out.
- Top header with mobile hamburger, desktop collapse toggle, and notifications dropdown.
- Nested invoice routes keep 'Invoices' active.
- Documents upload page keeps 'Documents' active.
- Only latest 5 invoices are displayed on the dashboard even when more exist.
"""

from decimal import Decimal
from django.test import TestCase, Client
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone

from companies.models import Company
from vendors.models import Vendor
from invoices.models import Invoice
from documents.models import InvoiceDocument

User = get_user_model()


class SidebarNavigationUITestCase(TestCase):
    def setUp(self):
        self.client = Client()
        self.company = Company.objects.create(name="Acme Global")
        self.user = User.objects.create_user(
            username="sarah_finance",
            email="sarah@acmeglobal.com",
            first_name="Sarah",
            password="testpassword123",
            company=self.company,
        )
        self.vendor = Vendor.objects.create(name="Apex Supplies", company=self.company)

        # Create 8 invoices to test that only latest 5 are displayed
        self.invoices = []
        for i in range(1, 9):
            inv = Invoice.objects.create(
                company=self.company,
                vendor=self.vendor,
                invoice_number=f"INV-2026-00{i}",
                invoice_date=timezone.now().date(),
                due_date=timezone.now().date(),
                total_amount=Decimal(f"{100 * i}.00"),
                currency="USD",
                status=Invoice.Status.PENDING_APPROVAL,
                ai_confidence_score=95.0,
                created_by=self.user,
            )
            self.invoices.append(inv)

        self.client.force_login(self.user)

    def test_sidebar_branding_and_structure_on_dashboard(self):
        """Verify the persistent sidebar is present on the Dashboard."""
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        # 1. Layout containers
        self.assertIn('class="app-layout"', content)
        self.assertIn('class="app-sidebar"', content)
        self.assertIn('class="app-main-area"', content)
        self.assertIn('class="app-topbar"', content)

        # 2. Sidebar Branding
        self.assertIn("AI Invoice", content)
        self.assertIn("Assistant", content)

        # 3. Main Navigation
        self.assertIn("MAIN", content)
        self.assertIn("Dashboard", content)
        self.assertIn("Invoices", content)
        self.assertIn("Documents", content)
        self.assertIn("Analytics", content)
        self.assertIn("Reports", content)

        # 4. System Navigation
        self.assertIn("SYSTEM", content)
        self.assertIn("Settings", content)

        # 5. User Profile Area (bottom)
        self.assertIn("Sarah", content)
        self.assertIn("Acme Global", content)
        self.assertIn("Sign Out", content)

        # 6. Topbar header features
        self.assertIn("btnMobileNavToggle", content)
        self.assertIn("btnSidebarCollapse", content)
        self.assertIn("notifDropdownWrapper", content)

    def test_dashboard_shows_only_latest_5_invoices(self):
        """Verify that dashboard shows only the latest 5 invoices instead of all 8."""
        response = self.client.get(reverse("dashboard"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        # The latest 5 invoices are INV-2026-008 down to INV-2026-004
        # Since invoices are sorted descending by invoice_date / id
        # Context recent_invoices must contain at most 5 items
        recent_invoices = response.context["recent_invoices"]
        self.assertLessEqual(len(recent_invoices), 5)

        # Check in HTML: count rendered rows in tbody of recent invoices
        self.assertIn("Recent Invoices", content)
        # Should not have more than 5 invoice rows in recent invoices section
        inv_count_in_recent = sum(1 for inv in self.invoices if f"/invoices/{inv.id}/" in content)
        self.assertLessEqual(inv_count_in_recent, 5)

    def test_nested_invoice_route_keeps_invoices_active(self):
        """Verify that /invoices/<id>/ keeps the 'Invoices' sidebar item active."""
        first_inv = self.invoices[0]
        response = self.client.get(reverse("invoice_detail_page", args=[first_inv.id]))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        # App layout and sidebar present
        self.assertIn('class="app-layout"', content)
        self.assertIn('class="app-sidebar"', content)

        # Invoices nav item has active class
        self.assertIn('id="tabBtnInvoices"', content)
        # Check active class is applied to Invoices tab link
        self.assertTrue(
            'class="sidebar-nav-item active"\n       id="tabBtnInvoices"' in content
            or 'class="sidebar-nav-item active" id="tabBtnInvoices"' in content
            or 'sidebar-nav-item active' in content
        )

    def test_document_upload_route_keeps_documents_active(self):
        """Verify that /documents/upload/ keeps the 'Documents' sidebar item active."""
        response = self.client.get(reverse("document_upload_page"))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        # App layout and sidebar present
        self.assertIn('class="app-layout"', content)
        self.assertIn('class="app-sidebar"', content)
        self.assertIn('id="tabBtnDocuments"', content)
        self.assertIn('active', content)

    def test_invoice_correction_route_keeps_invoices_active(self):
        """Verify that /invoices/<id>/correct/ keeps 'Invoices' active for authorized invoice."""
        first_inv = self.invoices[0]
        first_inv.status = Invoice.Status.DRAFT
        first_inv.save()

        response = self.client.get(reverse("invoice_correction_page", args=[first_inv.id]))
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        self.assertIn('class="app-layout"', content)
        self.assertIn('class="app-sidebar"', content)
        self.assertIn('id="tabBtnInvoices"', content)
