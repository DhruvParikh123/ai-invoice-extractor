"""
Invoice Saver Service.

Executes the complete invoice processing lifecycle:
  OCR (PaddleOCR 3.x)
   ↓
  Gemini AI (Structured Extraction)
   ↓
  Validation (InvoiceValidator)
   ↓
  Save to Database:
    - Vendor (Get or Create)
    - Invoice (Header, Financials, AI Telemetry)
    - InvoiceItem (Line items)
    - InvoiceDocument (Linked Document & AI Metadata)
"""

import os
import re
import logging
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Union, Dict, Any, Optional, List
from django.db import transaction
from django.utils import timezone
from django.core.files import File

# pyrefly: ignore [missing-import]
from .schemas import InvoiceExtractionSchema
# pyrefly: ignore [missing-import]
from .invoice_validator import (
    InvoiceValidator,
    ValidationResult,
    validate_invoice,
    extract_order_number,
    resolve_invoice_number_fallback,
)

logger = logging.getLogger(__name__)


class InvoiceSaverError(Exception):
    """Custom exception raised when invoice saving pipeline fails."""
    pass


def parse_monetary_decimal(
    val: Any,
    default: Optional[Decimal] = Decimal("0.00"),
    allow_none: bool = False,
    field_name: str = "amount",
) -> Optional[Decimal]:
    """
    Robust decimal parsing for monetary and quantity fields.
    Handles:
      - None, empty strings, whitespace deliberately (falls back to default or None)
      - Numeric types (int, float, Decimal)
      - Formatted strings (e.g. '$1,250.50', 'EUR 430.00', ' 25.00 ')
      - Invalid numeric strings (raises InvoiceSaverError)
    """
    if val is None:
        if allow_none:
            return None
        return default

    if isinstance(val, Decimal):
        return val.quantize(Decimal("0.01"))

    if isinstance(val, (int, float)):
        return Decimal(str(val)).quantize(Decimal("0.01"))

    s = str(val).strip()
    if not s:
        if allow_none:
            return None
        return default

    # Strip currency symbols, commas, and whitespace
    cleaned = re.sub(r"[^\d.-]", "", s)
    if not cleaned or cleaned in {"-", "."}:
        if allow_none:
            return None
        raise InvoiceSaverError(f"Invalid monetary value '{val}' for field '{field_name}'")

    try:
        return Decimal(cleaned).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        raise InvoiceSaverError(f"Invalid monetary value '{val}' for field '{field_name}'")


def parse_rate(
    val: Any,
    default: Optional[Decimal] = None,
    allow_none: bool = True,
    field_name: str = "rate",
) -> Optional[Decimal]:
    """
    Robust rate parser for discount rates and tax component rates.
    Handles '10%', '10.0', 10, None, empty strings.
    """
    if val is None:
        return None if allow_none else (default or Decimal("0.00"))

    if isinstance(val, (int, float, Decimal)):
        try:
            return Decimal(str(val)).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            if allow_none:
                return None
            raise InvoiceSaverError(f"Malformed numeric rate '{val}' for field '{field_name}'")

    s = str(val).strip()
    if not s:
        return None if allow_none else (default or Decimal("0.00"))

    if "%" in s:
        cleaned = s.replace("%", "").strip()
        try:
            return Decimal(cleaned).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            raise InvoiceSaverError(f"Malformed percentage rate '{val}' for field '{field_name}'")

    try:
        return Decimal(s).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        if allow_none:
            return None
        raise InvoiceSaverError(f"Malformed rate '{val}' for field '{field_name}'")


