from django.db import models


class Company(models.Model):
    """
    Company / Business Organization Model.
    Purpose: Business/organization that receives, audits, and manages invoices.
    """

    name = models.CharField(max_length=255, help_text="Operating or trade name.")
    legal_name = models.CharField(max_length=255, blank=True, help_text="Official registered entity name.")
    tax_id = models.CharField(max_length=60, blank=True, help_text="EIN, VAT, GST or Tax Registration Number.")
    email = models.EmailField(blank=True, help_text="Corporate billing/accounting contact email.")
    phone = models.CharField(max_length=30, blank=True)
    website = models.URLField(blank=True)

    # Address
    address_line1 = models.CharField(max_length=255, blank=True)
    address_line2 = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=25, blank=True)
    country = models.CharField(max_length=100, default="United States")

    # Financial defaults
    default_currency = models.CharField(max_length=3, default="USD", help_text="ISO 3-letter currency code (e.g., USD, EUR, GBP).")
    logo = models.ImageField(upload_to="company_logos/", null=True, blank=True)
    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Company"
        verbose_name_plural = "Companies"
        ordering = ["name"]

    def __str__(self):
        return self.name
