"""
Comprehensive test suite for the Tax Extraction, Calculation, Storage, Validation, and PO Matching Engine.
Covers:
1. CGST + SGST (combined GST for same base).
2. IGST-only invoices.
3. Generic GST without duplicate CGST/SGST addition.
4. VAT invoices.
5. Multiple tax rates across line items.
6. Tax-inclusive invoices.
7. Tax-exclusive invoices.
8. Tax-exempt and zero-rated items.
9. Discounts and taxable bases.
10. Missing or ambiguous tax data triggers NEEDS_REVIEW.
11. Printed tax values differing from recalculated values beyond tolerance.
12. Persistence of InvoiceTaxLine, API responses, and PO matching.
"""

from decimal import Decimal
from unittest.mock import patch

from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import User
from companies.models import Company
from vendors.models import Vendor
from invoices.models import (
    Invoice,
    InvoiceItem,
    InvoiceTaxLine,
    PurchaseOrder,
    PurchaseOrderItem,
    InvoicePOMatch,
)
from invoices.views import recompute_invoice_totals
from invoices.tax_service import (
    TaxCalculationEngine,
    TaxComponentData,
    extract_tax_components_from_text,
    tax_calculation_engine,
)
from invoices.invoice_validator import InvoiceValidator, validate_invoice
from invoices.invoice_saver import InvoiceSaver
from invoices.po_service import POMatchingService
from invoices.schemas import (
    InvoiceExtractionSchema,
    FinancialTotalsExtraction,
    LineItemExtraction,
    TaxComponentExtraction,
    VendorExtraction,
)


