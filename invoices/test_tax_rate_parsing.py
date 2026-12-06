"""
Comprehensive unit tests for robust decimal and tax rate parsing in InvoiceSaver and InvoiceValidator.
Covers:
  1. Valid numeric tax rates ("5", "5.0", 5, 5.0, Decimal("5.00"), "0.00")
  2. Percentage strings ("5%", "5.0%", "20.0%", "5.5%", "0.0%")
  3. Genuinely absent rates (None, "", "   ")
  4. Valid zero tax ("0", "0.00", "0%", "0.0%", 0, Decimal("0.00"))
  5. Malformed values ("N/A", "invalid", "--", "abc") -> raises InvoiceSaverError / flags anomaly
  6. End-to-end InvoiceSaver persistence with document #52 line item data
  7. Transaction atomicity and duplicate-prevention idempotency
"""

from decimal import Decimal
from django.test import TestCase
from django.contrib.auth import get_user_model
from companies.models import Company
from vendors.models import Vendor
from invoices.models import Invoice, InvoiceItem, InvoiceTaxLine
from invoices.invoice_saver import (
    InvoiceSaver,
    InvoiceSaverError,
    parse_monetary_decimal,
    parse_rate,
    parse_tax_rate,
)
from invoices.invoice_validator import InvoiceValidator, validate_invoice
from invoices.schemas import (
    InvoiceExtractionSchema,
    LineItemExtraction,
    FinancialTotalsExtraction,
    VendorExtraction,
    CustomerExtraction,
    TaxComponentExtraction,
)

User = get_user_model()


class TaxRateParsingUnitTests(TestCase):
    """Direct unit tests for helper parsing functions."""

    def test_parse_tax_rate_valid_numeric(self):
        """Support valid numeric representations: '5', '5.0', 5, 5.0, Decimal('5.00'), '0.00'."""
        self.assertEqual(parse_tax_rate("5"), Decimal("5.00"))
        self.assertEqual(parse_tax_rate("5.0"), Decimal("5.00"))
        self.assertEqual(parse_tax_rate("5.50"), Decimal("5.50"))
        self.assertEqual(parse_tax_rate(5), Decimal("5.00"))
        self.assertEqual(parse_tax_rate(5.0), Decimal("5.00"))
        self.assertEqual(parse_tax_rate(Decimal("5.00")), Decimal("5.00"))
        self.assertEqual(parse_tax_rate("0.00"), Decimal("0.00"))

    def test_parse_tax_rate_percentage_strings(self):
        """Support percentage strings consistent with schema: '5%', '5.0%', '20.0%', '5.5%'."""
        self.assertEqual(parse_tax_rate("5%"), Decimal("5.00"))
        self.assertEqual(parse_tax_rate("5.0%"), Decimal("5.00"))
        self.assertEqual(parse_tax_rate("20.0%"), Decimal("20.00"))
        self.assertEqual(parse_tax_rate("5.5%"), Decimal("5.50"))
        self.assertEqual(parse_tax_rate("18 %"), Decimal("18.00"))
        self.assertEqual(parse_tax_rate("0%"), Decimal("0.00"))
        self.assertEqual(parse_tax_rate("0.0%"), Decimal("0.00"))

    def test_parse_tax_rate_missing_and_empty(self):
        """Genuinely absent values (None, empty strings, whitespace) deliberately fall back to default."""
        self.assertEqual(parse_tax_rate(None), Decimal("0.00"))
        self.assertEqual(parse_tax_rate(""), Decimal("0.00"))
        self.assertEqual(parse_tax_rate("   "), Decimal("0.00"))
        self.assertEqual(parse_tax_rate(None, default=Decimal("5.00")), Decimal("5.00"))

    def test_parse_tax_rate_valid_zero(self):
        """Explicit zero tax values parse cleanly to Decimal('0.00')."""
        self.assertEqual(parse_tax_rate("0"), Decimal("0.00"))
        self.assertEqual(parse_tax_rate("0.00"), Decimal("0.00"))
        self.assertEqual(parse_tax_rate(0), Decimal("0.00"))
        self.assertEqual(parse_tax_rate(0.0), Decimal("0.00"))
        self.assertEqual(parse_tax_rate("0%"), Decimal("0.00"))

    def test_parse_tax_rate_malformed_values(self):
        """Malformed values like 'N/A' and 'invalid' must not silently convert to 0; raise InvoiceSaverError."""
        for malformed in ["N/A", "n/a", "invalid", "unknown", "--", "abc", "-."]:
            with self.assertRaises(InvoiceSaverError, msg=f"Should raise for {malformed}"):
                parse_tax_rate(malformed, item_index=1)

    def test_parse_monetary_decimal(self):
        """Test parse_monetary_decimal with formatted strings, missing values, and invalid strings."""
        self.assertEqual(parse_monetary_decimal("1250.50"), Decimal("1250.50"))
        self.assertEqual(parse_monetary_decimal("$1,250.50"), Decimal("1250.50"))
        self.assertEqual(parse_monetary_decimal("EUR 430.00"), Decimal("430.00"))
        self.assertEqual(parse_monetary_decimal("  25.00  "), Decimal("25.00"))
        self.assertEqual(parse_monetary_decimal(None), Decimal("0.00"))
        self.assertEqual(parse_monetary_decimal("", default=Decimal("0.00")), Decimal("0.00"))
        self.assertIsNone(parse_monetary_decimal(None, allow_none=True))
        self.assertIsNone(parse_monetary_decimal("", allow_none=True))

        with self.assertRaises(InvoiceSaverError):
            parse_monetary_decimal("not-a-number", field_name="test_field")

    def test_parse_rate(self):
        """Test parse_rate for discount and tax component rates."""
        self.assertEqual(parse_rate("10%"), Decimal("10.00"))
        self.assertEqual(parse_rate("10.0"), Decimal("10.00"))
        self.assertEqual(parse_rate(10), Decimal("10.00"))
        self.assertIsNone(parse_rate(None))
        self.assertIsNone(parse_rate(""))


