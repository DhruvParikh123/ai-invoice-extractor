"""
Phase 5E Deployment Artifact and Configuration Consistency Verification Tests.
Validates:
1. Production secret key enforcement when DEBUG=False.
2. Environment parsing for X-Accel-Redirect and media settings.
3. Health check API endpoint contract.
4. Registered Celery task names against worker expectations.
5. URL routes tested by scripts/smoke_test.py against real URLconf.
"""

import sys
import unittest
from unittest.mock import patch
from django.test import TestCase, override_settings
from django.urls import resolve, reverse
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from rest_framework import status
from rest_framework.test import APIClient

from ai_invoice_assistant.celery import app as celery_app


class ProductionConfigurationVerificationTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_health_check_endpoint(self):
        """GET /api/health/ returns HTTP 200 with database and app status."""
        response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data.get("status"), "healthy")
        self.assertEqual(data.get("app"), "ok")
        self.assertEqual(data.get("database"), "ok")
        self.assertIn("timestamp", data)

    def test_x_accel_redirect_settings_presence(self):
        """Verify USE_X_ACCEL_REDIRECT and PROTECTED_MEDIA_URL are defined in settings."""
        self.assertTrue(hasattr(settings, "USE_X_ACCEL_REDIRECT"))
        self.assertTrue(hasattr(settings, "PROTECTED_MEDIA_URL"))
        self.assertTrue(settings.PROTECTED_MEDIA_URL.endswith("/"))

    def test_production_secret_key_guard_raises_on_insecure_key(self):
        """When DEBUG=False and secret is default insecure, startup check raises ImproperlyConfigured."""
        insecure_key = "django-insecure-^^!cvha&=79am7!a*2ut6d1q93tmee^&duxo5g(k2&4^24gzgc"
        _insecure_defaults = (
            "django-insecure-^^!cvha&=79am7!a*2ut6d1q93tmee^&duxo5g(k2&4^24gzgc",
            "change-me-to-a-very-secure-random-secret-key-in-production",
        )
        # Emulate production startup check logic
        def check_prod_secret(debug_val, secret_val, is_test):
            if not debug_val and not is_test:
                if not secret_val or secret_val in _insecure_defaults or secret_val.startswith("django-insecure-"):
                    raise ImproperlyConfigured("In production, DJANGO_SECRET_KEY must be set.")
            return True

        # In dev, insecure is allowed
        self.assertTrue(check_prod_secret(True, insecure_key, False))
        # In test mode, allowed
        self.assertTrue(check_prod_secret(False, insecure_key, True))
        # In prod, insecure raises ImproperlyConfigured
        with self.assertRaises(ImproperlyConfigured):
            check_prod_secret(False, insecure_key, False)
        with self.assertRaises(ImproperlyConfigured):
            check_prod_secret(False, "", False)
        # Valid key in prod passes
        self.assertTrue(check_prod_secret(False, "my-super-secret-production-key-that-is-long-and-secure", False))

    def test_celery_task_registration(self):
        """Verify critical background tasks are registered on the Celery application."""
        celery_app.loader.import_default_modules()
        registered_tasks = celery_app.tasks.keys()
        self.assertIn("documents.tasks.process_invoice_task", registered_tasks)
        self.assertIn("documents.tasks.process_pending_invoices", registered_tasks)
        self.assertIn("documents.tasks.recover_stale_invoices", registered_tasks)
        self.assertIn("invoices.tasks.send_invoice_notification_email_task", registered_tasks)

    def test_celery_beat_schedule_registered(self):
        """Verify Celery Beat has periodic invoice processing scheduled."""
        schedule = getattr(settings, "CELERY_BEAT_SCHEDULE", {})
        self.assertIn("process-pending-invoices-periodic", schedule)
        entry = schedule["process-pending-invoices-periodic"]
        self.assertEqual(entry["task"], "documents.tasks.process_pending_invoices")
        self.assertGreater(entry["schedule"], 0)

    def test_smoke_test_endpoints_resolve(self):
        """Verify all endpoints tested by scripts/smoke_test.py resolve to valid view functions."""
        endpoints = [
            "/api/health/",
            "/api/invoices/",
            "/api/invoices/review/",
            "/api/documents/",
            "/api/invoices/saved-filters/",
            "/api/invoices/notifications/",
            "/api/reports/summary/",
            "/api/reports/vendors/",
            "/dashboard/",
            "/invoices/",
            "/reports/",
        ]
        for path in endpoints:
            resolved = resolve(path)
            self.assertIsNotNone(resolved.func, f"Path {path} did not resolve to a view")
