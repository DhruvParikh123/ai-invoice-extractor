from decimal import Decimal
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework import status
# pyrefly: ignore [missing-import]
from .models import Invoice, InvoiceItem, InvoiceReviewHistory, InvoiceComment
# pyrefly: ignore [missing-import]
from .schemas import (
    InvoiceExtractionSchema,
    VendorExtraction,
    CustomerExtraction,
    LineItemExtraction,
    FinancialTotalsExtraction,
    PaymentInfoExtraction,
)


class InvoiceExtractionSchemaTestCase(TestCase):
    """Unit tests for the Invoice Extraction Schema."""

    def test_default_schema_instantiation(self):
        """Test creating an empty extraction schema with defaults."""
        schema = InvoiceExtractionSchema()
        self.assertIsNone(schema.invoice_number)
        self.assertIsNone(schema.invoice_date)
        self.assertEqual(len(schema.line_items), 0)
        self.assertIsInstance(schema.vendor, VendorExtraction)
        self.assertIsInstance(schema.customer, CustomerExtraction)
        self.assertIsInstance(schema.financials, FinancialTotalsExtraction)
        self.assertIsInstance(schema.payment, PaymentInfoExtraction)

    def test_full_invoice_extraction_parsing(self):
        """Test populating schema with realistic extracted invoice data."""
        data = {
            "invoice_number": "INV-0852",
            "invoice_date": "09/01/2019",
            "due_date": "09/02/2019",
            "vendor": {
                "name": "John Doe",
                "address": "8 Elm Street, Cambridge, CB14DH, United Kingdom",
                "email": "johndoe@email.com",
                "phone": "+44 1234 567890",
            },
            "customer": {
                "name": "Jane Doe",
                "address": "9 Elm Street, London, LB15FH, United Kingdom",
                "email": "janedoe@email.com",
            },
            "line_items": [
                {
                    "description": "Test product #1",
                    "quantity": "1",
                    "unit_price": "0",
                    "total_price": "15",
                },
                {
                    "description": "Test product #2",
                    "quantity": "1",
                    "unit_price": "7",
                    "total_price": "18",
                },
            ],
            "financials": {
                "currency": "USD",
                "subtotal": "100.00",
                "tax_amount": "10.00",
                "shipping_amount": "5.00",
                "total_amount": "115.00",
            },
            "payment": {
                "payment_terms": "Due on receipt",
                "paid_status": "No",
            },
            "notes": "Thank you for your business.",
        }

        schema = InvoiceExtractionSchema(**data)
        self.assertEqual(schema.invoice_number, "INV-0852")
        self.assertEqual(schema.vendor.name, "John Doe")
        self.assertEqual(schema.customer.name, "Jane Doe")
        self.assertEqual(len(schema.line_items), 2)
        self.assertEqual(schema.line_items[0].description, "Test product #1")
        self.assertEqual(schema.line_items[0].total_price, "15")
        self.assertEqual(schema.financials.total_amount, "115.00")
        self.assertEqual(schema.payment.payment_terms, "Due on receipt")

    def test_no_calculation_enforced(self):
        """
        Verify that no mathematical calculations or arithmetic consistency are enforced.
        Extraction captures raw stated document values directly without errors.
        """
        mismatched_data = {
            "invoice_number": "RAW-999",
            "line_items": [
                # Notice 2 * 10 is 20, but invoice printed 50
                {"description": "Raw Service", "quantity": "2", "unit_price": "10.00", "total_price": "50.00"},
            ],
            # Total does not equal line item total; must be accepted as extracted without calculation
            "financials": {
                "subtotal": "50.00",
                "tax_amount": "7.00",
                "total_amount": "999.00",
            },
        }

        # Should validate without throwing any validation or calculation errors
        schema = InvoiceExtractionSchema(**mismatched_data)
        self.assertEqual(schema.line_items[0].total_price, "50.00")
        self.assertEqual(schema.financials.total_amount, "999.00")

    def test_json_schema_generation(self):
        """Ensure valid JSON schema is produced for LLM tool calling / structured outputs."""
        json_schema = InvoiceExtractionSchema.get_json_schema()
        self.assertIn("properties", json_schema)
        self.assertIn("invoice_number", json_schema["properties"])
        self.assertIn("line_items", json_schema["properties"])
        self.assertIn("financials", json_schema["properties"])

    def test_to_dict_and_to_json(self):
        """Test dictionary and JSON export helpers."""
        schema = InvoiceExtractionSchema(
            invoice_number="INV-123",
            financials={"total_amount": "250.00"},
        )
        d = schema.to_dict()
        self.assertIsInstance(d, dict)
        self.assertEqual(d["invoice_number"], "INV-123")

        j = schema.to_json()
        self.assertIsInstance(j, str)
        self.assertIn('"invoice_number": "INV-123"', j)


class InvoiceValidatorTestCase(TestCase):
    """Test InvoiceValidator with exact Gemini output and edge cases."""

    def test_validate_exact_gemini_output(self):
        """Test validator with the exact Gemini output from test_invoice.png."""
        # pyrefly: ignore [missing-import]
        from .invoice_validator import InvoiceValidator

        gemini_output = {
            "invoice_number": "0852",
            "invoice_date": "09/01/2019",
            "due_date": "09/02/2019",
            "vendor": {
                "name": "Joh Doe",
                "address": "8 Elm Street, Cambridge, CB14DH, United Kingdom",
                "email": "johndoe@email.com",
            },
            "customer": {
                "name": "Jane Doe",
                "address": "9 Elm Street, London, LB15FH, United Kingdom",
                "email": "janedoe@email.com",
            },
            "line_items": [
                {"description": "Test product #1", "quantity": "1", "unit_price": "0", "total_price": "15"},
                {"description": "Test product #2", "quantity": "1", "unit_price": "7", "total_price": "18"},
                {"description": "Test product #3", "quantity": "1", "unit_price": "14", "total_price": "21"},
                {"description": "Test product #4", "quantity": "1", "unit_price": "21", "total_price": "24"},
            ],
            "financials": {
                "currency": "$",
                "subtotal": "$100.00",
                "tax_amount": "$10.00",
                "tax_rate": "10%",
                "shipping_amount": "$5.00",
                "total_amount": "$115.00",
            },
            "payment": {
                "payment_terms": "Due on receipt",
                "paid_status": "No",
            },
            "notes": "you for your business.",
        }

        validator = InvoiceValidator()
        result = validator.validate(gemini_output)

        self.assertTrue(result.is_valid)
        self.assertEqual(result.status, "WARNING")
        self.assertGreater(result.confidence_score, 80.0)
        self.assertTrue(result.anomalies_detected)

        # Check passed math
        self.assertIn("GRAND_TOTAL_MATH_RECONCILED", result.checks_passed)
        self.assertIn("TAX_PERCENTAGE_RECONCILED", result.checks_passed)
        self.assertIn("INVOICE_NUMBER_PRESENT", result.checks_passed)

        # Check flagged anomalies
        anomaly_rules = [a.rule for a in result.anomalies]
        self.assertIn("LINE_ITEM_TOTAL_MISMATCH", anomaly_rules)
        self.assertIn("SUBTOTAL_LINE_ITEMS_MISMATCH", anomaly_rules)

        # Check normalized data
        self.assertEqual(result.normalized_data["invoice_number"], "0852")
        self.assertEqual(result.normalized_data["currency"], "USD")
        self.assertEqual(result.normalized_data["total_amount"], 115.0)

    def test_validate_perfect_invoice(self):
        """Test validator on a mathematically perfect invoice without anomalies."""
        # pyrefly: ignore [missing-import]
        from .invoice_validator import validate_invoice

        perfect_data = {
            "invoice_number": "INV-1001",
            "invoice_date": "2026-10-01",
            "due_date": "2026-10-31",
            "vendor": {"name": "Acme Supplies Inc."},
            "customer": {"name": "Globex Corp"},
            "line_items": [
                {"description": "Widget A", "quantity": "2", "unit_price": "50.00", "total_price": "100.00"},
                {"description": "Widget B", "quantity": "1", "unit_price": "100.00", "total_price": "100.00"},
            ],
            "financials": {
                "currency": "USD",
                "subtotal": "200.00",
                "tax_amount": "20.00",
                "tax_rate": "10%",
                "total_amount": "220.00",
            },
        }

        result = validate_invoice(perfect_data)
        self.assertTrue(result.is_valid)
        self.assertEqual(result.status, "PASSED")
        self.assertEqual(result.confidence_score, 100.0)
        self.assertFalse(result.anomalies_detected)
        self.assertEqual(len(result.anomalies), 0)


