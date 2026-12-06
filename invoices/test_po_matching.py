import time
from decimal import Decimal
from unittest.mock import patch, MagicMock

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import User
from companies.models import Company
from vendors.models import Vendor
from documents.models import InvoiceDocument
from invoices.models import Invoice, InvoiceItem, PurchaseOrder, PurchaseOrderItem, InvoicePOMatch
from invoices.po_service import (
    POMatchingService,
    extract_po_data_from_ocr_text,
    save_or_update_purchase_order,
    get_debug_delay_seconds,
    apply_debug_delay,
)


@override_settings(DEBUG_PROCESSING_DELAY_SECONDS=0)
class PurchaseOrderMatchingEngineTestCase(TestCase):
    """
    Comprehensive tests for the PO-Invoice 3-Way Matching Engine:
      - Clean matching
      - Price differences
      - Quantity excess
      - Tax / Rounding tolerances
      - Missing PO fields without crashing
      - Duplicate invoices under one PO
      - Multi-invoice cumulative billing safeguards
    """

    def setUp(self):
        self.company = Company.objects.create(name="Apex Enterprise", default_currency="USD")
        self.vendor = Vendor.objects.create(company=self.company, name="Global Logistics Corp")

        self.user = User.objects.create_user(
            username="po_tester",
            password="password123",
            role=User.Role.ADMIN,
            company=self.company,
        )

        # Standard clean PO: 10 units @ $50.00 = $500.00 + $50 tax = $550.00
        self.po = PurchaseOrder.objects.create(
            company=self.company,
            po_number="PO-2026-001",
            vendor=self.vendor,
            currency="USD",
            subtotal=Decimal("500.00"),
            tax_amount=Decimal("50.00"),
            total_amount=Decimal("550.00"),
            status=PurchaseOrder.Status.CONFIRMED,
        )
        self.po_item = PurchaseOrderItem.objects.create(
            purchase_order=self.po,
            description="Industrial Steel Bolts 10mm",
            item_code="BOLT-10MM",
            quantity=Decimal("10.00"),
            unit_price=Decimal("50.00"),
            tax_amount=Decimal("50.00"),
        )

        # Matching invoice
        self.invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-2026-901",
            invoice_date="2026-10-01",
            currency="USD",
            subtotal=Decimal("500.00"),
            tax_amount=Decimal("50.00"),
            total_amount=Decimal("550.00"),
            status=Invoice.Status.PENDING_APPROVAL,
        )
        self.inv_item = InvoiceItem.objects.create(
            invoice=self.invoice,
            description="Industrial Steel Bolts 10mm",
            item_code="BOLT-10MM",
            quantity=Decimal("10.00"),
            unit_price=Decimal("50.00"),
            total_price=Decimal("550.00"),
        )

        self.service = POMatchingService(tolerance=Decimal("0.05"))

    def test_clean_match(self):
        """Test clean 3-way match: vendor, currency, line items, and totals agree."""
        match_record = self.service.match_invoice_to_po(self.invoice, self.po, apply_delays=False)

        self.assertEqual(match_record.match_status, InvoicePOMatch.MatchStatus.MATCHED)
        self.assertEqual(len(match_record.discrepancies), 0)
        self.assertTrue(match_record.summary["vendor_matched"])
        self.assertTrue(match_record.summary["currency_matched"])
        self.assertIn("TOTAL_WITHIN_PO_BALANCE", match_record.summary["checks_passed"])
        self.assertIn("SUBTOTAL_MATCHED", match_record.summary["checks_passed"])
        self.assertIn("TAX_AMOUNT_MATCHED", match_record.summary["checks_passed"])

    def test_unit_price_discrepancy(self):
        """Unit price difference between invoice and PO results in MISMATCH."""
        # Invoice charges $60 instead of $50
        self.inv_item.unit_price = Decimal("60.00")
        self.inv_item.total_price = Decimal("660.00")
        self.inv_item.save()
        self.invoice.subtotal = Decimal("600.00")
        self.invoice.total_amount = Decimal("660.00")
        self.invoice.save()

        match_record = self.service.match_invoice_to_po(self.invoice, self.po, apply_delays=False)

        self.assertEqual(match_record.match_status, InvoicePOMatch.MatchStatus.MISMATCH)
        discrepancy_rules = [d["rule"] for d in match_record.discrepancies]
        self.assertIn("UNIT_PRICE_MISMATCH", discrepancy_rules)
        self.assertIn("TOTAL_AMOUNT_MISMATCH", discrepancy_rules)

    def test_excess_quantity_discrepancy(self):
        """Invoiced quantity exceeding PO authorized quantity results in MISMATCH."""
        # PO has 10 units, invoice requests 15
        self.inv_item.quantity = Decimal("15.00")
        self.inv_item.total_price = Decimal("825.00")
        self.inv_item.save()
        self.invoice.subtotal = Decimal("750.00")
        self.invoice.total_amount = Decimal("825.00")
        self.invoice.save()

        match_record = self.service.match_invoice_to_po(self.invoice, self.po, apply_delays=False)

        self.assertEqual(match_record.match_status, InvoicePOMatch.MatchStatus.MISMATCH)
        rules = [d["rule"] for d in match_record.discrepancies]
        self.assertIn("EXCESS_QUANTITY", rules)

    def test_rounding_and_tolerance_checks(self):
        """Variance within configured tolerance matches cleanly; outside tolerance fails."""
        # $0.03 rounding difference on total (within default tolerance of 0.05)
        self.invoice.total_amount = Decimal("550.03")
        self.invoice.save()

        match_record = self.service.match_invoice_to_po(self.invoice, self.po, apply_delays=False)
        self.assertEqual(match_record.match_status, InvoicePOMatch.MatchStatus.MATCHED)

        # $0.20 variance (exceeds tolerance of 0.05)
        self.invoice.total_amount = Decimal("550.20")
        self.invoice.save()

        match_record2 = self.service.match_invoice_to_po(self.invoice, self.po, apply_delays=False)
        self.assertEqual(match_record2.match_status, InvoicePOMatch.MatchStatus.MISMATCH)

    def test_missing_po_fields_handled_gracefully(self):
        """Missing PO subtotal/tax/items does not crash and marks NEEDS_REVIEW without guessing."""
        incomplete_po = PurchaseOrder.objects.create(
            company=self.company,
            po_number="PO-INCOMPLETE-001",
            vendor=None,  # missing vendor
            currency="USD",
            subtotal=Decimal("0.00"),
            tax_amount=Decimal("0.00"),
            total_amount=Decimal("0.00"),  # zero total
        )

        match_record = self.service.match_invoice_to_po(self.invoice, incomplete_po, apply_delays=False)
        self.assertEqual(match_record.match_status, InvoicePOMatch.MatchStatus.NEEDS_REVIEW)
        rules = [d["rule"] for d in match_record.discrepancies]
        self.assertIn("MISSING_PO_VENDOR", rules)
        self.assertIn("MISSING_PO_TOTAL", rules)

    def test_duplicate_invoice_number_under_same_po(self):
        """Prevent or flag duplicate invoice references under the same Purchase Order."""
        # First invoice matched
        self.service.match_invoice_to_po(self.invoice, self.po, apply_delays=False)

        # Second invoice with same invoice number from another vendor branch
        vendor2 = Vendor.objects.create(company=self.company, name="Affiliate Vendor Branch")
        duplicate_inv = Invoice.objects.create(
            company=self.company,
            vendor=vendor2,
            invoice_number="INV-2026-901",  # Duplicate number!
            invoice_date="2026-10-02",
            currency="USD",
            subtotal=Decimal("100.00"),
            total_amount=Decimal("110.00"),
        )

        match_record = self.service.match_invoice_to_po(duplicate_inv, self.po, apply_delays=False)
        self.assertEqual(match_record.match_status, InvoicePOMatch.MatchStatus.MISMATCH)
        rules = [d["rule"] for d in match_record.discrepancies]
        self.assertIn("DUPLICATE_INVOICE_REFERENCE", rules)

    def test_multi_invoice_cumulative_limits_safeguard(self):
        """
        Support multiple invoices against one PO, but safeguard against exceeding
        the total authorized amount across all combined invoices.
        """
        # PO has $550.00 total
        # Invoice 1 bills $300.00 -> Approved & Within limit
        inv1 = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-PARTIAL-1",
            invoice_date="2026-10-01",
            currency="USD",
            subtotal=Decimal("300.00"),
            total_amount=Decimal("300.00"),
            status=Invoice.Status.APPROVED,
        )
        self.service.match_invoice_to_po(inv1, self.po, apply_delays=False)

        # Invoice 2 bills $200.00 -> Total $500 <= $550 -> Clean MATCHED
        inv2 = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-PARTIAL-2",
            invoice_date="2026-10-02",
            currency="USD",
            subtotal=Decimal("200.00"),
            total_amount=Decimal("200.00"),
            status=Invoice.Status.PENDING_APPROVAL,
        )
        match_inv2 = self.service.match_invoice_to_po(inv2, self.po, apply_delays=False)
        self.assertEqual(match_inv2.match_status, InvoicePOMatch.MatchStatus.MATCHED)

        # Invoice 3 bills $100.00 -> Total $300 + $200 + $100 = $600 > $550 -> MISMATCH (Exceeds remaining $50)
        inv3 = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-PARTIAL-3",
            invoice_date="2026-10-03",
            currency="USD",
            subtotal=Decimal("100.00"),
            total_amount=Decimal("100.00"),
            status=Invoice.Status.PENDING_APPROVAL,
        )
        match_inv3 = self.service.match_invoice_to_po(inv3, self.po, apply_delays=False)
        self.assertEqual(match_inv3.match_status, InvoicePOMatch.MatchStatus.MISMATCH)
        rules = [d["rule"] for d in match_inv3.discrepancies]
        self.assertIn("EXCESS_TOTAL_AMOUNT", rules)


