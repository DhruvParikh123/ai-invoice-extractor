"""
Unit tests for invoice extraction, normalization, and validation fixes.
Specifically covers fallback order number resolution, unit price derivation,
and regression safety for document #24 and general invoices.
"""

from decimal import Decimal
from django.test import TestCase
from django.utils import timezone
from django.contrib.auth import get_user_model
from companies.models import Company

User = get_user_model()
from invoices.models import Invoice, InvoiceItem
from invoices.schemas import (
    InvoiceExtractionSchema,
    LineItemExtraction,
    FinancialTotalsExtraction,
    VendorExtraction,
    CustomerExtraction,
)
from invoices.invoice_validator import (
    InvoiceValidator,
    extract_order_number,
    validate_invoice,
)
from invoices.invoice_saver import InvoiceSaver


class ExtractionValidationFixesTestCase(TestCase):
    """Automated test suite verifying the 9 requirements in Requirement J."""

    def setUp(self):
        self.validator = InvoiceValidator()
        self.company = Company.objects.create(
            name="Test Enterprise Inc.",
            default_currency="EUR",
        )
        self.user = User.objects.create_user(
            username="testuser",
            email="testuser@example.com",
            password="TestPassword123!",
            company=self.company,
        )

    def test_1_explicit_invoice_number_remains_unchanged(self):
        """1. Explicit invoice number remains unchanged even if order number pattern exists."""
        data = {
            "invoice_number": "INV-2026-99",
            "invoice_date": "2026-10-01",
            "raw_ocr_text": "Header info\nOrder Number: 102\nSome notes",
            "vendor": {"name": "Vendor A"},
            "financials": {"total_amount": "100.00", "currency": "USD"},
            "line_items": [
                {"description": "Widget", "quantity": "1", "unit_price": "100.00", "total_price": "100.00"}
            ],
        }
        res = self.validator.validate(data)
        self.assertEqual(res.normalized_data["invoice_number"], "INV-2026-99")
        self.assertIn("INVOICE_NUMBER_PRESENT", res.checks_passed)
        anomaly_rules = [a.rule for a in res.anomalies]
        self.assertNotIn("MISSING_INVOICE_NUMBER", anomaly_rules)

    def test_2_missing_invoice_number_with_order_number_fallback(self):
        """2. Missing invoice number + 'Order Number: 102' -> invoice_number = '102'."""
        patterns = [
            "Order Number: 102",
            "Order No: 102",
            "Order #: 102",
            "Order # 102",
            "Order No. 102",
            "Order #102",
            "Order#: 102",
        ]
        for pattern_text in patterns:
            with self.subTest(pattern=pattern_text):
                data = {
                    "invoice_number": None,
                    "invoice_date": "2026-10-01",
                    "raw_ocr_text": f"Company Ltd\n{pattern_text}\nNovember 12, 2016",
                    "vendor": {"name": "Vendor A"},
                    "financials": {"total_amount": "50.00", "currency": "EUR"},
                    "line_items": [
                        {"description": "Item", "quantity": "1", "unit_price": "50.00", "total_price": "50.00"}
                    ],
                }
                res = self.validator.validate(data)
                self.assertEqual(res.normalized_data["invoice_number"], "102")
                self.assertIn("INVOICE_NUMBER_PRESENT", res.checks_passed)
                anomaly_rules = [a.rule for a in res.anomalies]
                self.assertNotIn("MISSING_INVOICE_NUMBER", anomaly_rules)

    def test_3_missing_invoice_number_no_order_number(self):
        """3. Missing invoice number with no order number -> remains None with MISSING_INVOICE_NUMBER anomaly."""
        data = {
            "invoice_number": None,
            "invoice_date": "2026-10-01",
            "raw_ocr_text": "Company Ltd\nNo identifier here\nNovember 12, 2016",
            "vendor": {"name": "Vendor A"},
            "financials": {"total_amount": "50.00", "currency": "EUR"},
            "line_items": [
                {"description": "Item", "quantity": "1", "unit_price": "50.00", "total_price": "50.00"}
            ],
        }
        res = self.validator.validate(data)
        self.assertIsNone(res.normalized_data["invoice_number"])
        self.assertNotIn("INVOICE_NUMBER_PRESENT", res.checks_passed)
        anomaly_rules = [a.rule for a in res.anomalies]
        self.assertIn("MISSING_INVOICE_NUMBER", anomaly_rules)

    def test_4_missing_unit_price_derived_from_total_and_quantity(self):
        """4. Missing unit price + quantity + total -> unit price is safely derived."""
        data = {
            "invoice_number": "INV-100",
            "invoice_date": "2026-10-01",
            "vendor": {"name": "Vendor A"},
            "financials": {"total_amount": "100.00", "currency": "USD"},
            "line_items": [
                {"description": "Item 1", "quantity": "4", "unit_price": "0", "total_price": "100.00"}
            ],
        }
        res = self.validator.validate(data)
        item = res.normalized_data["line_items"][0]
        self.assertEqual(item["unit_price"], 25.0)
        self.assertEqual(item["total_price"], 100.0)
        # Verify no unit-price-zero warning
        self.assertFalse(any("unit price 0" in w for w in res.warnings))
        # Verify math reconciled
        anomaly_rules = [a.rule for a in res.anomalies]
        self.assertNotIn("LINE_ITEM_TOTAL_MISMATCH", anomaly_rules)

    def test_5_existing_valid_unit_price_not_overwritten(self):
        """5. Existing valid unit price is not overwritten."""
        data = {
            "invoice_number": "INV-100",
            "invoice_date": "2026-10-01",
            "vendor": {"name": "Vendor A"},
            "financials": {"total_amount": "30.00", "currency": "USD"},
            "line_items": [
                {"description": "Item 1", "quantity": "2", "unit_price": "15.00", "total_price": "30.00"}
            ],
        }
        res = self.validator.validate(data)
        item = res.normalized_data["line_items"][0]
        self.assertEqual(item["unit_price"], 15.0)

    def test_6_quantity_zero_does_not_cause_division_by_zero(self):
        """6. Quantity zero does not cause division-by-zero."""
        data = {
            "invoice_number": "INV-100",
            "invoice_date": "2026-10-01",
            "vendor": {"name": "Vendor A"},
            "financials": {"total_amount": "50.00", "currency": "USD"},
            "line_items": [
                {"description": "Special Service", "quantity": "0", "unit_price": "0", "total_price": "50.00"}
            ],
        }
        # Must execute without ZeroDivisionError
        res = self.validator.validate(data)
        item = res.normalized_data["line_items"][0]
        self.assertEqual(item["quantity"], 0.0)
        self.assertEqual(item["unit_price"], 0.0)

    def test_7_genuine_line_item_total_mismatch_still_detected(self):
        """7. Genuine line-item total mismatch is still detected."""
        data = {
            "invoice_number": "INV-100",
            "invoice_date": "2026-10-01",
            "vendor": {"name": "Vendor A"},
            "financials": {"total_amount": "80.00", "currency": "USD"},
            "line_items": [
                {"description": "Item Mismatch", "quantity": "2", "unit_price": "10.00", "total_price": "50.00"}
            ],
        }
        res = self.validator.validate(data)
        anomaly_rules = [a.rule for a in res.anomalies]
        self.assertIn("LINE_ITEM_TOTAL_MISMATCH", anomaly_rules)
        self.assertTrue(res.anomalies_detected)

    def test_8_existing_raw_ocr_and_ai_data_not_modified(self):
        """8. Existing raw OCR and raw AI schema data are not mutated."""
        schema = InvoiceExtractionSchema(
            invoice_number=None,
            invoice_date="2026-10-01",
            raw_ocr_text="Header\nOrder Number: 102\nFooter",
            vendor=VendorExtraction(name="Vendor X"),
            financials=FinancialTotalsExtraction(total_amount="36.00", currency="EUR"),
            line_items=[
                LineItemExtraction(
                    description="Item X",
                    quantity="3",
                    unit_price=None,
                    total_price="36.00",
                )
            ],
        )

        res = self.validator.validate(schema)

        # Raw schema fields remain untouched
        self.assertIsNone(schema.invoice_number)
        self.assertIsNone(schema.line_items[0].unit_price)
        self.assertEqual(schema.raw_ocr_text, "Header\nOrder Number: 102\nFooter")

        # Normalized data has the resolved values
        self.assertEqual(res.normalized_data["invoice_number"], "102")
        self.assertEqual(res.normalized_data["line_items"][0]["unit_price"], 12.0)

    def test_9_document_24_sample_structure(self):
        """
        9. The sample structure from document #24 produces:
           - invoice_number = '102'
           - unit prices 12.00 and 9.54
           - no MISSING_INVOICE_NUMBER anomaly
           - no false unit-price-zero warnings
           - status = PASSED
           - confidence score = 100.0%
        """
        doc24_data = {
            "invoice_number": None,
            "invoice_date": "November 12, 2016",
            "purchase_order_number": "102",
            "raw_ocr_text": (
                "123 Main Street\nAnytown, US 12345\nCOMPANY NAME\n"
                "Ship To:\nINVOICE\nJohn Doe\nOrder Number: 102\n"
                "Order Date: November 12, 2016\n"
                "Product Quantity Tax rate VAT Total\n"
                "Flying Ninja 3 21% €6.25 €36.00\n"
                "Woo Album #2 2 6% €1.08 €19.08\n"
                "Shipping €6.05\nTotal €61.13"
            ),
            "vendor": {
                "name": "COMPANY NAME",
                "email": "info@company.com",
                "phone": "(555) 555-5555",
                "tax_id": "56248509122",
                "address": "123 Main Street, Anytown, US 12345",
            },
            "customer": {
                "name": "John Doe",
                "address": "This Company, Elm Street 456, Anytown, 1234AA, United States (US)",
            },
            "financials": {
                "currency": "€",
                "total_amount": "€61.13",
                "shipping_amount": "€6.05",
            },
            "line_items": [
                {
                    "description": "Flying Ninja",
                    "quantity": "3",
                    "tax_rate": "21%",
                    "tax_amount": "€6.25",
                    "total_price": "€36.00",
                    "unit_price": "0",
                },
                {
                    "description": "Woo Album #2",
                    "quantity": "2",
                    "tax_rate": "6%",
                    "tax_amount": "€1.08",
                    "total_price": "€19.08",
                    "unit_price": "0",
                },
            ],
        }

        res = self.validator.validate(doc24_data)

        # Assert status and audit report
        self.assertTrue(res.is_valid)
        self.assertEqual(res.status, "PASSED")
        self.assertFalse(res.anomalies_detected)
        self.assertEqual(len(res.anomalies), 0)
        self.assertEqual(len(res.warnings), 0)
        self.assertEqual(res.confidence_score, 100.0)

        # Assert normalized fields
        norm = res.normalized_data
        self.assertEqual(norm["invoice_number"], "102")
        self.assertEqual(norm["vendor"]["name"], "COMPANY NAME")
        self.assertEqual(norm["currency"], "EUR")
        self.assertEqual(norm["total_amount"], 61.13)

        items = norm["line_items"]
        self.assertEqual(len(items), 2)
        # Item 1
        self.assertEqual(items[0]["description"], "Flying Ninja")
        self.assertEqual(items[0]["quantity"], 3.0)
        self.assertEqual(items[0]["unit_price"], 12.00)
        self.assertEqual(items[0]["total_price"], 36.00)
        # Item 2
        self.assertEqual(items[1]["description"], "Woo Album #2")
        self.assertEqual(items[1]["quantity"], 2.0)
        self.assertEqual(items[1]["unit_price"], 9.54)
        self.assertEqual(items[1]["total_price"], 19.08)

    def test_10_database_persistence_persists_corrected_data(self):
        """Database persistence saves normalized invoice_number and derived unit prices."""
        doc24_data = {
            "invoice_number": None,
            "invoice_date": "2016-11-12",
            "purchase_order_number": "102",
            "raw_ocr_text": "INVOICE\nOrder Number: 102\nTotal €61.13",
            "vendor": {"name": "COMPANY NAME"},
            "customer": {"name": "John Doe"},
            "financials": {"currency": "€", "total_amount": "61.13"},
            "line_items": [
                {"description": "Flying Ninja", "quantity": "3", "total_price": "36.00", "unit_price": "0"},
                {"description": "Woo Album #2", "quantity": "2", "total_price": "19.08", "unit_price": "0"},
            ],
        }

        validation_result = self.validator.validate(doc24_data)
        saver = InvoiceSaver(validator=self.validator)
        save_res = saver.save(
            validation_result=validation_result,
            company=self.company,
            user=self.user,
        )

        self.assertTrue(save_res["success"])
        self.assertEqual(save_res["invoice_number"], "102")
        self.assertEqual(save_res["total_amount"], 61.13)
        self.assertEqual(save_res["currency"], "EUR")

        # Verify database records
        invoice = Invoice.objects.get(pk=save_res["invoice_id"])
        self.assertEqual(invoice.invoice_number, "102")
        self.assertEqual(invoice.vendor.name, "COMPANY NAME")
        self.assertEqual(invoice.total_amount, Decimal("61.13"))
        self.assertEqual(invoice.currency, "EUR")
        self.assertFalse(invoice.ai_anomaly_detected)

        items = list(invoice.items.order_by("id"))
        self.assertEqual(len(items), 2)

        self.assertEqual(items[0].description, "Flying Ninja")
        self.assertEqual(items[0].quantity, Decimal("3.00"))
        self.assertEqual(items[0].unit_price, Decimal("12.00"))
        self.assertEqual(items[0].total_price, Decimal("36.00"))

        self.assertEqual(items[1].description, "Woo Album #2")
        self.assertEqual(items[1].quantity, Decimal("2.00"))
        self.assertEqual(items[1].unit_price, Decimal("9.54"))
        self.assertEqual(items[1].total_price, Decimal("19.08"))

    def test_11_explicit_invoice_number_takes_priority_over_order_number(self):
        """Explicit invoice number always takes priority over any order number pattern in OCR."""
        doc = {
            "invoice_number": "EXPLICIT-INV-777",
            "invoice_date": "2026-10-01",
            "raw_ocr_text": "Order Number: 102\nOrder #: 999\nOrder Number #888",
            "notes": "Order No: 555",
            "purchase_order_number": "102",
            "vendor": {"name": "Test Vendor"},
            "financials": {"total_amount": "50.00", "currency": "USD"},
            "line_items": [{"description": "Item", "quantity": "1", "unit_price": "50.00", "total_price": "50.00"}],
        }
        res = self.validator.validate(doc)
        self.assertEqual(res.normalized_data["invoice_number"], "EXPLICIT-INV-777")
        self.assertIn("INVOICE_NUMBER_PRESENT", res.checks_passed)

    def test_12_order_number_fallback_variants(self):
        """Verify each required pattern: 'Order Number: 102', 'Order No: 102', 'Order #: 102', 'Order Number #102'."""
        required_patterns = [
            ("Order Number: 102", "102"),
            ("Order No: 102", "102"),
            ("Order #: 102", "102"),
            ("Order Number #102", "102"),
            ("Order # 102", "102"),
            ("Order No. 102", "102"),
            ("Order: 102", "102"),
            ("Order #102", "102"),
        ]
        for pattern_str, expected in required_patterns:
            with self.subTest(pattern=pattern_str):
                doc = {
                    "invoice_number": None,
                    "invoice_date": "2026-10-01",
                    "raw_ocr_text": f"Supplier Inc.\n{pattern_str}\nSome footer",
                    "vendor": {"name": "Test Vendor"},
                    "financials": {"total_amount": "40.00", "currency": "EUR"},
                    "line_items": [{"description": "Item", "quantity": "1", "unit_price": "40.00", "total_price": "40.00"}],
                }
                res = self.validator.validate(doc)
                self.assertEqual(res.normalized_data["invoice_number"], expected)
                self.assertIn("INVOICE_NUMBER_PRESENT", res.checks_passed)
                anomaly_rules = [a.rule for a in res.anomalies]
                self.assertNotIn("MISSING_INVOICE_NUMBER", anomaly_rules)

    def test_13_no_usable_fallback_keeps_missing_invoice_number_behavior(self):
        """When no invoice number and no order number exists, MISSING_INVOICE_NUMBER is flagged."""
        doc = {
            "invoice_number": None,
            "invoice_date": "2026-10-01",
            "raw_ocr_text": "Supplier Inc.\nReceipt details\nOrder Date: November 12, 2016\nTotal: $40.00",
            "vendor": {"name": "Test Vendor"},
            "financials": {"total_amount": "40.00", "currency": "EUR"},
            "line_items": [{"description": "Item", "quantity": "1", "unit_price": "40.00", "total_price": "40.00"}],
        }
        res = self.validator.validate(doc)
        self.assertIsNone(res.normalized_data["invoice_number"])
        self.assertNotIn("INVOICE_NUMBER_PRESENT", res.checks_passed)
        anomaly_rules = [a.rule for a in res.anomalies]
        self.assertIn("MISSING_INVOICE_NUMBER", anomaly_rules)

    def test_14_pipeline_normalizes_before_validation_and_preserves_raw_schema(self):
        """Test DocumentProcessingService fallback resolution happens before validation and preserves raw_schema."""
        from unittest.mock import MagicMock
        from documents.models import InvoiceDocument
        from documents.services.processing_service import DocumentProcessingService
        from django.core.files.uploadedfile import SimpleUploadedFile

        doc_file = SimpleUploadedFile("invoice_test.pdf", b"%PDF-1.4 test content", content_type="application/pdf")
        document = InvoiceDocument.objects.create(
            file=doc_file,
            file_name="invoice_test.pdf",
            file_type="application/pdf",
            file_size=len(b"%PDF-1.4 test content"),
            status=InvoiceDocument.ProcessingStatus.UPLOADED,
            uploaded_by=self.user,
        )

        mock_ocr = MagicMock()
        mock_ocr.extract_text_and_layout.return_value = {
            "full_text": "COMPANY NAME\nOrder Number: 102\nTotal: €61.13",
            "page_count": 1,
            "total_lines": 3,
            "average_confidence": 0.99,
        }

        mock_ai = MagicMock()
        extracted_from_gemini = InvoiceExtractionSchema(
            invoice_number=None,
            invoice_date="2016-11-12",
            raw_ocr_text="COMPANY NAME\nOrder Number: 102\nTotal: €61.13",
            purchase_order_number="102",
            vendor=VendorExtraction(name="COMPANY NAME"),
            financials=FinancialTotalsExtraction(total_amount="61.13", currency="EUR"),
            line_items=[
                LineItemExtraction(description="Flying Ninja", quantity="3", total_price="36.00", unit_price="0"),
                LineItemExtraction(description="Woo Album #2", quantity="2", total_price="19.08", unit_price="0"),
            ],
        )
        mock_ai.extract_from_ocr_text.return_value = extracted_from_gemini

        service = DocumentProcessingService(
            ocr_service=mock_ocr,
            ai_service=mock_ai,
            validator=self.validator,
            saver=InvoiceSaver(validator=self.validator),
        )

        result = service.process_document(
            document=document,
            company=self.company,
            user=self.user,
            force_reprocess_ocr=True,
        )

        self.assertTrue(result["success"])
        self.assertEqual(result["invoice"]["invoice_number"], "102")

        document.refresh_from_db()
        # Verify raw schema preserved untouched (invoice_number is None in raw_schema)
        self.assertIsNone(document.ai_raw_data["raw_schema"].get("invoice_number"))
        # Verify extracted invoice and validation received the resolved number
        self.assertEqual(document.ai_raw_data["extracted_invoice"]["invoice_number"], "102")
        self.assertEqual(document.ai_raw_data["validation"]["normalized_data"]["invoice_number"], "102")
        self.assertFalse(document.ai_raw_data["validation"]["anomalies_detected"])
