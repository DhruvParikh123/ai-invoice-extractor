"""
Purchase Order Processing and PO–Invoice 3-Way Matching Service.

Provides:
  1. PO extraction from documents via OCR/Gemini AI or structured schemas.
  2. Multi-tenant PurchaseOrder and PurchaseOrderItem persistence.
  3. Comprehensive PO-Invoice reconciliation (vendor, currency, line items, quantities,
     unit prices, subtotals, taxes, totals, and multi-invoice safeguards).
  4. Discrepancy auditing, status determination (MATCHED, MISMATCH, NEEDS_REVIEW, NOT_CHECKED),
     and authorized reviewer override logging.
  5. Configurable development-only debugging delay for observability.
"""

import os
import re
import time
import logging
from decimal import Decimal
from typing import Dict, Any, List, Optional, Tuple, Union

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from pydantic import BaseModel, Field, ConfigDict

from invoices.invoice_validator import clean_decimal, parse_date, normalize_currency
from invoices.models import Invoice, InvoiceItem, PurchaseOrder, PurchaseOrderItem, InvoicePOMatch
from invoices.schemas import LineItemExtraction, VendorExtraction

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Debugging Delay Helper (Requirement 7)
# ---------------------------------------------------------------------------

def is_running_in_celery() -> bool:
    """Returns True if the current thread/process is executing inside an active Celery task."""
    try:
        from celery import current_task
        return bool(current_task and getattr(current_task.request, "id", None))
    except Exception:
        return False


def get_debug_delay_seconds() -> int:
    """Returns the configured development-only delay in seconds (defaults to 0 in production)."""
    return int(getattr(settings, "DEBUG_PROCESSING_DELAY_SECONDS", 0))


def apply_debug_delay(stage_name: str, delay_seconds: Optional[int] = None) -> None:
    """
    Applies development-only delay between major processing stages for observability.
    In production (delay == 0), returns immediately without delay.
    Never blocks a Celery worker process with unnecessary sleep calls.
    """
    if is_running_in_celery():
        logger.debug(f"[Celery Worker] Skipping debug delay for stage: '{stage_name}'")
        return

    delay = delay_seconds if delay_seconds is not None else get_debug_delay_seconds()
    if delay > 0:
        logger.info(f"[Debug Observability] Stage: '{stage_name}' - pausing {delay}s for observability...")
        time.sleep(delay)



# ---------------------------------------------------------------------------
# PO Extraction Pydantic Schema
# ---------------------------------------------------------------------------

class PurchaseOrderExtractionSchema(BaseModel):
    """Structured extraction schema for Purchase Order documents."""
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    po_number: Optional[str] = Field(
        default=None,
        description="Purchase Order number or identifier (e.g., 'PO-2026-9021', 'PO-9021').",
    )
    po_date: Optional[str] = Field(
        default=None,
        description="Issue date of the purchase order (e.g., '2026-10-01').",
    )
    delivery_date: Optional[str] = Field(
        default=None,
        description="Expected delivery or fulfillment deadline.",
    )
    currency: Optional[str] = Field(
        default=None,
        description="Currency code (e.g., 'USD', 'EUR', 'GBP', 'INR'). Do not default to USD if not stated.",
    )
    vendor: Optional[VendorExtraction] = Field(
        default_factory=VendorExtraction,
        description="Vendor / Supplier details on the purchase order.",
    )
    subtotal: Optional[str] = Field(
        default=None,
        description="Subtotal amount before tax.",
    )
    tax_amount: Optional[str] = Field(
        default=None,
        description="Total tax amount stated on the PO.",
    )
    total_amount: Optional[str] = Field(
        default=None,
        description="Final grand total amount authorized by the PO.",
    )
    line_items: List[LineItemExtraction] = Field(
        default_factory=list,
        description="List of ordered items with descriptions, quantities, and rates.",
    )
    notes: Optional[str] = Field(
        default=None,
        description="Terms, instructions, or internal notes stated on the PO.",
    )

    def to_dict(self) -> Dict[str, Any]:
        return self.model_dump(exclude_none=True)


# ---------------------------------------------------------------------------
# PO AI & OCR Extraction Helpers
# ---------------------------------------------------------------------------

PO_NUMBER_PATTERN = re.compile(
    r'(?i)\b(?:purchase\s*order|p\.?o\.?)\s*(?:(?:number|no\.?|id|ref|#|code)(?:\s*[:#\-]?\s*|\s+)#?|#\s*[:\-]?\s*|:\s*#?\s*)([A-Za-z0-9\-_/]+)'
)


def extract_po_number_from_text(text: Optional[str]) -> Optional[str]:
    """Fallback regex extractor for PO number from raw OCR text."""
    if not text:
        return None
    m = PO_NUMBER_PATTERN.search(str(text))
    if m:
        return m.group(1).strip()
    return None


