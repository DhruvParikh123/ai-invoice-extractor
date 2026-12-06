"""
Test suite for AI INVOICE ASSISTANT - UI/UX STEP 3
Validating Invoice List Page Restructuring:
- Basic filters row (Search, Status, Vendor, Date Preset, Advanced Toggle)
- Collapsible Advanced Filters panel
- Active filter badge
- Preserved table, actions, pagination, modal, and background atmosphere
"""

import datetime
from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.auth import get_user_model
from companies.models import Company
from vendors.models import Vendor
from invoices.models import Invoice

User = get_user_model()


class InvoiceListPageUITestCase(TestCase):
    def setUp(self):
        self.client = Client()
        self.company = Company.objects.create(name="Acme Finance Corp")
        self.user = User.objects.create_user(
            username="finance_user",
            email="finance@acme.com",
            password="SecurePassword123!",
            company=self.company,
            first_name="Jane",
            last_name="Doe"
        )
        self.client.login(username="finance_user", password="SecurePassword123!")

        self.vendor = Vendor.objects.create(
            name="Apex Tech Supplies",
            company=self.company
        )

        today = datetime.date.today()
        self.invoice = Invoice.objects.create(
            invoice_number="INV-2026-999",
            vendor=self.vendor,
            company=self.company,
            invoice_date=today,
            due_date=today + datetime.timedelta(days=30),
            total_amount=1500.00,
            currency="USD",
            status="PENDING_APPROVAL",
            created_by=self.user
        )

    def test_invoice_page_loads_at_invoices_route(self):
        """1. Invoice page loads cleanly at /invoices/ with 200 OK."""
        response = self.client.get(reverse("invoices_page"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "invoices/invoices_page.html")

    def test_page_header_elements(self):
        """Header contains 'Invoices' title and primary CTA buttons."""
        response = self.client.get(reverse("invoices_page"))
        content = response.content.decode("utf-8")

        self.assertIn('<h1 class="inv-title">Invoices</h1>', content)
        self.assertIn("btnAddInvoiceModalOpen", content)
        self.assertIn("Add Invoice", content)
        self.assertIn("Upload Document", content)
        self.assertIn('class="btn-primary-action btn-upload-doc"', content)

    def test_basic_filters_bar_structure(self):
        """Basic filter row contains Search, Status, Vendor, Date Preset, and Advanced Toggle."""
        response = self.client.get(reverse("invoices_page"))
        content = response.content.decode("utf-8")

        self.assertIn("inv-basic-filter-card", content)
        self.assertIn('id="invSearchInput"', content)
        self.assertIn('id="invStatusFilter"', content)
        self.assertIn('id="invVendorFilter"', content)
        self.assertIn('id="invDatePreset"', content)
        self.assertIn('id="btnToggleAdvFilters"', content)
        self.assertIn('id="advFilterCountBadge"', content)
        self.assertIn('id="advFilterToggleIcon"', content)

        # Status select options
        self.assertIn('value="ALL"', content)
        self.assertIn('value="DRAFT"', content)
        self.assertIn('value="PENDING_APPROVAL"', content)
        self.assertIn('value="APPROVED"', content)
        self.assertIn('value="PAID"', content)
        self.assertIn('value="REJECTED"', content)

    def test_advanced_filters_panel_collapsed_by_default(self):
        """Advanced filters section is collapsed by default and contains all secondary filters."""
        response = self.client.get(reverse("invoices_page"))
        content = response.content.decode("utf-8")

        self.assertIn('id="invAdvancedFilterPanel"', content)
        self.assertIn('style="display: none;"', content)

        # Secondary filter inputs
        self.assertIn('id="invDateFrom"', content)
        self.assertIn('id="invDateTo"', content)
        self.assertIn('id="invDueDateFrom"', content)
        self.assertIn('id="invDueDateTo"', content)
        self.assertIn('id="invMinAmount"', content)
        self.assertIn('id="invMaxAmount"', content)
        self.assertIn('id="invCurrencyFilter"', content)
        self.assertIn('id="invConfidenceTier"', content)
        self.assertIn('id="invAnomalyFilter"', content)
        self.assertIn('id="invValidationFilter"', content)
        self.assertIn('id="invPaymentFilter"', content)
        self.assertIn('id="invSortSelect"', content)

        # Saved filters & Action buttons
        self.assertIn('id="invSavedFiltersSelect"', content)
        self.assertIn('btn-inv-save', content)
        self.assertIn('btn-inv-apply', content)
        self.assertIn('btn-inv-reset', content)

    def test_table_and_pagination_preserved(self):
        """Data table, columns, actions, and pagination footer remain intact."""
        response = self.client.get(reverse("invoices_page"))
        content = response.content.decode("utf-8")

        self.assertIn('id="invoicesTable"', content)
        self.assertIn("Invoice #", content)
        self.assertIn("Vendor", content)
        self.assertIn("Issued / Due", content)
        self.assertIn("Status", content)
        self.assertIn("AI Audit", content)
        self.assertIn("Total Amount", content)
        self.assertIn("Actions", content)

        self.assertIn("INV-2026-999", content)
        self.assertIn("Apex Tech Supplies", content)
        self.assertIn('id="invPaginationFooter"', content)

    def test_no_legacy_tab_invoices_routing(self):
        """Ensure no legacy tab query parameter routing is embedded in invoices_page."""
        response = self.client.get(reverse("invoices_page"))
        content = response.content.decode("utf-8")

        self.assertNotIn("/dashboard/?tab=invoices", content)
        self.assertNotIn("params.set('tab', 'invoices')", content)

    def test_background_ambient_effect_preserved(self):
        """Verify the background atmosphere and mesh grid remain at z-index 0."""
        response = self.client.get(reverse("invoices_page"))
        content = response.content.decode("utf-8")

        self.assertIn("auth-bg-layer", content)
        self.assertIn("auth-mesh-grid", content)
        self.assertIn("mouse-spotlight", content)