@override_settings(DEBUG_PROCESSING_DELAY_SECONDS=0)
class POAssociationAndPermissionsAPITestCase(TestCase):
    """
    Tests for DRF endpoints, company tenant isolation, role-based overrides, and workflow blocking.
    """

    def setUp(self):
        self.client = APIClient()
        self.company_a = Company.objects.create(name="Company Alpha", default_currency="USD")
        self.company_b = Company.objects.create(name="Company Beta", default_currency="USD")

        self.vendor_a = Vendor.objects.create(company=self.company_a, name="Alpha Supplier")
        self.vendor_b = Vendor.objects.create(company=self.company_b, name="Beta Supplier")

        # Users
        self.admin_user = User.objects.create_user(
            username="admin_user",
            password="password123",
            role=User.Role.ADMIN,
            company=self.company_a,
        )
        self.finance_mgr = User.objects.create_user(
            username="finance_mgr",
            password="password123",
            role=User.Role.FINANCE_MANAGER,
            company=self.company_a,
        )
        self.accountant = User.objects.create_user(
            username="accountant_user",
            password="password123",
            role=User.Role.ACCOUNTANT,
            company=self.company_a,
        )
        self.user_b = User.objects.create_user(
            username="user_b",
            password="password123",
            role=User.Role.ADMIN,
            company=self.company_b,
        )

        # Invoices and POs with line items
        self.invoice_a = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor_a,
            invoice_number="INV-AAA-100",
            invoice_date="2026-10-01",
            currency="USD",
            subtotal=Decimal("1000.00"),
            tax_amount=Decimal("100.00"),
            total_amount=Decimal("1100.00"),
            status=Invoice.Status.PENDING_APPROVAL,
        )
        self.inv_a_item = InvoiceItem.objects.create(
            invoice=self.invoice_a,
            description="Alpha Server Unit",
            quantity=Decimal("2.00"),
            unit_price=Decimal("500.00"),
            total_price=Decimal("1000.00"),
        )

        self.po_a = PurchaseOrder.objects.create(
            company=self.company_a,
            po_number="PO-AAA-100",
            vendor=self.vendor_a,
            currency="USD",
            subtotal=Decimal("1000.00"),
            tax_amount=Decimal("100.00"),
            total_amount=Decimal("1100.00"),
        )
        self.po_a_item = PurchaseOrderItem.objects.create(
            purchase_order=self.po_a,
            description="Alpha Server Unit",
            quantity=Decimal("2.00"),
            unit_price=Decimal("500.00"),
        )

        self.po_b = PurchaseOrder.objects.create(
            company=self.company_b,
            po_number="PO-BBB-200",
            vendor=self.vendor_b,
            currency="USD",
            subtotal=Decimal("500.00"),
            tax_amount=Decimal("50.00"),
            total_amount=Decimal("550.00"),
        )

    def test_tenant_isolation_prevents_cross_company_po_association(self):
        """Ensure Company A cannot associate a PO belonging to Company B."""
        self.client.force_authenticate(user=self.admin_user)
        url = f"/api/invoices/{self.invoice_a.id}/po/"

        res = self.client.post(url, {"po_id": self.po_b.id}, format="json")
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn("Cross-company", res.data["detail"] if "detail" in res.data else str(res.data))

    def test_associate_existing_po_success(self):
        """Company A successfully associates their own PO."""
        self.client.force_authenticate(user=self.admin_user)
        url = f"/api/invoices/{self.invoice_a.id}/po/"

        res = self.client.post(url, {"po_id": self.po_a.id}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["po_match"]["match_status"], "MATCHED")
        self.assertEqual(res.data["purchase_order"]["po_number"], self.po_a.po_number)

    def test_approval_blocked_when_po_mismatch_without_override(self):
        """
        Invoice review approval is blocked if PO match status is MISMATCH
        and not overridden.
        """
        # Create mismatching PO ($500 vs invoice $1100)
        mismatch_po = PurchaseOrder.objects.create(
            company=self.company_a,
            po_number="PO-MISMATCH-1",
            vendor=self.vendor_a,
            currency="USD",
            subtotal=Decimal("500.00"),
            tax_amount=Decimal("50.00"),
            total_amount=Decimal("550.00"),
        )
        self.client.force_authenticate(user=self.admin_user)
        # Associate PO
        self.client.post(f"/api/invoices/{self.invoice_a.id}/po/", {"po_id": mismatch_po.id}, format="json")

        # Try to approve without override
        review_url = f"/api/invoices/{self.invoice_a.id}/review/"
        res = self.client.post(review_url, {"action": "APPROVE"}, format="json")

        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Cannot approve invoice with unresolved Purchase Order discrepancies", res.data["error"])

    def test_unauthorized_user_cannot_override_po_discrepancies(self):
        """Accountant role cannot override PO discrepancies."""
        mismatch_po = PurchaseOrder.objects.create(
            company=self.company_a,
            po_number="PO-MISMATCH-2",
            vendor=self.vendor_a,
            currency="USD",
            total_amount=Decimal("500.00"),
        )
        # Link PO
        self.client.force_authenticate(user=self.admin_user)
        self.client.post(f"/api/invoices/{self.invoice_a.id}/po/", {"po_id": mismatch_po.id}, format="json")

        # Authenticate as Accountant and attempt override
        self.client.force_authenticate(user=self.accountant)
        override_url = f"/api/invoices/{self.invoice_a.id}/po/override/"
        res = self.client.post(override_url, {"reason": "Accountant attempting override"}, format="json")

        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn("Only Administrators and Finance Managers", res.data["error"])

    def test_authorized_override_allows_approval_and_logs_audit(self):
        """
        Finance Manager provides override justification, unlocking approval
        and recording the reason, timestamp, and user in audit history.
        """
        mismatch_po = PurchaseOrder.objects.create(
            company=self.company_a,
            po_number="PO-MISMATCH-3",
            vendor=self.vendor_a,
            currency="USD",
            total_amount=Decimal("500.00"),
        )
        self.client.force_authenticate(user=self.admin_user)
        self.client.post(f"/api/invoices/{self.invoice_a.id}/po/", {"po_id": mismatch_po.id}, format="json")

        # Finance Manager overrides
        self.client.force_authenticate(user=self.finance_mgr)
        override_url = f"/api/invoices/{self.invoice_a.id}/po/override/"
        override_res = self.client.post(
            override_url,
            {"reason": "Approved price increase per amendment #4"},
            format="json",
        )
        self.assertEqual(override_res.status_code, status.HTTP_200_OK)
        self.assertTrue(override_res.data["po_match"]["is_overridden"])

        # Approval succeeds now
        review_url = f"/api/invoices/{self.invoice_a.id}/review/"
        approve_res = self.client.post(review_url, {"action": "APPROVE"}, format="json")
        self.assertEqual(approve_res.status_code, status.HTTP_200_OK, getattr(approve_res, "data", None))

        # Verify audit history and status transition
        self.invoice_a.refresh_from_db()
        self.assertEqual(self.invoice_a.status, Invoice.Status.APPROVED)
        history_entry = self.invoice_a.review_history.filter(action="OVERRIDE_PO_DISCREPANCIES").first()
        self.assertIsNotNone(history_entry)
        self.assertEqual(history_entry.reviewed_by, self.finance_mgr)
        self.assertIn("amendment #4", history_entry.notes)


