"""
End-to-end Test for Invoice Saver.

Tests the full pipeline:
  OCR (PaddleOCR 3.x)
   ↓
  Gemini AI (Structured Extraction)
   ↓
  Validation (InvoiceValidator)
   ↓
  Save to Invoice + InvoiceItem + InvoiceDocument
"""

import os
import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ai_invoice_assistant.settings")
django.setup()

from invoices.models import Invoice, InvoiceItem
from documents.models import InvoiceDocument
from companies.models import Company
from vendors.models import Vendor
from invoices.invoice_saver import invoice_saver, process_and_save_invoice, save_validated_invoice
from invoices.invoice_validator import validate_invoice

IMAGE_PATH = "media/invoices/test_invoice.png"

print("=" * 75)
print("TEST 1: Saving Exact Gemini Output to Invoice + InvoiceItem + InvoiceDocument")
print("=" * 75)

# 1. Exact Gemini output from test_ai_extraction.py
gemini_output = {
    "invoice_number": "0852",
    "invoice_date": "09/01/2019",
    "due_date": "09/02/2019",
    "vendor": {
        "name": "Joh Doe",
        "address": "8 Elm Street, Cambridge, CB14DH, United Kingdom",
        "email": "johndoe@email.com",
    },
    "customer": {
        "name": "Jane Doe",
        "address": "9 Elm Street, London, LB15FH, United Kingdom",
        "email": "janedoe@email.com",
    },
    "line_items": [
        {"description": "Test product #1", "quantity": "1", "unit_price": "0", "total_price": "15"},
        {"description": "Test product #2", "quantity": "1", "unit_price": "7", "total_price": "18"},
        {"description": "Test product #3", "quantity": "1", "unit_price": "14", "total_price": "21"},
        {"description": "Test product #4", "quantity": "1", "unit_price": "21", "total_price": "24"},
    ],
    "financials": {
        "currency": "$",
        "subtotal": "$100.00",
        "tax_amount": "$10.00",
        "tax_rate": "10%",
        "shipping_amount": "$5.00",
        "total_amount": "$115.00",
    },
    "payment": {
        "payment_terms": "Due on receipt",
        "paid_status": "No",
    },
    "notes": "you for your business.",
}

# Run Validation
val_result = validate_invoice(gemini_output)

# Save to DB
save_result = save_validated_invoice(
    validation_result=val_result,
    document=None,
    company=None,
    user=None,
)

print(f"Save Success:         {save_result['success']}")
print(f"Invoice ID:           {save_result['invoice_id']}")
print(f"Invoice Number:       {save_result['invoice_number']}")
print(f"Vendor Name:          {save_result['vendor_name']}")
print(f"Company:              {save_result['company_name']}")
print(f"Total Amount:         {save_result['currency']} {save_result['total_amount']}")
print(f"Status:               {save_result['status']}")
print(f"AI Confidence Score:  {save_result['confidence_score']}%")
print(f"Anomaly Detected:     {save_result['anomalies_detected']}")
print(f"Items Count:          {save_result['items_count']}")

# Verify Database Records
saved_invoice = Invoice.objects.get(pk=save_result["invoice_id"])
print("\n--- Verifying Database Records ---")
print(f"Invoice in DB:        {saved_invoice}")
print(f"Line Items in DB:     {saved_invoice.items.count()} items")
for item in saved_invoice.items.all():
    print(f"  - {item.description}: Qty {item.quantity} @ ${item.unit_price} = ${item.total_price}")

print("\n" + "=" * 75)
print("TEST 2: Running Full Pipeline (OCR -> Gemini -> Validation -> Save)")
print(f"Processing File: {IMAGE_PATH}")
print("=" * 75)

pipeline_result = process_and_save_invoice(IMAGE_PATH)

print(f"Pipeline Flow:        {pipeline_result['pipeline']}")
print(f"OCR Characters:       {pipeline_result['ocr']['character_count']}")
print(f"Gemini Invoice No:    {pipeline_result['gemini']['invoice_number']}")
print(f"Validation Status:    {pipeline_result['validation']['status']} ({pipeline_result['validation']['confidence_score']:.1f}%)")
print(f"Saved Invoice ID:     {pipeline_result['saved_records']['invoice_id']}")
print(f"Linked Document ID:   {pipeline_result['saved_records']['document_id']}")

linked_doc = InvoiceDocument.objects.get(pk=pipeline_result["saved_records"]["document_id"])
print(f"\nLinked InvoiceDocument in DB:")
print(f"  Document ID:        {linked_doc.id}")
print(f"  Linked Invoice:     #{linked_doc.invoice.invoice_number} (ID: {linked_doc.invoice.id})")
print(f"  Document Status:    {linked_doc.status}")
print(f"  OCR Text Chars:     {len(linked_doc.ocr_extracted_text)}")
print(f"  Has AI Raw Data:    {'extracted_invoice' in linked_doc.ai_raw_data and 'validation' in linked_doc.ai_raw_data}")

print("\n" + "=" * 75)
print("INVOICE SAVER PIPELINE TEST PASSED SUCCESSFULLY")
print("=" * 75)
