import os
import django
from decimal import Decimal
from datetime import date, timedelta
from django.utils import timezone

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ai_invoice_assistant.settings")
django.setup()

from accounts.models import User
from companies.models import Company
from vendors.models import Vendor
from invoices.models import (
    Invoice,
    InvoiceItem,
    InvoiceReviewHistory,
    InvoiceComment,
    InvoiceNotification,
)
from documents.models import InvoiceDocument


def seed():
    print("=" * 60)
    print("Seeding dummy data for AI Invoice Assistant...")
    print("=" * 60)

    # 1. Update/Create Primary User & Additional Team Members
    user_maulik = User.objects.filter(username="Maulik").first()
    if not user_maulik:
        user_maulik = User.objects.create_superuser(
            username="Maulik",
            email="maulik@gmail.com",
            password="password123",
            role=User.Role.ADMIN,
        )
        print("Created superuser 'Maulik'")
    else:
        user_maulik.role = User.Role.ADMIN
        user_maulik.first_name = "Maulik"
        user_maulik.last_name = "Admin"
        user_maulik.save()
        print("Updated user 'Maulik' with ADMIN role")

    sarah, _ = User.objects.get_or_create(
        username="sarah.chen",
        defaults={
            "email": "sarah.chen@apexglobal.io",
            "first_name": "Sarah",
            "last_name": "Chen",
            "role": User.Role.FINANCE_MANAGER,
        }
    )
    if not sarah.has_usable_password():
        sarah.set_password("password123")
        sarah.save()

    david, _ = User.objects.get_or_create(
        username="david.miller",
        defaults={
            "email": "david.miller@apexglobal.io",
            "first_name": "David",
            "last_name": "Miller",
            "role": User.Role.AUDITOR,
        }
    )
    if not david.has_usable_password():
        david.set_password("password123")
        david.save()

    emily, _ = User.objects.get_or_create(
        username="emily.watson",
        defaults={
            "email": "emily.watson@apexglobal.io",
            "first_name": "Emily",
            "last_name": "Watson",
            "role": User.Role.ACCOUNTANT,
        }
    )
    if not emily.has_usable_password():
        emily.set_password("password123")
        emily.save()

    print("Users ready: Maulik, sarah.chen, david.miller, emily.watson")

    # 2. Companies
    company_apex, _ = Company.objects.get_or_create(
        name="Apex Global Technologies Inc.",
        defaults={
            "legal_name": "Apex Global Technologies Holdings Inc.",
            "tax_id": "EIN-82-4910291",
            "email": "ap-invoices@apexglobal.io",
            "phone": "+1 (415) 880-9200",
            "website": "https://apexglobal.io",
            "address_line1": "550 Montgomery Street, Suite 1400",
            "city": "San Francisco",
            "state": "CA",
            "postal_code": "94111",
            "country": "United States",
            "default_currency": "USD",
            "is_active": True,
        }
    )

    company_quantum, _ = Company.objects.get_or_create(
        name="Quantum Dynamics LLC",
        defaults={
            "legal_name": "Quantum Dynamics Systems LLC",
            "tax_id": "EIN-36-7782190",
            "email": "finance@quantumdynamics.ai",
            "phone": "+1 (212) 490-8800",
            "website": "https://quantumdynamics.ai",
            "address_line1": "1301 Avenue of the Americas",
            "city": "New York",
            "state": "NY",
            "postal_code": "10019",
            "country": "United States",
            "default_currency": "USD",
            "is_active": True,
        }
    )

    company_nordic, _ = Company.objects.get_or_create(
        name="Nordic Retail Group Oy",
        defaults={
            "legal_name": "Nordic Retail Group Finland Oy",
            "tax_id": "VAT-FI-29384712",
            "email": "invoices@nordicretail.fi",
            "phone": "+358 9 4245 1000",
            "website": "https://nordicretail.fi",
            "address_line1": "Mannerheimintie 12",
            "city": "Helsinki",
            "state": "Uusimaa",
            "postal_code": "00100",
            "country": "Finland",
            "default_currency": "EUR",
            "is_active": True,
        }
    )

    user_maulik.company = company_apex
    user_maulik.save()
    sarah.company = company_apex
    sarah.save()
    david.company = company_apex
    david.save()
    emily.company = company_apex
    emily.save()

    print("Companies ready: Apex Global Technologies, Quantum Dynamics, Nordic Retail")

    # 3. Vendors
    vendors_data = [
        {
            "company": company_apex,
            "name": "Amazon Web Services (AWS)",
            "vendor_code": "VEND-AWS-01",
            "tax_id": "EIN-91-1646860",
            "email": "aws-receivables@amazon.com",
            "phone": "+1 (800) 223-9797",
            "address": "410 Terry Avenue North, Seattle, WA 98109",
            "bank_name": "JPMorgan Chase Bank",
            "bank_account_number": "•••4892",
            "swift_code": "CHASUS33",
            "payment_terms_days": 30,
            "is_verified": True,
        },
        {
            "company": company_apex,
            "name": "Dell Technologies Inc.",
            "vendor_code": "VEND-DELL-02",
            "tax_id": "EIN-74-2487834",
            "email": "ap-invoices@dell.com",
            "phone": "+1 (800) 289-3355",
            "address": "One Dell Way, Round Rock, TX 78682",
            "bank_name": "Citibank N.A.",
            "bank_account_number": "•••7310",
            "swift_code": "CITIUS33",
            "payment_terms_days": 45,
            "is_verified": True,
        },
        {
            "company": company_apex,
            "name": "Salesforce Inc.",
            "vendor_code": "VEND-CRM-03",
            "tax_id": "EIN-94-3320693",
            "email": "billing@salesforce.com",
            "phone": "+1 (800) 667-6389",
            "address": "415 Mission Street, 3rd Floor, San Francisco, CA 94105",
            "bank_name": "Wells Fargo Bank",
            "bank_account_number": "•••1928",
            "swift_code": "WFBIUS6S",
            "payment_terms_days": 30,
            "is_verified": True,
        },
        {
            "company": company_apex,
            "name": "Office Depot Corporate",
            "vendor_code": "VEND-OFD-04",
            "tax_id": "EIN-59-2663954",
            "email": "corporate-billing@officedepot.com",
            "phone": "+1 (888) 263-3423",
            "address": "6600 North Military Trail, Boca Raton, FL 33496",
            "bank_name": "Bank of America",
            "bank_account_number": "•••8812",
            "swift_code": "BOFAUS3N",
            "payment_terms_days": 15,
            "is_verified": True,
        },
        {
            "company": company_apex,
            "name": "Starlight Freight Logistics",
            "vendor_code": "VEND-STL-05",
            "tax_id": "EIN-36-4918234",
            "email": "dispatch@starlightlogistics.com",
            "phone": "+1 (312) 555-0182",
            "address": "222 West Merchandise Mart Plaza, Chicago, IL 60654",
            "bank_name": "Northern Trust Bank",
            "bank_account_number": "•••3490",
            "swift_code": "CNORUST4",
            "payment_terms_days": 30,
            "is_verified": False,
        },
        {
            "company": company_apex,
            "name": "Datadog Cloud Monitoring",
            "vendor_code": "VEND-DDOG-06",
            "tax_id": "EIN-27-3108920",
            "email": "ar@datadoghq.com",
            "phone": "+1 (866) 329-8801",
            "address": "620 8th Avenue, 45th Floor, New York, NY 10018",
            "bank_name": "Morgan Stanley",
            "bank_account_number": "•••5621",
            "swift_code": "MSCOUS33",
            "payment_terms_days": 30,
            "is_verified": True,
        },
        {
            "company": company_apex,
            "name": "FedEx Express Services",
            "vendor_code": "VEND-FDX-07",
            "tax_id": "EIN-71-0427007",
            "email": "billing@fedex.com",
            "phone": "+1 (800) 463-3339",
            "address": "3610 Hacks Cross Road, Memphis, TN 38125",
            "bank_name": "First Horizon Bank",
            "bank_account_number": "•••0019",
            "swift_code": "FTENUS44",
            "payment_terms_days": 15,
            "is_verified": True,
        },
    ]

    vendor_objs = {}
    for v_data in vendors_data:
        v, _ = Vendor.objects.update_or_create(
            company=v_data["company"],
            name=v_data["name"],
            defaults=v_data,
        )
        vendor_objs[v_data["name"]] = v

    print(f"Created/updated {len(vendor_objs)} vendors.")

    # 4. Invoices & Line Items
    today = date.today()

    invoices_data = [
        {
            "company": company_apex,
            "vendor": vendor_objs["Amazon Web Services (AWS)"],
            "invoice_number": "INV-2026-AWS-8941",
            "invoice_date": today - timedelta(days=22),
            "due_date": today + timedelta(days=8),
            "status": Invoice.Status.PAID,
            "currency": "USD",
            "subtotal": Decimal("4550.00"),
            "tax_amount": Decimal("300.00"),
            "discount_amount": Decimal("0.00"),
            "total_amount": Decimal("4850.00"),
            "ai_confidence_score": Decimal("98.50"),
            "ai_anomaly_detected": False,
            "notes": "Verified against enterprise cloud compute budget. All line items matched with AWS Cost Explorer.",
            "created_by": user_maulik,
            "items": [
                {
                    "description": "Amazon EC2 Virtual Servers - m6i.4xlarge Production Cluster",
                    "item_code": "AWS-EC2-M6I4X",
                    "quantity": Decimal("10.00"),
                    "unit_price": Decimal("280.00"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("0.00"),
                    "total_price": Decimal("2800.00"),
                },
                {
                    "description": "Amazon Aurora PostgreSQL Multi-AZ Database Instances",
                    "item_code": "AWS-RDS-PGSQL",
                    "quantity": Decimal("2.00"),
                    "unit_price": Decimal("600.00"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("0.00"),
                    "total_price": Decimal("1200.00"),
                },
                {
                    "description": "Amazon S3 Standard Storage & Cross-Region Replication (25 TB)",
                    "item_code": "AWS-S3-STD",
                    "quantity": Decimal("25.00"),
                    "unit_price": Decimal("22.00"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("0.00"),
                    "total_price": Decimal("550.00"),
                },
                {
                    "description": "State Telecom Tax & Regulatory Surcharge",
                    "item_code": "TAX-REG-ST",
                    "quantity": Decimal("1.00"),
                    "unit_price": Decimal("300.00"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("0.00"),
                    "total_price": Decimal("300.00"),
                },
            ],
        },
        {
            "company": company_apex,
            "vendor": vendor_objs["Dell Technologies Inc."],
            "invoice_number": "INV-2026-DELL-1092",
            "invoice_date": today - timedelta(days=12),
            "due_date": today + timedelta(days=33),
            "status": Invoice.Status.APPROVED,
            "currency": "USD",
            "subtotal": Decimal("13200.00"),
            "tax_amount": Decimal("1080.00"),
            "discount_amount": Decimal("0.00"),
            "total_amount": Decimal("14280.00"),
            "ai_confidence_score": Decimal("96.20"),
            "ai_anomaly_detected": False,
            "notes": "Approved by IT Infrastructure lead. Matched Purchase Order PO-2026-0814.",
            "created_by": sarah,
            "items": [
                {
                    "description": "Dell PowerEdge R750 2U Rack Server (2x Intel Xeon Gold, 128GB RAM)",
                    "item_code": "DELL-R750-SRV",
                    "quantity": Decimal("2.00"),
                    "unit_price": Decimal("5800.00"),
                    "tax_rate": Decimal("8.25"),
                    "tax_amount": Decimal("957.00"),
                    "total_price": Decimal("12557.00"),
                },
                {
                    "description": "ProSupport Plus 3-Year 24x7 Mission Critical Onsite Service",
                    "item_code": "DELL-WAR-3YR",
                    "quantity": Decimal("2.00"),
                    "unit_price": Decimal("800.00"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("0.00"),
                    "total_price": Decimal("1600.00"),
                },
                {
                    "description": "Freight & Secure White Glove Datacenter Delivery",
                    "item_code": "DELL-SHP-WG",
                    "quantity": Decimal("1.00"),
                    "unit_price": Decimal("123.00"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("0.00"),
                    "total_price": Decimal("123.00"),
                },
            ],
        },
        {
            "company": company_apex,
            "vendor": vendor_objs["Salesforce Inc."],
            "invoice_number": "INV-2026-CRM-4401",
            "invoice_date": today - timedelta(days=5),
            "due_date": today + timedelta(days=25),
            "status": Invoice.Status.PENDING_APPROVAL,
            "currency": "USD",
            "subtotal": Decimal("7500.00"),
            "tax_amount": Decimal("0.00"),
            "discount_amount": Decimal("500.00"),
            "total_amount": Decimal("7000.00"),
            "ai_confidence_score": Decimal("94.80"),
            "ai_anomaly_detected": False,
            "notes": "Annual enterprise renewal. Pending final sign-off from Finance Manager.",
            "created_by": user_maulik,
            "items": [
                {
                    "description": "Salesforce Sales Cloud Enterprise Edition (Annual User Licenses)",
                    "item_code": "SFDC-EE-USER",
                    "quantity": Decimal("25.00"),
                    "unit_price": Decimal("150.00"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("0.00"),
                    "total_price": Decimal("3750.00"),
                },
                {
                    "description": "Salesforce Service Cloud & Omni-Channel Routing Add-on",
                    "item_code": "SFDC-SVC-OMNI",
                    "quantity": Decimal("25.00"),
                    "unit_price": Decimal("150.00"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("0.00"),
                    "total_price": Decimal("3750.00"),
                },
            ],
        },
        {
            "company": company_apex,
            "vendor": vendor_objs["Starlight Freight Logistics"],
            "invoice_number": "INV-2026-STL-9912",
            "invoice_date": today - timedelta(days=3),
            "due_date": today + timedelta(days=27),
            "status": Invoice.Status.REQUEST_CHANGES,
            "currency": "USD",
            "subtotal": Decimal("3200.00"),
            "tax_amount": Decimal("250.00"),
            "discount_amount": Decimal("0.00"),
            "total_amount": Decimal("3450.00"),
            "ai_confidence_score": Decimal("64.50"),
            "ai_anomaly_detected": True,
            "notes": "AI Audit Alert: Potential duplicate billing for shipment BOL-9941. Rate is 28% higher than master contract pricing. Changes requested.",
            "created_by": david,
            "items": [
                {
                    "description": "Dedicated Full Truckload (FTL) Freight - Chicago to Dallas",
                    "item_code": "FRT-FTL-CHIDAL",
                    "quantity": Decimal("1.00"),
                    "unit_price": Decimal("2600.00"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("0.00"),
                    "total_price": Decimal("2600.00"),
                },
                {
                    "description": "Fuel Surcharge Variable Rate (Exceeds index baseline)",
                    "item_code": "FRT-FSC-VAR",
                    "quantity": Decimal("1.00"),
                    "unit_price": Decimal("600.00"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("0.00"),
                    "total_price": Decimal("600.00"),
                },
                {
                    "description": "Liftgate & Detention Surcharge Fee",
                    "item_code": "FRT-DET-FEE",
                    "quantity": Decimal("1.00"),
                    "unit_price": Decimal("250.00"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("0.00"),
                    "total_price": Decimal("250.00"),
                },
            ],
        },
        {
            "company": company_apex,
            "vendor": vendor_objs["Office Depot Corporate"],
            "invoice_number": "INV-2026-OFD-7731",
            "invoice_date": today - timedelta(days=1),
            "due_date": today + timedelta(days=14),
            "status": Invoice.Status.DRAFT,
            "currency": "USD",
            "subtotal": Decimal("1140.00"),
            "tax_amount": Decimal("100.50"),
            "discount_amount": Decimal("0.00"),
            "total_amount": Decimal("1240.50"),
            "ai_confidence_score": Decimal("91.30"),
            "ai_anomaly_detected": False,
            "notes": "New office equipment for engineering wing. OCR parsed automatically from scanned receipt PDF.",
            "created_by": emily,
            "items": [
                {
                    "description": "Ergonomic Mesh High-Back Executive Task Chairs",
                    "item_code": "OFD-CHR-ERGO",
                    "quantity": Decimal("4.00"),
                    "unit_price": Decimal("220.00"),
                    "tax_rate": Decimal("8.50"),
                    "tax_amount": Decimal("74.80"),
                    "total_price": Decimal("954.80"),
                },
                {
                    "description": "Heavy-Duty Dual Monitor Desk Arms",
                    "item_code": "OFD-MNT-DUAL",
                    "quantity": Decimal("4.00"),
                    "unit_price": Decimal("65.00"),
                    "tax_rate": Decimal("8.50"),
                    "tax_amount": Decimal("22.10"),
                    "total_price": Decimal("282.10"),
                },
                {
                    "description": "Recycled Multi-Purpose Copy Paper (10 Ream Case)",
                    "item_code": "OFD-PPR-CASE",
                    "quantity": Decimal("2.00"),
                    "unit_price": Decimal("18.00"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("3.60"),
                    "total_price": Decimal("39.60"),
                },
            ],
        },
        {
            "company": company_apex,
            "vendor": vendor_objs["Datadog Cloud Monitoring"],
            "invoice_number": "INV-2026-DDOG-3022",
            "invoice_date": today - timedelta(days=8),
            "due_date": today + timedelta(days=22),
            "status": Invoice.Status.APPROVED,
            "currency": "USD",
            "subtotal": Decimal("2160.00"),
            "tax_amount": Decimal("0.00"),
            "discount_amount": Decimal("0.00"),
            "total_amount": Decimal("2160.00"),
            "ai_confidence_score": Decimal("97.40"),
            "ai_anomaly_detected": False,
            "notes": "Telemetry usage within 5% of monthly baseline. Approved for auto-debit.",
            "created_by": user_maulik,
            "items": [
                {
                    "description": "Datadog Infrastructure Pro Host Monitoring (40 Hosts)",
                    "item_code": "DD-HOST-PRO",
                    "quantity": Decimal("40.00"),
                    "unit_price": Decimal("15.00"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("0.00"),
                    "total_price": Decimal("600.00"),
                },
                {
                    "description": "Datadog APM & Distributed Tracing Agents",
                    "item_code": "DD-APM-AGENT",
                    "quantity": Decimal("40.00"),
                    "unit_price": Decimal("31.00"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("0.00"),
                    "total_price": Decimal("1240.00"),
                },
                {
                    "description": "Log Management Ingestion & 15-Day Retention (320 GB)",
                    "item_code": "DD-LOG-INGEST",
                    "quantity": Decimal("320.00"),
                    "unit_price": Decimal("1.00"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("0.00"),
                    "total_price": Decimal("320.00"),
                },
            ],
        },
        {
            "company": company_apex,
            "vendor": vendor_objs["FedEx Express Services"],
            "invoice_number": "INV-2026-FDX-5180",
            "invoice_date": today - timedelta(days=16),
            "due_date": today - timedelta(days=1),
            "status": Invoice.Status.PAID,
            "currency": "USD",
            "subtotal": Decimal("890.25"),
            "tax_amount": Decimal("0.00"),
            "discount_amount": Decimal("0.00"),
            "total_amount": Decimal("890.25"),
            "ai_confidence_score": Decimal("99.10"),
            "ai_anomaly_detected": False,
            "notes": "Paid via corporate ACH. Reconciled with FedEx account number 2849102.",
            "created_by": sarah,
            "items": [
                {
                    "description": "FedEx Priority Overnight Air Freight - Tech Hardware Samples",
                    "item_code": "FDX-PRI-AIR",
                    "quantity": Decimal("15.00"),
                    "unit_price": Decimal("45.00"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("0.00"),
                    "total_price": Decimal("675.00"),
                },
                {
                    "description": "International Export Customs Processing & Documentation",
                    "item_code": "FDX-INT-DOC",
                    "quantity": Decimal("1.00"),
                    "unit_price": Decimal("215.25"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("0.00"),
                    "total_price": Decimal("215.25"),
                },
            ],
        },
        {
            "company": company_apex,
            "vendor": vendor_objs["Starlight Freight Logistics"],
            "invoice_number": "INV-2026-STL-8809",
            "invoice_date": today - timedelta(days=18),
            "due_date": today + timedelta(days=12),
            "status": Invoice.Status.REJECTED,
            "currency": "USD",
            "subtotal": Decimal("9800.00"),
            "tax_amount": Decimal("0.00"),
            "discount_amount": Decimal("0.00"),
            "total_amount": Decimal("9800.00"),
            "ai_confidence_score": Decimal("41.00"),
            "ai_anomaly_detected": True,
            "notes": "AI Fraud Risk Alert: Invoice number duplicate of historical entry from 2025 with unverified bank account change.",
            "created_by": david,
            "items": [
                {
                    "description": "Unscheduled Logistics Expedited Container Handling",
                    "item_code": "EXP-CONT-HDL",
                    "quantity": Decimal("1.00"),
                    "unit_price": Decimal("9800.00"),
                    "tax_rate": Decimal("0.00"),
                    "tax_amount": Decimal("0.00"),
                    "total_price": Decimal("9800.00"),
                },
            ],
        },
    ]

    invoices_created = []
    for inv_d in invoices_data:
        items_d = inv_d.pop("items")
        inv, created = Invoice.objects.update_or_create(
            vendor=inv_d["vendor"],
            invoice_number=inv_d["invoice_number"],
            defaults=inv_d,
        )
        inv.items.all().delete()
        for itm in items_d:
            InvoiceItem.objects.create(invoice=inv, **itm)
        invoices_created.append(inv)

    print(f"Created/updated {len(invoices_created)} invoices with line items.")

    # 5. Review History for audited invoices
    inv_dell = Invoice.objects.get(invoice_number="INV-2026-DELL-1092")
    inv_aws = Invoice.objects.get(invoice_number="INV-2026-AWS-8941")
    inv_stl = Invoice.objects.get(invoice_number="INV-2026-STL-9912")
    inv_fraud = Invoice.objects.get(invoice_number="INV-2026-STL-8809")

    if not InvoiceReviewHistory.objects.filter(invoice=inv_dell, action="APPROVE").exists():
        InvoiceReviewHistory.objects.create(
            invoice=inv_dell,
            action="APPROVE",
            reviewed_by=sarah,
            previous_status=Invoice.Status.PENDING_APPROVAL,
            new_status=Invoice.Status.APPROVED,
            notes="All hardware specs matched IT department requisition ticket IT-9012. Pricing matches master purchase agreement.",
            changes={"status": "APPROVED"},
        )

    if not InvoiceReviewHistory.objects.filter(invoice=inv_stl, action="REQUEST_CHANGES").exists():
        InvoiceReviewHistory.objects.create(
            invoice=inv_stl,
            action="REQUEST_CHANGES",
            reviewed_by=david,
            previous_status=Invoice.Status.PENDING_APPROVAL,
            new_status=Invoice.Status.REQUEST_CHANGES,
            notes="Fuel surcharge of $600 exceeds agreed cap of $250. Please revise.",
            requested_changes="Recalculate fuel surcharge line item to $250.00 as per Section 4B of master contract.",
            changes={"status": "REQUEST_CHANGES"},
        )

    inv_fraud = Invoice.objects.get(invoice_number="INV-2026-STL-8809")
    if not InvoiceReviewHistory.objects.filter(invoice=inv_fraud, action="REJECT").exists():
        InvoiceReviewHistory.objects.create(
            invoice=inv_fraud,
            action="REJECT",
            reviewed_by=david,
            previous_status=Invoice.Status.DRAFT,
            new_status=Invoice.Status.REJECTED,
            notes="Vendor bank details do not match vendor profile. Flagged by AI as suspicious. Rejected immediately.",
            rejection_reason="Bank routing number changed without authenticated executive confirmation letter.",
            changes={"status": "REJECTED"},
        )

    # 6. Comments & Discussion Threads
    comm1, _ = InvoiceComment.objects.get_or_create(
        invoice=inv_stl,
        user=david,
        message="I checked the fuel surcharge against our carrier rate card and this is $350 higher than contracted. Requesting a credit memo.",
        defaults={"resolved": False}
    )

    InvoiceComment.objects.get_or_create(
        invoice=inv_stl,
        user=sarah,
        parent=comm1,
        message="Agreed. I have put a hold on payment approval until Starlight replies.",
        defaults={"resolved": False}
    )

    comm2, _ = InvoiceComment.objects.get_or_create(
        invoice=inv_dell,
        user=user_maulik,
        message="Servers were delivered and racked in US-East-1 datacenter today. Warranty cards received.",
        defaults={"resolved": True, "resolved_by": user_maulik, "resolved_at": timezone.now()}
    )

    # 7. Notifications for Maulik
    InvoiceNotification.objects.get_or_create(
        user=user_maulik,
        invoice=inv_stl,
        title="Changes Requested on Invoice INV-2026-STL-9912",
        defaults={
            "actor": david,
            "event": InvoiceNotification.Event.REQUEST_CHANGES,
            "message": "David Miller flagged an anomaly on Starlight Freight invoice #INV-2026-STL-9912.",
            "read": False,
        }
    )

    InvoiceNotification.objects.get_or_create(
        user=user_maulik,
        invoice=inv_dell,
        title="Invoice INV-2026-DELL-1092 Approved",
        defaults={
            "actor": sarah,
            "event": InvoiceNotification.Event.APPROVED,
            "message": "Sarah Chen approved Dell Technologies invoice for $14,280.00.",
            "read": True,
            "read_at": timezone.now(),
        }
    )

    # 8. Sample Documents (InvoiceDocument)
    docs_data = [
        {
            "invoice": inv_dell,
            "document_type": InvoiceDocument.DocumentType.ORIGINAL_INVOICE,
            "file_name": "Dell_PowerEdge_R750_Invoice_1092.pdf",
            "file_type": "PDF",
            "file_size": 248102,
            "status": InvoiceDocument.ProcessingStatus.COMPLETED,
            "description": "Original vendor PDF invoice received via Dell automated billing.",
            "uploaded_by": user_maulik,
            "ocr_extracted_text": "DELL TECHNOLOGIES INC.\nINVOICE: INV-2026-DELL-1092\nDATE: Oct 14, 2026\nPO: PO-2026-0814\nBILL TO: Apex Global Technologies Inc.\n2x PowerEdge R750 Rack Server @ $5,800.00 = $11,600.00\nSubtotal: $13,200.00\nTax: $1,080.00\nTotal Due: $14,280.00",
            "ai_raw_data": {
                "engine": "paddleocr_3.x",
                "accuracy": 0.98,
                "confidence_score": 96.2,
                "anomaly_detected": False,
                "vendor_tax_id": "EIN-74-2487834",
            },
        },
        {
            "invoice": inv_dell,
            "document_type": InvoiceDocument.DocumentType.PURCHASE_ORDER,
            "file_name": "PO_2026_0814_Dell_Server_Requisition.pdf",
            "file_type": "PDF",
            "file_size": 182400,
            "status": InvoiceDocument.ProcessingStatus.COMPLETED,
            "description": "Approved Internal Purchase Order PO-2026-0814.",
            "uploaded_by": sarah,
            "ocr_extracted_text": "APEX GLOBAL TECHNOLOGIES INC.\nPURCHASE ORDER PO-2026-0814\nVENDOR: Dell Technologies\nAPPROVED BY: Sarah Chen\nTOTAL AUTHORIZED: $14,280.00",
            "ai_raw_data": {"po_number": "PO-2026-0814", "match_confidence": 0.99},
        },
        {
            "invoice": inv_aws,
            "document_type": InvoiceDocument.DocumentType.ORIGINAL_INVOICE,
            "file_name": "AWS_October_Cloud_Billing_8941.pdf",
            "file_type": "PDF",
            "file_size": 412000,
            "status": InvoiceDocument.ProcessingStatus.COMPLETED,
            "description": "Monthly AWS consolidation invoice with detail breakdown.",
            "uploaded_by": user_maulik,
            "ocr_extracted_text": "AMAZON WEB SERVICES, INC.\nINVOICE NUMBER: INV-2026-AWS-8941\nACCOUNT: 902184019284\nTOTAL AMOUNT DUE: $4,850.00\nPAID VIA ACH TRANSFER",
            "ai_raw_data": {"invoice_number": "INV-2026-AWS-8941", "vendor": "Amazon Web Services (AWS)"},
        },
        {
            "invoice": inv_stl,
            "document_type": InvoiceDocument.DocumentType.DELIVERY_CHALLAN,
            "file_name": "Bill_of_Lading_BOL9941_Starlight.png",
            "file_type": "PNG",
            "file_size": 892100,
            "status": InvoiceDocument.ProcessingStatus.COMPLETED,
            "description": "Signed driver delivery challan & proof of delivery ticket.",
            "uploaded_by": david,
            "ocr_extracted_text": "STARLIGHT FREIGHT\nBILL OF LADING BOL-9941\nORIGIN: Chicago, IL\nDEST: Dallas, TX\nDRIVER SIGNATURE: RECEIVED IN GOOD CONDITION",
            "ai_raw_data": {"bol_number": "BOL-9941", "anomaly_flag": "Fuel surcharge mismatch"},
        },
        {
            "invoice": None,
            "document_type": InvoiceDocument.DocumentType.RECEIPT,
            "file_name": "Executive_Team_Lunch_Receipt_Oct02.jpg",
            "file_type": "JPG",
            "file_size": 634000,
            "status": InvoiceDocument.ProcessingStatus.UPLOADED,
            "description": "Standalone employee expense receipt awaiting corporate card matching.",
            "uploaded_by": emily,
            "ocr_extracted_text": "MKT RESTAURANT & BAR\nDATE: OCT 02, 2026 12:45 PM\n4x EXECUTIVE LUNCH SET @ $38.00\nSUBTOTAL: $152.00\nTAX: $13.68\nTIP: $30.00\nTOTAL: $195.68",
            "ai_raw_data": {"receipt_total": 195.68, "merchant": "MKT Restaurant"},
        },
    ]

    for d in docs_data:
        doc_obj, _ = InvoiceDocument.objects.get_or_create(
            file_name=d["file_name"],
            defaults=d,
        )

    print("Created 5 sample InvoiceDocuments (invoices, POs, Delivery Challan, receipts).")
    print("=" * 60)
    print("Dummy data seeding completed successfully!")
    print("=" * 60)


if __name__ == "__main__":
    seed()
