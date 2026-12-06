"""
Test AI Extraction on PaddleOCR Output.

Workflow:
1. Runs PaddleOCR to extract text from media/invoices/test_invoice.png
2. Passes raw OCR text to GeminiAIService
3. Validates structured extraction against InvoiceExtractionSchema
"""

import os
import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ai_invoice_assistant.settings")
django.setup()

from documents.services.ocr_service import extract_text_from_image
from documents.services.ai_service import extract_invoice_from_ocr_text

IMAGE_PATH = "media/invoices/woocommerce-print-invoices-packing-lists-invoice-example.png"

print("=" * 70)
print("Step 1: Running PaddleOCR on Invoice Image")
print("=" * 70)

ocr_text = extract_text_from_image(IMAGE_PATH)

print(f"Extracted OCR Text ({len(ocr_text)} characters):")
print("-" * 70)
print(ocr_text)
print("-" * 70)

if not ocr_text.strip():
    print("OCR Failed: No text extracted.")
    exit(1)

print("\n" + "=" * 70)
print("Step 2: Passing OCR Output to Gemini AI Service")
print("=" * 70)

invoice_data = extract_invoice_from_ocr_text(ocr_text)

print("\n--- Structured AI Extraction Result ---")
print(f"Invoice Number: {invoice_data.invoice_number}")
print(f"Invoice Date:   {invoice_data.invoice_date}")
print(f"Due Date:       {invoice_data.due_date}")

if invoice_data.vendor:
    print(f"\nVendor:")
    print(f"  Name:    {invoice_data.vendor.name}")
    print(f"  Address: {invoice_data.vendor.address}")
    print(f"  Email:   {invoice_data.vendor.email}")

if invoice_data.customer:
    print(f"\nCustomer (Bill To):")
    print(f"  Name:    {invoice_data.customer.name}")
    print(f"  Address: {invoice_data.customer.address}")
    print(f"  Email:   {invoice_data.customer.email}")

print(f"\nLine Items ({len(invoice_data.line_items)} items):")
for idx, item in enumerate(invoice_data.line_items, 1):
    print(f"  {idx}. {item.description} | Qty: {item.quantity} | Unit Price: {item.unit_price} | Total: {item.total_price}")

if invoice_data.financials:
    print(f"\nFinancial Totals:")
    print(f"  Currency: {invoice_data.financials.currency}")
    print(f"  Subtotal: {invoice_data.financials.subtotal}")
    print(f"  Tax:      {invoice_data.financials.tax_amount} ({invoice_data.financials.tax_rate})")
    print(f"  Shipping: {invoice_data.financials.shipping_amount}")
    print(f"  Total:    {invoice_data.financials.total_amount}")

if invoice_data.payment:
    print(f"\nPayment Info:")
    print(f"  Terms:  {invoice_data.payment.payment_terms}")
    print(f"  Status: {invoice_data.payment.paid_status}")

if invoice_data.notes:
    print(f"\nNotes: {invoice_data.notes}")

print("\n" + "=" * 70)
if invoice_data.invoice_number or len(invoice_data.line_items) > 0:
    print("AI EXTRACTION TEST PASSED")
else:
    print("AI EXTRACTION TEST FAILED")
print("=" * 70)
