"""
Tests for Gemini AI reliability and quota handling:
- Detection of HTTP 503 / UNAVAILABLE errors.
- Detection of daily quota exhaustion (PerDay / FreeTier quotaId / retryDelay >= 300s).
- Detection of short-term rate limits (PerMinute / RPM / burst).
- Immediate abort of candidate fallback chain upon daily quota exhaustion.
- Fallback through configured candidates on transient errors (503, short-term rate limits).
- Custom exception hierarchy: GeminiAIServiceError, GeminiDailyQuotaExhaustedError,
  GeminiRateLimitError, GeminiTemporaryUnavailableError.
- Error message sanitization preventing API key or secret leakage.
- Celery retry scheduling: deferred retry (>= 300s or 3600s) for daily quota exhaustion,
  bounded retry policy (max 1 retry), and fast backoff for transient 503s / short-term rate limits.
"""

from unittest.mock import MagicMock, patch, call
from django.test import TestCase, override_settings
from django.core.files.uploadedfile import SimpleUploadedFile
import google.genai.errors as genai_errors
from celery.exceptions import Retry

from documents.models import InvoiceDocument
from documents.services.ai_service import (
    GeminiAIService,
    GeminiAIServiceError,
    GeminiDailyQuotaExhaustedError,
    GeminiRateLimitError,
    GeminiTemporaryUnavailableError,
    DEFAULT_GEMINI_MODELS,
    DEFAULT_BACKOFF_BASE_SECONDS,
    DEFAULT_BACKOFF_FACTOR,
    extract_gemini_error_details,
    classify_gemini_error,
    sanitize_error_message,
    parse_retry_delay,
)
from documents.tasks import process_invoice_task
from invoices.schemas import InvoiceExtractionSchema


