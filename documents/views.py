from typing import Optional, Dict, Any, List
from rest_framework import generics, status, parsers, permissions
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.exceptions import NotFound, NotAuthenticated, PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404
from django.db import models
from invoices.models import Invoice, InvoiceReviewHistory
from invoices.permissions import (
    check_invoice_company_access,
    check_document_company_access,
    can_user_upload_or_process_document,
    can_user_delete_document,
)
# pyrefly: ignore [missing-import]
from .file_security import validate_uploaded_file, sanitize_filename
# pyrefly: ignore [missing-import]
from .models import InvoiceDocument
# pyrefly: ignore [missing-import]
from .serializers import InvoiceDocumentSerializer
# pyrefly: ignore [missing-import]
from .services import (
    process_document_text_extraction,
    process_document_ocr,
    process_invoice_document,
    process_uploaded_invoice_file,
    DocumentProcessingService,
    document_processing_service,
)


import logging
logger = logging.getLogger(__name__)


def _build_eager_result_response(document):
    """
    After safe_dispatch_invoice_task(), inspect the refreshed document state.
    In CELERY_TASK_ALWAYS_EAGER mode (e.g. Vercel), the task has already executed
    synchronously; return its COMPLETED or FAILED result directly instead of
    overwriting status back to PROCESSING/QUEUED.
    Returns None when the task is genuinely queued asynchronously in a worker.
    """
    document.refresh_from_db()
    if document.status == InvoiceDocument.ProcessingStatus.COMPLETED and document.invoice_id:
        inv = document.invoice
        meta = document.ai_raw_data or {}
        return Response(
            {
                "success": True,
                "queued": False,
                "pipeline_stage": "COMPLETED",
                "document": {
                    "id": document.id,
                    "file_name": document.file_name,
                    "file_type": document.file_type,
                    "file_url": document.file_url,
                    "status": document.status,
                    "processed_at": document.processed_at.isoformat() if document.processed_at else None,
                },
                "invoice": {
                    "id": inv.id,
                    "invoice_number": inv.invoice_number,
                    "vendor_name": inv.vendor.name if inv.vendor else "Unknown Vendor",
                    "company_name": inv.company.name if inv.company else "",
                    "total_amount": str(inv.total_amount),
                    "currency": inv.currency,
                    "status": inv.status,
                    "ai_confidence_score": float(inv.ai_confidence_score or 0),
                    "ai_anomaly_detected": inv.ai_anomaly_detected,
                    "items_count": inv.items.count() if hasattr(inv, "items") else 0,
                },
                "validation": meta.get("validation", {}),
            },
            status=status.HTTP_200_OK,
        )

    if document.status == InvoiceDocument.ProcessingStatus.FAILED:
        meta = document.ai_raw_data or {}
        err_msg = sanitize_error_message(
            document.last_processing_error
            or meta.get("pipeline_error")
            or meta.get("error")
            or "Invoice processing failed."
        )
        return Response(
            {
                "success": False,
                "queued": False,
                "pipeline_stage": "FAILED",
                "document_id": document.id,
                "status": document.status,
                "error": err_msg,
            },
            status=status.HTTP_422_UNPROCESSABLE_ENTITY,
        )

    return None


def _should_run_eager_sync() -> bool:
    """
    Return True in serverless/eager deployments without a background Celery worker
    (such as Vercel) so endpoints execute the pipeline inline instead of touching
    a Redis/Kombu broker.
    """
    from django.conf import settings
    return bool(
        getattr(settings, "IS_VERCEL", False)
        and getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)
    )


def _json_safe_pipeline_result(result: Dict[str, Any]) -> Dict[str, Any]:
    """Strip non-JSON-serializable keys like raw Exception instances from pipeline result dicts."""
    return {k: v for k, v in result.items() if k != "exception"}


def safe_dispatch_invoice_task(**kwargs):
    """
    Safely dispatches process_invoice_task with resilience against temporary broker/Redis outages.
    Returns: (task_id, is_queued, error_message)
    """
    try:
        from .tasks import process_invoice_task
        task = process_invoice_task.delay(**kwargs)
        task_id = getattr(task, "id", None)
        if task_id is not None:
            task_id_str = str(task_id)
            if "<MagicMock" in task_id_str or "<Mock" in task_id_str:
                task_id_str = "mock-task-id"
            return task_id_str, True, None
        return None, True, None
    except Exception as exc:
        logger.warning(
            f"Background task dispatch encountered broker/connection issue: {exc}. Safe fallback engaged."
        )
        return None, False, str(exc)



def check_invoice_access(user, invoice):
    """Company isolation check: return 404 for cross-company data."""
    check_invoice_company_access(user, invoice)


def check_document_access(user, document):
    """Company isolation check for documents: return 404 for cross-company data."""
    check_document_company_access(user, document)


