import importlib.util
import os
import logging
from pathlib import Path
from typing import Union, Dict, Any, List, Tuple, Optional
import tempfile


def is_paddleocr_available() -> bool:
    """Return True when PaddleOCR is installed and not explicitly disabled in favor of Gemini Vision."""
    if os.environ.get("USE_GEMINI_VISION_OCR", "").lower() in ("true", "1", "yes"):
        return False
    return importlib.util.find_spec("paddleocr") is not None

# Configure PaddleX flags before importing paddleocr to ensure stability on CPU
os.environ.setdefault("PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT", "0")
os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")

logger = logging.getLogger(__name__)


class PaddleOCRError(Exception):
    """Custom exception raised when PaddleOCR processing fails."""
    pass


class PaddleOCRService:
    """
    PaddleOCR 3.x Service wrapper.
    Uses the modern PaddleOCR 3.x pipeline API (PaddleOCR(...).predict(...)).
    Implements per-process singleton pattern with lazy loading and engine caching.
    """
    _instances: Dict[str, "PaddleOCRService"] = {}
    _engines: Dict[str, Any] = {}

    def __new__(cls, lang: str = "en"):
        if lang not in cls._instances:
            inst = super().__new__(cls)
            inst.lang = lang
            cls._instances[lang] = inst
        return cls._instances[lang]

    @property
    def engine(self):
        """Lazy-load the PaddleOCR 3.x pipeline engine on first use and reuse across worker lifetime."""
        if self.lang not in self._engines or self._engines[self.lang] is None:
            try:
                # pyrefly: ignore [missing-import]
                from paddleocr import PaddleOCR
                logger.info(f"Initializing PaddleOCR 3.x pipeline engine once for process (lang={self.lang})...")
                self._engines[self.lang] = PaddleOCR(lang=self.lang)
                logger.info(f"PaddleOCR 3.x pipeline engine (lang={self.lang}) initialized successfully.")
            except Exception as e:
                logger.error(f"Failed to initialize PaddleOCR 3.x engine: {e}", exc_info=True)
                raise PaddleOCRError(f"Failed to initialize PaddleOCR 3.x engine: {str(e)}") from e
        return self._engines[self.lang]

    def predict(self, file_path: Union[str, Path]) -> List[Dict[str, Any]]:
        """
        Run the PaddleOCR 3.x pipeline prediction on an image or PDF.
        Uses the modern PaddleOCR 3.x predict API: PaddleOCR(...).predict(...)
        Bounds multi-page PDFs to the first INVOICE_MAX_OCR_PAGES (default 5).
        
        Args:
            file_path: Path to the image or PDF file.
            
        Returns:
            List[Dict[str, Any]]: Raw prediction output dictionaries per page/image.
        """
        path_str = str(file_path)
        if not os.path.exists(path_str):
            raise FileNotFoundError(f"File not found for OCR: {path_str}")

        temp_bounded_pdf = None
        target_path = path_str
        try:
            if path_str.lower().endswith(".pdf"):
                try:
                    from pypdf import PdfReader, PdfWriter
                    from django.conf import settings
                    max_pages = getattr(settings, "INVOICE_MAX_OCR_PAGES", 5)
                    reader = PdfReader(path_str)
                    if len(reader.pages) > max_pages:
                        logger.info(
                            f"PDF {path_str} has {len(reader.pages)} pages. Bounding OCR processing to first {max_pages} pages."
                        )
                        writer = PdfWriter()
                        for p in reader.pages[:max_pages]:
                            writer.add_page(p)
                        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
                            writer.write(tmp)
                            temp_bounded_pdf = tmp.name
                        target_path = temp_bounded_pdf
                except Exception as pypdf_err:
                    logger.debug(f"PDF page bounding check skipped: {pypdf_err}")

            logger.info(f"Running PaddleOCR 3.x predict on {target_path}")
            results = list(self.engine.predict(target_path))
            return results
        except Exception as e:
            logger.error(f"PaddleOCR 3.x predict failed on {path_str}: {e}", exc_info=True)
            raise PaddleOCRError(f"PaddleOCR prediction failed: {str(e)}") from e
        finally:
            if temp_bounded_pdf and os.path.exists(temp_bounded_pdf):
                try:
                    os.remove(temp_bounded_pdf)
                except OSError:
                    pass

    def extract_text_and_layout(self, file_path: Union[str, Path], skip_ocr_if_text_available: bool = True) -> Dict[str, Any]:
        """
        Extract text, confidence scores, and layout information.
        Avoids unnecessary OCR when a PDF already contains usable native text.
        Works seamlessly on both scanned PDFs (multi-page) and images (PNG, JPG, TIFF, etc.).

        Args:
            file_path: Path to image or PDF file.
            skip_ocr_if_text_available: If True, uses native digital text from PDF if usable (>=50 chars).

        Returns:
            Dict containing:
              - 'full_text': Combined extracted text string
              - 'page_count': Total number of pages or images processed
              - 'total_lines': Total recognized text lines
              - 'average_confidence': Overall average confidence (0.0 to 1.0)
              - 'pages': Detailed breakdown per page with text, confidence, and line items
        """
        path_str = str(file_path)
        if skip_ocr_if_text_available and path_str.lower().endswith(".pdf") and os.path.exists(path_str):
            try:
                from pypdf import PdfReader
                reader = PdfReader(path_str)
                page_texts = []
                pages_data = []
                all_text_lines = []
                for idx, page in enumerate(reader.pages, start=1):
                    p_text = page.extract_text() or ""
                    cleaned_p = p_text.strip()
                    if cleaned_p:
                        page_texts.append(cleaned_p)
                        lines = [line.strip() for line in cleaned_p.splitlines() if line.strip()]
                        all_text_lines.extend(lines)
                        pages_data.append({
                            "page_number": idx,
                            "text": cleaned_p,
                            "line_count": len(lines),
                            "average_confidence": 1.0,
                            "lines": [{"line_number": i + 1, "text": l, "confidence": 1.0} for i, l in enumerate(lines)],
                        })
                full_text = "\n\n".join(page_texts).strip()
                if len(full_text) >= 50:
                    logger.info(
                        f"PDF {path_str} contains usable digital text ({len(full_text)} chars). Skipping unnecessary OCR."
                    )
                    return {
                        "full_text": full_text,
                        "page_count": len(reader.pages),
                        "total_lines": len(all_text_lines),
                        "average_confidence": 1.0,
                        "pages": pages_data,
                        "source": "native_digital_pdf",
                    }
            except Exception as pdf_err:
                logger.debug(f"Fast PDF text inspection skipped: {pdf_err}")

        if not is_paddleocr_available():
            logger.info(
                f"PaddleOCR is unavailable or disabled; routing '{path_str}' to Gemini Vision OCR fallback."
            )
            from .ai_service import gemini_ai_service

            vision_text, page_count = gemini_ai_service.extract_text_with_vision(path_str)
            lines = [line.strip() for line in vision_text.splitlines() if line.strip()]
            line_items = [
                {"line_number": i + 1, "text": l, "confidence": 0.95}
                for i, l in enumerate(lines)
            ]
            return {
                "full_text": vision_text.strip(),
                "page_count": page_count,
                "total_lines": len(lines),
                "average_confidence": 0.95 if lines else 0.0,
                "pages": [
                    {
                        "page_number": 1,
                        "text": vision_text.strip(),
                        "line_count": len(lines),
                        "average_confidence": 0.95 if lines else 0.0,
                        "lines": line_items,
                    }
                ] if lines else [],
                "source": "gemini_vision_ocr",
            }

        raw_results = self.predict(file_path)
        if not raw_results:
            return {
                "full_text": "",
                "page_count": 0,
                "total_lines": 0,
                "average_confidence": 0.0,
                "pages": [],
            }


        pages_data = []
        all_text_lines = []
        all_confidence_scores = []

        for idx, page_res in enumerate(raw_results, start=1):
            rec_texts = page_res.get("rec_texts") or []
            rec_scores = page_res.get("rec_scores") or []
            rec_boxes = page_res.get("rec_boxes")

            page_lines = []
            cleaned_page_texts = []

            for line_idx, text in enumerate(rec_texts):
                cleaned_text = str(text).strip()
                if not cleaned_text:
                    continue

                cleaned_page_texts.append(cleaned_text)
                all_text_lines.append(cleaned_text)

                score = float(rec_scores[line_idx]) if line_idx < len(rec_scores) else 0.0
                all_confidence_scores.append(score)

                line_item = {
                    "line_number": line_idx + 1,
                    "text": cleaned_text,
                    "confidence": round(score, 4),
                }

                if rec_boxes is not None and line_idx < len(rec_boxes):
                    box = rec_boxes[line_idx]
                    if hasattr(box, "tolist"):
                        line_item["box"] = box.tolist()
                    else:
                        line_item["box"] = list(box)

                page_lines.append(line_item)

            page_full_text = "\n".join(cleaned_page_texts)
            page_avg_conf = (
                sum(s["confidence"] for s in page_lines) / len(page_lines)
                if page_lines else 0.0
            )

            pages_data.append({
                "page_number": idx,
                "text": page_full_text,
                "line_count": len(page_lines),
                "average_confidence": round(page_avg_conf, 4),
                "lines": page_lines,
            })

        overall_full_text = "\n\n".join(p["text"] for p in pages_data if p["text"]).strip()
        overall_avg_conf = (
            sum(all_confidence_scores) / len(all_confidence_scores)
            if all_confidence_scores else 0.0
        )

        return {
            "full_text": overall_full_text,
            "page_count": len(pages_data),
            "total_lines": len(all_text_lines),
            "average_confidence": round(overall_avg_conf, 4),
            "pages": pages_data,
        }

    def extract_text(self, file_path: Union[str, Path]) -> Tuple[str, int]:
        """Convenience method returning (full_text, page_count)."""
        data = self.extract_text_and_layout(file_path)
        return data["full_text"], data["page_count"]