@override_settings(DEBUG_PROCESSING_DELAY_SECONDS=0)
class TaxEngineArithmeticTestCase(TestCase):
    """Unit tests for precision arithmetic and tax rules using Python Decimal."""

    def test_cgst_plus_sgst_combined_gst(self):
        """
        Rule 1: CGST (9%) + SGST (9%) = combined GST (18%) on the same taxable base.
        Base: 125,500.00 -> CGST: 11,295.00, SGST: 11,295.00 -> Total Tax: 22,590.00.
        """
        subtotal = Decimal("125500.00")
        components = [
            TaxComponentData(
                tax_type="CGST",
                name="Central GST",
                tax_rate=Decimal("9.00"),
                taxable_amount=subtotal,
                tax_amount=Decimal("11295.00"),
            ),
            TaxComponentData(
                tax_type="SGST",
                name="State GST",
                tax_rate=Decimal("9.00"),
                taxable_amount=subtotal,
                tax_amount=Decimal("11295.00"),
            ),
        ]
        result = TaxCalculationEngine.analyze_taxes(
            subtotal=subtotal,
            components=components,
            printed_tax_amount=Decimal("22590.00"),
            printed_total_amount=Decimal("148090.00"),
            is_inclusive=False,
        )

        self.assertEqual(result.calculated_tax_total, Decimal("22590.00"))
        self.assertEqual(result.expected_grand_total, Decimal("148090.00"))
        self.assertTrue(result.is_tax_match)
        self.assertTrue(result.is_grand_total_match)
        self.assertEqual(len(result.anomalies), 0)

    def test_igst_only_interstate_transaction(self):
        """
        Rule 2: IGST (18%) on inter-state transaction.
        Must not charge CGST/SGST when IGST is present.
        """
        subtotal = Decimal("50000.00")
        components = [
            TaxComponentData(
                tax_type="IGST",
                name="Integrated GST",
                tax_rate=Decimal("18.00"),
                taxable_amount=subtotal,
                tax_amount=Decimal("9000.00"),
            )
        ]
        result = TaxCalculationEngine.analyze_taxes(
            subtotal=subtotal,
            components=components,
            printed_tax_amount=Decimal("9000.00"),
            printed_total_amount=Decimal("59000.00"),
            is_inclusive=False,
        )

        self.assertEqual(result.calculated_tax_total, Decimal("9000.00"))
        self.assertEqual(result.expected_grand_total, Decimal("59000.00"))
        self.assertTrue(result.is_tax_match)
        self.assertFalse(any(a["code"] == "DUAL_GST_STRUCTURE_CONFLICT" for a in result.anomalies))

    def test_igst_conflict_with_cgst_sgst_flagged(self):
        """
        If an invoice attempts to charge both IGST and CGST+SGST on the same supply,
        it should be flagged as DUAL_GST_STRUCTURE_CONFLICT.
        """
        subtotal = Decimal("50000.00")
        components = [
            TaxComponentData(tax_type="IGST", tax_rate=Decimal("18.00"), tax_amount=Decimal("9000.00")),
            TaxComponentData(tax_type="CGST", tax_rate=Decimal("9.00"), tax_amount=Decimal("4500.00")),
            TaxComponentData(tax_type="SGST", tax_rate=Decimal("9.00"), tax_amount=Decimal("4500.00")),
        ]
        result = TaxCalculationEngine.analyze_taxes(
            subtotal=subtotal,
            components=components,
            printed_tax_amount=Decimal("18000.00"),
            printed_total_amount=Decimal("68000.00"),
            is_inclusive=False,
        )
        self.assertTrue(any(a["code"] == "DUAL_GST_STRUCTURE_CONFLICT" for a in result.anomalies))

    def test_generic_gst_deduplicated_when_cgst_sgst_present(self):
        """
        Rule 3: Generic GST must not be added again if its amount already represents
        the sum of CGST and SGST.
        """
        subtotal = Decimal("10000.00")
        components = [
            TaxComponentData(tax_type="CGST", tax_rate=Decimal("9.00"), tax_amount=Decimal("900.00")),
            TaxComponentData(tax_type="SGST", tax_rate=Decimal("9.00"), tax_amount=Decimal("900.00")),
            # Redundant summary row in OCR/AI:
            TaxComponentData(tax_type="GST", name="Total GST", tax_rate=Decimal("18.00"), tax_amount=Decimal("1800.00")),
        ]
        result = TaxCalculationEngine.analyze_taxes(
            subtotal=subtotal,
            components=components,
            printed_tax_amount=Decimal("1800.00"),
            printed_total_amount=Decimal("11800.00"),
            is_inclusive=False,
        )
        # Total tax should be 1800, NOT 3600
        self.assertEqual(result.calculated_tax_total, Decimal("1800.00"))
        self.assertEqual(result.expected_grand_total, Decimal("11800.00"))
        self.assertTrue(result.is_tax_match)

    def test_vat_handled_as_distinct_tax_system(self):
        """
        Rule 4: VAT is handled as distinct tax system and must not be added on top of GST automatically.
        """
        subtotal = Decimal("2500.00")
        components = [
            TaxComponentData(
                tax_type="VAT",
                name="Value Added Tax",
                tax_rate=Decimal("20.00"),
                taxable_amount=subtotal,
                tax_amount=Decimal("500.00"),
            )
        ]
        result = TaxCalculationEngine.analyze_taxes(
            subtotal=subtotal,
            components=components,
            printed_tax_amount=Decimal("500.00"),
            printed_total_amount=Decimal("3000.00"),
            is_inclusive=False,
        )
        self.assertEqual(result.calculated_tax_total, Decimal("500.00"))
        self.assertEqual(result.expected_grand_total, Decimal("3000.00"))
        self.assertTrue(result.is_tax_match)

    def test_vat_and_gst_mixed_system_anomaly(self):
        """Mixed VAT and GST without explanation should be flagged as MIXED_TAX_SYSTEM."""
        subtotal = Decimal("2500.00")
        components = [
            TaxComponentData(tax_type="VAT", tax_amount=Decimal("500.00")),
            TaxComponentData(tax_type="GST", tax_amount=Decimal("450.00")),
        ]
        result = TaxCalculationEngine.analyze_taxes(
            subtotal=subtotal,
            components=components,
            printed_tax_amount=Decimal("950.00"),
            printed_total_amount=Decimal("3450.00"),
        )
        self.assertTrue(any(a["code"] == "MIXED_TAX_SYSTEM" for a in result.anomalies))

    def test_multiple_tax_rates_across_line_items(self):
        """
        Rule 5: Multiple line items with different tax rates.
        Item 1: 10 @ 100 = 1,000 @ 5% = 50.00
        Item 2: 5 @ 200 = 1,000 @ 18% = 180.00
        Total subtotal: 2,000.00, Total tax: 230.00, Grand Total: 2,230.00
        """
        items = [
            {"description": "Item 5%", "quantity": Decimal("10.00"), "unit_price": Decimal("100.00"), "tax_rate": Decimal("5.00"), "tax_amount": Decimal("50.00")},
            {"description": "Item 18%", "quantity": Decimal("5.00"), "unit_price": Decimal("200.00"), "tax_rate": Decimal("18.00"), "tax_amount": Decimal("180.00")},
        ]
        result = TaxCalculationEngine.analyze_taxes(
            subtotal=Decimal("2000.00"),
            line_items=items,
            printed_tax_amount=Decimal("230.00"),
            printed_total_amount=Decimal("2230.00"),
            is_inclusive=False,
        )
        self.assertEqual(result.calculated_tax_total, Decimal("230.00"))
        self.assertEqual(result.expected_grand_total, Decimal("2230.00"))
        self.assertTrue(result.is_tax_match)

    def test_tax_inclusive_invoice_back_derivation(self):
        """
        Rule 6: Tax-inclusive invoices.
        An invoice where total includes tax.
        Gross price: 118.00 with 18% tax.
        Base = 118 / (1 + 0.18) = 100.00. Tax = 18.00.
        Invoice total must remain 118.00 (not 118 + 18 = 136).
        """
        items = [
            {"description": "Inclusive Service", "quantity": Decimal("1.00"), "unit_price": Decimal("118.00"), "tax_rate": Decimal("18.00")},
        ]
        result = TaxCalculationEngine.analyze_taxes(
            subtotal=Decimal("100.00"),
            line_items=items,
            printed_tax_amount=Decimal("18.00"),
            printed_total_amount=Decimal("118.00"),
            is_inclusive=True,
        )
        self.assertEqual(result.calculated_tax_total, Decimal("18.00"))
        self.assertEqual(result.expected_grand_total, Decimal("118.00"))
        self.assertTrue(result.is_grand_total_match)
        self.assertTrue(result.is_tax_inclusive)

    def test_tax_exempt_and_zero_rated_items(self):
        """
        Rule 7: Tax-exempt and zero-rated items (0% tax rate).
        No tax added, no anomaly generated.
        """
        items = [
            {"description": "Fresh Vegetables (Exempt)", "quantity": Decimal("50.00"), "unit_price": Decimal("20.00"), "tax_rate": Decimal("0.00"), "tax_amount": Decimal("0.00")},
        ]
        result = TaxCalculationEngine.analyze_taxes(
            subtotal=Decimal("1000.00"),
            line_items=items,
            printed_tax_amount=Decimal("0.00"),
            printed_total_amount=Decimal("1000.00"),
            is_inclusive=False,
        )
        self.assertEqual(result.calculated_tax_total, Decimal("0.00"))
        self.assertEqual(result.expected_grand_total, Decimal("1000.00"))
        self.assertTrue(result.is_tax_match)
        self.assertEqual(len(result.anomalies), 0)

    def test_discounts_and_taxable_bases(self):
        """
        Rule 8: Subtotal 1000, discount 100 -> net base 900.
        Tax 10% = 90.00.
        Grand Total: 1000 - 100 + 90 = 990.00.
        """
        subtotal = Decimal("1000.00")
        discount = Decimal("100.00")
        components = [
            TaxComponentData(tax_type="GST", tax_rate=Decimal("10.00"), taxable_amount=Decimal("900.00"), tax_amount=Decimal("90.00")),
        ]
        result = TaxCalculationEngine.analyze_taxes(
            subtotal=subtotal,
            discount_amount=discount,
            components=components,
            printed_tax_amount=Decimal("90.00"),
            printed_total_amount=Decimal("990.00"),
            is_inclusive=False,
        )
        self.assertEqual(result.calculated_tax_total, Decimal("90.00"))
        self.assertEqual(result.expected_grand_total, Decimal("990.00"))
        self.assertTrue(result.is_grand_total_match)

    def test_missing_or_ambiguous_tax_data_triggers_needs_review(self):
        """
        Rule 9: If tax data is ambiguous or rate is missing when tax amount is present,
        it should flag TAX_RATE_MISSING or TAX_MISMATCH and report NEEDS_REVIEW.
        """
        subtotal = Decimal("1000.00")
        # Printed tax is 150.00, but no rate or breakdown provided
        result = TaxCalculationEngine.analyze_taxes(
            subtotal=subtotal,
            components=[],
            line_items=[{"description": "Item A", "quantity": Decimal("1"), "unit_price": Decimal("1000")}],
            printed_tax_amount=Decimal("150.00"),
            printed_total_amount=Decimal("1150.00"),
        )
        # Stated tax is present, but no tax rate or breakdown provided
        self.assertFalse(result.is_tax_match)
        self.assertTrue(any(a["code"] in ("AMBIGUOUS_TAX_RATE", "TAX_AMOUNT_MISMATCH") for a in result.anomalies))
        self.assertEqual(result.status, "NEEDS_REVIEW")

    def test_printed_tax_differs_from_recalculated_beyond_tolerance(self):
        """
        Rule 10: Discrepancies beyond 0.05 are flagged, but printed total is never overwritten.
        """
        subtotal = Decimal("1000.00")
        components = [
            # 18% of 1000 is 180.00, but printed is 200.00 (diff 20.00 > 0.05)
            TaxComponentData(tax_type="GST", tax_rate=Decimal("18.00"), taxable_amount=subtotal, tax_amount=Decimal("200.00")),
        ]
        result = TaxCalculationEngine.analyze_taxes(
            subtotal=subtotal,
            components=components,
            printed_tax_amount=Decimal("200.00"),
            printed_total_amount=Decimal("1200.00"),
        )
        self.assertFalse(result.is_tax_match)
        self.assertTrue(any(a["code"] == "TAX_COMPONENT_RATE_MISMATCH" for a in result.anomalies))
        # Expected total according to arithmetic is 1180.00, but printed is 1200.00
        self.assertEqual(result.expected_grand_total, Decimal("1180.00"))

    def test_regex_ocr_fallback_extractor(self):
        """
        Rule 11: OCR regex fallback correctly extracts CGST and SGST lines.
        """
        text = """
        INVOICE #INV-2026-0871
        Subtotal: ₹ 125,500.00
        CGST (9%): ₹ 11,295.00
        SGST (9%): ₹ 11,295.00
        Total: ₹ 148,090.00
        """
        components = extract_tax_components_from_text(text)
        self.assertEqual(len(components), 2)
        types = [c.tax_type for c in components]
        self.assertIn("CGST", types)
        self.assertIn("SGST", types)
        cgst = next(c for c in components if c.tax_type == "CGST")
        self.assertEqual(cgst.tax_rate, Decimal("9.00"))
        self.assertEqual(cgst.tax_amount, Decimal("11295.00"))


