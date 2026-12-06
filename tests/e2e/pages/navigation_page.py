"""
Page Object for Application Navigation, Sidebar, Topbar, and Notifications.
"""
from selenium.webdriver.common.by import By
from selenium.webdriver.remote.webdriver import WebDriver
from tests.e2e.pages.base_page import BasePage


class NavigationPage(BasePage):
    """Encapsulates navigation elements in Company and Super Admin portals."""

    # Sidebar Navigation Links (Company Portal)
    LOC_NAV_DASHBOARD = (By.ID, "tabBtnOverview")
    LOC_NAV_INVOICES = (By.ID, "tabBtnInvoices")
    LOC_NAV_DOCUMENTS = (By.ID, "tabBtnDocuments")
    LOC_NAV_VENDORS = (By.ID, "tabBtnVendors")
    LOC_NAV_ANALYTICS = (By.ID, "tabBtnAnalytics")
    LOC_NAV_REPORTS = (By.ID, "tabBtnReports")
    LOC_NAV_USERS = (By.ID, "tabBtnUsers")
    LOC_NAV_COMPANY = (By.ID, "tabBtnCompany")
    LOC_NAV_SETTINGS = (By.ID, "tabBtnSettings")
    LOC_NAV_PROFILE = (By.CSS_SELECTOR, ".sidebar-footer a[href*='/profile/']")
    LOC_NAV_SIGNOUT = (By.CSS_SELECTOR, ".btn-sidebar-signout")

    # Topbar Elements
    LOC_TOPBAR_BREADCRUMB = (By.ID, "topbarBreadcrumb")
    LOC_TOPBAR_CURRENT_PAGE = (By.ID, "topbarCurrentPage")
    LOC_NOTIF_BELL = (By.ID, "btnNotifBell")
    LOC_NOTIF_BADGE = (By.ID, "notifUnreadBadge")
    LOC_NOTIF_MENU = (By.ID, "notifDropdownMenu")
    LOC_NOTIF_MARK_ALL_READ = (By.ID, "btnMarkAllRead")
    LOC_MOBILE_NAV_TOGGLE = (By.ID, "btnMobileNavToggle")
    LOC_SIDEBAR_COLLAPSE_BTN = (By.ID, "btnSidebarCollapse")

    # Impersonation Banner
    LOC_IMPERSONATION_BANNER = (By.CSS_SELECTOR, ".impersonation-top-banner")
    LOC_RETURN_SUPER_ADMIN_BTN = (By.ID, "btnReturnToSuperAdmin")

    def __init__(self, driver: WebDriver):
        super().__init__(driver)

    def go_to_dashboard(self):
        self.click(*self.LOC_NAV_DASHBOARD)
        self.wait_for_url_contains("/dashboard/")

    def go_to_invoices(self):
        self.click(*self.LOC_NAV_INVOICES)
        self.wait_for_url_contains("/invoices/")

    def go_to_documents(self):
        self.click(*self.LOC_NAV_DOCUMENTS)
        self.wait_for_url_contains("/documents/")

    def go_to_vendors(self):
        self.click(*self.LOC_NAV_VENDORS)
        self.wait_for_url_contains("/vendors/")

    def go_to_analytics(self):
        self.click(*self.LOC_NAV_ANALYTICS)
        self.wait_for_url_contains("/analytics/")

    def go_to_reports(self):
        self.click(*self.LOC_NAV_REPORTS)
        self.wait_for_url_contains("/reports/")

    def go_to_users(self):
        self.click(*self.LOC_NAV_USERS)
        self.wait_for_url_contains("/users/")

    def go_to_company(self):
        self.click(*self.LOC_NAV_COMPANY)
        self.wait_for_url_contains("/company/")

    def go_to_settings(self):
        self.click(*self.LOC_NAV_SETTINGS)
        self.wait_for_url_contains("/settings/")

    def go_to_profile(self):
        self.click(*self.LOC_NAV_PROFILE)
        self.wait_for_url_contains("/profile/")

    def logout(self):
        self.click(*self.LOC_NAV_SIGNOUT)
        self.wait_for_url_contains("/login/")

    def open_notifications(self):
        self.click(*self.LOC_NOTIF_BELL)
        self.wait_for_visible(*self.LOC_NOTIF_MENU)

    def mark_all_notifications_read(self):
        if self.is_visible(*self.LOC_NOTIF_MARK_ALL_READ, timeout=2):
            self.click(*self.LOC_NOTIF_MARK_ALL_READ)

    def is_impersonating(self) -> bool:
        return self.is_visible(*self.LOC_IMPERSONATION_BANNER, timeout=2)

    def exit_impersonation(self):
        if self.is_impersonating():
            self.click(*self.LOC_RETURN_SUPER_ADMIN_BTN)
            self.wait_for_url_contains("/super-admin/")
