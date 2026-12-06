"""
Invoice Validator Service.

Validates extracted invoice data produced by Gemini AI (conforming to `InvoiceExtractionSchema`).
Performs:
1. Mathematical reconciliation (line items vs. subtotal, tax calculations, grand totals).
2. Data completeness and structure verification.
3. Date ordering and sanity checks.
4. Anomaly and discrepancy detection with severity ratings.
5. Normalization into typed Decimals and dates ready for database persistence.
"""

import re
import logging
from decimal import Decimal, InvalidOperation
from datetime import datetime, date
from typing import Union, Dict, Any, List, Optional
from dataclasses import dataclass, field, asdict

# pyrefly: ignore [missing-import]
from .schemas import InvoiceExtractionSchema
from .tax_service import tax_calculation_engine, TaxComponentData, TaxAnalysisResult

logger = logging.getLogger(__name__)

CURRENCY_MAP = {
    "$": "USD",
    "US$": "USD",
    "USD": "USD",
    "€": "EUR",
    "EUR": "EUR",
    "£": "GBP",
    "GBP": "GBP",
    "₹": "INR",
    "INR": "INR",
    "RS": "INR",
    "RS.": "INR",
    "RUPEE": "INR",
    "RUPEES": "INR",
    "¥": "JPY",
    "JPY": "JPY",
    "CAD": "CAD",
    "AUD": "AUD",
    "CHF": "CHF",
    "CNY": "CNY",
    "NZD": "NZD",
    "SGD": "SGD",
    "HKD": "HKD",
}


def clean_decimal(value: Any, default: Optional[Decimal] = Decimal("0.00")) -> Optional[Decimal]:
    """Parse raw string or numeric value into a clean Decimal."""
    if value is None:
        return default
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value))

    val_str = str(value).strip()
    if not val_str:
        return default

    # Remove currency symbols, commas, spaces, quotes
    cleaned = re.sub(r"[^\d.-]", "", val_str)
    if not cleaned or cleaned in {"-", "."}:
        return default

    try:
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return default


def parse_date(date_str: Optional[str]) -> Optional[date]:
    """Parse various date string formats into standard date object."""
    if not date_str or not str(date_str).strip():
        return None

    cleaned = str(date_str).strip()
    date_formats = [
        "%m/%d/%Y",
        "%d/%m/%Y",
        "%Y-%m-%d",
        "%Y/%m/%d",
        "%d-%m-%Y",
        "%m-%d-%Y",
        "%d %b %Y",
        "%d %B %Y",
        "%b %d, %Y",
        "%B %d, %Y",
    ]

    for fmt in date_formats:
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue

    # Try regex fallback for YYYY-MM-DD
    match = re.search(r"(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", cleaned)
    if match:
        try:
            return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            pass

    return None


def normalize_currency(currency_str: Optional[str], fallback: Optional[str] = None) -> Optional[str]:
    """Normalize extracted currency symbol or text to standard 3-letter ISO code."""
    if not currency_str or not str(currency_str).strip():
        return fallback

    raw = str(currency_str).strip()
    cleaned = raw.upper()

    # Exact match in map
    if cleaned in CURRENCY_MAP:
        return CURRENCY_MAP[cleaned]
    if raw in CURRENCY_MAP:
        return CURRENCY_MAP[raw]

    # Look for currency codes as word boundary tokens (e.g. "INR (■)", "Currency: INR", "USD 100")
    code_match = re.search(r'\b(INR|USD|EUR|GBP|JPY|CAD|AUD|CHF|CNY|NZD|SGD|HKD)\b', cleaned)
    if code_match:
        return code_match.group(1)

    # Look for known symbols inside string (e.g. ₹ or Rs.)
    if "₹" in raw or re.search(r'\bRS\.?\b', cleaned):
        return "INR"
    if "$" in raw:
        return "USD"
    if "€" in raw:
        return "EUR"
    if "£" in raw:
        return "GBP"
    if "¥" in raw:
        return "JPY"

    return fallback