class InvoiceReviewAPITestCase(TestCase):
    """Test suite for Invoice Human Review API (/api/invoices/<id>/review/ and /api/invoices/review/)."""

    def setUp(self):
        from rest_framework.test import APIClient
        from companies.models import Company
        from vendors.models import Vendor
        from invoices.models import Invoice, InvoiceItem

        from decimal import Decimal

        from accounts.models import User
        self.client = APIClient()
        self.company = Company.objects.create(name="Review Test Corp", default_currency="USD")
        self.user = User.objects.create_user(
            username="review_admin_runner",
            password="password123",
            role=User.Role.ADMIN,
            company=self.company,
        )
        self.client.force_authenticate(user=self.user)
        self.vendor = Vendor.objects.create(company=self.company, name="Review Vendor Ltd")

        self.invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-REV-001",
            invoice_date="2026-10-01",
            due_date="2026-10-31",
            status=Invoice.Status.PENDING_APPROVAL,
            currency="USD",
            subtotal=Decimal("100.00"),
            tax_amount=Decimal("15.00"),
            total_amount=Decimal("115.00"),
            ai_confidence_score=Decimal("95.00"),
            ai_anomaly_detected=True,
            notes="Initial AI processing flagged discrepancy",
        )
        self.item = InvoiceItem.objects.create(
            invoice=self.invoice,
            description="Consulting Service",
            quantity=Decimal("1.00"),
            unit_price=Decimal("100.00"),
            total_price=Decimal("100.00"),
        )

    def test_get_invoice_review(self):
        """Test GET /api/invoices/<id>/review/ returns invoice data and review metadata."""
        from django.urls import reverse
        from rest_framework import status

        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["invoice_number"], "INV-REV-001")
        self.assertEqual(response.data["vendor_name"], "Review Vendor Ltd")
        self.assertIn("APPROVE", response.data["allowed_actions"])
        self.assertIn("REJECT", response.data["allowed_actions"])
        self.assertEqual(len(response.data["items"]), 1)

    def test_approve_invoice(self):
        """Test POST /api/invoices/<id>/review/ with APPROVE action."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import Invoice, InvoiceReviewHistory

        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        payload = {
            "action": "APPROVE",
            "notes": "Verified by Finance Auditor",
            "clear_anomalies": True,
        }
        response = self.client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["action"], "APPROVE")
        self.assertEqual(response.data["previous_status"], Invoice.Status.PENDING_APPROVAL)
        self.assertEqual(response.data["new_status"], Invoice.Status.APPROVED)
        self.assertIn("history_id", response.data)

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, Invoice.Status.APPROVED)
        self.assertFalse(self.invoice.ai_anomaly_detected)
        self.assertIn("Verified by Finance Auditor", self.invoice.notes)

        # Verify InvoiceReviewHistory record
        history = InvoiceReviewHistory.objects.get(pk=response.data["history_id"])
        self.assertEqual(history.invoice, self.invoice)
        self.assertEqual(history.action, "APPROVE")
        self.assertEqual(history.previous_status, Invoice.Status.PENDING_APPROVAL)
        self.assertEqual(history.new_status, Invoice.Status.APPROVED)
        self.assertEqual(history.notes, "Verified by Finance Auditor")

    def test_reject_invoice(self):
        """Test POST /api/invoices/<id>/review/ with REJECT action."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import Invoice

        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        payload = {
            "action": "REJECT",
            "rejection_reason": "Duplicate invoice submission",
            "notes": "Contact vendor immediately",
        }
        response = self.client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["new_status"], Invoice.Status.REJECTED)

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, Invoice.Status.REJECTED)
        self.assertIn("Duplicate invoice submission", self.invoice.notes)

    def test_request_changes_invoice(self):
        """Test POST /api/invoices/<id>/review/ with REQUEST_CHANGES action."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import Invoice, InvoiceReviewHistory

        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        payload = {
            "action": "REQUEST_CHANGES",
            "requested_changes": "Please verify vendor tax registration number and unit price on line 1.",
            "notes": "Escalated back to AP clerk.",
        }
        response = self.client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["action"], "REQUEST_CHANGES")
        self.assertEqual(response.data["previous_status"], Invoice.Status.PENDING_APPROVAL)
        self.assertEqual(response.data["new_status"], Invoice.Status.REQUEST_CHANGES)
        self.assertIn("history_id", response.data)

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, Invoice.Status.REQUEST_CHANGES)
        self.assertIn("Requested Changes: Please verify vendor tax registration number", self.invoice.notes)

        # Verify history record
        history = InvoiceReviewHistory.objects.get(pk=response.data["history_id"])
        self.assertEqual(history.action, "REQUEST_CHANGES")
        self.assertEqual(history.previous_status, Invoice.Status.PENDING_APPROVAL)
        self.assertEqual(history.new_status, Invoice.Status.REQUEST_CHANGES)
        self.assertEqual(history.requested_changes, "Please verify vendor tax registration number and unit price on line 1.")
        self.assertEqual(history.notes, "Escalated back to AP clerk.")

    def test_review_with_field_corrections(self):
        """Test reviewer updating invoice total_amount and due_date during review."""
        from django.urls import reverse
        from rest_framework import status
        from decimal import Decimal

        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        payload = {
            "action": "APPROVE",
            "total_amount": "120.00",
            "due_date": "2026-11-15",
            "notes": "Adjusted total with approved late fee",
        }
        response = self.client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.total_amount, Decimal("120.00"))
        self.assertEqual(str(self.invoice.due_date), "2026-11-15")

        # Verify changes_made in history record
        from invoices.models import InvoiceReviewHistory
        history = InvoiceReviewHistory.objects.get(pk=response.data["history_id"])
        self.assertIn("total_amount", history.changes_made)
        self.assertIn("due_date", history.changes_made)

    def test_review_queue_listing(self):
        """Test GET /api/invoices/review/ returns invoices waiting for review."""
        from django.urls import reverse
        from rest_framework import status

        url = reverse("invoice-review-queue")
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Should include our PENDING_APPROVAL invoice
        invoice_numbers = [inv["invoice_number"] for inv in response.data.get("results", response.data)]
        self.assertIn("INV-REV-001", invoice_numbers)

    def test_submit_for_review_from_request_changes(self):
        """Test REQUEST_CHANGES -> SUBMIT_FOR_REVIEW -> PENDING_APPROVAL workflow."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import Invoice, InvoiceReviewHistory

        # Put invoice in REQUEST_CHANGES
        self.invoice.status = Invoice.Status.REQUEST_CHANGES
        self.invoice.save()

        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        
        # Verify allowed actions is strictly SUBMIT_FOR_REVIEW
        get_res = self.client.get(url)
        self.assertEqual(get_res.data["allowed_actions"], ["SUBMIT_FOR_REVIEW"])

        # Call SUBMIT_FOR_REVIEW
        payload = {
            "action": "SUBMIT_FOR_REVIEW",
            "notes": "Updated line item rates and re-uploaded supporting PO.",
        }
        response = self.client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["previous_status"], Invoice.Status.REQUEST_CHANGES)
        self.assertEqual(response.data["new_status"], Invoice.Status.PENDING_APPROVAL)

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, Invoice.Status.PENDING_APPROVAL)

        history = InvoiceReviewHistory.objects.get(pk=response.data["history_id"])
        self.assertEqual(history.action, "SUBMIT_FOR_REVIEW")
        self.assertEqual(history.previous_status, Invoice.Status.REQUEST_CHANGES)
        self.assertEqual(history.new_status, Invoice.Status.PENDING_APPROVAL)

    def test_mark_paid_from_approved(self):
        """Test APPROVED -> MARK_PAID -> PAID workflow."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import Invoice, InvoiceReviewHistory

        # Put invoice in APPROVED
        self.invoice.status = Invoice.Status.APPROVED
        self.invoice.save()

        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})

        # Verify allowed actions is strictly MARK_PAID
        get_res = self.client.get(url)
        self.assertEqual(get_res.data["allowed_actions"], ["MARK_PAID"])

        # Call MARK_PAID
        payload = {
            "action": "MARK_PAID",
            "notes": "Wire transfer confirmed: REF-998811.",
        }
        response = self.client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["previous_status"], Invoice.Status.APPROVED)
        self.assertEqual(response.data["new_status"], Invoice.Status.PAID)

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, Invoice.Status.PAID)

    def test_disallowed_actions_in_state_machine(self):
        """Test that actions not defined for current status are rejected with 400."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import Invoice

        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})

        # 1. PENDING_APPROVAL cannot be directly marked PAID
        res1 = self.client.post(url, {"action": "MARK_PAID"}, format="json")
        self.assertEqual(res1.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("allowed_actions", res1.data)

        # 2. REQUEST_CHANGES cannot be directly APPROVED without SUBMIT_FOR_REVIEW
        self.invoice.status = Invoice.Status.REQUEST_CHANGES
        self.invoice.save()
        res2 = self.client.post(url, {"action": "APPROVE"}, format="json")
        self.assertEqual(res2.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(res2.data["allowed_actions"], ["SUBMIT_FOR_REVIEW"])

        # 3. APPROVED cannot be REJECTED
        self.invoice.status = Invoice.Status.APPROVED
        self.invoice.save()
        res3 = self.client.post(url, {"action": "REJECT"}, format="json")
        self.assertEqual(res3.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(res3.data["allowed_actions"], ["MARK_PAID"])


class InvoiceCorrectionAPITestCase(TestCase):
    """Test suite for Invoice Correction API (/api/invoices/<id>/correct/)."""

    def setUp(self):
        from rest_framework.test import APIClient
        from decimal import Decimal
        from companies.models import Company
        from vendors.models import Vendor
        from invoices.models import Invoice, InvoiceItem
        from documents.models import InvoiceDocument

        from accounts.models import User
        self.Decimal = Decimal
        self.Invoice = Invoice
        self.client = APIClient()
        self.company = Company.objects.create(name="Globex Corp", default_currency="USD")
        self.user = User.objects.create_user(
            username="corr_admin_runner",
            password="password123",
            role=User.Role.ADMIN,
            company=self.company,
        )
        self.client.force_authenticate(user=self.user)
        self.vendor = Vendor.objects.create(company=self.company, name="Acme Supplies Inc.")

        # Create an invoice in REQUEST_CHANGES status
        self.invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-CORR-001",
            invoice_date="2026-10-01",
            due_date="2026-10-31",
            status=Invoice.Status.REQUEST_CHANGES,
            currency="USD",
            subtotal=Decimal("200.00"),
            tax_amount=Decimal("20.00"),
            discount_amount=Decimal("10.00"),
            total_amount=Decimal("210.00"),
            ai_confidence_score=Decimal("70.00"),
            ai_anomaly_detected=True,
            notes="Please correct line item price discrepancies.",
        )

        self.item1 = InvoiceItem.objects.create(
            invoice=self.invoice,
            description="Item 1 Old",
            quantity=Decimal("2.00"),
            unit_price=Decimal("50.00"),
            tax_rate=Decimal("10.00"),
            tax_amount=Decimal("10.00"),
            total_price=Decimal("110.00"),
        )
        self.item2 = InvoiceItem.objects.create(
            invoice=self.invoice,
            description="Item 2 To Remove",
            quantity=Decimal("1.00"),
            unit_price=Decimal("100.00"),
            tax_rate=Decimal("10.00"),
            tax_amount=Decimal("10.00"),
            total_price=Decimal("110.00"),
        )

        # Attach an InvoiceDocument to verify OCR and raw AI data remain unchanged
        self.doc = InvoiceDocument.objects.create(
            invoice=self.invoice,
            file_name="invoice_doc.pdf",
            status=InvoiceDocument.ProcessingStatus.COMPLETED,
            ocr_extracted_text="ORIGINAL RAW OCR TEXT - NEVER OVERWRITE",
            ai_raw_data={"raw_vendor": "Acme Supplies", "raw_total": "$210.00"},
        )

    def test_correction_allowed_on_request_changes_and_draft(self):
        """Test correction is permitted on REQUEST_CHANGES and DRAFT."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import Invoice

        url = reverse("invoice-correct", kwargs={"pk": self.invoice.id})

        # Test on REQUEST_CHANGES: update invoice_number
        payload = {"invoice_number": "INV-CORR-999"}
        response = self.client.post(url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.invoice_number, "INV-CORR-999")

        # Test on DRAFT
        self.invoice.status = Invoice.Status.DRAFT
        self.invoice.save()
        payload2 = {"notes": "Draft correction notes"}
        response2 = self.client.post(url, payload2, format="json")
        self.assertEqual(response2.status_code, status.HTTP_200_OK)

    def test_correction_blocked_on_pending_approval_approved_paid(self):
        """Test correction is restricted from non-correction statuses."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import Invoice

        url = reverse("invoice-correct", kwargs={"pk": self.invoice.id})

        for disallowed_status in [Invoice.Status.PENDING_APPROVAL, Invoice.Status.APPROVED, Invoice.Status.PAID]:
            self.invoice.status = disallowed_status
            self.invoice.save()
            res = self.client.post(url, {"invoice_number": "SHOULD-FAIL"}, format="json")
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn("error", res.data)

    def test_only_updates_provided_fields(self):
        """Test partial update only touches fields actually provided in payload."""
        from django.urls import reverse
        from rest_framework import status

        url = reverse("invoice-correct", kwargs={"pk": self.invoice.id})
        original_date = str(self.invoice.invoice_date)
        original_due_date = str(self.invoice.due_date)

        payload = {"invoice_number": "INV-PARTIAL-UPDATED"}
        response = self.client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.invoice_number, "INV-PARTIAL-UPDATED")
        self.assertEqual(str(self.invoice.invoice_date), original_date)
        self.assertEqual(str(self.invoice.due_date), original_due_date)

    def test_invoice_item_correction_and_recalculates_item_totals(self):
        """Test editing item recalculates line total without trusting client-provided item total."""
        from django.urls import reverse
        from rest_framework import status

        url = reverse("invoice-correct", kwargs={"pk": self.invoice.id})

        # Client deliberately sends false/bogus total_price: 9999.00
        payload = {
            "items": [
                {
                    "id": self.item1.id,
                    "description": "Item 1 Corrected",
                    "quantity": "3.00",
                    "unit_price": "40.00",
                    "tax_rate": "10.00",
                    "total_price": "9999.00",  # Fake total
                }
            ]
        }
        response = self.client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.item1.refresh_from_db()
        self.assertEqual(self.item1.description, "Item 1 Corrected")
        self.assertEqual(self.item1.quantity, Decimal("3.00"))
        self.assertEqual(self.item1.unit_price, Decimal("40.00"))
        # 3.00 * 40.00 = 120.00 base; 10% tax = 12.00; total = 132.00 (not 9999.00!)
        self.assertEqual(self.item1.tax_amount, Decimal("12.00"))
        self.assertEqual(self.item1.total_price, Decimal("132.00"))

    def test_add_new_item_without_id_and_remove_item(self):
        """Test adding new item (without id) and removing items using remove_item_ids."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import InvoiceItem

        url = reverse("invoice-correct", kwargs={"pk": self.invoice.id})

        payload = {
            "remove_item_ids": [self.item2.id],
            "items": [
                {
                    "description": "Brand New Item 3",
                    "quantity": "2.00",
                    "unit_price": "30.00",
                    "tax_rate": "10.00",
                }
            ],
        }
        response = self.client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # item2 must be removed
        self.assertFalse(InvoiceItem.objects.filter(id=self.item2.id).exists())

        # New item must be created
        new_item = InvoiceItem.objects.filter(invoice=self.invoice, description="Brand New Item 3").first()
        self.assertIsNotNone(new_item)
        self.assertEqual(new_item.quantity, Decimal("2.00"))
        self.assertEqual(new_item.unit_price, Decimal("30.00"))
        # 2 * 30 = 60.00; 10% tax = 6.00; total = 66.00
        self.assertEqual(new_item.tax_amount, Decimal("6.00"))
        self.assertEqual(new_item.total_price, Decimal("66.00"))

    def test_recalculate_invoice_totals_formula(self):
        """Test invoice total is recalculated as: Subtotal + Tax - Discount = Total."""
        from django.urls import reverse
        from rest_framework import status

        url = reverse("invoice-correct", kwargs={"pk": self.invoice.id})

        # Set discount to 15.00, item1 = 100 base + 10 tax, remove item2
        payload = {
            "discount_amount": "15.00",
            "remove_item_ids": [self.item2.id],
            "items": [
                {
                    "id": self.item1.id,
                    "quantity": "1.00",
                    "unit_price": "100.00",
                    "tax_rate": "10.00",
                }
            ],
        }
        response = self.client.post(url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.subtotal, Decimal("100.00"))
        self.assertEqual(self.invoice.tax_amount, Decimal("10.00"))
        self.assertEqual(self.invoice.discount_amount, Decimal("15.00"))
        # 100.00 + 10.00 - 15.00 = 95.00
        self.assertEqual(self.invoice.total_amount, Decimal("95.00"))

    def test_revalidate_after_correction_and_preserves_raw_ai_ocr(self):
        """Test revalidation updates AI fields on invoice without modifying raw OCR or document AI data."""
        from django.urls import reverse
        from rest_framework import status

        url = reverse("invoice-correct", kwargs={"pk": self.invoice.id})

        # Send mathematically sound correction
        payload = {
            "discount_amount": "0.00",
            "remove_item_ids": [self.item2.id],
            "items": [
                {
                    "id": self.item1.id,
                    "description": "Widget A",
                    "quantity": "2.00",
                    "unit_price": "50.00",
                    "tax_rate": "10.00",
                }
            ],
        }
        response = self.client.post(url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        self.invoice.refresh_from_db()
        # Confidence score was updated by validation service
        self.assertGreater(self.invoice.ai_confidence_score, Decimal("80.00"))
        self.assertFalse(self.invoice.ai_anomaly_detected)

        # Raw document OCR & ai_raw_data MUST remain completely untouched
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.ocr_extracted_text, "ORIGINAL RAW OCR TEXT - NEVER OVERWRITE")
        self.assertEqual(self.doc.ai_raw_data, {"raw_vendor": "Acme Supplies", "raw_total": "$210.00"})

    def test_correction_history_stores_changes_json(self):
        """Test InvoiceReviewHistory has changes JSON field containing detailed audit."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import InvoiceReviewHistory

        url = reverse("invoice-correct", kwargs={"pk": self.invoice.id})

        payload = {
            "invoice_number": "INV-NEW-NUMBER",
            "correction_notes": "Corrected supplier invoice code and item unit rate",
            "items": [
                {
                    "id": self.item1.id,
                    "quantity": "2.00",
                    "unit_price": "60.00",
                    "tax_rate": "10.00",
                }
            ],
        }
        response = self.client.post(url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        history = InvoiceReviewHistory.objects.get(pk=response.data["history_id"])
        self.assertEqual(history.action, "CORRECTION")
        self.assertIsInstance(history.changes, dict)
        self.assertIn("fields_updated", history.changes)
        self.assertIn("items_updated", history.changes)
        self.assertIn("totals_after", history.changes)
        self.assertIn("validation_after_correction", history.changes)
        self.assertEqual(history.changes["fields_updated"]["invoice_number"]["to"], "INV-NEW-NUMBER")

    def test_submit_corrected_invoice_and_improved_submit_validation(self):
        """Test submitting corrected invoice transitions to PENDING_APPROVAL if valid, or blocks if invalid."""
        from django.urls import reverse
        from rest_framework import status

        url = reverse("invoice-correct", kwargs={"pk": self.invoice.id})

        # 1. Valid correction with submit_for_review: True
        valid_payload = {
            "invoice_number": "INV-READY-FOR-REVIEW",
            "submit_for_review": True,
            "remove_item_ids": [self.item2.id],
            "discount_amount": "0.00",
            "items": [
                {
                    "id": self.item1.id,
                    "quantity": "2.00",
                    "unit_price": "50.00",
                    "tax_rate": "10.00",
                }
            ],
        }
        response = self.client.post(url, valid_payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["action"], "SUBMIT_FOR_REVIEW")
        self.assertEqual(response.data["new_status"], Invoice.Status.PENDING_APPROVAL)

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, Invoice.Status.PENDING_APPROVAL)

        # 2. Block submit_for_review if due_date is before invoice_date
        self.invoice.status = Invoice.Status.REQUEST_CHANGES
        self.invoice.save()
        invalid_payload = {
            "invoice_date": "2026-10-15",
            "due_date": "2026-10-01",  # Invalid: due_date before invoice_date
            "submit_for_review": True,
        }
        err_res = self.client.post(url, invalid_payload, format="json")
        self.assertEqual(err_res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", err_res.data)

        # 3. Direct review endpoint SUBMIT_FOR_REVIEW rejection on total <= 0
        review_url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        self.invoice.total_amount = Decimal("0.00")
        self.invoice.save()
        err_res2 = self.client.post(review_url, {"action": "SUBMIT_FOR_REVIEW"}, format="json")
        self.assertEqual(err_res2.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", err_res2.data)


class InvoiceCommentAPITestCase(TestCase):
    """Test suite for Invoice Comments, Mentions, Company Isolation, and Threaded Discussion API."""

    def setUp(self):
        from rest_framework.test import APIClient
        from django.contrib.auth import get_user_model
        from companies.models import Company
        from vendors.models import Vendor
        from invoices.models import Invoice

        User = get_user_model()
        self.company = Company.objects.create(name="Acme Corp")
        self.other_company = Company.objects.create(name="Beta Industries")

        self.user = User.objects.create_user(
            username="auditor1",
            password="password123",
            email="auditor1@example.com",
            company=self.company,
        )
        self.finance_manager = User.objects.create_user(
            username="finance_manager",
            password="password123",
            email="finance_manager@example.com",
            company=self.company,
        )
        self.other_company_user = User.objects.create_user(
            username="external_auditor",
            password="password123",
            email="external@example.com",
            company=self.other_company,
        )

        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

        self.vendor = Vendor.objects.create(company=self.company, name="Tech Supply")
        self.invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-COMM-001",
            invoice_date="2026-10-01",
            status=Invoice.Status.REQUEST_CHANGES,
            subtotal=Decimal("450.00"),
            tax_amount=Decimal("50.00"),
            discount_amount=Decimal("0.00"),
            total_amount=Decimal("500.00"),
        )
        self.invoice.refresh_from_db()
        self.other_invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-COMM-002",
            invoice_date="2026-10-02",
            status=Invoice.Status.DRAFT,
            total_amount=Decimal("300.00"),
        )
        self.other_invoice.refresh_from_db()

    def test_create_comment_with_mention(self):
        """Test POST /api/invoices/<id>/comments/ with @finance_manager mention and verify history."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import InvoiceComment, InvoiceCommentHistory

        url = reverse("invoice-comments", kwargs={"pk": self.invoice.id})
        payload = {"message": "@finance_manager Please verify this tax amount."}
        response = self.client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["message"], "@finance_manager Please verify this tax amount.")
        self.assertEqual(response.data["user_username"], "auditor1")
        self.assertFalse(response.data["resolved"])
        self.assertIn("finance_manager", response.data["mentioned_usernames"])

        # Check DB and M2M mentions
        comment = InvoiceComment.objects.get(id=response.data["id"])
        self.assertIn(self.finance_manager, comment.mentioned_users.all())

        # Check history record
        histories = comment.history.all()
        self.assertEqual(histories.count(), 1)
        self.assertEqual(histories.first().action, InvoiceCommentHistory.Action.CREATED)

    def test_get_invoice_comments(self):
        """Test GET /api/invoices/<id>/comments/ returns root comments with threaded replies."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import InvoiceComment

        root = InvoiceComment.objects.create(
            invoice=self.invoice,
            user=self.user,
            message="Top-level inquiry.",
        )
        InvoiceComment.objects.create(
            invoice=self.invoice,
            parent=root,
            user=self.finance_manager,
            message="Thread reply inquiry.",
        )

        url = reverse("invoice-comments", kwargs={"pk": self.invoice.id})
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data.get("results", response.data)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["message"], "Top-level inquiry.")
        self.assertEqual(len(results[0]["replies"]), 1)
        self.assertEqual(results[0]["replies"][0]["message"], "Thread reply inquiry.")
        self.assertEqual(results[0]["replies"][0]["user_username"], "finance_manager")

    def test_reply_to_comment_endpoint(self):
        """Test POST /api/invoices/comments/<id>/reply/."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import InvoiceComment, InvoiceCommentHistory

        root = InvoiceComment.objects.create(
            invoice=self.invoice,
            user=self.user,
            message="Can we claim tax deduction?",
        )

        url = reverse("invoice-comment-reply", kwargs={"pk": root.id})
        payload = {"message": "@auditor1 Yes, under Section 80C."}
        response = self.client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data["parent"], root.id)
        self.assertEqual(response.data["message"], "@auditor1 Yes, under Section 80C.")
        self.assertIn("auditor1", response.data["mentioned_usernames"])

        # History on parent and reply
        self.assertTrue(root.history.filter(action=InvoiceCommentHistory.Action.REPLIED).exists())
        reply_comment = InvoiceComment.objects.get(id=response.data["id"])
        self.assertTrue(reply_comment.history.filter(action=InvoiceCommentHistory.Action.CREATED).exists())

    def test_resolve_comment_endpoint(self):
        """Test PATCH /api/invoices/comments/<id>/resolve/."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import InvoiceComment, InvoiceCommentHistory

        comment = InvoiceComment.objects.create(
            invoice=self.invoice,
            user=self.user,
            message="Discrepancy in unit price.",
            resolved=False,
        )

        url = reverse("invoice-comment-resolve", kwargs={"pk": comment.id})
        response = self.client.patch(url, {"note": "Vendor confirmed updated unit price."}, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        comment.refresh_from_db()
        self.assertTrue(comment.resolved)
        self.assertEqual(comment.resolved_by, self.user)
        self.assertIsNotNone(comment.resolved_at)

        # Check history audit
        resolve_hist = comment.history.filter(action=InvoiceCommentHistory.Action.RESOLVED).first()
        self.assertIsNotNone(resolve_hist)
        self.assertIn("Vendor confirmed updated unit price.", resolve_hist.note)

    def test_unresolve_comment_endpoint(self):
        """Test PATCH /api/invoices/comments/<id>/unresolve/."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import InvoiceComment, InvoiceCommentHistory

        comment = InvoiceComment.objects.create(
            invoice=self.invoice,
            user=self.user,
            message="Line items mismatch.",
            resolved=True,
            resolved_by=self.user,
        )

        url = reverse("invoice-comment-unresolve", kwargs={"pk": comment.id})
        response = self.client.patch(url, {"note": "Reopened after secondary audit."}, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        comment.refresh_from_db()
        self.assertFalse(comment.resolved)
        self.assertIsNone(comment.resolved_by)
        self.assertIsNone(comment.resolved_at)

        # Check history audit
        unresolve_hist = comment.history.filter(action=InvoiceCommentHistory.Action.UNRESOLVED).first()
        self.assertIsNotNone(unresolve_hist)
        self.assertIn("Reopened after secondary audit.", unresolve_hist.note)

    def test_company_isolation_access_denied(self):
        """
        Verify comprehensive multi-company isolation:
        A user from Company B must NOT be able to view, modify, review, correct,
        list items, comment, reply, resolve, or unresolve Company A's invoice or anything related to it.
        """
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import InvoiceComment, InvoiceItem

        item = InvoiceItem.objects.create(
            invoice=self.invoice,
            description="Company A Confidential Line Item",
            quantity=Decimal("1.00"),
            unit_price=Decimal("450.00"),
            total_price=Decimal("450.00"),
        )

        comment = InvoiceComment.objects.create(
            invoice=self.invoice,
            user=self.user,
            message="Internal financial query.",
        )

        # Authenticate as Company B user
        self.client.force_authenticate(user=self.other_company_user)

        # ---------------------------------------------------------
        # 1. Invoice Core Endpoints (Detail, Edit, Delete) -> 404 Not Found
        # ---------------------------------------------------------
        invoice_detail_url = reverse("invoice-detail", kwargs={"pk": self.invoice.id})
        res_inv_get = self.client.get(invoice_detail_url)
        self.assertEqual(res_inv_get.status_code, status.HTTP_404_NOT_FOUND)

        res_inv_patch = self.client.patch(invoice_detail_url, {"notes": "Tampered by Company B"}, format="json")
        self.assertEqual(res_inv_patch.status_code, status.HTTP_404_NOT_FOUND)

        res_inv_delete = self.client.delete(invoice_detail_url)
        self.assertEqual(res_inv_delete.status_code, status.HTTP_404_NOT_FOUND)

        # ---------------------------------------------------------
        # 2. Invoice Review & Workflow API -> 404 Not Found
        # ---------------------------------------------------------
        review_url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        res_rev_get = self.client.get(review_url)
        self.assertEqual(res_rev_get.status_code, status.HTTP_404_NOT_FOUND)

        res_rev_post = self.client.post(review_url, {"action": "APPROVE"}, format="json")
        self.assertEqual(res_rev_post.status_code, status.HTTP_404_NOT_FOUND)

        # ---------------------------------------------------------
        # 3. Invoice Correction API -> 404 Not Found
        # ---------------------------------------------------------
        correct_url = reverse("invoice-correct", kwargs={"pk": self.invoice.id})
        res_correct = self.client.post(correct_url, {"invoice_number": "MALICIOUS-INV"}, format="json")
        self.assertEqual(res_correct.status_code, status.HTTP_404_NOT_FOUND)

        # ---------------------------------------------------------
        # 4. Invoice Line Items (List, Create, Detail, Edit, Delete) -> 404 Not Found
        # ---------------------------------------------------------
        items_url = reverse("invoice-item-list-create", kwargs={"invoice_id": self.invoice.id})
        res_items_get = self.client.get(items_url)
        self.assertEqual(res_items_get.status_code, status.HTTP_404_NOT_FOUND)

        res_item_create = self.client.post(
            items_url,
            {"description": "Unauthorized item", "quantity": 1, "unit_price": 50},
            format="json",
        )
        self.assertEqual(res_item_create.status_code, status.HTTP_404_NOT_FOUND)

        item_detail_url = reverse("invoice-item-detail-nested", kwargs={"invoice_id": self.invoice.id, "pk": item.id})
        res_item_get = self.client.get(item_detail_url)
        self.assertEqual(res_item_get.status_code, status.HTTP_404_NOT_FOUND)

        res_item_patch = self.client.patch(item_detail_url, {"description": "Hacked item"}, format="json")
        self.assertEqual(res_item_patch.status_code, status.HTTP_404_NOT_FOUND)

        res_item_delete = self.client.delete(item_detail_url)
        self.assertEqual(res_item_delete.status_code, status.HTTP_404_NOT_FOUND)

        # ---------------------------------------------------------
        # 5. List and Queue Isolation (Ensure Company A's invoice is NOT leaked)
        # ---------------------------------------------------------
        list_url = reverse("invoice-list-create")
        res_list = self.client.get(list_url)
        self.assertEqual(res_list.status_code, status.HTTP_200_OK)
        listed_ids = [inv["id"] for inv in res_list.data.get("results", res_list.data)]
        self.assertNotIn(self.invoice.id, listed_ids)

        queue_url = reverse("invoice-review-queue")
        res_queue = self.client.get(queue_url)
        self.assertEqual(res_queue.status_code, status.HTTP_200_OK)
        queue_ids = [inv["id"] for inv in res_queue.data.get("results", res_queue.data)]
        self.assertNotIn(self.invoice.id, queue_ids)

        # ---------------------------------------------------------
        # 6. Invoice Comments & Discussions -> 404 Not Found
        # ---------------------------------------------------------
        comments_url = reverse("invoice-comments", kwargs={"pk": self.invoice.id})
        res_comm_get = self.client.get(comments_url)
        self.assertEqual(res_comm_get.status_code, status.HTTP_404_NOT_FOUND)

        res_comm_post = self.client.post(comments_url, {"message": "Unauthorized comment attempt."}, format="json")
        self.assertEqual(res_comm_post.status_code, status.HTTP_404_NOT_FOUND)

        reply_url = reverse("invoice-comment-reply", kwargs={"pk": comment.id})
        res_reply = self.client.post(reply_url, {"message": "Unauthorized reply attempt."}, format="json")
        self.assertEqual(res_reply.status_code, status.HTTP_404_NOT_FOUND)

        resolve_url = reverse("invoice-comment-resolve", kwargs={"pk": comment.id})
        res_resolve = self.client.patch(resolve_url, {"note": "Unauthorized resolve attempt."}, format="json")
        self.assertEqual(res_resolve.status_code, status.HTTP_404_NOT_FOUND)

        unresolve_url = reverse("invoice-comment-unresolve", kwargs={"pk": comment.id})
        res_unresolve = self.client.patch(unresolve_url, {"note": "Unauthorized reopen attempt."}, format="json")
        self.assertEqual(res_unresolve.status_code, status.HTTP_404_NOT_FOUND)

    def test_comments_require_authentication(self):
        """Ensure anonymous/unauthenticated users cannot access comment endpoints."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import InvoiceComment

        comment = InvoiceComment.objects.create(
            invoice=self.invoice,
            user=self.user,
            message="Auth test comment.",
        )

        self.client.force_authenticate(user=None)  # Anonymous

        comments_url = reverse("invoice-comments", kwargs={"pk": self.invoice.id})
        res_get = self.client.get(comments_url)
        self.assertIn(res_get.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])

        res_post = self.client.post(comments_url, {"message": "No auth"})
        self.assertIn(res_post.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])

        reply_url = reverse("invoice-comment-reply", kwargs={"pk": comment.id})
        res_reply = self.client.post(reply_url, {"message": "No auth reply"})
        self.assertIn(res_reply.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])

        resolve_url = reverse("invoice-comment-resolve", kwargs={"pk": comment.id})
        res_resolve = self.client.patch(resolve_url, {})
        self.assertIn(res_resolve.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])

        unresolve_url = reverse("invoice-comment-unresolve", kwargs={"pk": comment.id})
        res_unresolve = self.client.patch(unresolve_url, {})
        self.assertIn(res_unresolve.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])

    def test_comments_do_not_modify_invoice(self):
        """Verify that commenting, replying, resolving, and unresolving never alter invoice financial or core data."""
        from django.urls import reverse
        from invoices.models import InvoiceComment

        # Snapshot invoice state before comment actions
        inv_before = {
            "status": self.invoice.status,
            "total_amount": self.invoice.total_amount,
            "subtotal": self.invoice.subtotal,
            "tax_amount": self.invoice.tax_amount,
            "discount_amount": self.invoice.discount_amount,
            "invoice_number": self.invoice.invoice_number,
            "invoice_date": self.invoice.invoice_date,
        }

        # 1. Post comment
        comments_url = reverse("invoice-comments", kwargs={"pk": self.invoice.id})
        res = self.client.post(comments_url, {"message": "Does this alter invoice?"}, format="json")
        comment_id = res.data["id"]

        # 2. Reply to comment
        reply_url = reverse("invoice-comment-reply", kwargs={"pk": comment_id})
        self.client.post(reply_url, {"message": "No it does not."}, format="json")

        # 3. Resolve comment
        resolve_url = reverse("invoice-comment-resolve", kwargs={"pk": comment_id})
        self.client.patch(resolve_url, {"note": "Resolved without touching invoice."}, format="json")

        # 4. Unresolve comment
        unresolve_url = reverse("invoice-comment-unresolve", kwargs={"pk": comment_id})
        self.client.patch(unresolve_url, {"note": "Reopened without touching invoice."}, format="json")

        # Refresh invoice from DB and assert every field is intact
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, inv_before["status"])
        self.assertEqual(self.invoice.total_amount, inv_before["total_amount"])
        self.assertEqual(self.invoice.subtotal, inv_before["subtotal"])
        self.assertEqual(self.invoice.tax_amount, inv_before["tax_amount"])
        self.assertEqual(self.invoice.discount_amount, inv_before["discount_amount"])
        self.assertEqual(self.invoice.invoice_number, inv_before["invoice_number"])
        self.assertEqual(self.invoice.invoice_date, inv_before["invoice_date"])

    def test_parent_comment_cross_invoice_validation(self):
        """Test that replying with a parent from another invoice is rejected."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import InvoiceComment

        other_comment = InvoiceComment.objects.create(
            invoice=self.other_invoice,
            user=self.user,
            message="Comment on other invoice.",
        )

        url = reverse("invoice-comments", kwargs={"pk": self.invoice.id})
        payload = {
            "message": "Attempting cross-invoice reply.",
            "parent": other_comment.id,
        }
        response = self.client.post(url, payload, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invoice_review_detail_includes_comments(self):
        """Test that InvoiceReviewDetailSerializer includes comments thread."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import InvoiceComment

        InvoiceComment.objects.create(
            invoice=self.invoice,
            user=self.user,
            message="Review thread comment test.",
        )

        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn("comments", response.data)
        self.assertEqual(len(response.data["comments"]), 1)
        self.assertEqual(response.data["comments"][0]["message"], "Review thread comment test.")


