import os
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.contrib.auth import update_session_auth_hash
from rest_framework import generics, status, permissions
from rest_framework.authentication import SessionAuthentication
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework.parsers import MultiPartParser, FormParser
from rest_framework.exceptions import PermissionDenied, NotFound

from accounts.models import User
from companies.models import Company
# pyrefly: ignore [missing-import]
from .serializers import (
    UserListSerializer,
    UserDetailSerializer,
    UserCreateSerializer,
    UserUpdateSerializer,
    UserProfileSerializer,
    ProfileChangePasswordSerializer,
    ROLE_DESCRIPTIONS,
)


def _can_view_users(user) -> bool:
    """
    Checks if user is authorized to view company users:
    - Superusers / Super Admins: Yes
    - ADMIN: Yes
    - FINANCE_MANAGER: Yes
    - AUDITOR: Yes (Read-only)
    - ACCOUNTANT: No
    - VIEWER: No
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or getattr(user, "is_super_admin", False):
        return True
    role = getattr(user, "role", None)
    return role in (User.Role.ADMIN, User.Role.FINANCE_MANAGER, User.Role.AUDITOR)


def _can_manage_users(user) -> bool:
    """
    Checks if user has write/management permissions (Add, Edit, Role Change, Deactivate):
    - Superusers / Super Admins: Yes
    - ADMIN: Yes
    - All other roles: No
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser or getattr(user, "is_super_admin", False):
        return True
    role = getattr(user, "role", None)
    return role == User.Role.ADMIN


def _check_user_company_access(request_user, target_user):
    """
    Strict multi-tenant company isolation & Super Admin protection:
    - Non-superusers can NEVER view, access, edit, or delete any Super Admin. Raises 404 NotFound.
    - Prevents cross-tenant access between companies. Raises 404 NotFound if mismatch.
    """
    if not request_user or not request_user.is_authenticated:
        raise PermissionDenied("Authentication credentials were not provided.")

    # Guard: Target is a Super Admin
    if getattr(target_user, "is_super_admin", False) or target_user.is_superuser or target_user.role == User.Role.SUPER_ADMIN:
        if not (request_user.is_superuser or getattr(request_user, "is_super_admin", False)):
            raise NotFound("User not found.")

    if request_user.is_superuser or getattr(request_user, "is_super_admin", False):
        return

    req_company_id = getattr(request_user, "company_id", None)
    target_company_id = getattr(target_user, "company_id", None)
    if not req_company_id:
        if request_user.id != target_user.id:
            raise NotFound("User not found.")
        return
    if target_company_id != req_company_id:
        raise NotFound("User not found.")


class UserListCreateAPIView(generics.ListCreateAPIView):
    """
    GET /api/users/ - List users for current company with search, role/status filters, and summary KPIs.
    POST /api/users/ - Add a new user under the current user's company (Admin only).
    """
    permission_classes = [permissions.IsAuthenticated]

    def get_serializer_class(self):
        if self.request.method == "POST":
            return UserCreateSerializer
        return UserListSerializer

    def get_queryset(self):
        user = self.request.user
        if not _can_view_users(user):
            raise PermissionDenied("You do not have permission to view users.")

        if user.is_superuser:
            qs = User.objects.all().select_related("company")
        elif user.company:
            qs = User.objects.filter(company=user.company).select_related("company")
        else:
            qs = User.objects.filter(pk=user.pk).select_related("company")

        # Exclude super admins from company workspace user lists
        qs = qs.exclude(is_superuser=True).exclude(role=User.Role.SUPER_ADMIN)

        # Search parameter (name, username, email)
        q = self.request.query_params.get("search", "").strip()
        if q:
            qs = qs.filter(
                Q(username__icontains=q)
                | Q(first_name__icontains=q)
                | Q(last_name__icontains=q)
                | Q(email__icontains=q)
                | Q(phone__icontains=q)
            )

        # Role filter
        role_filter = self.request.query_params.get("role", "").strip().upper()
        if role_filter and role_filter != "ALL":
            qs = qs.filter(role=role_filter)

        # Status filter
        status_filter = self.request.query_params.get("status", "").strip().lower()
        if status_filter == "active":
            qs = qs.filter(is_active=True)
        elif status_filter == "inactive":
            qs = qs.filter(is_active=False)

        return qs.order_by("username")

    def list(self, request, *args, **kwargs):
        user = request.user
        if not _can_view_users(user):
            raise PermissionDenied("You do not have permission to view users.")

        # Summary KPIs calculated over scoped base company queryset (unfiltered, excluding super admins)
        if user.is_superuser:
            base_qs = User.objects.all()
        elif user.company:
            base_qs = User.objects.filter(company=user.company)
        else:
            base_qs = User.objects.filter(pk=user.pk)

        base_qs = base_qs.exclude(is_superuser=True).exclude(role=User.Role.SUPER_ADMIN)

        total_users = base_qs.count()
        active_users = base_qs.filter(is_active=True).count()
        inactive_users = base_qs.filter(is_active=False).count()
        admin_users = base_qs.filter(role=User.Role.ADMIN, is_active=True).count()

        queryset = self.filter_queryset(self.get_queryset())
        serializer = self.get_serializer(queryset, many=True, context={"request": request})

        return Response({
            "summary": {
                "total_users": total_users,
                "active_users": active_users,
                "inactive_users": inactive_users,
                "admin_users": admin_users,
            },
            "users": serializer.data,
            "count": len(serializer.data),
            "can_manage": _can_manage_users(user),
            "current_user_id": user.id,
            "roles_meta": [
                {"code": role[0], "label": role[1], "description": ROLE_DESCRIPTIONS.get(role[0], "")}
                for role in User.Role.choices
                if role[0] != User.Role.SUPER_ADMIN
            ],
        })

    def perform_create(self, serializer):
        user = self.request.user
        if not _can_manage_users(user):
            raise PermissionDenied("Only company administrators can add users.")

        company = getattr(user, "company", None)
        if not company:
            if user.is_superuser:
                company = Company.objects.first()
            if not company:
                raise PermissionDenied("No organization company associated with user.")

        new_user = serializer.save(company=company)
        return new_user

    def create(self, request, *args, **kwargs):
        if not _can_manage_users(request.user):
            raise PermissionDenied("Only company administrators can add users.")
        serializer = self.get_serializer(data=request.data, context={"company": getattr(request.user, "company", None), "request": request})
        serializer.is_valid(raise_exception=True)
        new_user = self.perform_create(serializer)
        out_serializer = UserDetailSerializer(new_user, context={"request": request})
        return Response(out_serializer.data, status=status.HTTP_201_CREATED)


