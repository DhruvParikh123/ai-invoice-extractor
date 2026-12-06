from unittest.mock import patch, MagicMock
from django.test import TestCase, override_settings
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient
from rest_framework import status

from documents.models import InvoiceDocument
from documents.tasks import (
    process_invoice_task,
    process_pending_invoices,
    recover_stale_invoices,
)
from documents.views import safe_dispatch_invoice_task
from super_admin.services import get_platform_system_health
from companies.models import Company

User = get_user_model()


class RedisCeleryResilienceTestCase(TestCase):
    """
    Comprehensive test suite verifying Redis and Celery reliability,
    error recovery, honest health checks, and task dispatch resilience.
    """

    def setUp(self):
        self.company = Company.objects.create(name="Test Resilience Corp")
        self.user = User.objects.create_user(
            username="resilience_tester",
            email="tester@resilience.local",
            password="testpassword123",
            company=self.company,
            role="ADMIN",
        )
        self.client = APIClient()
        self.client.force_authenticate(user=self.user)

    def test_celery_configuration_and_timeouts(self):
        """Verify Celery and Redis settings are properly configured with timeouts and keepalive."""
        self.assertTrue(settings.CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP)
        self.assertEqual(settings.CELERY_BROKER_CONNECTION_MAX_RETRIES, 5)

        broker_options = settings.CELERY_BROKER_TRANSPORT_OPTIONS
        self.assertEqual(broker_options.get("socket_timeout"), 10.0)
        self.assertEqual(broker_options.get("socket_connect_timeout"), 10.0)
        self.assertTrue(broker_options.get("socket_keepalive"))
        self.assertEqual(broker_options.get("health_check_interval"), 25)
        self.assertTrue(broker_options.get("retry_on_timeout"))

        backend_options = settings.CELERY_RESULT_BACKEND_TRANSPORT_OPTIONS
        retry_policy = backend_options.get("retry_policy", {})
        self.assertEqual(retry_policy.get("max_retries"), 3)

        self.assertTrue(settings.CELERY_REDIS_SOCKET_KEEPALIVE)
        self.assertEqual(settings.CELERY_REDIS_SOCKET_TIMEOUT, 10.0)
        self.assertEqual(settings.CELERY_REDIS_SOCKET_CONNECT_TIMEOUT, 10.0)
        self.assertEqual(settings.CELERY_REDIS_BACKEND_HEALTH_CHECK_INTERVAL, 25)

    def test_tasks_ignore_result_configuration(self):
        """Verify background tasks do not write unnecessary results to Redis PubSub backend."""
        self.assertTrue(process_invoice_task.ignore_result)
        self.assertTrue(process_pending_invoices.ignore_result)
        self.assertTrue(recover_stale_invoices.ignore_result)

    def test_safe_dispatch_success_when_broker_available(self):
        """Verify safe_dispatch_invoice_task dispatches properly when broker is healthy."""
        mock_task = MagicMock()
        mock_task.id = "mock-uuid-12345"

        with patch("documents.tasks.process_invoice_task.delay", return_value=mock_task):
            task_id, is_queued, error = safe_dispatch_invoice_task(document_id=1)
            self.assertTrue(is_queued)
            self.assertEqual(task_id, "mock-uuid-12345")
            self.assertIsNone(error)

    def test_safe_dispatch_fallback_when_broker_unavailable(self):
        """Verify safe_dispatch_invoice_task catches broker errors without crashing."""
        from kombu.exceptions import OperationalError

        with patch("documents.tasks.process_invoice_task.delay", side_effect=OperationalError("Connection refused")):
            task_id, is_queued, error = safe_dispatch_invoice_task(document_id=1)
            self.assertFalse(is_queued)
            self.assertIsNone(task_id)
            self.assertIn("Connection refused", error)

    def test_upload_api_resilience_when_redis_unavailable(self):
        """
        Verify that when an invoice document is uploaded while Redis broker is down:
        1. Document is successfully created in UPLOADED status.
        2. Endpoint returns HTTP 201 Created.
        3. Response indicates queued=False with a clear message.
        4. Upload does not hang or return 500 error.
        """
        from kombu.exceptions import OperationalError

        file_content = b"%PDF-1.4 test invoice content"
        uploaded_file = SimpleUploadedFile("invoice_resilience_test.pdf", file_content, content_type="application/pdf")

        with patch("documents.views.process_document_text_extraction", return_value={"success": True, "text": "sample"}), \
             patch("documents.views.safe_dispatch_invoice_task", return_value=(None, False, "Error 10061 connecting to Redis")):
            response = self.client.post(
                "/api/documents/upload/",
                {"file": uploaded_file, "auto_process": "true"},
                format="multipart",
            )

            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            self.assertFalse(response.data.get("queued"))
            self.assertIn("Background processing will begin automatically", response.data.get("message"))

            doc_id = response.data["document"]["id"]
            doc = InvoiceDocument.objects.get(pk=doc_id)
            self.assertEqual(doc.status, InvoiceDocument.ProcessingStatus.UPLOADED)
            self.assertIn("Background queue temporarily unavailable", doc.last_processing_error)

    def test_upload_api_when_redis_available(self):
        """Verify document upload queues successfully when Redis broker is available."""
        file_content = b"%PDF-1.4 test invoice content"
        uploaded_file = SimpleUploadedFile("invoice_online_test.pdf", file_content, content_type="application/pdf")

        with patch("documents.views.process_document_text_extraction", return_value={"success": True, "text": "sample"}), \
             patch("documents.views.safe_dispatch_invoice_task", return_value=("task-uuid-online-888", True, None)):
            response = self.client.post(
                "/api/documents/upload/",
                {"file": uploaded_file, "auto_process": "true"},
                format="multipart",
            )

            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            self.assertTrue(response.data.get("queued"))
            self.assertEqual(response.data.get("task_id"), "task-uuid-online-888")

    def test_scheduled_pending_invoices_rollback_on_dispatch_failure(self):
        """Verify process_pending_invoices reverts document to UPLOADED if broker dispatch fails."""
        from kombu.exceptions import OperationalError

        doc = InvoiceDocument.objects.create(
            file_name="pending_rollback.pdf",
            file_type="PDF",
            uploaded_by=self.user,
            status=InvoiceDocument.ProcessingStatus.UPLOADED,
        )

        with patch("documents.tasks.process_invoice_task.delay", side_effect=OperationalError("Broker connection reset")):
            result = process_pending_invoices(max_batch_size=10)
            self.assertEqual(result.get("queued"), 0)

            doc.refresh_from_db()
            self.assertEqual(doc.status, InvoiceDocument.ProcessingStatus.UPLOADED)
            self.assertIn("Task dispatch delayed", doc.last_processing_error)

    @override_settings(CELERY_TASK_ALWAYS_EAGER=False)
    def test_system_health_reports_honestly_when_redis_offline(self):
        """Verify Super Admin health report accurately flags Redis and Celery as unavailable when offline."""
        with patch("redis.from_url") as mock_redis:
            mock_client = MagicMock()
            mock_client.ping.side_effect = Exception("Connection refused")
            mock_redis.return_value = mock_client

            health = get_platform_system_health()
            redis_health = health.get("redis", {})
            celery_health = health.get("celery", {})

            self.assertEqual(redis_health.get("status_code"), "unavailable")
            self.assertFalse(redis_health.get("is_healthy"))
            self.assertIn("unreachable", redis_health.get("summary").lower())

            self.assertEqual(celery_health.get("status_code"), "unavailable")
            self.assertFalse(celery_health.get("is_healthy"))
            self.assertIn("offline", celery_health.get("summary").lower())

    def test_system_health_reports_healthy_when_redis_and_workers_online(self):
        """Verify Super Admin health report accurately reports healthy when Redis and worker ping succeed."""
        with patch("redis.from_url") as mock_redis:
            mock_client = MagicMock()
            mock_client.ping.return_value = True
            mock_redis.return_value = mock_client

            mock_inspect = MagicMock()
            mock_inspect.ping.return_value = {"celery@worker-node-1": {"ok": "pong"}}

            with patch("celery.current_app.control.inspect", return_value=mock_inspect):
                health = get_platform_system_health()
                redis_health = health.get("redis", {})
                celery_health = health.get("celery", {})

                self.assertEqual(redis_health.get("status_code"), "healthy")
                self.assertTrue(redis_health.get("is_healthy"))
                self.assertEqual(celery_health.get("status_code"), "healthy")
                self.assertTrue(celery_health.get("is_healthy"))
                self.assertIn("1 Active Celery Worker", celery_health.get("summary"))