class GeminiReliabilityTests(TestCase):
    def setUp(self):
        self.service = GeminiAIService(api_key="test_fake_api_key")
        self.service.backoff_base_seconds = 1.0
        self.service.backoff_factor = 2.0
        self.service.backoff_max_seconds = 5.0

    def test_default_models_preserved(self):
        """Verify the exact required candidate list is preserved."""
        expected = ["gemini-3.5-flash", "gemini-3.8-flash", "gemini-flash-latest"]
        self.assertEqual(DEFAULT_GEMINI_MODELS, expected)

    def test_extract_gemini_error_details_503_server_error(self):
        """Detect HTTP 503 ServerError with UNAVAILABLE message."""
        exc = genai_errors.ServerError(
            503,
            {
                "error": {
                    "code": 503,
                    "message": "This model is currently experiencing high demand. Spikes in demand are usually temporary.",
                    "status": "UNAVAILABLE",
                }
            },
        )
        code, display, is_503, is_transient = extract_gemini_error_details(exc)
        self.assertEqual(code, 503)
        self.assertEqual(display, "503 UNAVAILABLE")
        self.assertTrue(is_503)
        self.assertTrue(is_transient)

    def test_extract_gemini_error_details_string_based(self):
        """Detect 503 / UNAVAILABLE from string or generic exception."""
        exc = Exception("503 UNAVAILABLE: Spikes in demand are usually temporary.")
        code, display, is_503, is_transient = extract_gemini_error_details(exc)
        self.assertEqual(code, 503)
        self.assertIn("UNAVAILABLE", display)
        self.assertTrue(is_503)
        self.assertTrue(is_transient)

    def test_extract_gemini_error_details_429_resource_exhausted(self):
        """Detect 429 RESOURCE_EXHAUSTED without daily quota as transient rate limit."""
        exc = genai_errors.APIError(
            429,
            {"error": {"code": 429, "message": "Rate limit exceeded", "status": "RESOURCE_EXHAUSTED"}},
        )
        code, display, is_503, is_transient = extract_gemini_error_details(exc)
        self.assertEqual(code, 429)
        self.assertEqual(display, "429 RESOURCE_EXHAUSTED")
        self.assertFalse(is_503)
        self.assertTrue(is_transient)

    def test_extract_gemini_error_details_400_not_transient(self):
        """HTTP 400 Bad Request is not transient."""
        exc = Exception("400 Bad Request: Invalid argument supplied.")
        code, display, is_503, is_transient = extract_gemini_error_details(exc)
        self.assertEqual(code, 400)
        self.assertFalse(is_503)
        self.assertFalse(is_transient)

    @patch("time.sleep")
    def test_candidate1_fails_503_candidate2_succeeds(self, mock_sleep):
        """When candidate 1 fails with 503, back off and switch to candidate 2 which succeeds."""
        mock_client = MagicMock()
        self.service._client = mock_client

        err_503 = genai_errors.ServerError(
            503,
            {
                "error": {
                    "code": 503,
                    "message": "This model is currently experiencing high demand. Spikes in demand are usually temporary.",
                    "status": "UNAVAILABLE",
                }
            },
        )

        mock_resp_success = MagicMock()
        mock_resp_success.text = '{"invoice_number": "INV-102", "vendor": {"name": "Acme Corp"}, "line_items": []}'

        mock_client.models.generate_content.side_effect = [
            err_503,             # candidate 1 (gemini-3.5-flash) fails
            mock_resp_success,   # candidate 2 (gemini-3.8-flash) succeeds
        ]

        with self.assertLogs("documents.services.ai_service", level="WARNING") as cm:
            result = self.service.extract_from_ocr_text("Order Number: 102\nAcme Corp")

        self.assertEqual(result.invoice_number, "INV-102")
        self.assertEqual(result.vendor.name, "Acme Corp")
        mock_sleep.assert_called_once_with(1.0)

        log_output = " ".join(cm.output)
        self.assertIn("gemini-3.5-flash", log_output)
        self.assertIn("503 UNAVAILABLE", log_output)
        self.assertIn("gemini-3.8-flash", log_output)

    @patch("time.sleep")
    def test_all_candidates_fail_503_raises_gemini_ai_service_error(self, mock_sleep):
        """When all candidates fail with 503, back off between attempts, then raise GeminiAIServiceError."""
        mock_client = MagicMock()
        self.service._client = mock_client

        err_503 = genai_errors.ServerError(
            503,
            {
                "error": {
                    "code": 503,
                    "message": "This model is currently experiencing high demand. Spikes in demand are usually temporary.",
                    "status": "UNAVAILABLE",
                }
            },
        )

        mock_client.models.generate_content.side_effect = [
            err_503,  # candidate 1
            err_503,  # candidate 2
            err_503,  # candidate 3
        ]

        with self.assertRaises(GeminiAIServiceError) as ctx:
            self.service.extract_from_ocr_text("Invoice test")

        self.assertIn("All Gemini models failed", str(ctx.exception))
        self.assertIn("503 UNAVAILABLE", str(ctx.exception))
        self.assertIn("Spikes in demand are usually temporary", str(ctx.exception))
        self.assertIs(ctx.exception.__cause__, err_503)
        self.assertTrue(isinstance(ctx.exception, GeminiTemporaryUnavailableError))
        self.assertTrue(ctx.exception.is_503)
        self.assertEqual(mock_sleep.call_count, 2)
        mock_sleep.assert_has_calls([call(1.0), call(2.0)])

    @patch("time.sleep")
    def test_non_transient_failure_does_not_sleep(self, mock_sleep):
        """Non-transient errors (like HTTP 400) switch without backoff delay."""
        mock_client = MagicMock()
        self.service._client = mock_client

        err_400 = Exception("400 Bad Request: Invalid format")
        mock_resp_success = MagicMock()
        mock_resp_success.text = '{"invoice_number": "INV-400", "vendor": {"name": "Vendor"}, "line_items": []}'

        mock_client.models.generate_content.side_effect = [
            err_400,
            mock_resp_success,
        ]

        result = self.service.extract_from_ocr_text("Sample OCR")
        self.assertEqual(result.invoice_number, "INV-400")
        mock_sleep.assert_not_called()

    # --------------------------------------------------------------------------
    # Structured Quota Classification Tests
    # --------------------------------------------------------------------------
    def test_classify_daily_quota_from_rpc_details(self):
        """Detect daily quota exhaustion using structured google.rpc.QuotaFailure and RetryInfo."""
        exc = genai_errors.APIError(
            429,
            {
                "error": {
                    "code": 429,
                    "message": "Resource has been exhausted (e.g. check quota).",
                    "status": "RESOURCE_EXHAUSTED",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                            "violations": [
                                {
                                    "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                                    "quotaMetric": "generate_content_requests_per_day",
                                    "description": "Daily request quota exceeded for free tier.",
                                }
                            ],
                        },
                        {
                            "@type": "type.googleapis.com/google.rpc.RetryInfo",
                            "retryDelay": "65785s",
                        },
                    ],
                }
            },
        )
        code, display, is_503, is_transient = extract_gemini_error_details(exc)
        self.assertEqual(code, 429)
        self.assertEqual(display, "429 RESOURCE_EXHAUSTED")
        self.assertFalse(is_503)
        self.assertFalse(is_transient)  # Daily quota is NOT transient (cannot retry immediately)

        info = classify_gemini_error(exc)
        self.assertTrue(info.is_daily_quota_exhausted)
        self.assertFalse(info.is_rate_limited)
        self.assertEqual(info.retry_delay_seconds, 65785.0)
        self.assertIn("GenerateRequestsPerDay", info.quota_id)
        self.assertEqual(info.quota_metric, "generate_content_requests_per_day")

    def test_classify_daily_quota_from_compound_retry_duration(self):
        """Detect daily quota exhaustion from compound string like '18h16m25s' (>= 300s)."""
        exc = genai_errors.APIError(
            429,
            {
                "error": {
                    "code": 429,
                    "message": "Resource has been exhausted (e.g. check quota). Please retry in 18h16m25s.",
                    "status": "RESOURCE_EXHAUSTED",
                }
            },
        )
        info = classify_gemini_error(exc)
        self.assertTrue(info.is_daily_quota_exhausted)
        self.assertFalse(info.is_rate_limited)
        self.assertEqual(info.retry_delay_seconds, 65785.0)
        self.assertFalse(info.is_transient)

    def test_classify_short_term_rate_limit(self):
        """Detect short-term rate limit (PerMinute / burst with retryDelay < 300s)."""
        exc = genai_errors.APIError(
            429,
            {
                "error": {
                    "code": 429,
                    "message": "Rate limit exceeded. Please retry in 10s.",
                    "status": "RESOURCE_EXHAUSTED",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                            "violations": [
                                {
                                    "quotaId": "GenerateRequestsPerMinutePerProjectPerModel",
                                    "quotaMetric": "generate_content_requests_per_minute",
                                }
                            ],
                        },
                        {
                            "@type": "type.googleapis.com/google.rpc.RetryInfo",
                            "retryDelay": "10s",
                        },
                    ],
                }
            },
        )
        info = classify_gemini_error(exc)
        self.assertFalse(info.is_daily_quota_exhausted)
        self.assertTrue(info.is_rate_limited)
        self.assertTrue(info.is_transient)
        self.assertEqual(info.retry_delay_seconds, 10.0)

    # --------------------------------------------------------------------------
    # Daily Quota Chain Abort Tests
    # --------------------------------------------------------------------------
    @patch("time.sleep")
    def test_daily_quota_exhaustion_immediately_aborts_fallback_chain(self, mock_sleep):
        """
        When candidate 1 hits daily quota exhaustion, immediately raise
        GeminiDailyQuotaExhaustedError and do NOT call candidate 2 or 3.
        """
        mock_client = MagicMock()
        self.service._client = mock_client

        err_daily_quota = genai_errors.APIError(
            429,
            {
                "error": {
                    "code": 429,
                    "message": "Resource has been exhausted (e.g. check quota).",
                    "status": "RESOURCE_EXHAUSTED",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                            "violations": [
                                {
                                    "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                                    "quotaMetric": "generate_content_requests_per_day",
                                }
                            ],
                        },
                        {
                            "@type": "type.googleapis.com/google.rpc.RetryInfo",
                            "retryDelay": "65785s",
                        },
                    ],
                }
            },
        )

        mock_client.models.generate_content.side_effect = err_daily_quota

        with self.assertRaises(GeminiDailyQuotaExhaustedError) as ctx:
            self.service.extract_from_ocr_text("Invoice test with daily quota failure")

        # Crucial check: Candidate 1 was called, but candidate 2 and 3 were NEVER invoked!
        self.assertEqual(mock_client.models.generate_content.call_count, 1)

        # time.sleep was NOT called because there was no backoff to candidate 2
        mock_sleep.assert_not_called()

        # Structured quota fields are preserved on the exception
        self.assertTrue(ctx.exception.is_daily_quota_exhausted)
        self.assertEqual(ctx.exception.retry_delay_seconds, 65785.0)
        self.assertEqual(ctx.exception.status_code, 429)
        self.assertIn("GenerateRequestsPerDay", ctx.exception.quota_id)

    @patch("time.sleep")
    def test_short_term_rate_limit_falls_back_to_candidate2(self, mock_sleep):
        """When candidate 1 hits short-term rate limit, fallback to candidate 2 succeeds."""
        mock_client = MagicMock()
        self.service._client = mock_client

        err_rate_limit = genai_errors.APIError(
            429,
            {
                "error": {
                    "code": 429,
                    "message": "Rate limit exceeded. Please retry in 5s.",
                    "status": "RESOURCE_EXHAUSTED",
                    "details": [
                        {
                            "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                            "violations": [
                                {"quotaId": "GenerateRequestsPerMinutePerProjectPerModel"}
                            ],
                        },
                    ],
                }
            },
        )

        mock_resp_success = MagicMock()
        mock_resp_success.text = '{"invoice_number": "INV-RL-2", "vendor": {"name": "Vendor B"}, "line_items": []}'

        mock_client.models.generate_content.side_effect = [
            err_rate_limit,     # candidate 1 fails
            mock_resp_success,  # candidate 2 succeeds
        ]

        result = self.service.extract_from_ocr_text("Sample invoice rate limit test")
        self.assertEqual(result.invoice_number, "INV-RL-2")
        self.assertEqual(mock_client.models.generate_content.call_count, 2)
        mock_sleep.assert_called_once_with(1.0)

    @patch("time.sleep")
    def test_all_candidates_fail_rate_limit_raises_gemini_rate_limit_error(self, mock_sleep):
        """When all candidates fail with short-term rate limit, raise GeminiRateLimitError."""
        mock_client = MagicMock()
        self.service._client = mock_client

        err_rl = genai_errors.APIError(
            429,
            {"error": {"code": 429, "message": "Rate limit exceeded. Please retry in 10s.", "status": "RESOURCE_EXHAUSTED"}},
        )

        mock_client.models.generate_content.side_effect = [err_rl, err_rl, err_rl]

        with self.assertRaises(GeminiRateLimitError) as ctx:
            self.service.extract_from_ocr_text("Sample invoice test")

        self.assertTrue(isinstance(ctx.exception, GeminiAIServiceError))
        self.assertIn("All Gemini models failed", str(ctx.exception))
        self.assertTrue(ctx.exception.is_rate_limited)
        self.assertFalse(ctx.exception.is_daily_quota_exhausted)
        self.assertEqual(ctx.exception.retry_delay_seconds, 10.0)

    # --------------------------------------------------------------------------
    # Sanitization Tests
    # --------------------------------------------------------------------------
    def test_sanitize_error_message_masks_keys(self):
        """Verify API keys in query params, headers, and body are masked."""
        dummy_aq_key = "AQ." + "Ab8RN6TestKey1234567890abcdef"
        raw_key_url = f"https://generativelanguage.googleapis.com/v1beta/models?key={dummy_aq_key}"
        sanitized = sanitize_error_message(raw_key_url)
        self.assertNotIn("AQ.Ab8RN6", sanitized)
        self.assertIn("[REDACTED_API_KEY]", sanitized)

        dummy_aiza_key = "AIza" + "SyA1234567890123456789012345678901"
        raw_header = f"Error with header x-goog-api-key: {dummy_aiza_key}"
        sanitized_hdr = sanitize_error_message(raw_header)
        self.assertNotIn("AIzaSyA", sanitized_hdr)
        self.assertIn("[REDACTED_API_KEY]", sanitized_hdr)


