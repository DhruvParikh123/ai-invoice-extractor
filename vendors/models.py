from django.db import models


class Vendor(models.Model):
    """
    Vendor / Supplier Model.
    Purpose: Supplier who sends invoices for goods, services, or contracts.
    """

    company = models.ForeignKey(
        "companies.Company",
        on_delete=models.CASCADE,
        related_name="vendors",
        help_text="The organization this vendor supplies to.",
    )
    name = models.CharField(max_length=255, help_text="Vendor or supplier company name.")
    vendor_code = models.CharField(max_length=50, blank=True, help_text="Internal identifier or vendor code.")
    tax_id = models.CharField(max_length=60, blank=True, help_text="Vendor Tax ID, VAT, or GSTIN.")
    email = models.EmailField(blank=True, help_text="Accounts receivable or contact email.")
    phone = models.CharField(max_length=30, blank=True)
    address = models.TextField(blank=True)

    # Banking details for payouts & verification
    bank_name = models.CharField(max_length=150, blank=True)
    bank_account_number = models.CharField(max_length=60, blank=True)
    iban = models.CharField(max_length=60, blank=True)
    swift_code = models.CharField(max_length=30, blank=True)

    # Terms & Status
    payment_terms_days = models.PositiveIntegerField(
        default=30,
        help_text="Payment due window in days (e.g. 15, 30, 60 days).",
    )
    is_verified = models.BooleanField(
        default=False,
        help_text="Whether this vendor's identity and banking information have been verified.",
    )
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Vendor"
        verbose_name_plural = "Vendors"
        ordering = ["name"]
        unique_together = ("company", "name")

    def __str__(self):
        return f"{self.name} ({self.company.name})"
