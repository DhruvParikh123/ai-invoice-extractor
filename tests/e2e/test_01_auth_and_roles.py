"""
E2E Test Suite 01: Authentication, Permissions, and Role-Based Access Control.
Covers:
- Login with valid Company Admin credentials -> /dashboard/
- Login with valid Super Admin credentials -> /super-admin/
- Login with invalid credentials -> error alert
- Login with empty fields -> error alert
- Logout flow -> /login/
- Protected routes without authentication -> redirect to /login/
- Role restrictions: ordinary company user denied /super-admin/ (HTTP 403)
- Super Admin company portal access restriction (redirected to /super-admin/ if not impersonating)
- Impersonation: start impersonation banner -> exit impersonation restored
"""
import pytest
from selenium.webdriver.common.by import By
from tests.e2e import config
from tests.e2e.pages.login_page import LoginPage
from tests.e2e.pages.navigation_page import NavigationPage
from tests.e2e.pages.super_admin_page import SuperAdminPage


@pytest.mark.auth
class TestAuthenticationAndRoles:

    def test_company_admin_login_success(self, driver):
        """Company Admin logs in with valid credentials and lands on /dashboard/."""
        login_page = LoginPage(driver)
        login_page.navigate()
        login_page.login(config.COMPANYADMIN_USER, config.COMPANYADMIN_PASS)

        login_page.wait_for_url_contains("/dashboard/")
        assert "/dashboard/" in driver.current_url
        assert "Sign In" not in driver.title

    def test_super_admin_login_redirection(self, driver):
        """Super Admin logs in and is redirected automatically to the Super Admin Portal /super-admin/."""
        login_page = LoginPage(driver)
        login_page.navigate()
        login_page.login(config.SUPERADMIN_USER, config.SUPERADMIN_PASS)

        login_page.wait_for_url_contains("/super-admin/")
        assert "/super-admin/" in driver.current_url

    def test_login_with_invalid_credentials(self, driver):
        """Invalid credentials display an alert and keep the user on the login page."""
        login_page = LoginPage(driver)
        login_page.navigate()
        login_page.login("non_existent_user", "WrongPassword999!")

        alert_text = login_page.get_alert_text()
        assert "Invalid username or password" in alert_text
        assert "/login" in driver.current_url

    def test_login_with_empty_credentials(self, driver):
        """Empty submission triggers error alert."""
        login_page = LoginPage(driver)
        login_page.navigate()
        login_page.submit_raw("", "")

        alert_text = login_page.get_alert_text()
        assert "Please enter both username and password" in alert_text

    def test_logout_functionality(self, companyadmin_driver):
        """Logged-in user logs out securely and is redirected to /login/."""
        nav_page = NavigationPage(companyadmin_driver)
        nav_page.logout()
        assert "/login" in companyadmin_driver.current_url

    def test_protected_routes_unauthenticated_redirect(self, driver):
        """Accessing protected routes while unauthenticated redirects to /login/."""
        driver.get(f"{config.BASE_URL}/dashboard/")
        assert "/login" in driver.current_url

        driver.get(f"{config.BASE_URL}/invoices/")
        assert "/login" in driver.current_url

        driver.get(f"{config.BASE_URL}/super-admin/")
        assert "/login" in driver.current_url

    def test_company_user_access_to_super_admin_denied(self, accountant_driver):
        """Company level user is denied access to /super-admin/ (HTTP 403)."""
        accountant_driver.get(f"{config.BASE_URL}/super-admin/")
        # Expect HTTP 403 or PermissionDenied
        page_source = accountant_driver.page_source.lower()
        assert "403" in page_source or "denied" in page_source or "forbidden" in page_source

    def test_super_admin_without_impersonation_redirected_from_company_dashboard(self, superadmin_driver):
        """Super Admin visiting /dashboard/ without impersonation is routed to /super-admin/."""
        superadmin_driver.get(f"{config.BASE_URL}/dashboard/")
        assert "/super-admin/" in superadmin_driver.current_url

    def test_company_impersonation_lifecycle(self, superadmin_driver):
        """Super Admin initiates impersonation, verifies banner, and exits back to Super Admin."""
        admin_page = SuperAdminPage(superadmin_driver)
        nav_page = NavigationPage(superadmin_driver)

        # Open companies filtered specifically to the test company guaranteed to have an active admin
        admin_page.open(f"/super-admin/companies/?search={config.COMPANY_NAME}")
        admin_page.wait_for_presence(By.TAG_NAME, "main")
        rows_count = admin_page.get_table_rows_count()
        assert rows_count >= 1

        # Locate impersonate button on the company row
        impersonate_btn = admin_page.find_element(*admin_page.LOC_IMPERSONATE_BTN)
        impersonate_btn.click()

        # Confirm enter portal in modal
        confirm_btn = admin_page.wait_for_clickable(*admin_page.LOC_CONFIRM_ENTER_PORTAL, timeout=10)
        confirm_btn.click()

        # Should enter company portal with impersonation banner
        nav_page.wait_for_visible(*nav_page.LOC_IMPERSONATION_BANNER, timeout=10)
        assert nav_page.is_impersonating()

        # Exit impersonation
        nav_page.exit_impersonation()
        assert "/super-admin/" in superadmin_driver.current_url
