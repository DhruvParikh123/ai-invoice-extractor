from django.urls import path
# pyrefly: ignore [missing-import]
from . import views
urlpatterns = [
    # Invoice Analytics & Dashboard endpoints
    path("invoices/dashboard/analytics/", views.InvoiceDashboardAnalyticsAPIView.as_view(), name="invoice-dashboard-analytics"),

    # Invoice endpoints
    path("invoices/", views.InvoiceListCreateAPIView.as_view(), name="invoice-list-create"),
    path("invoices/list/", views.InvoiceListAPIView.as_view(), name="invoice-list"),
    path("invoices/review/", views.InvoiceReviewQueueAPIView.as_view(), name="invoice-review-queue"),
    path("invoices/<int:pk>/", views.InvoiceDetailAPIView.as_view(), name="invoice-detail"),
    path("invoices/<int:pk>/export/excel/", views.InvoiceExportExcelAPIView.as_view(), name="invoice-export-excel"),
    path("invoices/<int:pk>/review/", views.InvoiceReviewAPIView.as_view(), name="invoice-review"),
    path("invoices/<int:pk>/correct/", views.InvoiceCorrectionAPIView.as_view(), name="invoice-correct"),
    path("invoices/<int:pk>/correction/", views.InvoiceCorrectionAPIView.as_view(), name="invoice-correction"),

    # Purchase Order Matching endpoints
    path("invoices/<int:pk>/po/", views.InvoicePOAssociationAPIView.as_view(), name="invoice-po-association"),
    path("invoices/<int:pk>/po/match/", views.InvoicePOMatchRerunAPIView.as_view(), name="invoice-po-match-rerun"),
    path("invoices/<int:pk>/po/override/", views.InvoicePOOverrideAPIView.as_view(), name="invoice-po-override"),
    path("purchase-orders/", views.PurchaseOrderListCreateAPIView.as_view(), name="purchase-orders-list-create"),
    path("purchase-orders/<int:pk>/", views.PurchaseOrderDetailAPIView.as_view(), name="purchase-order-detail"),

    # Nested items endpoints under a specific invoice
    path("invoices/<int:invoice_id>/items/", views.InvoiceItemListCreateAPIView.as_view(), name="invoice-item-list-create"),
    path("invoices/<int:invoice_id>/items/<int:pk>/", views.InvoiceItemDetailAPIView.as_view(), name="invoice-item-detail-nested"),

    # Direct items endpoints
    path("items/", views.InvoiceItemListCreateAPIView.as_view(), name="item-list-create"),
    path("items/<int:pk>/", views.InvoiceItemDetailAPIView.as_view(), name="item-detail"),

    # Comments & discussion endpoints (Final API List)
    path("invoices/<int:pk>/comments/", views.InvoiceCommentListCreateAPIView.as_view(), name="invoice-comments"),
    path("invoices/<int:invoice_id>/comments/", views.InvoiceCommentListCreateAPIView.as_view(), name="invoice-comment-list-create"),
    path("invoices/<int:invoice_id>/comments/<int:pk>/", views.InvoiceCommentDetailAPIView.as_view(), name="invoice-comment-detail"),
    path("invoices/comments/<int:pk>/reply/", views.InvoiceCommentReplyAPIView.as_view(), name="invoice-comment-reply"),
    path("invoices/comments/<int:pk>/resolve/", views.InvoiceCommentResolveAPIView.as_view(), name="invoice-comment-resolve"),
    path("invoices/comments/<int:pk>/unresolve/", views.InvoiceCommentUnresolveAPIView.as_view(), name="invoice-comment-unresolve"),

    # Notifications endpoints
    path("invoices/notifications/", views.InvoiceNotificationListAPIView.as_view(), name="invoice-notifications"),
    path("invoices/notifications/<int:pk>/read/", views.InvoiceNotificationMarkReadAPIView.as_view(), name="invoice-notification-read"),
    path("invoices/notifications/read-all/", views.InvoiceNotificationMarkAllReadAPIView.as_view(), name="invoice-notifications-read-all"),
    path("invoices/notification-preferences/", views.UserNotificationPreferenceAPIView.as_view(), name="notification-preferences"),

    # Saved Filters endpoints (Step 31)
    path("invoices/saved-filters/", views.SavedInvoiceFilterListCreateAPIView.as_view(), name="saved-filters-list-create"),
    path("invoices/saved-filters/<int:pk>/", views.SavedInvoiceFilterDetailAPIView.as_view(), name="saved-filters-detail"),

    # Reports & Export endpoints (Step 30)
    path("reports/overview/", views.InvoiceReportsOverviewAPIView.as_view(), name="reports-overview"),
    path("reports/summary/", views.InvoiceSummaryReportAPIView.as_view(), name="reports-summary"),
    path("reports/invoices/", views.InvoiceSummaryReportAPIView.as_view(), name="reports-invoices"),
    path("reports/vendors/", views.VendorSpendingReportAPIView.as_view(), name="reports-vendors"),
    path("reports/payments/", views.PaymentReportAPIView.as_view(), name="reports-payments"),
    path("reports/overdue/", views.OverdueReportAPIView.as_view(), name="reports-overdue"),
    path("reports/tax/", views.TaxReportAPIView.as_view(), name="reports-tax"),
    path("reports/ai/", views.AIProcessingReportAPIView.as_view(), name="reports-ai"),
    path("reports/export/", views.ReportExportAPIView.as_view(), name="reports-export"),
    path("reports/<str:report_type>/export/", views.ReportExportAPIView.as_view(), name="reports-type-export"),
]

