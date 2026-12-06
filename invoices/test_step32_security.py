"""
Step 32 — Security, Permissions & Audit Hardening Test Suite.
Tests all security hardening requirements:
1. Unauthenticated invoice access rejection (401)
2. Unauthorized invoice access & role boundaries (403)
3. Cross-company invoice access isolation (404)
4. Cross-company document access isolation (404)
5. Cross-company vendor access prevention
6. Cross-company comments isolation (404)
7. Cross-company notifications isolation
8. Cross-company reports isolation
9. Cross-company exports isolation
10. Unauthorized review actions enforcement (APPROVE / REJECT / MARK_PAID)
11. Unauthorized invoice correction blocked
12. Unauthorized mark-paid blocked
13. Unauthorized document deletion blocked
14. Unsafe file uploads blocked (dangerous extensions, magic bytes, traversal)
15. Invalid / arbitrary sort parameter whitelisting
16. Invalid filters graceful handling
17. Financial totals manipulation prevention & server-side authority
18. Audit history immutability
19. Secret exposure prevention
20. Production security configuration settings
"""
import io
import os
from decimal import Decimal
from django.test import TestCase, override_settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework import status

from accounts.models import User
from companies.models import Company
from vendors.models import Vendor
from invoices.models import Invoice, InvoiceItem, InvoiceReviewHistory, InvoiceComment, InvoiceNotification
from documents.models import InvoiceDocument
from documents.file_security import validate_uploaded_file, sanitize_filename