class InvoiceValidatorTaxRateTests(TestCase):
    """Tests for tax rate normalization and anomaly flagging in InvoiceValidator."""

    def setUp(self):
        self.validator = InvoiceValidator()

    def test_validator_normalizes_percentage_strings(self):
        """Validator normalizes percentage strings like '20.0%' into clean strings."""
        schema = InvoiceExtractionSchema(
            invoice_number="INV-TEST-001",
            invoice_date="2026-10-14",
            vendor=VendorExtraction(name="Test Vendor GmbH"),
            financials=FinancialTotalsExtraction(
                subtotal="100.00",
                tax_amount="20.00",
                total_amount="120.00",
            ),
            line_items=[
                LineItemExtraction(
                    description="Widget A",
                    quantity="1",
                    unit_price="100.00",
                    total_price="100.00",
                    tax_rate="20.0%",
                    tax_amount="20.00",
                )
            ],
        )
        result = self.validator.validate(schema)
        items = result.normalized_data.get("line_items", [])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["tax_rate"], "20.0")
        # No MALFORMED_TAX_RATE anomaly
        self.assertFalse(any(a.rule == "MALFORMED_TAX_RATE" for a in result.anomalies))

    def test_validator_flags_malformed_tax_rate(self):
        """Validator flags 'N/A' as MALFORMED_TAX_RATE anomaly and does not silently treat as zero."""
        schema = InvoiceExtractionSchema(
            invoice_number="INV-TEST-002",
            invoice_date="2026-10-14",
            vendor=VendorExtraction(name="Test Vendor GmbH"),
            financials=FinancialTotalsExtraction(
                subtotal="100.00",
                tax_amount="20.00",
                total_amount="120.00",
            ),
            line_items=[
                LineItemExtraction(
                    description="Widget B",
                    quantity="1",
                    unit_price="100.00",
                    total_price="100.00",
                    tax_rate="N/A",
                    tax_amount="20.00",
                )
            ],
        )
        result = self.validator.validate(schema)
        anomaly = next((a for a in result.anomalies if a.rule == "MALFORMED_TAX_RATE"), None)
        self.assertIsNotNone(anomaly)
        self.assertEqual(anomaly.severity, "HIGH")
        self.assertFalse(result.is_valid)


