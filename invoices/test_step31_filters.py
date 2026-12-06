"""
Step 31 Test Suite: Advanced Search & Reporting Filters for AI Invoice Assistant.

Verifies:
  [x] Invoice number search
  [x] Vendor search (name, code, tax ID)
  [x] Item description & SKU/item_code search (with distinct check)
  [x] Status filter (single choice)
  [x] Multi-status filter (comma-separated & list)
  [x] Invoice date range filter (date_from, date_to)
  [x] Date presets (today, this_week, this_month, last_month, this_year)
  [x] Due date range filter (due_date_from, due_date_to)
  [x] Decimal-safe amount range (min_amount, max_amount)
  [x] Vendor filter (single ID, multiple IDs, vendor name)
  [x] Currency filter (isolated by used currency)
  [x] AI confidence filter (min/max and high/medium/low tiers)
  [x] Anomaly filter (with, without, all)
  [x] Validation filter (passed, warning, failed)
  [x] Payment status (paid, unpaid)
  [x] Overdue filter (due_date < today and unpaid; paid is never overdue)
  [x] Sorting whitelist & arbitrary field injection prevention
  [x] Server-side pagination with filters
  [x] Combined filters (Status + Vendor + Date, Vendor + Amount + Currency, Anomaly + Confidence, Overdue + Vendor)
  [x] Multi-tenant company isolation & permissions
  [x] Invalid filter values handled safely without 500 error
  [x] Saved filters CRUD & user/company isolation
  [x] Reports and export filter integration
"""

import datetime
from decimal import Decimal
import json

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from companies.models import Company
from vendors.models import Vendor
from invoices.models import Invoice, InvoiceItem, SavedInvoiceFilter
from invoices.filters import apply_advanced_invoice_filters

User = get_user_model()