class InvoiceNotificationAPITestCase(TestCase):
    """Test suite for Invoice Notification Lifecycle, Services, and REST APIs."""

    def setUp(self):
        from rest_framework.test import APIClient
        from django.contrib.auth import get_user_model
        from companies.models import Company
        from vendors.models import Vendor
        from invoices.models import Invoice, InvoiceNotification

        User = get_user_model()
        self.client = APIClient()

        self.company = Company.objects.create(name="Notification Acme Corp", default_currency="USD")
        self.other_company = Company.objects.create(name="Notification Other Corp", default_currency="USD")
        self.vendor = Vendor.objects.create(
            company=self.company,
            name="Global Supplies",
            email="info@globalsupplies.com",
            phone="+1234567890",
        )

        self.creator = User.objects.create_user(
            username="invoice_creator",
            password="password123",
            email="creator@example.com",
            role=User.Role.ACCOUNTANT,
            company=self.company,
        )
        self.finance_manager = User.objects.create_user(
            username="finance_lead",
            password="password123",
            email="finance_lead@example.com",
            role=User.Role.FINANCE_MANAGER,
            company=self.company,
        )
        self.auditor = User.objects.create_user(
            username="compliance_auditor",
            password="password123",
            email="auditor@example.com",
            role=User.Role.AUDITOR,
            company=self.company,
        )
        self.admin_user = User.objects.create_user(
            username="org_admin",
            password="password123",
            email="admin@example.com",
            role=User.Role.ADMIN,
            company=self.company,
        )
        self.other_company_user = User.objects.create_user(
            username="external_worker",
            password="password123",
            email="external@example.com",
            role=User.Role.ACCOUNTANT,
            company=self.other_company,
        )

        self.invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-NOTIF-001",
            invoice_date="2026-10-01",
            due_date="2026-10-31",
            status=Invoice.Status.PENDING_APPROVAL,
            subtotal=Decimal("1000.00"),
            tax_amount=Decimal("100.00"),
            total_amount=Decimal("1100.00"),
            created_by=self.creator,
        )
        self.invoice.refresh_from_db()
        from invoices.models import InvoiceItem
        self.item = InvoiceItem.objects.create(
            invoice=self.invoice,
            description="Global Supplies Standard Services",
            quantity=Decimal("1.00"),
            unit_price=Decimal("1000.00"),
            tax_amount=Decimal("100.00"),
            total_price=Decimal("1100.00"),
        )

    def test_notification_on_request_changes(self):
        """Reviewer requesting changes notifies the creator and auditor (excluding reviewer)."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import InvoiceNotification

        self.client.force_authenticate(user=self.finance_manager)
        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        payload = {
            "action": "REQUEST_CHANGES",
            "requested_changes": "Please provide PO documentation.",
        }
        res = self.client.post(url, payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        # Verify creator received notification
        creator_notifs = InvoiceNotification.objects.filter(
            user=self.creator,
            invoice=self.invoice,
            event=InvoiceNotification.Event.REQUEST_CHANGES,
        )
        self.assertEqual(creator_notifs.count(), 1)
        self.assertIn("Please provide PO documentation.", creator_notifs.first().message)

        # Verify auditor received notification
        auditor_notifs = InvoiceNotification.objects.filter(
            user=self.auditor,
            invoice=self.invoice,
            event=InvoiceNotification.Event.REQUEST_CHANGES,
        )
        self.assertEqual(auditor_notifs.count(), 1)

        # Verify actor (finance_manager) did NOT receive self-notification
        self.assertFalse(InvoiceNotification.objects.filter(user=self.finance_manager).exists())

    def test_notification_on_approve_and_mark_paid(self):
        """Approving and marking paid notifies invoice creator and accountants."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import Invoice, InvoiceNotification

        # 1. Approve
        self.client.force_authenticate(user=self.finance_manager)
        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        res_approve = self.client.post(url, {"action": "APPROVE"}, format="json")
        self.assertEqual(res_approve.status_code, status.HTTP_200_OK)

        approve_notifs = InvoiceNotification.objects.filter(
            user=self.creator,
            invoice=self.invoice,
            event=InvoiceNotification.Event.APPROVED,
        )
        self.assertEqual(approve_notifs.count(), 1)

        # 2. Mark Paid
        res_paid = self.client.post(url, {"action": "MARK_PAID"}, format="json")
        self.assertEqual(res_paid.status_code, status.HTTP_200_OK)

        paid_notifs = InvoiceNotification.objects.filter(
            user=self.creator,
            invoice=self.invoice,
            event=InvoiceNotification.Event.MARK_PAID,
        )
        self.assertEqual(paid_notifs.count(), 1)

    def test_notification_on_rejected(self):
        """Rejecting an invoice notifies creator with reason."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import InvoiceNotification

        self.client.force_authenticate(user=self.finance_manager)
        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        res = self.client.post(url, {"action": "REJECT", "rejection_reason": "Duplicate billing."}, format="json")
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        reject_notifs = InvoiceNotification.objects.filter(
            user=self.creator,
            invoice=self.invoice,
            event=InvoiceNotification.Event.REJECTED,
        )
        self.assertEqual(reject_notifs.count(), 1)
        self.assertIn("Duplicate billing.", reject_notifs.first().message)

    def test_notification_on_submit_for_review_and_correction(self):
        """Correction and submit for review notify relevant finance managers and admins."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import Invoice, InvoiceNotification

        self.invoice.status = Invoice.Status.REQUEST_CHANGES
        self.invoice.save()

        self.client.force_authenticate(user=self.creator)
        correct_url = reverse("invoice-correct", kwargs={"pk": self.invoice.id})

        # 1. Correction without submit
        payload = {
            "notes": "Updated supplier code.",
            "correction_notes": "Corrected line items.",
        }
        res_corr = self.client.post(correct_url, payload, format="json")
        self.assertEqual(res_corr.status_code, status.HTTP_200_OK)

        self.assertTrue(InvoiceNotification.objects.filter(
            user=self.finance_manager,
            invoice=self.invoice,
            event=InvoiceNotification.Event.CORRECTION,
        ).exists())

        # 2. Submit for review via review API
        review_url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        res_submit = self.client.post(review_url, {"action": "SUBMIT_FOR_REVIEW"}, format="json")
        self.assertEqual(res_submit.status_code, status.HTTP_200_OK)

        # Finance lead & Admin should be notified
        self.assertTrue(InvoiceNotification.objects.filter(
            user=self.finance_manager,
            invoice=self.invoice,
            event=InvoiceNotification.Event.SUBMIT_FOR_REVIEW,
        ).exists())
        self.assertTrue(InvoiceNotification.objects.filter(
            user=self.admin_user,
            invoice=self.invoice,
            event=InvoiceNotification.Event.SUBMIT_FOR_REVIEW,
        ).exists())

    def test_notification_on_comments_and_mentions(self):
        """Posting a comment with @mention notifies mentioned user and invoice creator."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import InvoiceNotification

        self.client.force_authenticate(user=self.auditor)
        comments_url = reverse("invoice-comments", kwargs={"pk": self.invoice.id})
        payload = {"message": "@finance_lead Please check the VAT rate."}
        res = self.client.post(comments_url, payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)

        # Mentioned user notification
        mention_notif = InvoiceNotification.objects.filter(
            user=self.finance_manager,
            event=InvoiceNotification.Event.MENTION,
        ).first()
        self.assertIsNotNone(mention_notif)
        self.assertIn("mentioned you", mention_notif.message)

        # Creator notification
        creator_notif = InvoiceNotification.objects.filter(
            user=self.creator,
            event=InvoiceNotification.Event.COMMENT,
        ).first()
        self.assertIsNotNone(creator_notif)

        # Actor (auditor) should NOT receive notification
        self.assertFalse(InvoiceNotification.objects.filter(user=self.auditor).exists())

    def test_get_notifications_api_and_mark_read(self):
        """Test GET notifications list, filter unread, and mark one read."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import InvoiceNotification

        n1 = InvoiceNotification.objects.create(
            user=self.creator,
            invoice=self.invoice,
            event=InvoiceNotification.Event.APPROVED,
            title="Invoice Approved",
            message="Your invoice was approved.",
            read=False,
        )
        n2 = InvoiceNotification.objects.create(
            user=self.creator,
            invoice=self.invoice,
            event=InvoiceNotification.Event.MARK_PAID,
            title="Invoice Paid",
            message="Your invoice was paid.",
            read=False,
        )

        self.client.force_authenticate(user=self.creator)

        # 1. GET /api/invoices/notifications/
        list_url = reverse("invoice-notifications")
        res_list = self.client.get(list_url)
        self.assertEqual(res_list.status_code, status.HTTP_200_OK)
        results = res_list.data.get("results", res_list.data)
        self.assertEqual(len(results), 2)

        # 2. PATCH /api/invoices/notifications/<id>/read/
        read_url = reverse("invoice-notification-read", kwargs={"pk": n1.id})
        res_read = self.client.patch(read_url)
        self.assertEqual(res_read.status_code, status.HTTP_200_OK)
        n1.refresh_from_db()
        self.assertTrue(n1.read)
        self.assertIsNotNone(n1.read_at)

        # 3. GET /api/invoices/notifications/?unread=true
        res_unread = self.client.get(list_url, {"unread": "true"})
        self.assertEqual(res_unread.status_code, status.HTTP_200_OK)
        unread_results = res_unread.data.get("results", res_unread.data)
        self.assertEqual(len(unread_results), 1)
        self.assertEqual(unread_results[0]["id"], n2.id)

    def test_mark_all_notifications_read_api(self):
        """Test PATCH /api/invoices/notifications/read-all/ marks all unread notifications read."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import InvoiceNotification

        InvoiceNotification.objects.create(
            user=self.creator,
            invoice=self.invoice,
            event=InvoiceNotification.Event.APPROVED,
            title="Notification 1",
            message="Msg 1",
            read=False,
        )
        InvoiceNotification.objects.create(
            user=self.creator,
            invoice=self.invoice,
            event=InvoiceNotification.Event.MARK_PAID,
            title="Notification 2",
            message="Msg 2",
            read=False,
        )

        self.client.force_authenticate(user=self.creator)
        read_all_url = reverse("invoice-notifications-read-all")
        res = self.client.patch(read_all_url)

        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data["marked_count"], 2)
        self.assertEqual(InvoiceNotification.objects.filter(user=self.creator, read=False).count(), 0)

    def test_notification_user_isolation(self):
        """Users can only access their own notifications, not other users'."""
        from django.urls import reverse
        from rest_framework import status
        from invoices.models import InvoiceNotification

        notif = InvoiceNotification.objects.create(
            user=self.creator,
            invoice=self.invoice,
            event=InvoiceNotification.Event.APPROVED,
            title="Private Notif",
            message="Private content",
            read=False,
        )

        # Authenticate as external worker
        self.client.force_authenticate(user=self.other_company_user)

        # 1. Listing notifications returns empty list
        list_url = reverse("invoice-notifications")
        res_list = self.client.get(list_url)
        results = res_list.data.get("results", res_list.data)
        self.assertEqual(len(results), 0)

        # 2. Marking creator's notification read returns 404
        read_url = reverse("invoice-notification-read", kwargs={"pk": notif.id})
        res_read = self.client.patch(read_url)
        self.assertEqual(res_read.status_code, status.HTTP_404_NOT_FOUND)


