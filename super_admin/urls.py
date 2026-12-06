from django.urls import path
from . import views
from . import api_views

app_name = "super_admin"

urlpatterns = [
    # Dashboard Overview
    path("", views.dashboard_view, name="dashboard"),

    # Companies Management
    path("companies/", views.companies_list_view, name="companies"),
    path("companies/<int:company_id>/", views.company_detail_view, name="company_detail"),

    # Users Management
    path("users/", views.users_list_view, name="users"),
    path("users/<int:user_id>/", views.user_detail_view, name="user_detail"),

    # Subscriptions & Packages Management
    path("subscriptions/", views.subscriptions_list_view, name="subscriptions"),
    path("packages/", views.packages_list_view, name="packages"),

    # Monitoring (Step 14)
    path("usage/", views.usage_view, name="usage"),
    path("system/", views.system_health_view, name="system"),
    path("jobs/", views.background_jobs_view, name="jobs"),
    path("audit-logs/", views.audit_logs_view, name="audit_logs"),
    path("settings/", views.settings_view, name="settings"),
    path("profile/", views.profile_view, name="profile"),

    # Impersonation Flow & Context Switching
    path("impersonate/start/", api_views.SuperAdminImpersonateStartView.as_view(), name="impersonate_start"),
    path("impersonate/exit/", views.impersonate_exit_view, name="impersonate_exit"),

    # Protected REST APIs
    path("api/metrics/", api_views.SuperAdminPlatformMetricsAPIView.as_view(), name="api_metrics"),
    path("api/activity/", api_views.SuperAdminPlatformActivityAPIView.as_view(), name="api_activity"),
    path("api/companies/", api_views.SuperAdminCompanyListAPIView.as_view(), name="api_companies"),
    path("api/companies/<int:pk>/", api_views.SuperAdminCompanyDetailAPIView.as_view(), name="api_company_detail"),
    path("api/companies/<int:pk>/toggle-status/", api_views.SuperAdminCompanyToggleStatusAPIView.as_view(), name="api_company_toggle_status"),
    path("api/companies/<int:company_id>/admin-check/", api_views.SuperAdminCompanyAdminCheckAPIView.as_view(), name="api_company_admin_check"),
    path("api/companies/<int:company_id>/create-admin/", api_views.SuperAdminCreateCompanyAdminAPIView.as_view(), name="api_company_create_admin"),
    path("api/users/", api_views.SuperAdminUserListAPIView.as_view(), name="api_users"),
    path("api/users/<int:pk>/", api_views.SuperAdminUserDetailAPIView.as_view(), name="api_user_detail"),
    path("api/users/<int:pk>/toggle-status/", api_views.SuperAdminUserToggleStatusAPIView.as_view(), name="api_user_toggle_status"),
    path("api/subscriptions/", api_views.SuperAdminSubscriptionListAPIView.as_view(), name="api_subscriptions"),
    path("api/subscriptions/<int:pk>/", api_views.SuperAdminSubscriptionDetailAPIView.as_view(), name="api_subscription_detail"),
    path("api/packages/", api_views.SuperAdminPackageListAPIView.as_view(), name="api_packages"),
    path("api/packages/<int:pk>/", api_views.SuperAdminPackageDetailAPIView.as_view(), name="api_package_detail"),
    path("api/settings/", api_views.SuperAdminPlatformSettingsAPIView.as_view(), name="api_settings"),
    path("api/settings/test-email/", api_views.SuperAdminTestEmailConnectionAPIView.as_view(), name="api_settings_test_email"),

    # Step 14 Monitoring APIs
    path("api/monitoring/usage/", api_views.SuperAdminUsageMetricsAPIView.as_view(), name="api_usage_metrics"),
    path("api/monitoring/system/", api_views.SuperAdminSystemHealthAPIView.as_view(), name="api_system_health"),
    path("api/monitoring/jobs/", api_views.SuperAdminBackgroundJobsAPIView.as_view(), name="api_background_jobs"),
    path("api/monitoring/jobs/<int:document_id>/retry/", api_views.SuperAdminJobRetryAPIView.as_view(), name="api_job_retry"),
    path("api/monitoring/audit-logs/", api_views.SuperAdminAuditLogListAPIView.as_view(), name="api_audit_log_list"),
    path("api/monitoring/audit-logs/<int:pk>/", api_views.SuperAdminAuditLogDetailAPIView.as_view(), name="api_audit_log_detail"),
]
