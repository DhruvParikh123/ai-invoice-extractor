# AI Invoice Assistant — Selenium Automated Testing Suite

Comprehensive end-to-end (E2E) automated test suite built with **Python**, **Selenium WebDriver**, and **pytest**. Tests the real frontend, authentication, multi-tenant workflows, invoice approval lifecycle, Super Admin portal, document vaults, and background job resilience in Chrome.

---

## 📁 Architecture Overview

```text
ai_invoice_assistant/
├── run_e2e_tests.py                    # Central single entry-point test runner
├── pytest.ini                          # Pytest configuration and markers
├── requirements-dev.txt                # Development and test dependencies
├── .env.test.example                   # Example test environment variables
├── reports/                            # Generated test artifacts
│   ├── report.html                     # Interactive HTML report
│   ├── junit.xml                       # Machine-readable JUnit XML report
│   └── screenshots/                    # Failure diagnostic screenshots
└── tests/
    └── e2e/
        ├── __init__.py
        ├── config.py                   # Centralized configuration (timeouts, credentials, URLs)
        ├── conftest.py                 # Pytest fixtures: live server manager, Chrome driver, role logins
        ├── test_fixtures_data.py       # Deterministic DB test data generator & file generator
        ├── pages/                      # Page Object Models (POM)
        │   ├── base_page.py            # Explicit waits, click/fill helpers, viewport resizing
        │   ├── login_page.py           # Login, validation alerts, demo credentials
        │   ├── navigation_page.py      # Sidebar links, breadcrumbs, notifications, impersonation banner
        │   ├── invoice_page.py         # Search, filters, detail view, review modals (Approve/Reject/etc.)
        │   ├── document_page.py        # Vault table, dropzone upload, extension validation
        │   ├── vendor_page.py          # Vendor directory and search
        │   ├── report_analytics_page.py # Reports tabs, CSV/Excel/PDF exports, KPI metrics
        │   └── super_admin_page.py     # Super Admin pages, companies table, telemetry, settings
        ├── test_01_auth_and_roles.py   # Authentication, permission guards, role routing, impersonation
        ├── test_02_company_portal_navigation.py # All 11+ company pages, responsive mobile/desktop
        ├── test_03_invoice_workflow.py # Full invoice lifecycle: approve, reject, request changes, pay
        ├── test_04_documents_vendors_collaboration.py # Uploads, validation, multi-tenant isolation
        ├── test_05_reports_and_analytics.py # Financial KPI cards, export integrity, currency formatting
        ├── test_06_super_admin_portal.py # Super admin pages, metrics, health, audit logs, settings
        └── test_07_background_jobs_and_resilience.py # Celery/Redis health check, task dispatch, AI skips
```

---

## 🚀 Quick Start & Installation

### 1. Install Dependencies
Reuse the existing virtual environment:

```powershell
.\venv\Scripts\pip.exe install -r requirements-dev.txt
```

### 2. Run the Full Test Suite
Execute the entire test suite with the single-command runner:

```powershell
.\venv\Scripts\python.exe run_e2e_tests.py
```

*Note: The runner automatically detects whether Django is already running. If it is offline, it starts the dev server in the background and shuts it down upon completion.*

---

## 🛠️ CLI Runner Options

| Command Flag | Description | Example |
| :--- | :--- | :--- |
| *(no flags)* | Runs all tests in headless Chrome mode | `python run_e2e_tests.py` |
| `--headed` | Runs tests with visible Chrome browser window | `python run_e2e_tests.py --headed` |
| `--filter <expr>` / `-k <expr>` | Runs only tests matching an expression | `python run_e2e_tests.py -k "auth"` |
| `--marker <marker>` / `-m <m>` | Runs tests matching a pytest marker | `python run_e2e_tests.py -m "invoices"` |
| `--url <url>` | Targets a specific host URL | `python run_e2e_tests.py --url "http://localhost:8000"` |
| `--timeout <sec>` | Adjusts explicit wait timeout | `python run_e2e_tests.py --timeout 20` |

---

## ⚙️ Environment Variables

Configure test behavior by setting environment variables or copying `.env.test.example` to `.env.test`:

- `AIA_TEST_BASE_URL` (default: `http://127.0.0.1:8000`)
- `AIA_TEST_HEADLESS` (default: `true`)
- `AIA_TEST_TIMEOUT` (default: `15`)
- `AIA_TEST_SUPERADMIN_USER` (default: `test_superadmin`)
- `AIA_TEST_COMPANYADMIN_USER` (default: `test_companyadmin`)
- `AIA_TEST_ACCOUNTANT_USER` (default: `test_accountant`)
- `AIA_TEST_AI_MODE` (default: `mock`)

---

## 📊 Reports & Artifacts

After each run, the suite automatically produces:
1. **Interactive HTML Report**: `reports/report.html` (self-contained with timings, statuses, and logs).
2. **JUnit XML Report**: `reports/junit.xml` (for CI/CD pipelines).
3. **Failure Screenshots**: `reports/screenshots/FAILURE_<test_name>.png` captured whenever a UI test fails.
4. **Browser Console Diagnostics**: Severe JavaScript console errors printed directly to the terminal on failure.