class CeleryGeminiRetryHandlingTests(TestCase):
    """
    Tests Celery task retry scheduling for daily quota exhaustion vs transient errors.
    """

    def setUp(self):
        self.document = InvoiceDocument.objects.create(
            file=SimpleUploadedFile("test_invoice.pdf", b"%PDF-1.4 sample invoice content"),
            file_name="test_invoice.pdf",
            file_type="pdf",
            status=InvoiceDocument.ProcessingStatus.UPLOADED,
        )

    @patch("documents.services.invoice_processor.invoice_processor.process_document")
    def test_celery_task_daily_quota_deferred_retry(self, mock_process):
        """Daily quota exhaustion schedules deferred retry (e.g. 65785s or 3600s), NOT 5 seconds."""
        mock_process.return_value = {
            "success": False,
            "error": "Gemini daily API quota exhausted on 'gemini-3.5-flash-lite': 429 RESOURCE_EXHAUSTED",
            "is_daily_quota_exhausted": True,
            "retry_delay_seconds": 65785.0,
        }

        with patch.object(process_invoice_task, "retry", side_effect=Retry) as mock_retry:
            with self.assertRaises(Retry):
                process_invoice_task.apply(args=[self.document.id], retries=0, throw=True)

            # Deferred countdown respects provider retry delay (65785s)
            mock_retry.assert_called_once()
            _, kwargs = mock_retry.call_args
            self.assertEqual(kwargs.get("countdown"), 65785)

        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.FAILED)
        self.assertTrue(self.document.ai_raw_data.get("quota_exhausted"))
        self.assertEqual(self.document.ai_raw_data.get("deferred_retry_seconds"), 65785)
        self.assertIn("Gemini daily quota exhausted", self.document.last_processing_error)

    @patch("documents.services.invoice_processor.invoice_processor.process_document")
    def test_celery_task_daily_quota_default_conservative_delay(self, mock_process):
        """When provider gives no retry delay, use configurable conservative delay (default 3600s)."""
        mock_process.return_value = {
            "success": False,
            "error": "Gemini daily API quota exhausted: free tier daily requests exceeded",
            "is_daily_quota_exhausted": True,
            "retry_delay_seconds": None,
        }

        with patch.object(process_invoice_task, "retry", side_effect=Retry) as mock_retry:
            with self.assertRaises(Retry):
                process_invoice_task.apply(args=[self.document.id], retries=0, throw=True)

            mock_retry.assert_called_once()
            _, kwargs = mock_retry.call_args
            self.assertEqual(kwargs.get("countdown"), 3600)  # GEMINI_DAILY_QUOTA_RETRY_DELAY default

    @patch("documents.services.invoice_processor.invoice_processor.process_document")
    def test_celery_task_daily_quota_bounded_retry_limit(self, mock_process):
        """When daily quota retries reach GEMINI_DAILY_QUOTA_MAX_RETRIES (1), fail without further retry."""
        mock_process.return_value = {
            "success": False,
            "error": "Gemini daily API quota exhausted",
            "is_daily_quota_exhausted": True,
            "retry_delay_seconds": 65785.0,
        }

        with patch.object(process_invoice_task, "retry") as mock_retry:
            result = process_invoice_task.apply(args=[self.document.id], retries=1)

            # Retry was NOT called because retries (1) >= daily_max_retries (1)
            mock_retry.assert_not_called()
            self.assertFalse(result.result.get("success"))
            self.assertTrue(result.result.get("is_daily_quota_exhausted"))

        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.FAILED)
        self.assertIn("Gemini daily API quota exhausted", self.document.last_processing_error)

    @patch("documents.services.invoice_processor.invoice_processor.process_document")
    def test_celery_task_short_term_rate_limit_respects_provider_delay(self, mock_process):
        """Short-term rate limit respects provider retry delay if under 300s."""
        mock_process.return_value = {
            "success": False,
            "error": "Rate limit exceeded. Please retry in 15s.",
            "is_rate_limited": True,
            "retry_delay_seconds": 15.0,
        }

        with patch.object(process_invoice_task, "retry", side_effect=Retry) as mock_retry:
            with self.assertRaises(Retry):
                process_invoice_task.apply(args=[self.document.id], retries=0, throw=True)

            mock_retry.assert_called_once()
            _, kwargs = mock_retry.call_args
            self.assertEqual(kwargs.get("countdown"), 15)

    @patch("documents.services.invoice_processor.invoice_processor.process_document")
    def test_celery_task_503_exponential_backoff(self, mock_process):
        """Temporary 503 errors use exponential backoff (5s for attempt 0, 10s for attempt 1)."""
        mock_process.return_value = {
            "success": False,
            "error": "503 UNAVAILABLE: High demand",
            "is_503": True,
        }

        # Attempt 0: 5 * 2^0 = 5s
        with patch.object(process_invoice_task, "retry", side_effect=Retry) as mock_retry_0:
            with self.assertRaises(Retry):
                process_invoice_task.apply(args=[self.document.id], retries=0, throw=True)
            _, kwargs_0 = mock_retry_0.call_args
            self.assertEqual(kwargs_0.get("countdown"), 5)

        # Attempt 1: 5 * 2^1 = 10s
        with patch.object(process_invoice_task, "retry", side_effect=Retry) as mock_retry_1:
            with self.assertRaises(Retry):
                process_invoice_task.apply(args=[self.document.id], retries=1, throw=True)
            _, kwargs_1 = mock_retry_1.call_args
            self.assertEqual(kwargs_1.get("countdown"), 10)

    @patch("documents.services.invoice_processor.invoice_processor.process_document")
    def test_celery_task_exception_daily_quota_deferred_retry(self, mock_process):
        """When process_document raises GeminiDailyQuotaExhaustedError, Celery schedules deferred retry."""
        mock_process.side_effect = GeminiDailyQuotaExhaustedError(
            "Gemini daily API quota exhausted on 'gemini-3.5-flash-lite'",
            retry_delay_seconds=7200.0,
        )

        with patch.object(process_invoice_task, "retry", side_effect=Retry) as mock_retry:
            with self.assertRaises(Retry):
                process_invoice_task.apply(args=[self.document.id], retries=0, throw=True)

            mock_retry.assert_called_once()
            _, kwargs = mock_retry.call_args
            self.assertEqual(kwargs.get("countdown"), 7200)

        self.document.refresh_from_db()
        self.assertEqual(self.document.status, InvoiceDocument.ProcessingStatus.FAILED)
        self.assertTrue(self.document.ai_raw_data.get("quota_exhausted"))
