"""
Gemini AI Extraction Service.

Separate from the OCR service.
Consumes OCR output (raw text extracted from images or PDFs) and extracts structured
invoice data conforming to `InvoiceExtractionSchema` using the Google GenAI SDK.
Enforces the extraction rule: extracts fields exactly as printed without computing
or reconciling any financial totals or line item math.
"""

import os
import json
import time
import re
import logging
from pathlib import Path
from typing import Union, Dict, Any, Optional, Tuple

from dotenv import load_dotenv
from pydantic import ValidationError

from invoices.schemas import InvoiceExtractionSchema

from dataclasses import dataclass

logger = logging.getLogger(__name__)

# Preferred Gemini models in priority order
DEFAULT_GEMINI_MODELS = [
    "gemini-3.5-flash",
    "gemini-3.8-flash",
    "gemini-flash-latest",
]


# API endpoint resolution mapping for Google GenAI v1beta
GEMINI_MODEL_API_MAP = {
    "gemini-3.1-pro": "gemini-3.1-pro-preview",
    "gemini-3-flash": "gemini-3-flash-preview",
    "gemini-2-flash": "gemini-2.0-flash",
    "gemini-2-flash-lite": "gemini-2.0-flash-lite",
}


def compact_ocr_text(text: str) -> str:
    """
    Lightweight normalization to reduce input prompt tokens without losing invoice data:
    - Normalizes non-breaking spaces and zero-width characters
    - Collapses consecutive whitespace (excluding newlines)
    - Limits multiple consecutive blank lines to at most one
    """
    if not text:
        return ""
    cleaned = text.replace("\u00a0", " ").replace("\u200b", "").replace("\ufeff", "")
    lines = []
    for line in cleaned.splitlines():
        compact_line = re.sub(r"[ \t]+", " ", line).strip()
        lines.append(compact_line)
    compact_body = "\n".join(lines)
    compact_body = re.sub(r"\n{3,}", "\n\n", compact_body)
    return compact_body.strip()


def resolve_api_model_name(model_slug: str) -> str:
    """
    Resolves UI/platform model identifier to valid Google GenAI model endpoint name.
    """
    clean = (model_slug or "").strip().lower()
    return GEMINI_MODEL_API_MAP.get(clean, clean)


def get_runtime_gemini_models() -> list:
    """
    Returns prioritized list of candidate Gemini models, placing the platform
    configured model first, followed by remaining defaults.
    """
    try:
        from super_admin.models import PlatformSetting
        s = PlatformSetting.get_settings()
        cfg_model = (s.gemini_model or "").strip()
        if cfg_model:
            return [cfg_model] + [m for m in DEFAULT_GEMINI_MODELS if m != cfg_model]
    except Exception:
        pass
    return DEFAULT_GEMINI_MODELS


# Exponential backoff parameters between candidate models (in seconds)
DEFAULT_BACKOFF_BASE_SECONDS = 1.0
DEFAULT_BACKOFF_FACTOR = 2.0
DEFAULT_BACKOFF_MAX_SECONDS = 5.0


def sanitize_error_message(text: Union[str, Exception, None]) -> str:
    """
    Sanitize error messages to prevent exposure of API keys, bearer tokens,
    or sensitive query parameters.
    """
    if text is None:
        return ""
    s = str(text)
    # Mask API key query parameters e.g. ?key=XYZ or &key=XYZ
    s = re.sub(r"([?&]key=)[^&\s'\"]+", r"\1[REDACTED_API_KEY]", s, flags=re.IGNORECASE)
    # Mask headers like x-goog-api-key: XYZ
    s = re.sub(r"(x-goog-api-key[:=]\s*)[^\s,'\"]+", r"\1[REDACTED_API_KEY]", s, flags=re.IGNORECASE)
    # Mask generic api_key / apikey parameter values
    s = re.sub(r"(?i)api[_-]?key[:=]\s*['\"]?[a-zA-Z0-9_\-]{16,}['\"]?", "api_key=[REDACTED_API_KEY]", s)
    # Mask AQ... style Gemini keys (e.g. AQ.Ab8RN6...)
    s = re.sub(r"\bAQ\.[A-Za-z0-9_-]{20,}\b", "[REDACTED_API_KEY]", s)
    # Mask AIza... style Google API keys
    s = re.sub(r"\bAIza[0-9A-Za-z-_]{35}\b", "[REDACTED_API_KEY]", s)
    # Mask Bearer tokens
    s = re.sub(r"(Bearer\s+)[A-Za-z0-9_.-]{16,}", r"\1[REDACTED_TOKEN]", s, flags=re.IGNORECASE)
    return s


