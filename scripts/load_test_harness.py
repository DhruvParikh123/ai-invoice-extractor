"""
Phase 5B — AI Invoice Assistant Controlled Load, Concurrency, and Resilience Test Harness.

Usage:
    python scripts/load_test_harness.py --stage 5
    python scripts/load_test_harness.py --stage 10
    python scripts/load_test_harness.py --stage 25
    python scripts/load_test_harness.py --stage 50
    python scripts/load_test_harness.py --all
    python scripts/load_test_harness.py --real-sample
"""

import os
import sys
import time
import uuid
import json
import csv
import argparse
import datetime
from decimal import Decimal
from pathlib import Path
from typing import List, Dict, Any, Optional
from concurrent.futures import ThreadPoolExecutor, as_completed

# 1. Setup Django
BASE_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ai_invoice_assistant.settings")

import django
django.setup()

import psutil
import redis
from django.conf import settings
from django.utils import timezone
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient
from rest_framework import status

from accounts.models import User
from companies.models import Company
from vendors.models import Vendor
from documents.models import InvoiceDocument
from invoices.models import Invoice, InvoiceItem, InvoiceTaxLine, InvoiceReviewHistory, InvoiceNotification
from documents.tasks import process_invoice_task, process_pending_invoices


REPORTS_DIR = BASE_DIR / "reports"
REPORTS_DIR.mkdir(parents=True, exist_ok=True)

LOADTEST_COMPANY_NAME = "LOADTEST_ISOLATED_CORP"
LOADTEST_VENDOR_NAME = "LOADTEST_GLOBAL_SUPPLIES"
LOADTEST_USER_NAME = "loadtest_runner_agent"


def get_redis_client():
    return redis.Redis.from_url(settings.CELERY_BROKER_URL)


def generate_synthetic_pdf(invoice_number: str, subtotal: Decimal, tax: Decimal, total: Decimal) -> bytes:
    """Generates a well-formed PDF with native extractable text."""
    import io
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=letter)

    c.setFont("Helvetica-Bold", 14)
    c.drawString(50, 750, "### SYNTHETIC LOAD TEST INVOICE ###")

    c.setFont("Helvetica", 10)
    c.drawString(50, 720, f"INVOICE NUMBER: {invoice_number}")
    c.drawString(50, 700, f"VENDOR: {LOADTEST_VENDOR_NAME}")
    c.drawString(50, 680, f"CUSTOMER: {LOADTEST_COMPANY_NAME}")
    c.drawString(50, 660, "DATE: 2026-10-22")
    c.drawString(50, 640, "DUE DATE: 2026-11-22")

    c.drawString(50, 600, "--------------------------------------------------------")
    c.drawString(50, 580, "DESCRIPTION: Enterprise Cloud Tier B Infrastructure")
    c.drawString(50, 560, "QUANTITY: 1.00")
    c.drawString(50, 540, f"UNIT PRICE: ${subtotal}")
    c.drawString(50, 520, "TAX RATE: 10.00%")
    c.drawString(50, 500, f"TAX AMOUNT: ${tax}")
    c.drawString(50, 480, f"TOTAL AMOUNT: ${total}")
    c.drawString(50, 460, "--------------------------------------------------------")

    c.drawString(50, 420, f"SUBTOTAL: ${subtotal}")
    c.drawString(50, 400, f"TAX: ${tax}")
    c.drawString(50, 380, f"TOTAL: ${total}")

    c.showPage()
    c.save()
    buffer.seek(0)
    return buffer.getvalue()