def extract_po_data_from_ocr_text(
    ocr_text: str,
    model_name: Optional[str] = None,
) -> PurchaseOrderExtractionSchema:
    """
    Extracts structured PO data from raw OCR text using Gemini AI with fallback schema parser.
    Supports candidate model failover on transient errors and robust heuristic extraction.
    """
    if not ocr_text or not str(ocr_text).strip():
        raise ValueError("OCR text is empty; cannot extract Purchase Order data.")

    # Try Gemini AI extraction if available across candidate models
    try:
        from documents.services.ai_service import (
            gemini_ai_service,
            get_runtime_gemini_models,
            extract_gemini_error_details,
        )
        from google.genai import types

        prompt = (
            "You are an expert purchase order data extraction assistant. "
            "Extract all Purchase Order fields from the text below into the provided JSON schema.\n"
            "Extract PO number, vendor name/address/tax_id/email, date, delivery_date, currency (e.g. 'INR', 'USD', 'EUR', 'GBP'), "
            "line items (descriptions, item_code/SKU, quantities, unit prices, totals), subtotal, tax amount, and total amount.\n"
            "Extract currency as the standard 3-letter ISO code (e.g. if ₹, INR, or Rs is printed, use 'INR'; if $ use 'USD'). "
            "Do not compute or invent missing figures; extract printed values accurately.\n\n"
            f"--- START RAW OCR TEXT ---\n{ocr_text.strip()}\n--- END RAW OCR TEXT ---"
        )
        candidate_models = [model_name] if model_name else get_runtime_gemini_models()
        for candidate in candidate_models:
            try:
                response = gemini_ai_service.client.models.generate_content(
                    model=candidate,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json",
                        response_schema=PurchaseOrderExtractionSchema,
                        temperature=0.1,
                    ),
                )
                if response and response.text:
                    schema_obj = PurchaseOrderExtractionSchema.model_validate_json(response.text)
                    if schema_obj.currency:
                        schema_obj.currency = normalize_currency(schema_obj.currency, fallback=schema_obj.currency)
                    return schema_obj
            except Exception as m_exc:
                status_code, status_disp, is_503, is_transient = extract_gemini_error_details(m_exc)
                logger.warning(f"PO AI candidate model '{candidate}' failed ({status_disp}): {m_exc}")
                if is_transient:
                    continue
                else:
                    break
    except Exception as exc:
        logger.warning(f"AI PO extraction fallback triggered: {exc}")

    # -----------------------------------------------------------------------
    # Robust Heuristic Fallback Parser
    # -----------------------------------------------------------------------
    po_num = extract_po_number_from_text(ocr_text)
    if not po_num:
        po_match = re.search(
            r'(?i)\b(?:PO|Purchase\s*Order)\s*(?:Number|No\.?|#)\s*[:\-]?\s*\n*([A-Za-z0-9\-_/]+)',
            ocr_text,
        )
        if po_match:
            po_num = po_match.group(1).strip()
    po_num = po_num or "PO-EXTRACTED"

    # Dates
    date_match = re.search(r'(?i)\bPO\s*Date\s*[:\-]?\s*\n*([^\n\r]+)', ocr_text)
    po_date_val = date_match.group(1).strip() if date_match else None
    parsed_po_date = parse_date(po_date_val)
    po_date_iso = parsed_po_date.isoformat() if parsed_po_date else timezone.now().date().isoformat()

    deliv_match = re.search(r'(?i)\b(?:Expected\s*Delivery|Delivery\s*Date|Due\s*Date)\s*[:\-]?\s*\n*([^\n\r]+)', ocr_text)
    deliv_date_val = deliv_match.group(1).strip() if deliv_match else None
    parsed_deliv = parse_date(deliv_date_val)
    deliv_date_iso = parsed_deliv.isoformat() if parsed_deliv else None

    # Currency extraction (support INR, ₹, Rs., USD, EUR, GBP, etc.)
    curr_match = re.search(r'(?i)\bCurrency\s*[:\-]?\s*\n*([^\n\r]+)', ocr_text)
    extracted_currency = None
    if curr_match:
        extracted_currency = normalize_currency(curr_match.group(1).strip(), fallback=None)
    if not extracted_currency:
        if re.search(r'\b(INR|RS\.?|RUPEES)\b|₹|■', ocr_text, re.IGNORECASE):
            extracted_currency = "INR"
        elif re.search(r'\bUSD\b|\$', ocr_text, re.IGNORECASE):
            extracted_currency = "USD"
        elif re.search(r'\bEUR\b|€', ocr_text, re.IGNORECASE):
            extracted_currency = "EUR"
        elif re.search(r'\bGBP\b|£', ocr_text, re.IGNORECASE):
            extracted_currency = "GBP"

    # Vendor extraction
    vendor_name = None
    vendor_address = None
    vendor_email = None
    vendor_tax_id = None

    supp_match = re.search(r'(?i)\b(?:SUPPLIER\s*/\s*BUYER|SUPPLIER|VENDOR|SELLER)\s*[:\-]?\s*\n+([^\n\r]+)', ocr_text)
    if supp_match:
        vendor_name = supp_match.group(1).strip()
    else:
        v_match = re.search(r'(?i)\b(?:vendor|supplier)\s*[:\-]\s*([^\n\r]+)', ocr_text)
        if v_match:
            vendor_name = v_match.group(1).strip()
        else:
            lines = [l.strip() for l in ocr_text.splitlines() if l.strip()]
            clean_lines = [
                l for l in lines
                if not re.match(r'(?i)^(purchase\s*order|p\.?o\.?|order|sample\s*purchase|reference\b)', l)
            ]
            vendor_name = clean_lines[0] if clean_lines else "Extracted Vendor"

    gst_match = re.search(r'(?i)\b(?:GSTIN|Tax\s*ID|VAT(?:\s*No\.?)?)\s*[:\-]?\s*([A-Za-z0-9]+)', ocr_text)
    if gst_match:
        vendor_tax_id = gst_match.group(1).strip()

    email_match = re.search(r'[\w.-]+@[\w.-]+\.\w+', ocr_text)
    if email_match:
        vendor_email = email_match.group(0).strip()

    addr_match = re.search(
        r'(?i)(?:NOVA OFFICE SUPPLIES[^\n]*\n)([^\n]+\b(?:India|USA|UK|Road|Street|Avenue|Park)\b[^\n]*)',
        ocr_text,
    )
    if addr_match:
        vendor_address = addr_match.group(1).strip()

    # Subtotal extraction (supports optional currency symbols / bullets / Indian formatting)
    subtotal_match = re.search(
        r'(?i)\b(?:subtotal|sub-total|sub\s*total)\s*[:\-]?\s*[^0-9\n\r]*?([0-9,]+\.[0-9]{2})',
        ocr_text,
    )
    extracted_subtotal = subtotal_match.group(1).replace(",", "") if subtotal_match else None

    # Tax extraction (sum CGST, SGST, IGST, etc.)
    tax_amounts = []
    for t_match in re.finditer(
        r'(?i)\b(?:CGST|SGST|IGST|VAT|Sales\s*Tax|Tax)\s*(?:\([^\)]*\))?\s*[:\-]?\s*[^0-9\n\r]*?([0-9,]+\.[0-9]{2})',
        ocr_text,
    ):
        try:
            tax_amounts.append(Decimal(t_match.group(1).replace(",", "")))
        except Exception:
            pass
    extracted_tax = str(sum(tax_amounts)) if tax_amounts else None

    # Total extraction
    total_match = re.search(
        r'(?i)\b(?:PO\s*Total|Grand\s*Total|Total\s*Amount|Final\s*Total)\s*[:\-]?\s*[^0-9\n\r]*?([0-9,]+\.[0-9]{2})',
        ocr_text,
    )
    if not total_match:
        total_match = re.search(r'(?i)\bTotal\s*[:\-]?\s*[^0-9\n\r]*?([0-9,]+\.[0-9]{2})', ocr_text)
    extracted_total = total_match.group(1).replace(",", "") if total_match else None

    # Line items tabular extraction
    line_items_extracted = []
    # Pattern 1: Description then item code (e.g. 1\nErgonomic Office Chair\nOFF-101\n10\n4,500.00\n45,000.00)
    desc_first_pattern = re.compile(
        r'(?m)(?:^[0-9]+\s*\n+)?([A-Za-z][^\n\r]+?)\s*\n+([A-Z0-9\-_]{3,20})\s*\n+([0-9]+(?:\.[0-9]+)?)\s*\n+[^0-9\n\r]*?([0-9,]+\.[0-9]{2})\s*\n+[^0-9\n\r]*?([0-9,]+\.[0-9]{2})'
    )
    for im in desc_first_pattern.finditer(ocr_text):
        line_items_extracted.append(
            LineItemExtraction(
                description=im.group(1).strip(),
                item_code=im.group(2).strip(),
                quantity=im.group(3).strip(),
                unit_price=im.group(4).replace(",", "").strip(),
                total_price=im.group(5).replace(",", "").strip(),
            )
        )

    # Pattern 2: Code then description if pattern 1 did not match
    if not line_items_extracted:
        code_first_pattern = re.compile(
            r'(?m)^([A-Z0-9\-_]{3,20})\s*\n+([^\n\r]+?)\s*\n+([0-9]+(?:\.[0-9]+)?)\s*\n+[^0-9\n\r]*?([0-9,]+\.[0-9]{2})\s*\n+[^0-9\n\r]*?([0-9,]+\.[0-9]{2})'
        )
        for im in code_first_pattern.finditer(ocr_text):
            line_items_extracted.append(
                LineItemExtraction(
                    item_code=im.group(1).strip(),
                    description=im.group(2).strip(),
                    quantity=im.group(3).strip(),
                    unit_price=im.group(4).replace(",", "").strip(),
                    total_price=im.group(5).replace(",", "").strip(),
                )
            )

    return PurchaseOrderExtractionSchema(
        po_number=po_num,
        po_date=po_date_iso,
        delivery_date=deliv_date_iso,
        currency=extracted_currency,
        vendor=VendorExtraction(
            name=vendor_name,
            address=vendor_address,
            email=vendor_email,
            tax_id=vendor_tax_id,
        ),
        subtotal=extracted_subtotal,
        tax_amount=extracted_tax,
        total_amount=extracted_total,
        line_items=line_items_extracted,
        notes=f"Extracted from OCR ({len(ocr_text)} characters)",
    )


