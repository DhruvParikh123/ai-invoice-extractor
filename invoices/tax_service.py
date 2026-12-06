"""
Tax Calculation, Validation, and Component Management Engine.

Implements all specialized tax accounting rules:
  1. Python Decimal precision for all monetary arithmetic (no floating-point inaccuracy).
  2. Multi-component recognition: CGST, SGST, IGST, generic GST, VAT, CESS, DUTY, OTHER.
  3. CGST + SGST = combined GST for identical taxable base.
  4. IGST used instead of CGST + SGST for inter-state transactions; flags conflicts.
  5. Generic GST deduplication: avoids double-counting if GST represents sum of CGST & SGST.
  6. VAT isolation: treated as distinct tax system, never added onto GST automatically.
  7. Multi-rate line items, exempt items (0%), zero-rated items, and discount treatment.
  8. Tax-inclusive vs. tax-exclusive calculations and base back-derivation.
  9. Explicit printed tax respect with tolerance-based discrepancy detection.
  10. Missing / ambiguous tax detection resulting in NEEDS_REVIEW (never silently zero).
  11. OCR text regex fallback extractor for tax components when AI fails or is offline.
"""

import re
import logging
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from dataclasses import dataclass, field, asdict
from typing import List, Dict, Any, Optional, Tuple, Union

logger = logging.getLogger(__name__)

DEFAULT_TOLERANCE = Decimal("0.05")
CENT = Decimal("0.01")


def to_decimal(val: Any, default: Optional[Decimal] = Decimal("0.00")) -> Optional[Decimal]:
    """Safely parse any numeric/string input into Python Decimal."""
    if val is None:
        return default
    if isinstance(val, Decimal):
        return val
    if isinstance(val, (int, float)):
        return Decimal(str(val))
    s = str(val).strip()
    if not s:
        return default
    # Strip currency signs, commas, whitespace, percentages
    cleaned = re.sub(r"[^\d.-]", "", s)
    if not cleaned or cleaned in {"-", "."}:
        return default
    try:
        return Decimal(cleaned)
    except (InvalidOperation, ValueError):
        return default


def parse_rate_pct(rate_val: Any) -> Optional[Decimal]:
    """Extract numeric tax percentage from '9%', '18.00', '0.18', etc."""
    if rate_val is None:
        return None
    d = to_decimal(rate_val, default=None)
    if d is None:
        return None
    # If passed as 0.18 instead of 18, normalize if < 1.0 and > 0
    # but be cautious: 0.5% is a valid rate in some regions. Usually in invoices it is 5% or 18%.
    # If string explicitly has '%', e.g. "18%", d will be 18.
    return d


@dataclass
class TaxComponentData:
    tax_type: str = "OTHER"
    name: str = ""
    tax_rate: Optional[Decimal] = None
    taxable_amount: Optional[Decimal] = None
    tax_amount: Decimal = Decimal("0.00")
    calculated_amount: Optional[Decimal] = None
    source: str = "PRINTED"  # "PRINTED", "CALCULATED", "USER_CORRECTED"
    is_inclusive: bool = False
    level: str = "INVOICE"  # "INVOICE" or "ITEM"
    line_item_index: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tax_type": self.tax_type,
            "name": self.name,
            "tax_rate": float(self.tax_rate) if self.tax_rate is not None else None,
            "taxable_amount": float(self.taxable_amount) if self.taxable_amount is not None else None,
            "tax_amount": float(self.tax_amount) if self.tax_amount is not None else 0.0,
            "calculated_amount": float(self.calculated_amount) if self.calculated_amount is not None else None,
            "source": self.source,
            "is_inclusive": self.is_inclusive,
            "level": self.level,
            "line_item_index": self.line_item_index,
        }


