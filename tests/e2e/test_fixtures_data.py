"""
Test fixtures and data seeding module for AI Invoice Assistant Selenium tests.
Ensures dedicated, predictable test entities without affecting production data.
"""
import os
import io
import datetime
from decimal import Decimal
from pathlib import Path

# Setup Django if not configured yet
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ai_invoice_assistant.settings")
import django
django.setup()

from accounts.models import User
from companies.models import Company
from vendors.models import Vendor
from invoices.models import Invoice, InvoiceItem, InvoiceReviewHistory, InvoiceComment
from documents.models import InvoiceDocument
from super_admin.models import Package, Subscription, PlatformSetting
from tests.e2e import config


def ensure_test_environment_data():
    """
    Creates or resets deterministic test companies, users, vendors, and sample invoices.
    Returns a dictionary of test models.
    """
    # 1. Company
    company, _ = Company.objects.get_or_create(
        name=config.COMPANY_NAME,
        defaults={
            "legal_name": f"{config.COMPANY_NAME} LLC",
            "email": "finance@selenium-test.local",
            "phone": "+1-555-0199",
            "address_line1": "100 Automation Blvd",
            "city": "Tech City",
            "state": "California",
            "postal_code": "94000",
            "country": "United States",
            "default_currency": "USD",
            "tax_id": "TAX-SEL-9900",
            "is_active": True,
        }
    )
    if not company.is_active:
        company.is_active = True
        company.save()

    # 2. Super Admin User
    superadmin = User.objects.filter(username=config.SUPERADMIN_USER).first()
    if not superadmin:
        superadmin = User.objects.create_superuser(
            username=config.SUPERADMIN_USER,
            email="superadmin@selenium-test.local",
            password=config.SUPERADMIN_PASS,
            role=User.Role.SUPER_ADMIN,
            first_name="Platform",
            last_name="SuperAdmin",
        )
    else:
        superadmin.set_password(config.SUPERADMIN_PASS)
        superadmin.role = User.Role.SUPER_ADMIN
        superadmin.is_superuser = True
        superadmin.is_staff = True
        superadmin.is_active = True
        superadmin.save()

    # 3. Company Admin User
    companyadmin = User.objects.filter(username=config.COMPANYADMIN_USER).first()
    if not companyadmin:
        companyadmin = User.objects.create_user(
            username=config.COMPANYADMIN_USER,
            email="admin@selenium-test.local",
            password=config.COMPANYADMIN_PASS,
            role=User.Role.ADMIN,
            company=company,
            first_name="Company",
            last_name="Admin",
        )
    else:
        companyadmin.set_password(config.COMPANYADMIN_PASS)
        companyadmin.role = User.Role.ADMIN
        companyadmin.company = company
        companyadmin.is_superuser = False
        companyadmin.is_staff = False
        companyadmin.is_active = True
        companyadmin.save()

    # 4. Accountant User (Standard company user)
    accountant = User.objects.filter(username=config.ACCOUNTANT_USER).first()
    if not accountant:
        accountant = User.objects.create_user(
            username=config.ACCOUNTANT_USER,
            email="accountant@selenium-test.local",
            password=config.ACCOUNTANT_PASS,
            role=User.Role.ACCOUNTANT,
            company=company,
            first_name="Staff",
            last_name="Accountant",
        )
    else:
        accountant.set_password(config.ACCOUNTANT_PASS)
        accountant.role = User.Role.ACCOUNTANT
        accountant.company = company
        accountant.is_superuser = False
        accountant.is_staff = False
        accountant.is_active = True
        accountant.save()

    # 5. Viewer User (Read-only user)
    viewer = User.objects.filter(username=config.VIEWER_USER).first()
    if not viewer:
        viewer = User.objects.create_user(
            username=config.VIEWER_USER,
            email="viewer@selenium-test.local",
            password=config.VIEWER_PASS,
            role=User.Role.VIEWER,
            company=company,
            first_name="Guest",
            last_name="Viewer",
        )
    else:
        viewer.set_password(config.VIEWER_PASS)
        viewer.role = User.Role.VIEWER
        viewer.company = company
        viewer.is_superuser = False
        viewer.is_staff = False
        viewer.is_active = True
        viewer.save()

    # 6. Test Vendor
    vendor, _ = Vendor.objects.get_or_create(
        company=company,
        name="Apex Cloud Services",
        defaults={
            "vendor_code": "VEND-APEX-01",
            "email": "billing@apexcloud.local",
            "phone": "+1-555-8822",
            "address": "450 Cloud Way, Silicon Valley",
            "tax_id": "US-TAX-8844",
            "is_active": True,
        }
    )

    # 7. Test Invoices for E2E workflows
    today = datetime.date.today()
    
    # 7a. Pending Review Invoice
    inv_pending, _ = Invoice.objects.get_or_create(
        company=company,
        invoice_number="INV-SEL-PENDING-01",
        defaults={
            "vendor": vendor,
            "invoice_date": today - datetime.timedelta(days=2),
            "due_date": today + datetime.timedelta(days=28),
            "status": Invoice.Status.PENDING_APPROVAL,
            "currency": "USD",
            "subtotal": Decimal("1000.00"),
            "tax_amount": Decimal("100.00"),
            "total_amount": Decimal("1100.00"),
            "ai_confidence_score": Decimal("96.50"),
            "notes": "Automated Selenium Test Invoice - Pending Review",
            "created_by": accountant,
        }
    )
    if inv_pending.items.count() == 0:
        InvoiceItem.objects.create(
            invoice=inv_pending,
            description="Cloud Infrastructure Cluster A",
            quantity=Decimal("1.00"),
            unit_price=Decimal("1000.00"),
            tax_rate=Decimal("10.00"),
            tax_amount=Decimal("100.00"),
            total_price=Decimal("1100.00"),
        )

    # 7b. Approved Invoice
    inv_approved, _ = Invoice.objects.get_or_create(
        company=company,
        invoice_number="INV-SEL-APPROVED-02",
        defaults={
            "vendor": vendor,
            "invoice_date": today - datetime.timedelta(days=5),
            "due_date": today + datetime.timedelta(days=25),
            "status": Invoice.Status.APPROVED,
            "currency": "USD",
            "subtotal": Decimal("2500.00"),
            "tax_amount": Decimal("250.00"),
            "total_amount": Decimal("2750.00"),
            "created_by": accountant,
        }
    )

    # 7c. Paid Invoice
    inv_paid, _ = Invoice.objects.get_or_create(
        company=company,
        invoice_number="INV-SEL-PAID-03",
        defaults={
            "vendor": vendor,
            "invoice_date": today - datetime.timedelta(days=15),
            "due_date": today - datetime.timedelta(days=1),
            "status": Invoice.Status.PAID,
            "currency": "USD",
            "subtotal": Decimal("500.00"),
            "tax_amount": Decimal("50.00"),
            "total_amount": Decimal("550.00"),
            "notes": "Paid via WIRE-REF-SEL-8812",
            "created_by": accountant,
        }
    )

    # 8. Ensure Super Admin default packages & settings
    from super_admin.services import ensure_default_packages_and_subscriptions
    ensure_default_packages_and_subscriptions()
    PlatformSetting.get_settings()

    return {
        "company": company,
        "superadmin": superadmin,
        "companyadmin": companyadmin,
        "accountant": accountant,
        "viewer": viewer,
        "vendor": vendor,
        "inv_pending": inv_pending,
        "inv_approved": inv_approved,
        "inv_paid": inv_paid,
    }


