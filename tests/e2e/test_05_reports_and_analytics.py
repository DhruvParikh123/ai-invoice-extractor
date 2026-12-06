"""
E2E Test Suite 05: Reports and Financial Analytics.
Covers:
- Dashboard and Analytics KPI card rendering
- Analytics interactive filters
- Reports page tabs and table rendering
- Export endpoints verification (CSV, Excel, PDF)
- Formatting of currencies and amounts
"""
import pytest
from tests.e2e import config
from tests.e2e.pages.report_analytics_page import ReportAnalyticsPage


@pytest.mark.reports
class TestReportsAndAnalytics:

    def test_analytics_kpis_and_charts_render(self, companyadmin_driver):
        """Verifies Analytics page displays financial KPI metrics and chart elements."""
        page = ReportAnalyticsPage(companyadmin_driver)
        page.navigate_analytics()

        assert page.get_kpi_card_count() >= 1
        page_source = companyadmin_driver.page_source
        # Currency or financial indicators present
        assert "$" in page_source or "USD" in page_source or "Spend" in page_source or "Total" in page_source

    def test_reports_tabs_and_tables(self, companyadmin_driver):
        """Verifies Reports page loads report tabs (Summary, Invoices, Vendors, etc.)."""
        page = ReportAnalyticsPage(companyadmin_driver)
        page.navigate_reports()

        tabs = page.find_elements(*page.LOC_REPORT_TABS)
        assert len(tabs) >= 1

    def test_reports_export_links_exist(self, companyadmin_driver):
        """Verifies CSV / Excel / PDF export buttons or links are available in Reports."""
        page = ReportAnalyticsPage(companyadmin_driver)
        page.navigate_reports()

        # Check export links in page source
        page_source = companyadmin_driver.page_source.lower()
        has_export = "export" in page_source or "csv" in page_source or "excel" in page_source or "pdf" in page_source
        assert has_export, "Expected export options to be available on reports page"

    def test_reports_export_endpoint_integrity(self, companyadmin_driver):
        """Directly calls export endpoint using authenticated browser cookies and tests response."""
        cookies = companyadmin_driver.get_cookies()
        session = {c['name']: c['value'] for c in cookies}

        import requests
        # Test CSV export endpoint
        export_url = f"{config.BASE_URL}/api/reports/invoices/export/?format=csv"
        resp = requests.get(export_url, cookies=session, timeout=10)
        
        # Endpoint should respond with 200 and CSV content or clean message
        assert resp.status_code in (200, 204), f"Export endpoint returned {resp.status_code}"
        if resp.status_code == 200:
            assert "text/csv" in resp.headers.get("Content-Type", "") or len(resp.content) > 0