def parse_tax_rate(
    val: Any,
    tax_amount: Optional[Decimal] = None,
    default: Decimal = Decimal("0.00"),
    item_index: Optional[int] = None,
) -> Decimal:
    """
    Robust tax rate parser supporting:
      - Valid numeric representations: "5", "5.0", 5, 5.0, Decimal("5.00"), "0.00"
      - Percentage strings: "20.0%", "5.5%", "5%", "0.0%"
      - Genuinely absent values: None, "", whitespace -> returns default (Decimal("0.00"))
      - Valid zero tax: "0", "0.00", "0.0%", 0 -> returns Decimal("0.00")
      - Malformed values: "N/A", "invalid", etc. -> raises InvoiceSaverError (does not silently convert to 0)
    """
    # 1. Genuinely absent: None
    if val is None:
        return default

    # 2. Already numeric / Decimal
    if isinstance(val, (int, float, Decimal)):
        try:
            return Decimal(str(val)).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            raise InvoiceSaverError(
                f"Malformed numeric tax rate '{val}' for line item #{item_index or '?'}"
            )

    # 3. String representation
    s = str(val).strip()
    if not s:
        # Empty string or whitespace only: genuinely absent
        return default

    # Percentage string e.g. "20.0%", "5.5%", "5%"
    if "%" in s:
        cleaned = s.replace("%", "").strip()
        try:
            return Decimal(cleaned).quantize(Decimal("0.01"))
        except (InvalidOperation, ValueError):
            raise InvoiceSaverError(
                f"Malformed percentage tax rate '{val}' for line item #{item_index or '?'}"
            )

    # Direct numeric string e.g. "5", "5.0", "0.00"
    try:
        return Decimal(s).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        # Malformed string: e.g. "N/A", "exempt", "invalid"
        # Requirement 4: Do not silently convert malformed tax rates to zero if doing so could change
        # the invoice's tax calculation. Fallback is used ONLY when field is genuinely absent.
        raise InvoiceSaverError(
            f"Malformed tax rate '{val}' for line item #{item_index or '?'}. "
            f"Malformed tax rates cannot be converted to zero as it may invalidate invoice tax calculations."
        )


