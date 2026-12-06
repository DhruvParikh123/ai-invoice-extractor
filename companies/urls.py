from django.urls import path
# pyrefly: ignore [missing-import]
from .views import (
    CompanyCurrentAPIView,
    CompanyLogoAPIView,
    CompanyToggleStatusAPIView,
)

urlpatterns = [
    path("company/", CompanyCurrentAPIView.as_view(), name="company-current"),
    path("company/logo/", CompanyLogoAPIView.as_view(), name="company-logo"),
    path("company/toggle-status/", CompanyToggleStatusAPIView.as_view(), name="company-toggle-status"),
]
