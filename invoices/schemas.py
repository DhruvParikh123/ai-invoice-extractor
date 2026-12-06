"""
Invoice Extraction Schema module.

Defines Pydantic models for structured AI invoice extraction.
Focuses strictly on extracting raw invoice data (header, vendor, customer, line items,
financial totals, and payment terms) exactly as printed on the document without forcing
any mathematical recalculation or reconciliation.
"""

from typing import List, Optional, Dict, Any
from pydantic import BaseModel, Field, ConfigDict


class VendorExtraction(BaseModel):
    """Extracted vendor / supplier details."""
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    name: Optional[str] = Field(
        default=None,
        description="Vendor or supplier company/individual name as printed on the invoice."
    )
    address: Optional[str] = Field(
        default=None,
        description="Full vendor address (street, city, state, postal code, country)."
    )
    phone: Optional[str] = Field(
        default=None,
        description="Vendor contact phone number."
    )
    email: Optional[str] = Field(
        default=None,
        description="Vendor contact email address."
    )
    tax_id: Optional[str] = Field(
        default=None,
        description="Vendor Tax ID, VAT, GSTIN, EIN, or business registration number."
    )
    website: Optional[str] = Field(
        default=None,
        description="Vendor website URL."
    )
    bank_name: Optional[str] = Field(
        default=None,
        description="Vendor bank name for payment remittance."
    )
    bank_account_number: Optional[str] = Field(
        default=None,
        description="Vendor bank account number."
    )
    iban: Optional[str] = Field(
        default=None,
        description="Vendor IBAN number."
    )
    swift_code: Optional[str] = Field(
        default=None,
        description="Vendor SWIFT / BIC code."
    )


class CustomerExtraction(BaseModel):
    """Extracted customer / bill-to details."""
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    name: Optional[str] = Field(
        default=None,
        description="Customer or client company/individual name being billed."
    )
    address: Optional[str] = Field(
        default=None,
        description="Customer billing address (street, city, state, postal code, country)."
    )
    phone: Optional[str] = Field(
        default=None,
        description="Customer contact phone number."
    )
    email: Optional[str] = Field(
        default=None,
        description="Customer contact email address."
    )
    tax_id: Optional[str] = Field(
        default=None,
        description="Customer Tax ID / VAT number if specified."
    )


class LineItemExtraction(BaseModel):
    """
    Extracted line item details.
    All fields capture raw values as printed. Do not calculate or reconcile.
    """
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    description: Optional[str] = Field(
        default=None,
        description="Item or service description (e.g. 'Test product #1')."
    )
    item_code: Optional[str] = Field(
        default=None,
        description="Product code, SKU, or part number if present."
    )
    quantity: Optional[str] = Field(
        default=None,
        description="Raw quantity as stated on the invoice (e.g. '1', '2.5'). Do not calculate."
    )
    unit_price: Optional[str] = Field(
        default=None,
        description="Raw unit price or rate as stated (e.g. '$15.00', '15'). Do not calculate."
    )
    tax_rate: Optional[str] = Field(
        default=None,
        description="Tax rate or percentage for this item (e.g. '10%', '0.10', '18%')."
    )
    tax_amount: Optional[str] = Field(
        default=None,
        description="Raw tax amount for this item if stated."
    )
    tax_type: Optional[str] = Field(
        default=None,
        description="Tax type if stated for this line item (e.g. 'CGST+SGST', 'IGST', 'GST', 'VAT', 'EXEMPT', 'ZERO_RATED')."
    )
    is_inclusive: Optional[bool] = Field(
        default=False,
        description="True if this line item's price is tax-inclusive."
    )
    discount_amount: Optional[str] = Field(
        default=None,
        description="Raw line-item discount amount if stated (e.g. '$2.00', '5.00')."
    )
    discount_rate: Optional[str] = Field(
        default=None,
        description="Raw line-item discount percentage if stated (e.g. '5%', '10%')."
    )
    total_price: Optional[str] = Field(
        default=None,
        description="Raw line total / amount as stated on the invoice table (e.g. '$15.00'). Do not calculate."
    )