def parse_retry_delay(val: Any) -> Optional[float]:
    """
    Parse retry delay into seconds from duration strings ('65785s', '18h16m25s', '60'),
    numbers, or dictionaries.
    """
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return float(val) if val >= 0 else None
    if not isinstance(val, str):
        val = str(val)
    val = val.strip().lower()
    if not val:
        return None

    # Handle '65785s', '60.5s', etc.
    m_sec = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*s(?:ec(?:ond)?s?)?", val)
    if m_sec:
        try:
            return float(m_sec.group(1))
        except ValueError:
            pass

    # Handle compound duration: '18h16m25s', '1h30m', '45m', '2h'
    m_hms = re.findall(r"(\d+(?:\.\d+)?)\s*([hms])", val)
    if m_hms:
        total_seconds = 0.0
        for amount, unit in m_hms:
            num = float(amount)
            if unit == "h":
                total_seconds += num * 3600
            elif unit == "m":
                total_seconds += num * 60
            elif unit == "s":
                total_seconds += num
        return total_seconds

    # Plain digits e.g. "65785"
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", val):
        try:
            return float(val)
        except ValueError:
            pass

    # Check for ISO timestamp (e.g. 2026-10-16T12:00:00Z)
    m_iso = re.search(r"\b(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?)\b", val)
    if m_iso:
        try:
            from datetime import datetime, timezone
            dt = datetime.fromisoformat(m_iso.group(1).replace("Z", "+00:00"))
            now = datetime.now(timezone.utc)
            delta = (dt - now).total_seconds()
            if delta > 0:
                return delta
        except Exception:
            pass

    return None


@dataclass
class GeminiErrorInfo:
    """Normalized structured metadata extracted from a Gemini API failure."""
    status_code: Optional[int]
    status_display: str
    is_503: bool
    is_transient: bool
    is_daily_quota_exhausted: bool
    is_rate_limited: bool
    retry_delay_seconds: Optional[float]
    quota_metric: Optional[str]
    quota_id: Optional[str]
    sanitized_message: str


class GeminiAIServiceError(Exception):
    """Base exception raised when Gemini AI extraction fails."""
    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        status_display: Optional[str] = None,
        is_daily_quota_exhausted: bool = False,
        is_rate_limited: bool = False,
        is_503: bool = False,
        retry_delay_seconds: Optional[float] = None,
        quota_metric: Optional[str] = None,
        quota_id: Optional[str] = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.status_display = status_display
        self.is_daily_quota_exhausted = is_daily_quota_exhausted
        self.is_rate_limited = is_rate_limited
        self.is_503 = is_503
        self.retry_delay_seconds = retry_delay_seconds
        self.quota_metric = quota_metric
        self.quota_id = quota_id


class GeminiDailyQuotaExhaustedError(GeminiAIServiceError):
    """Raised when Google Gemini daily / free-tier request quota is exhausted (PerDay)."""
    def __init__(self, message: str, **kwargs):
        kwargs.setdefault("is_daily_quota_exhausted", True)
        kwargs.setdefault("status_code", 429)
        super().__init__(message, **kwargs)


class GeminiRateLimitError(GeminiAIServiceError):
    """Raised when Google Gemini short-term rate limit (PerMinute / burst) is exceeded."""
    def __init__(self, message: str, **kwargs):
        kwargs.setdefault("is_rate_limited", True)
        kwargs.setdefault("status_code", 429)
        super().__init__(message, **kwargs)


class GeminiTemporaryUnavailableError(GeminiAIServiceError):
    """Raised when Google Gemini service is temporarily unavailable (503 / high demand)."""
    def __init__(self, message: str, **kwargs):
        kwargs.setdefault("is_503", True)
        kwargs.setdefault("status_code", 503)
        super().__init__(message, **kwargs)


