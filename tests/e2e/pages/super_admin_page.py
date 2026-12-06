"""
Page Object for Super Admin Portal (/super-admin/).
"""
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from tests.e2e.pages.base_page import BasePage


class SuperAdminPage(BasePage):
    """Encapsulates UI interactions across all Super Admin Portal pages."""

    # Super Admin Navigation Locators
    LOC_NAV_OVERVIEW = (By.ID, "adminNavOverview")
    LOC_NAV_COMPANIES = (By.ID, "adminNavCompanies")
    LOC_NAV_USERS = (By.ID, "adminNavUsers")
    LOC_NAV_SUBSCRIPTIONS = (By.ID, "adminNavSubscriptions")
    LOC_NAV_PACKAGES = (By.ID, "adminNavPackages")
    LOC_NAV_USAGE = (By.ID, "adminNavUsage")
    LOC_NAV_JOBS = (By.ID, "adminNavJobs")
    LOC_NAV_SYSTEM = (By.ID, "adminNavSystem")
    LOC_NAV_AUDIT_LOGS = (By.ID, "adminNavAuditLogs")
    LOC_NAV_SETTINGS = (By.ID, "adminNavSettings")
    LOC_NAV_PROFILE = (By.CSS_SELECTOR, ".sidebar-footer a[href*='/super-admin/profile/']")

    # Page Elements
    LOC_PAGE_TITLE = (By.CSS_SELECTOR, "h1, .admin-page-title, .page-header-title")
    LOC_TABLE_ROWS = (By.CSS_SELECTOR, "table tbody tr, .admin-table-row")
    LOC_METRIC_CARDS = (By.CSS_SELECTOR, ".platform-kpi-card, .metric-card, .stat-card, .health-card")

    # Impersonation Modal & Banner
    LOC_IMPERSONATE_BTN = (By.CSS_SELECTOR, "button[onclick*='handleEnterCompany'], button[title*='Enter Company Portal'], .btn-impersonate")
    LOC_CONFIRM_ENTER_PORTAL = (By.ID, "btnConfirmEnterPortal")
    LOC_BANNER_RETURN_BTN = (By.ID, "btnReturnToSuperAdmin")

    def __init__(self, driver: WebDriver):
        super().__init__(driver)

    def navigate_dashboard(self):
        self.open("/super-admin/")
        self.wait_for_presence(By.TAG_NAME, "main")

    def navigate_companies(self):
        self.open("/super-admin/companies/")
        self.wait_for_presence(By.TAG_NAME, "main")

    def navigate_users(self):
        self.open("/super-admin/users/")
        self.wait_for_presence(By.TAG_NAME, "main")

    def navigate_subscriptions(self):
        self.open("/super-admin/subscriptions/")
        self.wait_for_presence(By.TAG_NAME, "main")

    def navigate_packages(self):
        self.open("/super-admin/packages/")
        self.wait_for_presence(By.TAG_NAME, "main")

    def navigate_usage(self):
        self.open("/super-admin/usage/")
        self.wait_for_presence(By.TAG_NAME, "main")

    def navigate_jobs(self):
        self.open("/super-admin/jobs/")
        self.wait_for_presence(By.TAG_NAME, "main")

    def navigate_system(self):
        self.open("/super-admin/system/")
        self.wait_for_presence(By.TAG_NAME, "main")

    def navigate_audit_logs(self):
        self.open("/super-admin/audit-logs/")
        self.wait_for_presence(By.TAG_NAME, "main")

    def navigate_settings(self):
        self.open("/super-admin/settings/")
        self.wait_for_presence(By.TAG_NAME, "main")

    def navigate_profile(self):
        self.open("/super-admin/profile/")
        self.wait_for_presence(By.TAG_NAME, "main")

    def get_table_rows_count(self) -> int:
        return len(self.find_elements(*self.LOC_TABLE_ROWS))