INVOICE_NUMBER_PATTERN = re.compile(
    r'(?i)\binvoice\s*(?:(?:number|no\.?|id|ref|reference|code|num\.?)(?:\s*[:#\-]?\s*|\s+)#?|#\s*[:\-]?\s*|:\s*#?\s*)([A-Za-z0-9\-_/]+)'
)

ORDER_NUMBER_PATTERN = re.compile(
    r'(?i)\border\s*(?:(?:number|no\.?|id|ref|reference|code|num\.?)(?:\s*[:#\-]?\s*|\s+)#?|#\s*[:\-]?\s*|:\s*#?\s*)([A-Za-z0-9\-_/]+)'
)


def extract_invoice_number(text: Optional[str]) -> Optional[str]:
    """Extract an invoice number from raw text if missing from AI output."""
    if not text or not str(text).strip():
        return None
    match = INVOICE_NUMBER_PATTERN.search(str(text))
    if match:
        extracted = match.group(1).strip()
        if extracted:
            return extracted
    return None


def extract_order_number(text: Optional[str]) -> Optional[str]:
    """
    Extract an order identifier from raw text when invoice_number is missing.
    Matches common patterns such as:
      - Order Number: 102
      - Order No: 102
      - Order #: 102
      - Order Number #102
      - Order # 102
      - Order No. 102
      - Order: 102
      - Order #102
      - Order ID: 102
    """
    if not text or not str(text).strip():
        return None
    match = ORDER_NUMBER_PATTERN.search(str(text))
    if match:
        extracted = match.group(1).strip()
        if extracted:
            return extracted
    return None


def resolve_invoice_number_fallback(
    explicit_invoice_number: Optional[str],
    raw_ocr_text: Optional[str] = None,
    notes: Optional[str] = None,
    purchase_order_number: Optional[str] = None,
) -> Optional[str]:
    """
    Resolve invoice number with strict precedence:
      1. Explicit invoice_number (if non-empty, keep it unchanged).
      2. Invoice number pattern in OCR text or notes.
      3. Order number pattern in OCR text, notes, or purchase_order_number.
      4. Returns None if no safe identifier exists.
    """
    if explicit_invoice_number and str(explicit_invoice_number).strip():
        return str(explicit_invoice_number).strip()

    # Check for invoice number pattern in OCR text or notes
    inv_num = extract_invoice_number(raw_ocr_text) or extract_invoice_number(notes)
    if inv_num:
        return inv_num

    # Check for order number pattern in OCR text, notes, or purchase_order_number
    order_num = (
        extract_order_number(raw_ocr_text)
        or extract_order_number(notes)
        or extract_order_number(purchase_order_number)
    )
    if order_num:
        return order_num

    return None


@dataclass
class Anomaly:
    """Represents a specific validation anomaly or discrepancy detected."""
    rule: str
    severity: str  # "HIGH", "MEDIUM", "LOW"
    message: str
    field: Optional[str] = None
    expected: Optional[Any] = None
    actual: Optional[Any] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ValidationResult:
    """Comprehensive invoice validation audit report."""
    is_valid: bool
    status: str  # "PASSED", "WARNING", "FAILED"
    confidence_score: float  # 0.0 - 100.0%
    anomalies_detected: bool
    anomalies: List[Anomaly] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    checks_passed: List[str] = field(default_factory=list)
    normalized_data: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_valid": self.is_valid,
            "status": self.status,
            "confidence_score": round(self.confidence_score, 2),
            "anomalies_detected": self.anomalies_detected,
            "anomalies": [a.to_dict() for a in self.anomalies],
            "warnings": self.warnings,
            "checks_passed": self.checks_passed,
            "normalized_data": self.normalized_data,
        }


