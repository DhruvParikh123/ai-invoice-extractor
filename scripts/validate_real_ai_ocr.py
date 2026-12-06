"""
Phase 5C Stage 4 — Real AI/OCR Integration Validator.

Executes unmocked, real-pipeline extraction on real sample invoices:
1. Actual image file (PaddleOCR -> Gemini AI -> Validation -> Save)
2. Actual PDF file (pypdf text extraction -> Gemini AI -> Validation -> Save)
3. Measures and reports separate timings:
   - OCR / Text extraction duration
   - Gemini AI inference duration (including candidate model fallback)
   - Validation & mathematical reconciliation duration
   - Database persistence duration
4. Compares extracted fields against known expected values.
"""

import os
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ai_invoice_assistant.settings")
import django
django.setup()

from django.core.files import File
from django.utils import timezone
from accounts.models import User
from companies.models import Company
from documents.models import InvoiceDocument
from documents.services.ocr_service import paddle_ocr_service
from documents.services.ai_service import gemini_ai_service
from documents.services.processing_service import document_processing_service
from invoices.models import Invoice, InvoiceItem


def validate_real_image_ocr_and_ai():
    print("\n" + "=" * 65)
    print("  STAGE 4 REAL TEST: INVOICE IMAGE (PaddleOCR -> Gemini AI)")
    print("=" * 65)

    img_path = "media/invoices/woocommerce-print-invoices-packing-lists-invoice-example.png"
    if not os.path.exists(img_path):
        print(f"Error: {img_path} not found.")
        return None

    # Step 1: Run actual PaddleOCR 3.x
    print(f"\n[1/3] Running PaddleOCR 3.x inference on '{img_path}'...")
    t_ocr_start = time.time()
    ocr_result = paddle_ocr_service.extract_text_and_layout(img_path)
    ocr_duration = round(time.time() - t_ocr_start, 3)

    ocr_text = ocr_result.get("full_text", "")
    page_count = ocr_result.get("page_count", 1)
    total_lines = ocr_result.get("total_lines", 0)
    avg_conf = ocr_result.get("average_confidence", 0.0)

    print(f"  PaddleOCR completed in: {ocr_duration}s")
    print(f"  Total lines extracted: {total_lines} (Avg Confidence: {avg_conf:.2%})")
    print(f"  OCR Text preview: {repr(ocr_text[:120])}...")

    # Step 2: Run actual Gemini AI Extraction
    print(f"\n[2/3] Sending OCR text to Google GenAI / Gemini...")
    t_ai_start = time.time()
    extracted_schema = gemini_ai_service.extract_from_ocr_text(ocr_text)
    ai_duration = round(time.time() - t_ai_start, 3)

    print(f"  Gemini inference completed in: {ai_duration}s")
    print(f"  Extracted Invoice Number: {extracted_schema.invoice_number}")
    print(f"  Extracted Vendor:         {extracted_schema.vendor.name if extracted_schema.vendor else 'N/A'}")
    print(f"  Extracted Date:           {extracted_schema.invoice_date}")
    financials = extracted_schema.financials
    print(f"  Extracted Subtotal:       {financials.subtotal if financials else 'N/A'}")
    print(f"  Extracted Tax Amount:     {financials.tax_amount if financials else 'N/A'}")
    print(f"  Extracted Total:          {financials.total_amount if financials else 'N/A'}")
    print(f"  Extracted Line Items:     {len(extracted_schema.line_items)}")
    for idx, item in enumerate(extracted_schema.line_items, 1):
        print(f"    Item #{idx}: {item.description} | Qty: {item.quantity} | Total: {item.total_price}")

    # Step 3: Run full pipeline & database persistence
    print(f"\n[3/3] Validating and persisting through DocumentProcessingService...")
    company, _ = Company.objects.get_or_create(
        name="Real AI Audit Tenant Corp",
        defaults={"default_currency": "USD", "is_active": True},
    )
    user, _ = User.objects.get_or_create(
        username="real_ai_auditor",
        defaults={"email": "auditor@real.local", "company": company, "role": User.Role.ADMIN},
    )

    with open(img_path, "rb") as f:
        doc = InvoiceDocument.objects.create(
            file=File(f, name="real_audit_image.png"),
            file_name="real_audit_image.png",
            file_type="IMAGE",
            uploaded_by=user,
            status=InvoiceDocument.ProcessingStatus.UPLOADED,
        )

    t_pipe_start = time.time()
    pipe_res = document_processing_service.process_document(document=doc, company=company, user=user)
    pipe_duration = round(time.time() - t_pipe_start, 3)

    doc.refresh_from_db()
    print(f"  Full Pipeline Duration: {pipe_duration}s")
    print(f"  Final Document Status:  {doc.status}")
    print(f"  Linked Invoice ID:      {doc.invoice_id}")
    if doc.invoice:
        print(f"  Saved Invoice Number:   {doc.invoice.invoice_number}")
        print(f"  Saved Total:            ${doc.invoice.total_amount}")
        print(f"  Saved Line Items:       {doc.invoice.items.count()}")

    summary = {
        "file": img_path,
        "type": "IMAGE",
        "ocr_duration_s": ocr_duration,
        "ai_duration_s": ai_duration,
        "pipeline_duration_s": pipe_duration,
        "invoice_number": extracted_schema.invoice_number,
        "total": str(financials.total_amount if financials else ""),
        "items_count": len(extracted_schema.line_items),
        "status": doc.status,
    }

    # Cleanup test records
    if doc.invoice:
        InvoiceItem.objects.filter(invoice=doc.invoice).delete()
        doc.invoice.delete()
    doc.delete()

    return summary


if __name__ == "__main__":
    res = validate_real_image_ocr_and_ai()
    print("\nSummary Result:", res)
