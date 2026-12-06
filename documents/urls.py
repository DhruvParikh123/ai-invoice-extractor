from django.urls import path
# pyrefly: ignore [missing-import]
from . import views

urlpatterns = [
    # Invoice Document Attachments Architecture
    path("documents/invoices/<int:invoice_id>/documents/", views.InvoiceDocumentListAPIView.as_view(), name="invoice-document-list"),
    path("documents/invoices/<int:invoice_id>/documents/upload/", views.InvoiceAttachmentUploadAPIView.as_view(), name="invoice-attachment-upload"),
    path("documents/documents/<int:pk>/delete/", views.InvoiceDocumentDeleteAPIView.as_view(), name="invoice-document-delete"),
    path("documents/<int:pk>/delete/", views.InvoiceDocumentDeleteAPIView.as_view(), name="invoice-document-delete-short"),

    # Upload endpoint requested: POST /api/documents/upload/
    path("documents/upload/", views.DocumentUploadAPIView.as_view(), name="document-upload"),
    # Pipeline endpoint requested: POST /api/documents/process/ (Full OCR -> Gemini -> Validation -> DB)
    path("documents/process/", views.DocumentProcessPipelineAPIView.as_view(), name="document-process-pipeline"),
    path("documents/<int:pk>/process/", views.DocumentProcessDocumentAPIView.as_view(), name="document-process-document"),
    # Document list & detail
    path("documents/", views.DocumentListAPIView.as_view(), name="document-list"),
    path("documents/<int:pk>/", views.DocumentDetailAPIView.as_view(), name="document-detail"),
    path("documents/<int:pk>/status/", views.DocumentStatusAPIView.as_view(), name="document-status"),
    path("documents/<int:pk>/retry/", views.DocumentRetryAPIView.as_view(), name="document-retry"),
    path("documents/<int:pk>/extract/", views.DocumentExtractTextAPIView.as_view(), name="document-extract"),
    path("documents/<int:pk>/ocr/", views.DocumentOCRAPIView.as_view(), name="document-ocr"),
    # Protected document download/view
    path("documents/<int:pk>/file/", views.DocumentFileDownloadView.as_view(), name="document-file-view"),
    path("documents/<int:pk>/download/", views.DocumentFileDownloadView.as_view(), name="document-file-download"),
]