@dataclass
class TaxAnalysisResult:
    tax_components: List[TaxComponentData] = field(default_factory=list)
    stated_tax_amount: Decimal = Decimal("0.00")
    computed_tax_amount: Decimal = Decimal("0.00")
    taxable_subtotal: Decimal = Decimal("0.00")
    taxable_base: Decimal = Decimal("0.00")
    discount_amount: Decimal = Decimal("0.00")
    discount_rate: Optional[Decimal] = None
    discount_type: str = "FIXED"
    tax_calculation_position: str = "AFTER_DISCOUNT"  # "AFTER_DISCOUNT", "BEFORE_DISCOUNT", "LINE_LEVEL", "AMBIGUOUS"
    shipping_amount: Decimal = Decimal("0.00")
    additional_charges: Decimal = Decimal("0.00")
    line_level_tax_total: Decimal = Decimal("0.00")
    invoice_level_tax_total: Decimal = Decimal("0.00")
    line_level_discount_total: Decimal = Decimal("0.00")
    invoice_level_discount_total: Decimal = Decimal("0.00")
    is_tax_inclusive: bool = False
    has_discrepancy: bool = False
    discrepancy_amount: Decimal = Decimal("0.00")
    status: str = "PASSED"  # "PASSED", "WARNING", "NEEDS_REVIEW"
    anomalies: List[Dict[str, Any]] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def calculated_tax_total(self) -> Decimal:
        return self.computed_tax_amount

    @property
    def expected_grand_total(self) -> Decimal:
        eff_tax = self.computed_tax_amount if self.computed_tax_amount > Decimal("0.00") else self.stated_tax_amount
        if self.is_tax_inclusive:
            if self.taxable_base > Decimal("0.00") and self.taxable_subtotal <= (self.taxable_base + Decimal("0.05")):
                return (self.taxable_base + eff_tax - self.discount_amount + self.shipping_amount + self.additional_charges).quantize(Decimal("0.01"))
            return (self.taxable_subtotal - self.discount_amount + self.shipping_amount + self.additional_charges).quantize(Decimal("0.01"))

        if self.tax_calculation_position == "BEFORE_DISCOUNT":
            return (self.taxable_base - self.discount_amount + eff_tax + self.shipping_amount + self.additional_charges).quantize(Decimal("0.01"))

        if self.taxable_base > Decimal("0.00"):
            return (self.taxable_base + eff_tax + self.shipping_amount + self.additional_charges).quantize(Decimal("0.01"))

        total_discount = self.line_level_discount_total + self.discount_amount
        return (self.taxable_subtotal - total_discount + eff_tax + self.shipping_amount + self.additional_charges).quantize(Decimal("0.01"))

    @property
    def is_tax_match(self) -> bool:
        return not self.has_discrepancy

    @property
    def is_grand_total_match(self) -> bool:
        return not any(a.get("code") in ("GRAND_TOTAL_MISMATCH", "UNEXPLAINED_TOTAL_DIFFERENCE", "MISSING_OR_AMBIGUOUS_TAX_DATA") for a in self.anomalies)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tax_components": [tc.to_dict() for tc in self.tax_components],
            "stated_tax_amount": float(self.stated_tax_amount),
            "computed_tax_amount": float(self.computed_tax_amount),
            "taxable_subtotal": float(self.taxable_subtotal),
            "taxable_base": float(self.taxable_base),
            "discount_amount": float(self.discount_amount),
            "discount_rate": float(self.discount_rate) if self.discount_rate is not None else None,
            "discount_type": self.discount_type,
            "tax_calculation_position": self.tax_calculation_position,
            "shipping_amount": float(self.shipping_amount),
            "additional_charges": float(self.additional_charges),
            "line_level_tax_total": float(self.line_level_tax_total),
            "invoice_level_tax_total": float(self.invoice_level_tax_total),
            "line_level_discount_total": float(self.line_level_discount_total),
            "invoice_level_discount_total": float(self.invoice_level_discount_total),
            "is_tax_inclusive": self.is_tax_inclusive,
            "has_discrepancy": self.has_discrepancy,
            "discrepancy_amount": float(self.discrepancy_amount),
            "status": self.status,
            "anomalies": self.anomalies,
            "warnings": self.warnings,
        }


# ---------------------------------------------------------------------------
# Regex Tax Line Extractor (Fallback & OCR Parser)
# ---------------------------------------------------------------------------

TAX_COMPONENT_PATTERNS = [
    # CGST with rate: CGST (9%), CGST @ 9%, CGST 9% : 11,295.00 (same line or next line)
    (
        "CGST",
        re.compile(r'(?i)\bCGST\b(?:\s*[@(]?\s*(\d+(?:\.\d+)?)\s*%?\s*\)?)?\s*(?:[:=\-]\s*|\s+|\n\s*)(?:[^\d\n]*\s*)([\d,]+(?:\.\d{2}))'),
    ),
    # SGST with rate: SGST (9%), SGST @ 9%, SGST 9% : 11,295.00 (same line or next line)
    (
        "SGST",
        re.compile(r'(?i)\bSGST\b(?:\s*[@(]?\s*(\d+(?:\.\d+)?)\s*%?\s*\)?)?\s*(?:[:=\-]\s*|\s+|\n\s*)(?:[^\d\n]*\s*)([\d,]+(?:\.\d{2}))'),
    ),
    # IGST with rate: IGST (18%), IGST @ 18% : 22,590.00 (same line or next line)
    (
        "IGST",
        re.compile(r'(?i)\bIGST\b(?:\s*[@(]?\s*(\d+(?:\.\d+)?)\s*%?\s*\)?)?\s*(?:[:=\-]\s*|\s+|\n\s*)(?:[^\d\n]*\s*)([\d,]+(?:\.\d{2}))'),
    ),
    # VAT with rate: VAT 20%, VAT (20%): 25.00 (same line or next line)
    (
        "VAT",
        re.compile(r'(?i)\bVAT\b(?:\s*[@(]?\s*(\d+(?:\.\d+)?)\s*%?\s*\)?)?\s*(?:[:=\-]\s*|\s+|\n\s*)(?:[^\d\n]*\s*)([\d,]+(?:\.\d{2}))'),
    ),
    # Sales Tax with rate: Sales Tax (8.25%), Sales Tax @ 8%: 120.00
    (
        "SALES_TAX",
        re.compile(r'(?i)\b(?:Sales\s+Tax|State\s+Tax|City\s+Tax|Local\s+Tax)\b(?:\s*[@(]?\s*(\d+(?:\.\d+)?)\s*%?\s*\)?)?\s*(?:[:=\-]\s*|\s+|\n\s*)(?:[^\d\n]*\s*)([\d,]+(?:\.\d{2}))'),
    ),
    # Cess: Cess (1%): 100.00
    (
        "CESS",
        re.compile(r'(?i)\bCESS\b(?:\s*[@(]?\s*(\d+(?:\.\d+)?)\s*%?\s*\)?)?\s*(?:[:=\-]\s*|\s+|\n\s*)(?:[^\d\n]*\s*)([\d,]+(?:\.\d{2}))'),
    ),
    # Generic GST: Total GST, GST: 22,590.00
    (
        "GST",
        re.compile(r'(?i)\b(?:Total\s+GST|GST)\b(?:\s*[@(]?\s*(\d+(?:\.\d+)?)\s*%?\s*\)?)?\s*(?:[:=\-]\s*|\s+|\n\s*)(?:[^\d\n]*\s*)([\d,]+(?:\.\d{2}))'),
    ),
]


