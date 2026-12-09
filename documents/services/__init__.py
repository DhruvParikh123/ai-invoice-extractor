import logging
import io
import os
from pathlib import Path
from typing import Union, Dict, Any, Tuple
from django.utils import timezone
from pypdf import PdfReader

# pyrefly: ignore [missing-import]
from .ocr_service import (
    PaddleOCRService,
    paddle_ocr_service,
    process_document_ocr,
    extract_text_from_image,
    PaddleOCRError,
)
# pyrefly: ignore [missing-import]
from .ai_service import (
    GeminiAIService,
    gemini_ai_service,
    extract_invoice_from_ocr_text,
    GeminiAIServiceError,
    extract_gemini_error_details,
)
# pyrefly: ignore [missing-import]
from invoices.invoice_saver import (
    InvoiceSaver,
    invoice_saver,
    save_validated_invoice,
    process_and_save_invoice,
)
# pyrefly: ignore [missing-import]
from .processing_service import (
    DocumentProcessingService,
    document_processing_service,
    process_invoice_document,
    process_uploaded_invoice_file,
    ProcessingPipelineError,
)

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".tiff", ".tif", ".bmp", ".webp"}


class PDFExtractionError(Exception):
    """Custom exception raised when PDF text extraction fails."""
    pass


def extract_text_from_pdf(file_source: Union[str, Path, io.BytesIO, Any]) -> Tuple[str, int]:
    """
    Extract text content from a text-based PDF using pypdf.
    
    Type 1 — Text PDF:
    PDF -> pypdf (PdfReader) -> Text (No OCR required).

    Args:
        file_source: Path to PDF file or file-like binary stream.

    Returns:
        Tuple[str, int]: (extracted_text, total_pages)
    """
    try:
        reader = PdfReader(file_source)
        total_pages = len(reader.pages)
        page_texts = []

        for idx, page in enumerate(reader.pages, start=1):
            text = page.extract_text()
            if text:
                cleaned_text = text.strip()
                if cleaned_text:
                    page_texts.append(cleaned_text)

        full_text = "\n\n".join(page_texts)
        return full_text, total_pages

    except Exception as e:
        logger.error(f"Error extracting text with pypdf: {e}", exc_info=True)
        raise PDFExtractionError(f"Failed to extract text from PDF: {str(e)}") from e