class TaxComponentExtraction(BaseModel):
    """
    Extracted individual tax component (CGST, SGST, IGST, generic GST, VAT, Cess, Sales Tax, etc.).
    Captures printed rate, taxable base, actual tax amount, and whether printed or calculated.
    """
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    tax_type: Optional[str] = Field(
        default="OTHER",
        description="Standardized tax type: 'CGST', 'SGST', 'IGST', 'GST', 'VAT', 'SALES_TAX', 'CESS', 'DUTY', or 'OTHER'."
    )
    name: Optional[str] = Field(
        default=None,
        description="Tax label as printed on invoice (e.g. 'CGST (9%)', 'SGST (9%)', 'IGST 18%', 'VAT 20%', 'Sales Tax 8.25%')."
    )
    rate: Optional[str] = Field(
        default=None,
        description="Tax rate percentage if stated (e.g. '9%', '18', '20%')."
    )
    taxable_amount: Optional[str] = Field(
        default=None,
        description="Taxable base / tax base amount on which this tax component is assessed."
    )
    tax_amount: Optional[str] = Field(
        default=None,
        description="Actual tax amount for this component as printed on the invoice."
    )
    is_inclusive: Optional[bool] = Field(
        default=False,
        description="True if this tax was included in the base item/subtotal price."
    )
    is_calculated: Optional[bool] = Field(
        default=False,
        description="True if this amount was derived/calculated rather than explicitly printed."
    )
    level: Optional[str] = Field(
        default="INVOICE",
        description="Tax component assessment level: 'INVOICE' for invoice-level tax, 'ITEM' for line-item tax."
    )


class PaymentInfoExtraction(BaseModel):
    """Extracted payment terms and status."""
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    payment_terms: Optional[str] = Field(
        default=None,
        description="Payment terms as stated (e.g. 'Due on receipt', 'Net 30')."
    )
    payment_method: Optional[str] = Field(
        default=None,
        description="Payment method specified (e.g. 'Bank Transfer', 'Credit Card', 'Check')."
    )
    paid_status: Optional[str] = Field(
        default=None,
        description="Payment status as printed (e.g. 'No', 'Paid', 'Unpaid')."
    )


class FinancialTotalsExtraction(BaseModel):
    """
    Extracted financial totals from the invoice summary block.
    Extract exactly what appears on the document. Do not perform math or adjustments.
    """
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    currency: Optional[str] = Field(
        default=None,
        description="Currency code or symbol (e.g. 'USD', '$', 'EUR', 'GBP', 'INR')."
    )
    subtotal: Optional[str] = Field(
        default=None,
        description="Raw subtotal amount as stated on invoice (e.g. '$100.00'). Do not calculate."
    )
    discount_amount: Optional[str] = Field(
        default=None,
        description="Raw invoice-level discount amount as stated (e.g. '$10.00', '1,000.00')."
    )
    discount_rate: Optional[str] = Field(
        default=None,
        description="Raw invoice-level discount percentage if stated (e.g. '10%', '5%')."
    )
    discount_type: Optional[str] = Field(
        default=None,
        description="Discount classification if discernible: 'PERCENTAGE', 'FIXED', or null."
    )
    taxable_amount: Optional[str] = Field(
        default=None,
        description="Raw taxable base / net subtotal on which invoice-level tax is calculated (e.g. '$9,000.00')."
    )
    tax_amount: Optional[str] = Field(
        default=None,
        description="Raw total tax / VAT amount as stated on invoice (e.g. '$10.00')."
    )
    tax_rate: Optional[str] = Field(
        default=None,
        description="Tax percentage if stated in summary (e.g. '10%', '18%')."
    )
    tax_calculation_position: Optional[str] = Field(
        default=None,
        description="Whether tax is assessed 'AFTER_DISCOUNT', 'BEFORE_DISCOUNT', 'LINE_LEVEL', or 'AMBIGUOUS'."
    )
    is_tax_inclusive: Optional[bool] = Field(
        default=False,
        description="True if invoice total/subtotal is inclusive of taxes."
    )
    tax_components: List[TaxComponentExtraction] = Field(
        default_factory=list,
        description="List of individual tax components (CGST, SGST, IGST, GST, VAT, Sales Tax, etc.) extracted from the invoice."
    )
    shipping_amount: Optional[str] = Field(
        default=None,
        description="Raw shipping, freight, or postage amount as stated (e.g. '$5.00')."
    )
    additional_charges: Optional[str] = Field(
        default=None,
        description="Raw additional charges, packaging, handling, or surcharges as stated."
    )
    total_amount: Optional[str] = Field(
        default=None,
        description="Raw final total amount as stated on invoice (e.g. '$115.00'). Do not calculate."
    )
    amount_paid: Optional[str] = Field(
        default=None,
        description="Amount already paid if shown on invoice."
    )
    balance_due: Optional[str] = Field(
        default=None,
        description="Remaining balance due as printed."
    )


