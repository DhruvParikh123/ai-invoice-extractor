"""
Configuration module for AI Invoice Assistant E2E Selenium Test Suite.
Reads environment variables or provides robust local defaults.
"""
import os
from pathlib import Path

# Paths
BASE_DIR = Path(__file__).resolve().parent.parent.parent
REPORTS_DIR = BASE_DIR / "reports"
SCREENSHOTS_DIR = REPORTS_DIR / "screenshots"

REPORTS_DIR.mkdir(parents=True, exist_ok=True)
SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)

# Web Server & Test Run Settings
BASE_URL = os.environ.get("AIA_TEST_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
HEADLESS = os.environ.get("AIA_TEST_HEADLESS", "true").lower() in ("true", "1", "yes")
TIMEOUT = int(os.environ.get("AIA_TEST_TIMEOUT", "15"))

# Viewport
WINDOW_WIDTH = int(os.environ.get("AIA_TEST_WINDOW_WIDTH", "1440"))
WINDOW_HEIGHT = int(os.environ.get("AIA_TEST_WINDOW_HEIGHT", "900"))

# Dedicated Test Credentials
SUPERADMIN_USER = os.environ.get("AIA_TEST_SUPERADMIN_USER", "test_superadmin")
SUPERADMIN_PASS = os.environ.get("AIA_TEST_SUPERADMIN_PASS", "SuperAdminPass123!")

COMPANYADMIN_USER = os.environ.get("AIA_TEST_COMPANYADMIN_USER", "test_companyadmin")
COMPANYADMIN_PASS = os.environ.get("AIA_TEST_COMPANYADMIN_PASS", "CompanyAdminPass123!")

ACCOUNTANT_USER = os.environ.get("AIA_TEST_ACCOUNTANT_USER", "test_accountant")
ACCOUNTANT_PASS = os.environ.get("AIA_TEST_ACCOUNTANT_PASS", "AccountantPass123!")

VIEWER_USER = os.environ.get("AIA_TEST_VIEWER_USER", "test_viewer")
VIEWER_PASS = os.environ.get("AIA_TEST_VIEWER_PASS", "ViewerPass123!")

# Organization context for tests
COMPANY_NAME = os.environ.get("AIA_TEST_COMPANY_NAME", "Selenium E2E Test Enterprise")

# External AI Service mode: 'real' | 'mock'
AI_MODE = os.environ.get("AIA_TEST_AI_MODE", "mock").lower()
