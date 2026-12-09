"""
Document Processing Service.

Orchestrates the entire end-to-end invoice ingestion and processing pipeline:
  OCR (PaddleOCR 3.x)
   ↓
  Gemini AI (Structured Extraction)
   ↓
  Validation (InvoiceValidator)
   ↓
  Save to Database (Invoice + InvoiceItem + InvoiceDocument)
"""

import os
import tempfile
import time
import logging
from pathlib import Path
from typing import Union, Dict, Any, Optional

from django.db import transaction
from django.utils import timezone
from django.core.files import File

# pyrefly: ignore [missing-import]
from .ocr_service import paddle_ocr_service, extract_text_from_image, PaddleOCRError
# pyrefly: ignore [missing-import]
from .ai_service import gemini_ai_service, extract_invoice_from_ocr_text, GeminiAIServiceError, sanitize_error_message
from invoices.invoice_validator import invoice_validator, validate_invoice, ValidationResult
from invoices.invoice_saver import invoice_saver, save_validated_invoice
from invoices.schemas import InvoiceExtractionSchema

logger = logging.getLogger(__name__)


class ProcessingPipelineError(Exception):
    """Custom exception raised when the document processing pipeline encounters an error."""
    pass


class DocumentProcessingService:
    """
    Service that executes the entire 4-stage invoice processing pipeline:
      1. OCR: Extracts text from images or scanned PDFs via PaddleOCR 3.x
      2. Gemini AI: Parses unstructured text into structured InvoiceExtractionSchema
      3. Validation: Performs mathematical reconciliation, anomaly checks, and data normalization
      4. Database Persistence: Atomically saves Vendor, Invoice, InvoiceItem, and updates InvoiceDocument
    """

    def __init__(
        self,
        ocr_service=None,
        ai_service=None,
        validator=None,
        saver=None,
    ):
        self.ocr_service = ocr_service or paddle_ocr_service
        self.ai_service = ai_service or gemini_ai_service
        self.validator = validator or invoice_validator
        self.saver = saver or invoice_saver

    def process_document(
        self,
        document: Any,
        company: Optional[Any] = None,
        user: Optional[Any] = None,
        model_name: Optional[str] = None,
        force_reprocess_ocr: bool = False,
    ) -> Dict[str, Any]:
        """
        Execute the full pipeline on an existing InvoiceDocument model instance.

        Args:
            document: InvoiceDocument instance or integer primary key.
            company: Optional Company instance.
            user: Optional User triggering processing.
            model_name: Optional Gemini model override.
            force_reprocess_ocr: If True, re-runs OCR even if ocr_extracted_text exists.

        Returns:
            Dict[str, Any]: Comprehensive pipeline processing summary.
        """
        from documents.models import InvoiceDocument

        if isinstance(document, int):
            document = InvoiceDocument.objects.select_related("invoice", "uploaded_by").get(pk=document)

        if not document.file:
            raise ProcessingPipelineError(f"Document #{document.id} does not have an attached file.")

        user = user or document.uploaded_by

        # Mark document as processing
        document.status = InvoiceDocument.ProcessingStatus.PROCESSING
        document.save(update_fields=["status"])

        temp_file_path = None
        try:
            disk_path = document.file.path
        except (NotImplementedError, AttributeError, ValueError):
            disk_path = None

        if disk_path and os.path.exists(disk_path):
            file_path = disk_path
        else:
            suffix = os.path.splitext(document.file_name or document.file.name or "doc")[1] or ".bin"
            try:
                with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                    document.file.open("rb")
                    tmp.write(document.file.read())
                    document.file.close()
                    temp_file_path = tmp.name
                file_path = temp_file_path
            except Exception as file_err:
                raise ProcessingPipelineError(
                    f"Unable to read file for document #{document.id}: {file_err}"
                ) from file_err

        def _update_stage(stage_name: str, stage_status: str = "IN_PROGRESS", error_msg: Optional[str] = None):
            try:
                now_str = timezone.now().isoformat()
                meta = document.ai_raw_data or {}
                stages = meta.setdefault("pipeline_stages", [])
                meta["current_stage"] = stage_name
                entry = next((s for s in stages if s.get("stage") == stage_name), None)
                if entry:
                    entry["status"] = stage_status
                    if stage_status in ("COMPLETED", "FAILED"):
                        entry["completed_at"] = now_str
                    if error_msg:
                        entry["error"] = error_msg
                else:
                    new_entry = {
                        "stage": stage_name,
                        "status": stage_status,
                        "started_at": now_str,
                    }
                    if stage_status in ("COMPLETED", "FAILED"):
                        new_entry["completed_at"] = now_str
                    if error_msg:
                        new_entry["error"] = error_msg
                    stages.append(new_entry)
                document.ai_raw_data = meta
                document.save(update_fields=["ai_raw_data"])
            except Exception as stage_err:
                logger.debug(f"Failed to record stage telemetry: {stage_err}")

        current_stage = "OCR"
        try:
            t_pipeline_start = time.time()

            # ---------------------------------------------------------
            # Step 1: OCR Extraction
            # ---------------------------------------------------------
            current_stage = "OCR"
            _update_stage("OCR", "IN_PROGRESS")
            t_ocr_start = time.time()
            ocr_text = document.ocr_extracted_text
            ocr_metadata = {}

            if not ocr_text or not ocr_text.strip() or force_reprocess_ocr:
                logger.info(f"[Pipeline Step 1/4] Running OCR on document #{document.id} ({file_path})...")
                ocr_result = self.ocr_service.extract_text_and_layout(file_path)
                ocr_text = ocr_result["full_text"]
                ocr_metadata = {
                    "page_count": ocr_result.get("page_count", 1),
                    "total_lines": ocr_result.get("total_lines", 0),
                    "average_confidence": ocr_result.get("average_confidence", 0.0),
                }
                document.ocr_extracted_text = ocr_text
                document.save(update_fields=["ocr_extracted_text"])
            else:
                logger.info(f"[Pipeline Step 1/4] Using existing OCR text ({len(ocr_text)} chars) for document #{document.id}...")

            if not ocr_text or not ocr_text.strip():
                raise ProcessingPipelineError("OCR extraction yielded no readable text from document.")
            ocr_duration_s = round(time.time() - t_ocr_start, 3)
            _update_stage("OCR", "COMPLETED")

            # ---------------------------------------------------------
            # Step 2: Gemini AI Structured Extraction
            # ---------------------------------------------------------
            current_stage = "AI_EXTRACTION"
            _update_stage("AI_EXTRACTION", "IN_PROGRESS")
            t_ai_start = time.time()
            logger.info(f"[Pipeline Step 2/4] Sending OCR text ({len(ocr_text)} chars) to Gemini AI...")
            extracted_schema = self.ai_service.extract_from_ocr_text(ocr_text, model_name=model_name)
            ai_duration_s = round(time.time() - t_ai_start, 3)
            _update_stage("AI_EXTRACTION", "COMPLETED")

            # Preserve pristine raw Gemini response for storage & telemetry
            raw_schema = extracted_schema.model_copy(deep=True)

            # Normalization step BEFORE validation: resolve invoice_number fallback if missing
            from invoices.invoice_validator import resolve_invoice_number_fallback
            if not extracted_schema.invoice_number:
                fallback_inv = resolve_invoice_number_fallback(
                    explicit_invoice_number=extracted_schema.invoice_number,
                    raw_ocr_text=ocr_text,
                    notes=extracted_schema.notes,
                    purchase_order_number=extracted_schema.purchase_order_number,
                )
                if fallback_inv:
                    logger.info(f"[Pipeline] Resolved fallback invoice_number before validation: '{fallback_inv}'")
                    extracted_schema.invoice_number = fallback_inv

            # ---------------------------------------------------------
            # Step 3: Validation & Mathematical Reconciliation
            # ---------------------------------------------------------
            current_stage = "VALIDATION"
            _update_stage("VALIDATION", "IN_PROGRESS")
            t_val_start = time.time()
            logger.info(f"[Pipeline Step 3/4] Validating extracted invoice #{extracted_schema.invoice_number}...")
            validation_result = self.validator.validate(extracted_schema)
            val_duration_s = round(time.time() - t_val_start, 3)
            _update_stage("VALIDATION", "COMPLETED")

            # ---------------------------------------------------------
            # Step 4: Save to Invoice + InvoiceItem + InvoiceDocument
            # ---------------------------------------------------------
            current_stage = "SAVING"
            _update_stage("SAVING", "IN_PROGRESS")
            t_save_start = time.time()
            logger.info(f"[Pipeline Step 4/4] Persisting records to database in atomic transaction...")
            save_result = self.saver.save(
                validation_result=validation_result,
                document=document,
                company=company,
                user=user,
                raw_schema=raw_schema,
            )
            save_duration_s = round(time.time() - t_save_start, 3)
            total_duration_s = round(time.time() - t_pipeline_start, 3)

            # Record granular stage timings into telemetry metadata
            meta = document.ai_raw_data or {}
            meta["timing_telemetry"] = {
                "ocr_duration_seconds": ocr_duration_s,
                "ai_duration_seconds": ai_duration_s,
                "validation_duration_seconds": val_duration_s,
                "save_duration_seconds": save_duration_s,
                "total_duration_seconds": total_duration_s,
            }
            document.ai_raw_data = meta
            document.save(update_fields=["ai_raw_data"])

            logger.info(
                f"[Pipeline Complete] Document #{document.id} processed in {total_duration_s}s "
                f"(OCR: {ocr_duration_s}s, AI: {ai_duration_s}s, Validation: {val_duration_s}s, Save: {save_duration_s}s)."
            )

            _update_stage("SAVING", "COMPLETED")
            _update_stage("COMPLETED", "COMPLETED")

            # Refresh document state
            document.refresh_from_db()

            return {
                "success": True,
                "pipeline_stage": "COMPLETED",
                "document": {
                    "id": document.id,
                    "file_name": document.file_name,
                    "file_type": document.file_type,
                    "file_url": document.file_url if document.file else None,
                    "status": document.status,
                    "processed_at": document.processed_at.isoformat() if document.processed_at else None,
                },
                "invoice": {
                    "id": save_result["invoice_id"],
                    "invoice_number": save_result["invoice_number"],
                    "vendor_name": save_result["vendor_name"],
                    "company_name": save_result["company_name"],
                    "total_amount": save_result["total_amount"],
                    "currency": save_result["currency"],
                    "status": save_result["status"],
                    "ai_confidence_score": save_result["confidence_score"],
                    "ai_anomaly_detected": save_result["anomalies_detected"],
                    "items_count": save_result["items_count"],
                },
                "validation": validation_result.to_dict(),
                "ocr": {
                    "characters_extracted": len(ocr_text),
                    **ocr_metadata,
                },
            }

        except Exception as exc:
            safe_exc_str = sanitize_error_message(str(exc))
            logger.error(f"Pipeline failed on document #{document.id} at stage {current_stage}: {safe_exc_str}", exc_info=True)
            _update_stage(current_stage, "FAILED", error_msg=safe_exc_str)
            _update_stage("FAILED", "FAILED", error_msg=safe_exc_str)
            document.status = InvoiceDocument.ProcessingStatus.FAILED
            existing_meta = document.ai_raw_data or {}
            existing_meta["pipeline_error"] = safe_exc_str
            existing_meta["failed_at_stage"] = current_stage
            if getattr(exc, "is_daily_quota_exhausted", False):
                existing_meta["quota_exhausted"] = True
            document.ai_raw_data = existing_meta
            document.save(update_fields=["status", "ai_raw_data"])

            return {
                "success": False,
                "pipeline_stage": "FAILED",
                "document_id": document.id,
                "error": safe_exc_str,
                "is_daily_quota_exhausted": getattr(exc, "is_daily_quota_exhausted", False),
                "is_rate_limited": getattr(exc, "is_rate_limited", False),
                "is_503": getattr(exc, "is_503", False),
                "retry_delay_seconds": getattr(exc, "retry_delay_seconds", None),
                "exception": exc,
            }

        finally:
            if temp_file_path and os.path.exists(temp_file_path):
                try:
                    os.remove(temp_file_path)
                except OSError:
                    pass


    def process_file_upload(
        self,
        uploaded_file,
        file_name: Optional[str] = None,
        company: Optional[Any] = None,
        user: Optional[Any] = None,
        model_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Takes an uploaded file, creates an InvoiceDocument, and executes the entire pipeline.

        Args:
            uploaded_file: UploadedFile / File object.
            file_name: Optional custom filename.
            company: Optional Company instance.
            user: Optional User instance.
            model_name: Optional Gemini model override.

        Returns:
            Dict[str, Any]: Complete pipeline result.
        """
        from documents.models import InvoiceDocument

        name = file_name or getattr(uploaded_file, "name", "uploaded_invoice.png")
        ext = os.path.splitext(name)[1].lstrip(".").upper() or "IMAGE"
        size = getattr(uploaded_file, "size", 0)

        # Create the initial InvoiceDocument
        doc = InvoiceDocument.objects.create(
            file=uploaded_file,
            file_name=name,
            file_type=ext,
            file_size=size,
            uploaded_by=user,
            status=InvoiceDocument.ProcessingStatus.PROCESSING,
        )

        # Execute pipeline on newly created document
        return self.process_document(
            document=doc,
            company=company,
            user=user,
            model_name=model_name,
        )


# Global processing service instance
document_processing_service = DocumentProcessingService()


def process_invoice_document(
    document: Any,
    company: Optional[Any] = None,
    user: Optional[Any] = None,
    model_name: Optional[str] = None,
    force_reprocess_ocr: bool = False,
) -> Dict[str, Any]:
    """Convenience helper to process an existing InvoiceDocument."""
    return document_processing_service.process_document(
        document=document,
        company=company,
        user=user,
        model_name=model_name,
        force_reprocess_ocr=force_reprocess_ocr,
    )


def process_uploaded_invoice_file(
    uploaded_file: Any,
    file_name: Optional[str] = None,
    company: Optional[Any] = None,
    user: Optional[Any] = None,
    model_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Convenience helper to upload and process an invoice file."""
    return document_processing_service.process_file_upload(
        uploaded_file=uploaded_file,
        file_name=file_name,
        company=company,
        user=user,
        model_name=model_name,
    )