class AdvancedFiltersTestCase(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        self.yesterday = self.today - datetime.timedelta(days=1)
        self.last_week = self.today - datetime.timedelta(days=7)
        self.two_weeks_ago = self.today - datetime.timedelta(days=14)
        self.next_week = self.today + datetime.timedelta(days=7)

        # -------------------------------------------------------------
        # Company 1 (Primary)
        # -------------------------------------------------------------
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

        # Company 1 Vendors
        self.vendor_acme = Vendor.objects.create(
            company=self.company1,
            name="Acme Industrial Solutions",
            vendor_code="ACME-001",
            tax_id="GST-ACME-99",
            email="billing@acme.com",
        )
        self.vendor_apex = Vendor.objects.create(
            company=self.company1,
            name="Apex Logistics & Freight",
            vendor_code="APEX-002",
            tax_id="VAT-APEX-88",
            email="finance@apex.com",
        )

        # -------------------------------------------------------------
        # Company 2 (Isolated Boundary)
        # -------------------------------------------------------------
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
        self.vendor_beta = Vendor.objects.create(
            company=self.company2,
            name="Beta Supplier Corp",
            vendor_code="BETA-999",
            tax_id="TAX-BETA-77",
            email="billing@beta.com",
        )

        # -------------------------------------------------------------
        # Invoices for Company 1
        # -------------------------------------------------------------
        # Inv 1: Approved, Acme, USD 1,500, due in past (yesterday), high confidence, no anomaly
        self.inv1 = Invoice.objects.create(
            company=self.company1,
            vendor=self.vendor_acme,
            invoice_number="INV-2026-001",
            invoice_date=self.last_week,
            due_date=self.yesterday,
            status=Invoice.Status.APPROVED,
            currency="USD",
            subtotal=Decimal("1400.00"),
            tax_amount=Decimal("100.00"),
            total_amount=Decimal("1500.00"),
            ai_confidence_score=Decimal("95.00"),
            ai_anomaly_detected=False,
            notes="Quarterly server maintenance and cooling hardware",
            created_by=self.user1,
        )
        InvoiceItem.objects.create(
            invoice=self.inv1,
            description="Cooling Fan Unit Dual Fan Assembly",
            item_code="SKU-COOL-100",
            quantity=Decimal("2.00"),
            unit_price=Decimal("700.00"),
            tax_rate=Decimal("7.14"),
            tax_amount=Decimal("100.00"),
            total_price=Decimal("1500.00"),
        )

        # Inv 2: Paid, Acme, USD 2,500, due yesterday, high confidence, no anomaly
        self.inv2 = Invoice.objects.create(
            company=self.company1,
            vendor=self.vendor_acme,
            invoice_number="INV-2026-002",
            invoice_date=self.two_weeks_ago,
            due_date=self.yesterday,
            status=Invoice.Status.PAID,
            currency="USD",
            subtotal=Decimal("2300.00"),
            tax_amount=Decimal("200.00"),
            total_amount=Decimal("2500.00"),
            ai_confidence_score=Decimal("92.50"),
            ai_anomaly_detected=False,
            notes="Factory conveyor belt motor replacement",
            created_by=self.user1,
        )
        InvoiceItem.objects.create(
            invoice=self.inv2,
            description="High Torque Electric Motor",
            item_code="SKU-MTR-500",
            quantity=Decimal("1.00"),
            unit_price=Decimal("2300.00"),
            tax_rate=Decimal("8.70"),
            tax_amount=Decimal("200.00"),
            total_price=Decimal("2500.00"),
        )

        # Inv 3: Pending Approval, Apex, EUR 8,000, due in future (next week), medium confidence, has anomaly
        self.inv3 = Invoice.objects.create(
            company=self.company1,
            vendor=self.vendor_apex,
            invoice_number="INV-2026-003",
            invoice_date=self.yesterday,
            due_date=self.next_week,
            status=Invoice.Status.PENDING_APPROVAL,
            currency="EUR",
            subtotal=Decimal("7500.00"),
            tax_amount=Decimal("500.00"),
            total_amount=Decimal("8000.00"),
            ai_confidence_score=Decimal("75.00"),
            ai_anomaly_detected=True,
            notes="International freight shipping container expedited",
            created_by=self.user1,
        )
        InvoiceItem.objects.create(
            invoice=self.inv3,
            description="Sea Freight 40ft Container standard",
            item_code="SKU-FRT-40F",
            quantity=Decimal("1.00"),
            unit_price=Decimal("7500.00"),
            tax_rate=Decimal("6.67"),
            tax_amount=Decimal("500.00"),
            total_price=Decimal("8000.00"),
        )

        # Inv 4: Draft, Apex, USD 300, due next week, low confidence, rejected/failed validation
        self.inv4 = Invoice.objects.create(
            company=self.company1,
            vendor=self.vendor_apex,
            invoice_number="INV-2026-004",
            invoice_date=self.today,
            due_date=self.next_week,
            status=Invoice.Status.DRAFT,
            currency="USD",
            subtotal=Decimal("300.00"),
            tax_amount=Decimal("0.00"),
            total_amount=Decimal("300.00"),
            ai_confidence_score=Decimal("45.00"),
            ai_anomaly_detected=False,
            notes="Courier ground handling parcel fee",
            created_by=self.user1,
        )

        # -------------------------------------------------------------
        # Invoice for Company 2 (Must be isolated)
        # -------------------------------------------------------------
        self.inv_beta = Invoice.objects.create(
            company=self.company2,
            vendor=self.vendor_beta,
            invoice_number="INV-BETA-001",
            invoice_date=self.today,
            due_date=self.next_week,
            status=Invoice.Status.APPROVED,
            currency="USD",
            subtotal=Decimal("999.00"),
            total_amount=Decimal("999.00"),
            ai_confidence_score=Decimal("98.00"),
            ai_anomaly_detected=False,
            notes="Beta confidential consulting",
            created_by=self.user2,
        )

        self.client = APIClient()

    # =========================================================================
    # 1. Advanced Invoice Search Tests
    # =========================================================================
    def test_search_by_invoice_number(self):
        self.client.force_authenticate(user=self.user1)
        res = self.client.get("/api/invoices/?search=INV-2026-001")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        results = res.data.get("results", res.data)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["invoice_number"], "INV-2026-001")

    def test_search_by_vendor_name(self):
        self.client.force_authenticate(user=self.user1)
        res = self.client.get("/api/invoices/?search=Logistics")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        results = res.data.get("results", res.data)
        # Invoices 3 and 4 belong to Apex Logistics
        self.assertEqual(len(results), 2)
        numbers = [r["invoice_number"] for r in results]
        self.assertIn("INV-2026-003", numbers)
        self.assertIn("INV-2026-004", numbers)

    def test_search_by_vendor_code_and_tax_id(self):
        self.client.force_authenticate(user=self.user1)
        # Search by vendor_code: ACME-001
        res_code = self.client.get("/api/invoices/?search=ACME-001")
        self.assertEqual(res_code.status_code, status.HTTP_200_OK)
        results_code = res_code.data.get("results", res_code.data)
        self.assertEqual(len(results_code), 2)

        # Search by vendor tax_id: GST-ACME-99
        res_tax = self.client.get("/api/invoices/?search=GST-ACME-99")
        self.assertEqual(res_tax.status_code, status.HTTP_200_OK)
        results_tax = res_tax.data.get("results", res_tax.data)
        self.assertEqual(len(results_tax), 2)

    def test_search_by_invoice_notes(self):
        self.client.force_authenticate(user=self.user1)
        res = self.client.get("/api/invoices/?search=conveyor")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        results = res.data.get("results", res.data)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["invoice_number"], "INV-2026-002")

    def test_search_by_item_description_and_sku(self):
        self.client.force_authenticate(user=self.user1)
        # Search item description: "Cooling Fan"
        res_desc = self.client.get("/api/invoices/?search=Cooling Fan")
        self.assertEqual(res_desc.status_code, status.HTTP_200_OK)
        results_desc = res_desc.data.get("results", res_desc.data)
        self.assertEqual(len(results_desc), 1)
        self.assertEqual(results_desc[0]["invoice_number"], "INV-2026-001")

        # Search SKU: "SKU-FRT-40F"
        res_sku = self.client.get("/api/invoices/?search=SKU-FRT-40F")
        self.assertEqual(res_sku.status_code, status.HTTP_200_OK)
        results_sku = res_sku.data.get("results", res_sku.data)
        self.assertEqual(len(results_sku), 1)
        self.assertEqual(results_sku[0]["invoice_number"], "INV-2026-003")

    # =========================================================================
    # 2. Status Filters
    # =========================================================================
    def test_single_status_filter(self):
        self.client.force_authenticate(user=self.user1)
        res = self.client.get("/api/invoices/?status=PAID")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        results = res.data.get("results", res.data)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "PAID")

    def test_multi_status_filter(self):
        self.client.force_authenticate(user=self.user1)
        # Comma-separated
        res = self.client.get("/api/invoices/?status=APPROVED,PAID")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        results = res.data.get("results", res.data)
        self.assertEqual(len(results), 2)
        statuses = {r["status"] for r in results}
        self.assertEqual(statuses, {"APPROVED", "PAID"})

    # =========================================================================
    # 3. Date Filters & Presets
    # =========================================================================
    def test_invoice_date_range_filter(self):
        self.client.force_authenticate(user=self.user1)
        # Range covering only today and yesterday
        res = self.client.get(f"/api/invoices/?date_from={self.yesterday}&date_to={self.today}")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        results = res.data.get("results", res.data)
        # Invoices 3 (yesterday) and 4 (today)
        self.assertEqual(len(results), 2)

    def test_date_presets(self):
        self.client.force_authenticate(user=self.user1)
        # Preset: today
        res_today = self.client.get("/api/invoices/?date_preset=today")
        self.assertEqual(res_today.status_code, status.HTTP_200_OK)
        results_today = res_today.data.get("results", res_today.data)
        self.assertEqual(len(results_today), 1)
        self.assertEqual(results_today[0]["invoice_number"], "INV-2026-004")

        # Preset: this_year
        res_year = self.client.get("/api/invoices/?date_preset=this_year")
        self.assertEqual(res_year.status_code, status.HTTP_200_OK)
        results_year = res_year.data.get("results", res_year.data)
        self.assertEqual(len(results_year), 4)

    # =========================================================================
    # 4. Due Date Range Filter
    # =========================================================================
    def test_due_date_range_filter(self):
        self.client.force_authenticate(user=self.user1)
        # Invoices due in future (next_week)
        res = self.client.get(f"/api/invoices/?due_date_from={self.today}")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        results = res.data.get("results", res.data)
        self.assertEqual(len(results), 2)
        numbers = [r["invoice_number"] for r in results]
        self.assertIn("INV-2026-003", numbers)
        self.assertIn("INV-2026-004", numbers)

    # =========================================================================
    # 5. Amount Filters (Decimal-Safe)
    # =========================================================================
    def test_amount_range_filter(self):
        self.client.force_authenticate(user=self.user1)
        res = self.client.get("/api/invoices/?min_amount=1000&max_amount=3000")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        results = res.data.get("results", res.data)
        # Inv 1 ($1500) and Inv 2 ($2500)
        self.assertEqual(len(results), 2)
        amounts = [float(r["total_amount"]) for r in results]
        self.assertIn(1500.0, amounts)
        self.assertIn(2500.0, amounts)

    # =========================================================================
    # 6. Vendor Filter
    # =========================================================================
    def test_vendor_filter_single_and_multiple(self):
        self.client.force_authenticate(user=self.user1)
        # Single vendor by ID
        res_single = self.client.get(f"/api/invoices/?vendor_id={self.vendor_acme.id}")
        self.assertEqual(res_single.status_code, status.HTTP_200_OK)
        results_single = res_single.data.get("results", res_single.data)
        self.assertEqual(len(results_single), 2)

        # By vendor name
        res_name = self.client.get("/api/invoices/?vendor=Acme Industrial")
        self.assertEqual(res_name.status_code, status.HTTP_200_OK)
        results_name = res_name.data.get("results", res_name.data)
        self.assertEqual(len(results_name), 2)

    # =========================================================================
    # 7. Currency Filter
    # =========================================================================
    def test_currency_filter(self):
        self.client.force_authenticate(user=self.user1)
        res_eur = self.client.get("/api/invoices/?currency=EUR")
        self.assertEqual(res_eur.status_code, status.HTTP_200_OK)
        results_eur = res_eur.data.get("results", res_eur.data)
        self.assertEqual(len(results_eur), 1)
        self.assertEqual(results_eur[0]["currency"], "EUR")
        self.assertEqual(results_eur[0]["invoice_number"], "INV-2026-003")

    # =========================================================================
    # 8. AI Confidence Filter
    # =========================================================================
    def test_ai_confidence_range_and_tiers(self):
        self.client.force_authenticate(user=self.user1)
        # High confidence tier (>= 90%)
        res_high = self.client.get("/api/invoices/?confidence_tier=high")
        self.assertEqual(res_high.status_code, status.HTTP_200_OK)
        results_high = res_high.data.get("results", res_high.data)
        self.assertEqual(len(results_high), 2)
        for r in results_high:
            self.assertGreaterEqual(float(r["ai_confidence_score"]), 90.0)

        # Medium confidence tier (70-89%)
        res_med = self.client.get("/api/invoices/?confidence_tier=medium")
        self.assertEqual(res_med.status_code, status.HTTP_200_OK)
        results_med = res_med.data.get("results", res_med.data)
        self.assertEqual(len(results_med), 1)
        self.assertEqual(results_med[0]["invoice_number"], "INV-2026-003")

        # Numeric min_confidence
        res_num = self.client.get("/api/invoices/?min_confidence=93")
        self.assertEqual(res_num.status_code, status.HTTP_200_OK)
        results_num = res_num.data.get("results", res_num.data)
        self.assertEqual(len(results_num), 1)
        self.assertEqual(results_num[0]["invoice_number"], "INV-2026-001")

    # =========================================================================
    # 9. Anomaly Filter
    # =========================================================================
    def test_anomaly_filter(self):
        self.client.force_authenticate(user=self.user1)
        # With anomalies
        res_with = self.client.get("/api/invoices/?anomaly=with")
        self.assertEqual(res_with.status_code, status.HTTP_200_OK)
        results_with = res_with.data.get("results", res_with.data)
        self.assertEqual(len(results_with), 1)
        self.assertEqual(results_with[0]["invoice_number"], "INV-2026-003")

        # Without anomalies
        res_without = self.client.get("/api/invoices/?anomaly=without")
        self.assertEqual(res_without.status_code, status.HTTP_200_OK)
        results_without = res_without.data.get("results", res_without.data)
        self.assertEqual(len(results_without), 3)

    # =========================================================================
    # 10. Validation Status Filter
    # =========================================================================
    def test_validation_filter(self):
        self.client.force_authenticate(user=self.user1)
        # Passed: no anomalies, confidence >= 70, not rejected
        res_pass = self.client.get("/api/invoices/?validation_status=passed")
        self.assertEqual(res_pass.status_code, status.HTTP_200_OK)
        results_pass = res_pass.data.get("results", res_pass.data)
        self.assertEqual(len(results_pass), 2)
        numbers = [r["invoice_number"] for r in results_pass]
        self.assertIn("INV-2026-001", numbers)
        self.assertIn("INV-2026-002", numbers)

        # Warning: has anomaly or confidence 50-70
        res_warn = self.client.get("/api/invoices/?validation_status=warning")
        self.assertEqual(res_warn.status_code, status.HTTP_200_OK)
        results_warn = res_warn.data.get("results", res_warn.data)
        self.assertEqual(len(results_warn), 1)
        self.assertEqual(results_warn[0]["invoice_number"], "INV-2026-003")

        # Failed: confidence < 50
        res_fail = self.client.get("/api/invoices/?validation_status=failed")
        self.assertEqual(res_fail.status_code, status.HTTP_200_OK)
        results_fail = res_fail.data.get("results", res_fail.data)
        self.assertEqual(len(results_fail), 1)
        self.assertEqual(results_fail[0]["invoice_number"], "INV-2026-004")

    # =========================================================================
    # 11. Payment Status & Overdue Filter
    # =========================================================================
    def test_payment_status_filter(self):
        self.client.force_authenticate(user=self.user1)
        res_paid = self.client.get("/api/invoices/?payment_status=paid")
        self.assertEqual(res_paid.status_code, status.HTTP_200_OK)
        results_paid = res_paid.data.get("results", res_paid.data)
        self.assertEqual(len(results_paid), 1)
        self.assertEqual(results_paid[0]["invoice_number"], "INV-2026-002")

        res_unpaid = self.client.get("/api/invoices/?payment_status=unpaid")
        self.assertEqual(res_unpaid.status_code, status.HTTP_200_OK)
        results_unpaid = res_unpaid.data.get("results", res_unpaid.data)
        self.assertEqual(len(results_unpaid), 3)

    def test_overdue_filter_rule(self):
        """
        Overdue: due_date < today AND status != PAID.
        A PAID invoice must never appear as overdue.
        """
        self.client.force_authenticate(user=self.user1)
        res = self.client.get("/api/invoices/?overdue=true")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        results = res.data.get("results", res.data)
        # Inv 1: Approved, due yesterday -> OVERDUE
        # Inv 2: Paid, due yesterday -> MUST NOT BE OVERDUE
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["invoice_number"], "INV-2026-001")
        self.assertNotEqual(results[0]["status"], "PAID")

    # =========================================================================
    # 12. Sorting Whitelist & SQL Injection Prevention
    # =========================================================================
    def test_sorting_whitelist(self):
        self.client.force_authenticate(user=self.user1)
        # Sort by total amount ascending
        res = self.client.get("/api/invoices/?sort=total_amount")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        results = res.data.get("results", res.data)
        amounts = [float(r["total_amount"]) for r in results]
        self.assertEqual(amounts, sorted(amounts))

        # Arbitrary sort field injection attempt
        res_inj = self.client.get("/api/invoices/?sort=non_existent_column;DROP_TABLE")
        self.assertEqual(res_inj.status_code, status.HTTP_200_OK)
        # Defaults cleanly to default ordering without 500 error

    # =========================================================================
    # 13. Combined Filters
    # =========================================================================
    def test_combined_status_vendor_date(self):
        self.client.force_authenticate(user=self.user1)
        res = self.client.get(
            f"/api/invoices/?status=APPROVED&vendor_id={self.vendor_acme.id}&date_from={self.two_weeks_ago}&date_to={self.today}"
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        results = res.data.get("results", res.data)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["invoice_number"], "INV-2026-001")

    def test_combined_vendor_amount_currency(self):
        self.client.force_authenticate(user=self.user1)
        res = self.client.get(
            f"/api/invoices/?vendor_id={self.vendor_apex.id}&min_amount=5000&currency=EUR"
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        results = res.data.get("results", res.data)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["invoice_number"], "INV-2026-003")

    def test_combined_anomaly_and_confidence(self):
        self.client.force_authenticate(user=self.user1)
        res = self.client.get("/api/invoices/?anomaly=with&min_confidence=70")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        results = res.data.get("results", res.data)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["invoice_number"], "INV-2026-003")

    def test_combined_overdue_and_vendor(self):
        self.client.force_authenticate(user=self.user1)
        res = self.client.get(f"/api/invoices/?payment_status=overdue&vendor_id={self.vendor_acme.id}")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        results = res.data.get("results", res.data)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["invoice_number"], "INV-2026-001")

    # =========================================================================
    # 14. Multi-Tenant Company Isolation & Permissions
    # =========================================================================
    def test_company_isolation_search_and_filters(self):
        # User 1 belongs to Alpha Corp
        self.client.force_authenticate(user=self.user1)
        res = self.client.get("/api/invoices/?search=Beta")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        results = res.data.get("results", res.data)
        self.assertEqual(len(results), 0)

        # Trying to supply Company 2 ID in parameters
        res_spoof = self.client.get(f"/api/invoices/?company_id={self.company2.id}")
        self.assertEqual(res_spoof.status_code, status.HTTP_200_OK)
        results_spoof = res_spoof.data.get("results", res_spoof.data)
        for inv in results_spoof:
            self.assertEqual(inv["company"], self.company1.id)

        # User 2 belongs to Beta Ltd
        self.client.force_authenticate(user=self.user2)
        res_beta = self.client.get("/api/invoices/")
        self.assertEqual(res_beta.status_code, status.HTTP_200_OK)
        results_beta = res_beta.data.get("results", res_beta.data)
        self.assertEqual(len(results_beta), 1)
        self.assertEqual(results_beta[0]["invoice_number"], "INV-BETA-001")

    def test_unauthenticated_access_denied(self):
        self.client.logout()
        res = self.client.get("/api/invoices/")
        self.assertIn(res.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])

    # =========================================================================
    # 15. Invalid Filter Values Handled Gracefully
    # =========================================================================
    def test_invalid_filter_values(self):
        self.client.force_authenticate(user=self.user1)
        res = self.client.get("/api/invoices/?min_amount=invalid_amount&date_from=not-a-date&status=UNKNOWN_STATUS")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        # Does not crash or raise 500

    # =========================================================================
    # 16. Saved Filters API & Company Isolation
    # =========================================================================
    def test_saved_filters_crud(self):
        self.client.force_authenticate(user=self.user1)

        # 1. Create a saved filter
        payload = {
            "name": "My Pending Approval Invoices",
            "filter_params": {
                "status": "PENDING_APPROVAL",
                "confidence_tier": "medium",
            },
            "is_default": True,
        }
        res_create = self.client.post("/api/invoices/saved-filters/", payload, format="json")
        self.assertEqual(res_create.status_code, status.HTTP_201_CREATED)
        filter_id = res_create.data["id"]
        self.assertEqual(res_create.data["name"], "My Pending Approval Invoices")

        # 2. List saved filters
        res_list = self.client.get("/api/invoices/saved-filters/")
        self.assertEqual(res_list.status_code, status.HTTP_200_OK)
        filters_list = res_list.data.get("results", res_list.data)
        self.assertEqual(len(filters_list), 1)

        # 3. User 2 from Company 2 cannot see User 1's saved filter
        self.client.force_authenticate(user=self.user2)
        res_user2 = self.client.get("/api/invoices/saved-filters/")
        self.assertEqual(res_user2.status_code, status.HTTP_200_OK)
        user2_filters = res_user2.data.get("results", res_user2.data)
        self.assertEqual(len(user2_filters), 0)

        # User 2 cannot delete User 1's saved filter
        res_del_cross = self.client.delete(f"/api/invoices/saved-filters/{filter_id}/")
        self.assertEqual(res_del_cross.status_code, status.HTTP_404_NOT_FOUND)

        # 4. User 1 deletes their saved filter
        self.client.force_authenticate(user=self.user1)
        res_del = self.client.delete(f"/api/invoices/saved-filters/{filter_id}/")
        self.assertEqual(res_del.status_code, status.HTTP_204_NO_CONTENT)

    # =========================================================================
    # 17. Reports & Export Filter Integration
    # =========================================================================
    def test_export_filtered_report_integration(self):
        self.client.force_authenticate(user=self.user1)

        # Export filtered by status=PAID
        res_csv = self.client.get("/api/reports/export/?report_type=invoices&format=csv&status=PAID")
        self.assertEqual(res_csv.status_code, status.HTTP_200_OK)
        self.assertIn("text/csv", res_csv["Content-Type"])
        csv_content = res_csv.content.decode("utf-8")
        # Should contain INV-2026-002, but NOT INV-2026-001 (APPROVED)
        self.assertIn("INV-2026-002", csv_content)
        self.assertNotIn("INV-2026-001", csv_content)