@override_settings(DEBUG_PROCESSING_DELAY_SECONDS=0)
class TaxPersistenceAndAPITestCase(TestCase):
    """Integration tests verifying persistence of InvoiceTaxLine, validation, and API serialization."""

    def setUp(self):
        self.client = APIClient()
        self.company = Company.objects.create(name="Tech Sol Ltd", default_currency="INR")
        self.vendor = Vendor.objects.create(company=self.company, name="Nova Supplies")
        self.user = User.objects.create_user(
            username="tax_admin",
            password="password123",
            role=User.Role.ADMIN,
            company=self.company,
        )
        self.client.force_authenticate(user=self.user)

    def test_invoicetaxline_persistence_and_retrieval(self):
        """Verify multiple tax components persist in the database and serialize properly."""
        invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-GST-101",
            invoice_date="2026-10-15",
            currency="INR",
            subtotal=Decimal("125500.00"),
            tax_amount=Decimal("22590.00"),
            total_amount=Decimal("148090.00"),
            status=Invoice.Status.DRAFT,
            is_tax_inclusive=False,
        )
        InvoiceTaxLine.objects.create(
            invoice=invoice,
            tax_type="CGST",
            name="CGST (9%)",
            tax_rate=Decimal("9.00"),
            taxable_amount=Decimal("125500.00"),
            tax_amount=Decimal("11295.00"),
            calculated_amount=Decimal("11295.00"),
            source="AI_EXTRACTED",
        )
        InvoiceTaxLine.objects.create(
            invoice=invoice,
            tax_type="SGST",
            name="SGST (9%)",
            tax_rate=Decimal("9.00"),
            taxable_amount=Decimal("125500.00"),
            tax_amount=Decimal("11295.00"),
            calculated_amount=Decimal("11295.00"),
            source="AI_EXTRACTED",
        )

        res = self.client.get(f"/api/invoices/{invoice.id}/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.json()

        self.assertFalse(data["is_tax_inclusive"])
        self.assertEqual(len(data["tax_lines"]), 2)
        tax_types = [t["tax_type"] for t in data["tax_lines"]]
        self.assertIn("CGST", tax_types)
        self.assertIn("SGST", tax_types)

        # Verify AI Analysis structure includes tax breakdown
        self.assertIn("ai_analysis", data)
        ai_analysis = data["ai_analysis"]
        self.assertIn("tax_lines", ai_analysis)
        self.assertEqual(len(ai_analysis["tax_lines"]), 2)

    def test_invoice_correction_recalculates_and_persists_tax(self):
        """Verify correcting line items recomputes tax and saves updated values."""
        invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-CORR-1",
            invoice_date="2026-10-15",
            currency="INR",
            subtotal=Decimal("1000.00"),
            tax_amount=Decimal("180.00"),
            total_amount=Decimal("1180.00"),
            status=Invoice.Status.DRAFT,
        )
        item = InvoiceItem.objects.create(
            invoice=invoice,
            description="Consulting",
            quantity=Decimal("1.00"),
            unit_price=Decimal("1000.00"),
            tax_rate=Decimal("18.00"),
            tax_amount=Decimal("180.00"),
            total_price=Decimal("1180.00"),
        )

        # Update line item tax rate to 12%
        payload = {
            "invoice_number": "INV-CORR-1",
            "invoice_date": "2026-10-15",
            "vendor_id": self.vendor.id,
            "items": [
                {
                    "id": item.id,
                    "description": "Consulting",
                    "quantity": "1.00",
                    "unit_price": "1000.00",
                    "tax_rate": "12.00",
                }
            ],
        }

        res = self.client.post(f"/api/invoices/{invoice.id}/correct/", payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        invoice.refresh_from_db()
        self.assertEqual(invoice.subtotal, Decimal("1000.00"))
        self.assertEqual(invoice.tax_amount, Decimal("120.00"))
        self.assertEqual(invoice.total_amount, Decimal("1120.00"))


@override_settings(DEBUG_PROCESSING_DELAY_SECONDS=0)
class POMatchingWithTaxTestCase(TestCase):
    """Tests for Purchase Order reconciliation with tax logic."""

    def setUp(self):
        self.company = Company.objects.create(name="Apex Enterprise", default_currency="INR")
        self.vendor = Vendor.objects.create(company=self.company, name="Nova Supplies")
        self.user = User.objects.create_user(
            username="po_tax_tester",
            password="password123",
            role=User.Role.ADMIN,
            company=self.company,
        )

    def test_po_with_matching_tax_breakdown(self):
        """PO and Invoice both have matching subtotal and tax amounts."""
        po = PurchaseOrder.objects.create(
            company=self.company,
            vendor=self.vendor,
            po_number="PO-2026-9021",
            currency="INR",
            subtotal=Decimal("125500.00"),
            tax_amount=Decimal("22590.00"),
            total_amount=Decimal("148090.00"),
            status=PurchaseOrder.Status.CONFIRMED,
        )
        PurchaseOrderItem.objects.create(
            purchase_order=po,
            description="Office Furniture",
            quantity=Decimal("10.00"),
            unit_price=Decimal("12550.00"),
            total_price=Decimal("125500.00"),
        )

        invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-2026-0871",
            invoice_date="2026-10-15",
            currency="INR",
            subtotal=Decimal("125500.00"),
            tax_amount=Decimal("22590.00"),
            total_amount=Decimal("148090.00"),
            status=Invoice.Status.PENDING_APPROVAL,
        )
        InvoiceItem.objects.create(
            invoice=invoice,
            description="Office Furniture",
            quantity=Decimal("10.00"),
            unit_price=Decimal("12550.00"),
            tax_rate=Decimal("18.00"),
            tax_amount=Decimal("22590.00"),
            total_price=Decimal("148090.00"),
        )
        InvoiceTaxLine.objects.create(
            invoice=invoice,
            tax_type="CGST",
            tax_rate=Decimal("9.00"),
            tax_amount=Decimal("11295.00"),
        )
        InvoiceTaxLine.objects.create(
            invoice=invoice,
            tax_type="SGST",
            tax_rate=Decimal("9.00"),
            tax_amount=Decimal("11295.00"),
        )

        service = POMatchingService(tolerance=Decimal("0.05"))
        po_match = service.match_invoice_to_po(invoice, po, apply_delays=False)
        self.assertEqual(po_match.match_status, InvoicePOMatch.MatchStatus.MATCHED)
        self.assertFalse(any("TAX_DISCREPANCY" in str(d) for d in po_match.discrepancies))

    def test_po_without_tax_does_not_assume_zero_tax_invoice(self):
        """
        Rule: Compare tax information only when the PO provides relevant tax details.
        A PO without tax values (tax_amount=0/None) must NOT be treated as a zero-tax invoice requirement.
        """
        po = PurchaseOrder.objects.create(
            company=self.company,
            vendor=self.vendor,
            po_number="PO-NO-TAX-01",
            currency="INR",
            subtotal=Decimal("1000.00"),
            tax_amount=Decimal("0.00"),
            total_amount=Decimal("1000.00"),
            status=PurchaseOrder.Status.CONFIRMED,
        )
        PurchaseOrderItem.objects.create(
            purchase_order=po,
            description="Software License",
            quantity=Decimal("1.00"),
            unit_price=Decimal("1000.00"),
            total_price=Decimal("1000.00"),
        )

        # Invoice has 18% tax on top of subtotal
        invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-TAX-99",
            invoice_date="2026-10-15",
            currency="INR",
            subtotal=Decimal("1000.00"),
            tax_amount=Decimal("180.00"),
            total_amount=Decimal("1180.00"),
            status=Invoice.Status.PENDING_APPROVAL,
        )
        InvoiceItem.objects.create(
            invoice=invoice,
            description="Software License",
            quantity=Decimal("1.00"),
            unit_price=Decimal("1000.00"),
            tax_rate=Decimal("18.00"),
            tax_amount=Decimal("180.00"),
            total_price=Decimal("1180.00"),
        )

        service = POMatchingService(tolerance=Decimal("0.05"))
        po_match = service.match_invoice_to_po(invoice, po, apply_delays=False)
        # Should NOT fail solely on tax discrepancy; it skips tax comparison gracefully
        tax_discrepancies = [d for d in po_match.discrepancies if d.get("field") == "tax_amount"]
        self.assertEqual(len(tax_discrepancies), 0)


