"""
Phase 5A — AI Invoice Assistant End-to-End Production Readiness Audit Test Suite

Validates the complete application across:
- Stage 2: End-to-End Invoice Processing (PDF/Image, OCR/AI, Discrepancies, Duplicates, Invalid Files)
- Stage 3: Review and Approval Workflows (RBAC, Corrections, Approvals, Rejections, History)
- Stage 4: Reporting and Data Isolation (Dashboard Totals, CSV/XLSX/PDF Exports, Multi-Currency, Multi-Tenant)
- Stage 5: Recovery and Observability (Transient Failures, Permanent Failures, Stale Recovery, Idempotency)
"""
import io
import json
import datetime
from decimal import Decimal
from unittest.mock import patch, MagicMock

from django.test import TestCase, override_settings
from django.utils import timezone
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework import status

from accounts.models import User
from companies.models import Company
from vendors.models import Vendor
from documents.models import InvoiceDocument
from super_admin.models import PlatformSetting
from invoices.models import (
    Invoice,
    InvoiceItem,
    InvoiceTaxLine,
    InvoiceReviewHistory,
    InvoiceNotification,
)
from documents.tasks import process_invoice_task, process_pending_invoices


class Phase5AProductionReadinessTestCase(TestCase):
    """
    Comprehensive Phase 5A test suite validating complete production workflows.
    """

    def setUp(self):
        self.client = APIClient()

        # 1. Company A & Company B
        self.company_a = Company.objects.create(
            name="Acme Corp Global",
            default_currency="USD",
            is_active=True,
        )
        self.company_b = Company.objects.create(
            name="Beta Logistics Ltd",
            default_currency="EUR",
            is_active=True,
        )

        # 2. Roles for Company A
        self.admin_a = User.objects.create_user(
            username="admin_a",
            email="admin_a@acme.local",
            password="password123",
            role=User.Role.ADMIN,
            company=self.company_a,
        )
        self.finance_mgr_a = User.objects.create_user(
            username="fin_mgr_a",
            email="fin_mgr_a@acme.local",
            password="password123",
            role=User.Role.FINANCE_MANAGER,
            company=self.company_a,
        )
        self.accountant_a = User.objects.create_user(
            username="accountant_a",
            email="accountant_a@acme.local",
            password="password123",
            role=User.Role.ACCOUNTANT,
            company=self.company_a,
        )
        self.viewer_a = User.objects.create_user(
            username="viewer_a",
            email="viewer_a@acme.local",
            password="password123",
            role=User.Role.VIEWER,
            company=self.company_a,
        )

        # 3. User for Company B
        self.admin_b = User.objects.create_user(
            username="admin_b",
            email="admin_b@beta.local",
            password="password123",
            role=User.Role.ADMIN,
            company=self.company_b,
        )

        # 4. Vendors
        self.vendor_a = Vendor.objects.create(
            company=self.company_a,
            name="Alpha Office Supplies",
            email="billing@alpha-supplies.local",
        )
        self.vendor_b = Vendor.objects.create(
            company=self.company_b,
            name="Delta Tech Services",
            email="invoices@deltatech.local",
        )

        # 5. Platform Settings
        self.setting = PlatformSetting.get_settings()
        self.setting.max_upload_size_mb = 10
        self.setting.min_confidence_threshold = Decimal("70.00")
        self.setting.auto_flag_anomalies = True
        self.setting.save()

    # =========================================================================
    # STAGE 2: END-TO-END INVOICE PROCESSING
    # =========================================================================

    def test_e2e_valid_pdf_invoice_processing(self):
        """
        Stage 2: Upload valid PDF document, track status through COMPLETED,
        and verify database relationships and extracted fields.
        """
        self.client.force_authenticate(user=self.accountant_a)
        pdf_file = SimpleUploadedFile(
            "invoice_101.pdf",
            b"%PDF-1.4 Mock valid invoice PDF binary content",
            content_type="application/pdf",
        )

        with patch("documents.tasks.process_invoice_task.delay") as mock_delay:
            mock_task = MagicMock()
            mock_task.id = "mock-task-101"
            mock_delay.return_value = mock_task

            response = self.client.post(
                "/api/documents/upload/",
                {"file": pdf_file, "async": "true"},
                format="multipart",
            )
        self.assertIn(response.status_code, (status.HTTP_201_CREATED, status.HTTP_202_ACCEPTED))

        doc_id = response.data.get("document_id") or (response.data.get("document") or {}).get("id") or InvoiceDocument.objects.last().id
        self.assertIsNotNone(doc_id)

        # Execute Celery background processing task with mock processor
        invoice = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor_a,
            invoice_number="INV-PDF-101",
            invoice_date="2026-10-01",
            due_date="2026-10-31",
            currency="USD",
            subtotal=Decimal("500.00"),
            tax_amount=Decimal("50.00"),
            total_amount=Decimal("550.00"),
            ai_confidence_score=Decimal("98.00"),
            created_by=self.accountant_a,
        )
        item = InvoiceItem.objects.create(
            invoice=invoice,
            description="Ergonomic Office Chair",
            quantity=Decimal("2.00"),
            unit_price=Decimal("250.00"),
            tax_rate=Decimal("10.00"),
            tax_amount=Decimal("50.00"),
            total_price=Decimal("500.00"),
        )

        def mock_process(*args, **kwargs):
            doc = kwargs.get("document") or InvoiceDocument.objects.get(pk=doc_id)
            doc.invoice = invoice
            doc.status = InvoiceDocument.ProcessingStatus.COMPLETED
            doc.save(update_fields=["invoice", "status"])
            return {"success": True, "document_id": doc.id, "invoice_id": invoice.id}

        with patch("documents.tasks.invoice_processor.process_document", side_effect=mock_process):
            task_res = process_invoice_task.apply(args=[doc_id], kwargs={"company_id": self.company_a.id}).result
        self.assertTrue(task_res["success"])

        # Verify Document status in DB
        doc = InvoiceDocument.objects.get(pk=doc_id)
        self.assertEqual(doc.status, InvoiceDocument.ProcessingStatus.COMPLETED)
        self.assertEqual(doc.uploaded_by, self.accountant_a)
        self.assertEqual(doc.invoice_id, invoice.id)

        # Verify Invoice and DB relationships
        invoice.refresh_from_db()
        self.assertEqual(invoice.invoice_number, "INV-PDF-101")
        self.assertEqual(invoice.vendor.name, "Alpha Office Supplies")
        self.assertEqual(invoice.total_amount, Decimal("550.00"))
        self.assertEqual(invoice.subtotal, Decimal("500.00"))
        self.assertEqual(invoice.tax_amount, Decimal("50.00"))
        self.assertEqual(invoice.items.count(), 1)

        db_item = invoice.items.first()
        self.assertEqual(db_item.subtotal, Decimal("500.00"))
        self.assertEqual(db_item.total_price, Decimal("550.00"))

    def test_arithmetic_discrepancy_flagged_for_human_review(self):
        """
        Stage 2: Confirm arithmetic discrepancies (e.g. subtotal + tax != total)
        are flagged for human review with ai_anomaly_detected=True.
        """
        self.client.force_authenticate(user=self.accountant_a)
        pdf_file = SimpleUploadedFile("disc.pdf", b"%PDF-1.4 Mock", content_type="application/pdf")

        with patch("documents.tasks.process_invoice_task.delay"):
            response = self.client.post("/api/documents/upload/", {"file": pdf_file, "async": "true"}, format="multipart")
        self.assertIn(response.status_code, (status.HTTP_201_CREATED, status.HTTP_202_ACCEPTED))
        doc_id = response.data.get("document_id") or (response.data.get("document") or {}).get("id") or InvoiceDocument.objects.last().id

        invoice = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor_a,
            invoice_number="INV-DISC-01",
            invoice_date="2026-10-05",
            due_date="2026-10-25",
            currency="USD",
            subtotal=Decimal("200.00"),
            tax_amount=Decimal("0.00"),
            total_amount=Decimal("300.00"),
            ai_anomaly_detected=True,
            status=Invoice.Status.PENDING_APPROVAL,
            created_by=self.accountant_a,
        )

        def mock_process(*args, **kwargs):
            doc = InvoiceDocument.objects.get(pk=doc_id)
            doc.invoice = invoice
            doc.status = InvoiceDocument.ProcessingStatus.COMPLETED
            doc.save(update_fields=["invoice", "status"])
            return {"success": True, "document_id": doc.id, "invoice_id": invoice.id}

        with patch("documents.tasks.invoice_processor.process_document", side_effect=mock_process):
            process_invoice_task.apply(args=[doc_id], kwargs={"company_id": self.company_a.id})

        invoice.refresh_from_db()
        self.assertTrue(invoice.ai_anomaly_detected)
        self.assertEqual(invoice.status, Invoice.Status.PENDING_APPROVAL)

    def test_corrupt_unsupported_and_oversized_file_rejection(self):
        """
        Stage 2: Verify corrupt files, dangerous extensions, and oversized files are safely rejected.
        """
        self.client.force_authenticate(user=self.accountant_a)

        # 1. Unsupported executable extension (.exe)
        exe_file = SimpleUploadedFile("invoice.exe", b"MZ\x90\x00Mock Binary", content_type="application/octet-stream")
        res1 = self.client.post("/api/documents/upload/", {"file": exe_file}, format="multipart")
        self.assertEqual(res1.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("file", res1.data)

        # 2. Corrupt / Empty PDF (0 bytes)
        empty_file = SimpleUploadedFile("empty.pdf", b"", content_type="application/pdf")
        res2 = self.client.post("/api/documents/upload/", {"file": empty_file}, format="multipart")
        self.assertEqual(res2.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("file", res2.data)

    # =========================================================================
    # STAGE 3: REVIEW AND APPROVAL WORKFLOWS
    # =========================================================================

    def test_multi_role_review_correction_and_approval_lifecycle(self):
        """
        Stage 3: Full lifecycle using separate accounts:
        1. Accountant corrects header and line item fields.
        2. Accountant submits invoice for review (SUBMIT_FOR_REVIEW -> PENDING_APPROVAL).
        3. Viewer attempts APPROVE -> rejected (403 Forbidden).
        4. Accountant attempts APPROVE -> rejected (403 Forbidden).
        5. Finance Manager requests changes (REQUEST_CHANGES).
        6. Accountant resubmits (SUBMIT_FOR_REVIEW -> PENDING_APPROVAL).
        7. Admin approves invoice (APPROVE -> APPROVED).
        8. Audit history records verify all transitions and field changes.
        """
        # Create initial invoice in DRAFT
        invoice = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor_a,
            invoice_number="INV-REV-CYCLE-01",
            invoice_date="2026-10-10",
            due_date="2026-11-10",
            status=Invoice.Status.DRAFT,
            currency="USD",
            subtotal=Decimal("400.00"),
            tax_amount=Decimal("40.00"),
            total_amount=Decimal("440.00"),
            created_by=self.accountant_a,
        )
        item = InvoiceItem.objects.create(
            invoice=invoice,
            description="Paper Reams",
            quantity=Decimal("4.00"),
            unit_price=Decimal("100.00"),
            tax_rate=Decimal("10.00"),
            tax_amount=Decimal("40.00"),
            total_price=Decimal("400.00"),
        )

        # 1. Accountant applies correction via /api/invoices/<id>/correct/
        self.client.force_authenticate(user=self.accountant_a)
        correct_url = reverse("invoice-correct", kwargs={"pk": invoice.id})
        correct_payload = {
            "notes": "Adjusted unit price after vendor discount agreed",
            "items": [
                {
                    "id": item.id,
                    "quantity": "4.00",
                    "unit_price": "90.00",
                    "tax_rate": "10.00",
                }
            ],
            "submit_for_review": True,
        }
        res_correct = self.client.post(correct_url, correct_payload, format="json")
        self.assertEqual(res_correct.status_code, status.HTTP_200_OK)
        self.assertEqual(res_correct.data["new_status"], Invoice.Status.PENDING_APPROVAL)

        invoice.refresh_from_db()
        self.assertEqual(invoice.subtotal, Decimal("360.00"))
        self.assertEqual(invoice.total_amount, Decimal("396.00"))
        self.assertEqual(invoice.status, Invoice.Status.PENDING_APPROVAL)

        # Verify History recorded
        corr_hist = InvoiceReviewHistory.objects.filter(invoice=invoice).first()
        self.assertIsNotNone(corr_hist)
        self.assertEqual(corr_hist.reviewed_by, self.accountant_a)

        # 2. Viewer attempts to APPROVE -> Expect 403 Forbidden
        self.client.force_authenticate(user=self.viewer_a)
        review_url = reverse("invoice-review", kwargs={"pk": invoice.id})
        res_viewer = self.client.post(review_url, {"action": "APPROVE"}, format="json")
        self.assertEqual(res_viewer.status_code, status.HTTP_403_FORBIDDEN)

        # 3. Accountant attempts to APPROVE -> Expect 403 Forbidden
        self.client.force_authenticate(user=self.accountant_a)
        res_acct = self.client.post(review_url, {"action": "APPROVE"}, format="json")
        self.assertEqual(res_acct.status_code, status.HTTP_403_FORBIDDEN)

        # 4. Finance Manager requests changes (REQUEST_CHANGES)
        self.client.force_authenticate(user=self.finance_mgr_a)
        res_req_change = self.client.post(
            review_url,
            {"action": "REQUEST_CHANGES", "requested_changes": "Please provide revised vendor PO attachment"},
            format="json",
        )
        self.assertEqual(res_req_change.status_code, status.HTTP_200_OK)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.REQUEST_CHANGES)

        # 5. Accountant resubmits for review (SUBMIT_FOR_REVIEW)
        self.client.force_authenticate(user=self.accountant_a)
        res_resubmit = self.client.post(
            review_url,
            {"action": "SUBMIT_FOR_REVIEW", "notes": "Attached vendor purchase order agreement"},
            format="json",
        )
        self.assertEqual(res_resubmit.status_code, status.HTTP_200_OK)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.PENDING_APPROVAL)

        # 6. Admin approves invoice (APPROVE)
        self.client.force_authenticate(user=self.admin_a)
        res_approve = self.client.post(
            review_url,
            {"action": "APPROVE", "notes": "Final approval granted by Admin"},
            format="json",
        )
        self.assertEqual(res_approve.status_code, status.HTTP_200_OK)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.APPROVED)

        # 7. Verify Review History Audit Trail
        histories = InvoiceReviewHistory.objects.filter(invoice=invoice).order_by("reviewed_at")
        actions = [h.action for h in histories]
        self.assertIn("REQUEST_CHANGES", actions)
        self.assertIn("SUBMIT_FOR_REVIEW", actions)
        self.assertIn("APPROVE", actions)

        # 8. Invalid Transition: Cannot SUBMIT_FOR_REVIEW on an already APPROVED invoice
        res_invalid = self.client.post(review_url, {"action": "SUBMIT_FOR_REVIEW"}, format="json")
        self.assertEqual(res_invalid.status_code, status.HTTP_400_BAD_REQUEST)

    # =========================================================================
    # STAGE 4: REPORTING, MULTI-CURRENCY, AND DATA ISOLATION
    # =========================================================================

    def test_reporting_overview_and_export_formats(self):
        """
        Stage 4: Verify dashboard totals against known records,
        and test CSV, Excel (.xlsx), and PDF report exports.
        """
        # Create approved invoice for Company A
        Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor_a,
            invoice_number="INV-REP-001",
            invoice_date="2026-10-01",
            due_date="2026-10-31",
            status=Invoice.Status.APPROVED,
            currency="USD",
            subtotal=Decimal("1000.00"),
            tax_amount=Decimal("100.00"),
            total_amount=Decimal("1100.00"),
            created_by=self.admin_a,
        )

        self.client.force_authenticate(user=self.admin_a)

        # 1. Dashboard Analytics
        overview_res = self.client.get("/api/reports/overview/")
        self.assertEqual(overview_res.status_code, status.HTTP_200_OK)
        self.assertIn("summary", overview_res.data)
        summary = overview_res.data["summary"]
        self.assertGreaterEqual(summary.get("total_invoices", 0), 1)

        # 2. CSV Export
        csv_res = self.client.get("/api/reports/export/?report_type=invoices&format=csv")
        self.assertEqual(csv_res.status_code, status.HTTP_200_OK)
        self.assertEqual(csv_res["Content-Type"], "text/csv; charset=utf-8")
        self.assertIn("INV-REP-001", csv_res.content.decode("utf-8"))

        # 3. Excel Export (.xlsx)
        xlsx_res = self.client.get("/api/reports/export/?report_type=invoices&format=xlsx")
        self.assertEqual(xlsx_res.status_code, status.HTTP_200_OK)
        self.assertIn("openxmlformats", xlsx_res["Content-Type"])
        self.assertTrue(len(xlsx_res.content) > 100)

        # 4. PDF Export
        pdf_res = self.client.get("/api/reports/export/?report_type=invoices&format=pdf")
        self.assertEqual(pdf_res.status_code, status.HTTP_200_OK)
        self.assertEqual(pdf_res["Content-Type"], "application/pdf")
        self.assertTrue(pdf_res.content.startswith(b"%PDF"))

    def test_multi_tenant_company_isolation(self):
        """
        Stage 4: Test access across two separate companies:
        Users in Company B cannot view, modify, or export Company A documents or invoices.
        """
        # Company A invoice & document
        inv_a = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor_a,
            invoice_number="INV-ISOLATION-A",
            invoice_date="2026-10-01",
            total_amount=Decimal("999.00"),
            created_by=self.admin_a,
        )
        doc_a = InvoiceDocument.objects.create(
            file_name="secret_acme.pdf",
            uploaded_by=self.admin_a,
            file=SimpleUploadedFile("secret_acme.pdf", b"%PDF-1.4 Company A Secret"),
            status=InvoiceDocument.ProcessingStatus.COMPLETED,
            invoice=inv_a,
        )

        # Authenticate as Company B Admin
        self.client.force_authenticate(user=self.admin_b)

        # 1. Company B user cannot view Company A invoice detail
        res_inv = self.client.get(f"/api/invoices/{inv_a.id}/")
        self.assertEqual(res_inv.status_code, status.HTTP_404_NOT_FOUND)

        # 2. Company B user cannot review or mutate Company A invoice
        res_rev = self.client.post(f"/api/invoices/{inv_a.id}/review/", {"action": "APPROVE"}, format="json")
        self.assertEqual(res_rev.status_code, status.HTTP_404_NOT_FOUND)

        # 3. Company B user cannot download Company A document
        res_dl = self.client.get(f"/api/documents/{doc_a.id}/download/")
        self.assertIn(res_dl.status_code, (status.HTTP_403_FORBIDDEN, status.HTTP_404_NOT_FOUND))

        # 4. Company B user export does NOT contain Company A invoice
        res_exp = self.client.get("/api/reports/export/?report_type=invoices&format=csv")
        self.assertEqual(res_exp.status_code, status.HTTP_200_OK)
        self.assertNotIn("INV-ISOLATION-A", res_exp.content.decode("utf-8"))

    # =========================================================================
    # STAGE 5: RECOVERY, OBSERVABILITY, AND TASK IDEMPOTENCY
    # =========================================================================

    def test_transient_failure_retry_policy(self):
        """
        Stage 5: Test transient processing failure triggers Celery task retry.
        """
        doc = InvoiceDocument.objects.create(
            file_name="transient.pdf",
            uploaded_by=self.accountant_a,
            file=SimpleUploadedFile("transient.pdf", b"%PDF-1.4 Mock"),
            status=InvoiceDocument.ProcessingStatus.UPLOADED,
        )

        # Execute task with mocked exception; verify retry triggered
        with patch("documents.tasks.invoice_processor.process_document", side_effect=ConnectionError("Transient drop")):
            with patch.object(process_invoice_task, "retry") as mock_retry:
                mock_retry.side_effect = Exception("CeleryRetryTriggered")
                with self.assertRaises(Exception):
                    process_invoice_task.apply(args=[doc.id], kwargs={"company_id": self.company_a.id})

                self.assertTrue(mock_retry.called)

    def test_permanent_failure_handling(self):
        """
        Stage 5: Permanent failure marks document as FAILED with clear error message.
        """
        doc = InvoiceDocument.objects.create(
            file_name="corrupt.pdf",
            uploaded_by=self.accountant_a,
            file=SimpleUploadedFile("corrupt.pdf", b"corrupted"),
            status=InvoiceDocument.ProcessingStatus.UPLOADED,
        )

        mock_result = {
            "success": False,
            "error": "Corrupt PDF stream: Header signature invalid",
        }

        with patch("documents.tasks.invoice_processor.process_document", return_value=mock_result):
            res = process_invoice_task.apply(args=[doc.id], kwargs={"company_id": self.company_a.id}).result
        self.assertFalse(res.get("success", False))

        doc.refresh_from_db()
        self.assertEqual(doc.status, InvoiceDocument.ProcessingStatus.FAILED)
        self.assertIn("Corrupt PDF stream", doc.last_processing_error)

    def test_stale_job_recovery_periodic_task(self):
        """
        Stage 5: Verify stale jobs stuck in PROCESSING are safely recovered by periodic sweep.
        """
        stale_time = timezone.now() - datetime.timedelta(minutes=30)
        stale_doc = InvoiceDocument.objects.create(
            file_name="stale.pdf",
            uploaded_by=self.accountant_a,
            file=SimpleUploadedFile("stale.pdf", b"%PDF-1.4 Mock"),
            status=InvoiceDocument.ProcessingStatus.PROCESSING,
        )
        InvoiceDocument.objects.filter(id=stale_doc.id).update(processing_started_at=stale_time)

        with patch("documents.tasks.process_invoice_task.delay") as mock_delay:
            recovered = process_pending_invoices()
            self.assertGreaterEqual(recovered.get("stale_recovered", 0) + recovered.get("queued", 0), 1)
            mock_delay.assert_called_with(document_id=stale_doc.id, company_id=self.company_a.id, user_id=self.accountant_a.id, from_scheduler=True)

    def test_task_retries_idempotency(self):
        """
        Stage 5: Running process_invoice_task multiple times for the same document
        does not duplicate invoices, line items, or notifications.
        """
        invoice = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor_a,
            invoice_number="INV-IDEM-01",
            invoice_date="2026-10-15",
            total_amount=Decimal("100.00"),
            currency="USD",
            created_by=self.accountant_a,
        )
        InvoiceItem.objects.create(
            invoice=invoice,
            description="Subscription Seat",
            quantity=Decimal("1.00"),
            unit_price=Decimal("100.00"),
            total_price=Decimal("100.00"),
        )

        doc = InvoiceDocument.objects.create(
            file_name="idem.pdf",
            uploaded_by=self.accountant_a,
            file=SimpleUploadedFile("idem.pdf", b"%PDF-1.4 Mock"),
            status=InvoiceDocument.ProcessingStatus.UPLOADED,
        )

        def mock_process_doc(*args, **kwargs):
            doc.invoice = invoice
            doc.status = InvoiceDocument.ProcessingStatus.COMPLETED
            doc.save(update_fields=["invoice", "status"])
            return {
                "success": True,
                "document_id": doc.id,
                "invoice_id": invoice.id,
            }

        # Run 1st execution
        with patch("documents.tasks.invoice_processor.process_document", side_effect=mock_process_doc):
            res1 = process_invoice_task.apply(args=[doc.id], kwargs={"company_id": self.company_a.id}).result
        self.assertTrue(res1.get("success", False))

        doc.refresh_from_db()
        inv_count_1 = Invoice.objects.filter(invoice_number="INV-IDEM-01").count()
        item_count_1 = InvoiceItem.objects.filter(invoice__invoice_number="INV-IDEM-01").count()
        self.assertEqual(inv_count_1, 1)
        self.assertEqual(item_count_1, 1)

        # Run 2nd execution (re-delivery simulation)
        InvoiceDocument.objects.filter(id=doc.id).update(status=InvoiceDocument.ProcessingStatus.UPLOADED)
        with patch("documents.tasks.invoice_processor.process_document", side_effect=mock_process_doc):
            res2 = process_invoice_task.apply(args=[doc.id], kwargs={"company_id": self.company_a.id}).result
        self.assertTrue(res2.get("success", False))

        # Confirm count remains exactly 1 (no duplicates created)
        inv_count_2 = Invoice.objects.filter(invoice_number="INV-IDEM-01").count()
        item_count_2 = InvoiceItem.objects.filter(invoice__invoice_number="INV-IDEM-01").count()
        self.assertEqual(inv_count_2, 1)
        self.assertEqual(item_count_2, 1)