class InvoiceSaverPersistenceTests(TestCase):
    """Database persistence and end-to-end tests for InvoiceSaver."""

    def setUp(self):
        self.company = Company.objects.create(name="Continental Test Corp", default_currency="EUR")
        self.user = User.objects.create_user(
            username="tax_test_user",
            email="taxtest@example.com",
            company=self.company,
        )
        self.saver = InvoiceSaver()

    def test_save_document_52_scenario(self):
        """
        Reproduce exact scenario of invoice document #52:
        Invoice #INV-BER-88419 with items having rates '20.0%' and '5.5%'.
        Must save cleanly without Decimal ConversionSyntax error.
        """
        schema = InvoiceExtractionSchema(
            invoice_number="INV-BER-88419",
            invoice_date="2026-10-14",
            vendor=VendorExtraction(
                name="CloudPulse Systems GmbH",
                address="Friedrichstrasse 180, Berlin, Germany",
                tax_id="DE301928471",
            ),
            customer=CustomerExtraction(
                name="DataStream Continental SAS",
                address="14 Rue du Faubourg Saint-Honore, Paris",
            ),
            financials=FinancialTotalsExtraction(
                currency="EUR",
                subtotal="2450.00",
                tax_amount="446.50",
                total_amount="2896.50",
            ),
            tax_components=[
                TaxComponentExtraction(
                    tax_type="VAT",
                    name="VAT 20%",
                    rate="20.0",
                    taxable_amount="2150.00",
                    tax_amount="430.00",
                ),
                TaxComponentExtraction(
                    tax_type="VAT",
                    name="VAT 5.5%",
                    rate="5.5",
                    taxable_amount="300.00",
                    tax_amount="16.50",
                ),
            ],
            line_items=[
                LineItemExtraction(
                    item_code="SRV-EDGE-16",
                    description="Industrial Edge Computing Gateway 16GB",
                    quantity="5",
                    unit_price="430.00",
                    total_price="2150.00",
                    tax_rate="20.0%",
                    tax_amount="430.00",
                ),
                LineItemExtraction(
                    item_code="DOC-COMP-SUB",
                    description="Technical Compliance Manuals",
                    quantity="5",
                    unit_price="60.00",
                    total_price="300.00",
                    tax_rate="5.5%",
                    tax_amount="16.50",
                ),
            ],
        )

        validation_result = validate_invoice(schema)
        self.assertTrue(validation_result.is_valid)

        save_result = self.saver.save(
            validation_result=validation_result,
            company=self.company,
            user=self.user,
            raw_schema=schema,
        )

        self.assertTrue(save_result["success"])
        self.assertEqual(save_result["invoice_number"], "INV-BER-88419")
        self.assertEqual(save_result["items_count"], 2)

        # Verify DB records
        invoice = Invoice.objects.get(invoice_number="INV-BER-88419", company=self.company)
        self.assertEqual(invoice.currency, "EUR")
        self.assertEqual(invoice.subtotal, Decimal("2450.00"))
        self.assertEqual(invoice.tax_amount, Decimal("446.50"))
        self.assertEqual(invoice.total_amount, Decimal("2896.50"))

        items = list(invoice.items.all().order_by("id"))
        self.assertEqual(len(items), 2)

        # Item 1: SRV-EDGE-16
        self.assertEqual(items[0].item_code, "SRV-EDGE-16")
        self.assertEqual(items[0].quantity, Decimal("5.00"))
        self.assertEqual(items[0].unit_price, Decimal("430.00"))
        self.assertEqual(items[0].subtotal, Decimal("2150.00"))
        self.assertEqual(items[0].tax_rate, Decimal("20.00"))
        self.assertEqual(items[0].tax_amount, Decimal("430.00"))
        self.assertEqual(items[0].total_price, Decimal("2580.00"))

        # Item 2: DOC-COMP-SUB
        self.assertEqual(items[1].item_code, "DOC-COMP-SUB")
        self.assertEqual(items[1].quantity, Decimal("5.00"))
        self.assertEqual(items[1].unit_price, Decimal("60.00"))
        self.assertEqual(items[1].subtotal, Decimal("300.00"))
        self.assertEqual(items[1].tax_rate, Decimal("5.50"))
        self.assertEqual(items[1].tax_amount, Decimal("16.50"))
        self.assertEqual(items[1].total_price, Decimal("316.50"))

        # Tax components
        tax_lines = list(invoice.tax_lines.all().order_by("id"))
        self.assertEqual(len(tax_lines), 2)
        self.assertEqual(tax_lines[0].tax_rate, Decimal("20.00"))
        self.assertEqual(tax_lines[0].tax_amount, Decimal("430.00"))
        self.assertEqual(tax_lines[1].tax_rate, Decimal("5.50"))
        self.assertEqual(tax_lines[1].tax_amount, Decimal("16.50"))

    def test_save_with_missing_and_zero_rates(self):
        """Test saving line items with genuinely absent rates and explicit 0% tax."""
        schema = InvoiceExtractionSchema(
            invoice_number="INV-ZERO-990",
            invoice_date="2026-10-14",
            vendor=VendorExtraction(name="Zero Tax Vendor"),
            financials=FinancialTotalsExtraction(
                currency="USD",
                subtotal="500.00",
                tax_amount="0.00",
                total_amount="500.00",
            ),
            line_items=[
                LineItemExtraction(
                    description="Exempt Service",
                    quantity="1",
                    unit_price="250.00",
                    total_price="250.00",
                    tax_rate="0.00",
                    tax_amount="0.00",
                ),
                LineItemExtraction(
                    description="Unspecified Rate Item",
                    quantity="1",
                    unit_price="250.00",
                    total_price="250.00",
                    tax_rate=None,  # genuinely absent
                    tax_amount="0.00",
                ),
            ],
        )

        validation_result = validate_invoice(schema)
        save_result = self.saver.save(
            validation_result=validation_result,
            company=self.company,
            user=self.user,
        )
        self.assertTrue(save_result["success"])

        invoice = Invoice.objects.get(invoice_number="INV-ZERO-990", company=self.company)
        items = list(invoice.items.all().order_by("id"))
        self.assertEqual(items[0].tax_rate, Decimal("0.00"))
        self.assertEqual(items[1].tax_rate, Decimal("0.00"))

    def test_save_with_malformed_tax_rate_raises_error(self):
        """
        Do not silently convert malformed tax rates (e.g. 'N/A') to zero if it could affect calculation.
        Directly calling save with malformed tax rate raises InvoiceSaverError.
        """
        raw_norm = {
            "invoice_number": "INV-MALFORMED-1",
            "currency": "USD",
            "subtotal": 100.0,
            "tax_amount": 20.0,
            "total_amount": 120.0,
            "vendor": {"name": "Malformed Rate Vendor"},
            "line_items": [
                {
                    "description": "Item with N/A tax rate",
                    "quantity": 1.0,
                    "unit_price": 100.0,
                    "total_price": 100.0,
                    "tax_rate": "N/A",  # Malformed rate
                    "tax_amount": 20.0,
                }
            ],
        }

        from invoices.invoice_validator import ValidationResult
        val_result = ValidationResult(
            is_valid=False,
            status="FAILED",
            confidence_score=50.0,
            anomalies_detected=True,
            normalized_data=raw_norm,
        )

        with self.assertRaises(InvoiceSaverError) as cm:
            self.saver.save(
                validation_result=val_result,
                company=self.company,
                user=self.user,
            )
        self.assertIn("Malformed tax rate 'N/A'", str(cm.exception))

        # Atomicity check: verify no partial invoice was saved
        self.assertFalse(Invoice.objects.filter(invoice_number="INV-MALFORMED-1").exists())

    def test_save_idempotency_and_update(self):
        """Saving the same invoice again with updated items updates cleanly without duplication."""
        schema = InvoiceExtractionSchema(
            invoice_number="INV-IDEMP-01",
            invoice_date="2026-10-14",
            vendor=VendorExtraction(name="Idempotency Vendor"),
            financials=FinancialTotalsExtraction(
                currency="USD",
                subtotal="100.00",
                tax_amount="5.00",
                total_amount="105.00",
            ),
            line_items=[
                LineItemExtraction(
                    description="Consulting Hour",
                    quantity="1",
                    unit_price="100.00",
                    total_price="100.00",
                    tax_rate="5%",
                    tax_amount="5.00",
                )
            ],
        )

        val_result = validate_invoice(schema)
        res1 = self.saver.save(validation_result=val_result, company=self.company, user=self.user)
        self.assertTrue(res1["success"])
        inv1 = Invoice.objects.get(invoice_number="INV-IDEMP-01", company=self.company)
        self.assertEqual(inv1.items.count(), 1)

        # Save again with update_existing=True
        res2 = self.saver.save(validation_result=val_result, company=self.company, user=self.user, update_existing=True)
        self.assertTrue(res2["success"])
        inv2 = Invoice.objects.get(invoice_number="INV-IDEMP-01", company=self.company)
        self.assertEqual(inv1.id, inv2.id)
        self.assertEqual(inv2.items.count(), 1)