def classify_gemini_error(exc: Exception) -> GeminiErrorInfo:
    """
    Inspects structured RPC error details, status codes, messages, and retry metadata
    to classify Gemini API failures into daily quota exhaustion, short-term rate limits,
    or transient service unavailability.
    """
    code = getattr(exc, "code", None)
    if code is None:
        resp = getattr(exc, "response", None)
        if resp is not None:
            code = getattr(resp, "status_code", None)
    if code is None:
        status_code = getattr(exc, "status_code", None)
        if status_code is not None:
            code = status_code
    if code is None:
        m = re.search(r"\b(503|429|500|502|504|400|401|403|404)\b", str(exc))
        if m:
            try:
                code = int(m.group(1))
            except ValueError:
                pass

    raw_msg = getattr(exc, "message", None) or str(exc)
    sanitized_msg = sanitize_error_message(raw_msg)
    msg_upper = str(exc).upper()
    text_lower = str(exc).lower()

    status_name = getattr(exc, "status", None)
    if not status_name or not isinstance(status_name, str):
        if "UNAVAILABLE" in msg_upper:
            status_name = "UNAVAILABLE"
        elif "RESOURCE_EXHAUSTED" in msg_upper:
            status_name = "RESOURCE_EXHAUSTED"
        elif code == 503:
            status_name = "UNAVAILABLE"
        elif code == 429:
            status_name = "RESOURCE_EXHAUSTED"
        elif code == 500:
            status_name = "INTERNAL"
        elif code == 502:
            status_name = "BAD_GATEWAY"
        elif code == 504:
            status_name = "GATEWAY_TIMEOUT"
        elif code:
            status_name = f"HTTP_{code}"
        else:
            status_name = "UNKNOWN"

    if code and not str(status_name).startswith(str(code)):
        status_display = f"{code} {status_name}".strip()
    else:
        status_display = str(status_name or code or "ERROR").strip()

    # Inspect structured error details (google.rpc.QuotaFailure, RetryInfo, ErrorInfo)
    details = getattr(exc, "details", None)
    retry_delay_seconds = None
    quota_metric = None
    quota_id = None
    has_daily_metric = False
    has_minute_metric = False

    # Normalize details into a flat list of dict items
    items = []
    if isinstance(details, (list, tuple)):
        items = list(details)
    elif isinstance(details, dict):
        if "details" in details and isinstance(details["details"], (list, tuple)):
            items = list(details["details"])
        elif "error" in details and isinstance(details["error"], dict) and "details" in details["error"]:
            sub_details = details["error"]["details"]
            items = list(sub_details) if isinstance(sub_details, (list, tuple)) else [sub_details]
        else:
            items = [details]

    for item in items:
        if not isinstance(item, dict):
            continue
        type_url = str(item.get("@type", "")).lower()

        # 1. QuotaFailure
        if "quotafailure" in type_url or "violations" in item:
            violations = item.get("violations", [])
            if isinstance(violations, list):
                for v in violations:
                    if isinstance(v, dict):
                        qid = str(v.get("quotaId", "") or v.get("quota_id", ""))
                        qmetric = str(v.get("quotaMetric", "") or v.get("quota_metric", "") or v.get("quota_metric_name", ""))
                        desc = str(v.get("description", ""))
                        combined = f"{qid} {qmetric} {desc}".lower()
                        if any(k in combined for k in ("perday", "per_day", "daily", "requests_per_day", "day")):
                            has_daily_metric = True
                            quota_id = qid or quota_id
                            quota_metric = qmetric or quota_metric
                        elif any(k in combined for k in ("perminute", "per_minute", "rpm", "tpm", "minute")):
                            has_minute_metric = True
                            quota_id = qid or quota_id
                            quota_metric = qmetric or quota_metric

        # 2. RetryInfo
        if "retryinfo" in type_url or any(k.lower() == "retrydelay" for k in item.keys()):
            rd = item.get("retryDelay") or item.get("retry_delay")
            parsed = parse_retry_delay(rd)
            if parsed is not None:
                retry_delay_seconds = parsed

        # 3. ErrorInfo
        if "errorinfo" in type_url or "metadata" in item:
            meta = item.get("metadata", {})
            if isinstance(meta, dict):
                meta_str = " ".join(f"{k}:{v}" for k, v in meta.items()).lower()
                if any(k in meta_str for k in ("perday", "per_day", "daily", "day")):
                    has_daily_metric = True
                elif any(k in meta_str for k in ("perminute", "per_minute", "rpm")):
                    has_minute_metric = True

    # Check HTTP response header for retry-after if not found in details
    if retry_delay_seconds is None:
        resp = getattr(exc, "response", None)
        if resp is not None and hasattr(resp, "headers"):
            retry_header = resp.headers.get("Retry-After") or resp.headers.get("retry-after")
            if retry_header:
                retry_delay_seconds = parse_retry_delay(retry_header)

    # Check text message for retry delay (supports compound '18h16m25s', '65785s', etc.)
    if retry_delay_seconds is None:
        m_retry = re.search(
            r"(?:retry\s*(?:in|after|delay[:\s]*))\s*['\"]?((?:[0-9]+(?:\.[0-9]+)?\s*[hms]\s*)+|[0-9]+(?:\.[0-9]+)?)",
            str(exc),
            re.IGNORECASE,
        )
        if m_retry:
            retry_delay_seconds = parse_retry_delay(m_retry.group(1))

    # Check message text for daily quota indicators
    if any(k in text_lower for k in ("perday", "per_day", "generate_content_requests_per_day", "requests per day", "daily quota", "daily limit", "free_tier_requests")):
        has_daily_metric = True

    # Classification
    is_503 = (code == 503) or ("UNAVAILABLE" in msg_upper) or ("503" in msg_upper)

    # Daily quota vs Short-term rate limit:
    # A 429 is Daily Quota if:
    # 1. QuotaFailure/ErrorInfo or message explicitly mentions daily/per_day/free_tier_requests.
    # 2. Or retry delay is >= 300 seconds (5+ minutes, indicating daily/hourly reset rather than a 10s burst).
    is_daily_quota_exhausted = False
    is_rate_limited = False

    if code == 429 or "RESOURCE_EXHAUSTED" in msg_upper or "QUOTA" in msg_upper:
        if has_daily_metric or (retry_delay_seconds is not None and retry_delay_seconds >= 300):
            is_daily_quota_exhausted = True
        else:
            is_rate_limited = True

    # Transient determination:
    # Daily quota exhaustion is NOT transient (cannot simply switch candidate models or retry in 5s).
    # 503, short-term rate limits (without daily exhaustion), 500/502/504, and network timeouts ARE transient.
    if is_daily_quota_exhausted:
        is_transient = False
    elif is_503 or is_rate_limited or (code in (429, 500, 502, 504)):
        is_transient = True
    elif any(
        kw in msg_upper
        for kw in (
            "HIGH DEMAND",
            "SPIKES IN DEMAND",
            "TEMPORARILY UNAVAILABLE",
            "RATE LIMIT",
            "TIMEOUT",
            "CONNECTION",
            "RESET BY PEER",
        )
    ) or isinstance(exc, (ConnectionError, TimeoutError, IOError)):
        is_transient = True
    else:
        is_transient = False

    return GeminiErrorInfo(
        status_code=code,
        status_display=status_display,
        is_503=is_503,
        is_transient=is_transient,
        is_daily_quota_exhausted=is_daily_quota_exhausted,
        is_rate_limited=is_rate_limited,
        retry_delay_seconds=retry_delay_seconds,
        quota_metric=quota_metric,
        quota_id=quota_id,
        sanitized_message=sanitized_msg,
    )


