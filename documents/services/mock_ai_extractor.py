"""
Synthetic Load Test Mock AI Extractor.

Extracts structured InvoiceExtractionSchema from synthetic load test invoices
without making external API calls to Google GenAI / Gemini.
Enables controlled, high-concurrency testing of Celery tasks, Redis queues,
database transactions, and multi-tenant isolation without API quota limits.
"""

import re
from decimal import Decimal
from typing import Optional

from invoices.schemas import (
    InvoiceExtractionSchema,
    VendorExtraction,
    CustomerExtraction,
    LineItemExtraction,
    TaxComponentExtraction,
    FinancialTotalsExtraction,
    PaymentInfoExtraction,
)


def extract_mock_invoice_schema(ocr_text: str) -> InvoiceExtractionSchema:
    """
    Parses synthetic invoice text into a complete, valid InvoiceExtractionSchema.
    """
    # 1. Extract Invoice Number
    inv_match = re.search(r"(?:INVOICE(?:\s+NUMBER)?[:\s]+)(INV-[A-Za-z0-9\-_]+)", ocr_text, re.IGNORECASE)
    inv_number = inv_match.group(1).strip() if inv_match else "INV-LT-MOCK-0001"

    # 2. Extract Subtotal, Tax, Total
    subtotal_match = re.search(r"SUBTOTAL[:\s]+\$?([0-9]+(?:\.[0-9]{2})?)", ocr_text, re.IGNORECASE)
    subtotal_str = subtotal_match.group(1) if subtotal_match else "100.00"

    tax_match = re.search(r"TAX(?:\s+AMOUNT)?[:\s]+\$?([0-9]+(?:\.[0-9]{2})?)", ocr_text, re.IGNORECASE)
    tax_str = tax_match.group(1) if tax_match else "10.00"

    total_match = re.search(r"TOTAL(?:\s+AMOUNT)?[:\s]+\$?([0-9]+(?:\.[0-9]{2})?)", ocr_text, re.IGNORECASE)
    total_str = total_match.group(1) if total_match else "110.00"

    # 3. Extract Vendor Name
    vendor_match = re.search(r"VENDOR[:\s]+([^\n\r]+)", ocr_text, re.IGNORECASE)
    vendor_name = vendor_match.group(1).strip() if vendor_match else "LoadTest Vendor Inc"

    # 4. Extract Customer Name
    customer_match = re.search(r"CUSTOMER[:\s]+([^\n\r]+)", ocr_text, re.IGNORECASE)
    customer_name = customer_match.group(1).strip() if customer_match else "Acme Corp Global"

    # Build structured line items and taxes
    line_item = LineItemExtraction(
        description="Enterprise Cloud Tier B Infrastructure",
        quantity="1.00",
        unit_price=subtotal_str,
        tax_rate="10.00%",
        tax_amount=tax_str,
        total_price=subtotal_str,
    )

    tax_component = TaxComponentExtraction(
        tax_type="GST",
        name="GST 10%",
        rate="10%",
        taxable_amount=subtotal_str,
        tax_amount=tax_str,
        is_inclusive=False,
    )

    financials = FinancialTotalsExtraction(
        currency="USD",
        subtotal=subtotal_str,
        taxable_amount=subtotal_str,
        tax_amount=tax_str,
        total_amount=total_str,
    )

    payment_info = PaymentInfoExtraction(
        payment_terms="Net 30",
        payment_method="Bank Transfer",
        paid_status="Unpaid",
    )

    schema = InvoiceExtractionSchema(
        invoice_number=inv_number,
        invoice_date="2026-10-22",
        due_date="2026-11-22",
        confidence_score=99.0,
        vendor=VendorExtraction(
            name=vendor_name,
            address="100 Innovation Way, Suite 400, Tech City, CA 94016",
            email="billing@loadtest-vendor.com",
            phone="+1 (555) 019-9999",
            tax_id="US-EIN-99-9999999",
        ),
        customer=CustomerExtraction(
            name=customer_name,
            address="1 Enterprise Blvd, Silicon Valley, CA",
        ),
        line_items=[line_item],
        tax_components=[tax_component],
        financials=financials,
        payment=payment_info,
        raw_ocr_text=ocr_text,
    )
    return schema
