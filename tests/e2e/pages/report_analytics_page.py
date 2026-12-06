"""
Page Object for Reports and Analytics Pages (/reports/, /analytics/).
"""
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from tests.e2e.pages.base_page import BasePage


class ReportAnalyticsPage(BasePage):
    """Encapsulates UI interactions for Reports and Analytics."""

    # Analytics Locators
    LOC_KPI_CARDS = (By.CSS_SELECTOR, ".kpi-card, .stat-card, .metric-card, .analytics-card")
    LOC_ANALYTICS_CHARTS = (By.CSS_SELECTOR, "canvas, svg, .chart-container")

    # Reports Locators
    LOC_REPORT_TABS = (By.CSS_SELECTOR, ".btn-report-preset, .reports-section, .reports-kpi-grid, .tab-btn")
    LOC_BTN_EXPORT_CSV = (By.CSS_SELECTOR, "#btnExportInvoicesCsv, a[href*='format=csv'], button[data-format='csv'], .btn-export-csv")
    LOC_BTN_EXPORT_EXCEL = (By.CSS_SELECTOR, "#btnExportInvoicesXlsx, a[href*='format=excel'], button[data-format='excel'], .btn-export-excel")
    LOC_BTN_EXPORT_PDF = (By.CSS_SELECTOR, "#btnExportInvoicesPdf, a[href*='format=pdf'], button[data-format='pdf'], .btn-export-pdf")
    LOC_DATE_FILTER_START = (By.CSS_SELECTOR, "input[name='start_date'], #startDateInput")
    LOC_DATE_FILTER_END = (By.CSS_SELECTOR, "input[name='end_date'], #endDateInput")

    def __init__(self, driver: WebDriver):
        super().__init__(driver)

    def navigate_analytics(self):
        self.open("/analytics/")
        self.wait_for_presence(By.TAG_NAME, "main")

    def navigate_reports(self):
        self.open("/reports/")
        self.wait_for_presence(By.TAG_NAME, "main")

    def get_kpi_card_count(self) -> int:
        return len(self.find_elements(*self.LOC_KPI_CARDS))