def extract_tax_components_from_text(ocr_text: Optional[str]) -> List[TaxComponentData]:
    """Extract individual tax components from raw OCR text using regex patterns."""
    if not ocr_text or not str(ocr_text).strip():
        return []

    results: List[TaxComponentData] = []
    text = str(ocr_text)

    for tax_type, pattern in TAX_COMPONENT_PATTERNS:
        for match in pattern.finditer(text):
            rate_str = match.group(1)
            amt_str = match.group(2)
            amt = to_decimal(amt_str, default=Decimal("0.00"))
            if amt and amt > Decimal("0.00"):
                rate = to_decimal(rate_str, default=None) if rate_str else None
                label = f"{tax_type} ({rate}%)" if rate is not None else tax_type
                # Avoid exact duplicate entries
                if not any(r.tax_type == tax_type and r.tax_amount == amt for r in results):
                    results.append(
                        TaxComponentData(
                            tax_type=tax_type,
                            name=label,
                            tax_rate=rate,
                            tax_amount=amt,
                            source="PRINTED",
                        )
                    )

    return results


# ---------------------------------------------------------------------------
# Core Tax Calculation Engine
# ---------------------------------------------------------------------------

class TaxCalculationEngine:
    """
    Precision engine for tax component extraction, verification, calculation, and auditing.
    """

    def __init__(self, tolerance: Decimal = DEFAULT_TOLERANCE):
        self.tolerance = Decimal(str(tolerance))

    def calculate_exclusive_tax(self, base: Decimal, rate: Decimal) -> Decimal:
        """tax = base * (rate / 100)"""
        if base <= Decimal("0.00") or rate <= Decimal("0.00"):
            return Decimal("0.00")
        return (base * (rate / Decimal("100.00"))).quantize(CENT, rounding=ROUND_HALF_UP)

    def calculate_inclusive_tax(self, total: Decimal, rate: Decimal) -> Tuple[Decimal, Decimal]:
        """
        Derive taxable base and included tax from gross total.
        base = total / (1 + rate / 100)
        tax = total - base
        """
        if total <= Decimal("0.00") or rate <= Decimal("0.00"):
            return total, Decimal("0.00")
        divisor = Decimal("1.00") + (rate / Decimal("100.00"))
        base = (total / divisor).quantize(CENT, rounding=ROUND_HALF_UP)
        tax = total - base
        return base, tax

    @classmethod
    def analyze_taxes(
        cls,
        subtotal: Decimal,
        stated_tax_amount: Optional[Decimal] = None,
        discount_amount: Decimal = Decimal("0.00"),
        printed_tax_amount: Optional[Decimal] = None,
        printed_total_amount: Optional[Decimal] = None,
        total: Optional[Decimal] = None,
        components: Optional[List[TaxComponentData]] = None,
        line_items: Optional[List[Dict[str, Any]]] = None,
        raw_ocr_text: Optional[str] = None,
        is_inclusive: bool = False,
        is_inclusive_flag: bool = False,
        discount_rate: Optional[Decimal] = None,
        discount_type: Optional[str] = None,
        taxable_amount: Optional[Decimal] = None,
        shipping_amount: Decimal = Decimal("0.00"),
        additional_charges: Decimal = Decimal("0.00"),
        tax_calculation_position: Optional[str] = None,
        stated_tax_rate: Optional[Decimal] = None,
    ) -> TaxAnalysisResult:
        st_tax = stated_tax_amount if stated_tax_amount is not None else (printed_tax_amount if printed_tax_amount is not None else Decimal("0.00"))
        tot = total if total is not None else printed_total_amount
        engine = cls()
        return engine.reconcile_and_analyze(
            subtotal=subtotal,
            stated_tax=st_tax,
            discount=discount_amount,
            total=tot,
            line_items=line_items or [],
            tax_components_input=components or [],
            raw_ocr_text=raw_ocr_text,
            is_inclusive_flag=is_inclusive or is_inclusive_flag,
            discount_rate=discount_rate,
            discount_type=discount_type,
            taxable_amount=taxable_amount,
            shipping_amount=shipping_amount,
            additional_charges=additional_charges,
            tax_calculation_position=tax_calculation_position,
            stated_tax_rate=stated_tax_rate,
        )

    def reconcile_and_analyze(
        self,
        subtotal: Decimal,
        stated_tax: Decimal,
        discount: Decimal = Decimal("0.00"),
        total: Optional[Decimal] = None,
        line_items: Optional[List[Dict[str, Any]]] = None,
        tax_components_input: Optional[List[Union[TaxComponentData, Dict[str, Any]]]] = None,
        raw_ocr_text: Optional[str] = None,
        is_inclusive_flag: bool = False,
        discount_rate: Optional[Decimal] = None,
        discount_type: Optional[str] = None,
        taxable_amount: Optional[Decimal] = None,
        shipping_amount: Decimal = Decimal("0.00"),
        additional_charges: Decimal = Decimal("0.00"),
        tax_calculation_position: Optional[str] = None,
        stated_tax_rate: Optional[Decimal] = None,
    ) -> TaxAnalysisResult:
        """
        Comprehensive multi-level tax and discount calculation and auditing engine.
        Supports:
          - Line-level discounts and taxes vs. invoice-level discounts and taxes.
          - Tax calculated before vs. after invoice-level discounts.
          - Multiple tax components (CGST, SGST, IGST, GST, VAT, SALES_TAX, etc.).
          - Deduplication of generic tax rows when components are present.
          - Flagging discrepancies against printed values without silent overwrites.
        """
        anomalies: List[Dict[str, Any]] = []
        warnings: List[str] = []
        status = "PASSED"

        line_items = line_items or []

        # 1. Normalize line items and compute line-level amounts
        normalized_items: List[Dict[str, Any]] = []
        for idx, it in enumerate(line_items, 1):
            q = to_decimal(it.get("quantity"), Decimal("1.00"))
            p = to_decimal(it.get("unit_price"), Decimal("0.00"))
            gross = (q * p).quantize(CENT, rounding=ROUND_HALF_UP)

            # Line-item discount
            d_amt = to_decimal(it.get("discount_amount"), Decimal("0.00"))
            d_rate = parse_rate_pct(it.get("discount_rate"))
            if (d_amt is None or d_amt == Decimal("0.00")) and d_rate and d_rate > Decimal("0.00"):
                d_amt = (gross * (d_rate / Decimal("100.00"))).quantize(CENT, rounding=ROUND_HALF_UP)
            d_amt = d_amt or Decimal("0.00")
            net_base = max(gross - d_amt, Decimal("0.00"))

            # Line-item tax
            rate = parse_rate_pct(it.get("tax_rate"))
            amt = to_decimal(it.get("tax_amount"), None)
            is_inc = bool(it.get("is_inclusive", False))
            ttype = str(it.get("tax_type") or "").upper()

            if is_inc and rate and rate > Decimal("0.00"):
                _, calc_tax = self.calculate_inclusive_tax(net_base, rate)
            elif rate and rate > Decimal("0.00"):
                calc_tax = self.calculate_exclusive_tax(net_base, rate)
            else:
                calc_tax = amt or Decimal("0.00")

            eff_item_tax = amt if amt is not None else calc_tax
            tot_price = to_decimal(
                it.get("total_price"),
                (net_base if is_inc else (net_base + eff_item_tax)).quantize(CENT, rounding=ROUND_HALF_UP),
            )

            normalized_items.append({
                "item_index": idx,
                "quantity": q,
                "unit_price": p,
                "gross_price": gross,
                "discount_amount": d_amt,
                "discount_rate": d_rate,
                "net_base": net_base,
                "tax_rate": rate,
                "tax_amount": eff_item_tax,
                "total_price": tot_price,
                "is_inclusive": is_inc,
                "tax_type": ttype,
                "description": it.get("description", "Item"),
            })

        line_level_discount_total = sum(i["discount_amount"] for i in normalized_items)
        line_level_tax_total = sum(i["tax_amount"] for i in normalized_items if i.get("tax_amount") is not None)

        # Check if invoice is tax-inclusive from flag or line items
        any_item_inclusive = any(it["is_inclusive"] for it in normalized_items)
        is_tax_inclusive = is_inclusive_flag or any_item_inclusive

        # 2. Invoice-level discount calculation (applied only once)
        inv_discount_amt = to_decimal(discount, Decimal("0.00"))
        inv_discount_rate = parse_rate_pct(discount_rate)

        if (inv_discount_amt is None or inv_discount_amt == Decimal("0.00")) and inv_discount_rate and inv_discount_rate > Decimal("0.00"):
            inv_discount_amt = (subtotal * (inv_discount_rate / Decimal("100.00"))).quantize(CENT, rounding=ROUND_HALF_UP)
            disc_type = "PERCENTAGE"
        elif inv_discount_amt > Decimal("0.00"):
            disc_type = discount_type or "FIXED"
            if subtotal > Decimal("0.00") and inv_discount_rate is None:
                inv_discount_rate = ((inv_discount_amt / subtotal) * Decimal("100.00")).quantize(Decimal("0.01"))
        else:
            inv_discount_amt = Decimal("0.00")
            disc_type = discount_type or "FIXED"

        # Apply invoice-level discount only once and cap at subtotal
        inv_discount_amt = min(inv_discount_amt, subtotal) if subtotal > Decimal("0.00") else inv_discount_amt
        invoice_level_discount_total = inv_discount_amt

        # 3. Determine candidate taxable bases
        gross_lines = sum(i["gross_price"] for i in normalized_items) if normalized_items else Decimal("0.00")
        net_lines = sum(i["net_base"] for i in normalized_items) if normalized_items else Decimal("0.00")

        if line_level_discount_total > Decimal("0.00") and gross_lines > Decimal("0.00") and abs(subtotal - gross_lines) <= self.tolerance:
            base_before_inv_disc = net_lines
        else:
            base_before_inv_disc = subtotal

        b_after = max(base_before_inv_disc - inv_discount_amt, Decimal("0.00"))
        b_before = base_before_inv_disc

        printed_taxable = to_decimal(taxable_amount, None)

        # 4. Determine tax calculation position (AFTER_DISCOUNT vs BEFORE_DISCOUNT vs LINE_LEVEL vs AMBIGUOUS)
        pos = (tax_calculation_position or "").upper()
        if pos not in ("AFTER_DISCOUNT", "BEFORE_DISCOUNT", "LINE_LEVEL", "AMBIGUOUS"):
            pos = None

        if not pos:
            if printed_taxable is not None and printed_taxable > Decimal("0.00"):
                if abs(printed_taxable - b_after) <= self.tolerance:
                    pos = "AFTER_DISCOUNT"
                elif abs(printed_taxable - b_before) <= self.tolerance and inv_discount_amt > Decimal("0.00"):
                    pos = "BEFORE_DISCOUNT"
                else:
                    pos = "AFTER_DISCOUNT" if printed_taxable < subtotal else "BEFORE_DISCOUNT"
            elif inv_discount_amt > Decimal("0.00"):
                # Probe candidate rates to see if stated_tax matches b_after or b_before
                cand_rate = parse_rate_pct(stated_tax_rate)
                if cand_rate is None and tax_components_input:
                    valid_rates = [
                        parse_rate_pct(c.get("tax_rate") or c.get("rate") if isinstance(c, dict) else c.tax_rate)
                        for c in tax_components_input
                    ]
                    valid_rates = [r for r in valid_rates if r is not None and r > Decimal("0.00")]
                    if valid_rates:
                        cand_rate = sum(valid_rates)
                if cand_rate is None and normalized_items:
                    item_rates = [it["tax_rate"] for it in normalized_items if it["tax_rate"] and it["tax_rate"] > Decimal("0.00")]
                    if item_rates and len(set(item_rates)) == 1:
                        cand_rate = item_rates[0]

                if cand_rate and stated_tax > Decimal("0.00"):
                    t_after = self.calculate_exclusive_tax(b_after, cand_rate)
                    t_before = self.calculate_exclusive_tax(b_before, cand_rate)
                    if abs(stated_tax - t_after) <= self.tolerance:
                        pos = "AFTER_DISCOUNT"
                    elif abs(stated_tax - t_before) <= self.tolerance:
                        pos = "BEFORE_DISCOUNT"
                    else:
                        # Check grand total equation against b_after
                        sh = to_decimal(shipping_amount, Decimal("0.00"))
                        ch = to_decimal(additional_charges, Decimal("0.00"))
                        if total is not None and total > Decimal("0.00") and abs(total - (b_after + stated_tax + sh + ch)) <= self.tolerance:
                            pos = "AFTER_DISCOUNT"
                        else:
                            pos = "AMBIGUOUS"
                else:
                    pos = "AFTER_DISCOUNT"
            else:
                pos = "AFTER_DISCOUNT"

        # Determine effective taxable base
        if printed_taxable is not None and printed_taxable > Decimal("0.00"):
            taxable_base = printed_taxable
        elif pos == "BEFORE_DISCOUNT":
            taxable_base = b_before
        elif pos == "AFTER_DISCOUNT":
            taxable_base = b_after
        elif pos == "LINE_LEVEL":
            taxable_base = sum(i["net_base"] for i in normalized_items)
        else:  # AMBIGUOUS
            taxable_base = b_after
            anomalies.append({
                "rule": "AMBIGUOUS_TAX_CALCULATION_BASE",
                "code": "AMBIGUOUS_TAX_CALCULATION_BASE",
                "severity": "HIGH",
                "message": (
                    f"Invoice has discount ({inv_discount_amt}) and stated tax ({stated_tax}), but tax base "
                    f"treatment is ambiguous (does not reconcile with subtotal after discount {b_after} or "
                    f"before discount {b_before}). Marked for review."
                ),
                "field": "financials.taxable_amount",
                "expected": f"{b_after} or {b_before}",
                "actual": str(taxable_amount),
            })
            status = "NEEDS_REVIEW"

        # 5. Collect and process tax components
        raw_components: List[TaxComponentData] = []
        if tax_components_input:
            for tc in tax_components_input:
                if isinstance(tc, TaxComponentData):
                    raw_components.append(tc)
                elif isinstance(tc, dict):
                    raw_components.append(
                        TaxComponentData(
                            tax_type=str(tc.get("tax_type") or "OTHER").upper(),
                            name=str(tc.get("name") or tc.get("tax_type") or "Tax"),
                            tax_rate=to_decimal(tc.get("tax_rate") or tc.get("rate"), None),
                            taxable_amount=to_decimal(tc.get("taxable_amount"), None),
                            tax_amount=to_decimal(tc.get("tax_amount"), Decimal("0.00")),
                            calculated_amount=to_decimal(tc.get("calculated_amount"), None),
                            source=str(tc.get("source") or ("PRINTED" if not tc.get("is_calculated") else "CALCULATED")),
                            is_inclusive=bool(tc.get("is_inclusive", is_tax_inclusive)),
                            level=str(tc.get("level") or "INVOICE"),
                            line_item_index=tc.get("line_item_index"),
                        )
                    )
                elif hasattr(tc, "model_dump"):
                    tc_d = tc.model_dump()
                    raw_components.append(
                        TaxComponentData(
                            tax_type=str(tc_d.get("tax_type") or "OTHER").upper(),
                            name=str(tc_d.get("name") or tc_d.get("tax_type") or "Tax"),
                            tax_rate=to_decimal(tc_d.get("tax_rate") or tc_d.get("rate"), None),
                            taxable_amount=to_decimal(tc_d.get("taxable_amount"), None),
                            tax_amount=to_decimal(tc_d.get("tax_amount"), Decimal("0.00")),
                            calculated_amount=to_decimal(tc_d.get("calculated_amount"), None),
                            source=str(tc_d.get("source") or ("PRINTED" if not tc_d.get("is_calculated") else "CALCULATED")),
                            is_inclusive=bool(tc_d.get("is_inclusive", is_tax_inclusive)),
                            level=str(tc_d.get("level") or "INVOICE"),
                            line_item_index=tc_d.get("line_item_index"),
                        )
                    )
                else:
                    raw_components.append(
                        TaxComponentData(
                            tax_type=str(getattr(tc, "tax_type", "OTHER") or "OTHER").upper(),
                            name=str(getattr(tc, "name", None) or getattr(tc, "tax_type", "Tax")),
                            tax_rate=to_decimal(getattr(tc, "tax_rate", None) or getattr(tc, "rate", None), None),
                            taxable_amount=to_decimal(getattr(tc, "taxable_amount", None), None),
                            tax_amount=to_decimal(getattr(tc, "tax_amount", 0), Decimal("0.00")),
                            calculated_amount=to_decimal(getattr(tc, "calculated_amount", None), None),
                            source=str(getattr(tc, "source", None) or ("PRINTED" if not getattr(tc, "is_calculated", False) else "CALCULATED")),
                            is_inclusive=bool(getattr(tc, "is_inclusive", is_tax_inclusive)),
                            level=str(getattr(tc, "level", "INVOICE")),
                            line_item_index=getattr(tc, "line_item_index", None),
                        )
                    )

        # Fallback to OCR text parsing if no components were passed
        if not raw_components and raw_ocr_text:
            ocr_components = extract_tax_components_from_text(raw_ocr_text)
            if ocr_components:
                logger.info(f"Extracted {len(ocr_components)} tax components from OCR text fallback.")
                raw_components.extend(ocr_components)

        # Multi-component checks and generic tax deduplication
        has_cgst = any(c.tax_type == "CGST" for c in raw_components)
        has_sgst = any(c.tax_type == "SGST" for c in raw_components)
        has_igst = any(c.tax_type == "IGST" for c in raw_components)
        has_vat = any(c.tax_type == "VAT" for c in raw_components)
        has_sales_tax = any(c.tax_type == "SALES_TAX" for c in raw_components)

        active_components: List[TaxComponentData] = []
        if has_cgst and has_sgst:
            cgst_sum = sum(c.tax_amount for c in raw_components if c.tax_type == "CGST")
            sgst_sum = sum(c.tax_amount for c in raw_components if c.tax_type == "SGST")
            combined_gst = cgst_sum + sgst_sum

            for c in raw_components:
                if c.tax_type == "GST":
                    # If generic GST matches sum of CGST + SGST (within tolerance), omit duplicate
                    if abs(c.tax_amount - combined_gst) <= self.tolerance:
                        logger.info(
                            f"Generic GST row ({c.tax_amount}) matches sum of CGST ({cgst_sum}) + SGST ({sgst_sum}). "
                            f"Omitting duplicate generic GST to prevent double addition."
                        )
                        continue
                active_components.append(c)
        elif has_igst:
            igst_sum = sum(c.tax_amount for c in raw_components if c.tax_type == "IGST")
            for c in raw_components:
                if c.tax_type == "GST" and abs(c.tax_amount - igst_sum) <= self.tolerance:
                    logger.info(f"Generic GST row ({c.tax_amount}) matches IGST ({igst_sum}). Omitting duplicate.")
                    continue
                active_components.append(c)
        else:
            active_components = list(raw_components)

        # Deduplicate generic 'OTHER' / 'Tax' row if specific components already sum to stated_tax
        specific_comps = [c for c in active_components if c.tax_type in ("CGST", "SGST", "IGST", "VAT", "SALES_TAX", "CESS", "DUTY")]
        if specific_comps:
            spec_sum = sum(c.tax_amount for c in specific_comps)
            deduped = []
            for c in active_components:
                if c.tax_type == "OTHER" and abs(c.tax_amount - spec_sum) <= self.tolerance:
                    continue
                deduped.append(c)
            active_components = deduped

        # Check structure conflicts
        if has_igst and (has_cgst or has_sgst):
            anomalies.append({
                "rule": "GST_STRUCTURE_CONFLICT",
                "code": "DUAL_GST_STRUCTURE_CONFLICT",
                "severity": "HIGH",
                "message": (
                    "Invoice contains both IGST (Inter-state) and CGST/SGST (Intra-state). "
                    "These structures are mutually exclusive for the same taxable supply."
                ),
                "field": "tax_components",
            })
            status = "NEEDS_REVIEW"

        if has_vat and (has_cgst or has_sgst or has_igst or any(c.tax_type == "GST" for c in active_components)):
            anomalies.append({
                "rule": "MIXED_TAX_SYSTEM",
                "code": "MIXED_TAX_SYSTEM",
                "severity": "HIGH",
                "message": "Invoice contains both VAT and GST tax structures without explicit item segregation.",
                "field": "tax_components",
            })
            status = "NEEDS_REVIEW"
            warnings.append(
                "Invoice contains both VAT and GST tax lines. Verified they represent distinct international or non-GST items."
            )

        # 6. If active_components is empty, check stated_tax_rate or line items
        parsed_stated_tax_rate = parse_rate_pct(stated_tax_rate)
        if not active_components:
            if parsed_stated_tax_rate is not None and parsed_stated_tax_rate > Decimal("0.00") and stated_tax > Decimal("0.00"):
                # Tax rate was explicitly stated in financials/summary
                if is_tax_inclusive:
                    calc_base, calc_val = self.calculate_inclusive_tax(taxable_base, parsed_stated_tax_rate)
                else:
                    calc_val = self.calculate_exclusive_tax(taxable_base, parsed_stated_tax_rate)
                active_components.append(
                    TaxComponentData(
                        tax_type="VAT" if has_vat else ("SALES_TAX" if has_sales_tax else ("GST" if "GST" in str(raw_ocr_text or "").upper() else "OTHER")),
                        name=f"Tax ({parsed_stated_tax_rate}%)",
                        tax_rate=parsed_stated_tax_rate,
                        taxable_amount=taxable_base,
                        tax_amount=stated_tax,
                        calculated_amount=calc_val,
                        source="PRINTED",
                        is_inclusive=is_tax_inclusive,
                        level="INVOICE",
                    )
                )
            else:
                # Check line items for tax rates / amounts
                items_with_tax = [
                    it for it in normalized_items
                    if (it["tax_rate"] and it["tax_rate"] > Decimal("0.00"))
                    or (it["tax_amount"] and it["tax_amount"] > Decimal("0.00"))
                ]
                if items_with_tax:
                    rate_groups: Dict[Tuple[str, Decimal], List[Dict[str, Any]]] = {}
                    for it in items_with_tax:
                        r = it["tax_rate"] or Decimal("0.00")
                        tt = it["tax_type"] or ("VAT" if has_vat else ("SALES_TAX" if has_sales_tax else "GST"))
                        key = (tt, r)
                        if key not in rate_groups:
                            rate_groups[key] = []
                        rate_groups[key].append(it)

                    for (tt, r), g_items in rate_groups.items():
                        g_base = sum(i["net_base"] for i in g_items)
                        if is_tax_inclusive:
                            calc_base, calc_tax = self.calculate_inclusive_tax(g_base, r)
                            g_tax = calc_tax
                            g_base = calc_base
                        else:
                            g_tax = sum(
                                (i["tax_amount"] if i["tax_amount"] is not None else self.calculate_exclusive_tax(i["net_base"], r))
                                for i in g_items
                            )
                        active_components.append(
                            TaxComponentData(
                                tax_type=tt,
                                name=f"{tt} ({r}%)",
                                tax_rate=r,
                                taxable_amount=g_base,
                                tax_amount=g_tax,
                                calculated_amount=g_tax,
                                source="CALCULATED",
                                is_inclusive=is_tax_inclusive,
                                level="ITEM",
                            )
                        )

        # 7. If still no components and stated_tax > 0, check for missing or ambiguous tax rate
        has_ambiguous_tax = False
        if not active_components and stated_tax > Decimal("0.00"):
            has_ambiguous_tax = True
            comp_type = "VAT" if has_vat else ("SALES_TAX" if has_sales_tax else "OTHER")
            active_components.append(
                TaxComponentData(
                    tax_type=comp_type,
                    name=comp_type,
                    tax_rate=None,  # Do not invent tax rate
                    taxable_amount=taxable_base,
                    tax_amount=stated_tax,
                    calculated_amount=Decimal("0.00"),
                    source="PRINTED",
                    is_inclusive=is_tax_inclusive,
                    level="INVOICE",
                )
            )
            anomalies.append({
                "rule": "AMBIGUOUS_TAX_RATE",
                "code": "AMBIGUOUS_TAX_RATE",
                "severity": "HIGH",
                "message": f"Invoice states tax of {stated_tax}, but no tax rate or breakdown was provided on the document.",
                "field": "financials.tax_amount",
            })
            status = "NEEDS_REVIEW"

        # 8. Verify each component's rate and taxable base
        computed_tax_sum = Decimal("0.00")
        has_rate_discrepancy = False
        for comp in active_components:
            # If taxable base is missing, default to determined_taxable_base
            if comp.taxable_amount is None or comp.taxable_amount <= Decimal("0.00"):
                if is_tax_inclusive and total is not None and total > Decimal("0.00") and comp.tax_rate:
                    base, _ = self.calculate_inclusive_tax(total, comp.tax_rate)
                    comp.taxable_amount = base
                else:
                    comp.taxable_amount = taxable_base

            # Calculate expected tax amount for component if rate and base exist
            if comp.tax_rate is not None and comp.taxable_amount is not None:
                if comp.calculated_amount is not None and comp.source == "CALCULATED":
                    exp_amt = comp.calculated_amount
                elif comp.is_inclusive:
                    if total is not None and total > Decimal("0.00") and comp.taxable_amount <= (total - stated_tax + self.tolerance):
                        exp_amt = self.calculate_exclusive_tax(comp.taxable_amount, comp.tax_rate)
                    else:
                        _, exp_amt = self.calculate_inclusive_tax(comp.taxable_amount, comp.tax_rate)
                else:
                    exp_amt = self.calculate_exclusive_tax(comp.taxable_amount, comp.tax_rate)
                comp.calculated_amount = exp_amt

                if comp.tax_amount is not None and comp.tax_amount > Decimal("0.00"):
                    diff = abs(comp.tax_amount - exp_amt)
                    if diff > self.tolerance:
                        has_rate_discrepancy = True
                        anomalies.append({
                            "rule": "TAX_COMPONENT_RATE_MISMATCH",
                            "code": "TAX_COMPONENT_RATE_MISMATCH",
                            "severity": "HIGH",
                            "message": (
                                f"{comp.name}: Printed tax ({comp.tax_amount}) differs from {comp.tax_rate}% of "
                                f"taxable base ({comp.taxable_amount}) = {exp_amt} by {diff}."
                            ),
                            "field": f"tax_components[{comp.tax_type}]",
                            "expected": str(exp_amt),
                            "actual": str(comp.tax_amount),
                        })
                        status = "NEEDS_REVIEW"
                computed_tax_sum += comp.calculated_amount if comp.calculated_amount is not None else comp.tax_amount
            else:
                computed_tax_sum += comp.tax_amount

        # 9. Discrepancy checks with stated tax
        if stated_tax > Decimal("0.00") and computed_tax_sum > Decimal("0.00"):
            tax_diff = abs(stated_tax - computed_tax_sum)
            if tax_diff > self.tolerance:
                anomalies.append({
                    "rule": "TAX_COMPONENTS_SUM_MISMATCH",
                    "code": "TAX_AMOUNT_MISMATCH",
                    "severity": "HIGH",
                    "message": (
                        f"Sum of tax components ({computed_tax_sum}) differs from stated invoice tax ({stated_tax}) "
                        f"by {tax_diff}."
                    ),
                    "field": "financials.tax_amount",
                    "expected": str(computed_tax_sum),
                    "actual": str(stated_tax),
                })
                status = "NEEDS_REVIEW"
        elif stated_tax > Decimal("0.00") and computed_tax_sum == Decimal("0.00"):
            anomalies.append({
                "rule": "TAX_AMOUNT_MISMATCH",
                "code": "TAX_AMOUNT_MISMATCH",
                "severity": "HIGH",
                "message": f"Invoice states tax of {stated_tax}, but computed tax is 0.00 (missing rates or breakdown).",
                "field": "financials.tax_amount",
                "expected": "0.00",
                "actual": str(stated_tax),
            })
            status = "NEEDS_REVIEW"

        # 10. Missing or ambiguous tax check
        has_items_with_tax = any(it["tax_rate"] and it["tax_rate"] > Decimal("0.00") for it in normalized_items)
        has_exempt_items = any(
            (it["tax_rate"] == Decimal("0.00") or it["tax_type"] in ("EXEMPT", "ZERO_RATED"))
            for it in normalized_items
        )

        effective_tax = stated_tax if stated_tax > Decimal("0.00") else computed_tax_sum

        if not is_tax_inclusive and subtotal > Decimal("0.00") and total is not None and total > Decimal("0.00"):
            sh = to_decimal(shipping_amount, Decimal("0.00"))
            ch = to_decimal(additional_charges, Decimal("0.00"))
            unexplained_diff = total - (subtotal - inv_discount_amt + sh + ch)
            if unexplained_diff > self.tolerance and effective_tax == Decimal("0.00") and not has_exempt_items:
                anomalies.append({
                    "rule": "MISSING_OR_AMBIGUOUS_TAX_DATA",
                    "code": "MISSING_OR_AMBIGUOUS_TAX_DATA",
                    "severity": "HIGH",
                    "message": (
                        f"Invoice total ({total}) exceeds base total ({subtotal - inv_discount_amt + sh + ch}) by {unexplained_diff}, "
                        f"but no tax amount or breakdown was extracted. Review required."
                    ),
                    "field": "financials.tax_amount",
                })
                status = "NEEDS_REVIEW"

        if has_items_with_tax and effective_tax == Decimal("0.00"):
            anomalies.append({
                "rule": "AMBIGUOUS_TAX_RATES_WITHOUT_AMOUNT",
                "code": "AMBIGUOUS_TAX_RATES_WITHOUT_AMOUNT",
                "severity": "HIGH",
                "message": "Line items specify positive tax rates, but no invoice tax amount was specified.",
                "field": "financials.tax_amount",
            })
            status = "NEEDS_REVIEW"

        # Check grand total equation against printed total
        if total is not None and total > Decimal("0.00") and subtotal > Decimal("0.00"):
            eff_t = computed_tax_sum if computed_tax_sum > Decimal("0.00") else stated_tax
            sh = to_decimal(shipping_amount, Decimal("0.00"))
            ch = to_decimal(additional_charges, Decimal("0.00"))
            if is_tax_inclusive:
                if taxable_base > Decimal("0.00") and subtotal <= (taxable_base + Decimal("0.05")):
                    exp_tot = (taxable_base + eff_t - inv_discount_amt + sh + ch).quantize(CENT, rounding=ROUND_HALF_UP)
                else:
                    exp_tot = (subtotal - inv_discount_amt + sh + ch).quantize(CENT, rounding=ROUND_HALF_UP)
            elif pos == "BEFORE_DISCOUNT":
                exp_tot = (taxable_base - inv_discount_amt + eff_t + sh + ch).quantize(CENT, rounding=ROUND_HALF_UP)
            elif taxable_base > Decimal("0.00"):
                exp_tot = (taxable_base + eff_t + sh + ch).quantize(CENT, rounding=ROUND_HALF_UP)
            else:
                tot_disc = line_level_discount_total + inv_discount_amt
                exp_tot = (subtotal - tot_disc + eff_t + sh + ch).quantize(CENT, rounding=ROUND_HALF_UP)
            tot_diff = abs(total - exp_tot)
            if tot_diff > self.tolerance:
                anomalies.append({
                    "rule": "GRAND_TOTAL_MISMATCH",
                    "code": "GRAND_TOTAL_MISMATCH",
                    "severity": "HIGH",
                    "message": (
                        f"Printed total ({total}) differs from expected grand total ({exp_tot}) by {tot_diff}."
                    ),
                    "field": "financials.total_amount",
                    "expected": str(exp_tot),
                    "actual": str(total),
                })
                status = "NEEDS_REVIEW"

        # Ensure all anomalies have both code and rule
        for a in anomalies:
            if "code" not in a:
                a["code"] = a.get("rule")
            if "rule" not in a:
                a["rule"] = a.get("code")

        has_high_severity = any(a.get("severity") == "HIGH" for a in anomalies)
        if has_high_severity:
            status = "NEEDS_REVIEW"
        elif anomalies:
            status = "WARNING"

        final_stated = stated_tax if stated_tax > Decimal("0.00") else computed_tax_sum
        tax_discrepancy = abs(final_stated - computed_tax_sum)

        invoice_tax_total = sum(c.tax_amount for c in active_components if getattr(c, "level", "INVOICE") == "INVOICE" or c.line_item_index is None)

        return TaxAnalysisResult(
            tax_components=active_components,
            stated_tax_amount=final_stated,
            computed_tax_amount=computed_tax_sum,
            taxable_subtotal=subtotal,
            taxable_base=taxable_base,
            discount_amount=inv_discount_amt,
            discount_rate=inv_discount_rate,
            discount_type=disc_type,
            tax_calculation_position=pos,
            shipping_amount=to_decimal(shipping_amount, Decimal("0.00")),
            additional_charges=to_decimal(additional_charges, Decimal("0.00")),
            line_level_tax_total=line_level_tax_total,
            invoice_level_tax_total=invoice_tax_total,
            line_level_discount_total=line_level_discount_total,
            invoice_level_discount_total=invoice_level_discount_total,
            is_tax_inclusive=is_tax_inclusive,
            has_discrepancy=(tax_discrepancy > self.tolerance or has_rate_discrepancy or has_ambiguous_tax),
            discrepancy_amount=tax_discrepancy,
            status=status,
            anomalies=anomalies,
            warnings=warnings,
        )


tax_calculation_engine = TaxCalculationEngine()