class DebugProcessingDelayTestCase(TestCase):
    """
    Tests confirming the 3-second development delay functionality:
      - Can be enabled or disabled via settings.
      - Defaults to 0 (no delay) in production.
      - Never delays production unnecessarily.
    """

    @override_settings(DEBUG_PROCESSING_DELAY_SECONDS=0)
    def test_production_delay_disabled_by_default(self):
        """In production, delay is 0 and apply_debug_delay executes instantaneously."""
        self.assertEqual(get_debug_delay_seconds(), 0)

        start_time = time.time()
        apply_debug_delay("Test Production Stage")
        duration = time.time() - start_time

        self.assertLess(duration, 0.05, "Production execution must be instantaneous without delays.")

    @override_settings(DEBUG_PROCESSING_DELAY_SECONDS=3)
    def test_development_delay_can_be_enabled(self):
        """In development, DEBUG_PROCESSING_DELAY_SECONDS is read and sleep is triggered."""
        self.assertEqual(get_debug_delay_seconds(), 3)

        with patch("time.sleep") as mock_sleep:
            apply_debug_delay("Test Dev Stage")
            mock_sleep.assert_called_once_with(3)


@override_settings(DEBUG_PROCESSING_DELAY_SECONDS=0)
class POTextExtractionAndSchemaTestCase(TestCase):
    """
    Tests regex/OCR schema parser for Purchase Orders with mocked AI service.
    """

    def setUp(self):
        self.company = Company.objects.create(name="Delta Corp", default_currency="USD")
        self.user = User.objects.create_user(
            username="delta_user", password="password123", company=self.company
        )

    def test_extract_po_from_ocr_text_with_mock_ai(self):
        """Parses PO headers and line items from OCR text using mocked Gemini response."""
        mock_json_response = """{
            "po_number": "PO-2026-9921",
            "po_date": "2026-10-10",
            "currency": "USD",
            "vendor": {
                "name": "Acme Heavy Industries"
            },
            "subtotal": "2700.00",
            "tax_amount": "270.00",
            "total_amount": "2970.00",
            "line_items": [
                {
                    "description": "Heavy Duty Hydraulic Pump 5000 PSI",
                    "quantity": "2",
                    "unit_price": "1200.00",
                    "total_price": "2400.00"
                },
                {
                    "description": "Flexible Pressure Hose 10ft",
                    "quantity": "4",
                    "unit_price": "75.00",
                    "total_price": "300.00"
                }
            ]
        }"""

        mock_response = MagicMock()
        mock_response.text = mock_json_response

        with patch("documents.services.ai_service.gemini_ai_service.client.models.generate_content", return_value=mock_response):
            extracted = extract_po_data_from_ocr_text("PURCHASE ORDER\nVendor: Acme Heavy Industries\nPO Number: PO-2026-9921")
            self.assertEqual(extracted.po_number, "PO-2026-9921")
            self.assertEqual(extracted.vendor.name, "Acme Heavy Industries")
            self.assertEqual(extracted.total_amount, "2970.00")
            self.assertEqual(extracted.subtotal, "2700.00")
            self.assertEqual(len(extracted.line_items), 2)

        po = save_or_update_purchase_order(
            company=self.company,
            po_data=extracted,
            user=self.user,
        )

        self.assertEqual(po.po_number, "PO-2026-9921")
        self.assertEqual(po.total_amount, Decimal("2970.00"))
        self.assertEqual(po.items.count(), 2)

    def test_extract_po_fallback_when_ai_offline(self):
        """When AI service raises an exception, regex heuristic extracts headers gracefully."""
        raw_ocr = "PURCHASE ORDER\nVendor: Northwind Traders\nPO Number: PO-FALLBACK-77\nTotal: $1,450.00\nSubtotal: $1,300.00"
        with patch("documents.services.ai_service.gemini_ai_service.client.models.generate_content", side_effect=Exception("API unavailable")):
            extracted = extract_po_data_from_ocr_text(raw_ocr)
            self.assertEqual(extracted.po_number, "PO-FALLBACK-77")
            self.assertEqual(extracted.vendor.name, "Northwind Traders")
            self.assertEqual(extracted.total_amount, "1450.00")
            self.assertEqual(extracted.subtotal, "1300.00")

    def test_extract_po_from_sample_inr_ocr_text(self):
        """
        Verify robust extraction from real-world INR Purchase Order OCR text
        even when AI API throws 503 UNAVAILABLE.
        """
        sample_ocr = """
PURCHASE ORDER
PO Number
PO-2026-1042
PO Date
14 October 2026
Delivery Date
21 October 2026
Payment Terms
Net 30 days
Vendor
NOVA OFFICE SUPPLIES
42 Commerce Road, Ahmedabad, Gujarat 380015, India
Currency
INR (■)
Line Items
#
Item Description
Code
Qty
Unit Price
Total
1
Ergonomic Office Chair
OFF-101
10
■4,500.00
■45,000.00
2
Wireless Keyboard and Mouse Combo
OFF-205
15
■1,200.00
■18,000.00
3
27-inch IPS Monitor
OFF-310
5
■12,500.00
■62,500.00
Subtotal
■125,500.00
CGST (9%)
■11,295.00
SGST (9%)
■11,295.00
PO Total
■148,090.00
"""
        with patch("documents.services.ai_service.gemini_ai_service.client.models.generate_content", side_effect=Exception("503 UNAVAILABLE")):
            extracted = extract_po_data_from_ocr_text(sample_ocr)
            self.assertEqual(extracted.po_number, "PO-2026-1042")
            self.assertEqual(extracted.vendor.name, "NOVA OFFICE SUPPLIES")
            self.assertEqual(extracted.currency, "INR")
            self.assertIn(extracted.subtotal, ("125500.00", "125,500.00"))
            self.assertIn(extracted.tax_amount, ("22590.00", "22,590.00"))
            self.assertIn(extracted.total_amount, ("148090.00", "148,090.00"))
            self.assertEqual(len(extracted.line_items), 3)

        po = save_or_update_purchase_order(
            company=self.company,
            po_data=extracted,
            user=self.user,
        )
        self.assertEqual(po.currency, "INR")
        self.assertEqual(po.subtotal, Decimal("125500.00"))
        self.assertEqual(po.tax_amount, Decimal("22590.00"))
        self.assertEqual(po.total_amount, Decimal("148090.00"))
        self.assertEqual(po.items.count(), 3)

    def test_empty_ocr_text_raises_value_error(self):
        """Empty OCR text raises ValueError without corrupting records."""
        with self.assertRaises(ValueError):
            extract_po_data_from_ocr_text("")


