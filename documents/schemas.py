# Re-export from invoices.schemas for easy access within the documents app
from invoices.schemas import (
    InvoiceExtractionSchema,
    VendorExtraction,
    CustomerExtraction,
    LineItemExtraction,
    FinancialTotalsExtraction,
    PaymentInfoExtraction,
)

__all__ = [
    "InvoiceExtractionSchema",
    "VendorExtraction",
    "CustomerExtraction",
    "LineItemExtraction",
    "FinancialTotalsExtraction",
    "PaymentInfoExtraction",
]
