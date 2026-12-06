import datetime
import logging
from typing import Optional, Dict, Any

from celery import shared_task
from celery.exceptions import Retry
from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction, DatabaseError
from django.db.models import Q
from django.utils import timezone

from companies.models import Company
from documents.models import InvoiceDocument
from documents.services.invoice_processor import invoice_processor
from documents.services.ai_service import (
    GeminiAIServiceError,
    GeminiDailyQuotaExhaustedError,
    GeminiRateLimitError,
    GeminiTemporaryUnavailableError,
    classify_gemini_error,
    sanitize_error_message,
)

logger = logging.getLogger(__name__)

# Temporary/transient error classes for controlled retry
TRANSIENT_ERRORS = (
    GeminiAIServiceError,
    ConnectionError,
    TimeoutError,
    IOError,
)


def _handle_invoice_processing_failure(
    task_instance,
    document: InvoiceDocument,
    error_msg: str,
    exc: Optional[Exception] = None,
    task_id: str = "sync",
    max_retries: int = 3,
    pipeline_result: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Unified failure and retry scheduler for invoice processing.
    Distinguishes daily quota exhaustion from short-term rate limits and transient 503s:
      - Daily quota exhaustion: bounded retries (GEMINI_DAILY_QUOTA_MAX_RETRIES, default 1)
        with long deferred countdown (provider delay >= 300s or GEMINI_DAILY_QUOTA_RETRY_DELAY, default 3600s).
      - Short-term rate limits: bounded retries with provider delay or capped exponential backoff.
      - 503 / network errors: bounded retries with exponential backoff.
      - Permanent errors: mark FAILED immediately without retry.
    """
    safe_error_msg = sanitize_error_message(error_msg)
    p_res = pipeline_result or {}

    # Extract structured error information from exception or result dict
    is_daily_quota = (
        p_res.get("is_daily_quota_exhausted", False)
        or getattr(exc, "is_daily_quota_exhausted", False)
    )
    is_rate_limited = (
        p_res.get("is_rate_limited", False)
        or getattr(exc, "is_rate_limited", False)
    )
    is_503 = (
        p_res.get("is_503", False)
        or getattr(exc, "is_503", False)
    )
    provider_retry_delay = (
        p_res.get("retry_delay_seconds")
        or getattr(exc, "retry_delay_seconds", None)
    )

    # Fallback to error classification if not set explicitly on exc or pipeline_result
    if not is_daily_quota and not is_rate_limited and not is_503:
        classified = classify_gemini_error(exc if exc is not None else Exception(error_msg))
        is_daily_quota = classified.is_daily_quota_exhausted
        is_rate_limited = classified.is_rate_limited
        is_503 = classified.is_503
        if provider_retry_delay is None:
            provider_retry_delay = classified.retry_delay_seconds

    # General transient check
    msg_lower = str(safe_error_msg).lower()
    is_transient = (
        is_daily_quota
        or is_rate_limited
        or is_503
        or any(kw in msg_lower for kw in ("timeout", "connection", "rate limit", "503", "quota", "temporarily unavailable"))
        or isinstance(exc, (ConnectionError, TimeoutError, IOError))
    )

    current_retries = task_instance.request.retries

    # 1. DAILY QUOTA EXHAUSTION HANDLING
    if is_daily_quota:
        daily_max_retries = int(getattr(settings, "GEMINI_DAILY_QUOTA_MAX_RETRIES", 1))
        if current_retries < daily_max_retries:
            min_delay = 300
            max_delay = int(getattr(settings, "GEMINI_DAILY_QUOTA_MAX_DELAY", 86400))
            if provider_retry_delay is not None and provider_retry_delay >= min_delay:
                retry_countdown = int(min(provider_retry_delay, max_delay))
            else:
                cfg_delay = int(getattr(settings, "GEMINI_DAILY_QUOTA_RETRY_DELAY", 3600))
                retry_countdown = min(max(cfg_delay, min_delay), max_delay)

            logger.warning(
                f"[Celery Task {task_id}] Gemini daily quota exhausted for doc #{document.id}. "
                f"Scheduling deferred retry attempt {current_retries + 1}/{daily_max_retries} in {retry_countdown}s ({retry_countdown // 60}m)."
            )
            document.refresh_from_db()
            document.status = InvoiceDocument.ProcessingStatus.FAILED
            document.last_processed_at = timezone.now()
            document.last_processing_error = (
                f"Gemini daily quota exhausted. Retrying in {retry_countdown // 60} minutes: {safe_error_msg}"
            )
            raw_data = document.ai_raw_data or {}
            raw_data["quota_exhausted"] = True
            raw_data["deferred_retry_seconds"] = retry_countdown
            document.ai_raw_data = raw_data
            document.save(update_fields=["status", "last_processed_at", "last_processing_error", "ai_raw_data"])
            raise task_instance.retry(exc=exc, countdown=retry_countdown)

        # Daily quota retries exceeded
        logger.error(
            f"[Celery Task {task_id}] Gemini daily quota exhausted and retry limit ({daily_max_retries}) reached for doc #{document.id}."
        )
        document.refresh_from_db()
        document.status = InvoiceDocument.ProcessingStatus.FAILED
        document.last_processed_at = timezone.now()
        document.last_processing_error = f"Processing deferred / failed: Gemini daily API quota exhausted. {safe_error_msg}"
        raw_data = document.ai_raw_data or {}
        raw_data["quota_exhausted"] = True
        raw_data["pipeline_error"] = document.last_processing_error
        document.ai_raw_data = raw_data
        document.save(update_fields=["status", "last_processed_at", "last_processing_error", "ai_raw_data"])
        return {
            "success": False,
            "document_id": document.id,
            "error": document.last_processing_error,
            "is_daily_quota_exhausted": True,
        }

    # 2. SHORT-TERM RATE LIMITING / 503 / TRANSIENT ERROR HANDLING
    if is_transient and current_retries < max_retries:
        if is_rate_limited and provider_retry_delay is not None and 0 < provider_retry_delay < 300:
            max_rl = int(getattr(settings, "GEMINI_RATE_LIMIT_MAX_DELAY", 60))
            retry_countdown = int(min(provider_retry_delay, max_rl))
        else:
            max_rl = int(getattr(settings, "GEMINI_RATE_LIMIT_MAX_DELAY", 60))
            calculated = task_instance.default_retry_delay * (2 ** current_retries)
            retry_countdown = int(min(calculated, max_rl))

        logger.warning(
            f"[Celery Task {task_id}] Transient error on doc #{document.id} (attempt {current_retries + 1}/{max_retries}). "
            f"Retrying in {retry_countdown}s: {safe_error_msg}"
        )
        document.refresh_from_db()
        document.last_processing_error = str(safe_error_msg)
        document.last_processed_at = timezone.now()
        document.save(update_fields=["last_processing_error", "last_processed_at"])
        raise task_instance.retry(exc=exc, countdown=retry_countdown)

    # 3. PERMANENT FAILURE OR RETRY LIMIT EXHAUSTED
    logger.error(
        f"[Celery Task {task_id}] Processing failed for doc #{document.id}: {safe_error_msg}"
    )
    document.refresh_from_db()
    document.status = InvoiceDocument.ProcessingStatus.FAILED
    document.last_processed_at = timezone.now()
    final_error = (
        f"Processing failed after {max_retries} attempts: {safe_error_msg}"
        if is_transient
        else str(safe_error_msg)
    )
    document.last_processing_error = final_error
    raw_data = document.ai_raw_data or {}
    raw_data["pipeline_error"] = final_error
    document.ai_raw_data = raw_data
    document.save(update_fields=["status", "last_processed_at", "last_processing_error", "ai_raw_data"])

    return {
        "success": False,
        "document_id": document.id,
        "error": final_error,
    }


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=5,
    name="documents.tasks.process_invoice_task",
    ignore_result=True,  # Document state and results are stored directly in PostgreSQL
)
def process_invoice_task(
    self,
    document_id: int,
    company_id: Optional[int] = None,
    user_id: Optional[int] = None,
    model_name: Optional[str] = None,
    force_reprocess_ocr: bool = False,
    from_scheduler: bool = False,
    force_retry: bool = False,
) -> Dict[str, Any]:
    """
    Celery background task for asynchronous invoice processing:
      OCR -> Gemini AI -> Validation -> Database Persistence.

    Adheres strictly to task safety:
      - Validates document exists
      - Validates company tenancy/ownership
      - Prevents duplicate active or already completed processing
      - Controlled retries with backoff for transient failures (e.g. Gemini, network)
      - Permanent/validation errors fail safely without endless retry
      - Does not expose Python tracebacks to users
      - Records processing attempts, timestamps, and safe errors
    """
    task_id = self.request.id or "sync"
    max_retries = getattr(settings, "INVOICE_MAX_RETRIES", self.max_retries)
    timeout_seconds = getattr(settings, "INVOICE_PROCESSING_TIMEOUT", 600)
    now = timezone.now()
    stale_cutoff = now - datetime.timedelta(seconds=timeout_seconds)

    logger.info(
        f"[Celery Task {task_id}] Task started: Processing document #{document_id} (attempt {self.request.retries + 1})"
    )

    # 1. Atomic claim & validation under exclusive row lock
    with transaction.atomic():
        try:
            document = (
                InvoiceDocument.objects.select_for_update()
                .get(pk=document_id)
            )
        except InvoiceDocument.DoesNotExist:
            logger.error(f"[Celery Task {task_id}] Document #{document_id} does not exist.")
            return {"success": False, "error": "Document not found.", "document_id": document_id}

        # 2. Company tenancy / isolation verification
        User = get_user_model()
        user = User.objects.filter(pk=user_id).first() if user_id else document.uploaded_by
        company = Company.objects.filter(pk=company_id).first() if company_id else None
        if not company and user and getattr(user, "company", None):
            company = user.company

        if company and document.uploaded_by and document.uploaded_by.company_id:
            if document.uploaded_by.company_id != company.id:
                logger.warning(
                    f"[Celery Task {task_id}] Security mismatch: Document #{document.id} uploader company {document.uploaded_by.company_id} != requested company {company.id}"
                )
                return {"success": False, "error": "Access denied: company mismatch.", "document_id": document_id}

        # 3. Status checks: prevent duplicate processing or already completed document
        if document.status == InvoiceDocument.ProcessingStatus.COMPLETED and document.invoice_id and not force_retry:
            logger.info(
                f"[Celery Task {task_id}] Document #{document_id} is already COMPLETED (Invoice #{document.invoice_id}). Skipping."
            )
            return {
                "success": True,
                "document_id": document.id,
                "invoice_id": document.invoice_id,
                "already_completed": True,
            }

        # 4. Duplicate-execution & stale/inconsistent recovery policy
        # A document is ONLY actively processing if:
        # - status == PROCESSING
        # - processing_started_at is NOT None
        # - processing_started_at >= stale_cutoff (recent/valid, within timeout window)
        # - self.request.retries == 0 (not our own Celery retry)
        # - not force_retry
        # - not from_scheduler
        if (
            document.status == InvoiceDocument.ProcessingStatus.PROCESSING
            and document.processing_started_at is not None
            and document.processing_started_at >= stale_cutoff
            and self.request.retries == 0
            and not force_retry
            and not from_scheduler
        ):
            logger.warning(
                f"[Celery Task {task_id}] Document #{document_id} is actively being processed (started at {document.processing_started_at}). Skipping duplicate execution."
            )
            return {
                "success": False,
                "document_id": document.id,
                "error": "Document is already being processed.",
                "already_processing": True,
            }

        # Check if an expired/stale document has already exhausted retry attempts
        if (
            document.status == InvoiceDocument.ProcessingStatus.PROCESSING
            and document.processing_started_at is not None
            and document.processing_started_at < stale_cutoff
            and (document.processing_attempts or 0) >= max_retries
            and not force_retry
            and self.request.retries == 0
        ):
            logger.warning(
                f"[Celery Task {task_id}] Stale document #{document_id} has exceeded maximum retry attempts ({document.processing_attempts}/{max_retries}). Marking FAILED."
            )
            document.status = InvoiceDocument.ProcessingStatus.FAILED
            document.last_processed_at = now
            document.last_processing_error = f"Processing timed out after {timeout_seconds}s and reached maximum retry limit ({max_retries})."
            raw_data = document.ai_raw_data or {}
            raw_data["pipeline_error"] = document.last_processing_error
            document.ai_raw_data = raw_data
            document.save(update_fields=["status", "last_processed_at", "last_processing_error", "ai_raw_data"])
            return {
                "success": False,
                "document_id": document.id,
                "error": document.last_processing_error,
            }

        # 5. Atomically acquire processing claim:
        # - Sets status = PROCESSING
        # - Sets processing_started_at = now
        # - Increments processing_attempts (unless already incremented by from_scheduler reservation)
        # - Persists changes before expensive OCR/Gemini processing starts
        document.status = InvoiceDocument.ProcessingStatus.PROCESSING
        document.processing_started_at = now
        if not from_scheduler:
            document.processing_attempts = (document.processing_attempts or 0) + 1
        raw_data = document.ai_raw_data or {}
        raw_data["task_id"] = task_id
        raw_data["current_stage"] = "PROCESSING"
        document.ai_raw_data = raw_data
        document.save(update_fields=["status", "processing_started_at", "processing_attempts", "ai_raw_data"])
        logger.info(f"[Celery Task {task_id}] Processing claim acquired for document #{document_id} (attempts: {document.processing_attempts}).")

    try:
        # Call the existing invoice processor pipeline
        pipeline_result = invoice_processor.process_document(
            document=document,
            company=company,
            user=user,
            model_name=model_name,
            force_reprocess_ocr=force_reprocess_ocr,
        )

        if not pipeline_result.get("success"):
            error_msg = pipeline_result.get("error", "Invoice processing pipeline encountered an error.")
            exc = pipeline_result.get("exception")
            return _handle_invoice_processing_failure(
                task_instance=self,
                document=document,
                error_msg=error_msg,
                exc=exc,
                task_id=task_id,
                max_retries=max_retries,
                pipeline_result=pipeline_result,
            )

        # Success!
        invoice_info = pipeline_result.get("invoice", {})
        invoice_id = invoice_info.get("id") or getattr(document, "invoice_id", None)
        logger.info(
            f"[Celery Task {task_id}] Processing completed for document #{document_id}. Created/linked Invoice #{invoice_id}."
        )

        document.refresh_from_db()
        document.status = InvoiceDocument.ProcessingStatus.COMPLETED
        document.processed_at = timezone.now()
        document.last_processed_at = timezone.now()
        document.last_processing_error = ""
        document.save(update_fields=["status", "processed_at", "last_processed_at", "last_processing_error"])

        return {
            "success": True,
            "document_id": document.id,
            "invoice_id": invoice_id,
        }

    except Retry:
        raise

    except TRANSIENT_ERRORS as exc:
        return _handle_invoice_processing_failure(
            task_instance=self,
            document=document,
            error_msg=str(exc),
            exc=exc,
            task_id=task_id,
            max_retries=max_retries,
        )

    except Exception as exc:
        return _handle_invoice_processing_failure(
            task_instance=self,
            document=document,
            error_msg=str(exc),
            exc=exc,
            task_id=task_id,
            max_retries=max_retries,
        )



@shared_task(name="documents.tasks.process_pending_invoices", ignore_result=True)
def process_pending_invoices(max_batch_size: int = 50) -> Dict[str, Any]:
    """
    Scheduled Celery Beat task:
      1. Recovers stale PROCESSING documents (hung/interrupted workers).
      2. Finds eligible UPLOADED documents awaiting processing.
      3. Multi-worker safe: uses atomic database transaction & row locking to prevent duplicates.
      4. Dispatches background invoice processing tasks safely scoped to each company.
      5. Logs batch metrics without leaking credentials or invoice contents.
    """
    auto_enabled = getattr(settings, "INVOICE_AUTO_PROCESS_ENABLED", True)
    if not auto_enabled:
        logger.info("[Celery Beat] Scheduled invoice processing is disabled via INVOICE_AUTO_PROCESS_ENABLED.")
        return {"queued": 0, "stale_recovered": 0, "stale_failed": 0, "enabled": False}

    logger.info("[Celery Beat] Starting scheduled invoice processing cycle...")
    max_retries = getattr(settings, "INVOICE_MAX_RETRIES", 3)
    timeout_seconds = getattr(settings, "INVOICE_PROCESSING_TIMEOUT", 600)
    now = timezone.now()
    stale_cutoff = now - datetime.timedelta(seconds=timeout_seconds)

    # 1. Recover stale or inconsistent PROCESSING documents
    stale_recovered = 0
    stale_failed = 0
    with transaction.atomic():
        try:
            stale_candidates = list(
                InvoiceDocument.objects.select_for_update(skip_locked=True)
                .filter(status=InvoiceDocument.ProcessingStatus.PROCESSING)
                .filter(
                    Q(processing_started_at__lt=stale_cutoff) | Q(processing_started_at__isnull=True)
                )
            )
        except (DatabaseError, Exception):
            stale_candidates = list(
                InvoiceDocument.objects.select_for_update()
                .filter(status=InvoiceDocument.ProcessingStatus.PROCESSING)
                .filter(
                    Q(processing_started_at__lt=stale_cutoff) | Q(processing_started_at__isnull=True)
                )
            )

        for doc in stale_candidates:
            if doc.status != InvoiceDocument.ProcessingStatus.PROCESSING:
                continue
            if doc.processing_started_at and doc.processing_started_at >= stale_cutoff:
                continue

            attempts = doc.processing_attempts or 0
            if attempts >= max_retries:
                doc.status = InvoiceDocument.ProcessingStatus.FAILED
                doc.last_processing_error = (
                    f"Processing timed out after {timeout_seconds}s and reached maximum retry limit ({max_retries})."
                    if doc.processing_started_at
                    else f"Processing reached maximum retry limit ({max_retries}) with inconsistent processing state."
                )
                doc.last_processed_at = now
                raw_data = doc.ai_raw_data or {}
                raw_data["pipeline_error"] = doc.last_processing_error
                doc.ai_raw_data = raw_data
                doc.save(update_fields=["status", "last_processing_error", "last_processed_at", "ai_raw_data"])
                stale_failed += 1
                logger.warning(
                    f"[Celery Beat] Stale/inconsistent document #{doc.id} reached max retries ({attempts}/{max_retries}). Marked FAILED."
                )
            else:
                doc.status = InvoiceDocument.ProcessingStatus.UPLOADED
                doc.last_processing_error = (
                    f"Previous processing attempt timed out after {timeout_seconds}s. Scheduled for retry."
                    if doc.processing_started_at
                    else "Recovered from inconsistent PROCESSING state (missing processing timestamp). Scheduled for retry."
                )
                doc.last_processed_at = now
                doc.save(update_fields=["status", "last_processing_error", "last_processed_at"])
                stale_recovered += 1
                logger.info(
                    f"[Celery Beat] Stale/inconsistent document #{doc.id} (attempt {attempts}) reset to UPLOADED for retry."
                )

    # 2. Find and atomically reserve eligible UPLOADED documents
    # Eligible: UPLOADED status, no completed invoice linked, processing_attempts < max_retries
    reserved_docs = []
    try:
        with transaction.atomic():
            try:
                # Use skip_locked where supported (e.g. Postgres) to prevent worker contention
                candidate_qs = (
                    InvoiceDocument.objects.select_for_update(skip_locked=True)
                    .filter(
                        status=InvoiceDocument.ProcessingStatus.UPLOADED,
                        invoice__isnull=True,
                        processing_attempts__lt=max_retries,
                    )
                    .order_by("uploaded_at")[:max_batch_size]
                )
                candidates = list(candidate_qs)
            except (DatabaseError, Exception):
                # Fallback for backends that don't support skip_locked
                candidate_qs = (
                    InvoiceDocument.objects.select_for_update()
                    .filter(
                        status=InvoiceDocument.ProcessingStatus.UPLOADED,
                        invoice__isnull=True,
                        processing_attempts__lt=max_retries,
                    )
                    .order_by("uploaded_at")[:max_batch_size]
                )
                candidates = list(candidate_qs)

            for doc in candidates:
                doc.status = InvoiceDocument.ProcessingStatus.PROCESSING
                doc.processing_started_at = now
                doc.processing_attempts = (doc.processing_attempts or 0) + 1
                doc.save(update_fields=["status", "processing_started_at", "processing_attempts"])
                company_id = getattr(doc.uploaded_by, "company_id", None) if doc.uploaded_by_id else None
                user_id = doc.uploaded_by_id
                reserved_docs.append((doc.id, company_id, user_id))

    except Exception as exc:
        logger.error(f"[Celery Beat] Error during document reservation transaction: {exc}", exc_info=True)
        return {
            "queued": 0,
            "stale_recovered": stale_recovered,
            "stale_failed": stale_failed,
            "enabled": True,
            "error": str(exc),
        }

    # 3. Dispatch processing tasks outside transaction
    queued_count = 0
    for doc_id, comp_id, u_id in reserved_docs:
        try:
            process_invoice_task.delay(
                document_id=doc_id,
                company_id=comp_id,
                user_id=u_id,
                from_scheduler=True,
            )
            queued_count += 1
        except Exception as exc:
            logger.error(f"[Celery Beat] Failed to enqueue task for doc #{doc_id}: {exc}")
            # Safely revert document back to UPLOADED so it is retried once queue is restored
            try:
                InvoiceDocument.objects.filter(pk=doc_id, status=InvoiceDocument.ProcessingStatus.PROCESSING).update(
                    status=InvoiceDocument.ProcessingStatus.UPLOADED,
                    last_processing_error=f"Task dispatch delayed: worker queue unavailable ({exc}).",
                )
            except Exception:
                pass

    logger.info(
        f"[Celery Beat] Cycle completed: {queued_count} document(s) queued for processing | "
        f"{stale_recovered} stale recovered | {stale_failed} stale failed."
    )

    return {
        "queued": queued_count,
        "stale_recovered": stale_recovered,
        "stale_failed": stale_failed,
        "enabled": True,
    }


@shared_task(name="documents.tasks.recover_stale_invoices", ignore_result=True)
def recover_stale_invoices() -> Dict[str, Any]:
    """
    Dedicated background task to check and recover stale or inconsistent PROCESSING documents.
    Can be run independently or on an ad-hoc schedule.
    """
    max_retries = getattr(settings, "INVOICE_MAX_RETRIES", 3)
    timeout_seconds = getattr(settings, "INVOICE_PROCESSING_TIMEOUT", 600)
    now = timezone.now()
    stale_cutoff = now - datetime.timedelta(seconds=timeout_seconds)

    stale_recovered = 0
    stale_failed = 0

    with transaction.atomic():
        try:
            stale_candidates = list(
                InvoiceDocument.objects.select_for_update(skip_locked=True)
                .filter(status=InvoiceDocument.ProcessingStatus.PROCESSING)
                .filter(
                    Q(processing_started_at__lt=stale_cutoff) | Q(processing_started_at__isnull=True)
                )
            )
        except (DatabaseError, Exception):
            stale_candidates = list(
                InvoiceDocument.objects.select_for_update()
                .filter(status=InvoiceDocument.ProcessingStatus.PROCESSING)
                .filter(
                    Q(processing_started_at__lt=stale_cutoff) | Q(processing_started_at__isnull=True)
                )
            )

        for doc in stale_candidates:
            if doc.status != InvoiceDocument.ProcessingStatus.PROCESSING:
                continue
            if doc.processing_started_at and doc.processing_started_at >= stale_cutoff:
                continue

            attempts = doc.processing_attempts or 0
            if attempts >= max_retries:
                doc.status = InvoiceDocument.ProcessingStatus.FAILED
                doc.last_processing_error = (
                    f"Processing timed out after {timeout_seconds}s and reached maximum retry limit ({max_retries})."
                    if doc.processing_started_at
                    else f"Processing reached maximum retry limit ({max_retries}) with inconsistent processing state."
                )
                doc.last_processed_at = now
                raw_data = doc.ai_raw_data or {}
                raw_data["pipeline_error"] = doc.last_processing_error
                doc.ai_raw_data = raw_data
                doc.save(update_fields=["status", "last_processing_error", "last_processed_at", "ai_raw_data"])
                stale_failed += 1
                logger.warning(
                    f"[Stale Recovery] Stale/inconsistent document #{doc.id} reached max retries ({attempts}/{max_retries}). Marked FAILED."
                )
            else:
                doc.status = InvoiceDocument.ProcessingStatus.UPLOADED
                doc.last_processing_error = (
                    f"Previous processing attempt timed out after {timeout_seconds}s. Scheduled for retry."
                    if doc.processing_started_at
                    else "Recovered from inconsistent PROCESSING state (missing processing timestamp). Scheduled for retry."
                )
                doc.last_processed_at = now
                doc.save(update_fields=["status", "last_processing_error", "last_processed_at"])
                stale_recovered += 1
                logger.info(
                    f"[Stale Recovery] Stale/inconsistent document #{doc.id} (attempt {attempts}) reset to UPLOADED for retry."
                )

    return {"stale_recovered": stale_recovered, "stale_failed": stale_failed}