def generate_test_pdf_file() -> Path:
    """
    Generates a minimal valid test PDF invoice in scratch/ or reports/ for upload tests.
    """
    dest_path = config.REPORTS_DIR / "test_invoice_sample.pdf"
    if dest_path.exists():
        return dest_path

    # Standard minimal single-page PDF structure
    pdf_content = (
        b"%PDF-1.4\n"
        b"1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
        b"3 0 obj<</Type/Page/MediaBox[0 0 612 792]/Parent 2 0 R/Resources<<>>/Contents 4 0 R>>endobj\n"
        b"4 0 obj<</Length 51>>stream\n"
        b"BT /F1 12 Tf 100 700 Td (INVOICE #INV-9900 TOTAL $120.00) Tj ET\n"
        b"endstream\n"
        b"endobj\n"
        b"xref\n"
        b"0 5\n"
        b"0000000000 65535 f \n"
        b"0000000009 00000 n \n"
        b"0000000052 00000 n \n"
        b"0000000101 00000 n \n"
        b"0000000192 00000 n \n"
        b"trailer<</Size 5/Root 1 0 R>>\n"
        b"startxref\n"
        b"292\n"
        b"%%EOF\n"
    )
    with open(dest_path, "wb") as f:
        f.write(pdf_content)
    return dest_path


def generate_test_invalid_file() -> Path:
    """
    Generates an unsupported file (.exe or .txt) to test upload rejection.
    """
    dest_path = config.REPORTS_DIR / "test_unsupported_file.exe"
    with open(dest_path, "wb") as f:
        f.write(b"MZ\x90\x00\x03\x00\x00\x00Mock Binary")
    return dest_path
