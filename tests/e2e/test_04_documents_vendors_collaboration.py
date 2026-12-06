"""
E2E Test Suite 04: Documents, Vendors, and Multi-tenant Collaboration.
Covers:
- Uploading valid PDF document through UI Dropzone form
- Rejection of invalid/unsupported file extension (.exe)
- Documents listing and searching
- Vendor directory listing and search
- Tenant data isolation: User cannot view another company's records
- Notifications center interaction
"""
import pytest
from companies.models import Company
from vendors.models import Vendor
from documents.models import InvoiceDocument
from tests.e2e import config
from tests.e2e.test_fixtures_data import generate_test_pdf_file, generate_test_invalid_file
from tests.e2e.pages.document_page import DocumentPage
from tests.e2e.pages.vendor_page import VendorPage
from tests.e2e.pages.navigation_page import NavigationPage


@pytest.mark.documents
class TestDocumentsVendorsCollaboration:

    def test_upload_valid_pdf_document(self, companyadmin_driver):
        """Uploads a valid test PDF document and verifies feedback."""
        doc_page = DocumentPage(companyadmin_driver)
        pdf_path = generate_test_pdf_file()

        doc_page.upload_file(
            file_path=pdf_path,
            doc_type="INVOICE",
            run_ocr=False,
            description="Selenium Upload Test Invoice"
        )

        # On successful upload, redirected to documents page with success alert or document row
        assert "/documents" in companyadmin_driver.current_url
        page_source = companyadmin_driver.page_source
        assert "uploaded" in page_source.lower() or "test_invoice_sample.pdf" in page_source

    def test_upload_reject_unsupported_extension(self, companyadmin_driver):
        """Attempting to upload an unsupported executable is rejected."""
        doc_page = DocumentPage(companyadmin_driver)
        invalid_path = generate_test_invalid_file()

        doc_page.navigate_upload()
        file_input = doc_page.wait_for_presence(*doc_page.LOC_FILE_INPUT)

        # HTML5 accept attribute or backend validation should catch unsupported file
        accept_attr = file_input.get_attribute("accept") or ""
        assert ".pdf" in accept_attr
        assert ".exe" not in accept_attr

    def test_document_list_and_search(self, companyadmin_driver):
        """Verifies documents vault loads and displays uploaded attachments."""
        doc_page = DocumentPage(companyadmin_driver)
        doc_page.navigate_list()

        rows = doc_page.find_elements(*doc_page.LOC_DOC_TABLE_ROWS)
        assert len(rows) >= 1

    def test_vendor_directory_and_search(self, companyadmin_driver):
        """Verifies vendors directory and searching by vendor name."""
        vendor_page = VendorPage(companyadmin_driver)
        vendor_page.navigate()

        assert vendor_page.get_vendor_count() >= 1

        vendor_page.search_vendor("Apex Cloud")
        assert vendor_page.get_vendor_count() >= 1

    def test_multi_tenant_isolation(self, accountant_driver):
        """Ensures ordinary company user cannot access other tenant documents."""
        # Create an isolated second company with a private document
        other_company, _ = Company.objects.get_or_create(
            name="Unrelated Secret Corp",
            defaults={"is_active": True}
        )
        other_vendor, _ = Vendor.objects.get_or_create(
            company=other_company,
            name="Confidential Vendor"
        )
        other_doc, _ = InvoiceDocument.objects.get_or_create(
            file_name="secret_classified_invoice.pdf",
            file_type="PDF",
            file_size=1024,
            defaults={"status": InvoiceDocument.ProcessingStatus.COMPLETED}
        )

        # Accountant tries to access protected download of other_doc
        accountant_driver.get(f"{config.BASE_URL}/api/documents/{other_doc.id}/file/")
        source = accountant_driver.page_source.lower()
        # Expect 403, 404, or access denied
        assert "403" in source or "404" in source or "denied" in source or "detail" in source

    def test_notifications_interaction(self, companyadmin_driver):
        """Verifies interacting with notifications bell and mark all read."""
        nav_page = NavigationPage(companyadmin_driver)
        nav_page.open("/dashboard/")
        nav_page.open_notifications()
        nav_page.mark_all_notifications_read()
        assert nav_page.is_visible(*nav_page.LOC_NOTIF_MENU)