# Global singleton instance for easy import
paddle_ocr_service = PaddleOCRService()


def extract_text_from_image(file_source: Union[str, Path, Any], lang: str = "en") -> str:
    """
    Extract text content from an invoice image using PaddleOCR 3.x pipeline API.

    Args:
        file_source: Path to the image file, Path object, or file-like object / buffer.
        lang: Language for OCR recognition (default 'en').

    Returns:
        str: Cleaned, extracted text from the image.
    """
    ocr = paddle_ocr_service if lang == "en" else PaddleOCRService(lang=lang)
    temp_file_path = None

    try:
        if isinstance(file_source, (str, Path)) and os.path.exists(str(file_source)):
            image_path = str(file_source)
        else:
            try:
                disk_path = file_source.path
            except (NotImplementedError, AttributeError, ValueError):
                disk_path = None

            if disk_path and os.path.exists(disk_path):
                image_path = disk_path
            else:
                with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as tmp:
                    if hasattr(file_source, "read"):
                        content = file_source.read()
                        if hasattr(file_source, "seek"):
                            file_source.seek(0)
                        tmp.write(content)
                    elif isinstance(file_source, bytes):
                        tmp.write(file_source)
                    temp_file_path = tmp.name
                image_path = temp_file_path

        data = ocr.extract_text_and_layout(image_path)
        return data["full_text"]

    finally:
        if temp_file_path and os.path.exists(temp_file_path):
            try:
                os.remove(temp_file_path)
            except OSError:
                pass


