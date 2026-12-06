"""
Page Object for Vendor Management (/vendors/).
"""
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from tests.e2e.pages.base_page import BasePage


class VendorPage(BasePage):
    """Encapsulates UI interactions for Vendor directory."""

    LOC_VENDOR_ROWS = (By.CSS_SELECTOR, "table tbody tr, .vendor-card, .vendor-row")
    LOC_SEARCH_INPUT = (By.CSS_SELECTOR, "input[placeholder*='Search'], #vendorSearchInput, #searchInput")
    LOC_BTN_ADD_VENDOR = (By.CSS_SELECTOR, "button[onclick*='Vendor'], .btn-add-vendor, #btnAddVendor")

    def __init__(self, driver: WebDriver):
        super().__init__(driver)

    def navigate(self):
        self.open("/vendors/")
        self.wait_for_presence(By.TAG_NAME, "main")

    def search_vendor(self, query: str):
        if self.is_visible(*self.LOC_SEARCH_INPUT):
            self.fill_text(*self.LOC_SEARCH_INPUT, query)
            import time
            time.sleep(0.5)

    def get_vendor_count(self) -> int:
        return len(self.find_elements(*self.LOC_VENDOR_ROWS))
