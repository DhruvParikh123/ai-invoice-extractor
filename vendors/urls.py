from django.urls import path
from . import views

urlpatterns = [
    path("vendors/", views.VendorListCreateAPIView.as_view(), name="vendor-list-create"),
    path("vendors/<int:pk>/", views.VendorDetailAPIView.as_view(), name="vendor-detail"),
    path("vendors/<int:pk>/toggle-status/", views.VendorToggleStatusAPIView.as_view(), name="vendor-toggle-status"),
]
