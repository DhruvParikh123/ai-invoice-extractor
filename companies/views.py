import os
from django.shortcuts import get_object_or_404
from rest_framework import status, permissions
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.exceptions import PermissionDenied, NotFound

from accounts.models import User
# pyrefly: ignore [missing-import]
from .models import Company
# pyrefly: ignore [missing-import]
from .serializers import CompanySerializer


def _can_edit_company(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or getattr(user, "is_super_admin", False):
        return True
    role = getattr(user, "role", None)
    return role == User.Role.ADMIN


def _can_toggle_company_status(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or getattr(user, "is_super_admin", False):
        return True
    role = getattr(user, "role", None)
    return role == User.Role.ADMIN


def _get_user_company(user) -> Company | None:
    if not user or not user.is_authenticated:
        return None
    if user.company:
        return user.company
    return None


class CompanyCurrentAPIView(APIView):
    """
    GET /api/company/ - Retrieve current user's authorized company.
    PATCH/PUT /api/company/ - Update current user's company information.
    POST /api/company/ - Initial company setup if none exists.
    """
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        company = _get_user_company(request.user)
        if not company:
            return Response(
                {
                    "company": None,
                    "message": "Company information is not configured yet.",
                    "can_setup": _can_edit_company(request.user),
                },
                status=status.HTTP_200_OK,
            )

        serializer = CompanySerializer(company, context={"request": request})
        return Response(serializer.data, status=status.HTTP_200_OK)

    def post(self, request):
        """Initial company setup if no company exists for the user."""
        if not _can_edit_company(request.user):
            raise PermissionDenied("You do not have permission to set up company information.")

        existing = _get_user_company(request.user)
        if existing:
            return Response(
                {"error": "Company already configured. Use PATCH to update existing company."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = CompanySerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        company = serializer.save()

        # Link to current user if user doesn't have a company yet (never force onto Super Admin)
        if not request.user.company and not getattr(request.user, "is_super_admin", False):
            request.user.company = company
            request.user.save(update_fields=["company"])

        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def patch(self, request):
        if not _can_edit_company(request.user):
            raise PermissionDenied("You do not have permission to edit company information.")

        company = _get_user_company(request.user)
        if not company:
            raise NotFound("Company not found. Please set up company information first.")

        # Disallow directly modifying is_active here to require explicit toggle-status endpoint with confirmation
        update_data = request.data.copy() if hasattr(request.data, "copy") else dict(request.data)
        if "is_active" in update_data and not _can_toggle_company_status(request.user):
            update_data.pop("is_active", None)

        serializer = CompanySerializer(company, data=update_data, partial=True, context={"request": request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    def put(self, request):
        return self.patch(request)


class CompanyLogoAPIView(APIView):
    """
    POST /api/company/logo/ - Upload / replace company logo (multipart/form-data).
    DELETE /api/company/logo/ - Remove existing company logo.
    """
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        if not _can_edit_company(request.user):
            raise PermissionDenied("You do not have permission to update the company logo.")

        company = _get_user_company(request.user)
        if not company:
            raise NotFound("Company not found.")

        logo_file = request.FILES.get("logo")
        if not logo_file:
            return Response({"error": "No logo file provided."}, status=status.HTTP_400_BAD_REQUEST)

        # Basic size check (5MB max)
        if logo_file.size > 5 * 1024 * 1024:
            return Response({"error": "Logo image size exceeds maximum allowed 5MB."}, status=status.HTTP_400_BAD_REQUEST)

        # Remove old logo file if it exists
        if company.logo:
            try:
                if os.path.isfile(company.logo.path):
                    os.remove(company.logo.path)
            except Exception:
                pass

        company.logo = logo_file
        company.save(update_fields=["logo", "updated_at"])

        logo_url = request.build_absolute_uri(company.logo.url) if company.logo else ""
        return Response(
            {
                "message": "Company logo updated successfully.",
                "logo_url": logo_url,
            },
            status=status.HTTP_200_OK,
        )

    def delete(self, request):
        if not _can_edit_company(request.user):
            raise PermissionDenied("You do not have permission to delete the company logo.")

        company = _get_user_company(request.user)
        if not company:
            raise NotFound("Company not found.")

        if company.logo:
            try:
                if os.path.isfile(company.logo.path):
                    os.remove(company.logo.path)
            except Exception:
                pass
            company.logo = None
            company.save(update_fields=["logo", "updated_at"])

        return Response({"message": "Company logo removed successfully."}, status=status.HTTP_200_OK)


class CompanyToggleStatusAPIView(APIView):
    """
    PATCH /api/company/toggle-status/ - Toggle company active status (Admin only).
    """
    permission_classes = [permissions.IsAuthenticated]

    def patch(self, request):
        if not _can_toggle_company_status(request.user):
            raise PermissionDenied("Only administrators have permission to modify company active status.")

        company = _get_user_company(request.user)
        if not company:
            raise NotFound("Company not found.")

        company.is_active = not company.is_active
        company.save(update_fields=["is_active", "updated_at"])

        return Response(
            {
                "is_active": company.is_active,
                "message": f"Company '{company.name}' is now {'Active' if company.is_active else 'Inactive'}.",
            },
            status=status.HTTP_200_OK,
        )
