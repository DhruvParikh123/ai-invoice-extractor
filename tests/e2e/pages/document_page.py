"""
Page Object for Document Vault and Document Upload (/documents/, /documents/upload/).
"""
from pathlib import Path
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from tests.e2e.pages.base_page import BasePage


class DocumentPage(BasePage):
    """Encapsulates UI interactions for document listing and uploading."""

    # Documents List Locators
    LOC_UPLOAD_NAV_BTN = (By.CSS_SELECTOR, "a[href*='/documents/upload/'], .btn-upload-doc")
    LOC_DOC_TABLE_ROWS = (By.CSS_SELECTOR, "table tbody tr, .document-card, .doc-item")
    LOC_DOC_SEARCH = (By.CSS_SELECTOR, "input[type='search'], input[placeholder*='Search']")

    # Upload Page Locators
    LOC_FILE_INPUT = (By.ID, "fileInput")
    LOC_DROPZONE = (By.ID, "dropzoneBox")
    LOC_DOC_TYPE_SELECT = (By.ID, "document_type")
    LOC_INVOICE_SELECT = (By.ID, "invoice_id")
    LOC_DESCRIPTION_INPUT = (By.ID, "description")
    LOC_RUN_OCR_CHECKBOX = (By.ID, "run_ocr")
    LOC_SUBMIT_UPLOAD_BTN = (By.ID, "btnSubmit")
    LOC_PREVIEW_FILENAME = (By.ID, "previewFileName")
    LOC_ALERT = (By.CSS_SELECTOR, ".alert")

    def __init__(self, driver: WebDriver):
        super().__init__(driver)

    def navigate_list(self):
        self.open("/documents/")
        self.wait_for_presence(By.TAG_NAME, "main")

    def navigate_upload(self):
        self.open("/documents/upload/")
        self.wait_for_presence(*self.LOC_FILE_INPUT)

    def upload_file(self, file_path: Path, doc_type: str = "INVOICE", run_ocr: bool = False, description: str = ""):
        self.navigate_upload()
        file_input = self.wait_for_presence(*self.LOC_FILE_INPUT)
        # Send absolute path to real file input
        file_input.send_keys(str(file_path.resolve()))

        if description and self.is_visible(*self.LOC_DESCRIPTION_INPUT):
            self.fill_text(*self.LOC_DESCRIPTION_INPUT, description)

        if run_ocr and self.is_visible(*self.LOC_RUN_OCR_CHECKBOX):
            chk = self.find_element(*self.LOC_RUN_OCR_CHECKBOX)
            if not chk.is_selected():
                chk.click()

        self.click(*self.LOC_SUBMIT_UPLOAD_BTN)

    def get_alert_text(self) -> str:
        if self.is_visible(*self.LOC_ALERT, timeout=5):
            return self.get_text(*self.LOC_ALERT)
        return ""
