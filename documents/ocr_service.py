# Re-export from services.ocr_service for backwards compatibility
# pyrefly: ignore [missing-import]
from .services.ocr_service import (
    PaddleOCRService,
    paddle_ocr_service,
    extract_text_from_image,
    process_document_ocr,
    PaddleOCRError,
)

__all__ = [
    "PaddleOCRService",
    "paddle_ocr_service",
    "extract_text_from_image",
    "process_document_ocr",
    "PaddleOCRError",
]
