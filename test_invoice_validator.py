"""
Test Invoice Validator using the EXACT Gemini AI output received from test_invoice.png.
"""

import json
from invoices.invoice_validator import InvoiceValidator, validate_invoice
from invoices.schemas import InvoiceExtractionSchema

# Exact output returned by Gemini from media/invoices/test_invoice.png
EXACT_GEMINI_OUTPUT = {
    "invoice_number": "0852",
    "invoice_date": "09/01/2019",
    "due_date": "09/02/2019",
    "purchase_order_number": None,
    "vendor": {
        "name": "Joh Doe",
        "address": "8 Elm Street, Cambridge, CB14DH, United Kingdom",
        "phone": None,
        "email": "johndoe@email.com",
        "tax_id": None,
        "website": None,
        "bank_name": None,
        "bank_account_number": None,
        "iban": None,
        "swift_code": None,
    },
    "customer": {
        "name": "Jane Doe",
        "address": "9 Elm Street, London, LB15FH, United Kingdom",
        "phone": None,
        "email": "janedoe@email.com",
        "tax_id": None,
    },
    "shipping_address": None,
    "line_items": [
        {
            "description": "Test product #1",
            "item_code": None,
            "quantity": "1",
            "unit_price": "0",
            "tax_rate": None,
            "tax_amount": None,
            "total_price": "15",
        },
        {
            "description": "Test product #2",
            "item_code": None,
            "quantity": "1",
            "unit_price": "7",
            "tax_rate": None,
            "tax_amount": None,
            "total_price": "18",
        },
        {
            "description": "Test product #3",
            "item_code": None,
            "quantity": "1",
            "unit_price": "14",
            "tax_rate": None,
            "tax_amount": None,
            "total_price": "21",
        },
        {
            "description": "Test product #4",
            "item_code": None,
            "quantity": "1",
            "unit_price": "21",
            "tax_rate": None,
            "tax_amount": None,
            "total_price": "24",
        },
    ],
    "financials": {
        "currency": "$",
        "subtotal": "$100.00",
        "tax_amount": "$10.00",
        "tax_rate": "10%",
        "discount_amount": None,
        "shipping_amount": "$5.00",
        "total_amount": "$115.00",
        "amount_paid": None,
        "balance_due": None,
    },
    "payment": {
        "payment_terms": "Due on receipt",
        "payment_method": None,
        "paid_status": "No",
    },
    "notes": "you for your business.",
}


print("=" * 75)
print("INVOICE VALIDATION AUDIT")
print("Using Exact Gemini Output for Invoice #0852")
print("=" * 75)

validator = InvoiceValidator()
result = validator.validate(EXACT_GEMINI_OUTPUT)

print(f"\nOverall Validation Status: {result.status}")
print(f"Is Valid Document:         {result.is_valid}")
print(f"Confidence Score:          {result.confidence_score:.1f}%")
print(f"Anomalies Detected:        {result.anomalies_detected}")

print("\n" + "-" * 75)
print("1. Checks Passed Successfully:")
print("-" * 75)
for check in result.checks_passed:
    print(f"  [PASS] {check}")

if result.warnings:
    print("\n" + "-" * 75)
    print("2. Warnings / Discrepancies Noted:")
    print("-" * 75)
    for warn in result.warnings:
        print(f"  [WARN] {warn}")

if result.anomalies:
    print("\n" + "-" * 75)
    print("3. Audit Anomalies & Financial Mismatches Flagged:")
    print("-" * 75)
    for a in result.anomalies:
        print(f"  [{a.severity}] Rule: {a.rule}")
        print(f"         Field:    {a.field}")
        print(f"         Expected: {a.expected} | Stated/Actual: {a.actual}")
        print(f"         Details:  {a.message}\n")

print("-" * 75)
print("4. Normalized Clean Data for Database:")
print("-" * 75)
print(json.dumps(result.normalized_data, indent=2))

print("\n" + "=" * 75)
print("VALIDATOR EXECUTION COMPLETED")
print("=" * 75)
