"""
Pytest configuration and reusable fixtures for AI Invoice Assistant E2E Selenium Suite.
Manages:
- Automated web server health checking / startup.
- Selenium WebDriver instantiation with Selenium Manager.
- Screenshot and console error capture on test failure.
- Role-based pre-authenticated browser sessions.
- Database test data seeding.
"""
import os
import sys
import time
import subprocess
import requests
import pytest
from pathlib import Path
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service

from tests.e2e import config
from tests.e2e.test_fixtures_data import ensure_test_environment_data
from tests.e2e.pages.login_page import LoginPage


# ── Server Management Fixture ───────────────────────────────────────────────

@pytest.fixture(scope="session", autouse=True)
def ensure_server():
    """
    Ensures that the Django web server is running and accessible at config.BASE_URL.
    If not running, launches 'python manage.py runserver' automatically.
    """
    server_process = None
    def check_url(url: str) -> bool:
        try:
            return requests.get(f"{url}/health/", timeout=2).status_code == 200
        except Exception:
            try:
                return requests.get(f"{url}/login/", timeout=2).status_code == 200
            except Exception:
                return False

    # Check if configured BASE_URL is up, or if user started on 8000 or 8001
    active_url = None
    for candidate in [config.BASE_URL, "http://127.0.0.1:8000", "http://127.0.0.1:8001"]:
        if check_url(candidate):
            active_url = candidate
            config.BASE_URL = candidate
            break

    if not active_url:
        target_port = "8000"
        print(f"\n[E2E Setup] Target server is offline. Starting Django dev server on port {target_port}...")
        python_exe = sys.executable
        manage_py = config.BASE_DIR / "manage.py"
        
        server_process = subprocess.Popen(
            [python_exe, str(manage_py), "runserver", f"127.0.0.1:{target_port}", "--noreload"],
            cwd=str(config.BASE_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        config.BASE_URL = f"http://127.0.0.1:{target_port}"

        # Wait up to 25 seconds for server to respond
        start_time = time.time()
        ready = False
        while time.time() - start_time < 25:
            if check_url(config.BASE_URL):
                ready = True
                print(f"[E2E Setup] Server is verified online and responding at {config.BASE_URL}")
                break
            time.sleep(1)

        if not ready:
            if server_process:
                server_process.terminate()
            raise RuntimeError(f"Could not connect to Django server at {config.BASE_URL} within 25 seconds.")

    # Seed deterministic test data into DB
    ensure_test_environment_data()

    yield config.BASE_URL

    if server_process:
        print("\n[E2E Teardown] Terminating background Django server process...")
        server_process.terminate()
        server_process.wait()


# ── Browser Fixture ─────────────────────────────────────────────────────────

@pytest.fixture(scope="function")
def driver(request):
    """
    Initializes a Chrome WebDriver session managed by Selenium Manager.
    Captures screenshot and console errors on test failure.
    """
    chrome_options = Options()
    if config.HEADLESS:
        chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument(f"--window-size={config.WINDOW_WIDTH},{config.WINDOW_HEIGHT}")
    chrome_options.add_argument("--ignore-certificate-errors")
    chrome_options.add_argument("--disable-extensions")
    chrome_options.page_load_strategy = "eager"
    
    # Capture browser console errors
    chrome_options.set_capability("goog:loggingPrefs", {"browser": "ALL"})

    # Launch driver via Selenium Manager
    driver = webdriver.Chrome(options=chrome_options)
    driver.set_page_load_timeout(35)

    yield driver

    # Teardown: On failure, save screenshot and console logs
    test_failed = getattr(request.node, "rep_call_failed", False)
    if test_failed:
        safe_name = request.node.name.replace("/", "_").replace("\\", "_")
        screenshot_path = config.SCREENSHOTS_DIR / f"FAILURE_{safe_name}.png"
        try:
            driver.save_screenshot(str(screenshot_path))
            print(f"\n[FAILURE DIAGNOSTIC] Saved failure screenshot to: {screenshot_path}")
        except Exception as e:
            print(f"\n[FAILURE DIAGNOSTIC] Failed to capture screenshot: {e}")

        try:
            logs = driver.get_log("browser")
            severe_logs = [l for l in logs if l.get("level") in ("SEVERE", "ERROR")]
            if severe_logs:
                print(f"[FAILURE DIAGNOSTIC] Browser console errors for {safe_name}:")
                for log in severe_logs:
                    print(f"  - [{log.get('level')}] {log.get('message')}")
        except Exception:
            pass

    driver.quit()


# ── Pytest Hook for Test Failure Tracking ────────────────────────────────────

@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if rep.when == "call" and rep.failed:
        item.rep_call_failed = True


# ── Role-Specific Authenticated Drivers ──────────────────────────────────────

@pytest.fixture(scope="function")
def superadmin_driver(driver):
    """Provides a WebDriver already logged in as Super Admin."""
    login_page = LoginPage(driver)
    login_page.navigate()
    login_page.login(config.SUPERADMIN_USER, config.SUPERADMIN_PASS)
    login_page.wait_for_url_contains("/super-admin/")
    return driver


@pytest.fixture(scope="function")
def companyadmin_driver(driver):
    """Provides a WebDriver already logged in as Company Administrator."""
    login_page = LoginPage(driver)
    login_page.navigate()
    login_page.login(config.COMPANYADMIN_USER, config.COMPANYADMIN_PASS)
    login_page.wait_for_url_contains("/dashboard/")
    return driver


@pytest.fixture(scope="function")
def accountant_driver(driver):
    """Provides a WebDriver already logged in as ordinary Company Accountant."""
    login_page = LoginPage(driver)
    login_page.navigate()
    login_page.login(config.ACCOUNTANT_USER, config.ACCOUNTANT_PASS)
    login_page.wait_for_url_contains("/dashboard/")
    return driver


@pytest.fixture(scope="function")
def viewer_driver(driver):
    """Provides a WebDriver already logged in as read-only Viewer."""
    login_page = LoginPage(driver)
    login_page.navigate()
    login_page.login(config.VIEWER_USER, config.VIEWER_PASS)
    login_page.wait_for_url_contains("/dashboard/")
    return driver