@override_settings(DEBUG_PROCESSING_DELAY_SECONDS=0)
class InvoiceLevelDiscountAndTaxRegressionTestCase(TestCase):
    """
    Exhaustive regression test suite verifying support for invoice-level and item-level
    discounts and taxes, multi-component taxes, tax positions, precision, reconciliation,
    and end-to-end database persistence.
    """

    def setUp(self):
        self.company = Company.objects.create(name="Acme Global Corp", default_currency="INR")
        self.vendor = Vendor.objects.create(company=self.company, name="Bharat Technology Solutions Ltd")
        self.user = User.objects.create_user(
            username="tax_lead_tester",
            email="lead_tester@example.com",
            password="testpassword123",
            company=self.company,
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_10k_subtotal_10_percent_discount_18_percent_tax_after_discount(self):
        """
        Required Test Case:
        ₹10,000 subtotal receives a 10% invoice discount and 18% tax is applied to ₹9,000,
        producing ₹1,620 tax and ₹10,620 total.
        """
        subtotal = Decimal("10000.00")
        discount = Decimal("1000.00")
        discount_rate = Decimal("10.00")
        taxable_amount = Decimal("9000.00")
        tax_amount = Decimal("1620.00")
        total_amount = Decimal("10620.00")

        result = tax_calculation_engine.reconcile_and_analyze(
            subtotal=subtotal,
            stated_tax=tax_amount,
            discount=discount,
            total=total_amount,
            stated_tax_rate="18%",
            discount_rate=discount_rate,
            discount_type="PERCENTAGE",
            taxable_amount=taxable_amount,
            tax_calculation_position="AFTER_DISCOUNT",
            shipping_amount=Decimal("0.00"),
            additional_charges=Decimal("0.00"),
        )

        self.assertEqual(result.tax_calculation_position, "AFTER_DISCOUNT")
        self.assertEqual(result.taxable_base, Decimal("9000.00"))
        self.assertEqual(result.computed_tax_amount, Decimal("1620.00"))
        self.assertEqual(result.invoice_level_discount_total, Decimal("1000.00"))
        self.assertEqual(result.expected_grand_total, Decimal("10620.00"))
        self.assertTrue(result.is_tax_match)
        self.assertTrue(result.is_grand_total_match)
        self.assertEqual(result.status, "PASSED")
        self.assertEqual(len(result.anomalies), 0)

    def test_tax_calculated_before_discount(self):
        """
        Verify an invoice layout that applies tax to the gross subtotal BEFORE the discount:
        Subtotal = ₹10,000.00
        18% Tax on ₹10,000 = ₹1,800.00
        Invoice Discount = ₹1,000.00
        Grand Total = ₹10,000 - ₹1,000 + ₹1,800 = ₹10,800.00
        """
        subtotal = Decimal("10000.00")
        discount = Decimal("1000.00")
        tax_amount = Decimal("1800.00")
        total_amount = Decimal("10800.00")

        result = tax_calculation_engine.reconcile_and_analyze(
            subtotal=subtotal,
            stated_tax=tax_amount,
            discount=discount,
            total=total_amount,
            stated_tax_rate="18%",
            tax_calculation_position="BEFORE_DISCOUNT",
        )

        self.assertEqual(result.tax_calculation_position, "BEFORE_DISCOUNT")
        self.assertEqual(result.taxable_base, Decimal("10000.00"))
        self.assertEqual(result.computed_tax_amount, Decimal("1800.00"))
        self.assertEqual(result.expected_grand_total, Decimal("10800.00"))
        self.assertTrue(result.is_tax_match)
        self.assertTrue(result.is_grand_total_match)
        self.assertEqual(len(result.anomalies), 0)

    def test_item_level_discounts_and_item_taxes(self):
        """
        Item-level discounts and taxes calculated independently on each line item.
        Item 1: 5 x 1000 = 5000 with 10% line discount (500) -> 4500 net base @ 18% = 810.00 tax -> total 5310.00
        Item 2: 2 x 2500 = 5000 with fixed 500 line discount -> 4500 net base @ 12% = 540.00 tax -> total 5040.00
        Invoice Subtotal = 10000, Total Tax = 1350.00, Grand Total = 10350.00
        """
        items = [
            {
                "description": "Enterprise Server Node",
                "quantity": 5.0,
                "unit_price": 1000.0,
                "total_price": 5000.0,
                "discount_amount": 500.0,
                "discount_rate": 10.0,
                "tax_rate": 18.0,
                "tax_amount": 810.0,
            },
            {
                "description": "Network Switch 48-port",
                "quantity": 2.0,
                "unit_price": 2500.0,
                "total_price": 5000.0,
                "discount_amount": 500.0,
                "discount_rate": None,
                "tax_rate": 12.0,
                "tax_amount": 540.0,
            },
        ]

        result = tax_calculation_engine.reconcile_and_analyze(
            subtotal=Decimal("10000.00"),
            stated_tax=Decimal("1350.00"),
            discount=Decimal("0.00"),
            total=Decimal("10350.00"),
            line_items=items,
        )

        self.assertEqual(result.line_level_tax_total, Decimal("1350.00"))
        self.assertEqual(result.line_level_discount_total, Decimal("1000.00"))
        self.assertEqual(result.computed_tax_amount, Decimal("1350.00"))
        self.assertTrue(result.is_tax_match)
        self.assertEqual(len(result.anomalies), 0)

    def test_line_level_plus_invoice_level_discounts(self):
        """
        Both line-level discounts and a subsequent invoice-level discount:
        Line 1: 5 x 1000 = 5000 - 500 discount = 4500
        Line 2: 2 x 2500 = 5000 - 500 discount = 4500
        Net subtotal of lines = 9000
        Invoice-level discount = 10% (900.00)
        Taxable base after invoice discount = 8100.00
        Tax @ 18% = 1458.00
        Grand Total = 8100 + 1458 = 9558.00
        """
        items = [
            {"description": "Item 1", "quantity": 5.0, "unit_price": 1000.0, "total_price": 5000.0, "discount_amount": 500.0},
            {"description": "Item 2", "quantity": 2.0, "unit_price": 2500.0, "total_price": 5000.0, "discount_amount": 500.0},
        ]

        result = tax_calculation_engine.reconcile_and_analyze(
            subtotal=Decimal("9000.00"),
            stated_tax=Decimal("1458.00"),
            discount=Decimal("900.00"),
            total=Decimal("9558.00"),
            stated_tax_rate="18%",
            discount_rate=Decimal("10.00"),
            discount_type="PERCENTAGE",
            taxable_amount=Decimal("8100.00"),
            line_items=items,
        )

        self.assertEqual(result.line_level_discount_total, Decimal("1000.00"))
        self.assertEqual(result.invoice_level_discount_total, Decimal("900.00"))
        self.assertEqual(result.taxable_base, Decimal("8100.00"))
        self.assertEqual(result.computed_tax_amount, Decimal("1458.00"))
        self.assertEqual(result.expected_grand_total, Decimal("9558.00"))
        self.assertTrue(result.is_tax_match)
        self.assertTrue(result.is_grand_total_match)

    def test_multiple_tax_components_cgst_sgst_with_invoice_discount(self):
        """
        Invoice with multiple tax components (CGST 9% and SGST 9%) applied to
        the discounted subtotal:
        Subtotal: 10,000.00, Discount: 1,000.00 -> Base: 9,000.00
        CGST: 810.00, SGST: 810.00 -> Total Tax: 1,620.00
        """
        subtotal = Decimal("10000.00")
        discount = Decimal("1000.00")
        components = [
            TaxComponentData(tax_type="CGST", name="Central GST 9%", tax_rate=Decimal("9.00"), taxable_amount=Decimal("9000.00"), tax_amount=Decimal("810.00"), level="INVOICE"),
            TaxComponentData(tax_type="SGST", name="State GST 9%", tax_rate=Decimal("9.00"), taxable_amount=Decimal("9000.00"), tax_amount=Decimal("810.00"), level="INVOICE"),
        ]

        result = tax_calculation_engine.reconcile_and_analyze(
            subtotal=subtotal,
            stated_tax=Decimal("1620.00"),
            discount=discount,
            total=Decimal("10620.00"),
            tax_components_input=components,
            taxable_amount=Decimal("9000.00"),
        )

        self.assertEqual(result.computed_tax_amount, Decimal("1620.00"))
        self.assertEqual(result.invoice_level_tax_total, Decimal("1620.00"))
        self.assertTrue(result.is_tax_match)
        self.assertEqual(len(result.tax_components), 2)
        self.assertEqual(result.tax_components[0].calculated_amount, Decimal("810.00"))
        self.assertEqual(result.tax_components[1].calculated_amount, Decimal("810.00"))

    def test_sales_tax_component_with_invoice_discount(self):
        """
        Test Sales Tax support:
        Subtotal: 5,000.00, Discount: 500.00 -> Base: 4,500.00
        Sales Tax (8.25%): 371.25 -> Total: 4,871.25
        """
        subtotal = Decimal("5000.00")
        discount = Decimal("500.00")
        components = [
            TaxComponentData(tax_type="SALES_TAX", name="Texas Sales Tax (8.25%)", tax_rate=Decimal("8.25"), taxable_amount=Decimal("4500.00"), tax_amount=Decimal("371.25"), level="INVOICE"),
        ]

        result = tax_calculation_engine.reconcile_and_analyze(
            subtotal=subtotal,
            stated_tax=Decimal("371.25"),
            discount=discount,
            total=Decimal("4871.25"),
            tax_components_input=components,
            taxable_amount=Decimal("4500.00"),
        )

        self.assertEqual(result.computed_tax_amount, Decimal("371.25"))
        self.assertEqual(result.expected_grand_total, Decimal("4871.25"))
        self.assertTrue(result.is_tax_match)
        self.assertTrue(result.is_grand_total_match)

    def test_generic_gst_deduplication_with_components(self):
        """
        Avoid duplicate taxation when a generic tax total and its individual
        components both appear on the invoice.
        Generic GST 1620.00 + CGST 810.00 + SGST 810.00 -> should only sum to 1620.00.
        """
        components = [
            TaxComponentData(tax_type="GST", name="Total GST", tax_rate=Decimal("18.00"), taxable_amount=Decimal("9000.00"), tax_amount=Decimal("1620.00")),
            TaxComponentData(tax_type="CGST", name="CGST 9%", tax_rate=Decimal("9.00"), taxable_amount=Decimal("9000.00"), tax_amount=Decimal("810.00")),
            TaxComponentData(tax_type="SGST", name="SGST 9%", tax_rate=Decimal("9.00"), taxable_amount=Decimal("9000.00"), tax_amount=Decimal("810.00")),
        ]

        result = tax_calculation_engine.reconcile_and_analyze(
            subtotal=Decimal("10000.00"),
            stated_tax=Decimal("1620.00"),
            discount=Decimal("1000.00"),
            total=Decimal("10620.00"),
            tax_components_input=components,
        )

        self.assertEqual(result.computed_tax_amount, Decimal("1620.00"))
        # Generic GST was omitted to avoid double addition
        self.assertEqual(len(result.tax_components), 2)
        self.assertTrue(result.is_tax_match)

    def test_shipping_and_additional_charges_not_taxed(self):
        """
        Do not calculate tax on shipping or other charges unless specifically indicated:
        Subtotal: 10,000, Discount: 1,000 -> Taxable Base: 9,000
        18% Tax on 9,000 = 1,620
        Shipping: 250, Handling Charge: 130
        Grand Total: 10,000 - 1,000 + 1,620 + 250 + 130 = 11,000.00
        """
        result = tax_calculation_engine.reconcile_and_analyze(
            subtotal=Decimal("10000.00"),
            stated_tax=Decimal("1620.00"),
            discount=Decimal("1000.00"),
            total=Decimal("11000.00"),
            stated_tax_rate="18%",
            taxable_amount=Decimal("9000.00"),
            shipping_amount=Decimal("250.00"),
            additional_charges=Decimal("130.00"),
        )

        self.assertEqual(result.taxable_base, Decimal("9000.00"))
        self.assertEqual(result.computed_tax_amount, Decimal("1620.00"))
        self.assertEqual(result.shipping_amount, Decimal("250.00"))
        self.assertEqual(result.additional_charges, Decimal("130.00"))
        self.assertEqual(result.expected_grand_total, Decimal("11000.00"))
        self.assertTrue(result.is_tax_match)
        self.assertTrue(result.is_grand_total_match)

    def test_missing_or_ambiguous_tax_base_marked_for_review(self):
        """
        If tax base or discount treatment is ambiguous, mark it for review rather than inventing a value.
        """
        result = tax_calculation_engine.reconcile_and_analyze(
            subtotal=Decimal("10000.00"),
            stated_tax=Decimal("350.00"),  # Arbitrary tax without rate or components
            discount=Decimal("1000.00"),
            total=Decimal("9350.00"),
        )

        self.assertEqual(result.status, "NEEDS_REVIEW")
        self.assertTrue(any(a["code"] in ("AMBIGUOUS_TAX_RATE", "MISSING_OR_AMBIGUOUS_TAX_DATA") for a in result.anomalies))

    def test_discrepancy_between_extracted_and_calculated_totals_flagged(self):
        """
        Use printed invoice totals as reconciliation evidence; flag differences
        instead of silently forcing calculated values to match.
        Stated total is 10,500.00 but math yields 10,620.00 (diff 120.00).
        """
        result = tax_calculation_engine.reconcile_and_analyze(
            subtotal=Decimal("10000.00"),
            stated_tax=Decimal("1620.00"),
            discount=Decimal("1000.00"),
            total=Decimal("10500.00"),  # Erroneous printed total
            stated_tax_rate="18%",
            taxable_amount=Decimal("9000.00"),
        )

        self.assertEqual(result.expected_grand_total, Decimal("10620.00"))
        self.assertFalse(result.is_grand_total_match)
        self.assertTrue(any(a["code"] == "GRAND_TOTAL_MISMATCH" for a in result.anomalies))

    def test_precision_and_decimal_rounding_half_up(self):
        """
        Ensure Python Decimal precision is used and currency rounding respects ROUND_HALF_UP (0.01).
        Subtotal: 3333.33 with 10% discount = 333.33 -> base 3000.00
        Tax @ 18% = 540.00 -> total 3540.00
        """
        result = tax_calculation_engine.reconcile_and_analyze(
            subtotal=Decimal("3333.33"),
            stated_tax=Decimal("540.00"),
            discount=Decimal("333.33"),
            total=Decimal("3540.00"),
            stated_tax_rate="18%",
            taxable_amount=Decimal("3000.00"),
        )

        self.assertEqual(result.taxable_base, Decimal("3000.00"))
        self.assertEqual(result.computed_tax_amount, Decimal("540.00"))
        self.assertEqual(result.expected_grand_total, Decimal("3540.00"))
        self.assertTrue(result.is_tax_match)

    def test_full_pipeline_validator_and_saver_persistence(self):
        """
        Full lifecycle test:
        InvoiceExtractionSchema -> validate_invoice -> InvoiceSaver.save -> DB verification
        """
        schema_dict = {
            "invoice_number": "INV-REG-1001",
            "invoice_date": "2026-10-15",
            "due_date": "2026-11-15",
            "vendor": {
                "name": "Bharat Technology Solutions Ltd",
                "email": "billing@bharattech.in",
            },
            "financials": {
                "currency": "INR",
                "subtotal": "10000.00",
                "discount_amount": "1000.00",
                "discount_rate": "10%",
                "discount_type": "PERCENTAGE",
                "taxable_amount": "9000.00",
                "tax_calculation_position": "AFTER_DISCOUNT",
                "tax_rate": "18%",
                "tax_amount": "1620.00",
                "shipping_amount": "200.00",
                "additional_charges": "50.00",
                "total_amount": "10870.00",
                "is_tax_inclusive": False,
            },
            "tax_components": [
                {
                    "tax_type": "CGST",
                    "name": "Central GST 9%",
                    "tax_rate": "9.00",
                    "taxable_amount": "9000.00",
                    "tax_amount": "810.00",
                    "level": "INVOICE",
                },
                {
                    "tax_type": "SGST",
                    "name": "State GST 9%",
                    "tax_rate": "9.00",
                    "taxable_amount": "9000.00",
                    "tax_amount": "810.00",
                    "level": "INVOICE",
                },
            ],
            "line_items": [
                {
                    "description": "Cloud Infrastructure Provisioning",
                    "quantity": "2.00",
                    "unit_price": "5000.00",
                    "total_price": "10000.00",
                    "discount_amount": "0.00",
                }
            ],
        }

        val_result = validate_invoice(schema_dict)
        self.assertTrue(val_result.is_valid)

        saver = InvoiceSaver()
        saved_output = saver.save(
            validation_result=val_result,
            company=self.company,
            user=self.user,
        )

        # Verify DB records
        invoice = Invoice.objects.get(invoice_number="INV-REG-1001", company=self.company)
        self.assertEqual(invoice.subtotal, Decimal("10000.00"))
        self.assertEqual(invoice.discount_amount, Decimal("1000.00"))
        self.assertEqual(invoice.discount_rate, Decimal("10.00"))
        self.assertEqual(invoice.discount_type, "PERCENTAGE")
        self.assertEqual(invoice.taxable_amount, Decimal("9000.00"))
        self.assertEqual(invoice.tax_calculation_position, "AFTER_DISCOUNT")
        self.assertEqual(invoice.shipping_amount, Decimal("200.00"))
        self.assertEqual(invoice.additional_charges, Decimal("50.00"))
        self.assertEqual(invoice.tax_amount, Decimal("1620.00"))
        self.assertEqual(invoice.total_amount, Decimal("10870.00"))

        # Verify Tax Lines
        tax_lines = invoice.tax_lines.all()
        self.assertEqual(tax_lines.count(), 2)
        for tl in tax_lines:
            self.assertEqual(tl.taxable_amount, Decimal("9000.00"))
            self.assertEqual(tl.tax_amount, Decimal("810.00"))
            self.assertTrue(tl.is_invoice_level)

    def test_api_invoice_correction_recalculation(self):
        """
        Test that human corrections through the correction API endpoint correctly
        recalculate header & item totals with discounts, taxable base, and tax lines.
        """
        invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-CORR-001",
            invoice_date="2026-10-15",
            status=Invoice.Status.DRAFT,
            currency="INR",
            subtotal=Decimal("10000.00"),
            tax_amount=Decimal("0.00"),
            total_amount=Decimal("10000.00"),
            created_by=self.user,
        )
        item = InvoiceItem.objects.create(
            invoice=invoice,
            description="Consulting Services",
            quantity=Decimal("10.00"),
            unit_price=Decimal("1000.00"),
            total_price=Decimal("10000.00"),
        )

        payload = {
            "discount_amount": "1000.00",
            "discount_rate": "10.00",
            "discount_type": "PERCENTAGE",
            "taxable_amount": "9000.00",
            "tax_calculation_position": "AFTER_DISCOUNT",
            "shipping_amount": "150.00",
            "additional_charges": "50.00",
            "tax_lines": [
                {
                    "tax_type": "CGST",
                    "name": "CGST 9%",
                    "tax_rate": "9.00",
                    "taxable_amount": "9000.00",
                    "tax_amount": "810.00",
                },
                {
                    "tax_type": "SGST",
                    "name": "SGST 9%",
                    "tax_rate": "9.00",
                    "taxable_amount": "9000.00",
                    "tax_amount": "810.00",
                },
            ],
            "items": [
                {
                    "id": item.id,
                    "quantity": "10.00",
                    "unit_price": "1000.00",
                    "discount_amount": "0.00",
                }
            ],
        }

        response = self.client.post(f"/api/invoices/{invoice.id}/correct/", data=payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        invoice.refresh_from_db()
        self.assertEqual(invoice.subtotal, Decimal("10000.00"))
        self.assertEqual(invoice.discount_amount, Decimal("1000.00"))
        self.assertEqual(invoice.discount_rate, Decimal("10.00"))
        self.assertEqual(invoice.tax_amount, Decimal("1620.00"))
        self.assertEqual(invoice.shipping_amount, Decimal("150.00"))
        self.assertEqual(invoice.additional_charges, Decimal("50.00"))
        # 10000 - 1000 + 1620 + 150 + 50 = 10820
        self.assertEqual(invoice.total_amount, Decimal("10820.00"))

    def test_correction_api_10k_subtotal_10_percent_discount_18_percent_tax_produces_10620_total(self):
        """
        Required Regression Test:
        ₹10,000 subtotal with 10% invoice discount and 18% tax on the discounted ₹9,000 base
        produces ₹1,620 tax and ₹10,620 total when saved via the correction API.
        """
        invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-10K-TEST",
            invoice_date="2026-10-15",
            status=Invoice.Status.REQUEST_CHANGES,
            currency="INR",
            subtotal=Decimal("10000.00"),
            tax_amount=Decimal("0.00"),
            total_amount=Decimal("10000.00"),
            created_by=self.user,
        )
        item = InvoiceItem.objects.create(
            invoice=invoice,
            description="Professional Engineering Services",
            quantity=Decimal("1.00"),
            unit_price=Decimal("10000.00"),
            total_price=Decimal("10000.00"),
        )

        payload = {
            "subtotal": "10000.00",
            "discount_type": "PERCENTAGE",
            "discount_rate": "10.00",
            "discount_amount": "1000.00",
            "tax_calculation_position": "AFTER_DISCOUNT",
            "taxable_amount": "9000.00",
            "tax_lines": [
                {
                    "tax_type": "IGST",
                    "name": "Integrated GST 18%",
                    "tax_rate": "18.00",
                    "taxable_amount": "9000.00",
                    "tax_amount": "1620.00",
                }
            ],
            "shipping_amount": "0.00",
            "additional_charges": "0.00",
        }

        response = self.client.post(f"/api/invoices/{invoice.id}/correct/", data=payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        invoice.refresh_from_db()
        self.assertEqual(invoice.subtotal, Decimal("10000.00"))
        self.assertEqual(invoice.discount_amount, Decimal("1000.00"))
        self.assertEqual(invoice.discount_rate, Decimal("10.00"))
        self.assertEqual(invoice.taxable_amount, Decimal("9000.00"))
        self.assertEqual(invoice.tax_amount, Decimal("1620.00"))
        self.assertEqual(invoice.total_amount, Decimal("10620.00"))

    def test_saving_and_reloading_correction_form_persists_adjustments(self):
        """
        Verify that authorized users can correct invoice-level adjustments without editing
        every product row, and that all adjustments persist upon reload via API and DB.
        """
        invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-RELOAD-TEST",
            invoice_date="2026-10-15",
            status=Invoice.Status.REQUEST_CHANGES,
            currency="INR",
            subtotal=Decimal("20000.00"),
            tax_amount=Decimal("3600.00"),
            total_amount=Decimal("23600.00"),
            created_by=self.user,
        )
        item1 = InvoiceItem.objects.create(
            invoice=invoice,
            description="Item Alpha",
            quantity=Decimal("10.00"),
            unit_price=Decimal("1000.00"),
            total_price=Decimal("10000.00"),
        )
        item2 = InvoiceItem.objects.create(
            invoice=invoice,
            description="Item Beta",
            quantity=Decimal("10.00"),
            unit_price=Decimal("1000.00"),
            total_price=Decimal("10000.00"),
        )

        # Correct only invoice-level adjustments (no item edits)
        payload = {
            "subtotal": "20000.00",
            "discount_type": "FIXED",
            "discount_amount": "2000.00",
            "tax_calculation_position": "AFTER_DISCOUNT",
            "taxable_amount": "18000.00",
            "shipping_amount": "300.00",
            "additional_charges": "100.00",
            "tax_lines": [
                {
                    "tax_type": "CGST",
                    "name": "CGST 9%",
                    "tax_rate": "9.00",
                    "taxable_amount": "18000.00",
                    "tax_amount": "1620.00",
                },
                {
                    "tax_type": "SGST",
                    "name": "SGST 9%",
                    "tax_rate": "9.00",
                    "taxable_amount": "18000.00",
                    "tax_amount": "1620.00",
                },
            ],
        }

        # 1. Save corrections
        save_resp = self.client.post(f"/api/invoices/{invoice.id}/correct/", data=payload, format="json")
        self.assertEqual(save_resp.status_code, status.HTTP_200_OK)

        # 2. Reload and verify persistence in DB
        invoice.refresh_from_db()
        self.assertEqual(invoice.subtotal, Decimal("20000.00"))
        self.assertEqual(invoice.discount_amount, Decimal("2000.00"))
        self.assertEqual(invoice.discount_type, "FIXED")
        self.assertEqual(invoice.taxable_amount, Decimal("18000.00"))
        self.assertEqual(invoice.tax_calculation_position, "AFTER_DISCOUNT")
        self.assertEqual(invoice.tax_amount, Decimal("3240.00"))
        self.assertEqual(invoice.shipping_amount, Decimal("300.00"))
        self.assertEqual(invoice.additional_charges, Decimal("100.00"))
        # 18000 + 3240 + 300 + 100 = 21640.00
        self.assertEqual(invoice.total_amount, Decimal("21640.00"))

        # Items remained intact without touching them
        self.assertEqual(invoice.items.count(), 2)

        # 3. Reload via Detail API: GET /api/invoices/<id>/
        detail_resp = self.client.get(f"/api/invoices/{invoice.id}/")
        self.assertEqual(detail_resp.status_code, status.HTTP_200_OK)
        detail_data = detail_resp.json()
        self.assertEqual(Decimal(str(detail_data["subtotal"])), Decimal("20000.00"))
        self.assertEqual(Decimal(str(detail_data["discount_amount"])), Decimal("2000.00"))
        self.assertEqual(Decimal(str(detail_data["taxable_amount"])), Decimal("18000.00"))
        self.assertEqual(Decimal(str(detail_data["tax_amount"])), Decimal("3240.00"))
        self.assertEqual(Decimal(str(detail_data["total_amount"])), Decimal("21640.00"))
        self.assertEqual(detail_data["tax_calculation_position"], "AFTER_DISCOUNT")

    def test_existing_invoices_without_invoice_level_adjustments_remain_consistent(self):
        """
        Ensure backward compatibility: existing invoices without invoice-level adjustments
        continue to compute line items, tax, and totals consistently without unintended mutation.
        """
        invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-LEGACY-001",
            invoice_date="2026-10-15",
            status=Invoice.Status.DRAFT,
            currency="USD",
            subtotal=Decimal("5000.00"),
            tax_amount=Decimal("500.00"),
            total_amount=Decimal("5500.00"),
            created_by=self.user,
        )
        InvoiceItem.objects.create(
            invoice=invoice,
            description="Legacy Product A",
            quantity=Decimal("5.00"),
            unit_price=Decimal("1000.00"),
            tax_rate=Decimal("10.00"),
            tax_amount=Decimal("500.00"),
            total_price=Decimal("5500.00"),
        )

        recompute_invoice_totals(invoice)
        invoice.refresh_from_db()

        self.assertEqual(invoice.subtotal, Decimal("5000.00"))
        self.assertEqual(invoice.discount_amount, Decimal("0.00"))
        self.assertEqual(invoice.taxable_amount, Decimal("5000.00"))
        self.assertEqual(invoice.tax_amount, Decimal("500.00"))
        self.assertEqual(invoice.total_amount, Decimal("5500.00"))

    def test_duplicate_tax_prevention_on_server_recalculation(self):
        """
        Verify server-side recalculation deduplicates generic GST if specific components
        (CGST + SGST) are present and equal the total.
        """
        invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-DUPTAX-001",
            invoice_date="2026-10-15",
            status=Invoice.Status.DRAFT,
            currency="INR",
            subtotal=Decimal("10000.00"),
            discount_amount=Decimal("1000.00"),
            tax_calculation_position="AFTER_DISCOUNT",
            created_by=self.user,
        )

        # User submits generic GST row + specific CGST/SGST rows
        InvoiceTaxLine.objects.create(
            invoice=invoice,
            tax_type="GST",
            name="Total GST",
            tax_rate=Decimal("18.00"),
            taxable_amount=Decimal("9000.00"),
            tax_amount=Decimal("1620.00"),
        )
        InvoiceTaxLine.objects.create(
            invoice=invoice,
            tax_type="CGST",
            name="CGST 9%",
            tax_rate=Decimal("9.00"),
            taxable_amount=Decimal("9000.00"),
            tax_amount=Decimal("810.00"),
        )
        InvoiceTaxLine.objects.create(
            invoice=invoice,
            tax_type="SGST",
            name="SGST 9%",
            tax_rate=Decimal("9.00"),
            taxable_amount=Decimal("9000.00"),
            tax_amount=Decimal("810.00"),
        )

        recompute_invoice_totals(invoice)
        invoice.refresh_from_db()

        # Should be 1,620.00 and NOT 3,240.00
        self.assertEqual(invoice.tax_amount, Decimal("1620.00"))
        self.assertEqual(invoice.total_amount, Decimal("10620.00"))


