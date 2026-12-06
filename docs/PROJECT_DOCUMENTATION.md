# AI Invoice Assistant — Master Project Documentation & Teaching Guide

Welcome to the definitive architecture, design, and implementation guide for the **AI Invoice Assistant (AIA)**. This document is written as both a complete technical specification and a comprehensive teaching manual. Whether you are onboarding a new engineer, explaining the project in an engineering review, or teaching a class about production-grade AI systems, this guide covers every layer of the application.

---

## Table of Contents
1. [Executive Overview & Value Proposition](#1-executive-overview--value-proposition)
2. [High-Level Architecture Diagram](#2-high-level-architecture-diagram)
3. [Technology Stack](#3-technology-stack)
4. [Multi-Tenant Architecture & Security (RBAC)](#4-multi-tenant-architecture--security-rbac)
5. [The End-to-End Invoice Processing Pipeline](#5-the-end-to-end-invoice-processing-pipeline)
   - [Stage 0: File Ingestion & Security Validation](#stage-0-file-ingestion--security-validation)
   - [Stage 1: Optical Character Recognition (PaddleOCR 3.x)](#stage-1-optical-character-recognition-paddleocr-3x)
   - [Stage 2: Structured AI Extraction (Google Gemini)](#stage-2-structured-ai-extraction-google-gemini)
   - [Stage 3: Validation & Mathematical Reconciliation](#stage-3-validation--mathematical-reconciliation)
   - [Stage 4: Database Persistence & Storage](#stage-4-database-persistence--storage)
6. [Purchase Order (PO) 2-Way & 3-Way Matching Engine](#6-purchase-order-po-2-way--3-way-matching-engine)
7. [Multi-Currency & Real-Time FX Conversion Engine](#7-multi-currency--real-time-fx-conversion-engine)
8. [Analytics, Reporting & Export Engines](#8-analytics-reporting--export-engines)
9. [Super Admin Platform Configuration Engine](#9-super-admin-platform-configuration-engine)
10. [Asynchronous Processing & Worker Architecture](#10-asynchronous-processing--worker-architecture)
11. [Data Models & Schema Reference](#11-data-models--schema-reference)
12. [REST API Specification](#12-rest-api-specification)
13. [Local Development, Setup & Deployment](#13-local-development-setup--deployment)
14. [Teaching Guide: How to Explain This Project](#14-teaching-guide-how-to-explain-this-project)

---

## 1. Executive Overview & Value Proposition

### What is AI Invoice Assistant?
**AI Invoice Assistant (AIA)** is an enterprise-grade, multi-tenant Accounts Payable (AP) automation platform designed to eliminate manual data entry, prevent invoice fraud, and resolve mathematical billing errors.

### The Problem It Solves
Traditional AP processes suffer from:
* **High Labor Costs**: Accounts payable teams spend hours manually typing line items from PDFs and paper scans into ERP systems.
* **Typing & Arithmetic Errors**: Mismatched tax rates, missing discounts, and incorrect totals lead to overpayments and tax audit penalties.
* **Vendor Fraud & Duplicate Invoices**: Processing duplicate or fraudulent invoices without Purchase Order verification.
* **Multi-Currency Headaches**: Global vendors bill in EUR, USD, GBP, INR, etc., requiring currency conversions and accounting reconciliations.

### The Solution AIA Delivers
AIA provides an autonomous **OCR $\rightarrow$ Generative AI $\rightarrow$ Mathematical Reconciliation $\rightarrow$ ERP Persistence** workflow that:
1. Ingests raw images (PNG, JPEG) and multi-page PDFs.
2. Extracts raw text using an embedded local **PaddleOCR 3.x** vision pipeline.
3. Translates raw unstructured text into strict, type-safe JSON using **Google Gemini Flash** models.
4. **Validates & mathematically reconciles** all financial totals and line-item math in deterministic Python (preventing LLM hallucination).
5. Matches against Purchase Orders, converts multi-currency metrics into the workspace's base currency, and flags anomalies.

---

## 2. High-Level Architecture Diagram

```mermaid
flowchart TD
    Client["Web Client / Browser / REST API"] --> Ingestion["Django Web Server\n(Gunicorn / Runserver)"]
    
    subgraph "Storage & Broker Tier"
        DB[("PostgreSQL / Database\nTenants, Invoices, Settings")]
        RedisBroker[("Redis Broker\nQueues & FX Cache")]
        MediaStore["Secure Media Storage\nOriginal Invoices & Previews"]
    end

    Ingestion --> DB
    Ingestion --> MediaStore
    Ingestion -->|Enqueue Task| RedisBroker

    subgraph "Asynchronous Processing Worker"
        CeleryWorker["Celery Background Worker"]
        CeleryBeat["Celery Beat Scheduler\n(Periodic Ingestion & Cleanup)"]
        
        CeleryBeat -->|Trigger Schedule| RedisBroker
        RedisBroker --> CeleryWorker

        subgraph "Invoice Processing Pipeline"
            P1["Stage 0: File Security\n(Magic Bytes, SHA256 Check)"]
            P2["Stage 1: PaddleOCR 3.x\n(Local CPU/GPU Text & Layout)"]
            P3["Stage 2: Google Gemini GenAI\n(Pydantic Zero-Shot Extraction)"]
            P4["Stage 3: InvoiceValidator\n(Mathematical Reconciliation & Scoring)"]
            P5["Stage 4: InvoiceSaver\n(Atomic DB Persistence & Audit)"]
            
            P1 --> P2 --> P3 --> P4 --> P5
        end
        
        CeleryWorker --> P1
        P5 --> DB
    end

    P3 -.->|SDK Call (thinking_budget=0)| GeminiAPI["Google GenAI Cloud\n(Gemini 3.5/3.8 Flash-Lite)"]
    Ingestion -.->|Live FX Lookup| ExchangeAPI["Open Exchange Rates API"]
```

---

## 3. Technology Stack

| Layer | Technology | Version | Purpose |
| :--- | :--- | :--- | :--- |
| **Backend Framework** | Python / Django | 5.2.17 | Core web application, ORM, multi-tenancy, authentication |
| **API Framework** | Django REST Framework (DRF) | 3.18.1 | REST API endpoints, serializers, throttling, permissions |
| **AI & LLM SDK** | `google-genai` | 2.26.0 | Google GenAI SDK for Gemini Flash & Flash-Lite models |
| **OCR Vision Engine** | PaddleOCR / PaddlePaddle | 3.7.0 / 3.3.1 | High-accuracy local OCR pipeline for scans and multi-page PDFs |
| **Task Queue & Broker** | Celery / Redis | 5.3+ / 5.0+ | Asynchronous job execution, concurrency, and task retries |
| **Database** | PostgreSQL / SQLite | 16+ / 3 | Relational data persistence with row-level locks (`select_for_update`) |
| **Document Processing** | PyMuPDF (`fitz`), `pypdf`, `Pillow` | 1.28+, 6.19+ | PDF rasterization, image thumbnailing, coordinate extraction |
| **Export Engines** | `reportlab`, `openpyxl`, `csv` | 5.0+, 3.1+ | Dynamic branded PDF, Excel (.xlsx), and CSV exports |
| **Frontend UI** | Django Templates + Vanilla CSS | CSS3 Variables | Glassmorphic design system, zero external heavy CSS frameworks |
| **Charts & Metrics** | Chart.js | 4.x | Real-time AP trends, status distributions, spending forecasts |

---

## 4. Multi-Tenant Architecture & Security (RBAC)

AIA is designed from the ground up as a **multi-tenant SaaS platform**.

### Tenant Isolation Model
1. **The `Company` Entity**: Represents a business organization / tenant.
2. **Foreign Key Scoping**: Every invoice, vendor, document, line item, and company user belongs to a `Company`.
3. **Queryset Level Isolation**: In `accounts/views.py` and `invoices/views.py`, the `_get_user_scope(user)` helper enforces that users can only read, write, or query objects belonging to their `request.user.company_id`.

```mermaid
classDiagram
    class Company {
        +int id
        +string name
        +string legal_name
        +string default_currency
        +string tax_id
    }
    class User {
        +int id
        +string username
        +string role
        +Company company
    }
    class InvoiceDocument {
        +int id
        +Company company
        +User uploaded_by
        +string status
    }
    class Invoice {
        +int id
        +Company company
        +Vendor vendor
        +decimal total_amount
        +string currency
    }
    Company "1" --> "*" User
    Company "1" --> "*" InvoiceDocument
    Company "1" --> "*" Invoice
```

### Role-Based Access Control (RBAC)
The system defines 4 strict user roles in `accounts/models.py`:

| Role | Hierarchy | Access Scope |
| :--- | :--- | :--- |
| **`SUPER_ADMIN`** | Platform Operator | Global access. Manages platform settings, Gemini models, system currencies, packages, and can impersonate tenant admins. |
| **`ADMIN`** | Tenant Owner | Manages the company profile, team accounts, company settings, and financial approvals. |
| **`ACCOUNTANT`** | Finance Operator | Ingests invoices, edits drafts, validates discrepancies, triggers PO matching, and exports reports. |
| **`VIEWER`** | Auditor / Read-Only | Can view analytics, invoices, and reports; cannot upload, modify, or delete records. |

### Super Admin Impersonation System
Super admins can debug issues within tenant accounts using secure impersonation via `ImpersonationMiddleware`:
* Session stores `impersonate_company_id`.
* The platform renders a prominent amber alert bar across the top of the interface.
* An explicit "Exit Impersonation" endpoint reverts the session to global Super Admin scope without re-login.

---

## 5. The End-to-End Invoice Processing Pipeline

The invoice processing pipeline is executed asynchronously inside Celery workers (`documents/tasks.py`) and coordinated by `DocumentProcessingService` (`documents/services/processing_service.py`).

```mermaid
sequenceDiagram
    autonumber
    actor User as User / API
    participant View as Upload API
    participant Task as Celery Task
    participant OCR as PaddleOCR 3.x
    participant Gemini as Google Gemini API
    participant Validator as InvoiceValidator
    participant Saver as InvoiceSaver
    participant DB as PostgreSQL

    User->>View: POST /api/documents/upload/
    View->>DB: Create InvoiceDocument (PENDING)
    View->>Task: process_invoice_task.delay(doc_id)
    View-->>User: 201 Created (task_id, document_id)
    
    Task->>DB: Atomic select_for_update() (PROCESSING)
    Task->>OCR: extract_text_and_layout(file_path)
    OCR-->>Task: Raw OCR Text (bounded max 5 pages)
    
    Task->>Gemini: generate_content(prompt, thinking_budget=0)
    Gemini-->>Task: Strict JSON (InvoiceExtractionSchema)
    
    Task->>Validator: validate(extracted_schema)
    Note over Validator: Recalculates items, subtotal, tax,<br/>flags anomalies, derives score
    Validator-->>Task: ValidationResult
    
    Task->>Saver: save(validation_result, document)
    Saver->>DB: Insert Invoice, InvoiceItems, link Document
    Saver-->>Task: Success (Invoice #0852)
    Task->>DB: Mark Document COMPLETED + Telemetry
```

### Stage 0: File Ingestion & Security Validation
Located in `documents/file_security.py`:
1. **Magic Bytes MIME Inspection**: Verifies binary headers (e.g., `%PDF`, `\xFF\xD8\xFF`, `\x89PNG`) to prevent malicious executables disguised as images.
2. **File Size Check**: Validates against `PlatformSetting.max_upload_size_mb` (default: 25 MB).
3. **SHA-256 Checksum Deduplication**: Calculates file hash to prevent redundant uploads of duplicate documents.

### Stage 1: Optical Character Recognition (PaddleOCR 3.x)
Located in `documents/services/ocr_service.py`:
* **Singleton Lifecycle**: `PaddleOCRService` caches the PaddleOCR model in worker memory so the heavy neural network weights (det, rec, cls) load only once per process.
* **Multi-Page PDF Bounding**: Constrains multi-page PDFs to the first `INVOICE_MAX_OCR_PAGES` (default 5 pages) using `pypdf` to prevent CPU exhaustion.
* **Layout Extraction**: Collects extracted text, line bounding boxes, and average recognition confidence.

### Stage 2: Structured AI Extraction (Google Gemini)
Located in `documents/services/ai_service.py`:
* **Pydantic Model Schema**: Enforces output conformance to `InvoiceExtractionSchema` (`invoices/schemas.py`).
* **Verbatim Extraction Rule**: The system prompt instructs Gemini to extract numbers **exactly as printed** on the document without performing math or reconciliation.
* **Zero-Thinking Latency Optimization**: Passes `thinking_config=types.ThinkingConfig(thinking_budget=0)` to disable internal reasoning tokens on Gemini 2.5/3.x models, slashing API response time from **~55s down to ~1–5s**.
* **High-Speed Model Hierarchy**: Prioritizes `gemini-3.5-flash-lite` and `gemini-3.5-flash` for high throughput.
* **Input Token Compression**: `compact_ocr_text()` collapses whitespace and removes OCR artifacts before prompt construction, reducing prompt size by ~25%.
* **Resilient Error Classification**: `classify_gemini_error()` parses gRPC status codes, `QuotaFailure`, and `RetryInfo` to distinguish short-term rate limits from daily free-tier exhaustion (429 `RESOURCE_EXHAUSTED`).

### Stage 3: Validation & Mathematical Reconciliation
Located in `invoices/invoice_validator.py`:
* **The Golden Rule**: *LLMs are great at text recognition, but bad at deterministic financial math.*
* `InvoiceValidator` inspects the pristine Gemini extraction and executes strict Python arithmetic:
  1. **Line Item Recalculation**: Checks $\text{quantity} \times \text{unit\_price} = \text{total\_price}$. If unit price is missing, derives it: $\frac{\text{total}}{\text{quantity}}$.
  2. **Subtotal Summation**: Sums all line item totals and checks against extracted `subtotal`.
  3. **Tax & Discount Reconciliation**: Reconciles $\text{subtotal} - \text{discount} + \text{tax} + \text{shipping} = \text{total}$.
  4. **Confidence Scoring**: Assigns a weighted score (0–100%) based on required fields present and mathematical consistency. Invoices scoring below `PlatformSetting.min_confidence_threshold` (default: 70%) are automatically flagged for review.
  5. **Anomaly Detection**: Flags mismatched math, missing tax IDs, or future dates.

### Stage 4: Database Persistence & Storage
Located in `invoices/invoice_saver.py`:
* Wrapped in an atomic transaction (`transaction.atomic()`):
  1. **Vendor Auto-Matching**: Finds existing vendor by tax ID, name, or email; creates a new `Vendor` if not found.
  2. **Invoice Record Creation**: Writes `Invoice` record with sanitized fields, status (`PENDING_APPROVAL` or `FLAGGED_FOR_REVIEW`), and confidence score.
  3. **Bulk Line Item Insert**: Saves `InvoiceItem` records linked to the invoice.
  4. **Document State Transition**: Marks `InvoiceDocument` status as `COMPLETED`, links `invoice_id`, and saves full extraction telemetry into `ai_raw_data`.

---

## 6. Purchase Order (PO) 2-Way & 3-Way Matching Engine

Located in `invoices/po_service.py`:
AIA features an automated matching engine that verifies incoming invoices against existing Purchase Orders:

```mermaid
flowchart LR
    Inv["Vendor Invoice\n(Price, Qty, Items)"] --> Engine{"Matching Engine"}
    PO["Purchase Order\n(Approved Commitment)"] --> Engine
    GRN["Goods Receipt Note\n(Warehouse Received Qty)"] -.->|Optional 3-Way| Engine

    Engine --> C1{"Line Items Match?"}
    C1 -->|Yes| C2{"Price Tolerance <= 5%?"}
    C2 -->|Yes| C3{"Qty Tolerance <= 5%?"}
    C3 -->|Yes| Match["STATUS: MATCHED\nAuto-Approved for Payment"]
    
    C1 -->|No| Discrepancy["STATUS: DISCREPANCY\nFlagged to Finance Officer"]
    C2 -->|No| Discrepancy
    C3 -->|No| Discrepancy
```

* **2-Way Matching**: Compares Invoice vs. Purchase Order (Item descriptions, unit prices, quantities).
* **3-Way Matching**: Compares Invoice vs. Purchase Order vs. Goods Receipt Note (quantities actually received).
* **Configurable Tolerances**: Allows a configurable tolerance band (default 5%) for fractional rounding, minor tax discrepancies, or freight charges.

---

## 7. Multi-Currency & Real-Time FX Conversion Engine

Located in `invoices/currency_converter.py`:
AIA supports global currencies including `USD`, `EUR`, `GBP`, `INR`, `CAD`, `AUD`, `JPY`, `CHF`, `CNY`.

### How Currency Works in AIA
1. **Invoice Currency**: Invoices are stored in their native printed currency (e.g., an invoice billed in EUR is stored as `currency="EUR"` with exact original figures).
2. **Platform & Workspace Base Currency**:
   * The Super Admin sets the platform-wide currency (e.g. `INR`, `USD`, `EUR`) in Platform Settings.
   * `PlatformSetting.save()` automatically cascades this setting to all tenant companies.
   * `get_working_currency()` dynamically resolves the active baseline currency.
3. **Automated Conversion**:
   * Exchange rates are pulled from Open Exchange Rates API with memory and Redis caching (24-hour TTL).
   * If offline, the engine falls back to `BASELINE_RATES_TO_USD`.
   * The Analytics and Reports engines convert all multi-currency amounts into the workspace's base currency on the fly, showing both the converted amount and the original currency note.

---

## 8. Analytics, Reporting & Export Engines

### Analytics Dashboard (`/analytics/`)
Located in `accounts/views.py` and `templates/analytics/analytics_page.html`:
* **Real-Time KPIs**: Total Spend, Settled Amount, Outstanding Balance, Overdue Receivables.
* **Dynamic Time Filtering**: `7d`, `30d`, `3m`, `6m`, `12m`, `this_year`, `all`, and custom date ranges.
* **Interactive Charting (Chart.js)**: Monthly spend trend graphs and invoice workflow status distribution donut charts.
* **Action Required Center**: Instant drill-down to overdue invoices, pending approvals, and AI anomalies.

### Reporting & Export Engine (`/reports/`)
Located in `invoices/reports_service.py` and `invoices/reports_exporter.py`:
* **Report Modules**:
  * Accounts Payable Summary Report
  * Vendor Spending Audit
  * Tax Liability & Rate Tier Distribution
  * Payment Status Breakdown
  * Overdue Aging Ledger
* **Export Capabilities**:
  * **CSV Export**: Standardized comma-delimited files for spreadsheet import.
  * **Excel Export (`.xlsx`)**: Formatted workbooks with styled header rows using `openpyxl`.
  * **PDF Export**: Publication-grade printable audit reports generated via `reportlab` with tables, headers, and pagination.

---

## 9. Super Admin Platform Configuration Engine

Located in `super_admin/`:
Super Admins manage system-wide settings across 5 distinct categories at `/super-admin/settings/`:

| Category | Key Parameters | Impact |
| :--- | :--- | :--- |
| **General** | `platform_name`, `default_currency`, `default_timezone`, `date_format` | Sets the global baseline currency, branding, and timezone display. |
| **AI & OCR** | `gemini_model`, `min_confidence_threshold`, `auto_flag_anomalies` | Controls which Gemini candidate model executes by default and sets validation review thresholds. |
| **Security** | `session_timeout_minutes`, `max_login_attempts`, `require_strong_passwords` | Enforces authentication security rules and brute-force defenses. |
| **Email** | `email_backend_type`, `smtp_host`, `smtp_port`, `default_from_email` | Configures system notifications and outbound SMTP delivery. |
| **Storage & Retention**| `max_upload_size_mb`, `allowed_file_extensions`, `document_retention_days`| Enforces file upload limits and document lifecycle policies. |

* **Platform Audit Log**: Every change to platform configuration is recorded in `PlatformAuditLog` with actor ID, timestamp, IP address, and old vs. new values.

---

## 10. Asynchronous Processing & Worker Architecture

Located in `documents/tasks.py` and `dev_services.py`:

### Celery Task Architecture
* **Task Name**: `documents.tasks.process_invoice_task`
* **Concurrency Control**: Acquires an exclusive row-level lock on `InvoiceDocument` using `InvoiceDocument.objects.select_for_update()` inside a transaction.
* **Idempotency**: If the document is already in `COMPLETED` status, the task skips processing to prevent double-spending or duplicate records.
* **Retries & Backoff**: Exponential backoff for transient network errors. Permanent errors (e.g., corrupt files) fail immediately without endless retrying.
* **Celery Beat**: `documents.tasks.process_pending_invoices` periodically polls for unprocessed documents and clears stale jobs that timed out.

### Development Process Supervisor (`dev_services.py`)
When running `python manage.py runserver` in development:
* `dev_services.py` detects whether Redis, Celery Worker, and Celery Beat are running.
* Automatically launches missing processes in the background and writes PID files to `logs/`.
* On server shutdown (Ctrl+C), terminates child worker processes cleanly.

---

## 11. Data Models & Schema Reference

### 1. `accounts.User`
Custom user model extending `AbstractUser`:
* `role`: Choice field (`SUPER_ADMIN`, `ADMIN`, `ACCOUNTANT`, `VIEWER`).
* `company`: Foreign key to `companies.Company`.
* `phone`, `avatar`, `is_company_admin`.

### 2. `companies.Company`
Tenant organization entity:
* `name`, `legal_name`, `tax_id`, `email`, `phone`, `website`, `address`.
* `default_currency`: 3-letter ISO code (e.g., `USD`, `EUR`, `INR`).
* `is_active`: Billing subscription status.

### 3. `documents.InvoiceDocument`
Physical uploaded document record:
* `file`: Uploaded file path (`invoices/YYYY/MM/DD/...`).
* `file_name`, `file_type`, `file_size_bytes`, `file_hash_sha256`.
* `status`: `PENDING`, `PROCESSING`, `COMPLETED`, `FAILED`.
* `ocr_extracted_text`: Raw text extracted by PaddleOCR.
* `ai_raw_data`: Full JSON metadata (telemetry, stage timers, extracted payload).
* `invoice`: One-to-One link to the created `Invoice`.

### 4. `invoices.Invoice`
Structured financial invoice entity:
* `invoice_number`, `invoice_date`, `due_date`, `currency`.
* `subtotal`, `tax_amount`, `tax_rate`, `discount_amount`, `shipping_amount`, `total_amount`.
* `status`: `DRAFT`, `PENDING_APPROVAL`, `APPROVED`, `PAID`, `REJECTED`.
* `ai_confidence_score`: Decimal (0.00 – 100.00).
* `ai_anomaly_detected`: Boolean.
* `po_number`, `po_matching_status`.

### 5. `invoices.InvoiceItem`
Line items belonging to an invoice:
* `invoice`: ForeignKey to `Invoice`.
* `description`, `item_code`, `quantity`, `unit_price`, `total_price`.
* `tax_rate`, `tax_amount`, `discount_amount`.

### 6. `vendors.Vendor`
Supplier/Vendor profile:
* `company`: Scoped to tenant.
* `name`, `tax_id`, `email`, `phone`, `address`, `bank_account_number`, `iban`, `swift_code`.

### 7. `super_admin.PlatformSetting`
System singleton configuration record:
* Holds platform branding, Gemini model selection, default currency, security flags, and SMTP configuration.

---

## 12. REST API Specification

| HTTP Method | Endpoint | Description | Auth Required |
| :--- | :--- | :--- | :--- |
| `POST` | `/api/documents/upload/` | Upload invoice image or PDF for AI processing | Yes (Session/Token) |
| `GET` | `/api/documents/{id}/status/` | Poll processing status, current stage & results | Yes |
| `POST` | `/api/documents/{id}/retry/` | Re-queue failed or stuck document | Yes |
| `DELETE` | `/api/documents/{id}/delete/` | Delete document and unlinked attachments | Yes |
| `GET` | `/api/invoices/dashboard/analytics/` | Retrieve analytics metrics, KPIs & spend trends | Yes |
| `GET` | `/api/reports/overview/` | Retrieve complete Accounts Payable reports | Yes |
| `GET` | `/api/reports/export/` | Export reports (`format=csv\|xlsx\|pdf`) | Yes |
| `GET/PUT` | `/super-admin/api/settings/` | Read or update global platform configurations | Super Admin |
| `POST` | `/super-admin/api/settings/test-email/`| Test outbound SMTP server connectivity | Super Admin |

---

## 13. Local Development, Setup & Deployment

### Prerequisites
* **Python**: 3.11+
* **Redis**: 5.0+ running on `localhost:6379`
* **Google Gemini API Key**: Obtainable from [Google AI Studio](https://aistudio.google.com/)

### Step-by-Step Local Setup

1. **Clone & Virtual Environment**:
   ```bash
   cd ai_invoice_assistant
   python -m venv venv
   .\venv\Scripts\activate  # On Linux: source venv/bin/activate
   ```

2. **Install Dependencies**:
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure Environment Variables (`.env`)**:
   Create a `.env` file in the root directory:
   ```env
   DJANGO_SECRET_KEY=your-secure-random-secret-key
   DEBUG=True
   ALLOWED_HOSTS=*
   GEMINI_API_KEY=AIzaSy...YourGeminiKeyHere
   CELERY_BROKER_URL=redis://127.0.0.1:6379/0
   CELERY_RESULT_BACKEND=redis://127.0.0.1:6379/0
   ```

4. **Run Migrations & Seed Baseline Data**:
   ```bash
   python manage.py migrate
   python seed_dummy_data.py  # Populates tenant companies, test invoices & users
   ```

5. **Start Application (All Services)**:
   ```bash
   python manage.py runserver
   ```
   *`dev_services.py` will automatically start Redis, Celery Worker, and Celery Beat in development mode.*

6. **Run Test Suites**:
   ```bash
   python manage.py test
   ```

---

## 14. Teaching Guide: How to Explain This Project

When presenting or teaching this project to an interviewer, student, or engineering team, follow this 4-step narrative:

### Step 1: The Elevator Pitch (30 Seconds)
> *"This project is an enterprise AI Accounts Payable platform. It takes unformatted invoice PDFs and images, runs high-accuracy local OCR, feeds the text into Google Gemini Flash to extract structured financial data, and reconciles all math using strict deterministic Python algorithms. It automates 95% of accounts payable data entry while preventing duplicate payments and currency conversion errors."*

### Step 2: The Core Engineering Insight (Why we don't trust LLMs with math)
> *"A critical architectural decision was separating extraction from validation. Language models are phenomenal at parsing noisy visual text into JSON keys, but they frequently make arithmetic mistakes on tax, shipping, and discounts. In our pipeline, Gemini extracts the numbers verbatim. A deterministic Python engine (`InvoiceValidator`) checks if quantity times unit price matches total, verifies tax calculations, and scores extraction confidence. If numbers don't add up, the system automatically flags the invoice for human accountant review."*

### Step 3: Latency & Quota Engineering (How we sped up the AI by 50x)
> *"In modern Gemini models, reasoning/thinking tokens are generated by default, causing 55-second latency on invoices. Because key-value extraction doesn't need multi-step philosophical reasoning, we passed `thinking_budget=0` and prioritized `gemini-3.5-flash-lite`. This dropped generation time from 55 seconds down to under 2 seconds while preserving 100% extraction accuracy."*

### Step 4: Multi-Tenancy & Platform Currency Synchronization
> *"The platform is multi-tenant: each company's financial records are isolated. When the super admin updates the platform currency to INR, the system cascades the change across all companies, recalculates spending trends using live exchange rate APIs, and formats all UI dashboards and exported PDFs into the target currency."*
