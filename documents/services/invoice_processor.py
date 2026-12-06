"""
Invoice Processor Service Bridge.

Provides a clean interface for processing invoice documents,
reusing the existing DocumentProcessingService pipeline
(OCR -> Gemini -> Validation -> Save).
"""

from typing import Any, Optional, Dict
from .processing_service import (
    DocumentProcessingService,
    document_processing_service,
    process_invoice_document,
    ProcessingPipelineError,
)

invoice_processor = document_processing_service

__all__ = [
    "invoice_processor",
    "document_processing_service",
    "process_invoice_document",
    "DocumentProcessingService",
    "ProcessingPipelineError",
]
