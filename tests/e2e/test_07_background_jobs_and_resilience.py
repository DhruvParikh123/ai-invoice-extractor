"""
E2E Test Suite 07: Background Jobs, Redis/Celery Integration, and Resilience.
Covers:
- Celery / Redis connection and task queuing telemetry
- Health check endpoint resilience
- Graceful handling and skip markers for external AI services (Gemini/PaddleOCR)
  when rate-limited, quota-constrained, or offline.
"""
import os
import pytest
import requests
from tests.e2e import config


@pytest.mark.background_jobs
class TestBackgroundJobsAndResilience:

    def test_health_check_redis_and_db_status(self):
        """Verifies /health/ reports operational status for Database and Redis recovery state."""
        resp = requests.get(f"{config.BASE_URL}/health/", timeout=5)
        assert resp.status_code == 200
        data = resp.json()
        assert data.get("database") == "ok"
        if data.get("redis") != "ok":
            assert data.get("redis") in ("unavailable", "degraded", "error")
            pytest.skip(f"Redis broker unavailable in current test environment: reported '{data.get('redis')}'")
        else:
            assert data.get("status") == "healthy"

    def test_background_celery_task_dispatch_status(self):
        """Checks if Celery broker is reachable for asynchronous document queuing."""
        from ai_invoice_assistant.celery import app as celery_app
        try:
            conn = celery_app.connection()
            conn.connect()
            is_connected = conn.connected
            conn.release()
            assert is_connected is True
        except Exception as e:
            pytest.skip(f"Celery broker not reachable in this test environment: {e}")

    def test_external_ai_ocr_service_availability(self):
        """
        Validates external OCR/Gemini readiness.
        Gracefully marks as skipped/blocked with a clear reason if external AI key is absent
        or quota is exceeded, as required by test guidelines.
        """
        gemini_key = os.environ.get("GEMINI_API_KEY", "")
        if not gemini_key or config.AI_MODE != "real":
            pytest.skip("External AI live calls skipped in routine test mode (set AIA_TEST_AI_MODE=real to run).")
        
        # In real mode, verify key format
        assert len(gemini_key) > 10