class InvoiceExtractionSchema(BaseModel):
    """
    Root Invoice Extraction Schema.
    
    Designed for AI / Vision / LLM extraction of invoice documents.
    Captures raw extracted values without performing calculations.
    """
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    invoice_number: Optional[str] = Field(
        default=None,
        description="Invoice number / identifier (e.g. 'INV-0852', '998877')."
    )
    invoice_date: Optional[str] = Field(
        default=None,
        description="Invoice issue date as written (e.g. '09/01/2019', '2026-10-01')."
    )
    due_date: Optional[str] = Field(
        default=None,
        description="Payment due date as written (e.g. '09/02/2019')."
    )
    purchase_order_number: Optional[str] = Field(
        default=None,
        description="PO number or reference if present."
    )

    vendor: Optional[VendorExtraction] = Field(
        default_factory=VendorExtraction,
        description="Supplier / vendor details."
    )
    customer: Optional[CustomerExtraction] = Field(
        default_factory=CustomerExtraction,
        description="Bill-to customer / client details."
    )
    shipping_address: Optional[str] = Field(
        default=None,
        description="Ship-to address if distinct from billing address."
    )

    line_items: List[LineItemExtraction] = Field(
        default_factory=list,
        description="List of extracted line items. Extract all rows as written without computing totals."
    )

    financials: Optional[FinancialTotalsExtraction] = Field(
        default_factory=FinancialTotalsExtraction,
        description="Financial breakdown (subtotal, tax, shipping, total) as written on the invoice."
    )

    tax_components: List[TaxComponentExtraction] = Field(
        default_factory=list,
        description="All individual tax components extracted from the document (CGST, SGST, IGST, GST, VAT, Cess, etc.)."
    )
    is_tax_inclusive: Optional[bool] = Field(
        default=False,
        description="True if invoice total and item prices are tax-inclusive."
    )

    payment: Optional[PaymentInfoExtraction] = Field(
        default_factory=PaymentInfoExtraction,
        description="Payment terms, methods, and status."
    )

    notes: Optional[str] = Field(
        default=None,
        description="Notes, remarks, or thank-you messages printed on the invoice."
    )
    terms_and_conditions: Optional[str] = Field(
        default=None,
        description="Terms and conditions text printed on the invoice."
    )
    raw_ocr_text: Optional[str] = Field(
        default=None,
        description="Raw OCR text content from which this invoice was extracted."
    )

    @classmethod
    def get_json_schema(cls) -> Dict[str, Any]:
        """Return standard JSON Schema representation for LLM structured output / function calling."""
        return cls.model_json_schema()

    def to_dict(self) -> Dict[str, Any]:
        """Convert model to clean Python dictionary."""
        return self.model_dump(exclude_none=True)

    def to_json(self, indent: int = 2) -> str:
        """Convert model to pretty JSON string."""
        return self.model_dump_json(indent=indent, exclude_none=True)

    @staticmethod
    def get_system_prompt() -> str:
        """Standard system instructions for AI models performing extraction against this schema."""
        return (
            "You are an expert invoice data extraction assistant.\n"
            "Extract all invoice fields from the provided invoice text or image into the exact JSON schema provided.\n\n"
            "IMPORTANT GUIDELINES:\n"
            "1. Extract ONLY what is explicitly stated on the invoice. Do NOT calculate, recalculate, or alter any numbers.\n"
            "2. DISCOUNT EXTRACTION RULES:\n"
            "   - Extract invoice-level discounts into `financials.discount_amount`, `financials.discount_rate` (e.g. '10%'), and `financials.discount_type` ('PERCENTAGE' or 'FIXED').\n"
            "   - Extract line-level discounts directly into each item's `discount_amount` and `discount_rate` if printed on the line item row.\n"
            "   - Distinguish line-item discounts from invoice-level subtotal discounts.\n"
            "3. TAXABLE AMOUNT & TAX BASE RULES:\n"
            "   - Extract the printed taxable amount / tax base into `financials.taxable_amount`.\n"
            "   - Determine whether tax is calculated on the discounted taxable amount or on the gross subtotal:\n"
            "     * Set `financials.tax_calculation_position` to 'AFTER_DISCOUNT' if tax is assessed on subtotal minus discount.\n"
            "     * Set `financials.tax_calculation_position` to 'BEFORE_DISCOUNT' if tax is assessed on gross subtotal before discount.\n"
            "     * Set `financials.tax_calculation_position` to 'LINE_LEVEL' if taxes are calculated per line item.\n"
            "     * Set `financials.tax_calculation_position` to 'AMBIGUOUS' if the base or discount treatment is unclear or ambiguous from the invoice.\n"
            "4. TAX EXTRACTION RULES:\n"
            "   - Extract ALL applicable tax components separately into the `tax_components` list.\n"
            "   - Recognize specific tax types: 'CGST' (Central GST), 'SGST' (State GST), 'IGST' (Integrated GST), "
            "'GST' (generic combined GST), 'VAT' (Value Added Tax), 'SALES_TAX' (Sales Tax), 'CESS', 'DUTY', and 'OTHER'.\n"
            "   - For Indian GST with CGST and SGST: extract BOTH separately with their individual rates (e.g., 9% CGST and 9% SGST) "
            "and amounts. Do not discard or merge them into a single line.\n"
            "   - For inter-state GST with IGST: extract as 'IGST'.\n"
            "   - For VAT invoices: extract as 'VAT' with applicable rate (e.g. 20%).\n"
            "   - For Sales Tax: extract as 'SALES_TAX' with applicable rate (e.g. 8.25%).\n"
            "   - For each tax component, extract: `tax_type`, `name`, `rate` (e.g. '9%'), `taxable_amount` (tax base), `tax_amount`, and `level` ('INVOICE' or 'ITEM').\n"
            "   - Set `is_inclusive` to true if prices or totals are explicitly stated as tax-inclusive or VAT-inclusive.\n"
            "   - Note exempt or zero-rated items where indicated (`tax_rate`: '0%' or 'EXEMPT').\n"
            "   - Do NOT assume every invoice uses GST or VAT. Do NOT invent tax rates or bases when not stated.\n"
            "5. CHARGES & TOTALS:\n"
            "   - Extract shipping / freight into `financials.shipping_amount`.\n"
            "   - Extract additional fees / surcharges into `financials.additional_charges`.\n"
            "   - Extract final payable grand total into `financials.total_amount`.\n"
            "6. If a field or line item is not present on the invoice, set it to null or leave it empty.\n"
            "7. Preserve raw text, currency symbols, and date formats exactly as they appear."
        )
