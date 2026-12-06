<div align="center">

# 🧾 AI Invoice Extractor & AP Automation Platform

### *Next-Generation Autonomous Accounts Payable Platform powered by Vision OCR & Google Gemini*

[![AI Invoice Assistant CI](https://github.com/dhruvHex/ai-invoice-extractor/actions/workflows/ci.yml/badge.svg)](https://github.com/dhruvHex/ai-invoice-extractor/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%20%7C%203.12-3776AB.svg?style=flat&logo=python&logoColor=white)](https://www.python.org/)
[![Django 5.x](https://img.shields.io/badge/django-5.x-092E20.svg?style=flat&logo=django&logoColor=white)](https://www.djangoproject.com/)
[![DRF](https://img.shields.io/badge/django--rest--framework-3.18-A30000.svg?style=flat)](https://www.django-rest-framework.org/)
[![PaddleOCR 3.x](https://img.shields.io/badge/PaddleOCR-3.x-00599C.svg?style=flat)](https://github.com/PaddlePaddle/PaddleOCR)
[![Google Gemini](https://img.shields.io/badge/Google%20Gemini-Flash%20%2F%20Pro-8E75C2.svg?style=flat&logo=google&logoColor=white)](https://aistudio.google.com/)
[![Celery 5.x](https://img.shields.io/badge/celery-5.x-37814A.svg?style=flat&logo=celery&logoColor=white)](https://docs.celeryq.dev/)
[![Redis 7.x](https://img.shields.io/badge/redis-7.x-DC382D.svg?style=flat&logo=redis&logoColor=white)](https://redis.io/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=flat)](LICENSE)

[**Quick Start**](#-step-by-step-installation-guide) •
[**Live Pipeline**](#-pipeline-architecture) •
[**Features**](#-features--capabilities) •
[**API Reference**](#-api-reference) •
[**RBAC Matrix**](#-role-based-access-control-rbac) •
[**Troubleshooting**](#-troubleshooting--faq)

---

</div>

## 🌟 Overview

**AI Invoice Extractor** is an enterprise-grade, multi-tenant Accounts Payable (AP) management platform. It eliminates manual invoice data entry, catches mathematical billing discrepancies, detects duplicate/fraudulent invoices, and verifies Purchase Order fulfillment with zero manual friction.

By combining native PDF parsing, **PaddleOCR 3.x** vision models, and **Google Gemini multimodal intelligence**, the system extracts line-item lineaments, validates subtotal & tax math, matches against Purchase Orders, and converts foreign currencies in real-time.

---

## 📸 Platform UI Previews

<div align="center">
  <table>
    <tr>
      <td width="50%">
        <img src="reports/screenshots/company_invoices_dropdowns.png" alt="Invoice Management Dashboard" />
        <p align="center"><b>Live Invoice Review & Filtering</b></p>
      </td>
      <td width="50%">
        <img src="reports/screenshots/custom_calendar_reports.png" alt="Financial Analytics & Reports" />
        <p align="center"><b>Financial Reports & Date Range Analytics</b></p>
      </td>
    </tr>
    <tr>
      <td width="50%">
        <img src="reports/screenshots/company_documents_dropdowns.png" alt="Document Ingestion & OCR Telemetry" />
        <p align="center"><b>Document Ingestion & Multi-Format Storage</b></p>
      </td>
      <td width="50%">
        <img src="reports/screenshots/audit_logs_filter_compact.png" alt="Super Admin & Audit Logging" />
        <p align="center"><b>Multi-Tenant Audit Logs & Security Hardening</b></p>
      </td>
    </tr>
  </table>
</div>

---

## ⚡ Pipeline Architecture

The end-to-end ingestion pipeline guarantees strict type safety and arithmetic precision by combining AI extraction with deterministic code verification:

```mermaid
flowchart TD
    A["📄 Upload Document\n(PDF, Scanned Image, PNG, JPG, TIFF)"] --> B{"File Security Gate\n- Magic Byte Verification\n- Traversal & Ext Screening\n- Max Size Validation"}
    B -->|Passed| C{"Format Classifier"}
    B -->|Failed| Err1["❌ 400 Bad Request\n(Rejected Unsafe File)"]

    C -->|Digital PDF| D["⚡ Native Text Engine\n(PyMuPDF / pdf2image)"]
    C -->|Scanned / Image| E["👁️ Vision OCR Engine\n(PaddleOCR 3.x)"]

    D --> F["Structured OCR Text"]
    E --> F

    F --> G["🧠 Google Gemini Multimodal Engine\n- Context Extraction\n- Line Item Decomposition\n- JSON Schema Output"]

    G --> H["🧮 Deterministic Reconciliation Engine\n- Tax Rate & Inclusive/Exclusive Check\n- Line Item Subtotal vs Total Sum\n- Currency Code Normalization"]

    H --> I{"Purchase Order (PO)\nLinked?"}
    I -->|Yes| J["📦 2-Way / 3-Way Matching\n- Quantity Discrepancy\n- Price Variance Flagging"]
    I -->|No| K["💾 Database Persistence\n(PostgreSQL / MySQL)"]
    J --> K

    K --> L["📊 Real-time Dashboard & Alerts\n- Approval Queue Workflow\n- Email / In-App Notifications\n- Excel / CSV Exports"]
```

---

## 🚀 Features & Capabilities

### 🔍 Vision & OCR Pipeline
* **Hybrid Processing**: Ultra-fast native digital extraction with seamless fallback to **PaddleOCR 3.x** for scanned invoices and mobile photos.
* **Format Flexibility**: Accepts `.pdf`, `.png`, `.jpg`, `.jpeg`, `.tiff`, and `.tif`.
* **Deep Image Pre-processing**: Handles rotation correction, contrast enhancement, and background noise removal.

### 🤖 LLM Structured Extraction
* **Google Gemini Integration**: Supports Gemini Flash (high speed) and Gemini Pro (maximum reasoning).
* **Strict JSON Schemas**: Extracted fields include `invoice_number`, `invoice_date`, `due_date`, `vendor`, `tax_id`, `line_items` (quantity, unit price, tax, totals), `subtotal`, `tax_amount`, `shipping`, and `total_amount`.
* **Zero Hallucination Arithmetic**: Every total generated by the LLM is validated by Python `decimal.Decimal` calculations.

### 🛡️ Multi-Tenant Enterprise Security
* **Tenant Isolation**: Companies cannot view, modify, or leak each other's invoices, documents, comments, or reports.
* **Role-Based Access Control (RBAC)**: 6 granular user roles with discrete capabilities.
* **Security Hardening**: Enforces OWASP standards, path sanitization, CSRF origin verification, XSS mitigation, and audit logging.

### 📦 2-Way & 3-Way PO Matching
* Correlates incoming supplier invoices with internal Purchase Orders.
* Automated line-item matching with configurable price and quantity tolerance thresholds.
* Automatically marks invoices as `APPROVED` or routes to `REQUEST_CHANGES` if variances occur.

### 📊 Analytics & Reporting
* Real-time KPIs: Accounts Payable Aging, Monthly Spending by Vendor, Tax Liability Distribution, and AI OCR Telemetry.
* Instant Excel (`.xlsx`) and CSV exports with tenant-scoped filtering.

---

## 💻 Step-by-Step Installation Guide

Follow this guide to get the project running on any PC or server.

### 1. Prerequisites Check
Ensure your machine has:
* **Python 3.11** *(Recommended)*: Run `python --version`
* **Git**: Run `git --version`
* **Redis Server**: Required for background task queues
* **Database**: PostgreSQL 15+, MySQL 8+, or SQLite (for local testing)
* **Google Gemini API Key**: Obtainable from [Google AI Studio](https://aistudio.google.com/)

---

### 2. Clone the Repository
```bash
git clone git@github.com:dhruvHex/ai-invoice-extractor.git
cd ai-invoice-extractor
```

---

### 3. Set Up Virtual Environment

<details open>
<summary><b>Windows (PowerShell or CMD)</b></summary>

```powershell
# Create virtual environment
python -m venv venv

# Activate in PowerShell:
.\venv\Scripts\Activate.ps1

# Or activate in Command Prompt (CMD):
venv\Scripts\activate.bat
```
*(If PowerShell shows a script execution error, run: `Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned`)*
</details>

<details>
<summary><b>Linux / macOS (Bash or Zsh)</b></summary>

```bash
# Create virtual environment
python3 -m venv venv

# Activate:
source venv/bin/activate
```
</details>

---

### 4. Install Dependencies

Upgrade package manager and install Python packages:
```bash
pip install --upgrade pip
pip install -r requirements.txt
```

> [!TIP]
> **Linux / Ubuntu Prerequisite Libraries**:
> If deploying on Ubuntu or Debian, install required system libraries for OpenCV, PaddleOCR, and database drivers:
> ```bash
> sudo apt-get update
> sudo apt-get install -y libgl1 libglx-mesa0 libglib2.0-0 libgomp1 libpq-dev default-libmysqlclient-dev pkg-config
> ```

---

### 5. Configure Environment Variables (`.env`)

Create your `.env` file from the provided template:

**Windows:**
```cmd
copy .env.example .env
```

**Linux / macOS:**
```bash
cp .env.example .env
```

Edit `.env` to match your local setup:

```env
# ==============================================================================
# CORE SETTINGS
# ==============================================================================
DJANGO_DEBUG=True
DJANGO_SECRET_KEY=local-dev-secret-key-replace-with-a-random-token-min-50-characters
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1,testserver

# ==============================================================================
# DATABASE CONFIGURATION
# ==============================================================================
# Choose PostgreSQL:
DB_ENGINE=django.db.backends.postgresql
DB_NAME=ai_invoice_db
DB_USER=postgres
DB_PASSWORD=postgrespassword
DB_HOST=127.0.0.1
DB_PORT=5432

# Or choose SQLite for instant zero-config testing:
# DB_ENGINE=django.db.backends.sqlite3
# DB_NAME=db.sqlite3

# ==============================================================================
# CELERY & REDIS BROKER
# ==============================================================================
CELERY_BROKER_URL=redis://127.0.0.1:6379/0
CELERY_RESULT_BACKEND=redis://127.0.0.1:6379/1
CELERY_TASK_ALWAYS_EAGER=False

# ==============================================================================
# GOOGLE GEMINI API
# ==============================================================================
GEMINI_API_KEY=AIzaSyYourActualGoogleGeminiApiKeyHere
```

---

### 6. Run Database Migrations
Create all database tables and relations:
```bash
python manage.py migrate
```

---

### 7. Seed Demo Data & Role Users
Populate the database with pre-configured companies, suppliers, sample invoices, and role accounts:
```bash
python seed_dummy_data.py
```

---

### 8. Start Services & Run the Server

#### 🪟 Windows Quick Launcher (One-Click)
Run the automated script in the project root:
* Double-click **`start_app.bat`**
* It automatically boots: **Redis Server** $\rightarrow$ **Celery Worker** $\rightarrow$ **Celery Beat** $\rightarrow$ **Django Server**!
* To stop all running services later, double click **`stop_app.bat`**.

#### 🐧 Linux / macOS / Manual Commands

1. **Start Redis Server**:
   ```bash
   redis-server --port 6379 --bind 127.0.0.1
   ```

2. **Start Celery Worker** (in a separate terminal with venv activated):
   ```bash
   # Linux / macOS:
   celery -A ai_invoice_assistant worker --loglevel=info

   # Windows:
   celery -A ai_invoice_assistant worker --pool=solo --loglevel=info
   ```

3. **Start Celery Beat Scheduler** (in another terminal):
   ```bash
   celery -A ai_invoice_assistant beat --loglevel=info
   ```

4. **Launch Django Web Application**:
   ```bash
   python manage.py runserver 127.0.0.1:8000
   ```

Open your browser at:  
👉 **[http://127.0.0.1:8000/](http://127.0.0.1:8000/)**

---

## 👥 Default Login Credentials

The `seed_dummy_data.py` script provisions five test accounts covering every security tier:

| User Role | Username | Password | Access Scope & Responsibilities |
|---|---|---|---|
| **Platform Super Admin** | `Maulik` | `password123` | Platform-wide control, tenant impersonation, global AI/OCR model switching |
| **Finance Manager** | `sarah.chen` | `password123` | Final approval, rejection, mark-paid, document deletion, financial reports |
| **Accountant** | `david.miller` | `password123` | Document uploads, line-item edits, AI anomaly review, comment collaboration |
| **Auditor** | `elena.rostova` | `password123` | Read-only compliance audit trail, exports, and timeline inspection |
| **Viewer** | `james.wilson` | `password123` | Read-only view for general company members |

---

## 🔐 Role-Based Access Control (RBAC)

| Capability / Action | Super Admin | Company Admin | Finance Manager | Accountant | Auditor | Viewer |
|---|:---:|:---:|:---:|:---:|:---:|:---:|
| **Platform Settings & AI Models** | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ |
| **Tenant Impersonation** | ✅ | ❌ | ❌ | ❌ | ❌ | ❌ |
| **Manage Users & Roles** | ✅ | ✅ | ❌ | ❌ | ❌ | ❌ |
| **Approve / Reject Invoices** | ✅ | ✅ | ✅ | ❌ | ❌ | ❌ |
| **Mark Invoice as Paid** | ✅ | ✅ | ✅ | ❌ | ❌ | ❌ |
| **Delete Invoices / Documents** | ✅ | ✅ | ✅ | ❌ | ❌ | ❌ |
| **Upload & Process Invoices** | ✅ | ✅ | ✅ | ✅ | ❌ | ❌ |
| **Correct Invoice Line Items** | ✅ | ✅ | ✅ | ✅ | ❌ | ❌ |
| **View Audit Trail & Export** | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ |
| **View Invoices (Read-Only)** | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |

---

## 📡 API Reference

The platform provides a modular REST API accessible under `/api/`:

### Authentication & System Health
| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/health/` | Public health check (Database, Redis, Celery broker status) |
| `POST` | `/login/` | Session login and role context initialization |
| `POST` | `/logout/` | Secure session termination |

### Invoice Operations
| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/invoices/` | Paginated invoice list with multi-parameter filtering |
| `POST` | `/api/invoices/` | Create a new invoice header |
| `GET` | `/api/invoices/<id>/` | Comprehensive review payload (items, documents, audit trail) |
| `POST` | `/api/invoices/<id>/review/` | Decision endpoint: `APPROVE`, `REJECT`, `REQUEST_CHANGES`, `MARK_PAID` |
| `POST` | `/api/invoices/<id>/correct/` | Submit line-item corrections and trigger total re-calculation |
| `GET` | `/api/invoices/<id>/export/excel/` | Export invoice breakdown to Microsoft Excel (`.xlsx`) |

### Document Processing
| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/api/documents/upload/` | Multipart file upload (`.pdf`, `.png`, `.jpg`, `.tiff`) |
| `POST` | `/api/documents/process/` | Full async pipeline trigger (OCR $\rightarrow$ Gemini $\rightarrow$ Validation) |
| `GET` | `/api/documents/<id>/file/` | Secure protected document streaming (supports `X-Accel-Redirect`) |
| `DELETE`| `/api/documents/documents/<id>/delete/` | Delete document attachment (Admin/Finance Manager only) |

### Purchase Order Matching & Reports
| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/api/purchase-orders/` | List company Purchase Orders |
| `POST` | `/api/invoices/<id>/po/match/` | Trigger 2-way/3-way PO match reconciliation |
| `GET` | `/api/reports/overview/` | Financial overview: AP aging, cash flow, vendor spending |
| `GET` | `/api/reports/export/?format=csv` | Export reporting data to CSV |

---

## 🧪 Testing & Verification

The repository includes comprehensive automated test coverage for business logic, multi-tenant boundaries, and deployment readiness:

```bash
# 1. Run Security, RBAC & Production Hardening Test Suite
python manage.py test invoices.test_step33_production invoices.test_step32_security -v 2

# 2. Run All Backend Unit & Integration Tests
python manage.py test

# 3. Run End-to-End Browser Automation Tests
python run_e2e_tests.py

# 4. Check for uncreated database migrations
python manage.py makemigrations --check --dry-run
```

---

## 🛠️ Troubleshooting & FAQ

<details>
<summary><b>1. Redis connection failed: <code>ConnectionRefusedError</code></b></summary>
<br>
Ensure Redis is running on port <code>6379</code>. You can verify connectivity by running:
<pre><code>python scripts/check_redis.py</code></pre>
If Redis is not installed on Windows, install it via WinGet:
<pre><code>winget install taizod1024.redis-windows-fork</code></pre>
</details>

<details>
<summary><b>2. PaddleOCR throws <code>libGL.so.1: cannot open shared object file</code> on Linux</b></summary>
<br>
PaddleOCR and OpenCV require OpenGL libraries. Install them via <code>apt</code>:
<pre><code>sudo apt-get install -y libgl1 libglx-mesa0 libglib2.0-0 libgomp1</code></pre>
</details>

<details>
<summary><b>3. Celery worker crashes or freezes on Windows</b></summary>
<br>
Windows does not support the default Celery <code>prefork</code> execution pool. Always launch Celery with the <code>solo</code> pool on Windows:
<pre><code>celery -A ai_invoice_assistant worker --pool=solo --loglevel=info</code></pre>
Alternatively, use the provided <a href="file:///c:/Users/Admin/Downloads/AIA%20(3)/AIA/ai_invoice_assistant/run_celery.bat"><code>run_celery.bat</code></a>.
</details>

<details>
<summary><b>4. Google Gemini API quota or rate limit warnings</b></summary>
<br>
AIA features built-in exponential backoff for Gemini API rate limits (HTTP 429). If quota limits are reached, the background task automatically pauses and retries once the window resets. You can also switch models dynamically in the <b>Super Admin &rarr; Platform Settings</b> panel without restarting the server.
</details>

---

## 📄 License

This project is licensed under the **MIT License** — see the [LICENSE](LICENSE) file for full details.

---

<div align="center">
  <sub>Built with ❤️ by the AI Invoice Assistant Team. Contributions and pull requests are welcome!</sub>
</div>