class InvoiceValidator:
    """
    Validates structured invoice data extracted by Gemini AI.
    Reconciles math, audits required fields, and flags discrepancies.
    """

    def __init__(self, tolerance: Decimal = Decimal("0.05")):
        """
        Args:
            tolerance: Monetary rounding tolerance for arithmetic comparisons.
        """
        self.tolerance = tolerance

    def validate(self, extraction_input: Union[InvoiceExtractionSchema, Dict[str, Any]]) -> ValidationResult:
        """
        Execute comprehensive validation suite on the extracted invoice.

        Args:
            extraction_input: InvoiceExtractionSchema instance or dictionary from Gemini.

        Returns:
            ValidationResult with detailed audit metrics.
        """
        # Ensure schema instance
        if isinstance(extraction_input, dict):
            raw_text = (
                extraction_input.get("raw_ocr_text")
                or extraction_input.get("ocr_extracted_text")
                or extraction_input.get("ocr_text")
            )
            data = dict(extraction_input)
            if raw_text and not data.get("raw_ocr_text"):
                data["raw_ocr_text"] = raw_text
            schema = InvoiceExtractionSchema(**data)
        else:
            schema = extraction_input

        anomalies: List[Anomaly] = []
        warnings: List[str] = []
        checks_passed: List[str] = []

        total_checks = 0
        passed_score = 0.0

        # ==========================================
        # 1. Header & Required Fields Checks
        # ==========================================
        total_checks += 1
        # Resolve invoice number with safe fallback BEFORE validation checks
        invoice_number = resolve_invoice_number_fallback(
            explicit_invoice_number=schema.invoice_number,
            raw_ocr_text=schema.raw_ocr_text,
            notes=schema.notes,
            purchase_order_number=schema.purchase_order_number,
        )
        if invoice_number and not schema.invoice_number:
            logger.info(f"Resolved invoice_number from order pattern fallback: '{invoice_number}'")

        if invoice_number:
            checks_passed.append("INVOICE_NUMBER_PRESENT")
            passed_score += 1.0
        else:
            anomalies.append(Anomaly(
                rule="MISSING_INVOICE_NUMBER",
                severity="HIGH",
                message="Invoice number could not be found or extracted.",
                field="invoice_number",
            ))

        total_checks += 1
        inv_date = parse_date(schema.invoice_date)
        if inv_date:
            checks_passed.append("INVOICE_DATE_VALID")
            passed_score += 1.0
        else:
            anomalies.append(Anomaly(
                rule="INVALID_OR_MISSING_INVOICE_DATE",
                severity="MEDIUM",
                message=f"Invoice date is missing or unparseable: '{schema.invoice_date}'.",
                field="invoice_date",
                actual=schema.invoice_date,
            ))

        due_date = parse_date(schema.due_date)
        if inv_date and due_date:
            total_checks += 1
            if due_date >= inv_date:
                checks_passed.append("DUE_DATE_AFTER_INVOICE_DATE")
                passed_score += 1.0
            else:
                anomalies.append(Anomaly(
                    rule="DUE_DATE_BEFORE_INVOICE_DATE",
                    severity="HIGH",
                    message=f"Due date ({due_date}) is chronologically before invoice date ({inv_date}).",
                    field="due_date",
                    expected=f">= {inv_date}",
                    actual=str(due_date),
                ))

        # Vendor checks
        total_checks += 1
        vendor_name = schema.vendor.name if schema.vendor else None
        if vendor_name and vendor_name.strip():
            checks_passed.append("VENDOR_IDENTIFIED")
            passed_score += 1.0
        else:
            anomalies.append(Anomaly(
                rule="MISSING_VENDOR_NAME",
                severity="HIGH",
                message="Vendor or supplier name is missing.",
                field="vendor.name",
            ))

        # Customer checks
        customer_name = schema.customer.name if schema.customer else None
        if customer_name and customer_name.strip():
            checks_passed.append("CUSTOMER_IDENTIFIED")
        else:
            warnings.append("Customer / Bill-to name was not identified.")

        # ==========================================
        # 2. Financial Totals & Normalization
        # ==========================================
        financials = schema.financials or None

        raw_subtotal = financials.subtotal if financials else None
        raw_tax = financials.tax_amount if financials else None
        raw_tax_rate = financials.tax_rate if financials else None
        raw_shipping = financials.shipping_amount if financials else None
        raw_discount = financials.discount_amount if financials else None
        raw_discount_rate = financials.discount_rate if financials else None
        raw_discount_type = financials.discount_type if financials else None
        raw_taxable_amount = financials.taxable_amount if financials else None
        raw_tax_calc_pos = financials.tax_calculation_position if financials else None
        raw_add_charges = financials.additional_charges if financials else None
        raw_total = financials.total_amount if financials else None
        raw_currency = financials.currency if financials else None

        subtotal = clean_decimal(raw_subtotal)
        tax_amount = clean_decimal(raw_tax)
        shipping_amount = clean_decimal(raw_shipping)
        additional_charges = clean_decimal(raw_add_charges)
        discount_amount = clean_decimal(raw_discount)

        discount_rate = None
        if raw_discount_rate is not None:
            if isinstance(raw_discount_rate, (int, float, Decimal)):
                discount_rate = Decimal(str(raw_discount_rate))
            else:
                d_match = re.search(r"([\d.]+)", str(raw_discount_rate))
                if d_match:
                    try:
                        discount_rate = Decimal(d_match.group(1))
                    except InvalidOperation:
                        pass

        discount_type = (raw_discount_type or "FIXED").upper()
        if discount_type not in ("FIXED", "PERCENTAGE"):
            discount_type = "PERCENTAGE" if discount_rate and discount_rate > Decimal("0") and discount_amount == Decimal("0") else "FIXED"

        taxable_amount = None
        if raw_taxable_amount is not None:
            taxable_amount = clean_decimal(raw_taxable_amount, default=None)

        tax_calculation_position = (raw_tax_calc_pos or "UNKNOWN").upper()
        if tax_calculation_position not in ("AFTER_DISCOUNT", "BEFORE_DISCOUNT", "UNKNOWN"):
            tax_calculation_position = "UNKNOWN"

        total_amount = clean_decimal(raw_total)
        currency = normalize_currency(raw_currency)

        total_checks += 1
        if total_amount > Decimal("0.00"):
            checks_passed.append("POSITIVE_TOTAL_AMOUNT")
            passed_score += 1.0
        else:
            anomalies.append(Anomaly(
                rule="ZERO_OR_MISSING_TOTAL",
                severity="HIGH",
                message=f"Total amount is zero or missing: {raw_total}",
                field="financials.total_amount",
                actual=str(total_amount),
            ))

        # ==========================================
        # 3. Line Items Extraction & Subtotal Check
        # ==========================================
        normalized_items: List[Dict[str, Any]] = []
        computed_items_sum = Decimal("0.00")
        has_line_items = len(schema.line_items) > 0

        total_checks += 1
        if has_line_items:
            checks_passed.append("LINE_ITEMS_PRESENT")
            passed_score += 1.0

            for idx, item in enumerate(schema.line_items, 1):
                qty = clean_decimal(item.quantity, default=Decimal("1.00"))
                price = clean_decimal(item.unit_price, default=Decimal("0.00"))
                item_total = clean_decimal(item.total_price, default=Decimal("0.00"))

                # Safely derive unit price when missing, zero, or unusable
                # Only when quantity > 0, total_price is numeric > 0, and price <= 0
                if (price is None or price <= Decimal("0.00")) and qty is not None and qty > Decimal("0.00") and item_total is not None and item_total > Decimal("0.00"):
                    try:
                        price = (item_total / qty).quantize(Decimal("0.01"))
                        logger.info(
                            f"Derived unit price for item #{idx} ('{item.description}'): "
                            f"{item_total} / {qty} = {price}"
                        )
                    except (InvalidOperation, ZeroDivisionError, OverflowError):
                        pass

                computed_items_sum += item_total

                # Check line item math: qty * unit_price == total_price
                if qty > Decimal("0.00") and price > Decimal("0.00"):
                    expected_line_total = (qty * price).quantize(Decimal("0.01"))
                    line_diff = abs(expected_line_total - item_total)
                    if line_diff > self.tolerance:
                        anomalies.append(Anomaly(
                            rule="LINE_ITEM_TOTAL_MISMATCH",
                            severity="MEDIUM",
                            message=(
                                f"Item #{idx} ('{item.description}'): Quantity ({qty}) x Unit Price ({price}) = "
                                f"{expected_line_total}, but stated line total is {item_total}."
                            ),
                            field=f"line_items[{idx-1}]",
                            expected=str(expected_line_total),
                            actual=str(item_total),
                        ))
                elif qty > Decimal("0.00") and price == Decimal("0.00") and item_total > Decimal("0.00"):
                    # Unit price is still 0 and could not be safely derived
                    warnings.append(
                        f"Item #{idx} ('{item.description}'): Stated total is {item_total} with unit price 0."
                    )

                raw_item_tax_amt = getattr(item, "tax_amount", None)
                parsed_item_tax_amt = float(clean_decimal(raw_item_tax_amt)) if raw_item_tax_amt is not None else None

                raw_item_disc_amt = getattr(item, "discount_amount", None)
                parsed_item_disc_amt = float(clean_decimal(raw_item_disc_amt)) if raw_item_disc_amt is not None else 0.0

                raw_item_disc_rate = getattr(item, "discount_rate", None)
                parsed_item_disc_rate = float(clean_decimal(raw_item_disc_rate)) if raw_item_disc_rate is not None else None

                raw_item_tax_rate = getattr(item, "tax_rate", None)
                normalized_tax_rate = raw_item_tax_rate
                if raw_item_tax_rate is not None and str(raw_item_tax_rate).strip():
                    s_rate = str(raw_item_tax_rate).strip()
                    s_num = s_rate.replace("%", "").strip()
                    try:
                        parsed_rate_dec = Decimal(s_num)
                        normalized_tax_rate = str(parsed_rate_dec)
                    except (InvalidOperation, ValueError):
                        severity = "HIGH" if (parsed_item_tax_amt and parsed_item_tax_amt > 0) else "MEDIUM"
                        anomalies.append(Anomaly(
                            rule="MALFORMED_TAX_RATE",
                            severity=severity,
                            message=(
                                f"Line item #{idx} ('{item.description}'): Malformed tax rate '{raw_item_tax_rate}'. "
                                f"Cannot parse into numeric tax percentage."
                            ),
                            field=f"line_items[{idx-1}].tax_rate",
                            expected="Valid numeric or percentage rate (e.g., '18%', '5.0')",
                            actual=str(raw_item_tax_rate),
                        ))

                normalized_items.append({
                    "item_index": idx,
                    "description": item.description,
                    "item_code": item.item_code,
                    "quantity": float(qty),
                    "unit_price": float(price),
                    "total_price": float(item_total),
                    "discount_amount": parsed_item_disc_amt,
                    "discount_rate": parsed_item_disc_rate,
                    "tax_rate": normalized_tax_rate,
                    "tax_amount": parsed_item_tax_amt,
                    "tax_type": getattr(item, "tax_type", None),
                    "is_inclusive": getattr(item, "is_inclusive", False),
                })

            # Check Subtotal vs Line Items Sum
            if subtotal > Decimal("0.00") and computed_items_sum > Decimal("0.00"):
                total_checks += 1
                subtotal_diff = abs(computed_items_sum - subtotal)
                if subtotal_diff <= self.tolerance:
                    checks_passed.append("LINE_ITEMS_SUM_MATCHES_SUBTOTAL")
                    passed_score += 1.0
                else:
                    anomalies.append(Anomaly(
                        rule="SUBTOTAL_LINE_ITEMS_MISMATCH",
                        severity="MEDIUM",
                        message=(
                            f"Sum of extracted line items ({computed_items_sum}) does not equal stated "
                            f"subtotal ({subtotal}). Discrepancy: {subtotal_diff}."
                        ),
                        field="financials.subtotal",
                        expected=str(computed_items_sum),
                        actual=str(subtotal),
                    ))
        else:
            warnings.append("No line items extracted.")

        # ==========================================
        # 4. Tax Calculation & Multi-Component Audit
        # ==========================================
        tax_comp_input = getattr(schema, "tax_components", None)
        if not tax_comp_input and financials and hasattr(financials, "tax_components"):
            tax_comp_input = financials.tax_components

        is_inclusive_hint = bool(
            getattr(schema, "is_tax_inclusive", False)
            or (getattr(financials, "is_tax_inclusive", False) if financials else False)
        )

        tax_analysis = tax_calculation_engine.reconcile_and_analyze(
            subtotal=subtotal,
            stated_tax=tax_amount,
            discount=discount_amount,
            total=total_amount,
            line_items=normalized_items,
            tax_components_input=tax_comp_input,
            raw_ocr_text=schema.raw_ocr_text,
            is_inclusive_flag=is_inclusive_hint,
            stated_tax_rate=raw_tax_rate,
            discount_rate=discount_rate,
            discount_type=discount_type,
            taxable_amount=taxable_amount,
            tax_calculation_position=tax_calculation_position,
            shipping_amount=shipping_amount,
            additional_charges=additional_charges,
        )

        for a in tax_analysis.anomalies:
            anomalies.append(Anomaly(
                rule=a["rule"],
                severity=a["severity"],
                message=a["message"],
                field=a.get("field"),
                expected=a.get("expected"),
                actual=a.get("actual"),
            ))
        warnings.extend(tax_analysis.warnings)

        total_checks += 1
        if not any("TAX" in a.rule for a in anomalies):
            checks_passed.append("TAX_CALCULATION_VERIFIED")
            passed_score += 1.0

        # Legacy tax rate check if tax_rate is provided on financials
        if financials and financials.tax_rate and subtotal > Decimal("0.00") and not tax_comp_input:
            rate_str = re.sub(r"[^\d.]", "", str(financials.tax_rate))
            if rate_str:
                try:
                    rate_pct = Decimal(rate_str)
                    expected_tax = (subtotal * (rate_pct / Decimal("100.00"))).quantize(Decimal("0.01"))
                    if abs(expected_tax - tax_amount) <= self.tolerance:
                        checks_passed.append("TAX_PERCENTAGE_RECONCILED")
                except Exception:
                    pass

        # Grand Total Equation:
        # Reconcile against expected_grand_total computed by the tax engine
        if subtotal > Decimal("0.00") and total_amount > Decimal("0.00"):
            total_checks += 1
            expected_total = tax_analysis.expected_grand_total
            diff = abs(expected_total - total_amount)

            if diff <= self.tolerance:
                checks_passed.append("GRAND_TOTAL_MATH_RECONCILED")
                passed_score += 1.0
            else:
                anomalies.append(Anomaly(
                    rule="GRAND_TOTAL_MISMATCH",
                    severity="HIGH",
                    message=(
                        f"Calculated total ({expected_total}) differs from stated total ({total_amount}) "
                        f"by {diff}."
                    ),
                    field="financials.total_amount",
                    expected=str(expected_total),
                    actual=str(total_amount),
                ))

        # ==========================================
        # 5. Score Calculation & Status
        # ==========================================
        confidence_score = (passed_score / max(total_checks, 1)) * 100.0

        has_high_severity = any(a.severity == "HIGH" for a in anomalies)
        has_anomalies = len(anomalies) > 0

        if not has_anomalies and not warnings:
            status = "PASSED"
            is_valid = True
        elif not has_high_severity:
            status = "WARNING"
            is_valid = True
        else:
            status = "FAILED"
            is_valid = False

        # ==========================================
        # 6. Normalized Data Compilation
        # ==========================================
        effective_disc_amt = (
            tax_analysis.invoice_level_discount_total
            if tax_analysis.invoice_level_discount_total > Decimal("0.00")
            else discount_amount
        )
        effective_tax_amt = tax_amount if tax_amount > Decimal("0.00") else tax_analysis.computed_tax_amount

        normalized_data = {
            "invoice_number": invoice_number,
            "invoice_date": inv_date.isoformat() if inv_date else None,
            "due_date": due_date.isoformat() if due_date else None,
            "currency": currency,
            "subtotal": float(subtotal),
            "tax_amount": float(effective_tax_amt),
            "taxable_amount": float(tax_analysis.taxable_base) if tax_analysis.taxable_base is not None else (float(taxable_amount) if taxable_amount is not None else None),
            "tax_calculation_position": tax_analysis.tax_calculation_position,
            "shipping_amount": float(shipping_amount),
            "additional_charges": float(additional_charges),
            "discount_amount": float(effective_disc_amt),
            "discount_rate": float(tax_analysis.discount_rate) if tax_analysis.discount_rate is not None else (float(discount_rate) if discount_rate is not None else None),
            "discount_type": tax_analysis.discount_type,
            "total_amount": float(total_amount),
            "is_tax_inclusive": tax_analysis.is_tax_inclusive,
            "tax_components": [tc.to_dict() for tc in tax_analysis.tax_components],
            "computed_tax_amount": float(tax_analysis.computed_tax_amount),
            "expected_grand_total": float(tax_analysis.expected_grand_total),
            "line_level_tax_total": float(tax_analysis.line_level_tax_total),
            "invoice_level_tax_total": float(tax_analysis.invoice_level_tax_total),
            "line_level_discount_total": float(tax_analysis.line_level_discount_total),
            "invoice_level_discount_total": float(tax_analysis.invoice_level_discount_total),
            "vendor": {
                "name": schema.vendor.name if schema.vendor else None,
                "address": schema.vendor.address if schema.vendor else None,
                "email": schema.vendor.email if schema.vendor else None,
                "phone": schema.vendor.phone if schema.vendor else None,
                "tax_id": schema.vendor.tax_id if schema.vendor else None,
            },
            "customer": {
                "name": schema.customer.name if schema.customer else None,
                "address": schema.customer.address if schema.customer else None,
                "email": schema.customer.email if schema.customer else None,
            },
            "line_items": normalized_items,
            "payment": {
                "terms": schema.payment.payment_terms if schema.payment else None,
                "status": schema.payment.paid_status if schema.payment else None,
            },
            "notes": schema.notes,
        }

        return ValidationResult(
            is_valid=is_valid,
            status=status,
            confidence_score=confidence_score,
            anomalies_detected=has_anomalies,
            anomalies=anomalies,
            warnings=warnings,
            checks_passed=checks_passed,
            normalized_data=normalized_data,
        )


# Global validator instance
invoice_validator = InvoiceValidator()


def validate_invoice(
    extraction_input: Union[InvoiceExtractionSchema, Dict[str, Any]],
    tolerance: Decimal = Decimal("0.05"),
) -> ValidationResult:
    """
    Validate an extracted invoice using default or custom tolerance.

    Args:
        extraction_input: InvoiceExtractionSchema or dictionary from Gemini.
        tolerance: Rounding difference tolerance.

    Returns:
        ValidationResult
    """
    validator = invoice_validator if tolerance == Decimal("0.05") else InvoiceValidator(tolerance=tolerance)
    return validator.validate(extraction_input)