def process_document_ocr(
    document: Any,
    lang: str = "en",
    service: Optional[PaddleOCRService] = None,
) -> Dict[str, Any]:
    """
    Service function to extract text from an InvoiceDocument using PaddleOCR 3.x
    and persist results to PostgreSQL.
    """
    from django.utils import timezone
    # pyrefly: ignore [missing-import]
    from ..models import InvoiceDocument

    if isinstance(document, int):
        document = InvoiceDocument.objects.get(pk=document)

    if not document.file:
        raise ValueError(f"Document ID {document.id} does not have an attached file.")

    document.status = InvoiceDocument.ProcessingStatus.PROCESSING
    document.save(update_fields=["status"])

    ocr = service or (paddle_ocr_service if lang == "en" else PaddleOCRService(lang=lang))
    temp_file_path = None

    try:
        try:
            disk_path = document.file.path
        except (NotImplementedError, AttributeError, ValueError):
            disk_path = None

        if disk_path and os.path.exists(disk_path):
            file_to_process = disk_path
        else:
            suffix = os.path.splitext(document.file_name or "doc")[1] or ".bin"
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
                document.file.open("rb")
                tmp.write(document.file.read())
                document.file.close()
                temp_file_path = tmp.name
            file_to_process = temp_file_path

        ocr_result = ocr.extract_text_and_layout(file_to_process)
        extracted_text = ocr_result["full_text"]
        page_count = ocr_result["page_count"]
        engine_name = ocr_result.get("source") or "paddleocr_3.x"

        document.ocr_extracted_text = extracted_text
        document.status = InvoiceDocument.ProcessingStatus.COMPLETED
        document.processed_at = timezone.now()

        existing_meta = document.ai_raw_data or {}
        existing_meta.update({
            "extraction_engine": engine_name,
            "extraction_type": "scanned_ocr",
            "page_count": page_count,
            "character_count": len(extracted_text),
            "word_count": len(extracted_text.split()),
            "total_lines": ocr_result["total_lines"],
            "average_confidence": ocr_result["average_confidence"],
            "pages": ocr_result["pages"],
        })
        document.ai_raw_data = existing_meta

        document.save(update_fields=["ocr_extracted_text", "status", "processed_at", "ai_raw_data"])

        return {
            "success": True,
            "document_id": document.id,
            "file_name": document.file_name,
            "engine": engine_name,
            "page_count": page_count,
            "total_lines": ocr_result["total_lines"],
            "character_count": len(extracted_text),
            "average_confidence": ocr_result["average_confidence"],
            "extracted_text": extracted_text,
        }

    except Exception as exc:
        logger.error(f"Error processing document {document.id} with PaddleOCR: {exc}", exc_info=True)
        document.status = InvoiceDocument.ProcessingStatus.FAILED
        document.processed_at = timezone.now()

        existing_meta = document.ai_raw_data or {}
        existing_meta.update({
            "extraction_error": str(exc),
            "extraction_engine": "paddleocr_3.x",
        })
        document.ai_raw_data = existing_meta
        document.save(update_fields=["status", "processed_at", "ai_raw_data"])

        return {
            "success": False,
            "document_id": document.id,
            "file_name": document.file_name,
            "error": str(exc),
        }

    finally:
        if temp_file_path and os.path.exists(temp_file_path):
            try:
                os.remove(temp_file_path)
            except OSError:
                pass