class InvoiceListFilterAPITestCase(TestCase):
    def setUp(self):
        from decimal import Decimal
        from django.contrib.auth import get_user_model
        from companies.models import Company
        from vendors.models import Vendor
        User = get_user_model()

        self.client = APIClient()
        self.company_a = Company.objects.create(name="Alpha Corp")
        self.company_b = Company.objects.create(name="Beta LLC")

        self.user_a = User.objects.create_user(
            username="alice_filter",
            email="alice@alpha.com",
            password="password123",
            company=self.company_a,
        )
        self.user_b = User.objects.create_user(
            username="bob_filter",
            email="bob@beta.com",
            password="password123",
            company=self.company_b,
        )

        self.vendor_acme = Vendor.objects.create(name="Acme Supplies", company=self.company_a)
        self.vendor_global = Vendor.objects.create(name="Global Tech", company=self.company_a)
        self.vendor_b = Vendor.objects.create(name="Beta Vendor", company=self.company_b)

        # Invoice 1: Acme, PENDING_APPROVAL, date 2026-06-15, amount 500, anomaly True
        self.inv1 = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor_acme,
            invoice_number="INV-ACME-001",
            invoice_date="2026-06-15",
            total_amount=Decimal("500.00"),
            status="PENDING_APPROVAL",
            ai_anomaly_detected=True,
            ai_confidence_score=75,
            created_by=self.user_a,
        )

        # Invoice 2: Acme, APPROVED, date 2026-08-20, amount 1500, anomaly False
        self.inv2 = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor_acme,
            invoice_number="INV-ACME-002",
            invoice_date="2026-08-20",
            total_amount=Decimal("1500.00"),
            status="APPROVED",
            ai_anomaly_detected=False,
            ai_confidence_score=98,
            created_by=self.user_a,
        )

        # Invoice 3: Global Tech, PENDING_APPROVAL, date 2026-09-10, amount 3000, anomaly True
        self.inv3 = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor_global,
            invoice_number="INV-GLOB-003",
            invoice_date="2026-09-10",
            total_amount=Decimal("3000.00"),
            status="PENDING_APPROVAL",
            ai_anomaly_detected=True,
            ai_confidence_score=80,
            created_by=self.user_a,
        )

        # Invoice 4 (Company B): Acme name but for Company B
        self.inv_b = Invoice.objects.create(
            company=self.company_b,
            vendor=self.vendor_b,
            invoice_number="INV-BETA-999",
            invoice_date="2026-06-15",
            total_amount=Decimal("500.00"),
            status="PENDING_APPROVAL",
            ai_anomaly_detected=True,
            created_by=self.user_b,
        )

    def test_combined_filters(self):
        # GET /api/invoices/?search=acme&status=PENDING_APPROVAL&date_from=2026-01-01&date_to=2026-12-31&anomaly=true
        self.client.force_authenticate(user=self.user_a)
        url = reverse("invoice-list-create")
        response = self.client.get(
            f"{url}?search=acme&status=PENDING_APPROVAL&date_from=2026-01-01&date_to=2026-12-31&anomaly=true"
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data["results"]
        # Should only match inv1 (inv2 is APPROVED, inv3 is Global Tech, inv_b is Company B)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["id"], self.inv1.id)
        self.assertEqual(results[0]["invoice_number"], "INV-ACME-001")

    def test_status_filter_multiple(self):
        self.client.force_authenticate(user=self.user_a)
        url = reverse("invoice-list-create")
        response = self.client.get(f"{url}?status=APPROVED,DRAFT")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["id"], self.inv2.id)

    def test_vendor_filter(self):
        self.client.force_authenticate(user=self.user_a)
        url = reverse("invoice-list-create")
        # By vendor name
        response = self.client.get(f"{url}?vendor=Global")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["id"], self.inv3.id)

        # By vendor ID
        res_id = self.client.get(f"{url}?vendor_id={self.vendor_acme.id}")
        self.assertEqual(res_id.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res_id.data["results"]), 2)

    def test_amount_range_filter(self):
        self.client.force_authenticate(user=self.user_a)
        url = reverse("invoice-list-create")
        response = self.client.get(f"{url}?min_amount=1000&max_amount=2000")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["id"], self.inv2.id)

    def test_date_range_filter(self):
        self.client.force_authenticate(user=self.user_a)
        url = reverse("invoice-list-create")
        response = self.client.get(f"{url}?date_from=2026-07-01&date_to=2026-09-30")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data["results"]
        ids = [inv["id"] for inv in results]
        self.assertIn(self.inv2.id, ids)
        self.assertIn(self.inv3.id, ids)
        self.assertNotIn(self.inv1.id, ids)

    def test_search_filter(self):
        self.client.force_authenticate(user=self.user_a)
        url = reverse("invoice-list-create")
        # Search by number
        res_num = self.client.get(f"{url}?search=001")
        self.assertEqual(res_num.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res_num.data["results"]), 1)
        self.assertEqual(res_num.data["results"][0]["id"], self.inv1.id)

        # Search by vendor text
        res_text = self.client.get(f"{url}?search=acm")
        self.assertEqual(res_text.status_code, status.HTTP_200_OK)
        self.assertEqual(len(res_text.data["results"]), 2)

    def test_sorting(self):
        self.client.force_authenticate(user=self.user_a)
        url = reverse("invoice-list-create")
        # Test ?sort=-total_amount
        response = self.client.get(f"{url}?sort=-total_amount")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data["results"]
        self.assertEqual(results[0]["id"], self.inv3.id)  # 3000
        self.assertEqual(results[1]["id"], self.inv2.id)  # 1500
        self.assertEqual(results[2]["id"], self.inv1.id)  # 500

        # Also test ?ordering=-total_amount
        res_ord = self.client.get(f"{url}?ordering=-total_amount")
        self.assertEqual(res_ord.status_code, status.HTTP_200_OK)
        self.assertEqual(res_ord.data["results"][0]["id"], self.inv3.id)

    def test_pagination(self):
        self.client.force_authenticate(user=self.user_a)
        url = reverse("invoice-list-create")
        response = self.client.get(f"{url}?page=1&page_size=2")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["count"], 3)
        self.assertEqual(len(response.data["results"]), 2)
        self.assertIsNotNone(response.data["next"])

    def test_company_isolation(self):
        # User B should NOT see Company A's invoices
        self.client.force_authenticate(user=self.user_b)
        url = reverse("invoice-list-create")
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data["results"]
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["id"], self.inv_b.id)


