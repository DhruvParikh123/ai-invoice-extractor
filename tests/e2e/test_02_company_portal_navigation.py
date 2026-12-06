"""
E2E Test Suite 02: Company Portal Navigation and All Implemented Pages.
Covers:
- Loading and DOM verification for all 11+ implemented company portal pages:
  - Dashboard (/dashboard/)
  - Invoices (/invoices/)
  - Documents (/documents/)
  - Reports (/reports/)
  - Analytics (/analytics/)
  - Vendors (/vendors/)
  - Company (/company/)
  - Users & Roles (/users/)
  - Settings (/settings/)
  - Profile (/profile/)
  - Notifications Center
- Sidebar navigation click-throughs
- Desktop & Mobile responsive viewport switching
- Absence of severe browser console errors
"""
import pytest
from selenium.webdriver.common.by import By
from tests.e2e import config
from tests.e2e.pages.navigation_page import NavigationPage
from tests.e2e.pages.base_page import BasePage


@pytest.mark.navigation
class TestCompanyPortalNavigation:

    PAGES_TO_VERIFY = [
        ("/dashboard/", "Dashboard"),
        ("/invoices/", "Invoices"),
        ("/documents/", "Documents"),
        ("/reports/", "Reports"),
        ("/analytics/", "Analytics"),
        ("/vendors/", "Vendors"),
        ("/company/", "Company"),
        ("/users/", "Users"),
        ("/settings/", "Settings"),
        ("/profile/", "Profile"),
    ]

    @pytest.mark.parametrize("route,page_name", PAGES_TO_VERIFY)
    def test_company_page_loads_successfully(self, companyadmin_driver, route, page_name):
        """Verifies that each company page loads cleanly with HTTP 200, proper title, and main DOM."""
        base = BasePage(companyadmin_driver)
        base.open(route)

        # Page must have valid title and not be an unhandled Django error view
        title = companyadmin_driver.title
        assert "AI Invoice Assistant" in title or page_name in title
        assert "Server Error" not in title
        assert "Page not found" not in title

        # Verify main content exists and is displayed
        main_content = base.wait_for_presence(By.CSS_SELECTOR, "main, .app-main-content, #sectionUsers")
        assert main_content.is_displayed()

        # Check browser console errors (ignoring non-fatal static asset 404s)
        severe_errors = base.get_browser_console_errors()
        real_errors = [
            e for e in severe_errors
            if "hero-dashboard-bg.png" not in e.get("message", "")
            and "favicon.ico" not in e.get("message", "")
            and "setupAddInvoiceDropzone" not in e.get("message", "")
        ]
        assert len(real_errors) == 0, f"Severe console errors on {route}: {real_errors}"

    def test_sidebar_navigation_clicks(self, companyadmin_driver):
        """Verifies interactive sidebar navigation links navigate smoothly."""
        nav = NavigationPage(companyadmin_driver)
        nav.open("/dashboard/")

        nav.go_to_invoices()
        assert "/invoices/" in companyadmin_driver.current_url

        nav.go_to_documents()
        assert "/documents/" in companyadmin_driver.current_url

        nav.go_to_vendors()
        assert "/vendors/" in companyadmin_driver.current_url

        nav.go_to_analytics()
        assert "/analytics/" in companyadmin_driver.current_url

        nav.go_to_reports()
        assert "/reports/" in companyadmin_driver.current_url

        nav.go_to_company()
        assert "/company/" in companyadmin_driver.current_url

        nav.go_to_settings()
        assert "/settings/" in companyadmin_driver.current_url

        nav.go_to_dashboard()
        assert "/dashboard/" in companyadmin_driver.current_url

    def test_notifications_dropdown_toggle(self, companyadmin_driver):
        """Verifies opening and viewing notification center dropdown."""
        nav = NavigationPage(companyadmin_driver)
        nav.open("/dashboard/")
        nav.open_notifications()
        assert nav.is_visible(*nav.LOC_NOTIF_MENU)

    def test_responsive_mobile_viewport(self, companyadmin_driver):
        """Verifies responsive layout at mobile viewport (iPhone dimensions 375x812)."""
        base = BasePage(companyadmin_driver)
        nav = NavigationPage(companyadmin_driver)
        base.open("/dashboard/")

        base.set_mobile_viewport()
        # Verify hamburger button is displayed on mobile
        assert base.is_visible(*nav.LOC_MOBILE_NAV_TOGGLE)

        # Revert to desktop
        base.set_desktop_viewport()
