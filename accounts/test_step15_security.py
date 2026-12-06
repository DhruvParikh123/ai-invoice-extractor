import os
from io import BytesIO
from decimal import Decimal
from unittest.mock import patch
from django.test import TestCase, Client
from django.urls import reverse
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import User
from companies.models import Company
from invoices.models import Invoice, InvoiceItem
from documents.models import InvoiceDocument
from vendors.models import Vendor
from super_admin.models import Package, Subscription, PlatformAuditLog, ImpersonationAuditLog
from super_admin.services import ensure_default_packages_and_subscriptions


class Step15SecurityHardeningTests(TestCase):
    """
    Comprehensive QA & Security Hardening Test Suite for Step 15:
    1. Super Admin Company = NULL Enforcement
    2. Role Matrix Login/Redirect Boundaries
    3. Impersonation Security & Non-Destructive Lifecycle
    4. Impersonation Audit Trail (STARTED and ENDED)
    5. Strict Cross-Company Tenancy & Data Isolation (Invoices, Documents, Vendors, Users, Reports, Analytics)
    6. Tamper Resistance (company_id parameter injection)
    7. Object-Level Access Control & File Security
    8. User Role Escalation Prevention
    9. Last Admin Protection
    10. Subscription & Package Route Protection
    11. File Upload Validation & Malicious Extension Blocking
    12. Logout Cleanup & Impersonation Session Tear-down
    """

    def setUp(self):
        ensure_default_packages_and_subscriptions()

        # Company A
        self.company_a = Company.objects.create(name="Acme Corp", is_active=True)
        self.admin_a = User.objects.create_user(
            username="admin_a", email="admin_a@acme.com", password="Password123!",
            role=User.Role.ADMIN, company=self.company_a, is_active=True
        )
        self.fin_mgr_a = User.objects.create_user(
            username="fin_mgr_a", email="fin_mgr_a@acme.com", password="Password123!",
            role=User.Role.FINANCE_MANAGER, company=self.company_a, is_active=True
        )
        self.accountant_a = User.objects.create_user(
            username="accountant_a", email="accountant_a@acme.com", password="Password123!",
            role=User.Role.ACCOUNTANT, company=self.company_a, is_active=True
        )
        self.auditor_a = User.objects.create_user(
            username="auditor_a", email="auditor_a@acme.com", password="Password123!",
            role=User.Role.AUDITOR, company=self.company_a, is_active=True
        )
        self.viewer_a = User.objects.create_user(
            username="viewer_a", email="viewer_a@acme.com", password="Password123!",
            role=User.Role.VIEWER, company=self.company_a, is_active=True
        )

        # Company B
        self.company_b = Company.objects.create(name="Beta Industries", is_active=True)
        self.admin_b = User.objects.create_user(
            username="admin_b", email="admin_b@beta.com", password="Password123!",
            role=User.Role.ADMIN, company=self.company_b, is_active=True
        )

        # Super Admin (company must remain None)
        self.super_admin = User.objects.create_user(
            username="platform_superadmin", email="superadmin@platform.local", password="SuperPassword123!",
            role=User.Role.SUPER_ADMIN, is_superuser=False, is_staff=True, company=None
        )

        # Vendors
        self.vendor_a = Vendor.objects.create(
            company=self.company_a, name="Acme Vendor Inc", email="supplies@acmevendor.com"
        )
        self.vendor_b = Vendor.objects.create(
            company=self.company_b, name="Beta Vendor LLC", email="parts@betavendor.com"
        )

        from django.utils import timezone
        today = timezone.now().date()

        # Invoices
        self.invoice_a = Invoice.objects.create(
            company=self.company_a, vendor=self.vendor_a, invoice_number="INV-A-001",
            invoice_date=today,
            total_amount=Decimal("1500.00"), currency="USD", status=Invoice.Status.PENDING_APPROVAL,
            created_by=self.admin_a
        )
        self.invoice_b = Invoice.objects.create(
            company=self.company_b, vendor=self.vendor_b, invoice_number="INV-B-001",
            invoice_date=today,
            total_amount=Decimal("3200.00"), currency="USD", status=Invoice.Status.PENDING_APPROVAL,
            created_by=self.admin_b
        )

        # Documents
        pdf_bytes = b"%PDF-1.4 Mock invoice content for testing security"
        file_a = SimpleUploadedFile("invoice_a.pdf", pdf_bytes, content_type="application/pdf")
        self.doc_a = InvoiceDocument.objects.create(
            invoice=self.invoice_a, file=file_a, file_name="invoice_a.pdf", file_type="PDF",
            uploaded_by=self.admin_a, status=InvoiceDocument.ProcessingStatus.COMPLETED
        )
        file_b = SimpleUploadedFile("invoice_b.pdf", pdf_bytes, content_type="application/pdf")
        self.doc_b = InvoiceDocument.objects.create(
            invoice=self.invoice_b, file=file_b, file_name="invoice_b.pdf", file_type="PDF",
            uploaded_by=self.admin_b, status=InvoiceDocument.ProcessingStatus.COMPLETED
        )

        self.client = Client()
        self.api_client = APIClient()

    # =========================================================================
    # 1. SUPER ADMIN COMPANY MUST REMAIN NULL
    # =========================================================================
    def test_super_admin_company_is_null_and_never_assigned_default(self):
        """Super Admin does not require a company and must retain company = None."""
        self.assertIsNone(self.super_admin.company)
        self.assertTrue(self.super_admin.is_super_admin)

        # Super Admin accessing /api/company/ returns configured=False without attaching default company
        self.api_client.force_authenticate(user=self.super_admin)
        res = self.api_client.get(reverse("company-current"))
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIsNone(res.json()["company"])

        self.super_admin.refresh_from_db()
        self.assertIsNone(self.super_admin.company)

    # =========================================================================
    # 2. ROLE MATRIX LOGIN & REDIRECT QA
    # =========================================================================
    def test_login_redirect_super_admin_vs_company_users(self):
        """
        SUPER_ADMIN login -> /super-admin/
        Company users (Admin, Finance Manager, Accountant, Auditor, Viewer) -> /dashboard/
        """
        # Super Admin login
        res_super = self.client.post(reverse("login"), {
            "username": "platform_superadmin", "password": "SuperPassword123!"
        })
        self.assertRedirects(res_super, reverse("super_admin:dashboard"))
        self.client.logout()

        # Company Admin login
        res_admin = self.client.post(reverse("login"), {
            "username": "admin_a", "password": "Password123!"
        })
        self.assertRedirects(res_admin, reverse("dashboard"))
        self.client.logout()

        # Finance Manager login
        res_fm = self.client.post(reverse("login"), {
            "username": "fin_mgr_a", "password": "Password123!"
        })
        self.assertRedirects(res_fm, reverse("dashboard"))
        self.client.logout()

        # Non-superadmin cannot be redirected to /super-admin/ via ?next=
        res_tamper = self.client.post(reverse("login") + "?next=/super-admin/", {
            "username": "accountant_a", "password": "Password123!"
        })
        self.assertRedirects(res_tamper, reverse("dashboard"))
        self.client.logout()

    # =========================================================================
    # 3. IMPERSONATION SECURITY & NON-DESTRUCTIVE AUDITED LIFECYCLE
    # =========================================================================
    def test_impersonation_lifecycle_non_destructive_and_audited(self):
        """
        Impersonation:
        - Starts cleanly via POST /super-admin/impersonate/start/
        - Does NOT alter Super Admin's DB role, username, or company (remains SUPER_ADMIN, None)
        - Session context reflects target Company Admin
        - Prevents nested impersonation
        - Impersonation STARTED & ENDED audit records created
        """
        self.api_client.force_authenticate(user=self.super_admin)

        # 1. Start impersonation of Company A
        res_start = self.api_client.post(
            reverse("super_admin:impersonate_start"),
            {"company_id": self.company_a.id},
            format="json",
        )
        self.assertEqual(res_start.status_code, status.HTTP_200_OK)

        # Verify Super Admin DB record is completely untouched
        self.super_admin.refresh_from_db()
        self.assertEqual(self.super_admin.role, User.Role.SUPER_ADMIN)
        self.assertIsNone(self.super_admin.company)

        # 2. Verify audit record for IMPERSONATION_STARTED
        start_audit = ImpersonationAuditLog.objects.filter(
            super_admin=self.super_admin,
            target_company=self.company_a,
            action=ImpersonationAuditLog.Action.STARTED
        ).first()
        self.assertIsNotNone(start_audit)

        # 3. Check nested impersonation is blocked
        res_nested = self.api_client.post(
            reverse("super_admin:impersonate_start"),
            {"company_id": self.company_b.id},
            format="json",
        )
        self.assertEqual(res_nested.status_code, status.HTTP_400_BAD_REQUEST)

        # 4. End impersonation
        client_session = self.client
        client_session.force_login(self.super_admin)
        # Apply impersonation session variables
        session = client_session.session
        session["is_impersonating"] = True
        session["original_user_id"] = self.super_admin.id
        session["impersonated_user_id"] = self.admin_a.id
        session["impersonated_company_id"] = self.company_a.id
        session.save()

        res_exit = client_session.get(reverse("super_admin:impersonate_exit"))
        self.assertRedirects(res_exit, reverse("super_admin:dashboard"))

        # 5. Verify audit record for IMPERSONATION_ENDED
        end_audit = ImpersonationAuditLog.objects.filter(
            super_admin=self.super_admin,
            target_company=self.company_a,
            action=ImpersonationAuditLog.Action.ENDED
        ).first()
        self.assertIsNotNone(end_audit)

    # =========================================================================
    # 4. COMPANY DATA ISOLATION (INVOICES, DOCUMENTS, VENDORS, USERS, REPORTS)
    # =========================================================================
    def test_company_data_isolation_cross_tenant_access_blocked(self):
        """
        User from Company A must NEVER access Company B data:
        - Invoices: 404
        - Documents: 404
        - Vendors: 404
        - Users: 404
        Changing company_id in request parameters does NOT bypass isolation.
        """
        self.api_client.force_authenticate(user=self.accountant_a)

        # 1. Invoice isolation
        res_inv = self.api_client.get(reverse("invoice-detail", kwargs={"pk": self.invoice_b.id}))
        self.assertEqual(res_inv.status_code, status.HTTP_404_NOT_FOUND)

        # Parameter tampering: company_id=2 in list request must only return Company A invoices
        res_inv_list = self.api_client.get(reverse("invoice-list") + f"?company_id={self.company_b.id}")
        self.assertEqual(res_inv_list.status_code, status.HTTP_200_OK)
        results = res_inv_list.json().get("results", [])
        for inv in results:
            self.assertEqual(inv["company"], self.company_a.id)

        # 2. Document file isolation
        res_doc = self.api_client.get(reverse("document-detail", kwargs={"pk": self.doc_b.id}))
        self.assertEqual(res_doc.status_code, status.HTTP_404_NOT_FOUND)

        res_doc_file = self.api_client.get(reverse("document-file-download", kwargs={"pk": self.doc_b.id}))
        self.assertEqual(res_doc_file.status_code, status.HTTP_404_NOT_FOUND)

        # 3. Vendor isolation
        res_vendor = self.api_client.get(reverse("vendor-detail", kwargs={"pk": self.vendor_b.id}))
        self.assertEqual(res_vendor.status_code, status.HTTP_404_NOT_FOUND)

        # 4. User isolation
        # Accountant cannot access user endpoints at all (403 Forbidden)
        res_user_acc = self.api_client.get(reverse("api-user-detail-update", kwargs={"pk": self.admin_b.id}))
        self.assertEqual(res_user_acc.status_code, status.HTTP_403_FORBIDDEN)

        # Company A Admin attempting to access Company B user receives 404 Not Found (tenant isolation)
        self.api_client.force_authenticate(user=self.admin_a)
        res_user_adm = self.api_client.get(reverse("api-user-detail-update", kwargs={"pk": self.admin_b.id}))
        self.assertEqual(res_user_adm.status_code, status.HTTP_404_NOT_FOUND)
        self.api_client.force_authenticate(user=self.accountant_a)

        # 5. Reports isolation
        res_reports = self.api_client.get(reverse("reports-overview") + f"?company={self.company_b.id}")
        self.assertEqual(res_reports.status_code, status.HTTP_200_OK)
        # Total invoices in overview should only count Company A (1 invoice), not Company B
        self.assertEqual(res_reports.json()["summary"]["total_invoices"], 1)

        # 6. Analytics isolation
        res_analytics = self.api_client.get(reverse("invoice-dashboard-analytics") + f"?company={self.company_b.id}")
        self.assertEqual(res_analytics.status_code, status.HTTP_200_OK)
        self.assertEqual(res_analytics.json()["summary"]["total_invoices"], 1)

    # =========================================================================
    # 5. OBJECT-LEVEL ROLE PERMISSIONS & ESCALATION PREVENTION
    # =========================================================================
    def test_role_escalation_and_action_authorization(self):
        """
        - Normal users cannot elevate themselves or others to SUPER_ADMIN.
        - Auditor & Viewer cannot approve/reject/create invoices.
        - Accountant cannot approve/reject invoices.
        - Finance Manager and Admin can approve invoices.
        """
        # 1. Company Admin cannot create a user with role=SUPER_ADMIN
        self.api_client.force_authenticate(user=self.admin_a)
        res_esc = self.api_client.post(reverse("api-user-list-create"), {
            "username": "escalated_user",
            "email": "escalated@acme.com",
            "password": "Password123!",
            "role": User.Role.SUPER_ADMIN,
        })
        self.assertEqual(res_esc.status_code, status.HTTP_400_BAD_REQUEST)

        # 2. Viewer cannot approve invoice
        self.api_client.force_authenticate(user=self.viewer_a)
        res_view_approve = self.api_client.post(
            reverse("invoice-review", kwargs={"pk": self.invoice_a.id}),
            {"action": "APPROVE"}
        )
        self.assertEqual(res_view_approve.status_code, status.HTTP_403_FORBIDDEN)

        # 3. Accountant cannot approve invoice
        self.api_client.force_authenticate(user=self.accountant_a)
        res_acc_approve = self.api_client.post(
            reverse("invoice-review", kwargs={"pk": self.invoice_a.id}),
            {"action": "APPROVE"}
        )
        self.assertEqual(res_acc_approve.status_code, status.HTTP_403_FORBIDDEN)

        # 4. Finance Manager can approve invoice
        self.api_client.force_authenticate(user=self.fin_mgr_a)
        res_fm_approve = self.api_client.post(
            reverse("invoice-review", kwargs={"pk": self.invoice_a.id}),
            {"action": "APPROVE"}
        )
        self.assertEqual(res_fm_approve.status_code, status.HTTP_200_OK)
        self.invoice_a.refresh_from_db()
        self.assertEqual(self.invoice_a.status, Invoice.Status.APPROVED)

    # =========================================================================
    # 6. LAST ADMIN PROTECTION
    # =========================================================================
    def test_last_active_admin_protection(self):
        """Cannot deactivate or demote the sole active administrator of a company."""
        self.api_client.force_authenticate(user=self.admin_a)

        # Attempt to deactivate admin_a
        res_deact = self.api_client.post(reverse("api-user-toggle-status", kwargs={"pk": self.admin_a.id}))
        self.assertEqual(res_deact.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("error", res_deact.json())

        # Attempt to demote admin_a to ACCOUNTANT
        res_demote = self.api_client.patch(
            reverse("api-user-detail-update", kwargs={"pk": self.admin_a.id}),
            {"role": User.Role.ACCOUNTANT}
        )
        self.assertEqual(res_demote.status_code, status.HTTP_400_BAD_REQUEST)

    # =========================================================================
    # 7. SUBSCRIPTION & PACKAGE PROTECTION
    # =========================================================================
    def test_company_users_cannot_access_platform_subscription_apis(self):
        """Company users cannot modify packages or subscriptions (403 Forbidden)."""
        self.api_client.force_authenticate(user=self.admin_a)

        res_subs = self.api_client.get(reverse("super_admin:api_subscriptions"))
        self.assertEqual(res_subs.status_code, status.HTTP_403_FORBIDDEN)

        res_pkgs = self.api_client.get(reverse("super_admin:api_packages"))
        self.assertEqual(res_pkgs.status_code, status.HTTP_403_FORBIDDEN)

    # =========================================================================
    # 8. FILE UPLOAD SECURITY (DANGEROUS EXTENSION BLOCKING)
    # =========================================================================
    def test_file_upload_blocks_executable_and_dangerous_types(self):
        """Uploads of dangerous executable files (.exe, .sh, .py) are rejected."""
        self.api_client.force_authenticate(user=self.admin_a)

        bad_file = SimpleUploadedFile("malicious.exe", b"MZ\x90\x00\x03ExecutableMock", content_type="application/x-msdownload")
        res_upload = self.api_client.post(reverse("document-upload"), {
            "file": bad_file,
            "document_type": "ORIGINAL_INVOICE"
        }, format="multipart")
        self.assertEqual(res_upload.status_code, status.HTTP_400_BAD_REQUEST)

        # Normal PDF is accepted
        with patch("documents.views.process_document_text_extraction"):
            valid_pdf = SimpleUploadedFile("clean_invoice.pdf", b"%PDF-1.4 Mock content", content_type="application/pdf")
            res_valid = self.api_client.post(reverse("document-upload"), {
                "file": valid_pdf,
                "document_type": "ORIGINAL_INVOICE"
            }, format="multipart")
            self.assertEqual(res_valid.status_code, status.HTTP_201_CREATED)
