from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import generics, status, permissions
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.exceptions import PermissionDenied, NotFound

from accounts.models import User
from companies.models import Company
from invoices.models import Invoice
from .models import Vendor
from .serializers import VendorSerializer, VendorDetailSerializer


def _check_vendor_company_access(user, vendor):
    if not user or not user.is_authenticated:
        raise PermissionDenied("Authentication credentials were not provided.")
    if user.is_superuser or getattr(user, "is_super_admin", False):
        return
    user_company_id = getattr(user, "company_id", None)
    if not user_company_id:
        raise NotFound("Vendor not found.")
    if vendor.company_id != user_company_id:
        raise NotFound("Vendor not found.")


def _can_manage_vendor(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    role = getattr(user, "role", User.Role.ACCOUNTANT)
    return role in (User.Role.ADMIN, User.Role.FINANCE_MANAGER, User.Role.ACCOUNTANT)


def _can_toggle_vendor_status(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    role = getattr(user, "role", User.Role.ACCOUNTANT)
    return role in (User.Role.ADMIN, User.Role.FINANCE_MANAGER)


class VendorListCreateAPIView(generics.ListCreateAPIView):
    """
    GET /api/vendors/ - List vendors with search, status/verification filters, and summary KPIs.
    POST /api/vendors/ - Create a new vendor for the user's company.
    """
    serializer_class = VendorSerializer
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        company = getattr(user, "company", None)
        if user.is_superuser or getattr(user, "is_super_admin", False):
            qs = Vendor.objects.all()
        elif company:
            qs = Vendor.objects.filter(company=company)
        else:
            qs = Vendor.objects.none()

        # Search parameter
        q = self.request.query_params.get("search", "").strip()
        if q:
            qs = qs.filter(
                Q(name__icontains=q)
                | Q(vendor_code__icontains=q)
                | Q(email__icontains=q)
                | Q(tax_id__icontains=q)
                | Q(phone__icontains=q)
            )

        # Status filter
        status_filter = self.request.query_params.get("status", "").strip().lower()
        if status_filter == "active":
            qs = qs.filter(is_active=True)
        elif status_filter == "inactive":
            qs = qs.filter(is_active=False)

        # Verification filter
        ver_filter = self.request.query_params.get("verification", "").strip().lower()
        if ver_filter == "verified":
            qs = qs.filter(is_verified=True)
        elif ver_filter == "unverified":
            qs = qs.filter(is_verified=False)

        return qs.order_by("name")

    def list(self, request, *args, **kwargs):
        # Calculate summary metrics over the scoped (unfiltered) queryset
        user = request.user
        company = getattr(user, "company", None)
        base_qs = (
            Vendor.objects.all()
            if (user.is_superuser or getattr(user, "is_super_admin", False))
            else (Vendor.objects.filter(company=company) if company else Vendor.objects.none())
        )

        total_vendors = base_qs.count()
        active_vendors = base_qs.filter(is_active=True).count()
        verified_vendors = base_qs.filter(is_verified=True).count()
        outstanding_vendors = (
            base_qs.filter(
                invoices__status__in=[
                    Invoice.Status.DRAFT,
                    Invoice.Status.PROCESSING,
                    Invoice.Status.PENDING_APPROVAL,
                    Invoice.Status.APPROVED,
                    Invoice.Status.REQUEST_CHANGES,
                    Invoice.Status.CHANGES_REQUESTED,
                ]
            )
            .distinct()
            .count()
        )

        queryset = self.filter_queryset(self.get_queryset())
        serializer = self.get_serializer(queryset, many=True)

        return Response({
            "summary": {
                "total_vendors": total_vendors,
                "active_vendors": active_vendors,
                "verified_vendors": verified_vendors,
                "outstanding_vendors": outstanding_vendors,
            },
            "vendors": serializer.data,
            "count": len(serializer.data),
        })

    def create(self, request, *args, **kwargs):
        if not _can_manage_vendor(request.user):
            raise PermissionDenied("You do not have permission to add vendors. Required: Accountant, Finance Manager, or Admin.")
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        user = self.request.user
        if not _can_manage_vendor(user):
            raise PermissionDenied("You do not have permission to add vendors. Required: Accountant, Finance Manager, or Admin.")

        company = getattr(user, "company", None)
        if not company:
            raise PermissionDenied("No organization company associated with user.")

        serializer.save(company=company)


class VendorDetailAPIView(generics.RetrieveUpdateAPIView):
    """
    GET /api/vendors/<pk>/ - Retrieve vendor details including banking & recent invoices.
    PUT/PATCH /api/vendors/<pk>/ - Update vendor information.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get_serializer_class(self):
        if self.request.method == "GET":
            return VendorDetailSerializer
        return VendorSerializer

    def get_object(self):
        obj = get_object_or_404(Vendor, pk=self.kwargs["pk"])
        _check_vendor_company_access(self.request.user, obj)
        return obj

    def perform_update(self, serializer):
        user = self.request.user
        if not _can_manage_vendor(user):
            raise PermissionDenied("You do not have permission to edit vendors. Required: Accountant, Finance Manager, or Admin.")
        serializer.save()


class VendorToggleStatusAPIView(APIView):
    """
    POST /api/vendors/<pk>/toggle-status/ - Activate or deactivate a vendor without deleting historical records.
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk=None):
        user = request.user
        if not _can_toggle_vendor_status(user):
            raise PermissionDenied("You do not have permission to activate or deactivate vendors. Required: Finance Manager or Admin.")

        vendor = get_object_or_404(Vendor, pk=pk)
        _check_vendor_company_access(user, vendor)

        vendor.is_active = not vendor.is_active
        vendor.save(update_fields=["is_active", "updated_at"])

        return Response({
            "id": vendor.id,
            "name": vendor.name,
            "is_active": vendor.is_active,
            "message": f"Vendor '{vendor.name}' {'activated' if vendor.is_active else 'deactivated'} successfully.",
        }, status=status.HTTP_200_OK)