class InvoiceSaver:
    """
    Orchestrates the end-to-end pipeline:
    OCR -> Gemini Extraction -> Validation -> Database Persistence.
    """

    def __init__(self, validator: Optional[InvoiceValidator] = None):
        self.validator = validator or InvoiceValidator()

    @staticmethod
    def _resolve_company(company=None, user=None, document=None):
        """Helper to resolve company context from explicit args, user, document, or default."""
        from companies.models import Company

        if company:
            if isinstance(company, (int, str)) and str(company).isdigit():
                found = Company.objects.filter(pk=int(company)).first()
                if found:
                    return found
            return company

        if user and getattr(user, "company", None):
            return user.company

        if document and getattr(document, "uploaded_by", None) and document.uploaded_by.company:
            return document.uploaded_by.company

        # Fallback to the first active company in the system
        first_company = Company.objects.filter(is_active=True).first()
        if not first_company:
            first_company = Company.objects.create(
                name="Default Enterprise Organization",
                default_currency="USD",
            )
            logger.info(f"Created default company: {first_company.name}")
        return first_company

    @staticmethod
    def _resolve_or_create_vendor(vendor_data: Dict[str, Any], company) -> Any:
        """Find or create a Vendor matching extracted details under the given company."""
        from vendors.models import Vendor

        name = (vendor_data.get("name") or "Unknown Vendor").strip()
        email = (vendor_data.get("email") or "").strip()
        address = (vendor_data.get("address") or "").strip()
        phone = (vendor_data.get("phone") or "").strip()
        tax_id = (vendor_data.get("tax_id") or "").strip()

        # Try matching by name and company
        vendor, created = Vendor.objects.get_or_create(
            company=company,
            name=name,
            defaults={
                "email": email,
                "address": address,
                "phone": phone,
                "tax_id": tax_id,
            },
        )

        # Update missing fields if vendor already existed
        if not created:
            updated = False
            if not vendor.email and email:
                vendor.email = email
                updated = True
            if not vendor.address and address:
                vendor.address = address
                updated = True
            if not vendor.tax_id and tax_id:
                vendor.tax_id = tax_id
                updated = True
            if not vendor.phone and phone:
                vendor.phone = phone
                updated = True
            if updated:
                vendor.save()

        return vendor

    def save(
        self,
        validation_result: ValidationResult,
        document: Optional[Any] = None,
        company: Optional[Any] = None,
        user: Optional[Any] = None,
        raw_schema: Optional[InvoiceExtractionSchema] = None,
        update_existing: bool = True,
    ) -> Dict[str, Any]:
        """
        Save validated invoice data to the database inside an atomic transaction:
          1. Vendor (get or create under company)
          2. Invoice master record
          3. InvoiceItem records
          4. InvoiceDocument record (linking & metadata)

        Args:
            validation_result: Output from InvoiceValidator.
            document: Optional InvoiceDocument instance.
            company: Optional Company instance.
            user: Optional User instance.
            raw_schema: Optional original InvoiceExtractionSchema.
            update_existing: If True, update existing invoice with same vendor + invoice_number.

        Returns:
            Dict[str, Any] with invoice, items, and status summary.
        """
        # pyrefly: ignore [missing-import]
        from .models import Invoice, InvoiceItem, InvoiceTaxLine

        norm = validation_result.normalized_data
        company = self._resolve_company(company=company, user=user, document=document)
        user = user or (document.uploaded_by if document else None)

        vendor_data = norm.get("vendor") or {}
        vendor = self._resolve_or_create_vendor(vendor_data, company)

        raw_inv_num = (norm.get("invoice_number") or "").strip()
        if not raw_inv_num:
            if raw_schema:
                raw_inv_num = (
                    resolve_invoice_number_fallback(
                        explicit_invoice_number=raw_schema.invoice_number,
                        raw_ocr_text=raw_schema.raw_ocr_text,
                        notes=raw_schema.notes,
                        purchase_order_number=raw_schema.purchase_order_number,
                    )
                    or ""
                ).strip()
            if not raw_inv_num and document and document.ocr_extracted_text:
                raw_inv_num = (
                    resolve_invoice_number_fallback(
                        explicit_invoice_number=None,
                        raw_ocr_text=document.ocr_extracted_text,
                    )
                    or ""
                ).strip()

        invoice_number = raw_inv_num if raw_inv_num else f"INV-GEN-{int(timezone.now().timestamp())}"
        invoice_date = norm.get("invoice_date") or timezone.now().date()
        due_date = norm.get("due_date")

        currency = (norm.get("currency") or "USD")[:3].upper()
        subtotal = parse_monetary_decimal(norm.get("subtotal"), default=Decimal("0.00"), field_name="subtotal")
        tax_amount = parse_monetary_decimal(norm.get("tax_amount"), default=Decimal("0.00"), field_name="tax_amount")
        discount_amount = parse_monetary_decimal(norm.get("discount_amount"), default=Decimal("0.00"), field_name="discount_amount")
        discount_rate = parse_rate(norm.get("discount_rate"), allow_none=True, field_name="discount_rate")
        discount_type = norm.get("discount_type") or "FIXED"
        taxable_amount = parse_monetary_decimal(norm.get("taxable_amount"), default=None, allow_none=True, field_name="taxable_amount")
        tax_calculation_position = norm.get("tax_calculation_position") or "UNKNOWN"
        shipping_amount = parse_monetary_decimal(norm.get("shipping_amount"), default=Decimal("0.00"), field_name="shipping_amount")
        additional_charges = parse_monetary_decimal(norm.get("additional_charges"), default=Decimal("0.00"), field_name="additional_charges")
        total_amount = parse_monetary_decimal(norm.get("total_amount"), default=Decimal("0.00"), field_name="total_amount")
        is_tax_inclusive = bool(norm.get("is_tax_inclusive", False))

        conf_val = round(validation_result.confidence_score, 2) if validation_result.confidence_score is not None else 0.00
        confidence_score = Decimal(str(conf_val)).quantize(Decimal("0.01"))
        anomaly_detected = validation_result.anomalies_detected

        # Determine invoice status based on validation result
        if validation_result.status == "PASSED":
            inv_status = Invoice.Status.PENDING_APPROVAL
        elif validation_result.status == "WARNING":
            inv_status = Invoice.Status.DRAFT
        else:
            inv_status = Invoice.Status.DRAFT

        notes_parts = []
        if norm.get("notes"):
            notes_parts.append(str(norm.get("notes")))
        if validation_result.warnings:
            notes_parts.append(f"Warnings: {'; '.join(validation_result.warnings)}")
        if validation_result.anomalies:
            notes_parts.append(f"Anomalies: {len(validation_result.anomalies)} flagged")
        notes_text = " | ".join(notes_parts)

        with transaction.atomic():
            # Strict Idempotency: If document already has an associated invoice, reuse it
            existing_invoice = None
            if document and document.invoice:
                existing_invoice = document.invoice
                if existing_invoice.invoice_number != invoice_number:
                    collision = (
                        Invoice.objects.filter(vendor=vendor, invoice_number=invoice_number)
                        .exclude(pk=existing_invoice.pk)
                        .first()
                    )
                    if not collision:
                        existing_invoice.invoice_number = invoice_number
            elif not existing_invoice:
                existing_invoice = Invoice.objects.filter(
                    vendor=vendor,
                    invoice_number=invoice_number,
                    company=company,
                ).first()

            if existing_invoice:
                invoice = existing_invoice
                created = False
            else:
                # Create Invoice master record
                invoice, created = Invoice.objects.get_or_create(
                    vendor=vendor,
                    invoice_number=invoice_number,

                    defaults={
                        "company": company,
                        "invoice_date": invoice_date,
                        "due_date": due_date,
                        "status": inv_status,
                        "currency": currency,
                        "subtotal": subtotal,
                        "tax_amount": tax_amount,
                        "discount_amount": discount_amount,
                        "discount_rate": discount_rate,
                        "discount_type": discount_type,
                        "taxable_amount": taxable_amount,
                        "tax_calculation_position": tax_calculation_position,
                        "shipping_amount": shipping_amount,
                        "additional_charges": additional_charges,
                        "total_amount": total_amount,
                        "is_tax_inclusive": is_tax_inclusive,
                        "ai_confidence_score": confidence_score,
                        "ai_anomaly_detected": anomaly_detected,
                        "notes": notes_text,
                        "created_by": user,
                    },
                )

            if not created and update_existing:
                invoice.company = company
                invoice.invoice_date = invoice_date
                invoice.due_date = due_date
                invoice.currency = currency
                invoice.subtotal = subtotal
                invoice.tax_amount = tax_amount
                invoice.discount_amount = discount_amount
                invoice.discount_rate = discount_rate
                invoice.discount_type = discount_type
                invoice.taxable_amount = taxable_amount
                invoice.tax_calculation_position = tax_calculation_position
                invoice.shipping_amount = shipping_amount
                invoice.additional_charges = additional_charges
                invoice.total_amount = total_amount
                invoice.is_tax_inclusive = is_tax_inclusive
                invoice.ai_confidence_score = confidence_score
                invoice.ai_anomaly_detected = anomaly_detected
                invoice.notes = notes_text
                if invoice.status in (Invoice.Status.DRAFT, Invoice.Status.PENDING_APPROVAL):
                    invoice.status = inv_status
                invoice.save()

                # Clean existing items and tax lines before repopulating
                invoice.items.all().delete()
                invoice.tax_lines.all().delete()

            # Create line items
            line_items_data = norm.get("line_items") or []
            created_items: List[InvoiceItem] = []

            for idx, item_data in enumerate(line_items_data, 1):
                desc = (item_data.get("description") or "Item").strip()
                code = (item_data.get("item_code") or "").strip()
                qty = parse_monetary_decimal(item_data.get("quantity"), default=Decimal("1.00"), field_name=f"line_items[{idx}].quantity")
                price = parse_monetary_decimal(item_data.get("unit_price"), default=Decimal("0.00"), field_name=f"line_items[{idx}].unit_price")
                item_tot = parse_monetary_decimal(item_data.get("total_price"), default=Decimal("0.00"), field_name=f"line_items[{idx}].total_price")
                item_disc_amt = parse_monetary_decimal(item_data.get("discount_amount"), default=Decimal("0.00"), field_name=f"line_items[{idx}].discount_amount")
                item_disc_rate = parse_rate(item_data.get("discount_rate"), allow_none=True, field_name=f"line_items[{idx}].discount_rate")

                # Safe logging of tax_rate before conversion (Requirement 2)
                raw_tax_rate = item_data.get("tax_rate")
                rate_type = type(raw_tax_rate).__name__
                safe_rate_repr = str(raw_tax_rate)[:20] if raw_tax_rate is not None else "<absent>"
                logger.debug(
                    f"[InvoiceSaver] Inspecting line item #{idx} tax_rate before conversion: "
                    f"type={rate_type}, value='{safe_rate_repr}'"
                )

                t_amt = parse_monetary_decimal(item_data.get("tax_amount"), default=Decimal("0.00"), field_name=f"line_items[{idx}].tax_amount")
                t_rate = parse_tax_rate(raw_tax_rate, tax_amount=t_amt, default=Decimal("0.00"), item_index=idx)

                # In case unit price is zero but total price exists, calculate unit price
                if price == Decimal("0.00") and item_tot > Decimal("0.00") and qty > Decimal("0.00"):
                    price = (item_tot / qty).quantize(Decimal("0.01"))

                # In case total price is zero, compute from qty * price
                if item_tot == Decimal("0.00") and price > Decimal("0.00"):
                    item_tot = (qty * price).quantize(Decimal("0.01"))

                item = InvoiceItem(
                    invoice=invoice,
                    description=desc,
                    item_code=code,
                    quantity=qty,
                    unit_price=price,
                    discount_amount=item_disc_amt,
                    discount_rate=item_disc_rate,
                    tax_rate=t_rate,
                    tax_amount=t_amt,
                    total_price=item_tot,
                )
                item.save()
                created_items.append(item)

            # Persist individual normalized tax components
            tax_components_data = norm.get("tax_components") or []
            for tc_idx, tc_dict in enumerate(tax_components_data, 1):
                tc_rate = parse_rate(tc_dict.get("tax_rate"), allow_none=True, field_name=f"tax_components[{tc_idx}].tax_rate")
                tc_taxable = parse_monetary_decimal(tc_dict.get("taxable_amount"), default=None, allow_none=True, field_name=f"tax_components[{tc_idx}].taxable_amount")
                tc_amt = parse_monetary_decimal(tc_dict.get("tax_amount"), default=Decimal("0.00"), field_name=f"tax_components[{tc_idx}].tax_amount")
                tc_calc = parse_monetary_decimal(tc_dict.get("calculated_amount"), default=None, allow_none=True, field_name=f"tax_components[{tc_idx}].calculated_amount")
                InvoiceTaxLine.objects.create(
                    invoice=invoice,
                    tax_type=tc_dict.get("tax_type", "OTHER"),
                    name=tc_dict.get("name") or tc_dict.get("tax_type", "Tax"),
                    tax_rate=tc_rate,
                    taxable_amount=tc_taxable,
                    tax_amount=tc_amt,
                    calculated_amount=tc_calc,
                    source=tc_dict.get("source", "PRINTED"),
                    is_inclusive=bool(tc_dict.get("is_inclusive", False)),
                )

            # Update InvoiceDocument record
            if document:
                document.invoice = invoice
                document.status = (
                    document.ProcessingStatus.COMPLETED
                    if validation_result.is_valid
                    else document.ProcessingStatus.COMPLETED
                )
                document.processed_at = timezone.now()

                # Compile rich AI raw data telemetry
                existing_meta = document.ai_raw_data or {}
                existing_meta["extracted_invoice"] = norm
                existing_meta["validation"] = validation_result.to_dict()
                if raw_schema:
                    existing_meta["raw_schema"] = raw_schema.to_dict()

                document.ai_raw_data = existing_meta
                document.save(update_fields=["invoice", "status", "processed_at", "ai_raw_data"])

        logger.info(
            f"Successfully saved Invoice #{invoice.invoice_number} (ID {invoice.id}) with "
            f"{len(created_items)} items. Linked Document: {document.id if document else 'None'}"
        )

        return {
            "success": True,
            "invoice_id": invoice.id,
            "invoice_number": invoice.invoice_number,
            "vendor_name": vendor.name,
            "company_name": company.name,
            "total_amount": float(invoice.total_amount),
            "currency": invoice.currency,
            "status": invoice.status,
            "confidence_score": float(invoice.ai_confidence_score),
            "anomalies_detected": invoice.ai_anomaly_detected,
            "items_count": len(created_items),
            "document_id": document.id if document else None,
            "validation_status": validation_result.status,
        }

    def process_and_save(
        self,
        file_source: Union[str, Path, Any],
        company: Optional[Any] = None,
        user: Optional[Any] = None,
        lang: str = "en",
        model_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Execute the full 4-stage pipeline:
          OCR -> Gemini -> Validation -> Save to Invoice + InvoiceItem + InvoiceDocument.

        Args:
            file_source: Path to file (str/Path) or existing InvoiceDocument instance.
            company: Target Company instance.
            user: User triggering the process.
            lang: OCR language (default 'en').
            model_name: Optional Gemini model override.

        Returns:
            Dict[str, Any]: Complete execution result summary.
        """
        from documents.models import InvoiceDocument
        from documents.services.ocr_service import extract_text_from_image, paddle_ocr_service
        from documents.services.ai_service import extract_invoice_from_ocr_text
        from .po_service import apply_debug_delay

        document = None
        file_path_str = None

        if isinstance(file_source, InvoiceDocument):
            document = file_source
            file_path_str = document.file.path if hasattr(document.file, "path") else None
        elif isinstance(file_source, (str, Path)):
            file_path_str = str(file_source)
            if not os.path.exists(file_path_str):
                raise FileNotFoundError(f"Invoice file not found: {file_path_str}")

            # Find existing or create an InvoiceDocument record for this file
            file_name = os.path.basename(file_path_str)
            ext = os.path.splitext(file_name)[1].lstrip(".").upper() or "IMAGE"
            file_size = os.path.getsize(file_path_str)

            with open(file_path_str, "rb") as f:
                document = InvoiceDocument.objects.create(
                    file=File(f, name=file_name),
                    file_name=file_name,
                    file_type=ext,
                    file_size=file_size,
                    uploaded_by=user,
                    status=InvoiceDocument.ProcessingStatus.PROCESSING,
                )

        # -------------------------------------------------------------
        # STEP 1: OCR
        # -------------------------------------------------------------
        logger.info(f"[Step 1/4] Running OCR on {file_path_str or document.id}...")
        ocr_result = paddle_ocr_service.extract_text_and_layout(file_path_str or document.file.path)
        ocr_text = ocr_result["full_text"]

        if document:
            document.ocr_extracted_text = ocr_text
            document.save(update_fields=["ocr_extracted_text"])

        apply_debug_delay("OCR Extraction")

        # -------------------------------------------------------------
        # STEP 2: Gemini AI Extraction
        # -------------------------------------------------------------
        logger.info(f"[Step 2/4] Sending OCR text ({len(ocr_text)} chars) to Gemini AI...")
        extracted_schema = extract_invoice_from_ocr_text(ocr_text, model_name=model_name)
        apply_debug_delay("AI Extraction & Tax Parsing")

        # -------------------------------------------------------------
        # STEP 3: Validation
        # -------------------------------------------------------------
        logger.info(f"[Step 3/4] Validating extracted invoice #{extracted_schema.invoice_number}...")
        validation_result = self.validator.validate(extracted_schema)
        apply_debug_delay("Tax Calculation & Validation")

        # -------------------------------------------------------------
        # STEP 4: Save to Invoice + InvoiceItem + InvoiceDocument
        # -------------------------------------------------------------
        logger.info(f"[Step 4/4] Saving to Invoice, InvoiceItem, and InvoiceDocument models...")
        save_result = self.save(
            validation_result=validation_result,
            document=document,
            company=company,
            user=user,
            raw_schema=extracted_schema,
        )
        apply_debug_delay("Database Persistence")

        return {
            "pipeline": "OCR -> Gemini -> Validation -> Save",
            "ocr": {
                "character_count": len(ocr_text),
                "page_count": ocr_result.get("page_count", 1),
                "total_lines": ocr_result.get("total_lines", 0),
            },
            "gemini": {
                "invoice_number": extracted_schema.invoice_number,
                "vendor": extracted_schema.vendor.name if extracted_schema.vendor else None,
                "items_extracted": len(extracted_schema.line_items),
            },
            "validation": {
                "status": validation_result.status,
                "confidence_score": validation_result.confidence_score,
                "anomalies_count": len(validation_result.anomalies),
                "checks_passed_count": len(validation_result.checks_passed),
            },
            "saved_records": save_result,
        }


# Global saver instance
invoice_saver = InvoiceSaver()


def save_validated_invoice(
    validation_result: ValidationResult,
    document: Optional[Any] = None,
    company: Optional[Any] = None,
    user: Optional[Any] = None,
    raw_schema: Optional[InvoiceExtractionSchema] = None,
) -> Dict[str, Any]:
    """Convenience helper to persist validated invoice data to DB."""
    return invoice_saver.save(
        validation_result=validation_result,
        document=document,
        company=company,
        user=user,
        raw_schema=raw_schema,
    )


def process_and_save_invoice(
    file_source: Union[str, Path, Any],
    company: Optional[Any] = None,
    user: Optional[Any] = None,
    model_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Convenience helper to execute full pipeline from file to DB."""
    return invoice_saver.process_and_save(
        file_source=file_source,
        company=company,
        user=user,
        model_name=model_name,
    )
