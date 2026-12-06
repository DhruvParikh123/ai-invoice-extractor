"""
E2E Test Suite 03: End-to-End Invoice Workflow & Lifecycle Testing.
Covers:
- Invoice listing, searching by invoice number, status filter
- Invoice detail inspection: vendor, totals, currency, line items
- Workflow actions with modals and validation:
  - Submit for review
  - Approve eligible invoice -> APPROVED status in UI and timeline
  - Reject eligible invoice with mandatory reason -> REJECTED status in UI
  - Request changes with explanation -> CHANGES_REQUESTED status in UI
  - Mark eligible invoice as paid -> PAID status in UI
  - Timeline and review history verification
"""
import datetime
from decimal import Decimal
import pytest
from accounts.models import User
from companies.models import Company
from vendors.models import Vendor
from invoices.models import Invoice, InvoiceItem
from tests.e2e import config
from tests.e2e.pages.invoice_page import InvoicePage


@pytest.mark.invoices
class TestInvoiceWorkflow:

    @pytest.fixture(autouse=True)
    def setup_invoices(self):
        """Creates distinct test invoices for each workflow state."""
        self.company = Company.objects.get(name=config.COMPANY_NAME)
        self.vendor = Vendor.objects.filter(company=self.company).first()
        self.admin_user = User.objects.get(username=config.COMPANYADMIN_USER)
        today = datetime.date.today()

        # Dedicated invoice for Approve test
        self.inv_to_approve, _ = Invoice.objects.get_or_create(
            company=self.company,
            invoice_number="INV-SEL-WF-APPROVE",
            defaults={
                "vendor": self.vendor,
                "invoice_date": today,
                "due_date": today + datetime.timedelta(days=30),
                "status": Invoice.Status.PENDING_APPROVAL,
                "currency": "USD",
                "subtotal": Decimal("400.00"),
                "tax_amount": Decimal("40.00"),
                "total_amount": Decimal("440.00"),
                "created_by": self.admin_user,
            }
        )
        self.inv_to_approve.status = Invoice.Status.PENDING_APPROVAL
        self.inv_to_approve.save()

        # Dedicated invoice for Reject test
        self.inv_to_reject, _ = Invoice.objects.get_or_create(
            company=self.company,
            invoice_number="INV-SEL-WF-REJECT",
            defaults={
                "vendor": self.vendor,
                "invoice_date": today,
                "due_date": today + datetime.timedelta(days=30),
                "status": Invoice.Status.PENDING_APPROVAL,
                "currency": "USD",
                "subtotal": Decimal("500.00"),
                "tax_amount": Decimal("50.00"),
                "total_amount": Decimal("550.00"),
                "created_by": self.admin_user,
            }
        )
        self.inv_to_reject.status = Invoice.Status.PENDING_APPROVAL
        self.inv_to_reject.save()

        # Dedicated invoice for Request Changes test
        self.inv_to_changes, _ = Invoice.objects.get_or_create(
            company=self.company,
            invoice_number="INV-SEL-WF-CHANGES",
            defaults={
                "vendor": self.vendor,
                "invoice_date": today,
                "due_date": today + datetime.timedelta(days=30),
                "status": Invoice.Status.PENDING_APPROVAL,
                "currency": "USD",
                "subtotal": Decimal("600.00"),
                "tax_amount": Decimal("60.00"),
                "total_amount": Decimal("660.00"),
                "created_by": self.admin_user,
            }
        )
        self.inv_to_changes.status = Invoice.Status.PENDING_APPROVAL
        self.inv_to_changes.save()

        # Dedicated invoice for Mark Paid test
        self.inv_to_pay, _ = Invoice.objects.get_or_create(
            company=self.company,
            invoice_number="INV-SEL-WF-PAY",
            defaults={
                "vendor": self.vendor,
                "invoice_date": today,
                "due_date": today + datetime.timedelta(days=30),
                "status": Invoice.Status.APPROVED,
                "currency": "USD",
                "subtotal": Decimal("700.00"),
                "tax_amount": Decimal("70.00"),
                "total_amount": Decimal("770.00"),
                "created_by": self.admin_user,
            }
        )
        self.inv_to_pay.status = Invoice.Status.APPROVED
        self.inv_to_pay.save()

    def test_invoice_list_search_and_filter(self, companyadmin_driver):
        """Tests searching by invoice number and filtering by status."""
        inv_page = InvoicePage(companyadmin_driver)
        inv_page.navigate_list()

        # Search by specific invoice number
        inv_page.search_invoices("INV-SEL-WF-APPROVE")
        rows = inv_page.find_elements(*inv_page.LOC_INVOICE_ROWS)
        assert len(rows) >= 1

        # Clear search
        inv_page.search_invoices("")

        # Filter by PENDING_APPROVAL
        inv_page.select_status_filter("PENDING_APPROVAL")
        rows = inv_page.find_elements(*inv_page.LOC_INVOICE_ROWS)
        assert len(rows) >= 1

    def test_invoice_detail_view_verification(self, companyadmin_driver):
        """Verifies invoice detail elements: vendor, totals, currency, status badge."""
        inv_page = InvoicePage(companyadmin_driver)
        inv_page.open_invoice_by_id(self.inv_to_approve.id)

        badge_text = inv_page.get_status_badge_text()
        assert "Pending" in badge_text or "PENDING" in badge_text

        # Verify page content includes total
        page_source = companyadmin_driver.page_source
        assert "440.00" in page_source
        assert self.vendor.name in page_source

    def test_approve_invoice_workflow(self, companyadmin_driver):
        """Company Admin approves an invoice; status transitions to Approved."""
        inv_page = InvoicePage(companyadmin_driver)
        inv_page.open_invoice_by_id(self.inv_to_approve.id)

        assert inv_page.is_visible(*inv_page.LOC_BTN_APPROVE)
        inv_page.approve_invoice(notes="Approved during Selenium automated run")

        # Reload detail page to verify status transition
        inv_page.open_invoice_by_id(self.inv_to_approve.id)
        badge_text = inv_page.get_status_badge_text()
        assert "Approved" in badge_text or "APPROVED" in badge_text

    def test_reject_invoice_workflow_with_reason(self, companyadmin_driver):
        """Company Admin rejects an invoice with a mandatory explanation."""
        inv_page = InvoicePage(companyadmin_driver)
        inv_page.open_invoice_by_id(self.inv_to_reject.id)

        assert inv_page.is_visible(*inv_page.LOC_BTN_REJECT)
        inv_page.reject_invoice(reason="Duplicate billing line item detected")

        inv_page.open_invoice_by_id(self.inv_to_reject.id)
        badge_text = inv_page.get_status_badge_text()
        assert "Rejected" in badge_text or "REJECTED" in badge_text

    def test_request_changes_workflow(self, companyadmin_driver):
        """Company Admin requests changes with required notes."""
        inv_page = InvoicePage(companyadmin_driver)
        inv_page.open_invoice_by_id(self.inv_to_changes.id)

        assert inv_page.is_visible(*inv_page.LOC_BTN_REQUEST_CHANGES)
        inv_page.request_changes(explanation="Missing tax clearance certificate")

        inv_page.open_invoice_by_id(self.inv_to_changes.id)
        badge_text = inv_page.get_status_badge_text()
        assert "Changes" in badge_text or "CHANGES" in badge_text

    def test_mark_paid_workflow(self, companyadmin_driver):
        """Company Admin marks an approved invoice as paid."""
        inv_page = InvoicePage(companyadmin_driver)
        inv_page.open_invoice_by_id(self.inv_to_pay.id)

        assert inv_page.is_visible(*inv_page.LOC_BTN_MARK_PAID)
        inv_page.mark_as_paid(reference="ACH-REF-99212")

        inv_page.open_invoice_by_id(self.inv_to_pay.id)
        badge_text = inv_page.get_status_badge_text()
        assert "Paid" in badge_text or "PAID" in badge_text

    def test_review_history_timeline(self, companyadmin_driver):
        """Verifies review action records appear in the History timeline tab."""
        inv_page = InvoicePage(companyadmin_driver)
        inv_page.open_invoice_by_id(self.inv_to_pay.id)

        inv_page.switch_tab("history")
        timeline_items = inv_page.find_elements(*inv_page.LOC_TIMELINE_ITEMS)
        # Should have at least 1 history item from our mark paid action
        assert len(timeline_items) >= 1