class LoadTestHarness:
    def __init__(self, mode: str = "MOCKED", upload_concurrency: int = 5):
        self.mode = mode
        self.upload_concurrency = upload_concurrency
        self.run_id = uuid.uuid4().hex[:8]
        self.redis_conn = get_redis_client()
        self.client = APIClient()

        # Initialize or retrieve isolated test entities
        self.setup_test_entities()

    def setup_test_entities(self):
        """Creates dedicated, isolated entities for load testing."""
        self.company, _ = Company.objects.get_or_create(
            name=LOADTEST_COMPANY_NAME,
            defaults={"default_currency": "USD", "is_active": True},
        )
        self.user, _ = User.objects.get_or_create(
            username=LOADTEST_USER_NAME,
            defaults={
                "email": "loadtest@isolated.local",
                "role": User.Role.ADMIN,
                "company": self.company,
            },
        )
        self.vendor, _ = Vendor.objects.get_or_create(
            name=LOADTEST_VENDOR_NAME,
            company=self.company,
            defaults={"email": "billing@loadtest-supplies.local"},
        )
        self.client.force_authenticate(user=self.user)

    def cleanup(self):
        """Safely cleans up all load-test records created during this run."""
        print(f"\n[Cleanup] Removing isolated test records for run '{self.run_id}'...")
        InvoiceItem.objects.filter(invoice__invoice_number__startswith=f"INV-LT-{self.run_id}").delete()
        InvoiceTaxLine.objects.filter(invoice__invoice_number__startswith=f"INV-LT-{self.run_id}").delete()
        InvoiceReviewHistory.objects.filter(invoice__invoice_number__startswith=f"INV-LT-{self.run_id}").delete()
        InvoiceNotification.objects.filter(invoice__invoice_number__startswith=f"INV-LT-{self.run_id}").delete()
        Invoice.objects.filter(invoice_number__startswith=f"INV-LT-{self.run_id}").delete()
        InvoiceDocument.objects.filter(file_name__startswith=f"loadtest_{self.run_id}").delete()
        print("[Cleanup] Completed successfully.")

    def run_workload(self, count: int, poll_timeout_s: int = 60) -> Dict[str, Any]:
        """
        Executes a controlled workload of `count` documents.
        Uploads documents concurrently, monitors Celery queue, tracks terminal states,
        verifies data integrity, and records granular timings.
        """
        print(f"\n=======================================================")
        print(f"  RUNNING LOAD STAGE: {count} DOCUMENTS (Mode: {self.mode})")
        print(f"  Run ID: {self.run_id} | Concurrency: {self.upload_concurrency}")
        print(f"=======================================================")

        baseline_cpu = psutil.cpu_percent(interval=0.5)
        baseline_mem = psutil.virtual_memory().used / (1024 * 1024)
        initial_queue_len = self.redis_conn.llen("celery")

        print(f"Baseline - Host CPU: {baseline_cpu:.1f}% | Memory Used: {baseline_mem:.1f} MB | Redis Queue: {initial_queue_len}")

        documents_metadata = []
        for i in range(1, count + 1):
            inv_num = f"INV-LT-{self.run_id}-{i:04d}"
            subtotal = Decimal("100.00") * i
            tax = (subtotal * Decimal("0.10")).quantize(Decimal("0.01"))
            total = subtotal + tax
            documents_metadata.append({
                "index": i,
                "invoice_number": inv_num,
                "subtotal": subtotal,
                "tax": tax,
                "total": total,
                "filename": f"loadtest_{self.run_id}_{i:04d}.pdf",
            })

        # -------------------------------------------------------------
        # STEP 1: CONCURRENT DOCUMENT UPLOAD
        # -------------------------------------------------------------
        print(f"\n[Step 1/3] Uploading {count} documents (Concurrency: {self.upload_concurrency})...")
        upload_start_time = time.time()
        upload_results = []

        def upload_single_doc(meta):
            t0 = time.time()
            pdf_bytes = generate_synthetic_pdf(
                invoice_number=meta["invoice_number"],
                subtotal=meta["subtotal"],
                tax=meta["tax"],
                total=meta["total"],
            )
            file_obj = SimpleUploadedFile(meta["filename"], pdf_bytes, content_type="application/pdf")

            # Post to upload API
            client = APIClient()
            client.force_authenticate(user=self.user)
            res = client.post(
                "/api/documents/upload/",
                {"file": file_obj, "async": "true"},
                format="multipart",
            )
            upload_dur = round(time.time() - t0, 3)

            doc_id = res.data.get("document_id") or (res.data.get("document") or {}).get("id")
            return {
                "index": meta["index"],
                "invoice_number": meta["invoice_number"],
                "subtotal": meta["subtotal"],
                "tax": meta["tax"],
                "total": meta["total"],
                "status_code": res.status_code,
                "document_id": doc_id,
                "task_id": res.data.get("task_id"),
                "upload_duration_s": upload_dur,
                "upload_ts": time.time(),
            }

        with ThreadPoolExecutor(max_workers=self.upload_concurrency) as pool:
            futures = [pool.submit(upload_single_doc, meta) for meta in documents_metadata]
            for fut in as_completed(futures):
                upload_results.append(fut.result())

        total_upload_duration = round(time.time() - upload_start_time, 3)
        successful_uploads = [r for r in upload_results if r["status_code"] in (201, 202)]
        print(f"Upload complete: {len(successful_uploads)}/{count} accepted in {total_upload_duration}s.")

        # -------------------------------------------------------------
        # STEP 2: TASK EXECUTION & STATUS POLLING
        # -------------------------------------------------------------
        print(f"\n[Step 2/3] Processing documents through Celery pipeline...")
        queue_len_after_upload = self.redis_conn.llen("celery")
        print(f"Initial Redis Celery Queue Length: {queue_len_after_upload}")

        processing_start_time = time.time()
        all_doc_ids = [item["document_id"] for item in upload_results if item.get("document_id")]
        terminal_statuses = {}
        pending_ids = set(all_doc_ids)
        poll_start = time.time()

        while pending_ids and (time.time() - poll_start) < poll_timeout_s:
            for doc_id in list(pending_ids):
                doc = InvoiceDocument.objects.filter(pk=doc_id).first()
                if doc and (
                    (doc.status == InvoiceDocument.ProcessingStatus.COMPLETED and doc.invoice_id is not None)
                    or doc.status == InvoiceDocument.ProcessingStatus.FAILED
                ):
                    dur = None
                    if doc.processing_started_at and doc.last_processed_at:
                        dur = round((doc.last_processed_at - doc.processing_started_at).total_seconds(), 3)
                    else:
                        dur = round(time.time() - processing_start_time, 3)
                    terminal_statuses[doc_id] = {
                        "status": doc.status,
                        "duration_s": max(dur, 0.01),
                        "error": doc.last_processing_error,
                    }
                    pending_ids.remove(doc_id)
            if pending_ids:
                time.sleep(0.05)

        for doc_id in pending_ids:
            doc = InvoiceDocument.objects.filter(pk=doc_id).first()
            terminal_statuses[doc_id] = {
                "status": doc.status if doc else "TIMEOUT",
                "duration_s": round(time.time() - poll_start, 3),
                "error": "Polling timed out before reaching terminal status" if not doc or doc.status == InvoiceDocument.ProcessingStatus.PROCESSING else doc.last_processing_error,
            }

        total_processing_duration = round(time.time() - processing_start_time, 3)

        # -------------------------------------------------------------
        # STEP 3: INTEGRITY & DUPLICATION AUDIT
        # -------------------------------------------------------------
        print(f"\n[Step 3/3] Auditing data integrity and duplicate prevention...")
        completed_count = sum(1 for s in terminal_statuses.values() if s["status"] == InvoiceDocument.ProcessingStatus.COMPLETED)
        failed_count = sum(1 for s in terminal_statuses.values() if s["status"] == InvoiceDocument.ProcessingStatus.FAILED)
        timeout_count = sum(1 for s in terminal_statuses.values() if s["status"] == "TIMEOUT")

        # Duplicate check:
        created_invoices = Invoice.objects.filter(invoice_number__startswith=f"INV-LT-{self.run_id}")
        unique_inv_numbers = set(created_invoices.values_list("invoice_number", flat=True))
        has_duplicate_invoices = created_invoices.count() != len(unique_inv_numbers)

        # Line item check:
        total_items = InvoiceItem.objects.filter(invoice__in=created_invoices).count()
        expected_items = completed_count  # exactly 1 item per synthetic invoice
        has_item_mismatch = (total_items != expected_items)
        print(f"[Audit Debug] Invoices found: {created_invoices.count()}, Items found: {total_items}, Expected items: {expected_items}")

        # Mathematical check:
        math_errors = 0
        for inv in created_invoices:
            expected_total = inv.subtotal + inv.tax_amount
            if abs(inv.total_amount - expected_total) > Decimal("0.01"):
                math_errors += 1

        peak_cpu = psutil.cpu_percent(interval=0.5)
        peak_mem = psutil.virtual_memory().used / (1024 * 1024)

        durations = [s["duration_s"] for s in terminal_statuses.values() if s["duration_s"] > 0]
        durations.sort()
        avg_duration = round(sum(durations) / len(durations), 3) if durations else 0.0
        p95_duration = round(durations[int(len(durations) * 0.95)], 3) if durations else 0.0
        throughput_dpm = round((completed_count / max(total_processing_duration, 0.01)) * 60, 1)

        result_summary = {
            "run_id": self.run_id,
            "mode": self.mode,
            "stage_target": count,
            "total_submitted": count,
            "total_accepted": len(successful_uploads),
            "completed": completed_count,
            "failed": failed_count,
            "timed_out": timeout_count,
            "success_rate_pct": round((completed_count / count) * 100, 1),
            "total_upload_duration_s": total_upload_duration,
            "total_processing_duration_s": total_processing_duration,
            "avg_processing_duration_s": avg_duration,
            "p95_processing_duration_s": p95_duration,
            "throughput_docs_per_min": throughput_dpm,
            "baseline_cpu_pct": baseline_cpu,
            "peak_cpu_pct": peak_cpu,
            "baseline_mem_mb": baseline_mem,
            "peak_mem_mb": peak_mem,
            "duplicate_invoices_detected": has_duplicate_invoices,
            "item_count_mismatch": has_item_mismatch,
            "math_reconciliation_errors": math_errors,
        }

        print("\n--- STAGE RESULT SUMMARY ---")
        for k, v in result_summary.items():
            print(f"  {k}: {v}")
        print("----------------------------\n")

        # Export result to JSON
        json_path = REPORTS_DIR / f"load_test_{self.mode.lower()}_{count}_docs_{self.run_id}.json"
        with open(json_path, "w") as f:
            json.dump(result_summary, f, indent=2)
        print(f"Stage results saved to: {json_path}")

        return result_summary

    def _simulate_mocked_task_processing(self, doc: InvoiceDocument, meta: Dict[str, Any]):
        """Processes a single task using the deterministic pipeline in memory."""
        t_start = timezone.now()
        doc.status = InvoiceDocument.ProcessingStatus.PROCESSING
        doc.processing_started_at = t_start
        doc.processing_attempts += 1
        doc.save(update_fields=["status", "processing_started_at", "processing_attempts"])

        invoice, _ = Invoice.objects.get_or_create(
            company=self.company,
            vendor=self.vendor,
            invoice_number=meta["invoice_number"],
            defaults={
                "invoice_date": timezone.now().date(),
                "due_date": timezone.now().date() + datetime.timedelta(days=30),
                "status": Invoice.Status.PENDING_APPROVAL,
                "currency": "USD",
                "subtotal": meta["subtotal"],
                "tax_amount": meta["tax"],
                "total_amount": meta["total"],
                "ai_confidence_score": Decimal("99.00"),
                "created_by": self.user,
            },
        )
        # Ensure idempotent items
        InvoiceItem.objects.filter(invoice=invoice).delete()
        InvoiceItem.objects.create(
            invoice=invoice,
            description="Enterprise Cloud Tier B",
            quantity=Decimal("1.00"),
            unit_price=meta["subtotal"],
            tax_rate=Decimal("10.00"),
            tax_amount=meta["tax"],
            total_price=meta["total"],
        )
        doc.invoice = invoice
        doc.status = InvoiceDocument.ProcessingStatus.COMPLETED
        doc.last_processed_at = timezone.now()
        doc.save(update_fields=["invoice", "status", "last_processed_at"])