@override_settings(DEBUG_PROCESSING_DELAY_SECONDS=0)
class SafeReconciliationRulesTestCase(TestCase):
    """
    Automated test cases covering specific safe reconciliation rules:
      - Correctly extracted INR PO and invoice with matching totals
      - Missing PO total results in NEEDS_REVIEW (not OVER BUDGET)
      - Missing PO currency
      - USD versus INR currency mismatch (no cross-currency monetary comparison)
      - Previously invoiced amounts and remaining balance without double-counting
      - Tenant isolation at the service level
    """

    def setUp(self):
        self.company = Company.objects.create(name="Nova Global Corp", default_currency="INR")
        self.other_company = Company.objects.create(name="Foreign Enterprise", default_currency="USD")

        self.vendor = Vendor.objects.create(company=self.company, name="NOVA OFFICE SUPPLIES")
        self.service = POMatchingService(tolerance=Decimal("0.05"))

        # Create INR Invoice
        self.inr_invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-2026-0871",
            invoice_date="2026-10-14",
            currency="INR",
            subtotal=Decimal("125500.00"),
            tax_amount=Decimal("22590.00"),
            total_amount=Decimal("148090.00"),
            status=Invoice.Status.PENDING_APPROVAL,
        )
        InvoiceItem.objects.create(
            invoice=self.inr_invoice,
            description="Ergonomic Office Chair",
            item_code="OFF-101",
            quantity=Decimal("10.00"),
            unit_price=Decimal("4500.00"),
            total_price=Decimal("45000.00"),
        )
        InvoiceItem.objects.create(
            invoice=self.inr_invoice,
            description="Wireless Keyboard and Mouse Combo",
            item_code="OFF-205",
            quantity=Decimal("15.00"),
            unit_price=Decimal("1200.00"),
            total_price=Decimal("18000.00"),
        )
        InvoiceItem.objects.create(
            invoice=self.inr_invoice,
            description="27-inch IPS Monitor",
            item_code="OFF-310",
            quantity=Decimal("5.00"),
            unit_price=Decimal("12500.00"),
            total_price=Decimal("62500.00"),
        )

        # Create matching INR PO
        self.inr_po = PurchaseOrder.objects.create(
            company=self.company,
            po_number="PO-2026-1042",
            vendor=self.vendor,
            currency="INR",
            subtotal=Decimal("125500.00"),
            tax_amount=Decimal("22590.00"),
            total_amount=Decimal("148090.00"),
            status=PurchaseOrder.Status.CONFIRMED,
        )
        PurchaseOrderItem.objects.create(
            purchase_order=self.inr_po,
            description="Ergonomic Office Chair",
            item_code="OFF-101",
            quantity=Decimal("10.00"),
            unit_price=Decimal("4500.00"),
        )
        PurchaseOrderItem.objects.create(
            purchase_order=self.inr_po,
            description="Wireless Keyboard and Mouse Combo",
            item_code="OFF-205",
            quantity=Decimal("15.00"),
            unit_price=Decimal("1200.00"),
        )
        PurchaseOrderItem.objects.create(
            purchase_order=self.inr_po,
            description="27-inch IPS Monitor",
            item_code="OFF-310",
            quantity=Decimal("5.00"),
            unit_price=Decimal("12500.00"),
        )

    def test_inr_po_and_invoice_matching(self):
        """Correctly extracted INR PO and invoice with matching totals matches cleanly."""
        match = self.service.match_invoice_to_po(self.inr_invoice, self.inr_po, apply_delays=False)
        self.assertEqual(match.match_status, InvoicePOMatch.MatchStatus.MATCHED)
        self.assertEqual(len(match.discrepancies), 0)
        self.assertTrue(match.summary["vendor_matched"])
        self.assertTrue(match.summary["currency_matched"])
        self.assertIn("TOTAL_WITHIN_PO_BALANCE", match.summary["checks_passed"])
        self.assertIn("TOTAL_AMOUNT_MATCHED", match.summary["checks_passed"])
        self.assertIn("SUBTOTAL_MATCHED", match.summary["checks_passed"])
        self.assertIn("TAX_AMOUNT_MATCHED", match.summary["checks_passed"])

    def test_missing_po_total_is_needs_review_not_over_budget(self):
        """A missing or unverified PO total must result in NEEDS_REVIEW, never OVER BUDGET."""
        self.inr_po.total_amount = None
        self.inr_po.subtotal = None
        self.inr_po.tax_amount = None
        self.inr_po.save()

        match = self.service.match_invoice_to_po(self.inr_invoice, self.inr_po, apply_delays=False)
        self.assertEqual(match.match_status, InvoicePOMatch.MatchStatus.NEEDS_REVIEW)

        rules = [d["rule"] for d in match.discrepancies]
        self.assertIn("MISSING_PO_TOTAL", rules)
        self.assertNotIn("EXCESS_TOTAL_AMOUNT", rules)
        self.assertEqual(match.summary["po_remaining_authorized"], "UNKNOWN")

    def test_missing_currency_flags_needs_review(self):
        """Missing PO currency flags MISSING_PO_CURRENCY and marks NEEDS_REVIEW."""
        self.inr_po.currency = None
        self.inr_po.save()

        match = self.service.match_invoice_to_po(self.inr_invoice, self.inr_po, apply_delays=False)
        self.assertEqual(match.match_status, InvoicePOMatch.MatchStatus.NEEDS_REVIEW)
        rules = [d["rule"] for d in match.discrepancies]
        self.assertIn("MISSING_PO_CURRENCY", rules)

    def test_usd_versus_inr_currency_mismatch(self):
        """
        Never compare monetary amounts in different currencies as equivalent.
        A USD PO vs INR invoice must report CURRENCY_MISMATCH without false budget checks.
        """
        usd_po = PurchaseOrder.objects.create(
            company=self.company,
            po_number="PO-USD-9999",
            vendor=self.vendor,
            currency="USD",
            subtotal=Decimal("125500.00"),
            tax_amount=Decimal("22590.00"),
            total_amount=Decimal("148090.00"),
        )
        match = self.service.match_invoice_to_po(self.inr_invoice, usd_po, apply_delays=False)
        self.assertEqual(match.match_status, InvoicePOMatch.MatchStatus.MISMATCH)

        rules = [d["rule"] for d in match.discrepancies]
        self.assertIn("CURRENCY_MISMATCH", rules)
        self.assertIn("CROSS_CURRENCY_FINANCIAL_CHECK_SKIPPED", rules)
        self.assertTrue(match.summary["currencies_differ"])
        self.assertNotIn("TOTAL_AMOUNT_MATCHED", match.summary["checks_passed"])

    def test_previously_invoiced_amount_and_remaining_balance(self):
        """
        Calculate PO remaining balance as authorized total minus previously invoiced amounts.
        Ensure current invoice is not subtracted twice and rejected invoices are ignored.
        """
        # PO total is 148,090.00
        # Create previously approved invoice for 48,090.00
        prev_inv = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-PREV-001",
            invoice_date="2026-10-01",
            currency="INR",
            subtotal=Decimal("40000.00"),
            tax_amount=Decimal("8090.00"),
            total_amount=Decimal("48090.00"),
            status=Invoice.Status.APPROVED,
        )
        InvoicePOMatch.objects.create(
            invoice=prev_inv,
            purchase_order=self.inr_po,
            match_status=InvoicePOMatch.MatchStatus.MATCHED,
        )

        # Create rejected invoice for 20,000.00 (should NOT be counted against balance)
        rejected_inv = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-REJ-002",
            invoice_date="2026-10-05",
            currency="INR",
            subtotal=Decimal("18000.00"),
            tax_amount=Decimal("2000.00"),
            total_amount=Decimal("20000.00"),
            status=Invoice.Status.REJECTED,
        )
        InvoicePOMatch.objects.create(
            invoice=rejected_inv,
            purchase_order=self.inr_po,
            match_status=InvoicePOMatch.MatchStatus.MISMATCH,
        )

        # Remaining balance for a new invoice should be 148,090 - 48,090 = 100,000.00
        rem_balance = self.inr_po.get_remaining_amount(exclude_invoice_id=self.inr_invoice.id)
        self.assertEqual(rem_balance, Decimal("100000.00"))

        # Current invoice for 148,090 exceeds remaining 100,000.00 -> EXCESS_TOTAL_AMOUNT
        match = self.service.match_invoice_to_po(self.inr_invoice, self.inr_po, apply_delays=False)
        self.assertEqual(match.match_status, InvoicePOMatch.MatchStatus.MISMATCH)
        rules = [d["rule"] for d in match.discrepancies]
        self.assertIn("EXCESS_TOTAL_AMOUNT", rules)
        self.assertEqual(match.summary["po_remaining_authorized"], "100000.00")
        self.assertEqual(match.summary["previously_billed_total"], "48090.00")

    def test_tenant_isolation_in_service(self):
        """Cross-company matching evaluation must raise ValueError immediately."""
        foreign_po = PurchaseOrder.objects.create(
            company=self.other_company,
            po_number="PO-FOREIGN-01",
            currency="INR",
            total_amount=Decimal("148090.00"),
        )
        with self.assertRaises(ValueError) as ctx:
            self.service.match_invoice_to_po(self.inr_invoice, foreign_po, apply_delays=False)
        self.assertIn("Security mismatch", str(ctx.exception))

