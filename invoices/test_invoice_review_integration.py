"""
Comprehensive Integration Tests for Invoice Review API & Frontend Workflow.
Covers:
- GET /api/invoices/<id>/review/
- POST /api/invoices/<id>/review/ with APPROVE, REJECT, REQUEST_CHANGES, MARK_PAID
- Validation requirements (mandatory reject reason, requested changes explanation)
- Status transitions and state machine constraints
- Role-based permissions (ADMIN, FINANCE_MANAGER, ACCOUNTANT, VIEWER, AUDITOR)
- Frontend view routes (/invoices/<id>/, /invoices/<id>/review/, /invoices/)
"""
from decimal import Decimal
from django.test import TestCase, Client
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import User
from companies.models import Company
from vendors.models import Vendor
from invoices.models import Invoice, InvoiceItem, InvoiceReviewHistory
from documents.models import InvoiceDocument


class InvoiceReviewIntegrationTestCase(TestCase):
    """Integration test suite for the Invoice Review API and frontend integration."""

    def setUp(self):
        self.api_client = APIClient()
        self.web_client = Client()

        self.company = Company.objects.create(
            name="Apex Manufacturing Corp",
            default_currency="USD",
        )

        # Admin user (can APPROVE, REJECT, REQUEST_CHANGES, MARK_PAID)
        self.admin_user = User.objects.create_user(
            username="finance_admin",
            email="admin@apex.com",
            password="password123",
            role=User.Role.ADMIN,
            company=self.company,
        )

        # Finance Manager (can APPROVE, REJECT, REQUEST_CHANGES, MARK_PAID)
        self.manager_user = User.objects.create_user(
            username="finance_mgr",
            email="manager@apex.com",
            password="password123",
            role=User.Role.FINANCE_MANAGER,
            company=self.company,
        )

        # Accountant (can REQUEST_CHANGES, SUBMIT_FOR_REVIEW; cannot APPROVE, MARK_PAID)
        self.accountant_user = User.objects.create_user(
            username="ap_accountant",
            email="accountant@apex.com",
            password="password123",
            role=User.Role.ACCOUNTANT,
            company=self.company,
        )

        # Viewer (read-only, cannot perform any review actions)
        self.viewer_user = User.objects.create_user(
            username="guest_viewer",
            email="viewer@apex.com",
            password="password123",
            role=User.Role.VIEWER,
            company=self.company,
        )

        # Auditor (read-only, cannot perform any review actions)
        self.auditor_user = User.objects.create_user(
            username="internal_auditor",
            email="auditor@apex.com",
            password="password123",
            role=User.Role.AUDITOR,
            company=self.company,
        )

        self.vendor = Vendor.objects.create(
            company=self.company,
            name="Global Office Logistics",
            vendor_code="VEND-GOL-01",
            tax_id="US-99887766",
        )

        self.invoice = Invoice.objects.create(
            company=self.company,
            vendor=self.vendor,
            invoice_number="INV-2026-9001",
            invoice_date="2026-10-01",
            due_date="2026-10-31",
            status=Invoice.Status.PENDING_APPROVAL,
            currency="USD",
            subtotal=Decimal("450.00"),
            tax_amount=Decimal("45.00"),
            total_amount=Decimal("495.00"),
            ai_confidence_score=Decimal("94.50"),
            ai_anomaly_detected=True,
            notes="AI flagged price discrepancy on line item 1.",
            created_by=self.accountant_user,
        )

        self.item1 = InvoiceItem.objects.create(
            invoice=self.invoice,
            description="Ergonomic Executive Chair",
            item_code="CHAIR-EX-01",
            quantity=Decimal("2.00"),
            unit_price=Decimal("150.00"),
            tax_rate=Decimal("10.00"),
            tax_amount=Decimal("30.00"),
            total_price=Decimal("330.00"),
        )
        self.item2 = InvoiceItem.objects.create(
            invoice=self.invoice,
            description="Desk Riser Platform",
            item_code="RISER-02",
            quantity=Decimal("1.00"),
            unit_price=Decimal("150.00"),
            tax_rate=Decimal("10.00"),
            tax_amount=Decimal("15.00"),
            total_price=Decimal("165.00"),
        )

        self.document = InvoiceDocument.objects.create(
            invoice=self.invoice,
            uploaded_by=self.accountant_user,
            file_name="invoice_gol_9001.pdf",
            file_type="PDF",
            file_size=204800,
            status=InvoiceDocument.ProcessingStatus.COMPLETED,
            ocr_extracted_text="INVOICE Global Office Logistics Total: 495.00",
        )

    def test_get_invoice_review_full_payload(self):
        """Test GET /api/invoices/<id>/review/ returns complete data."""
        self.api_client.force_authenticate(user=self.admin_user)
        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        response = self.api_client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.data

        # 1. Header and financial totals
        self.assertEqual(data["invoice_number"], "INV-2026-9001")
        self.assertEqual(data["currency"], "USD")
        self.assertEqual(Decimal(str(data["total_amount"])), Decimal("495.00"))
        self.assertEqual(Decimal(str(data["subtotal"])), Decimal("450.00"))
        self.assertEqual(Decimal(str(data["tax_amount"])), Decimal("45.00"))
        self.assertEqual(data["vendor_name"], "Global Office Logistics")
        self.assertEqual(data["company_name"], "Apex Manufacturing Corp")

        # 2. Line items
        self.assertEqual(len(data["items"]), 2)
        descriptions = [it["description"] for it in data["items"]]
        self.assertIn("Ergonomic Executive Chair", descriptions)
        self.assertIn("Desk Riser Platform", descriptions)

        # 3. Attached documents
        self.assertEqual(len(data["documents"]), 1)
        self.assertEqual(data["documents"][0]["file_name"], "invoice_gol_9001.pdf")
        self.assertTrue(data["documents"][0]["has_ocr_text"])

        # 4. AI confidence and anomalies
        self.assertEqual(Decimal(str(data["ai_confidence_score"])), Decimal("94.50"))
        self.assertTrue(data["ai_anomaly_detected"])
        self.assertIn("ai_analysis", data)

        # 5. Review history and allowed actions
        self.assertIn("allowed_actions", data)
        self.assertIn("APPROVE", data["allowed_actions"])
        self.assertIn("REJECT", data["allowed_actions"])
        self.assertIn("REQUEST_CHANGES", data["allowed_actions"])

    def test_post_approve_action_success(self):
        """Test POST /api/invoices/<id>/review/ APPROVE action."""
        self.api_client.force_authenticate(user=self.admin_user)
        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        payload = {
            "action": "APPROVE",
            "notes": "Verified against PO-9021. Approved for payment.",
            "clear_anomalies": True,
        }
        response = self.api_client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["action"], "APPROVE")
        self.assertEqual(response.data["previous_status"], Invoice.Status.PENDING_APPROVAL)
        self.assertEqual(response.data["new_status"], Invoice.Status.APPROVED)

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, Invoice.Status.APPROVED)
        self.assertFalse(self.invoice.ai_anomaly_detected)
        self.assertIn("Verified against PO-9021", self.invoice.notes)

        # Review history audit verification
        history = InvoiceReviewHistory.objects.get(pk=response.data["history_id"])
        self.assertEqual(history.action, "APPROVE")
        self.assertEqual(history.reviewed_by, self.admin_user)
        self.assertEqual(history.previous_status, Invoice.Status.PENDING_APPROVAL)
        self.assertEqual(history.new_status, Invoice.Status.APPROVED)

    def test_post_reject_action_success(self):
        """Test POST /api/invoices/<id>/review/ REJECT action with mandatory reason."""
        self.api_client.force_authenticate(user=self.admin_user)
        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        payload = {
            "action": "REJECT",
            "rejection_reason": "Suspected duplicate charge. Supplier confirmed already billed.",
            "notes": "Contact vendor immediately.",
        }
        response = self.api_client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["new_status"], Invoice.Status.REJECTED)

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, Invoice.Status.REJECTED)
        self.assertIn("Suspected duplicate charge", self.invoice.notes)

        history = InvoiceReviewHistory.objects.get(pk=response.data["history_id"])
        self.assertEqual(history.action, "REJECT")
        self.assertIn("Suspected duplicate charge", history.rejection_reason)

    def test_post_reject_action_missing_reason_validation(self):
        """Test that REJECT without rejection_reason is rejected with 400 Bad Request."""
        self.api_client.force_authenticate(user=self.admin_user)
        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        payload = {
            "action": "REJECT",
            "rejection_reason": "",
            "notes": "",
        }
        response = self.api_client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Reason for rejection is required.", str(response.data))
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, Invoice.Status.PENDING_APPROVAL)

    def test_post_request_changes_action_success(self):
        """Test POST /api/invoices/<id>/review/ REQUEST_CHANGES action."""
        self.api_client.force_authenticate(user=self.admin_user)
        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        payload = {
            "action": "REQUEST_CHANGES",
            "requested_changes": "Tax registration number is missing. Please correct line item 2 description.",
            "notes": "Returned to AP team.",
        }
        response = self.api_client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["new_status"], Invoice.Status.REQUEST_CHANGES)

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, Invoice.Status.REQUEST_CHANGES)

        history = InvoiceReviewHistory.objects.get(pk=response.data["history_id"])
        self.assertEqual(history.action, "REQUEST_CHANGES")
        self.assertIn("Tax registration number is missing", history.requested_changes)

    def test_post_request_changes_missing_explanation_validation(self):
        """Test that REQUEST_CHANGES without explanation is rejected with 400 Bad Request."""
        self.api_client.force_authenticate(user=self.admin_user)
        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        payload = {
            "action": "REQUEST_CHANGES",
            "requested_changes": "",
            "notes": "",
        }
        response = self.api_client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("A clear explanation of the requested changes is required.", str(response.data))
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, Invoice.Status.PENDING_APPROVAL)

    def test_post_mark_paid_action_success(self):
        """Test POST /api/invoices/<id>/review/ MARK_PAID on APPROVED invoice."""
        # Invoice must be in APPROVED state
        self.invoice.status = Invoice.Status.APPROVED
        self.invoice.save()

        self.api_client.force_authenticate(user=self.admin_user)
        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        payload = {
            "action": "MARK_PAID",
            "notes": "ACH direct deposit confirmed by Chase Bank.",
            "payment_reference": "ACH-98234-TX",
            "payment_method": "ACH",
        }
        response = self.api_client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["previous_status"], Invoice.Status.APPROVED)
        self.assertEqual(response.data["new_status"], Invoice.Status.PAID)

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, Invoice.Status.PAID)
        self.assertIn("ACH-98234-TX", self.invoice.notes)

        history = InvoiceReviewHistory.objects.get(pk=response.data["history_id"])
        self.assertEqual(history.action, "MARK_PAID")
        self.assertEqual(history.changes_made.get("payment_reference"), "ACH-98234-TX")
        self.assertEqual(history.changes_made.get("payment_method"), "ACH")

    def test_post_mark_paid_on_non_approved_invoice_rejected(self):
        """Test that MARK_PAID fails with 400 when invoice is not APPROVED."""
        self.api_client.force_authenticate(user=self.admin_user)
        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})
        payload = {
            "action": "MARK_PAID",
            "notes": "Premature attempt",
        }
        response = self.api_client.post(url, payload, format="json")

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Only APPROVED invoices can be marked as paid.", str(response.data))
        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.status, Invoice.Status.PENDING_APPROVAL)

    def test_unauthorized_viewer_cannot_perform_review(self):
        """Test that VIEWER role is forbidden from performing review actions (403)."""
        self.api_client.force_authenticate(user=self.viewer_user)
        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})

        for action in ["APPROVE", "REJECT", "REQUEST_CHANGES", "MARK_PAID"]:
            response = self.api_client.post(url, {"action": action}, format="json")
            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_unauthorized_auditor_cannot_perform_review(self):
        """Test that AUDITOR role is forbidden from performing review actions (403)."""
        self.api_client.force_authenticate(user=self.auditor_user)
        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})

        response = self.api_client.post(url, {"action": "APPROVE"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_accountant_can_request_changes_but_cannot_approve(self):
        """Test that ACCOUNTANT can REQUEST_CHANGES but cannot APPROVE or MARK_PAID."""
        self.api_client.force_authenticate(user=self.accountant_user)
        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})

        # Cannot APPROVE
        resp_approve = self.api_client.post(url, {"action": "APPROVE"}, format="json")
        self.assertEqual(resp_approve.status_code, status.HTTP_403_FORBIDDEN)

        # Can REQUEST_CHANGES
        resp_req = self.api_client.post(
            url,
            {"action": "REQUEST_CHANGES", "requested_changes": "Please clarify unit pricing."},
            format="json",
        )
        self.assertEqual(resp_req.status_code, status.HTTP_200_OK)

    def test_invalid_status_transition_on_paid_invoice(self):
        """Test that PAID invoice cannot be APPROVED or REJECTED."""
        self.invoice.status = Invoice.Status.PAID
        self.invoice.save()

        self.api_client.force_authenticate(user=self.admin_user)
        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})

        response = self.api_client.post(url, {"action": "APPROVE"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_invalid_payload_missing_action(self):
        """Test that payload without action returns 400."""
        self.api_client.force_authenticate(user=self.admin_user)
        url = reverse("invoice-review", kwargs={"pk": self.invoice.id})

        response = self.api_client.post(url, {"notes": "No action provided"}, format="json")
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("action", response.data)

    def test_frontend_invoice_detail_page_renders_with_review_ui(self):
        """Test that GET /invoices/<id>/ renders review UI and allowed action buttons."""
        self.web_client.force_login(self.admin_user)
        url = reverse("invoice_detail_page", kwargs={"invoice_id": self.invoice.id})
        response = self.web_client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "INV-2026-9001")
        self.assertContains(response, "reviewActionModal")
        self.assertContains(response, "openReviewModal")
        self.assertContains(response, "Review Invoice")
        self.assertContains(response, "Approve")
        self.assertContains(response, "Request Changes")
        self.assertContains(response, "Reject")

    def test_frontend_invoice_review_route(self):
        """Test that GET /invoices/<id>/review/ routes to invoice details page."""
        self.web_client.force_login(self.admin_user)
        url = reverse("invoice_review_page", kwargs={"invoice_id": self.invoice.id})
        response = self.web_client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "INV-2026-9001")

    def test_frontend_invoice_list_page_renders_review_modal(self):
        """Test that GET /invoices/ includes review action button and modal."""
        self.web_client.force_login(self.admin_user)
        url = reverse("invoices_page")
        response = self.web_client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, f"/invoices/{self.invoice.id}/review/")
        self.assertContains(response, "btn-action-review")
        self.assertContains(response, "invoiceListReviewModal")
        self.assertContains(response, "openInvoiceListReviewModal")