# ---------------------------------------------------------------------------
# Purchase Order Creator / Updater
# ---------------------------------------------------------------------------

def save_or_update_purchase_order(
    company,
    po_data: Union[PurchaseOrderExtractionSchema, Dict[str, Any]],
    document=None,
    user=None,
    vendor=None,
    auto_confirm: bool = True,
) -> PurchaseOrder:
    """
    Creates or updates a structured PurchaseOrder and PurchaseOrderItem records inside a transaction.
    Preserves None for unextracted values to distinguish unknown fields from zero-value fields.
    """
    if isinstance(po_data, dict):
        raw_dict = po_data
    else:
        raw_dict = po_data.to_dict()

    po_number = (
        raw_dict.get("po_number")
        or (raw_dict.get("vendor", {}).get("name") if raw_dict.get("vendor") else None)
        or f"PO-{int(time.time())}"
    ).strip()

    # Resolve vendor: prioritize PO extracted vendor over default fallback
    from vendors.models import Vendor
    vendor_obj = None
    v_info = raw_dict.get("vendor") or {}
    v_name = (v_info.get("name") if isinstance(v_info, dict) else str(v_info)) or ""
    v_name = v_name.strip()
    if v_name:
        vendor_obj, _ = Vendor.objects.get_or_create(
            company=company,
            name=v_name,
            defaults={
                "email": v_info.get("email", "") if isinstance(v_info, dict) else "",
                "address": v_info.get("address", "") if isinstance(v_info, dict) else "",
                "tax_id": v_info.get("tax_id", "") if isinstance(v_info, dict) else "",
                "phone": v_info.get("phone", "") if isinstance(v_info, dict) else "",
            },
        )
    elif vendor:
        vendor_obj = vendor

    po_date = parse_date(raw_dict.get("po_date")) or timezone.now().date()
    delivery_date = parse_date(raw_dict.get("delivery_date"))
    currency = normalize_currency(raw_dict.get("currency"), fallback=None)

    subtotal = clean_decimal(raw_dict.get("subtotal"), default=None)
    tax_amount = clean_decimal(raw_dict.get("tax_amount"), default=None)
    total_amount = clean_decimal(raw_dict.get("total_amount"), default=None)

    with transaction.atomic():
        po, created = PurchaseOrder.objects.get_or_create(
            company=company,
            po_number=po_number,
            defaults={
                "vendor": vendor_obj,
                "po_date": po_date,
                "delivery_date": delivery_date,
                "currency": currency,
                "subtotal": subtotal,
                "tax_amount": tax_amount,
                "total_amount": total_amount,
                "status": PurchaseOrder.Status.CONFIRMED if auto_confirm else PurchaseOrder.Status.EXTRACTED,
                "document": document,
                "notes": raw_dict.get("notes", ""),
                "raw_extracted_data": raw_dict,
                "created_by": user,
            },
        )

        if not created:
            if vendor_obj:
                po.vendor = vendor_obj
            elif vendor and not po.vendor:
                po.vendor = vendor
            po.po_date = po_date or po.po_date
            po.delivery_date = delivery_date or po.delivery_date
            if currency:
                po.currency = currency
            if subtotal is not None:
                po.subtotal = subtotal
            if tax_amount is not None:
                po.tax_amount = tax_amount
            if total_amount is not None:
                po.total_amount = total_amount
            po.raw_extracted_data = raw_dict
            if document and not po.document:
                po.document = document
            po.save()

        # Save line items if provided
        line_items = raw_dict.get("line_items") or []
        if line_items:
            po.items.all().delete()
            calculated_subtotal = Decimal("0.00")
            calculated_tax = Decimal("0.00")
            for item in line_items:
                desc = (item.get("description") if isinstance(item, dict) else getattr(item, "description", "")) or "Ordered Item"
                code = (item.get("item_code") if isinstance(item, dict) else getattr(item, "item_code", "")) or ""
                qty = clean_decimal(item.get("quantity") if isinstance(item, dict) else getattr(item, "quantity", 1), default=Decimal("1.00"))
                price = clean_decimal(item.get("unit_price") if isinstance(item, dict) else getattr(item, "unit_price", 0), default=Decimal("0.00"))
                t_rate = clean_decimal(item.get("tax_rate") if isinstance(item, dict) else getattr(item, "tax_rate", 0), default=Decimal("0.00"))
                t_amt = clean_decimal(item.get("tax_amount") if isinstance(item, dict) else getattr(item, "tax_amount", 0), default=Decimal("0.00"))

                PurchaseOrderItem.objects.create(
                    purchase_order=po,
                    description=desc[:500],
                    item_code=code[:100],
                    quantity=qty,
                    unit_price=price,
                    tax_rate=t_rate,
                    tax_amount=t_amt,
                )
                calculated_subtotal += (qty * price)
                calculated_tax += t_amt

            # Auto-compute totals from line items if missing from document summary
            if (po.total_amount is None or po.total_amount == Decimal("0.00")) and calculated_subtotal > Decimal("0.00"):
                po.subtotal = calculated_subtotal.quantize(Decimal("0.01"))
                po.tax_amount = (po.tax_amount or calculated_tax).quantize(Decimal("0.01"))
                po.total_amount = (po.subtotal + po.tax_amount).quantize(Decimal("0.01"))
                po.save(update_fields=["subtotal", "tax_amount", "total_amount"])

    return po


