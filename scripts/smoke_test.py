#!/usr/bin/env python3
"""
AI Invoice Assistant — Production API Smoke Test Script
Executes end-to-end smoke tests against a running application instance.

Usage:
    python scripts/smoke_test.py --base-url http://localhost:8000 --username admin --password secret
"""

import sys
import argparse
import requests

class SmokeTestRunner:
    def __init__(self, base_url, username, password, host=None):
        self.base_url = base_url.rstrip("/")
        self.username = username
        self.password = password
        self.host = host
        self.session = requests.Session()
        if self.host:
            self.session.headers["Host"] = self.host
        self.passed = 0
        self.failed = 0

    def log(self, status, name, details=""):
        marker = "[\033[92mPASS\033[0m]" if status else "[\033[91mFAIL\033[0m]"
        msg = f"{marker} {name}"
        if details:
            msg += f" - {details}"
        print(msg)
        if status:
            self.passed += 1
        else:
            self.failed += 1

    def test_health_check(self):
        url = f"{self.base_url}/api/health/"
        try:
            r = self.session.get(url, timeout=5)
            data = r.json()
            is_ok = r.status_code == 200 and data.get("status") == "healthy"
            self.log(is_ok, "Health Check Endpoint (/api/health/)", f"HTTP {r.status_code}, data={data}")
        except Exception as e:
            self.log(False, "Health Check Endpoint (/api/health/)", str(e))

    def test_login(self):
        login_url = f"{self.base_url}/login/"
        try:
            # Fetch CSRF token
            r_get = self.session.get(login_url, timeout=5)
            csrf_token = self.session.cookies.get("csrftoken", "")

            headers = {"Referer": login_url}
            if self.host:
                scheme = "https" if self.base_url.startswith("https") else "http"
                headers["Host"] = self.host
                headers["Referer"] = f"{scheme}://{self.host}/login/"
                headers["Origin"] = f"{scheme}://{self.host}"

            # Submit credentials
            r_post = self.session.post(
                login_url,
                data={
                    "username": self.username,
                    "password": self.password,
                    "csrfmiddlewaretoken": csrf_token,
                },
                headers=headers,
                timeout=5,
            )
            # Successful Django login redirects (status 302) to dashboard
            is_ok = r_post.status_code in (200, 302)
            self.log(is_ok, "User Authentication (Login)", f"HTTP {r_post.status_code}")
        except Exception as e:
            self.log(False, "User Authentication (Login)", str(e))

    def test_authenticated_api(self, endpoint_name, path):
        url = f"{self.base_url}{path}"
        try:
            r = self.session.get(url, timeout=5)
            is_ok = r.status_code in (200, 201)
            self.log(is_ok, f"API: {endpoint_name} ({path})", f"HTTP {r.status_code}")
        except Exception as e:
            self.log(False, f"API: {endpoint_name} ({path})", str(e))

    def run(self):
        target_display = f"{self.base_url} (Host: {self.host})" if self.host else self.base_url
        print(f"\n=======================================================")
        print(f"AI INVOICE ASSISTANT — SMOKE TESTS: {target_display}")
        print(f"=======================================================\n")

        # 1. Public endpoints
        self.test_health_check()

        # 2. Authentication
        self.test_login()

        # 3. Authenticated Core APIs
        self.test_authenticated_api("Invoices List", "/api/invoices/")
        self.test_authenticated_api("Review Queue", "/api/invoices/review/")
        self.test_authenticated_api("Documents List", "/api/documents/")
        self.test_authenticated_api("Saved Filters", "/api/invoices/saved-filters/")
        self.test_authenticated_api("Notifications", "/api/invoices/notifications/")
        self.test_authenticated_api("Reports Summary", "/api/reports/summary/")
        self.test_authenticated_api("Reports Vendor Analytics", "/api/reports/vendors/")

        # 4. Web Pages
        self.test_authenticated_api("Dashboard Page", "/dashboard/")
        self.test_authenticated_api("Invoices Page", "/invoices/")
        self.test_authenticated_api("Reports Page", "/reports/")

        print(f"\n-------------------------------------------------------")
        print(f"RESULTS: {self.passed} PASSED, {self.failed} FAILED")
        print(f"-------------------------------------------------------\n")
        return self.failed == 0

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run API smoke tests")
    parser.add_argument("--base-url", default="http://localhost:8000", help="Base URL")
    parser.add_argument("--host", default=None, help="Host header for virtual host routing (e.g. staging-invoices.local)")
    parser.add_argument("--username", default="admin", help="Username")
    parser.add_argument("--password", default="admin123", help="Password")
    args = parser.parse_args()

    runner = SmokeTestRunner(args.base_url, args.username, args.password, host=args.host)
    success = runner.run()
    sys.exit(0 if success else 1)