class UserDetailUpdateAPIView(APIView):
    """
    GET /api/users/<pk>/ - Retrieve user details including profile, access, and invoice activity telemetry.
    PATCH/PUT /api/users/<pk>/ - Update user (Admin only; username immutable).
    """
    permission_classes = [permissions.IsAuthenticated]

    def _get_target_user(self, pk, request_user):
        target = get_object_or_404(User.objects.select_related("company"), pk=pk)
        _check_user_company_access(request_user, target)
        return target

    def get(self, request, pk):
        if not _can_view_users(request.user):
            raise PermissionDenied("You do not have permission to view users.")
        target_user = self._get_target_user(pk, request.user)
        serializer = UserDetailSerializer(target_user, context={"request": request})
        return Response(serializer.data)

    def patch(self, request, pk):
        if not _can_manage_users(request.user):
            raise PermissionDenied("Only company administrators can edit users.")
        target_user = self._get_target_user(pk, request.user)

        serializer = UserUpdateSerializer(target_user, data=request.data, partial=True, context={"request": request})
        serializer.is_valid(raise_exception=True)
        updated_user = serializer.save()

        out_serializer = UserDetailSerializer(updated_user, context={"request": request})
        return Response(out_serializer.data)

    def delete(self, request, pk):
        if not _can_manage_users(request.user):
            raise PermissionDenied("Only company administrators can delete users.")
        target_user = self._get_target_user(pk, request.user)

        # Super Admin protections
        if getattr(target_user, "is_super_admin", False) or target_user.is_superuser or target_user.role == User.Role.SUPER_ADMIN:
            if not (request.user.is_superuser or getattr(request.user, "is_super_admin", False)):
                raise NotFound("User not found.")
            if target_user.id == request.user.id:
                return Response(
                    {"error": "A Super Admin cannot delete their own account."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # General self-delete protection
        if target_user.id == request.user.id:
            return Response(
                {"error": "You cannot delete your own account."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Protect last active company administrator
        if target_user.role == User.Role.ADMIN and target_user.is_active:
            if target_user.company:
                active_admins = User.objects.filter(
                    company=target_user.company, role=User.Role.ADMIN, is_active=True
                ).exclude(pk=target_user.pk).count()
            else:
                active_admins = User.objects.filter(
                    company__isnull=True, role=User.Role.ADMIN, is_active=True
                ).exclude(pk=target_user.pk).count()

            if active_admins == 0:
                return Response(
                    {"error": "At least one active administrator is required for this company."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        target_username = target_user.username
        target_user.delete()
        return Response(
            {"status": "success", "message": f"User '{target_username}' has been deleted successfully."},
            status=status.HTTP_200_OK,
        )


class UserToggleStatusAPIView(APIView):
    """
    POST/PATCH /api/users/<pk>/toggle-status/ - Activate or deactivate a user account.
    Enforces last active administrator protection and Super Admin self-protection.
    """
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request, pk):
        if not _can_manage_users(request.user):
            raise PermissionDenied("Only company administrators can activate or deactivate users.")

        target = get_object_or_404(User.objects.select_related("company"), pk=pk)
        _check_user_company_access(request.user, target)

        target_new_status = not target.is_active
        if "is_active" in request.data:
            target_new_status = bool(request.data.get("is_active"))

        # Super Admin self-deactivation protection
        if getattr(target, "is_super_admin", False) or target.is_superuser or target.role == User.Role.SUPER_ADMIN:
            if not (request.user.is_superuser or getattr(request.user, "is_super_admin", False)):
                raise NotFound("User not found.")
            if target.id == request.user.id and not target_new_status:
                return Response(
                    {"error": "A Super Admin cannot deactivate their own account."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        # Self-protection and Last Active Admin Protection
        if target.is_active and not target_new_status:
            # Attempting to deactivate
            if target.role == User.Role.ADMIN:
                if target.company:
                    active_admins = User.objects.filter(
                        company=target.company, role=User.Role.ADMIN, is_active=True
                    ).exclude(pk=target.pk).count()
                else:
                    active_admins = User.objects.filter(
                        company__isnull=True, role=User.Role.ADMIN, is_active=True
                    ).exclude(pk=target.pk).count()

                if active_admins == 0:
                    return Response(
                        {"error": "At least one active administrator is required for this company."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

        target.is_active = target_new_status
        target.save()

        action_word = "activated" if target.is_active else "deactivated"
        serializer = UserDetailSerializer(target, context={"request": request})
        return Response({
            "message": f"User '{target.username}' has been successfully {action_word}.",
            "user": serializer.data,
        })

    def patch(self, request, pk):
        return self.post(request, pk)


class ProfileDetailUpdateAPIView(APIView):
    """
    GET /api/profile/ - Retrieve the currently authenticated user's profile and account information.
    PATCH/PUT /api/profile/ - Update personal information (first_name, last_name, email, phone) for the current user.
    Strictly forbids role, company, or account status manipulation.
    """
    authentication_classes = [SessionAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        serializer = UserProfileSerializer(request.user, context={"request": request})
        return Response(serializer.data)

    def patch(self, request):
        # Whitelist allowed self-editable fields
        allowed_fields = {"first_name", "last_name", "email", "phone"}
        filtered_data = {k: v for k, v in request.data.items() if k in allowed_fields}

        serializer = UserProfileSerializer(
            request.user, data=filtered_data, partial=True, context={"request": request}
        )
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(
            {
                "message": "Personal information updated successfully.",
                "profile": serializer.data,
            },
            status=status.HTTP_200_OK,
        )

    def put(self, request):
        return self.patch(request)


class ProfileAvatarAPIView(APIView):
    """
    POST /api/profile/avatar/ - Upload or replace profile avatar for currently authenticated user.
    DELETE /api/profile/avatar/ - Remove profile avatar.
    """
    authentication_classes = [SessionAuthentication]
    permission_classes = [permissions.IsAuthenticated]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request):
        avatar_file = request.FILES.get("avatar")
        if not avatar_file:
            return Response({"error": "No avatar file provided."}, status=status.HTTP_400_BAD_REQUEST)

        # Max 5MB size limit
        if avatar_file.size > 5 * 1024 * 1024:
            return Response({"error": "Avatar image size exceeds maximum allowed 5MB."}, status=status.HTTP_400_BAD_REQUEST)

        # Content type check
        allowed_types = ["image/jpeg", "image/png", "image/webp", "image/svg+xml"]
        if hasattr(avatar_file, "content_type") and avatar_file.content_type not in allowed_types:
            return Response({"error": "Unsupported file format. Please upload JPG, PNG, WEBP, or SVG."}, status=status.HTTP_400_BAD_REQUEST)

        user = request.user
        # Remove old avatar file if present
        if user.avatar:
            try:
                if os.path.isfile(user.avatar.path):
                    os.remove(user.avatar.path)
            except Exception:
                pass

        user.avatar = avatar_file
        user.save(update_fields=["avatar"])

        avatar_url = request.build_absolute_uri(user.avatar.url) if user.avatar else ""
        return Response(
            {
                "message": "Avatar uploaded successfully.",
                "avatar_url": avatar_url,
            },
            status=status.HTTP_200_OK,
        )

    def delete(self, request):
        user = request.user
        if user.avatar:
            try:
                if os.path.isfile(user.avatar.path):
                    os.remove(user.avatar.path)
            except Exception:
                pass
            user.avatar = None
            user.save(update_fields=["avatar"])

        return Response(
            {
                "message": "Avatar removed successfully.",
                "avatar_url": "",
            },
            status=status.HTTP_200_OK,
        )


class ProfileChangePasswordAPIView(APIView):
    """
    POST /api/profile/change-password/ - Change password for currently authenticated user.
    Verifies current password, validates new password match, and preserves session.
    """
    authentication_classes = [SessionAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        serializer = ProfileChangePasswordSerializer(
            data=request.data, context={"user": request.user, "request": request}
        )
        serializer.is_valid(raise_exception=True)

        new_password = serializer.validated_data["new_password"]
        request.user.set_password(new_password)
        request.user.save()

        # Update session auth hash to prevent logging out the current user
        update_session_auth_hash(request, request.user)

        return Response(
            {"message": "Your password has been changed successfully."},
            status=status.HTTP_200_OK,
        )