class InvoiceDocumentListAPIView(generics.ListAPIView):
    """
    List all documents and attachments for a specific invoice.
    GET /api/documents/invoices/<invoice_id>/documents/
    Supports filtering by document_type via query parameter (?document_type=PURCHASE_ORDER).
    """
    serializer_class = InvoiceDocumentSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        invoice_id = self.kwargs.get("invoice_id")
        invoice = get_object_or_404(Invoice, pk=invoice_id)
        check_invoice_access(self.request.user, invoice)

        qs = InvoiceDocument.objects.filter(invoice=invoice).select_related("invoice", "uploaded_by").order_by("-uploaded_at")
        doc_type = self.request.query_params.get("document_type")
        if doc_type:
            qs = qs.filter(document_type=doc_type)
        return qs


class InvoiceAttachmentUploadAPIView(APIView):
    """
    Upload an attachment (e.g. Original Invoice, Purchase Order, Receipt, Delivery Challan,
    Supporting Document, Other) directly linked to a specific invoice.
    POST /api/documents/invoices/<invoice_id>/documents/upload/
    Accepts multipart/form-data:
      - file (required)
      - document_type (optional, default 'SUPPORTING_DOCUMENT')
      - description (optional)
      - file_name (optional)
    """
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [parsers.MultiPartParser, parsers.FormParser]

    def post(self, request, invoice_id, *args, **kwargs):
        invoice = get_object_or_404(Invoice, pk=invoice_id)
        check_invoice_access(request.user, invoice)

        if not can_user_upload_or_process_document(request.user):
            raise PermissionDenied("You do not have permission to upload documents.")

        if "file" not in request.FILES:
            return Response(
                {"error": "No file provided. Please include a 'file' in the form data."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        validate_uploaded_file(request.FILES["file"])

        data = request.data.copy()
        data["invoice"] = invoice.id
        if "document_type" not in data or not data["document_type"]:
            data["document_type"] = InvoiceDocument.DocumentType.SUPPORTING_DOCUMENT

        serializer = InvoiceDocumentSerializer(data=data, context={"request": request})
        if serializer.is_valid():
            document = serializer.save()
            return Response(
                {
                    "message": "Attachment uploaded successfully.",
                    "document": serializer.data,
                },
                status=status.HTTP_201_CREATED,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class InvoiceDocumentDeleteAPIView(APIView):
    """
    Delete a document or attachment.
    DELETE /api/documents/documents/<pk>/delete/
    """
    permission_classes = [permissions.IsAuthenticated]

    def delete(self, request, pk, *args, **kwargs):
        document = get_object_or_404(InvoiceDocument, pk=pk)
        check_document_access(request.user, document)

        if not can_user_delete_document(request.user):
            raise PermissionDenied("Only Finance Managers or Administrators can delete documents.")

        if document.file:
            try:
                document.file.delete(save=False)
            except Exception:
                pass

        if document.invoice:
            InvoiceReviewHistory.objects.create(
                invoice=document.invoice,
                reviewed_by=request.user,
                action="DOCUMENT_DELETED",
                notes=f"Document '{document.file_name}' deleted by {request.user.username}.",
            )

        document.delete()
        return Response(
            {"message": "Document deleted successfully."},
            status=status.HTTP_200_OK,
        )


class DocumentUploadAPIView(APIView):
    """
    Dedicated API endpoint for uploading invoice documents (PDF, PNG, JPG, TIFF).
    POST /api/documents/upload/
    Accepts multipart/form-data with 'file', optional 'invoice' ID, and optional 'file_name'.
    Automatically processes text extraction:
      - Text PDFs: fast pypdf extraction (auto fallback to PaddleOCR if scanned)
      - Images & Scanned PDFs: PaddleOCR 3.x pipeline prediction
    """
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [parsers.MultiPartParser, parsers.FormParser]

    def post(self, request, *args, **kwargs):
        if not can_user_upload_or_process_document(request.user):
            raise PermissionDenied("You do not have permission to upload documents.")

        if "file" not in request.FILES:
            return Response(
                {"error": "No file provided. Please include a 'file' in the form data."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            validate_uploaded_file(request.FILES["file"])
        except ValidationError as e:
            err_data = e.detail if isinstance(e.detail, dict) else {"file": e.detail}
            return Response(err_data, status=status.HTTP_400_BAD_REQUEST)

        serializer = InvoiceDocumentSerializer(data=request.data, context={"request": request})
        if serializer.is_valid():
            document = serializer.save()

            # Fast native text extraction for text PDFs; OCR for scanned docs/images is deferred to Celery
            try:
                process_document_text_extraction(document, auto_fallback_to_ocr=False)
            except Exception as e:
                import logging
                logging.getLogger(__name__).warning(f"Initial text extraction on doc #{document.id} had error: {e}")

            # Refresh serializer data with extracted text and updated status
            serializer = InvoiceDocumentSerializer(document, context={"request": request})

            # Automatic Celery background processing if enabled
            from django.conf import settings
            auto_process_req = request.data.get("auto_process")
            should_auto_process = False
            if auto_process_req is not None:
                should_auto_process = str(auto_process_req).lower() in ("true", "1", "yes")
            else:
                should_auto_process = (
                    getattr(settings, "INVOICE_AUTO_PROCESS_ENABLED", True)
                    and not getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)
                )

            task_id = None
            is_queued = False
            if should_auto_process:
                user_id = request.user.id if request.user and request.user.is_authenticated else getattr(document.uploaded_by, "id", None)
                company_id = getattr(request.user, "company_id", None) if request.user and request.user.is_authenticated else (
                    getattr(document.uploaded_by, "company_id", None) if document.uploaded_by else None
                )
                task_id, is_queued, dispatch_err = safe_dispatch_invoice_task(
                    document_id=document.id,
                    company_id=company_id,
                    user_id=user_id,
                )
                if not is_queued and dispatch_err:
                    document.last_processing_error = f"Background queue temporarily unavailable: {dispatch_err}"
                    document.save(update_fields=["last_processing_error"])

            success_msg = (
                "Document uploaded and queued for processing."
                if is_queued
                else ("Document uploaded successfully. Background processing will begin automatically once queue is available." if should_auto_process else "Document uploaded successfully.")
            )
            return Response(
                {
                    "message": success_msg,
                    "document": serializer.data,
                    "queued": is_queued,
                    "task_id": task_id,
                },
                status=status.HTTP_201_CREATED,
            )
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class DocumentExtractTextAPIView(APIView):
    """
    Manually trigger text extraction pipeline for a specific document.
    POST /api/documents/<id>/extract/
    Uses smart routing (pypdf for text PDFs, with automatic fallback to PaddleOCR 3.x for scanned docs/images).
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk, *args, **kwargs):
        document = get_object_or_404(InvoiceDocument, pk=pk)
        check_document_access(request.user, document)
        if not can_user_upload_or_process_document(request.user):
            raise PermissionDenied("You do not have permission to process documents.")

        result = process_document_text_extraction(document)
        serializer = InvoiceDocumentSerializer(document, context={"request": request})
        
        status_code = status.HTTP_200_OK if result.get("success") else status.HTTP_422_UNPROCESSABLE_ENTITY
        return Response(
            {
                "result": result,
                "document": serializer.data,
            },
            status=status_code,
        )


class DocumentOCRAPIView(APIView):
    """
    Explicitly trigger PaddleOCR 3.x on a specific document (Scanned PDF or Image).
    POST /api/documents/<id>/ocr/
    Optional JSON/form parameter: 'lang' (default 'en')
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk, *args, **kwargs):
        document = get_object_or_404(InvoiceDocument, pk=pk)
        check_document_access(request.user, document)
        if not can_user_upload_or_process_document(request.user):
            raise PermissionDenied("You do not have permission to process documents.")

        lang = request.data.get("lang") or request.query_params.get("lang", "en")
        result = process_document_ocr(document, lang=lang)
        serializer = InvoiceDocumentSerializer(document, context={"request": request})

        status_code = status.HTTP_200_OK if result.get("success") else status.HTTP_422_UNPROCESSABLE_ENTITY
        return Response(
            {
                "result": result,
                "document": serializer.data,
            },
            status=status_code,
        )


class DocumentListAPIView(generics.ListAPIView):
    """
    API endpoint to list uploaded invoice documents.
    GET /api/documents/
    """
    permission_classes = [permissions.IsAuthenticated]
    serializer_class = InvoiceDocumentSerializer
    filterset_fields = ["status", "invoice", "file_type"]

    def get_queryset(self):
        user = getattr(self.request, "user", None)
        if not user or not user.is_authenticated:
            return InvoiceDocument.objects.none()

        qs = InvoiceDocument.objects.select_related("invoice", "uploaded_by").all()
        if not user.is_superuser:
            user_company_id = getattr(user, "company_id", None)
            if user_company_id:
                qs = qs.filter(
                    models.Q(invoice__company_id=user_company_id)
                    | models.Q(uploaded_by__company_id=user_company_id)
                )
            else:
                qs = qs.filter(uploaded_by=user)

        invoice_id = self.request.query_params.get("invoice")
        status_param = self.request.query_params.get("status")
        if invoice_id:
            qs = qs.filter(invoice_id=invoice_id)
        if status_param:
            qs = qs.filter(status=status_param)
        return qs


class DocumentDetailAPIView(generics.RetrieveDestroyAPIView):
    """
    API endpoint to view or delete a particular document.
    GET /api/documents/<id>/
    DELETE /api/documents/<id>/
    """
    queryset = InvoiceDocument.objects.select_related("invoice", "uploaded_by").all()
    serializer_class = InvoiceDocumentSerializer
    permission_classes = [permissions.IsAuthenticated]
    lookup_field = "pk"

    def get_object(self):
        obj = super().get_object()
        check_document_access(self.request.user, obj)
        return obj

    def perform_destroy(self, instance):
        check_document_access(self.request.user, instance)
        if not can_user_delete_document(self.request.user):
            raise PermissionDenied("Only Finance Managers or Administrators can delete documents.")

        if instance.file:
            try:
                instance.file.delete(save=False)
            except Exception:
                pass

        if instance.invoice:
            InvoiceReviewHistory.objects.create(
                invoice=instance.invoice,
                reviewed_by=self.request.user,
                action="DOCUMENT_DELETED",
                notes=f"Document '{instance.file_name}' deleted by {self.request.user.username}.",
            )

        instance.delete()


class DocumentProcessPipelineAPIView(APIView):
    """
    Unified end-to-end invoice processing pipeline endpoint.
    POST /api/documents/process/
    """
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [parsers.MultiPartParser, parsers.FormParser, parsers.JSONParser]

    def post(self, request, *args, **kwargs):
        if not can_user_upload_or_process_document(request.user):
            raise PermissionDenied("You do not have permission to process documents.")

        user = request.user
        company = request.data.get("company")
        if not user.is_superuser:
            company = getattr(user, "company", None)
        elif not company and getattr(user, "company", None):
            company = user.company

        model_name = request.data.get("model_name")
        force_reprocess_ocr = str(request.data.get("force_reprocess_ocr", "")).lower() in ("true", "1", "yes")

        is_async = (
            str(request.data.get("async", "")).lower() in ("true", "1", "yes")
            or str(request.query_params.get("async", "")).lower() in ("true", "1", "yes")
            or request.headers.get("X-Async-Processing") == "true"
        )

        # Scenario 1: New file uploaded
        if "file" in request.FILES:
            uploaded_file = request.FILES["file"]
            sanitized_name = validate_uploaded_file(uploaded_file)
            file_name = request.data.get("file_name") or sanitized_name
            file_name = sanitize_filename(file_name)

            if is_async and _should_run_eager_sync():
                result = process_uploaded_invoice_file(
                    uploaded_file=uploaded_file,
                    file_name=file_name,
                    company=company,
                    user=user,
                    model_name=model_name,
                )
                status_code = status.HTTP_201_CREATED if result.get("success") else status.HTTP_422_UNPROCESSABLE_ENTITY
                return Response(_json_safe_pipeline_result(result), status=status_code)

            if is_async:
                import os
                ext = os.path.splitext(file_name)[1].lstrip(".").upper() or "IMAGE"
                doc = InvoiceDocument.objects.create(
                    file=uploaded_file,
                    file_name=file_name,
                    file_type=ext,
                    file_size=getattr(uploaded_file, "size", 0),
                    uploaded_by=user,
                    status=InvoiceDocument.ProcessingStatus.UPLOADED,
                )
                company_id = getattr(company, "id", None) if hasattr(company, "id") else (int(company) if company and str(company).isdigit() else None)
                task_id, is_queued, dispatch_err = safe_dispatch_invoice_task(
                    document_id=doc.id,
                    company_id=company_id,
                    user_id=getattr(user, "id", None),
                    model_name=model_name,
                    force_reprocess_ocr=force_reprocess_ocr,
                )
                if not is_queued and dispatch_err:
                    doc.last_processing_error = f"Queue broker temporarily unavailable: {dispatch_err}"
                    doc.save(update_fields=["last_processing_error"])
                elif is_queued:
                    eager_resp = _build_eager_result_response(doc)
                    if eager_resp is not None:
                        return eager_resp

                return Response(
                    {
                        "success": True,
                        "queued": is_queued,
                        "task_id": task_id,
                        "document_id": doc.id,
                        "status": doc.status,
                        "message": "Invoice processing task queued successfully." if is_queued else "Invoice uploaded. Background processing will begin automatically once queue is available.",
                    },
                    status=status.HTTP_202_ACCEPTED,
                )

            result = process_uploaded_invoice_file(
                uploaded_file=uploaded_file,
                file_name=file_name,
                company=company,
                user=user,
                model_name=model_name,
            )

            status_code = status.HTTP_201_CREATED if result.get("success") else status.HTTP_422_UNPROCESSABLE_ENTITY
            return Response(result, status=status_code)

        # Scenario 2: Existing document ID provided
        document_id = request.data.get("document_id") or request.data.get("document")
        if document_id:
            try:
                document = InvoiceDocument.objects.get(pk=document_id)
            except (InvoiceDocument.DoesNotExist, ValueError):
                return Response(
                    {"error": f"InvoiceDocument with id '{document_id}' not found."},
                    status=status.HTTP_404_NOT_FOUND,
                )

            check_document_access(request.user, document)

            if is_async and _should_run_eager_sync():
                result = process_invoice_document(
                    document=document,
                    company=company,
                    user=user,
                    model_name=model_name,
                    force_reprocess_ocr=force_reprocess_ocr,
                )
                status_code = status.HTTP_200_OK if result.get("success") else status.HTTP_422_UNPROCESSABLE_ENTITY
                return Response(_json_safe_pipeline_result(result), status=status_code)

            if is_async:
                # 1. Reject or return early if already completed
                if document.status == InvoiceDocument.ProcessingStatus.COMPLETED and document.invoice_id and not force_reprocess_ocr:
                    return Response(
                        {
                            "success": True,
                            "queued": False,
                            "task_id": None,
                            "document_id": document.id,
                            "status": document.status,
                            "invoice_id": document.invoice_id,
                            "message": "Invoice document is already completed.",
                        },
                        status=status.HTTP_200_OK,
                    )

                # 2. Prevent duplicate task queueing if already actively processing
                from django.conf import settings
                from django.utils import timezone
                import datetime
                timeout_seconds = getattr(settings, "INVOICE_PROCESSING_TIMEOUT", 600)
                stale_cutoff = timezone.now() - datetime.timedelta(seconds=timeout_seconds)
                is_stale = (
                    (document.processing_started_at and document.processing_started_at < stale_cutoff)
                    or (not document.processing_started_at and document.uploaded_at < stale_cutoff)
                )
                existing_task_id = (document.ai_raw_data or {}).get("task_id")
                if (
                    document.status == InvoiceDocument.ProcessingStatus.PROCESSING
                    and document.processing_started_at is not None
                    and not is_stale
                    and not force_reprocess_ocr
                ):
                    return Response(
                        {
                            "success": True,
                            "queued": False,
                            "task_id": existing_task_id,
                            "document_id": document.id,
                            "status": document.status,
                            "message": "Invoice document is already being processed.",
                        },
                        status=status.HTTP_202_ACCEPTED,
                    )

                company_id = getattr(company, "id", None) if hasattr(company, "id") else (int(company) if company and str(company).isdigit() else None)
                task_id, is_queued, dispatch_err = safe_dispatch_invoice_task(
                    document_id=document.id,
                    company_id=company_id,
                    user_id=getattr(user, "id", None),
                    model_name=model_name,
                    force_reprocess_ocr=force_reprocess_ocr,
                )
                if not is_queued and dispatch_err:
                    document.last_processing_error = f"Queue broker temporarily unavailable: {dispatch_err}"
                    document.save(update_fields=["last_processing_error"])
                else:
                    eager_resp = _build_eager_result_response(document)
                    if eager_resp is not None:
                        return eager_resp

                    document.status = InvoiceDocument.ProcessingStatus.PROCESSING
                    document.processing_started_at = timezone.now()
                    meta = document.ai_raw_data or {}
                    meta["task_id"] = task_id
                    meta["current_stage"] = "QUEUED"
                    document.ai_raw_data = meta
                    document.save(update_fields=["status", "processing_started_at", "ai_raw_data"])

                return Response(
                    {
                        "success": True,
                        "queued": is_queued,
                        "task_id": task_id,
                        "document_id": document.id,
                        "status": document.status,
                        "message": "Invoice processing task queued successfully." if is_queued else "Processing deferred. Queue broker temporarily unavailable.",
                    },
                    status=status.HTTP_202_ACCEPTED,
                )

            result = process_invoice_document(
                document=document,
                company=company,
                user=user,
                model_name=model_name,
                force_reprocess_ocr=force_reprocess_ocr,
            )

            status_code = status.HTTP_200_OK if result.get("success") else status.HTTP_422_UNPROCESSABLE_ENTITY
            return Response(result, status=status_code)

        return Response(
            {
                "error": "No file or document_id provided. Send a 'file' via multipart/form-data or 'document_id' via JSON.",
                "usage": {
                    "file_upload": "POST multipart/form-data with 'file'",
                    "existing_document": "POST JSON with {'document_id': <id>}",
                },
            },
            status=status.HTTP_400_BAD_REQUEST,
        )


class DocumentProcessDocumentAPIView(APIView):
    """
    Execute the entire 4-stage pipeline on a specific existing InvoiceDocument by ID.
    POST /api/documents/<int:pk>/process/
    """
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [parsers.MultiPartParser, parsers.FormParser, parsers.JSONParser]

    def post(self, request, pk, *args, **kwargs):
        document = get_object_or_404(InvoiceDocument, pk=pk)
        check_document_access(request.user, document)
        if not can_user_upload_or_process_document(request.user):
            raise PermissionDenied("You do not have permission to process documents.")

        user = request.user
        company = request.data.get("company")
        if not user.is_superuser:
            company = getattr(user, "company", None)
        elif not company and getattr(user, "company", None):
            company = user.company

        model_name = request.data.get("model_name")
        force_reprocess_ocr = str(request.data.get("force_reprocess_ocr", "")).lower() in ("true", "1", "yes")

        is_async = (
            str(request.data.get("async", "")).lower() in ("true", "1", "yes")
            or str(request.query_params.get("async", "")).lower() in ("true", "1", "yes")
            or request.headers.get("X-Async-Processing") == "true"
        )

        if is_async and _should_run_eager_sync():
            result = process_invoice_document(
                document=document,
                company=company,
                user=user,
                model_name=model_name,
                force_reprocess_ocr=force_reprocess_ocr,
            )
            status_code = status.HTTP_200_OK if result.get("success") else status.HTTP_422_UNPROCESSABLE_ENTITY
            return Response(_json_safe_pipeline_result(result), status=status_code)

        if is_async:
            # Check if already completed
            if document.status == InvoiceDocument.ProcessingStatus.COMPLETED and document.invoice_id and not force_reprocess_ocr:
                return Response(
                    {
                        "success": True,
                        "queued": False,
                        "task_id": None,
                        "document_id": document.id,
                        "status": document.status,
                        "invoice_id": document.invoice_id,
                        "message": "Invoice document is already completed.",
                    },
                    status=status.HTTP_200_OK,
                )

            # Prevent duplicate execution if actively running
            from django.conf import settings
            from django.utils import timezone
            import datetime
            timeout_seconds = getattr(settings, "INVOICE_PROCESSING_TIMEOUT", 600)
            stale_cutoff = timezone.now() - datetime.timedelta(seconds=timeout_seconds)
            is_stale = (
                (document.processing_started_at and document.processing_started_at < stale_cutoff)
                or (not document.processing_started_at and document.uploaded_at < stale_cutoff)
            )
            existing_task_id = (document.ai_raw_data or {}).get("task_id")
            if (
                document.status == InvoiceDocument.ProcessingStatus.PROCESSING
                and document.processing_started_at is not None
                and not is_stale
                and not force_reprocess_ocr
            ):
                return Response(
                    {
                        "success": True,
                        "queued": False,
                        "task_id": existing_task_id,
                        "document_id": document.id,
                        "status": document.status,
                        "message": "Invoice document is already being processed.",
                    },
                    status=status.HTTP_202_ACCEPTED,
                )

            company_id = getattr(company, "id", None) if hasattr(company, "id") else (int(company) if company and str(company).isdigit() else None)
            task_id, is_queued, dispatch_err = safe_dispatch_invoice_task(
                document_id=document.id,
                company_id=company_id,
                user_id=getattr(user, "id", None),
                model_name=model_name,
                force_reprocess_ocr=force_reprocess_ocr,
            )
            if not is_queued and dispatch_err:
                document.last_processing_error = f"Queue broker temporarily unavailable: {dispatch_err}"
                document.save(update_fields=["last_processing_error"])
            else:
                eager_resp = _build_eager_result_response(document)
                if eager_resp is not None:
                    return eager_resp

                document.status = InvoiceDocument.ProcessingStatus.PROCESSING
                document.processing_started_at = timezone.now()
                meta = document.ai_raw_data or {}
                meta["task_id"] = task_id
                meta["current_stage"] = "QUEUED"
                document.ai_raw_data = meta
                document.save(update_fields=["status", "processing_started_at", "ai_raw_data"])

            return Response(
                {
                    "success": True,
                    "queued": is_queued,
                    "task_id": task_id,
                    "document_id": document.id,
                    "status": document.status,
                    "message": "Invoice processing task queued successfully." if is_queued else "Processing deferred. Queue broker temporarily unavailable.",
                },
                status=status.HTTP_202_ACCEPTED,
            )

        result = process_invoice_document(
            document=document,
            company=company,
            user=user,
            model_name=model_name,
            force_reprocess_ocr=force_reprocess_ocr,
        )

        status_code = status.HTTP_200_OK if result.get("success") else status.HTTP_422_UNPROCESSABLE_ENTITY
        return Response(result, status=status_code)


def sanitize_error_message(msg: Optional[str]) -> Optional[str]:
    """Sanitize error messages to avoid exposing API keys, passwords, or raw secrets."""
    if not msg:
        return msg
    import re
    from documents.services.ai_service import sanitize_error_message as _sanitize_ai_error
    cleaned = _sanitize_ai_error(msg)
    cleaned = re.sub(r"(?i)password[:=]\s*['\"]?[^\s'\"]+['\"]?", "password=[REDACTED]", cleaned)
    return cleaned


class DocumentStatusAPIView(APIView):
    """
    Minimal authenticated endpoint for polling document processing status and stages.
    GET /api/documents/<int:pk>/status/
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request, pk, *args, **kwargs):
        document = get_object_or_404(
            InvoiceDocument.objects.select_related("invoice", "invoice__vendor", "uploaded_by"),
            pk=pk,
        )
        check_document_access(request.user, document)

        error_msg = None
        if document.status == InvoiceDocument.ProcessingStatus.FAILED:
            meta = document.ai_raw_data or {}
            error_msg = meta.get("pipeline_error") or meta.get("error") or "Invoice processing failed."

        raw_error = document.last_processing_error or error_msg
        safe_error = sanitize_error_message(raw_error)
        can_retry = (
            document.status != InvoiceDocument.ProcessingStatus.COMPLETED
            and document.status in (InvoiceDocument.ProcessingStatus.FAILED, InvoiceDocument.ProcessingStatus.UPLOADED)
        )

        effective_status = document.status
        if (
            effective_status == InvoiceDocument.ProcessingStatus.COMPLETED
            and not document.invoice_id
            and document.document_type == InvoiceDocument.DocumentType.ORIGINAL_INVOICE
        ):
            effective_status = InvoiceDocument.ProcessingStatus.PROCESSING

        # Check if genuinely running or stale
        from django.conf import settings
        from django.utils import timezone
        import datetime
        timeout_seconds = getattr(settings, "INVOICE_PROCESSING_TIMEOUT", 600)
        stale_cutoff = timezone.now() - datetime.timedelta(seconds=timeout_seconds)
        is_stale = (
            effective_status == InvoiceDocument.ProcessingStatus.PROCESSING
            and (
                (document.processing_started_at and document.processing_started_at < stale_cutoff)
                or (not document.processing_started_at and document.uploaded_at < stale_cutoff)
            )
        )

        raw_meta = document.ai_raw_data or {}
        current_stage = raw_meta.get("current_stage") or effective_status
        pipeline_stages = raw_meta.get("pipeline_stages", [])
        task_id = raw_meta.get("task_id")

        invoice_data = None
        validation_data = None
        if document.invoice:
            inv = document.invoice
            invoice_data = {
                "id": inv.id,
                "invoice_number": inv.invoice_number,
                "vendor_name": inv.vendor.name if inv.vendor else "Unknown Vendor",
                "total_amount": str(inv.total_amount),
                "currency": inv.currency,
                "status": inv.status,
                "ai_confidence_score": float(inv.ai_confidence_score or 0),
                "ai_anomaly_detected": inv.ai_anomaly_detected,
                "items_count": inv.items.count() if hasattr(inv, "items") else 0,
            }
            if isinstance(document.ai_raw_data, dict):
                validation_data = document.ai_raw_data.get("validation", {})

        return Response(
            {
                "document_id": document.id,
                "status": effective_status,
                "current_stage": current_stage,
                "stages": pipeline_stages,
                "is_stale": bool(is_stale),
                "task_id": task_id,
                "invoice_id": document.invoice_id,
                "processing_attempts": document.processing_attempts or 0,
                "last_error": safe_error,
                "error": safe_error,
                "can_retry": can_retry,
                "timestamps": {
                    "uploaded_at": document.uploaded_at.isoformat() if document.uploaded_at else None,
                    "processing_started_at": document.processing_started_at.isoformat() if document.processing_started_at else None,
                    "processed_at": document.processed_at.isoformat() if document.processed_at else None,
                    "last_processed_at": (document.last_processed_at or document.processed_at).isoformat() if (document.last_processed_at or document.processed_at) else None,
                },
                "uploaded_at": document.uploaded_at.isoformat() if document.uploaded_at else None,
                "processed_at": document.processed_at.isoformat() if document.processed_at else None,
                "invoice": invoice_data,
                "validation": validation_data or {},
            },
            status=status.HTTP_200_OK,
        )



class DocumentRetryAPIView(APIView):
    """
    Manually retry processing for an eligible failed or stuck invoice document.
    POST /api/documents/<int:pk>/retry/
    Respects authentication, tenant isolation, and status checks.
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk, *args, **kwargs):
        document = get_object_or_404(
            InvoiceDocument.objects.select_related("invoice", "uploaded_by"),
            pk=pk,
        )
        check_document_access(request.user, document)
        if not can_user_upload_or_process_document(request.user):
            raise PermissionDenied("You do not have permission to retry document processing.")

        # 1. Reject already completed invoices
        if document.status == InvoiceDocument.ProcessingStatus.COMPLETED and document.invoice_id:
            return Response(
                {"error": "Cannot retry processing for an invoice that is already completed.", "document_id": document.id},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # 2. Check if actively processing (and not stale)
        from django.conf import settings
        from django.utils import timezone
        import datetime
        timeout_seconds = getattr(settings, "INVOICE_PROCESSING_TIMEOUT", 600)
        stale_cutoff = timezone.now() - datetime.timedelta(seconds=timeout_seconds)

        if document.status == InvoiceDocument.ProcessingStatus.PROCESSING:
            is_stale = (
                document.processing_started_at and document.processing_started_at < stale_cutoff
            ) or (not document.processing_started_at and document.uploaded_at < stale_cutoff)
            if not is_stale:
                return Response(
                    {"error": "Document is currently being processed by a worker. Please wait.", "document_id": document.id},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        company_id = getattr(request.user, "company_id", None) if request.user and request.user.is_authenticated else None
        if not company_id and document.uploaded_by:
            company_id = getattr(document.uploaded_by, "company_id", None)

        user_id = request.user.id if request.user and request.user.is_authenticated else getattr(document.uploaded_by, "id", None)

        if _should_run_eager_sync():
            company_obj = getattr(request.user, "company", None) if request.user and request.user.is_authenticated else None
            if not company_obj and document.uploaded_by:
                company_obj = getattr(document.uploaded_by, "company", None)
            result = process_invoice_document(
                document=document,
                company=company_obj,
                user=request.user if request.user and request.user.is_authenticated else document.uploaded_by,
                force_reprocess_ocr=True,
            )
            status_code = status.HTTP_200_OK if result.get("success") else status.HTTP_422_UNPROCESSABLE_ENTITY
            return Response(_json_safe_pipeline_result(result), status=status_code)

        task_id, is_queued, dispatch_err = safe_dispatch_invoice_task(
            document_id=document.id,
            company_id=company_id,
            user_id=user_id,
            force_retry=True,
        )

        if is_queued:
            eager_resp = _build_eager_result_response(document)
            if eager_resp is not None:
                return eager_resp

            document.status = InvoiceDocument.ProcessingStatus.PROCESSING
            document.processing_started_at = timezone.now()
            document.last_processing_error = ""
            document.save(update_fields=["status", "processing_started_at", "last_processing_error"])
            return Response(
                {
                    "success": True,
                    "queued": True,
                    "task_id": task_id,
                    "document_id": document.id,
                    "status": InvoiceDocument.ProcessingStatus.PROCESSING,
                    "message": "Invoice processing retry queued successfully.",
                },
                status=status.HTTP_202_ACCEPTED,
            )
        else:
            document.last_processing_error = f"Retry queue dispatch failed: {dispatch_err}"
            document.save(update_fields=["last_processing_error"])
            return Response(
                {
                    "success": False,
                    "queued": False,
                    "document_id": document.id,
                    "status": document.status,
                    "error": "Task queue is temporarily unavailable. Document remains ready for processing once connection is restored.",
                },
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )


class DocumentFileDownloadView(APIView):
    """
    Secure endpoint to download or view invoice document files.
    GET /api/documents/<int:pk>/file/ or GET /api/documents/<int:pk>/download/
    Enforces authentication & company isolation.
    In production, supports X-Accel-Redirect (Nginx) to avoid blocking Python worker.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get_authenticate_header(self, request):
        return 'Bearer realm="api"'

    def permission_denied(self, request, message=None, code=None):
        if not request.user or not request.user.is_authenticated:
            raise NotAuthenticated("Authentication credentials were not provided.")
        super().permission_denied(request, message=message, code=code)

    def get(self, request, pk, *args, **kwargs):
        from django.http import FileResponse, Http404, HttpResponse
        from django.conf import settings

        doc = get_object_or_404(
            InvoiceDocument.objects.select_related("invoice__company"),
            pk=pk,
        )
        check_document_company_access(request.user, doc)

        if not doc.file:
            raise Http404("Document file does not exist.")

        # X-Accel-Redirect for Nginx in production
        if getattr(settings, "USE_X_ACCEL_REDIRECT", False):
            response = HttpResponse()
            protected_url = f"{settings.PROTECTED_MEDIA_URL.rstrip('/')}/{doc.file.name}"
            response["X-Accel-Redirect"] = protected_url
            response["Content-Type"] = "application/octet-stream"
            response["Content-Disposition"] = f'inline; filename="{doc.file_name}"'
            return response

        # Standard Django FileResponse (safe streaming)
        as_attachment = str(request.query_params.get("download", "")).lower() in ("1", "true", "yes")
        try:
            file_handle = doc.file.open("rb")
            return FileResponse(file_handle, as_attachment=as_attachment, filename=doc.file_name)
        except (FileNotFoundError, ValueError):
            raise Http404("File not found on storage.")

