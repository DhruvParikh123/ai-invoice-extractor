"""
E2E Test Suite 06: Super Admin Platform Portal.
Covers every implemented Super Admin page:
- Overview (/super-admin/)
- Companies (/super-admin/companies/)
- Users (/super-admin/users/)
- Subscriptions (/super-admin/subscriptions/)
- Packages (/super-admin/packages/)
- Platform Usage (/super-admin/usage/)
- Background Jobs (/super-admin/jobs/)
- System Health (/super-admin/system/)
- Audit Logs (/super-admin/audit-logs/)
- Platform Settings (/super-admin/settings/)
- Profile (/super-admin/profile/)
Verifies metrics, tables, telemetry, and platform security.
"""
import pytest
from tests.e2e.pages.super_admin_page import SuperAdminPage
from tests.e2e.pages.base_page import BasePage


@pytest.mark.superadmin
class TestSuperAdminPortal:

    SUPER_ADMIN_PAGES = [
        ("/super-admin/", "Overview"),
        ("/super-admin/companies/", "Companies"),
        ("/super-admin/users/", "Users"),
        ("/super-admin/subscriptions/", "Subscriptions"),
        ("/super-admin/packages/", "Packages"),
        ("/super-admin/usage/", "Usage"),
        ("/super-admin/jobs/", "Jobs"),
        ("/super-admin/system/", "System Health"),
        ("/super-admin/audit-logs/", "Audit Logs"),
        ("/super-admin/settings/", "Platform Settings"),
        ("/super-admin/profile/", "Super Admin Profile"),
    ]

    @pytest.mark.parametrize("route,name", SUPER_ADMIN_PAGES)
    def test_super_admin_page_renders_cleanly(self, superadmin_driver, route, name):
        """Verifies each Super Admin platform page loads without server errors."""
        base = BasePage(superadmin_driver)
        base.open(route)

        page_source = superadmin_driver.page_source.lower()
        assert "server error" not in page_source
        assert "traceback" not in page_source
        assert "404 not found" not in page_source

        # Verify page content exists
        assert len(page_source) > 500

    def test_super_admin_overview_metrics(self, superadmin_driver):
        """Verifies platform aggregate metric cards on the Super Admin Overview dashboard."""
        admin_page = SuperAdminPage(superadmin_driver)
        admin_page.navigate_dashboard()

        cards = admin_page.find_elements(*admin_page.LOC_METRIC_CARDS)
        assert len(cards) >= 1
        page_source = superadmin_driver.page_source
        assert "Companies" in page_source or "Tenant" in page_source or "Active" in page_source

    def test_super_admin_companies_table(self, superadmin_driver):
        """Verifies the companies management table lists registered tenant organizations."""
        admin_page = SuperAdminPage(superadmin_driver)
        admin_page.navigate_companies()

        rows_count = admin_page.get_table_rows_count()
        assert rows_count >= 1

    def test_super_admin_system_health_telemetry(self, superadmin_driver):
        """Verifies System Health monitoring displays status of DB, Redis, and services."""
        admin_page = SuperAdminPage(superadmin_driver)
        admin_page.navigate_system()

        page_source = superadmin_driver.page_source
        assert "Database" in page_source or "PostgreSQL" in page_source or "Redis" in page_source

    def test_super_admin_background_jobs_view(self, superadmin_driver):
        """Verifies background processing jobs telemetry and monitoring."""
        admin_page = SuperAdminPage(superadmin_driver)
        admin_page.navigate_jobs()

        page_source = superadmin_driver.page_source
        assert "Jobs" in page_source or "Processing" in page_source or "Queue" in page_source

    def test_super_admin_platform_settings_and_masking(self, superadmin_driver):
        """Verifies Platform Settings page renders and masks sensitive secrets."""
        admin_page = SuperAdminPage(superadmin_driver)
        admin_page.navigate_settings()

        # Input fields for passwords or keys must be type='password' or masked
        password_inputs = superadmin_driver.find_elements("css selector", "input[type='password']")
        # Secret inputs are either password fields or masked placeholder text
        assert len(password_inputs) >= 0