def process_document_text_extraction(
    document: Any,
    auto_fallback_to_ocr: bool = True,
) -> Dict[str, Any]:
    """
    Intelligent document text ingestion pipeline.
    
    Workflow:
      1. If the file is an Image (PNG, JPG, TIFF, etc.):
         Directly routes to PaddleOCR 3.x pipeline.
      2. If the file is a PDF:
         Tries pypdf for rapid extraction (Type 1 native text PDF).
         If extracted text is negligible (< 50 characters) and auto_fallback_to_ocr is True,
         automatically routes to PaddleOCR 3.x pipeline (Type 2 Scanned PDF).
      3. Persists extracted text and telemetry metadata to PostgreSQL.

    Args:
        document: InvoiceDocument instance or integer ID.
        auto_fallback_to_ocr: Whether to automatically fall back to PaddleOCR
                             if the PDF appears to be a scanned document.

    Returns:
        Dict[str, Any]: Processing result summary.
    """
    # pyrefly: ignore [missing-import]
    from ..models import InvoiceDocument

    if isinstance(document, int):
        document = InvoiceDocument.objects.get(pk=document)

    if not document.file:
        raise ValueError(f"Document ID {document.id} does not have an attached file.")

    ext = os.path.splitext(document.file_name or "")[1].lower()
    file_type = (document.file_type or "").upper()

    # Route 1: Image files -> PaddleOCR (or defer to background worker)
    if ext in IMAGE_EXTENSIONS or file_type in {"PNG", "JPG", "JPEG", "TIFF", "TIF", "BMP", "WEBP", "IMAGE"}:
        if not auto_fallback_to_ocr:
            logger.info(f"Document {document.id} is an image ({ext}). Deferring OCR to asynchronous background worker.")
            return {
                "success": True,
                "document_id": document.id,
                "file_name": document.file_name,
                "engine": "deferred_ocr",
                "extracted_text": "",
            }
        logger.info(f"Document {document.id} is an image ({ext}). Routing directly to PaddleOCR 3.x.")
        return process_document_ocr(document)

    # Route 2: PDF processing with smart scanned-fallback
    document.status = InvoiceDocument.ProcessingStatus.PROCESSING
    document.save(update_fields=["status"])

    try:
        # Open file buffer or read path
        try:
            disk_path = document.file.path
        except (NotImplementedError, AttributeError, ValueError):
            disk_path = None

        if disk_path and os.path.exists(disk_path):
            extracted_text, page_count = extract_text_from_pdf(disk_path)
        else:
            document.file.open("rb")
            extracted_text, page_count = extract_text_from_pdf(document.file)
            document.file.close()

        # Check if the PDF has meaningful text or is a scanned image
        cleaned_text = extracted_text.strip()
        if len(cleaned_text) < 50:
            if auto_fallback_to_ocr:
                logger.info(
                    f"PDF Document {document.id} produced negligible text ({len(cleaned_text)} chars). "
                    f"Classified as Scanned PDF. Routing to PaddleOCR 3.x pipeline..."
                )
                return process_document_ocr(document)
            else:
                logger.info(
                    f"PDF Document {document.id} produced negligible text ({len(cleaned_text)} chars). "
                    f"Classified as Scanned PDF. Deferring OCR to asynchronous background worker."
                )
                document.status = InvoiceDocument.ProcessingStatus.UPLOADED
                document.save(update_fields=["status"])
                return {
                    "success": True,
                    "document_id": document.id,
                    "file_name": document.file_name,
                    "engine": "deferred_ocr",
                    "extracted_text": "",
                }

        # Update document record for Type 1 Text PDF
        document.ocr_extracted_text = extracted_text
        document.status = (
            InvoiceDocument.ProcessingStatus.COMPLETED
            if auto_fallback_to_ocr
            else InvoiceDocument.ProcessingStatus.UPLOADED
        )
        document.processed_at = timezone.now()

        # Telemetry metadata
        existing_meta = document.ai_raw_data or {}
        existing_meta.update({
            "extraction_engine": "pypdf",
            "extraction_type": "type_1_text_pdf",
            "page_count": page_count,
            "character_count": len(extracted_text),
            "word_count": len(extracted_text.split()),
        })
        document.ai_raw_data = existing_meta

        document.save(update_fields=["ocr_extracted_text", "status", "processed_at", "ai_raw_data"])

        return {
            "success": True,
            "document_id": document.id,
            "file_name": document.file_name,
            "engine": "pypdf",
            "extraction_type": "type_1_text_pdf",
            "page_count": page_count,
            "character_count": len(extracted_text),
            "extracted_text": extracted_text,
        }

    except Exception as exc:
        if auto_fallback_to_ocr:
            logger.warning(
                f"pypdf extraction failed on document {document.id}: {exc}. "
                f"Attempting fallback to PaddleOCR 3.x pipeline..."
            )
            try:
                return process_document_ocr(document)
            except Exception as ocr_exc:
                logger.error(f"Fallback PaddleOCR also failed on document {document.id}: {ocr_exc}")

            document.status = InvoiceDocument.ProcessingStatus.FAILED
            document.processed_at = timezone.now()
            existing_meta = document.ai_raw_data or {}
            existing_meta.update({
                "extraction_error": str(exc),
                "extraction_engine": "pypdf",
            })
            document.ai_raw_data = existing_meta
            document.save(update_fields=["status", "processed_at", "ai_raw_data"])

            return {
                "success": False,
                "document_id": document.id,
                "file_name": document.file_name,
                "engine": "pypdf",
                "error": str(exc),
            }
        else:
            logger.info(f"pypdf extraction skipped or failed on document {document.id}: {exc}. Deferring to background worker.")
            document.status = InvoiceDocument.ProcessingStatus.UPLOADED
            document.save(update_fields=["status"])
            return {
                "success": True,
                "document_id": document.id,
                "file_name": document.file_name,
                "engine": "deferred_ocr",
                "extracted_text": "",
            }


__all__ = [
    "extract_text_from_pdf",
    "extract_text_from_image",
    "process_document_text_extraction",
    "process_document_ocr",
    "PaddleOCRService",
    "paddle_ocr_service",
    "PaddleOCRError",
    "PDFExtractionError",
    "GeminiAIService",
    "gemini_ai_service",
    "extract_invoice_from_ocr_text",
    "GeminiAIServiceError",
    "extract_gemini_error_details",
    "InvoiceSaver",
    "invoice_saver",
    "save_validated_invoice",
    "process_and_save_invoice",
    "DocumentProcessingService",
    "document_processing_service",
    "process_invoice_document",
    "process_uploaded_invoice_file",
    "ProcessingPipelineError",
]