class InvoiceDetailViewAndAPITestCase(TestCase):
    """
    Test suite for Invoice Details Page & Enhanced Invoice Detail API.
    Verifies:
      1. GET /api/invoices/<id>/ returns complete detail payload:
         - Line items
         - allowed_actions
         - review_history with formatted transitions
         - comments
         - documents
         - ai_analysis with confidence_score, status, anomalies, validation_checks
      2. Multi-company tenant isolation on GET /api/invoices/<id>/ (returns 404 for other company)
      3. Review Action POST /api/invoices/<id>/review/ (REQUEST_CHANGES transition)
      4. Web Details Page GET /invoices/<id>/ renders all cards and tabs
      5. Web Details Page enforces multi-company tenant isolation
    """

    def setUp(self):
        from datetime import date
        from rest_framework.test import APIClient
        from django.contrib.auth import get_user_model
        from companies.models import Company
        from vendors.models import Vendor
        from invoices.models import Invoice, InvoiceItem, InvoiceReviewHistory

        User = get_user_model()
        self.api_client = APIClient()

        self.company_a = Company.objects.create(name="Acme Corp")
        self.company_b = Company.objects.create(name="Stark Industries")

        self.user_a = User.objects.create_user(
            username="joh_doe",
            password="password123",
            company=self.company_a,
        )
        self.user_b = User.objects.create_user(
            username="tony_stark",
            password="password123",
            company=self.company_b,
        )

        self.vendor = Vendor.objects.create(name="Joh Doe", company=self.company_a)

        self.invoice = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor,
            invoice_number="0852",
            invoice_date=date(2019, 9, 1),
            due_date=date(2019, 9, 2),
            currency="USD",
            status=Invoice.Status.APPROVED,
            subtotal=Decimal("100.00"),
            tax_amount=Decimal("10.00"),
            discount_amount=Decimal("0.00"),
            total_amount=Decimal("115.00"),
            ai_confidence_score=Decimal("87.50"),
            ai_anomaly_detected=True,
            created_by=self.user_a,
        )

        InvoiceItem.objects.create(
            invoice=self.invoice,
            description="Test product #1",
            quantity=Decimal("1.00"),
            unit_price=Decimal("15.00"),
            total_price=Decimal("15.00"),
        )
        InvoiceItem.objects.create(
            invoice=self.invoice,
            description="Test product #2",
            quantity=Decimal("1.00"),
            unit_price=Decimal("7.00"),
            total_price=Decimal("7.00"),
        )
        InvoiceItem.objects.create(
            invoice=self.invoice,
            description="Test product #3",
            quantity=Decimal("1.00"),
            unit_price=Decimal("14.00"),
            total_price=Decimal("14.00"),
        )
        InvoiceItem.objects.create(
            invoice=self.invoice,
            description="Test product #4",
            quantity=Decimal("1.00"),
            unit_price=Decimal("21.00"),
            total_price=Decimal("21.00"),
        )

        InvoiceReviewHistory.objects.create(
            invoice=self.invoice,
            reviewed_by=self.user_a,
            action="APPROVED",
            previous_status=Invoice.Status.PENDING_APPROVAL,
            new_status=Invoice.Status.APPROVED,
            notes="Invoice verified.",
        )

    def test_invoice_detail_api_returns_complete_information(self):
        """Test GET /api/invoices/<id>/ returns complete page payload."""
        self.api_client.force_authenticate(user=self.user_a)
        url = reverse("invoice-detail", kwargs={"pk": self.invoice.id})
        response = self.api_client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        data = response.data
        self.assertEqual(data["invoice_number"], "0852")
        self.assertEqual(data["vendor_name"], "Joh Doe")
        self.assertEqual(data["status"], "APPROVED")
        self.assertEqual(Decimal(str(data["total_amount"])), Decimal("115.00"))
        self.assertEqual(len(data["items"]), 4)

        # Allowed actions
        self.assertIn("allowed_actions", data)
        self.assertEqual(data["allowed_actions"], ["MARK_PAID"])

        # Review history
        self.assertIn("review_history", data)
        self.assertEqual(len(data["review_history"]), 1)
        hist = data["review_history"][0]
        self.assertEqual(hist["action"], "APPROVED")
        self.assertEqual(hist["notes"], "Invoice verified.")
        self.assertIn("transition_display", hist)
        self.assertIn("reviewed_at_formatted", hist)

        # Comments and documents keys
        self.assertIn("comments", data)
        self.assertIn("documents", data)

        # AI Analysis
        self.assertIn("ai_analysis", data)
        ai = data["ai_analysis"]
        self.assertIn("confidence_score", ai)
        self.assertIn("status", ai)
        self.assertIn("anomalies", ai)
        self.assertIn("validation_checks", ai)
        self.assertIsInstance(ai["validation_checks"], list)
        self.assertGreaterEqual(len(ai["validation_checks"]), 7)

    def test_invoice_detail_api_company_isolation(self):
        """User from Company B cannot access Company A's invoice detail API."""
        self.api_client.force_authenticate(user=self.user_b)
        url = reverse("invoice-detail", kwargs={"pk": self.invoice.id})
        response = self.api_client.get(url)
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_invoice_detail_web_page_rendering(self):
        """Test GET /invoices/<id>/ web page renders all cards, tabs, and action buttons."""
        self.client.login(username="joh_doe", password="password123")
        response = self.client.get(f"/invoices/{self.invoice.id}")
        self.assertEqual(response.status_code, 200)

        # Header card elements
        self.assertContains(response, "Back to Invoices")
        self.assertContains(response, "Invoice #0852")
        self.assertContains(response, "Approved")
        self.assertContains(response, "Invoice Timeline")
        self.assertContains(response, "Joh Doe")
        self.assertContains(response, "115.00")
        self.assertContains(response, "Mark Paid")

        # Vendor & Bill To card elements
        self.assertContains(response, "Vendor")
        self.assertContains(response, "Bill To")
        self.assertContains(response, "0852")
        self.assertContains(response, "September 01, 2019")
        self.assertContains(response, "September 02, 2019")

        # Invoice Line Items card elements
        self.assertContains(response, "Invoice Line Items")
        self.assertContains(response, "Test product #1")
        self.assertContains(response, "Test product #2")
        self.assertContains(response, "Test product #3")
        self.assertContains(response, "Test product #4")
        self.assertContains(response, "100.00")  # Subtotal
        self.assertContains(response, "10.00")   # Tax

        # Tabs
        self.assertContains(response, "Documents")
        self.assertContains(response, "Comments")
        self.assertContains(response, "Review History")
        self.assertContains(response, "AI Analysis")

        # Review history timeline entry
        self.assertContains(response, "Invoice verified.")

        # AI analysis section
        self.assertContains(response, "AI Confidence")
        self.assertContains(response, "Checks Passed")

    def test_invoice_detail_web_page_company_isolation(self):
        """User from Company B cannot access Company A's invoice details web page."""
        self.client.login(username="tony_stark", password="password123")
        response = self.client.get(f"/invoices/{self.invoice.id}")
        self.assertEqual(response.status_code, 404)







