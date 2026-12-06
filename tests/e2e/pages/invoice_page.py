"""
Page Object for Invoice List, Invoice Detail, Review Actions, and History.
"""
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from tests.e2e.pages.base_page import BasePage


class InvoicePage(BasePage):
    """Encapsulates UI interactions across invoice list, details, and workflow review."""

    # Invoice List Locators
    LOC_TITLE = (By.CSS_SELECTOR, ".inv-title")
    LOC_SEARCH_INPUT = (By.ID, "invSearchInput")
    LOC_STATUS_FILTER = (By.ID, "invStatusFilter")
    LOC_VENDOR_FILTER = (By.ID, "invVendorFilter")
    LOC_DATE_PRESET = (By.ID, "invDatePreset")
    LOC_BTN_ADV_FILTERS = (By.ID, "btnToggleAdvFilters")
    LOC_ADV_FILTER_PANEL = (By.ID, "invAdvancedFilterPanel")
    LOC_INVOICE_ROWS = (By.CSS_SELECTOR, "table tbody tr, .inv-table-row")
    LOC_FIRST_INVOICE_LINK = (By.CSS_SELECTOR, "table tbody tr a[href*='/invoices/']")
    LOC_BTN_ADD_INVOICE = (By.ID, "btnAddInvoiceModalOpen")

    # Invoice Detail Hero & Info
    LOC_HERO_INVOICE_NUM = (By.CSS_SELECTOR, ".hero-invoice-num")
    LOC_STATUS_BADGE = (By.CSS_SELECTOR, ".badge-inv-status")
    LOC_TOTAL_AMOUNT = (By.CSS_SELECTOR, ".hero-total-val, .fin-total-amount")
    LOC_VENDOR_NAME = (By.CSS_SELECTOR, ".party-company-name")

    # Action Buttons on Detail Page
    LOC_BTN_APPROVE = (By.CSS_SELECTOR, ".btn-action-approve")
    LOC_BTN_REJECT = (By.CSS_SELECTOR, ".btn-action-reject")
    LOC_BTN_REQUEST_CHANGES = (By.CSS_SELECTOR, ".btn-action-request-changes")
    LOC_BTN_MARK_PAID = (By.CSS_SELECTOR, ".btn-action-paid")
    LOC_BTN_SUBMIT_REVIEW = (By.CSS_SELECTOR, ".btn-action-submit")
    LOC_BTN_CORRECT = (By.CSS_SELECTOR, ".btn-action-correct")

    # Review Action Modal
    LOC_REVIEW_MODAL = (By.ID, "reviewActionModal")
    LOC_REJECT_REASON_INPUT = (By.ID, "rejectReasonInput")
    LOC_REQUEST_CHANGES_INPUT = (By.ID, "requestChangesInput")
    LOC_APPROVE_NOTES_INPUT = (By.ID, "approveNotesInput")
    LOC_MARK_PAID_REF_INPUT = (By.ID, "markPaidRefInput")
    LOC_BTN_MODAL_SUBMIT = (By.ID, "btnSubmitReviewAction")
    LOC_BTN_MODAL_CANCEL = (By.ID, "btnCancelReviewAction")

    # Tabs
    LOC_TAB_ITEMS = (By.CSS_SELECTOR, "button[data-tab='items']")
    LOC_TAB_DOCUMENTS = (By.CSS_SELECTOR, "button[data-tab='documents']")
    LOC_TAB_HISTORY = (By.CSS_SELECTOR, "button[data-tab='history']")
    LOC_TAB_AI = (By.CSS_SELECTOR, "button[data-tab='ai-analysis']")
    LOC_TIMELINE_ITEMS = (By.CSS_SELECTOR, ".timeline-item")

    # Comments
    LOC_COMMENT_INPUT = (By.ID, "commentInput")
    LOC_BTN_COMMENT_POST = (By.ID, "btnPostComment")
    LOC_COMMENT_CARDS = (By.CSS_SELECTOR, ".comment-card, .comment-thread")

    def __init__(self, driver: WebDriver):
        super().__init__(driver)

    def navigate_list(self):
        self.open("/invoices/")
        self.wait_for_visible(*self.LOC_TITLE)

    def search_invoices(self, query: str):
        self.fill_text(*self.LOC_SEARCH_INPUT, query)
        # Give filter debounce 500ms
        import time
        time.sleep(0.6)

    def select_status_filter(self, status_val: str):
        import time
        try:
            custom_wrapper = self.driver.find_element(By.ID, "customWrapper_invStatusFilter")
            trigger = custom_wrapper.find_element(By.CSS_SELECTOR, ".custom-select-trigger")
            self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", trigger)
            trigger.click()
            time.sleep(0.2)
            opt = custom_wrapper.find_element(By.CSS_SELECTOR, f".custom-select-option[data-value='{status_val}']")
            opt.click()
        except Exception:
            from selenium.webdriver.support.ui import Select
            raw_elem = self.driver.find_element(*self.LOC_STATUS_FILTER)
            self.driver.execute_script("arguments[0].value = arguments[1]; arguments[0].dispatchEvent(new Event('change', {bubbles: true}));", raw_elem, status_val)
        time.sleep(0.6)

    def toggle_advanced_filters(self):
        self.click(*self.LOC_BTN_ADV_FILTERS)

    def open_invoice_by_id(self, invoice_id: int):
        self.open(f"/invoices/{invoice_id}/")
        self.wait_for_visible(*self.LOC_HERO_INVOICE_NUM)

    def get_status_badge_text(self) -> str:
        return self.get_text(*self.LOC_STATUS_BADGE)

    def approve_invoice(self, notes: str = "Approved via Selenium Automated Suite"):
        self.click(*self.LOC_BTN_APPROVE)
        self.wait_for_visible(*self.LOC_REVIEW_MODAL)
        if self.is_visible(*self.LOC_APPROVE_NOTES_INPUT, timeout=2):
            self.fill_text(*self.LOC_APPROVE_NOTES_INPUT, notes)
        self.click(*self.LOC_BTN_MODAL_SUBMIT)
        self.wait_for_invisibility(*self.LOC_REVIEW_MODAL, timeout=10)

    def reject_invoice(self, reason: str = "Price discrepancy on itemized line 1"):
        self.click(*self.LOC_BTN_REJECT)
        self.wait_for_visible(*self.LOC_REVIEW_MODAL)
        self.fill_text(*self.LOC_REJECT_REASON_INPUT, reason)
        self.click(*self.LOC_BTN_MODAL_SUBMIT)
        self.wait_for_invisibility(*self.LOC_REVIEW_MODAL, timeout=10)

    def request_changes(self, explanation: str = "Please attach signed purchase order"):
        self.click(*self.LOC_BTN_REQUEST_CHANGES)
        self.wait_for_visible(*self.LOC_REVIEW_MODAL)
        self.fill_text(*self.LOC_REQUEST_CHANGES_INPUT, explanation)
        self.click(*self.LOC_BTN_MODAL_SUBMIT)
        self.wait_for_invisibility(*self.LOC_REVIEW_MODAL, timeout=10)

    def mark_as_paid(self, reference: str = "ACH-AUTO-TEST-990"):
        self.click(*self.LOC_BTN_MARK_PAID)
        self.wait_for_visible(*self.LOC_REVIEW_MODAL)
        if self.is_visible(*self.LOC_MARK_PAID_REF_INPUT, timeout=2):
            self.fill_text(*self.LOC_MARK_PAID_REF_INPUT, reference)
        self.click(*self.LOC_BTN_MODAL_SUBMIT)
        self.wait_for_invisibility(*self.LOC_REVIEW_MODAL, timeout=10)

    def switch_tab(self, tab_name: str):
        locator = (By.CSS_SELECTOR, f"button[data-tab='{tab_name}']")
        if self.is_visible(*locator, timeout=2):
            self.click(*locator)