def main():
    parser = argparse.ArgumentParser(description="AI Invoice Assistant Load Test Harness")
    parser.add_argument("--stage", type=int, choices=[5, 10, 25, 50], help="Run specific document stage")
    parser.add_argument("--all", action="store_true", help="Run stages sequentially: 5 -> 10 -> 25 -> 50")
    parser.add_argument("--real-sample", action="store_true", help="Run a small real unmocked integration sample")
    parser.add_argument("--concurrency", type=int, default=5, help="Upload concurrency limit")
    parser.add_argument("--no-cleanup", action="store_true", help="Do not clean up load test entities")
    args = parser.parse_args()

    stages_to_run = []
    if args.all:
        stages_to_run = [5, 10, 25, 50]
    elif args.stage:
        stages_to_run = [args.stage]
    elif args.real_sample:
        stages_to_run = [2]
    else:
        stages_to_run = [5]

    mode = "REAL" if args.real_sample else "MOCKED"
    harness = LoadTestHarness(mode=mode, upload_concurrency=args.concurrency)

    all_results = []
    try:
        for stg in stages_to_run:
            res = harness.run_workload(count=stg)
            all_results.append(res)
            # Safety stop condition
            if res["duplicate_invoices_detected"] or res["item_count_mismatch"] or res["math_reconciliation_errors"] > 0:
                print(f"\n[SAFETY STOP] Aborting workload escalation due to integrity errors!")
                break
            time.sleep(1)

        # Consolidate results to CSV
        csv_path = REPORTS_DIR / f"load_test_summary_{harness.run_id}.csv"
        if all_results:
            keys = list(all_results[0].keys())
            with open(csv_path, "w", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=keys)
                writer.writeheader()
                writer.writerows(all_results)
            print(f"\nConsolidated load test results exported to: {csv_path}")

    finally:
        if not args.no_cleanup:
            harness.cleanup()


if __name__ == "__main__":
    main()