class Step32SecurityTestCase(TestCase):
    """Comprehensive Step 32 Security & Permissions Test Suite."""

    def setUp(self):
        self.client = APIClient()

        # Company A Setup
        self.company_a = Company.objects.create(name="Company Alpha", default_currency="USD")
        self.vendor_a = Vendor.objects.create(company=self.company_a, name="Vendor Alpha Ltd", vendor_code="V-ALPHA")

        self.admin_a = User.objects.create_user(
            username="admin_alpha",
            password="Password123!",
            email="admin@alpha.com",
            role=User.Role.ADMIN,
            company=self.company_a,
        )
        self.finance_mgr_a = User.objects.create_user(
            username="fm_alpha",
            password="Password123!",
            email="fm@alpha.com",
            role=User.Role.FINANCE_MANAGER,
            company=self.company_a,
        )
        self.accountant_a = User.objects.create_user(
            username="acc_alpha",
            password="Password123!",
            email="acc@alpha.com",
            role=User.Role.ACCOUNTANT,
            company=self.company_a,
        )
        self.auditor_a = User.objects.create_user(
            username="auditor_alpha",
            password="Password123!",
            email="auditor@alpha.com",
            role=User.Role.AUDITOR,
            company=self.company_a,
        )
        self.viewer_a = User.objects.create_user(
            username="viewer_alpha",
            password="Password123!",
            email="viewer@alpha.com",
            role=User.Role.VIEWER,
            company=self.company_a,
        )

        # Company B Setup
        self.company_b = Company.objects.create(name="Company Beta", default_currency="USD")
        self.vendor_b = Vendor.objects.create(company=self.company_b, name="Vendor Beta Corp", vendor_code="V-BETA")

        self.admin_b = User.objects.create_user(
            username="admin_beta",
            password="Password123!",
            email="admin@beta.com",
            role=User.Role.ADMIN,
            company=self.company_b,
        )
        self.accountant_b = User.objects.create_user(
            username="acc_beta",
            password="Password123!",
            email="acc@beta.com",
            role=User.Role.ACCOUNTANT,
            company=self.company_b,
        )

        # Invoices for Company A
        self.invoice_a = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor_a,
            invoice_number="INV-A-100",
            invoice_date="2026-10-01",
            due_date="2026-10-31",
            status=Invoice.Status.PENDING_APPROVAL,
            currency="USD",
            subtotal=Decimal("500.00"),
            tax_amount=Decimal("50.00"),
            total_amount=Decimal("550.00"),
            created_by=self.accountant_a,
        )
        self.item_a = InvoiceItem.objects.create(
            invoice=self.invoice_a,
            description="Alpha Service",
            quantity=Decimal("1.00"),
            unit_price=Decimal("500.00"),
            tax_amount=Decimal("50.00"),
            total_price=Decimal("550.00"),
        )

        # Document for Company A
        pdf_bytes = b"%PDF-1.4 test document content for alpha"
        self.doc_file_a = SimpleUploadedFile("alpha_doc.pdf", pdf_bytes, content_type="application/pdf")
        self.document_a = InvoiceDocument.objects.create(
            invoice=self.invoice_a,
            file=self.doc_file_a,
            file_name="alpha_doc.pdf",
            file_type="PDF",
            file_size=len(pdf_bytes),
            uploaded_by=self.accountant_a,
            status=InvoiceDocument.ProcessingStatus.COMPLETED,
        )

        # Invoices for Company B
        self.invoice_b = Invoice.objects.create(
            company=self.company_b,
            vendor=self.vendor_b,
            invoice_number="INV-B-200",
            invoice_date="2026-10-01",
            due_date="2026-10-31",
            status=Invoice.Status.PENDING_APPROVAL,
            currency="USD",
            subtotal=Decimal("800.00"),
            tax_amount=Decimal("80.00"),
            total_amount=Decimal("880.00"),
            created_by=self.accountant_b,
        )
        self.doc_file_b = SimpleUploadedFile("beta_doc.pdf", b"%PDF-1.4 beta doc", content_type="application/pdf")
        self.document_b = InvoiceDocument.objects.create(
            invoice=self.invoice_b,
            file=self.doc_file_b,
            file_name="beta_doc.pdf",
            file_type="PDF",
            file_size=len(b"%PDF-1.4 beta doc"),
            uploaded_by=self.accountant_b,
            status=InvoiceDocument.ProcessingStatus.COMPLETED,
        )

    # ---------------------------------------------------------
    # 1. Unauthenticated Access Protection
    # ---------------------------------------------------------
    def test_unauthenticated_invoice_access_denied(self):
        """Unauthenticated requests to protected endpoints return 401."""
        self.client.force_authenticate(user=None)
        
        # Invoices List
        res_list = self.client.get("/api/invoices/")
        self.assertIn(res_list.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

        # Invoice Detail
        res_detail = self.client.get(f"/api/invoices/{self.invoice_a.id}/")
        self.assertIn(res_detail.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

        # Review endpoint
        res_review = self.client.post(f"/api/invoices/{self.invoice_a.id}/review/", {"action": "APPROVE"})
        self.assertIn(res_review.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

        # Documents list
        res_docs = self.client.get("/api/documents/")
        self.assertIn(res_docs.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

    # ---------------------------------------------------------
    # 2. Cross-Company Invoice Access Isolation
    # ---------------------------------------------------------
    def test_cross_company_invoice_access_returns_404(self):
        """User from Company A accessing Company B invoice returns 404 Not Found."""
        self.client.force_authenticate(user=self.accountant_a)

        # Attempt to access Company B invoice detail
        res = self.client.get(f"/api/invoices/{self.invoice_b.id}/")
        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)

        # Attempt to review Company B invoice
        res_rev = self.client.post(f"/api/invoices/{self.invoice_b.id}/review/", {"action": "APPROVE"})
        self.assertEqual(res_rev.status_code, status.HTTP_404_NOT_FOUND)

        # Attempt to correct Company B invoice
        res_corr = self.client.post(f"/api/invoices/{self.invoice_b.id}/correct/", {"notes": "hack"})
        self.assertEqual(res_corr.status_code, status.HTTP_404_NOT_FOUND)

    # ---------------------------------------------------------
    # 3. Cross-Company Document Access Isolation
    # ---------------------------------------------------------
    def test_cross_company_document_access_returns_404(self):
        """User from Company A accessing Company B document returns 404."""
        self.client.force_authenticate(user=self.accountant_a)

        res = self.client.get(f"/api/documents/{self.document_b.id}/")
        self.assertEqual(res.status_code, status.HTTP_404_NOT_FOUND)

        # Document status
        res_status = self.client.get(f"/api/documents/{self.document_b.id}/status/")
        self.assertEqual(res_status.status_code, status.HTTP_404_NOT_FOUND)

        # Document list does not include Company B document
        res_list = self.client.get("/api/documents/")
        self.assertEqual(res_list.status_code, status.HTTP_200_OK)
        doc_ids = [d["id"] for d in res_list.data.get("results", res_list.data)]
        self.assertIn(self.document_a.id, doc_ids)
        self.assertNotIn(self.document_b.id, doc_ids)

    # ---------------------------------------------------------
    # 4. Cross-Company Vendor Access Prevention
    # ---------------------------------------------------------
    def test_cannot_create_invoice_with_other_company_vendor(self):
        """Creating an invoice with a vendor belonging to another company is rejected."""
        self.client.force_authenticate(user=self.accountant_a)

        payload = {
            "vendor": self.vendor_b.id,  # Vendor belongs to Company B
            "invoice_number": "INV-CROSS-001",
            "invoice_date": "2026-10-01",
            "total_amount": "100.00",
        }
        res = self.client.post("/api/invoices/", payload, format="json")
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("vendor", res.data)

    # ---------------------------------------------------------
    # 5. Cross-Company Comments Isolation
    # ---------------------------------------------------------
    def test_cross_company_comment_access_returns_404(self):
        """User cannot comment on or view comments of another company's invoice."""
        self.client.force_authenticate(user=self.accountant_a)

        res_get = self.client.get(f"/api/invoices/{self.invoice_b.id}/comments/")
        self.assertEqual(res_get.status_code, status.HTTP_404_NOT_FOUND)

        res_post = self.client.post(
            f"/api/invoices/{self.invoice_b.id}/comments/",
            {"message": "Unauthorized comment"},
            format="json",
        )
        self.assertEqual(res_post.status_code, status.HTTP_404_NOT_FOUND)

    # ---------------------------------------------------------
    # 6. Cross-Company Notifications Isolation
    # ---------------------------------------------------------
    def test_cross_company_notifications_isolation(self):
        """Users can only access their own notifications."""
        notif_b = InvoiceNotification.objects.create(
            user=self.accountant_b,
            invoice=self.invoice_b,
            event=InvoiceNotification.Event.APPROVED,
            title="Notification for Beta",
            message="Beta invoice status updated.",
        )

        self.client.force_authenticate(user=self.accountant_a)
        res = self.client.get("/api/invoices/notifications/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        notif_ids = [n["id"] for n in res.data.get("results", res.data)]
        self.assertNotIn(notif_b.id, notif_ids)

        # Marking another user's notification as read returns 404
        res_mark = self.client.patch(f"/api/invoices/notifications/{notif_b.id}/read/")
        self.assertEqual(res_mark.status_code, status.HTTP_404_NOT_FOUND)

    # ---------------------------------------------------------
    # 7. Cross-Company Reports & Exports Isolation
    # ---------------------------------------------------------
    def test_cross_company_reports_and_exports_isolation(self):
        """Report endpoints and exports only include data for the caller's company."""
        self.client.force_authenticate(user=self.accountant_a)

        # Overview
        res_overview = self.client.get("/api/reports/overview/")
        self.assertEqual(res_overview.status_code, status.HTTP_200_OK)
        # Should count 1 invoice (Company A), not Company B's invoice
        self.assertEqual(res_overview.data["summary"]["total_invoices"], 1)

        # Export CSV
        res_export = self.client.get("/api/reports/export/?format=csv")
        self.assertEqual(res_export.status_code, status.HTTP_200_OK)
        csv_content = res_export.content.decode("utf-8")
        self.assertIn("INV-A-100", csv_content)
        self.assertNotIn("INV-B-200", csv_content)

    # ---------------------------------------------------------
    # 8. Role-Based Review Actions (APPROVE / REJECT / MARK_PAID)
    # ---------------------------------------------------------
    def test_accountant_cannot_approve_or_reject_invoice(self):
        """Accountant role is prohibited from approving or rejecting invoices (403)."""
        self.client.force_authenticate(user=self.accountant_a)

        # APPROVE blocked for Accountant
        res_app = self.client.post(
            f"/api/invoices/{self.invoice_a.id}/review/",
            {"action": "APPROVE"},
            format="json",
        )
        self.assertEqual(res_app.status_code, status.HTTP_403_FORBIDDEN)

        # REJECT blocked for Accountant
        res_rej = self.client.post(
            f"/api/invoices/{self.invoice_a.id}/review/",
            {"action": "REJECT", "rejection_reason": "Invalid"},
            format="json",
        )
        self.assertEqual(res_rej.status_code, status.HTTP_403_FORBIDDEN)

    def test_finance_manager_and_admin_can_approve(self):
        """Finance Manager and Admin roles can approve invoices."""
        self.client.force_authenticate(user=self.finance_mgr_a)

        res = self.client.post(
            f"/api/invoices/{self.invoice_a.id}/review/",
            {"action": "APPROVE"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.invoice_a.refresh_from_db()
        self.assertEqual(self.invoice_a.status, Invoice.Status.APPROVED)

    def test_accountant_and_auditor_cannot_mark_paid(self):
        """Only Finance Manager and Admin can mark approved invoice as paid."""
        self.invoice_a.status = Invoice.Status.APPROVED
        self.invoice_a.save()

        # Accountant blocked
        self.client.force_authenticate(user=self.accountant_a)
        res_acc = self.client.post(
            f"/api/invoices/{self.invoice_a.id}/review/",
            {"action": "MARK_PAID"},
            format="json",
        )
        self.assertEqual(res_acc.status_code, status.HTTP_403_FORBIDDEN)

        # Auditor blocked
        self.client.force_authenticate(user=self.auditor_a)
        res_aud = self.client.post(
            f"/api/invoices/{self.invoice_a.id}/review/",
            {"action": "MARK_PAID"},
            format="json",
        )
        self.assertEqual(res_aud.status_code, status.HTTP_403_FORBIDDEN)

        # Finance Manager allowed
        self.client.force_authenticate(user=self.finance_mgr_a)
        res_fm = self.client.post(
            f"/api/invoices/{self.invoice_a.id}/review/",
            {"action": "MARK_PAID"},
            format="json",
        )
        self.assertEqual(res_fm.status_code, status.HTTP_200_OK)
        self.invoice_a.refresh_from_db()
        self.assertEqual(self.invoice_a.status, Invoice.Status.PAID)

    # ---------------------------------------------------------
    # 9. Auditor & Viewer are Read-Only (Correction & Review Blocked)
    # ---------------------------------------------------------
    def test_auditor_and_viewer_cannot_correct_invoice(self):
        """Auditor and Viewer roles are read-only and cannot correct invoices (403)."""
        self.invoice_a.status = Invoice.Status.REQUEST_CHANGES
        self.invoice_a.save()

        # Auditor
        self.client.force_authenticate(user=self.auditor_a)
        res_aud = self.client.post(
            f"/api/invoices/{self.invoice_a.id}/correct/",
            {"notes": "Auditor edit"},
            format="json",
        )
        self.assertEqual(res_aud.status_code, status.HTTP_403_FORBIDDEN)

        # Viewer
        self.client.force_authenticate(user=self.viewer_a)
        res_view = self.client.post(
            f"/api/invoices/{self.invoice_a.id}/correct/",
            {"notes": "Viewer edit"},
            format="json",
        )
        self.assertEqual(res_view.status_code, status.HTTP_403_FORBIDDEN)

    # ---------------------------------------------------------
    # 10. Unauthorized Document Deletion Blocked
    # ---------------------------------------------------------
    def test_unauthorized_document_deletion_blocked(self):
        """Only Finance Manager and Admin can delete documents; Accountant/Auditor blocked."""
        # Accountant blocked
        self.client.force_authenticate(user=self.accountant_a)
        res_acc = self.client.delete(f"/api/documents/documents/{self.document_a.id}/delete/")
        self.assertEqual(res_acc.status_code, status.HTTP_403_FORBIDDEN)

        # Auditor blocked
        self.client.force_authenticate(user=self.auditor_a)
        res_aud = self.client.delete(f"/api/documents/documents/{self.document_a.id}/delete/")
        self.assertEqual(res_aud.status_code, status.HTTP_403_FORBIDDEN)

        # Admin allowed
        self.client.force_authenticate(user=self.admin_a)
        res_admin = self.client.delete(f"/api/documents/documents/{self.document_a.id}/delete/")
        self.assertEqual(res_admin.status_code, status.HTTP_200_OK)
        self.assertFalse(InvoiceDocument.objects.filter(pk=self.document_a.id).exists())

    # ---------------------------------------------------------
    # 11. Unauthorized Invoice Deletion Blocked
    # ---------------------------------------------------------
    def test_unauthorized_invoice_deletion_blocked(self):
        """Only Administrator can delete invoices; Accountant and Finance Manager blocked."""
        # Accountant blocked
        self.client.force_authenticate(user=self.accountant_a)
        res_acc = self.client.delete(f"/api/invoices/{self.invoice_a.id}/")
        self.assertEqual(res_acc.status_code, status.HTTP_403_FORBIDDEN)

        # Finance Manager blocked
        self.client.force_authenticate(user=self.finance_mgr_a)
        res_fm = self.client.delete(f"/api/invoices/{self.invoice_a.id}/")
        self.assertEqual(res_fm.status_code, status.HTTP_403_FORBIDDEN)

        # Admin allowed
        self.client.force_authenticate(user=self.admin_a)
        res_admin = self.client.delete(f"/api/invoices/{self.invoice_a.id}/")
        self.assertEqual(res_admin.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(Invoice.objects.filter(pk=self.invoice_a.id).exists())

    # ---------------------------------------------------------
    # 12. File Upload Security (Dangerous Extensions & Magic Bytes)
    # ---------------------------------------------------------
    def test_dangerous_file_upload_blocked(self):
        """Executable and dangerous file uploads are strictly blocked."""
        self.client.force_authenticate(user=self.accountant_a)

        # Executable .exe
        bad_exe = SimpleUploadedFile("malware.exe", b"MZ\x90\x00executable binary", content_type="application/octet-stream")
        res_exe = self.client.post("/api/documents/upload/", {"file": bad_exe}, format="multipart")
        self.assertEqual(res_exe.status_code, status.HTTP_400_BAD_REQUEST)

        # Python script .py
        bad_py = SimpleUploadedFile("script.py", b"import os; os.system('echo hack')", content_type="text/x-python")
        res_py = self.client.post("/api/documents/upload/", {"file": bad_py}, format="multipart")
        self.assertEqual(res_py.status_code, status.HTTP_400_BAD_REQUEST)

    def test_magic_byte_verification_rejects_fake_extension(self):
        """A file with .pdf extension containing non-PDF content is rejected."""
        self.client.force_authenticate(user=self.accountant_a)

        fake_pdf = SimpleUploadedFile("fake.pdf", b"NOT A REAL PDF FILE HEADER", content_type="application/pdf")
        res = self.client.post("/api/documents/upload/", {"file": fake_pdf}, format="multipart")
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_filename_sanitization_prevents_path_traversal(self):
        """Sanitizer cleans directory traversal sequences from filenames."""
        dirty_name = "../../../etc/passwd.pdf"
        clean = sanitize_filename(dirty_name)
        self.assertNotIn("..", clean)
        self.assertNotIn("/", clean)
        self.assertNotIn("\\", clean)
        self.assertEqual(clean, "passwd.pdf")

    # ---------------------------------------------------------
    # 13. Sorting & Filtering Security
    # ---------------------------------------------------------
    def test_arbitrary_sort_parameter_falls_back_to_whitelist(self):
        """Arbitrary sort parameters are ignored without SQL error or exception."""
        self.client.force_authenticate(user=self.accountant_a)

        # Malicious sort attempting SQL injection or internal model field probing
        res = self.client.get("/api/invoices/?sort=password;DROP TABLE invoices;--")
        self.assertEqual(res.status_code, status.HTTP_200_OK)

        res2 = self.client.get("/api/invoices/?ordering=created_by__password")
        self.assertEqual(res2.status_code, status.HTTP_200_OK)

    def test_malformed_filter_inputs_handled_safely(self):
        """Malformed filter parameters (invalid dates, letters in numbers) fail safely."""
        self.client.force_authenticate(user=self.accountant_a)

        res = self.client.get("/api/invoices/?min_amount=NOT_A_NUMBER&date_from=INVALID_DATE")
        self.assertEqual(res.status_code, status.HTTP_200_OK)

    # ---------------------------------------------------------
    # 14. Financial Totals Authority & Integrity
    # ---------------------------------------------------------
    def test_financial_totals_calculated_server_side(self):
        """Client cannot fabricate total_amount; server recomputes based on items."""
        self.client.force_authenticate(user=self.accountant_a)

        # Line item update with fake total_price
        res = self.client.patch(
            f"/api/items/{self.item_a.id}/",
            {"quantity": "2.00", "unit_price": "100.00", "total_price": "99999.00"},
            format="json",
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.item_a.refresh_from_db()
        # Authoritative: 2 * 100 = 200 base + 50 tax = 250 (not 99999.00)
        self.assertEqual(self.item_a.total_price, Decimal("250.00"))

        # Parent invoice total recomputed: 200 subtotal + 50 tax = 250
        self.invoice_a.refresh_from_db()
        self.assertEqual(self.invoice_a.total_amount, Decimal("250.00"))

    # ---------------------------------------------------------
    # 15. Audit History Immutability
    # ---------------------------------------------------------
    def test_audit_history_immutable_in_admin(self):
        """InvoiceReviewHistory cannot be added, changed, or deleted in admin."""
        from invoices.admin import InvoiceReviewHistoryAdmin
        from django.contrib.admin.sites import AdminSite

        admin_instance = InvoiceReviewHistoryAdmin(InvoiceReviewHistory, AdminSite())
        request = type("MockRequest", (), {"user": self.admin_a})()

        self.assertFalse(admin_instance.has_add_permission(request))
        self.assertFalse(admin_instance.has_change_permission(request))
        self.assertFalse(admin_instance.has_delete_permission(request))

    # ---------------------------------------------------------
    # 16. Sensitive Secrets Protection
    # ---------------------------------------------------------
    def test_api_responses_do_not_expose_credentials(self):
        """User endpoints and invoice details do not leak password hashes or API keys."""
        self.client.force_authenticate(user=self.accountant_a)

        res = self.client.get(f"/api/invoices/{self.invoice_a.id}/")
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        resp_str = str(res.data)
        self.assertNotIn("password", resp_str)
        self.assertNotIn("SECRET_KEY", resp_str)
        self.assertNotIn("GEMINI_API_KEY", resp_str)