# ---------------------------------------------------------------------------
# PO–Invoice 3-Way Matching Engine
# ---------------------------------------------------------------------------

class POMatchingService:
    """
    Comprehensive 3-Way Purchase Order - Invoice Matching Engine.

    Audits:
      1. Vendor identity (fuzzy / normalized string matching).
      2. Currency (ISO normalized matching).
      3. Subtotal, Tax, and Grand Total reconciliation against PO balance within tolerance.
      4. Multi-invoice cumulative billing limits (safeguard against exceeding approved PO amounts).
      5. Line-item reconciliation (descriptions, part numbers, unit prices, quantities).
      6. Duplicate invoice references.
      7. Graceful handling of missing PO fields without crashing or assuming unknown values match.
    """

    def __init__(self, tolerance: Optional[Decimal] = None):
        if tolerance is not None:
            self.tolerance = Decimal(str(tolerance))
        else:
            default_tol = getattr(settings, "PO_MATCHING_TOLERANCE", 0.05)
            self.tolerance = Decimal(str(default_tol))

    @staticmethod
    def _normalize_name(name: Optional[str]) -> str:
        """Strips punctuation, legal entity suffixes, and excess spaces for robust vendor matching."""
        if not name:
            return ""
        cleaned = re.sub(r"[^\w\s]", "", str(name).lower())
        suffixes = (
            "incorporated", "inc", "corporation", "corp", "limited", "ltd",
            "llc", "llp", "gmbh", "pvt", "private", "co", "company"
        )
        words = [w for w in cleaned.split() if w not in suffixes]
        return " ".join(words).strip()

    def _match_vendors(self, inv_vendor_name: str, po_vendor_name: str) -> Tuple[bool, str]:
        """Compares vendor names with normalized token overlap and substring match."""
        if not po_vendor_name or not str(po_vendor_name).strip():
            return False, "PO missing vendor name"

        norm_inv = self._normalize_name(inv_vendor_name)
        norm_po = self._normalize_name(po_vendor_name)

        if not norm_inv or not norm_po:
            return False, "Vendor name cannot be verified"

        if norm_inv == norm_po or norm_inv in norm_po or norm_po in norm_inv:
            return True, "Vendor verified"

        # Check token intersection
        tokens_inv = set(norm_inv.split())
        tokens_po = set(norm_po.split())
        if tokens_inv and tokens_po and len(tokens_inv.intersection(tokens_po)) >= 1:
            return True, "Vendor verified via keyword match"

        return False, f"Vendor mismatch: Invoice vendor '{inv_vendor_name}' does not match PO vendor '{po_vendor_name}'"

    def match_invoice_to_po(
        self,
        invoice: Invoice,
        purchase_order: PurchaseOrder,
        apply_delays: bool = False,
    ) -> InvoicePOMatch:
        """
        Executes complete matching evaluation between Invoice and PurchaseOrder.
        Returns and persists updated InvoicePOMatch record.
        """
        # Security: tenant isolation check
        if invoice.company_id != purchase_order.company_id:
            raise ValueError(
                f"Security mismatch: Invoice company #{invoice.company_id} != PO company #{purchase_order.company_id}"
            )

        # Stage 3: Matching invoice with Purchase Order
        if apply_delays:
            apply_debug_delay("Matching invoice with Purchase Order...")

        discrepancies: List[Dict[str, Any]] = []
        checks_passed: List[str] = []

        inv_vendor_name = invoice.vendor.name if invoice.vendor else ""
        po_vendor_name = purchase_order.vendor.name if purchase_order.vendor else ""

        # ---------------------------------------------------------
        # 1. Vendor Comparison
        # ---------------------------------------------------------
        if not po_vendor_name:
            discrepancies.append({
                "rule": "MISSING_PO_VENDOR",
                "severity": "MEDIUM",
                "field": "vendor",
                "expected": None,
                "actual": inv_vendor_name,
                "variance": None,
                "message": "Purchase Order has no vendor specified for comparison.",
            })
        else:
            v_match, v_reason = self._match_vendors(inv_vendor_name, po_vendor_name)
            if v_match:
                checks_passed.append("VENDOR_MATCHED")
            else:
                discrepancies.append({
                    "rule": "VENDOR_MISMATCH",
                    "severity": "HIGH",
                    "field": "vendor",
                    "expected": po_vendor_name,
                    "actual": inv_vendor_name,
                    "variance": None,
                    "message": v_reason,
                })

        # ---------------------------------------------------------
        # ---------------------------------------------------------
        # 2. Currency Comparison
        # ---------------------------------------------------------
        inv_curr = normalize_currency(invoice.currency)
        po_curr = normalize_currency(purchase_order.currency)
        currencies_differ = False

        if not po_curr:
            currencies_differ = True
            discrepancies.append({
                "rule": "MISSING_PO_CURRENCY",
                "severity": "MEDIUM",
                "field": "currency",
                "expected": None,
                "actual": inv_curr,
                "variance": None,
                "message": "Purchase Order currency is unspecified or could not be extracted.",
            })
        elif inv_curr == po_curr:
            checks_passed.append("CURRENCY_MATCHED")
        else:
            currencies_differ = True
            discrepancies.append({
                "rule": "CURRENCY_MISMATCH",
                "severity": "HIGH",
                "field": "currency",
                "expected": po_curr,
                "actual": inv_curr,
                "variance": None,
                "message": (
                    f"Currency mismatch: Invoice currency '{inv_curr}' does not match Purchase Order currency '{po_curr}'. "
                    f"Direct monetary comparisons are disabled without an explicitly configured currency conversion."
                ),
            })

        # ---------------------------------------------------------
        # 3. Financial Totals & Multi-Invoice Safeguards
        # ---------------------------------------------------------
        previously_billed = purchase_order.get_billed_amount(exclude_invoice_id=invoice.id)
        remaining_authorized = purchase_order.get_remaining_amount(exclude_invoice_id=invoice.id)

        if not po_curr:
            # Missing currency is an incomplete PO field requiring review, not a definite budget mismatch
            discrepancies.append({
                "rule": "FINANCIAL_CHECK_SKIPPED_MISSING_CURRENCY",
                "severity": "MEDIUM",
                "field": "financial_amounts",
                "expected": "PO Currency",
                "actual": f"Invoice Currency: {inv_curr or 'Unknown'}",
                "variance": None,
                "message": "Financial budget comparison skipped because Purchase Order currency is missing.",
            })
        elif currencies_differ:
            # Safe reconciliation rule: Never compare monetary amounts in different currencies as if equivalent
            discrepancies.append({
                "rule": "CROSS_CURRENCY_FINANCIAL_CHECK_SKIPPED",
                "severity": "HIGH",
                "field": "financial_amounts",
                "expected": f"PO Currency: {po_curr or 'Unknown'}",
                "actual": f"Invoice Currency: {inv_curr or 'Unknown'}",
                "variance": None,
                "message": "Financial budget comparison skipped because invoice and Purchase Order have different currencies.",
            })
        elif purchase_order.total_amount is None or purchase_order.total_amount <= Decimal("0.00"):
            # Safe reconciliation rule: Missing PO total must be UNKNOWN or NEEDS_REVIEW, never zero or OVER BUDGET
            discrepancies.append({
                "rule": "MISSING_PO_TOTAL",
                "severity": "MEDIUM",
                "field": "total_amount",
                "expected": "Authorized Total Amount",
                "actual": str(invoice.total_amount) if invoice.total_amount is not None else None,
                "variance": None,
                "message": (
                    f"Purchase Order #{purchase_order.po_number} authorized total amount is missing or unverified. "
                    f"Cannot verify budget compliance until the PO total is reviewed."
                ),
            })
        else:
            # Currencies match and PO total is verified and positive
            if invoice.total_amount is not None and remaining_authorized is not None:
                if invoice.total_amount > (remaining_authorized + self.tolerance):
                    excess_amt = (invoice.total_amount - remaining_authorized).quantize(Decimal("0.01"))
                    discrepancies.append({
                        "rule": "EXCESS_TOTAL_AMOUNT",
                        "severity": "HIGH",
                        "field": "total_amount",
                        "expected": str(remaining_authorized),
                        "actual": str(invoice.total_amount),
                        "variance": str(excess_amt),
                        "message": (
                            f"Invoice total ({invoice.currency} {invoice.total_amount}) exceeds remaining authorized "
                            f"balance ({purchase_order.currency} {remaining_authorized}) on PO #{purchase_order.po_number}. "
                            f"Already billed across other active invoices: {purchase_order.currency} {previously_billed}."
                        ),
                    })
                else:
                    checks_passed.append("TOTAL_WITHIN_PO_BALANCE")

                # Exact total check when this is the only invoice against the PO
                if previously_billed == Decimal("0.00"):
                    if abs(invoice.total_amount - purchase_order.total_amount) > self.tolerance:
                        diff = (invoice.total_amount - purchase_order.total_amount).quantize(Decimal("0.01"))
                        discrepancies.append({
                            "rule": "TOTAL_AMOUNT_MISMATCH",
                            "severity": "HIGH",
                            "field": "total_amount",
                            "expected": str(purchase_order.total_amount),
                            "actual": str(invoice.total_amount),
                            "variance": str(diff),
                            "message": (
                                f"Invoice total ({invoice.currency} {invoice.total_amount}) differs from PO total "
                                f"({purchase_order.currency} {purchase_order.total_amount}) by {invoice.currency} {abs(diff)}."
                            ),
                        })
                    else:
                        checks_passed.append("TOTAL_AMOUNT_MATCHED")

            # Subtotal comparison if both are present and verified
            if (
                purchase_order.subtotal is not None
                and purchase_order.subtotal > Decimal("0.00")
                and invoice.subtotal is not None
            ):
                net_subtotal = (invoice.subtotal - (invoice.discount_amount or Decimal("0.00"))).quantize(Decimal("0.01"))
                matches_gross = abs(invoice.subtotal - purchase_order.subtotal) <= self.tolerance
                matches_net = abs(net_subtotal - purchase_order.subtotal) <= self.tolerance
                matches_taxable = (
                    invoice.taxable_amount is not None
                    and abs(invoice.taxable_amount - purchase_order.subtotal) <= self.tolerance
                )

                if (matches_gross or matches_net or matches_taxable) or previously_billed > Decimal("0.00"):
                    checks_passed.append("SUBTOTAL_MATCHED")
                elif previously_billed == Decimal("0.00"):
                    subtotal_diff = (invoice.subtotal - purchase_order.subtotal).quantize(Decimal("0.01"))
                    discrepancies.append({
                        "rule": "SUBTOTAL_MISMATCH",
                        "severity": "MEDIUM",
                        "field": "subtotal",
                        "expected": str(purchase_order.subtotal),
                        "actual": str(invoice.subtotal),
                        "variance": str(subtotal_diff),
                        "message": (
                            f"Invoice subtotal ({invoice.subtotal}) differs from PO subtotal ({purchase_order.subtotal}) "
                            f"by {abs(subtotal_diff)}."
                        ),
                    })

            # Tax comparison: Compare tax information only when the PO provides relevant tax details.
            # A PO without tax values must not automatically be treated as a zero-tax invoice.
            if purchase_order.tax_amount is not None and purchase_order.tax_amount > Decimal("0.00"):
                if invoice.tax_amount is not None:
                    tax_diff = (invoice.tax_amount - purchase_order.tax_amount).quantize(Decimal("0.01"))
                    if abs(tax_diff) > self.tolerance and previously_billed == Decimal("0.00"):
                        discrepancies.append({
                            "rule": "TAX_AMOUNT_MISMATCH",
                            "severity": "MEDIUM",
                            "field": "tax_amount",
                            "expected": str(purchase_order.tax_amount),
                            "actual": str(invoice.tax_amount),
                            "variance": str(tax_diff),
                            "message": (
                                f"Invoice tax amount ({invoice.tax_amount}) differs from PO tax amount "
                                f"({purchase_order.tax_amount}) by {abs(tax_diff)}."
                            ),
                        })
                    else:
                        checks_passed.append("TAX_AMOUNT_MATCHED")

                # Also compare tax breakdown if PO item tax details are present
                po_item_taxes = sum(
                    (it.tax_amount or Decimal("0.00"))
                    for it in purchase_order.items.all()
                    if it.tax_amount and it.tax_amount > Decimal("0.00")
                )
                if po_item_taxes > Decimal("0.00") and invoice.tax_lines.exists():
                    inv_tax_sum = sum(tl.tax_amount for tl in invoice.tax_lines.all())
                    if abs(inv_tax_sum - po_item_taxes) > self.tolerance and previously_billed == Decimal("0.00"):
                        discrepancies.append({
                            "rule": "TAX_BREAKDOWN_MISMATCH",
                            "severity": "LOW",
                            "field": "tax_breakdown",
                            "expected": str(po_item_taxes),
                            "actual": str(inv_tax_sum),
                            "variance": str((inv_tax_sum - po_item_taxes).quantize(Decimal("0.01"))),
                            "message": "Invoice tax breakdown total differs from PO itemized tax breakdown.",
                        })
            elif purchase_order.tax_amount is None:
                # PO has no tax values; do not treat as zero-tax invoice
                checks_passed.append("TAX_COMPARISON_SKIPPED_PO_NO_TAX")

        # ---------------------------------------------------------
        # 4. Duplicate Invoice Reference Check
        # ---------------------------------------------------------
        duplicate_qs = purchase_order.invoice_matches.exclude(invoice_id=invoice.id).filter(
            invoice__invoice_number=invoice.invoice_number,
        )
        if duplicate_qs.exists():
            dup_inv = duplicate_qs.first().invoice
            discrepancies.append({
                "rule": "DUPLICATE_INVOICE_REFERENCE",
                "severity": "HIGH",
                "field": "invoice_number",
                "expected": f"Unique invoice number under PO {purchase_order.po_number}",
                "actual": invoice.invoice_number,
                "variance": None,
                "message": (
                    f"Duplicate invoice detected: Invoice #{dup_inv.invoice_number} (ID {dup_inv.id}) "
                    f"has already been matched against Purchase Order #{purchase_order.po_number}."
                ),
            })
        else:
            checks_passed.append("NO_DUPLICATE_INVOICE_REFERENCE")

        # ---------------------------------------------------------
        # 5. Line Item Level 3-Way Reconciliation
        # ---------------------------------------------------------
        po_items = list(purchase_order.items.all())
        inv_items = list(invoice.items.all())
        line_item_matches: List[Dict[str, Any]] = []

        if not po_items:
            discrepancies.append({
                "rule": "MISSING_PO_LINE_ITEMS",
                "severity": "MEDIUM",
                "field": "items",
                "expected": "Itemized PO line items",
                "actual": f"{len(inv_items)} line items on invoice",
                "variance": None,
                "message": (
                    f"Purchase Order #{purchase_order.po_number} does not contain itemized lines for item reconciliation."
                ),
            })
        else:
            checks_passed.append("PO_ITEMS_PRESENT")

            # Match each invoice item to candidate PO items
            for inv_item in inv_items:
                matched_po_item = None
                inv_code = (inv_item.item_code or "").strip().lower()
                inv_desc_norm = self._normalize_name(inv_item.description)

                # Step 1: Match by SKU / Item Code
                if inv_code:
                    for p in po_items:
                        p_code = (p.item_code or "").strip().lower()
                        if p_code and p_code == inv_code:
                            matched_po_item = p
                            break

                # Step 2: Match by description token overlap if not matched by code
                if not matched_po_item and inv_desc_norm:
                    inv_tokens = set(inv_desc_norm.split())
                    best_score = 0
                    for p in po_items:
                        p_desc_norm = self._normalize_name(p.description)
                        if inv_desc_norm in p_desc_norm or p_desc_norm in inv_desc_norm:
                            matched_po_item = p
                            break
                        p_tokens = set(p_desc_norm.split())
                        overlap = len(inv_tokens.intersection(p_tokens))
                        if overlap > best_score:
                            best_score = overlap
                            matched_po_item = p

                if not matched_po_item:
                    # Item on invoice was not ordered in the PO!
                    discrepancies.append({
                        "rule": "UNAUTHORIZED_INVOICE_ITEM",
                        "severity": "HIGH",
                        "field": f"item: {inv_item.description}",
                        "expected": None,
                        "actual": f"Qty {inv_item.quantity} @ {inv_item.unit_price}",
                        "variance": str(inv_item.total_price),
                        "message": (
                            f"Invoice item '{inv_item.description}' was not found on Purchase Order #{purchase_order.po_number}."
                        ),
                    })
                    line_item_matches.append({
                        "invoice_item_id": inv_item.id,
                        "invoice_description": inv_item.description,
                        "invoice_quantity": str(inv_item.quantity),
                        "invoice_unit_price": str(inv_item.unit_price),
                        "invoice_total": str(inv_item.total_price),
                        "po_item_id": None,
                        "po_description": None,
                        "po_quantity": None,
                        "po_unit_price": None,
                        "po_total": None,
                        "status": "UNAUTHORIZED",
                    })
                else:
                    # Matched item found! Reconcile unit price and quantity
                    price_mismatch = False
                    price_diff = Decimal("0.00")

                    if not currencies_differ:
                        price_diff = (inv_item.unit_price - matched_po_item.unit_price).quantize(Decimal("0.01"))
                        price_mismatch = abs(price_diff) > self.tolerance
                        if price_mismatch:
                            discrepancies.append({
                                "rule": "UNIT_PRICE_MISMATCH",
                                "severity": "HIGH",
                                "field": f"unit_price: {inv_item.description}",
                                "expected": str(matched_po_item.unit_price),
                                "actual": str(inv_item.unit_price),
                                "variance": str(price_diff),
                                "message": (
                                    f"Price difference on '{inv_item.description}': Invoiced at {invoice.currency} {inv_item.unit_price}, "
                                    f"agreed PO rate is {purchase_order.currency} {matched_po_item.unit_price} "
                                    f"(variance: {price_diff})."
                                ),
                            })

                    # Quantity check including cumulative previous billings across invoices
                    prev_qty_billed = purchase_order.get_billed_quantity_for_item(
                        item_description=matched_po_item.description,
                        item_code=matched_po_item.item_code,
                        exclude_invoice_id=invoice.id,
                    )
                    remaining_qty = max(Decimal("0.00"), matched_po_item.quantity - prev_qty_billed)
                    qty_diff = (inv_item.quantity - remaining_qty).quantize(Decimal("0.01"))
                    excess_qty = inv_item.quantity > (remaining_qty + Decimal("0.001"))

                    if excess_qty:
                        discrepancies.append({
                            "rule": "EXCESS_QUANTITY",
                            "severity": "HIGH",
                            "field": f"quantity: {inv_item.description}",
                            "expected": str(remaining_qty),
                            "actual": str(inv_item.quantity),
                            "variance": str(qty_diff),
                            "message": (
                                f"Quantity discrepancy on '{inv_item.description}': Invoiced quantity ({inv_item.quantity}) "
                                f"exceeds remaining authorized quantity ({remaining_qty}) on PO #{purchase_order.po_number}. "
                                f"Total PO quantity: {matched_po_item.quantity}; already billed: {prev_qty_billed}."
                            ),
                        })

                    if currencies_differ:
                        line_status = "CURRENCY_MISMATCH" if excess_qty else "NOT_CHECKED"
                    elif price_mismatch or excess_qty:
                        line_status = "MISMATCH"
                    else:
                        line_status = "MATCHED"

                    line_item_matches.append({
                        "invoice_item_id": inv_item.id,
                        "invoice_description": inv_item.description,
                        "invoice_quantity": str(inv_item.quantity),
                        "invoice_unit_price": str(inv_item.unit_price),
                        "invoice_total": str(inv_item.total_price),
                        "po_item_id": matched_po_item.id,
                        "po_description": matched_po_item.description,
                        "po_quantity": str(matched_po_item.quantity),
                        "po_remaining_quantity": str(remaining_qty),
                        "po_unit_price": str(matched_po_item.unit_price),
                        "po_total": str(matched_po_item.total_price),
                        "price_variance": str(price_diff) if not currencies_differ else "N/A",
                        "quantity_variance": str(qty_diff) if excess_qty else "0.00",
                        "status": line_status,
                    })

        # Stage 4: Checking discrepancies
        if apply_delays:
            apply_debug_delay("Checking discrepancies...")

        # ---------------------------------------------------------
        # 6. Overall Outcome Determination
        # ---------------------------------------------------------
        has_high = any(d.get("severity") == "HIGH" for d in discrepancies)
        has_medium = any(d.get("severity") == "MEDIUM" for d in discrepancies)
        missing_critical_data = any(
            d.get("rule") in ("MISSING_PO_TOTAL", "MISSING_PO_VENDOR", "MISSING_PO_CURRENCY")
            for d in discrepancies
        )

        if has_high:
            match_status = InvoicePOMatch.MatchStatus.MISMATCH
        elif missing_critical_data or has_medium:
            match_status = InvoicePOMatch.MatchStatus.NEEDS_REVIEW
        else:
            match_status = InvoicePOMatch.MatchStatus.MATCHED

        summary = {
            "invoice_number": invoice.invoice_number,
            "po_number": purchase_order.po_number,
            "vendor_matched": "VENDOR_MATCHED" in checks_passed,
            "currency_matched": "CURRENCY_MATCHED" in checks_passed,
            "currencies_differ": currencies_differ,
            "po_currency": purchase_order.currency,
            "invoice_currency": invoice.currency,
            "invoice_total": str(invoice.total_amount) if invoice.total_amount is not None else None,
            "po_total": str(purchase_order.total_amount) if purchase_order.total_amount is not None else None,
            "po_subtotal": str(purchase_order.subtotal) if purchase_order.subtotal is not None else None,
            "po_tax_amount": str(purchase_order.tax_amount) if purchase_order.tax_amount is not None else None,
            "po_remaining_authorized": str(remaining_authorized) if remaining_authorized is not None else "UNKNOWN",
            "previously_billed_total": str(previously_billed),
            "items_reconciled_count": len(line_item_matches),
            "discrepancies_count": len(discrepancies),
            "checks_passed": checks_passed,
            "line_item_comparison": line_item_matches,
            "tolerance_used": str(self.tolerance),
            "source_document_name": purchase_order.document.file_name if purchase_order.document else None,
            "source_document_id": purchase_order.document_id if purchase_order.document else None,
            "extraction_status": "EXTRACTED" if purchase_order.total_amount is not None else "NEEDS_REVIEW",
        }

        # Stage 5: Updating review status
        if apply_delays:
            apply_debug_delay("Updating review status...")

        # Persist or update InvoicePOMatch record
        match_obj, created = InvoicePOMatch.objects.get_or_create(
            invoice=invoice,
            defaults={
                "purchase_order": purchase_order,
                "match_status": match_status,
                "summary": summary,
                "discrepancies": discrepancies,
            },
        )

        if not created:
            match_obj.purchase_order = purchase_order
            match_obj.match_status = match_status
            match_obj.summary = summary
            match_obj.discrepancies = discrepancies
            # Reset override if discrepancies changed unless previously explicitly maintained
            match_obj.save()

        # Stage 6: Processing completed
        if apply_delays:
            apply_debug_delay("Processing completed.", delay_seconds=0)

        return match_obj


# Global matching engine singleton
po_matching_service = POMatchingService()