def extract_gemini_error_details(exc: Exception) -> Tuple[Optional[int], str, bool, bool]:
    """
    Extract HTTP status code, display label, 503 indicator, and transient classification
    from Gemini API exceptions. Preserves 4-tuple signature for compatibility.
    """
    info = classify_gemini_error(exc)
    return info.status_code, info.status_display, info.is_503, info.is_transient


class GeminiAIService:
    """
    Service wrapper for Google Gemini AI.
    Converts unstructured OCR text into structured `InvoiceExtractionSchema`.
    """
    _instance: Optional["GeminiAIService"] = None
    _client = None

    backoff_base_seconds: float = DEFAULT_BACKOFF_BASE_SECONDS
    backoff_factor: float = DEFAULT_BACKOFF_FACTOR
    backoff_max_seconds: float = DEFAULT_BACKOFF_MAX_SECONDS

    def __new__(cls, api_key: Optional[str] = None):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._api_key = api_key
            cls._instance._client = None
            cls._instance.backoff_base_seconds = DEFAULT_BACKOFF_BASE_SECONDS
            cls._instance.backoff_factor = DEFAULT_BACKOFF_FACTOR
            cls._instance.backoff_max_seconds = DEFAULT_BACKOFF_MAX_SECONDS
        elif api_key and api_key != cls._instance._api_key:
            cls._instance._api_key = api_key
            cls._instance._client = None
        return cls._instance

    @property
    def api_key(self) -> str:
        """Resolve Gemini API key from explicit setting, Django settings, or .env."""
        if self._api_key:
            return self._api_key

        load_dotenv()
        key = os.getenv("GEMINI_API_KEY")

        if not key:
            try:
                from django.conf import settings
                key = getattr(settings, "GEMINI_API_KEY", None)
            except Exception:
                pass

        if not key:
            raise GeminiAIServiceError(
                "GEMINI_API_KEY not found. Please set GEMINI_API_KEY in your .env or Django settings."
            )
        self._api_key = key
        return key

    @property
    def client(self):
        """Lazy-load the Google GenAI SDK client with bounded connect/read timeouts."""
        if self._client is None:
            try:
                from google import genai
                from google.genai import types
                try:
                    from django.conf import settings
                    timeout_seconds = getattr(settings, "GEMINI_TIMEOUT_SECONDS", 45) if settings.configured else 45
                except Exception:
                    timeout_seconds = int(os.environ.get("GEMINI_TIMEOUT_SECONDS", 45))
                http_options = types.HttpOptions(timeout=int(timeout_seconds * 1000))
                self._client = genai.Client(api_key=self.api_key, http_options=http_options)
            except Exception as e:
                logger.error(f"Failed to initialize Google GenAI Client: {e}", exc_info=True)
                raise GeminiAIServiceError(f"Failed to initialize Google GenAI Client: {str(e)}") from e
        return self._client

    @client.setter
    def client(self, val):
        self._client = val

    @client.deleter
    def client(self):
        self._client = None

    def _generate_content_fast(self, model: str, api_model: str, contents: Any, config_kwargs: Dict[str, Any]):
        """
        Invoke generate_content with thinking_budget=0 when supported to avoid
        504 DEADLINE_EXCEEDED latency from reasoning tokens, falling back cleanly
        for models that reject thinking_config.
        """
        from google.genai import types

        if hasattr(types, "ThinkingConfig"):
            try:
                cfg = types.GenerateContentConfig(
                    thinking_config=types.ThinkingConfig(thinking_budget=0),
                    **config_kwargs,
                )
                return self.client.models.generate_content(
                    model=api_model,
                    contents=contents,
                    config=cfg,
                )
            except Exception as e_think:
                err_str = str(e_think).lower()
                if any(k in err_str for k in ("invalid argument", "not supported", "thinking", "400")):
                    logger.debug(
                        f"Model '{model}' does not support thinking_budget=0 ({e_think}). Retrying without thinking_config."
                    )
                    cfg = types.GenerateContentConfig(**config_kwargs)
                    return self.client.models.generate_content(
                        model=api_model,
                        contents=contents,
                        config=cfg,
                    )
                raise

        cfg = types.GenerateContentConfig(**config_kwargs)
        return self.client.models.generate_content(
            model=api_model,
            contents=contents,
            config=cfg,
        )

    def extract_from_ocr_text(
        self,
        ocr_text: str,
        model_name: Optional[str] = None,
    ) -> InvoiceExtractionSchema:
        """
        Extract structured invoice details from raw OCR text using Gemini.
        
        Args:
            ocr_text: Raw text string output from PaddleOCR or other OCR engines.
            model_name: Optional Gemini model name override (default 'gemini-3.5-flash').
            
        Returns:
            InvoiceExtractionSchema: Validated structured invoice schema.
        """
        if not ocr_text or not ocr_text.strip():
            raise ValueError("OCR text is empty. Cannot perform AI extraction.")

        # Controlled mock AI extraction for synthetic load and concurrency testing
        if (
            "### SYNTHETIC LOAD TEST INVOICE ###" in ocr_text
            or os.getenv("MOCK_AI_EXTRACTION", "").lower() in ("true", "1", "yes")
        ):
            from .mock_ai_extractor import extract_mock_invoice_schema
            return extract_mock_invoice_schema(ocr_text)

        from google.genai import types
        import random

        compacted_ocr = compact_ocr_text(ocr_text)
        prompt = (
            f"{InvoiceExtractionSchema.get_system_prompt()}\n\n"
            f"--- START RAW OCR TEXT ---\n"
            f"{compacted_ocr}\n"
            f"--- END RAW OCR TEXT ---\n\n"
            f"Extract all invoice data directly as stated into the schema format."
        )

        models_to_try = [model_name] if model_name else get_runtime_gemini_models()
        last_error = None
        last_error_info = None
        total_models = len(models_to_try)

        for idx, model in enumerate(models_to_try):
            api_model = resolve_api_model_name(model)
            t_call_start = time.time()
            try:
                logger.info(
                    f"Invoking Gemini AI model '{model}' (API target '{api_model}') for invoice extraction (candidate {idx + 1}/{total_models})..."
                )
                config_kwargs = {
                    "response_mime_type": "application/json",
                    "response_schema": InvoiceExtractionSchema,
                    "temperature": 0.1,
                }

                # Optimize latency: disable thinking reasoning tokens if supported by the model
                response = self._generate_content_fast(model, api_model, prompt, config_kwargs)

                call_duration = round(time.time() - t_call_start, 2)
                response_text = response.text
                if not response_text:
                    raise GeminiAIServiceError(f"Model '{model}' returned empty response.")

                # Parse and validate with Pydantic
                extracted = InvoiceExtractionSchema.model_validate_json(response_text)
                extracted.raw_ocr_text = ocr_text
                logger.info(
                    f"Successfully extracted invoice #{extracted.invoice_number} with model '{model}' in {call_duration}s."
                )
                return extracted

            except Exception as e:
                last_error = e
                error_info = classify_gemini_error(e)
                last_error_info = error_info
                safe_error_msg = error_info.sanitized_message

                # Permanent authentication or credential error: fail immediately
                if error_info.status_code in (401, 403) or "API_KEY" in str(e).upper() or "UNAUTHENTICATED" in str(e).upper():
                    logger.error(
                        f"Permanent credential or permission error ({error_info.status_display}): {safe_error_msg}. Aborting candidate fallback chain."
                    )
                    raise GeminiAIServiceError(
                        f"Permanent credentials error ({error_info.status_display}): {safe_error_msg}",
                        status_code=error_info.status_code,
                        status_display=error_info.status_display,
                    ) from e

                # DAILY QUOTA EXHAUSTION: Stop fallback chain immediately!
                if error_info.is_daily_quota_exhausted:
                    logger.error(
                        f"Gemini daily quota exhausted on model '{model}' ({error_info.status_display}): {safe_error_msg}. "
                        f"Aborting candidate fallback chain to prevent redundant requests."
                    )
                    raise GeminiDailyQuotaExhaustedError(
                        f"Gemini daily API quota exhausted on '{model}' ({error_info.status_display}): {safe_error_msg}",
                        status_code=error_info.status_code,
                        status_display=error_info.status_display,
                        retry_delay_seconds=error_info.retry_delay_seconds,
                        quota_metric=error_info.quota_metric,
                        quota_id=error_info.quota_id,
                    ) from e

                has_next_candidate = (idx + 1 < total_models)
                if has_next_candidate:
                    next_model = models_to_try[idx + 1]
                    if error_info.is_transient:
                        delay = min(
                            self.backoff_base_seconds * (self.backoff_factor ** idx),
                            self.backoff_max_seconds,
                        )
                        if getattr(self, "enable_jitter", False):
                            delay += round(random.uniform(0.05, 0.25), 2)
                        logger.warning(
                            f"Gemini model '{model}' failed with HTTP {error_info.status_display}: {safe_error_msg}. "
                            f"Backing off for {delay:.1f}s before attempting next candidate '{next_model}' "
                            f"(attempt {idx + 2}/{total_models})..."
                        )
                        if delay > 0:
                            time.sleep(delay)
                    else:
                        logger.warning(
                            f"Gemini model '{model}' failed with status {error_info.status_display}: {safe_error_msg}. "
                            f"Attempting next candidate '{next_model}' "
                            f"(attempt {idx + 2}/{total_models})..."
                        )
                else:
                    logger.error(
                        f"Gemini candidate '{model}' failed with HTTP {error_info.status_display}: {safe_error_msg}. "
                        f"All {total_models} configured candidate models exhausted."
                    )

        safe_last_error = sanitize_error_message(str(last_error))
        fail_msg = f"All Gemini models failed. Last error: {safe_last_error}"

        if last_error_info and last_error_info.is_503:
            raise GeminiTemporaryUnavailableError(
                fail_msg,
                status_code=last_error_info.status_code,
                status_display=last_error_info.status_display,
                retry_delay_seconds=last_error_info.retry_delay_seconds,
            ) from last_error
        elif last_error_info and last_error_info.is_rate_limited:
            raise GeminiRateLimitError(
                fail_msg,
                status_code=last_error_info.status_code,
                status_display=last_error_info.status_display,
                retry_delay_seconds=last_error_info.retry_delay_seconds,
                quota_metric=last_error_info.quota_metric,
                quota_id=last_error_info.quota_id,
            ) from last_error
        else:
            raise GeminiAIServiceError(
                fail_msg,
                status_code=last_error_info.status_code if last_error_info else None,
                status_display=last_error_info.status_display if last_error_info else None,
                retry_delay_seconds=last_error_info.retry_delay_seconds if last_error_info else None,
            ) from last_error

    def extract_text_with_vision(
        self,
        file_path: Union[str, Path],
        model_name: Optional[str] = None,
    ) -> Tuple[str, int]:
        """
        Extract raw text from a scanned PDF or image using Gemini multimodal vision.
        Used as a lightweight serverless fallback when PaddleOCR is unavailable (e.g., on Vercel).

        Returns:
            Tuple[str, int]: (extracted_text, page_count)
        """
        path_str = str(file_path)
        if not os.path.exists(path_str):
            raise FileNotFoundError(f"File not found for Gemini Vision OCR: {path_str}")

        if os.getenv("MOCK_AI_EXTRACTION", "").lower() in ("true", "1", "yes"):
            return "MOCK GEMINI VISION OCR TEXT", 1

        from google.genai import types

        ext = os.path.splitext(path_str)[1].lower()
        page_count = 1
        file_bytes: bytes

        if ext == ".pdf":
            mime_type = "application/pdf"
            try:
                from pypdf import PdfReader, PdfWriter
                from django.conf import settings
                import io

                max_pages = getattr(settings, "INVOICE_MAX_OCR_PAGES", 5) if settings.configured else 5
                reader = PdfReader(path_str)
                page_count = min(len(reader.pages), max_pages) if reader.pages else 1
                if len(reader.pages) > max_pages:
                    writer = PdfWriter()
                    for p in reader.pages[:max_pages]:
                        writer.add_page(p)
                    buf = io.BytesIO()
                    writer.write(buf)
                    file_bytes = buf.getvalue()
                else:
                    with open(path_str, "rb") as f:
                        file_bytes = f.read()
            except Exception:
                with open(path_str, "rb") as f:
                    file_bytes = f.read()
        elif ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"):
            # Downscale oversized scans/photos and compress cleanly to cut Vision OCR latency
            try:
                from PIL import Image
                import io

                with open(path_str, "rb") as f:
                    raw_bytes = f.read()

                if ext in (".bmp", ".tif", ".tiff") or len(raw_bytes) > 400_000:
                    with Image.open(io.BytesIO(raw_bytes)) as img:
                        max_dim = 1600
                        if max(img.size) > max_dim:
                            img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
                        buf = io.BytesIO()
                        img.convert("RGB").save(buf, format="JPEG", quality=85, optimize=True)
                        file_bytes = buf.getvalue()
                    mime_type = "image/jpeg"
                else:
                    file_bytes = raw_bytes
                    mime_type = {
                        ".png": "image/png",
                        ".jpg": "image/jpeg",
                        ".jpeg": "image/jpeg",
                        ".webp": "image/webp",
                    }[ext]
            except Exception:
                with open(path_str, "rb") as f:
                    file_bytes = f.read()
                mime_type = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png"
        else:
            from PIL import Image
            import io

            with Image.open(path_str) as img:
                max_dim = 1600
                if max(img.size) > max_dim:
                    img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                img.convert("RGB").save(buf, format="JPEG", quality=85, optimize=True)
                file_bytes = buf.getvalue()
            mime_type = "image/jpeg"

        prompt = (
            "Perform exact OCR transcription on this document/invoice. "
            "Transcribe every visible word, number, currency, date, line item, table row, and total "
            "accurately with line breaks. Output plain transcribed text only, without markdown fences."
        )
        part = types.Part.from_bytes(data=file_bytes, mime_type=mime_type)
        base_models = [model_name] if model_name else list(get_runtime_gemini_models())
        if not model_name:
            for fallback_m in ("gemini-2.5-flash", "gemini-2.0-flash"):
                if fallback_m not in base_models:
                    base_models.append(fallback_m)
        models_to_try = base_models
        last_error = None

        for model in models_to_try:
            api_model = resolve_api_model_name(model)
            try:
                logger.info(f"Running Gemini Vision OCR fallback with model '{model}' ({mime_type})...")
                response = self._generate_content_fast(
                    model,
                    api_model,
                    [part, prompt],
                    {"temperature": 0.0},
                )
                text = (response.text or "").strip()
                if text:
                    return text, page_count
            except Exception as exc:
                last_error = exc
                error_info = classify_gemini_error(exc)
                logger.warning(f"Gemini Vision OCR failed on '{model}' ({error_info.status_display}): {error_info.sanitized_message}")
                if error_info.is_daily_quota_exhausted:
                    raise GeminiDailyQuotaExhaustedError(
                        f"Gemini daily quota exhausted during Vision OCR: {error_info.sanitized_message}",
                        status_code=error_info.status_code,
                        status_display=error_info.status_display,
                        retry_delay_seconds=error_info.retry_delay_seconds,
                    ) from exc

        raise GeminiAIServiceError(f"Gemini Vision OCR failed across all candidate models: {sanitize_error_message(last_error)}")

    def process_document_ai_extraction(
        self,
        document: Any,
        model_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Process an InvoiceDocument by running Gemini AI extraction on its OCR text,
        then storing structured key-value data in document.ai_raw_data.

        Args:
            document: InvoiceDocument instance or integer ID.
            model_name: Optional model override.

        Returns:
            Dict[str, Any]: Extraction summary with validated schema data.
        """
        from django.utils import timezone
        # pyrefly: ignore [missing-import]
        from ..models import InvoiceDocument

        if isinstance(document, int):
            document = InvoiceDocument.objects.get(pk=document)

        # Ensure OCR text exists; if not, invoke OCR service first
        if not document.ocr_extracted_text or not document.ocr_extracted_text.strip():
            # pyrefly: ignore [missing-import]
            from .ocr_service import process_document_ocr
            logger.info(f"Document #{document.id} missing OCR text. Triggering OCR first...")
            ocr_res = process_document_ocr(document)
            if not ocr_res.get("success"):
                raise GeminiAIServiceError(f"OCR failed for document #{document.id}: {ocr_res.get('error')}")
            document.refresh_from_db()

        try:
            document.status = InvoiceDocument.ProcessingStatus.PROCESSING
            document.save(update_fields=["status"])

            extracted_schema = self.extract_from_ocr_text(
                document.ocr_extracted_text,
                model_name=model_name,
            )

            # Persist structured AI result into document.ai_raw_data
            active_models = get_runtime_gemini_models()
            current_active_model = active_models[0] if active_models else DEFAULT_GEMINI_MODELS[0]
            existing_meta = document.ai_raw_data or {}
            existing_meta["extracted_invoice"] = extracted_schema.to_dict()
            existing_meta["ai_provider"] = "google_gemini"
            existing_meta["ai_model"] = model_name or current_active_model

            document.ai_raw_data = existing_meta
            document.status = InvoiceDocument.ProcessingStatus.COMPLETED
            document.processed_at = timezone.now()
            document.save(update_fields=["ai_raw_data", "status", "processed_at"])

            return {
                "success": True,
                "document_id": document.id,
                "invoice_number": extracted_schema.invoice_number,
                "vendor_name": extracted_schema.vendor.name if extracted_schema.vendor else None,
                "customer_name": extracted_schema.customer.name if extracted_schema.customer else None,
                "line_items_count": len(extracted_schema.line_items),
                "total_amount": extracted_schema.financials.total_amount if extracted_schema.financials else None,
                "extracted_data": extracted_schema.to_dict(),
            }

        except Exception as exc:
            safe_exc_str = sanitize_error_message(str(exc))
            logger.error(f"AI extraction failed for document #{document.id}: {safe_exc_str}", exc_info=True)
            document.status = InvoiceDocument.ProcessingStatus.FAILED
            existing_meta = document.ai_raw_data or {}
            existing_meta["ai_extraction_error"] = safe_exc_str
            if getattr(exc, "is_daily_quota_exhausted", False):
                existing_meta["quota_exhausted"] = True
            document.ai_raw_data = existing_meta
            document.save(update_fields=["status", "ai_raw_data"])

            return {
                "success": False,
                "document_id": document.id,
                "error": safe_exc_str,
                "is_daily_quota_exhausted": getattr(exc, "is_daily_quota_exhausted", False),
                "is_rate_limited": getattr(exc, "is_rate_limited", False),
                "is_503": getattr(exc, "is_503", False),
                "retry_delay_seconds": getattr(exc, "retry_delay_seconds", None),
                "exception": exc,
            }


# Singleton service instance
gemini_ai_service = GeminiAIService()


def extract_invoice_from_ocr_text(
    ocr_text: str,
    api_key: Optional[str] = None,
    model_name: Optional[str] = None,
) -> InvoiceExtractionSchema:
    """
    Convenience function to extract structured invoice data from OCR text.

    Args:
        ocr_text: Extracted OCR text string.
        api_key: Optional explicit Gemini API key.
        model_name: Optional Gemini model name.

    Returns:
        InvoiceExtractionSchema
    """
    service = GeminiAIService(api_key=api_key) if api_key else gemini_ai_service
    return service.extract_from_ocr_text(ocr_text, model_name=model_name)
