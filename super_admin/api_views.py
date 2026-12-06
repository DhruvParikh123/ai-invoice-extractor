import datetime
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import permissions, status

from accounts.models import User
from companies.models import Company
# pyrefly: ignore [missing-import]
from .models import Package, Subscription, ImpersonationAuditLog, PlatformAuditLog, PlatformSetting
# pyrefly: ignore [missing-import]
from .permissions import IsSuperAdminPermission
# pyrefly: ignore [missing-import]
from .serializers import (
    PackageSerializer,
    SubscriptionSerializer,
    SuperAdminCompanyListSerializer,
    SuperAdminCompanyDetailSerializer,
    SuperAdminUserListSerializer,
    PlatformSettingSerializer,
)
# pyrefly: ignore [missing-import]
from .services import (
    get_platform_metrics,
    get_platform_system_health,
    get_recent_platform_activity,
    get_company_detail_metrics,
    get_user_detail_metrics,
    is_last_active_super_admin,
    ensure_default_packages_and_subscriptions,
    get_platform_usage_metrics,
    get_background_jobs,
    retry_document_job,
    record_platform_audit,
)


class SuperAdminPlatformMetricsAPIView(APIView):
    """
    REST API endpoint returning platform-wide metrics and system health.
    Strictly protected by IsSuperAdminPermission.
    """
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def get(self, request):
        metrics = get_platform_metrics()
        health = get_platform_system_health()
        return Response({
            "status": "success",
            "metrics": metrics,
            "health": health,
        }, status=status.HTTP_200_OK)


class SuperAdminPlatformActivityAPIView(APIView):
    """
    REST API endpoint returning recent platform activity across all tenants.
    Strictly protected by IsSuperAdminPermission.
    """
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def get(self, request):
        limit = int(request.query_params.get("limit", 15))
        activity = get_recent_platform_activity(limit=limit)
        serialized_activity = []
        for item in activity:
            serialized_item = dict(item)
            if serialized_item.get("timestamp"):
                serialized_item["timestamp"] = serialized_item["timestamp"].isoformat()
            serialized_activity.append(serialized_item)

        return Response({
            "status": "success",
            "activity": serialized_activity,
        }, status=status.HTTP_200_OK)


# =========================================================================
# COMPANIES APIs
# =========================================================================

class SuperAdminCompanyListAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def get(self, request):
        ensure_default_packages_and_subscriptions()
        qs = Company.objects.annotate(
            user_count=Count("users", distinct=True),
            invoice_count=Count("invoices", distinct=True),
        ).prefetch_related("subscriptions__package").order_by("-created_at")

        search = request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(
                Q(name__icontains=search) |
                Q(legal_name__icontains=search) |
                Q(tax_id__icontains=search) |
                Q(email__icontains=search)
            )

        status_filter = request.query_params.get("status", "").strip()
        if status_filter == "active":
            qs = qs.filter(is_active=True)
        elif status_filter == "inactive":
            qs = qs.filter(is_active=False)

        package_filter = request.query_params.get("package", "").strip()
        if package_filter:
            qs = qs.filter(subscriptions__package__slug=package_filter)

        serializer = SuperAdminCompanyListSerializer(qs, many=True)
        return Response({"status": "success", "results": serializer.data}, status=status.HTTP_200_OK)

    def post(self, request):
        """Create a new company at platform level."""
        data = request.data
        name = data.get("name", "").strip()
        if not name:
            return Response({"error": "Company name is required."}, status=status.HTTP_400_BAD_REQUEST)

        email = data.get("email", "").strip()
        if email:
            from django.core.validators import validate_email
            from django.core.exceptions import ValidationError
            try:
                validate_email(email)
            except ValidationError:
                return Response({"error": "Please enter a valid email address (e.g. info@company.com)."}, status=status.HTTP_400_BAD_REQUEST)

        website = data.get("website", "").strip()
        if website and not website.startswith(("http://", "https://")):
            website = f"https://{website}"

        company = Company.objects.create(
            name=name,
            legal_name=data.get("legal_name", "").strip(),
            tax_id=data.get("tax_id", "").strip(),
            email=email,
            phone=data.get("phone", "").strip(),
            website=website,
            address_line1=data.get("address_line1", "").strip(),
            city=data.get("city", "").strip(),
            state=data.get("state", "").strip(),
            country=data.get("country", "United States").strip(),
            default_currency=(data.get("default_currency") or PlatformSetting.get_settings().default_currency or "USD").strip().upper(),
            is_active=bool(data.get("is_active", True)),
        )

        # Assign default trial package
        default_pkg = Package.objects.filter(is_default_trial=True).first() or Package.objects.first()
        if default_pkg:
            today = datetime.date.today()
            Subscription.objects.create(
                company=company,
                package=default_pkg,
                status=Subscription.Status.TRIAL,
                start_date=today,
                end_date=today + datetime.timedelta(days=30),
                auto_renew=True,
                notes="Initial onboarding trial.",
            )

        record_platform_audit(
            actor=request.user,
            action=PlatformAuditLog.Action.COMPANY_CREATED,
            target_type="Company",
            target_id=company.id,
            target_repr=company.name,
            company=company,
            status="SUCCESS",
            details={"name": company.name, "email": company.email},
            request=request,
        )

        return Response({
            "status": "success",
            "message": f"Company '{company.name}' created successfully.",
            "company_id": company.id,
        }, status=status.HTTP_201_CREATED)


class SuperAdminCompanyDetailAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def get(self, request, pk):
        company = get_object_or_404(Company, pk=pk)
        serializer = SuperAdminCompanyDetailSerializer(company)
        return Response({"status": "success", "company": serializer.data}, status=status.HTTP_200_OK)

    def patch(self, request, pk):
        company = get_object_or_404(Company, pk=pk)
        data = request.data

        fields = [
            "name", "legal_name", "tax_id", "email", "phone", "website",
            "address_line1", "address_line2", "city", "state", "postal_code",
            "country", "default_currency", "is_active"
        ]
        for field in fields:
            if field in data:
                val = data[field]
                if field == "is_active":
                    val = bool(val)
                elif isinstance(val, str):
                    val = val.strip()
                setattr(company, field, val)

        company.save()
        return Response({
            "status": "success",
            "message": f"Company '{company.name}' updated successfully.",
            "company": SuperAdminCompanyDetailSerializer(company).data,
        }, status=status.HTTP_200_OK)


class SuperAdminCompanyToggleStatusAPIView(APIView):
    """
    Activates or deactivates a company without deleting data.
    """
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def post(self, request, pk):
        company = get_object_or_404(Company, pk=pk)
        new_status = not company.is_active
        company.is_active = new_status
        company.save()

        action_word = "activated" if new_status else "deactivated"
        record_platform_audit(
            actor=request.user,
            action=PlatformAuditLog.Action.COMPANY_STATUS_TOGGLED,
            target_type="Company",
            target_id=company.id,
            target_repr=company.name,
            company=company,
            status="SUCCESS",
            details={"is_active": new_status, "action": action_word},
            request=request,
        )

        return Response({
            "status": "success",
            "message": f"Company '{company.name}' has been {action_word}.",
            "is_active": company.is_active,
        }, status=status.HTTP_200_OK)


# =========================================================================
# USERS APIs
# =========================================================================

class SuperAdminUserListAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def get(self, request):
        qs = User.objects.select_related("company").order_by("-date_joined")

        search = request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(
                Q(username__icontains=search) |
                Q(email__icontains=search) |
                Q(first_name__icontains=search) |
                Q(last_name__icontains=search)
            )

        role_filter = request.query_params.get("role", "").strip()
        if role_filter:
            qs = qs.filter(role=role_filter)

        status_filter = request.query_params.get("status", "").strip()
        if status_filter == "active":
            qs = qs.filter(is_active=True)
        elif status_filter == "inactive":
            qs = qs.filter(is_active=False)

        company_filter = request.query_params.get("company", "").strip()
        if company_filter.isdigit():
            qs = qs.filter(company_id=int(company_filter))

        serializer = SuperAdminUserListSerializer(qs, many=True)
        return Response({"status": "success", "results": serializer.data}, status=status.HTTP_200_OK)

    def post(self, request):
        """Create a platform or company user."""
        data = request.data
        username = data.get("username", "").strip()
        password = data.get("password", "").strip()
        email = data.get("email", "").strip()
        role = data.get("role", User.Role.ACCOUNTANT)

        if not username or not password:
            return Response({"error": "Username and password are required."}, status=status.HTTP_400_BAD_REQUEST)

        if User.objects.filter(username=username).exists():
            return Response({"error": f"Username '{username}' already exists."}, status=status.HTTP_400_BAD_REQUEST)

        company_id = data.get("company")
        company = None
        if company_id:
            company = get_object_or_404(Company, pk=company_id)

        user = User.objects.create_user(
            username=username,
            email=email,
            password=password,
            first_name=data.get("first_name", "").strip(),
            last_name=data.get("last_name", "").strip(),
            role=role,
            company=company,
            is_active=bool(data.get("is_active", True)),
        )

        record_platform_audit(
            actor=request.user,
            action=PlatformAuditLog.Action.USER_CREATED,
            target_type="User",
            target_id=user.id,
            target_repr=f"{user.username} ({user.email})",
            company=user.company,
            status="SUCCESS",
            details={"role": user.role, "email": user.email},
            request=request,
        )

        return Response({
            "status": "success",
            "message": f"User '{user.username}' created successfully.",
            "user_id": user.id,
        }, status=status.HTTP_201_CREATED)


class SuperAdminUserDetailAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def get(self, request, pk):
        user = get_object_or_404(User.objects.select_related("company"), pk=pk)
        stats = get_user_detail_metrics(user.id)
        serializer = SuperAdminUserListSerializer(user)
        return Response({
            "status": "success",
            "user": serializer.data,
            "stats": {
                "invoices_created": stats.get("invoices_created", 0),
                "invoices_reviewed": stats.get("invoices_reviewed", 0),
                "documents_uploaded": stats.get("documents_uploaded", 0),
                "total_actions": stats.get("total_actions", 0),
                "is_last_super_admin": stats.get("is_last_super_admin", False),
            }
        }, status=status.HTTP_200_OK)

    def patch(self, request, pk):
        user = get_object_or_404(User, pk=pk)
        data = request.data

        # Guard: Super Admin cannot deactivate itself
        if user.id == request.user.id and "is_active" in data and not data["is_active"]:
            return Response({
                "error": "You cannot deactivate your own Super Admin account."
            }, status=status.HTTP_400_BAD_REQUEST)

        # Guard: Check demoting or deactivating the last Super Admin
        if is_last_active_super_admin(user):
            if "is_active" in data and not data["is_active"]:
                return Response({
                    "error": "Cannot deactivate the last active Super Admin. Create another Super Admin first."
                }, status=status.HTTP_400_BAD_REQUEST)
            if "role" in data and data["role"] != User.Role.SUPER_ADMIN:
                return Response({
                    "error": "Cannot demote the last active Super Admin. Promote another Super Admin first."
                }, status=status.HTTP_400_BAD_REQUEST)

        if "first_name" in data:
            user.first_name = data["first_name"].strip()
        if "last_name" in data:
            user.last_name = data["last_name"].strip()
        if "email" in data:
            user.email = data["email"].strip()
        if "phone" in data:
            user.phone = data["phone"].strip()
        if "role" in data and data["role"] in User.Role.values:
            user.role = data["role"]
        if "is_active" in data:
            user.is_active = bool(data["is_active"])

        if "company" in data:
            comp_id = data["company"]
            if comp_id:
                user.company = get_object_or_404(Company, pk=comp_id)
            else:
                user.company = None

        if "password" in data and data["password"].strip():
            user.set_password(data["password"].strip())

        user.save()
        return Response({
            "status": "success",
            "message": f"User '{user.username}' updated successfully.",
            "user": SuperAdminUserListSerializer(user).data,
        }, status=status.HTTP_200_OK)

    def delete(self, request, pk):
        user = get_object_or_404(User, pk=pk)

        # Guard: Super Admin cannot delete itself
        if user.id == request.user.id:
            return Response({
                "error": "A Super Admin cannot delete their own account."
            }, status=status.HTTP_400_BAD_REQUEST)

        # Guard: Cannot delete the last active Super Admin
        if is_last_active_super_admin(user):
            return Response({
                "error": "Cannot delete the last active Super Admin account."
            }, status=status.HTTP_400_BAD_REQUEST)

        username = user.username
        user_company = user.company
        user.delete()

        record_platform_audit(
            actor=request.user,
            action=PlatformAuditLog.Action.ADMIN_ACTION,
            target_type="User",
            target_id=str(pk),
            target_repr=f"{username} (Deleted)",
            company=user_company,
            status="SUCCESS",
            details={"action": "delete_user", "username": username},
            request=request,
        )

        return Response({
            "status": "success",
            "message": f"User '{username}' has been deleted successfully.",
        }, status=status.HTTP_200_OK)


class SuperAdminUserToggleStatusAPIView(APIView):
    """
    Activates or deactivates a user account.
    Prevents deactivating self and the last Super Admin.
    """
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def post(self, request, pk):
        user = get_object_or_404(User, pk=pk)

        # Guard: Super Admin cannot deactivate itself
        if user.id == request.user.id and user.is_active:
            return Response({
                "error": "You cannot deactivate your own Super Admin account."
            }, status=status.HTTP_400_BAD_REQUEST)

        if user.is_active and is_last_active_super_admin(user):
            return Response({
                "error": "Cannot deactivate the last active Super Admin account."
            }, status=status.HTTP_400_BAD_REQUEST)

        new_status = not user.is_active
        user.is_active = new_status
        user.save()

        action_word = "activated" if new_status else "deactivated"
        record_platform_audit(
            actor=request.user,
            action=PlatformAuditLog.Action.USER_STATUS_TOGGLED,
            target_type="User",
            target_id=user.id,
            target_repr=f"{user.username} ({user.email})",
            company=user.company,
            status="SUCCESS",
            details={"is_active": new_status, "action": action_word},
            request=request,
        )

        return Response({
            "status": "success",
            "message": f"User '{user.username}' has been {action_word}.",
            "is_active": user.is_active,
        }, status=status.HTTP_200_OK)


# =========================================================================
# SUBSCRIPTIONS & PACKAGES APIs
# =========================================================================

class SuperAdminSubscriptionListAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def get(self, request):
        ensure_default_packages_and_subscriptions()
        qs = Subscription.objects.select_related("company", "package").order_by("-created_at")

        status_filter = request.query_params.get("status", "").strip().upper()
        if status_filter:
            qs = qs.filter(status=status_filter)

        package_filter = request.query_params.get("package", "").strip()
        if package_filter:
            qs = qs.filter(package__slug=package_filter)

        search = request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(company__name__icontains=search)

        serializer = SubscriptionSerializer(qs, many=True)
        return Response({"status": "success", "results": serializer.data}, status=status.HTTP_200_OK)

    def post(self, request):
        """Assign or create a new subscription for a company."""
        data = request.data
        company_id = data.get("company")
        package_id = data.get("package")

        company = get_object_or_404(Company, pk=company_id)
        package = get_object_or_404(Package, pk=package_id)

        # Parse dates
        start_date = data.get("start_date") or datetime.date.today()
        if isinstance(start_date, str):
            start_date = datetime.date.fromisoformat(start_date)

        end_date = data.get("end_date") or (datetime.date.today() + datetime.timedelta(days=365))
        if isinstance(end_date, str):
            end_date = datetime.date.fromisoformat(end_date)

        sub_status = data.get("status", Subscription.Status.ACTIVE)

        # Mark prior subscriptions as expired or historical
        Subscription.objects.filter(company=company, status__in=[Subscription.Status.ACTIVE, Subscription.Status.TRIAL]).update(
            status=Subscription.Status.EXPIRED
        )

        sub = Subscription.objects.create(
            company=company,
            package=package,
            status=sub_status,
            start_date=start_date,
            end_date=end_date,
            auto_renew=bool(data.get("auto_renew", True)),
            notes=data.get("notes", "").strip(),
        )

        return Response({
            "status": "success",
            "message": f"Assigned '{package.name}' to '{company.name}'.",
            "subscription": SubscriptionSerializer(sub).data,
        }, status=status.HTTP_201_CREATED)


class SuperAdminSubscriptionDetailAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def get(self, request, pk):
        sub = get_object_or_404(Subscription.objects.select_related("company", "package"), pk=pk)
        return Response({"status": "success", "subscription": SubscriptionSerializer(sub).data}, status=status.HTTP_200_OK)

    def patch(self, request, pk):
        sub = get_object_or_404(Subscription, pk=pk)
        data = request.data

        if "package" in data:
            sub.package = get_object_or_404(Package, pk=data["package"])
        if "status" in data and data["status"] in Subscription.Status.values:
            sub.status = data["status"]
        if "start_date" in data:
            sub.start_date = data["start_date"]
        if "end_date" in data:
            sub.end_date = data["end_date"]
        if "auto_renew" in data:
            sub.auto_renew = bool(data["auto_renew"])
        if "notes" in data:
            sub.notes = data["notes"].strip()

        sub.save()
        return Response({
            "status": "success",
            "message": "Subscription updated successfully.",
            "subscription": SubscriptionSerializer(sub).data,
        }, status=status.HTTP_200_OK)


class SuperAdminPackageListAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def get(self, request):
        ensure_default_packages_and_subscriptions()
        qs = Package.objects.all().order_by("price_monthly")
        serializer = PackageSerializer(qs, many=True)
        return Response({"status": "success", "results": serializer.data}, status=status.HTTP_200_OK)

    def post(self, request):
        """Create a new SaaS package."""
        serializer = PackageSerializer(data=request.data)
        if serializer.is_valid():
            pkg = serializer.save()
            return Response({
                "status": "success",
                "message": f"Package '{pkg.name}' created.",
                "package": PackageSerializer(pkg).data,
            }, status=status.HTTP_201_CREATED)
        return Response({"error": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)


class SuperAdminPackageDetailAPIView(APIView):
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def get(self, request, pk):
        pkg = get_object_or_404(Package, pk=pk)
        return Response({"status": "success", "package": PackageSerializer(pkg).data}, status=status.HTTP_200_OK)

    def patch(self, request, pk):
        pkg = get_object_or_404(Package, pk=pk)
        serializer = PackageSerializer(pkg, data=request.data, partial=True)
        if serializer.is_valid():
            updated = serializer.save()
            return Response({
                "status": "success",
                "message": f"Package '{updated.name}' updated.",
                "package": PackageSerializer(updated).data,
            }, status=status.HTTP_200_OK)
        return Response({"error": serializer.errors}, status=status.HTTP_400_BAD_REQUEST)


def get_client_ip(request):
    """Extract client IP from request headers or remote address."""
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        return x_forwarded_for.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "")


class SuperAdminCompanyAdminCheckAPIView(APIView):
    """
    Checks whether a specific company has an active Administrator.
    Requirement 5:
    IF company has an active Admin:
        -> allow Super Admin to impersonate/enter that Admin's company context
    ELSE:
        -> show "This company does not have an active administrator."
        -> provide "Create Company Admin"
    """
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def get(self, request, company_id):
        company = get_object_or_404(Company, id=company_id)
        admin = User.objects.filter(
            company=company,
            role=User.Role.ADMIN,
            is_active=True,
        ).first()

        if admin:
            return Response({
                "status": "success",
                "has_admin": True,
                "company": {
                    "id": company.id,
                    "name": company.name,
                    "legal_name": company.legal_name,
                },
                "admin": {
                    "id": admin.id,
                    "username": admin.username,
                    "first_name": admin.first_name,
                    "last_name": admin.last_name,
                    "full_name": admin.get_full_name() or admin.username,
                    "email": admin.email,
                    "phone": admin.phone,
                    "is_active": admin.is_active,
                },
            }, status=status.HTTP_200_OK)
        else:
            return Response({
                "status": "success",
                "has_admin": False,
                "company": {
                    "id": company.id,
                    "name": company.name,
                    "legal_name": company.legal_name,
                },
                "admin": None,
                "message": "This company currently has no active administrator.",
            }, status=status.HTTP_200_OK)


class SuperAdminImpersonateStartView(APIView):
    """
    Starts an impersonation session for a company.
    Strictly restricted to Super Admins.
    Prevents nested impersonation.
    Does NOT alter Super Admin's DB identity, company, or role.
    """
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def post(self, request):
        # Requirement 10: Prevent nested impersonation
        if request.session.get("is_impersonating"):
            return Response(
                {"error": "An impersonation session is already active. Please return to Super Admin first."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        company_id = request.data.get("company_id") or request.POST.get("company_id")
        if not company_id:
            return Response({"error": "Company ID is required."}, status=status.HTTP_400_BAD_REQUEST)

        company = get_object_or_404(Company, id=company_id)

        # Requirement 5 & 6: Check active Admin
        admin = User.objects.filter(
            company=company,
            role=User.Role.ADMIN,
            is_active=True,
        ).first()

        if not admin:
            return Response({
                "error": "This company does not have an active administrator. Please create a Company Admin first.",
                "has_admin": False,
            }, status=status.HTTP_400_BAD_REQUEST)

        # Start impersonation in session
        request.session["is_impersonating"] = True
        request.session["impersonated_user_id"] = admin.id
        request.session["impersonated_company_id"] = company.id
        request.session["original_user_id"] = request.user.id
        request.session["impersonation_start"] = datetime.datetime.now().isoformat()
        request.session.modified = True

        # Requirement 17: Audit Logging
        ImpersonationAuditLog.objects.create(
            super_admin=request.user,
            target_company=company,
            target_user=admin,
            action=ImpersonationAuditLog.Action.STARTED,
            ip_address=get_client_ip(request),
            user_agent=request.META.get("HTTP_USER_AGENT", ""),
            notes=f"Super Admin {request.user.username} entered context of {admin.username} @ {company.name}",
        )
        record_platform_audit(
            actor=request.user,
            action=PlatformAuditLog.Action.IMPERSONATION_STARTED,
            target_type="User",
            target_id=admin.id,
            target_repr=f"{admin.username} ({admin.email})",
            company=company,
            status="SUCCESS",
            details={"company_name": company.name, "target_role": admin.role},
            request=request,
        )

        # Standard form POST support
        if request.content_type != "application/json" and not request.headers.get("x-requested-with") == "XMLHttpRequest":
            return redirect("dashboard")

        return Response({
            "status": "success",
            "message": f"Entering {company.name} as {admin.get_full_name() or admin.username}.",
            "redirect_url": "/dashboard/",
        }, status=status.HTTP_200_OK)


class SuperAdminCreateCompanyAdminAPIView(APIView):
    """
    Creates a new Company Administrator for a specific company.
    Strictly enforces:
    - role = ADMIN
    - company = selected_company
    - Super Admin cannot assign SUPER_ADMIN role.
    - Prevents duplicate active admin creation.
    - Audit logs the creation event.
    """
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def post(self, request, company_id):
        company = get_object_or_404(Company, id=company_id)

        # Requirement 14: Check existing active admin
        existing_admin = User.objects.filter(
            company=company,
            role=User.Role.ADMIN,
            is_active=True,
        ).first()

        if existing_admin:
            return Response({
                "error": "This company already has an active administrator.",
                "existing_admin": {
                    "id": existing_admin.id,
                    "name": existing_admin.get_full_name() or existing_admin.username,
                    "email": existing_admin.email,
                },
            }, status=status.HTTP_400_BAD_REQUEST)

        first_name = str(request.data.get("first_name", "")).strip()
        last_name = str(request.data.get("last_name", "")).strip()
        email = str(request.data.get("email", "")).strip().lower()
        phone = str(request.data.get("phone", "")).strip()
        password = str(request.data.get("password", ""))
        confirm_password = str(request.data.get("confirm_password", ""))

        if not email:
            return Response({"error": "Email address is required."}, status=status.HTTP_400_BAD_REQUEST)
        if not password:
            return Response({"error": "Password is required."}, status=status.HTTP_400_BAD_REQUEST)
        if len(password) < 6:
            return Response({"error": "Password must be at least 6 characters."}, status=status.HTTP_400_BAD_REQUEST)
        if password != confirm_password:
            return Response({"error": "Passwords do not match."}, status=status.HTTP_400_BAD_REQUEST)

        # Generate unique username
        req_username = str(request.data.get("username", "")).strip()
        if req_username:
            if User.objects.filter(username__iexact=req_username).exists():
                return Response({"error": f"Username '{req_username}' is already taken."}, status=status.HTTP_400_BAD_REQUEST)
            username = req_username
        else:
            base_username = email.split("@")[0].strip() or "admin"
            username = base_username
            counter = 1
            while User.objects.filter(username__iexact=username).exists():
                username = f"{base_username}{counter}"
                counter += 1

        if User.objects.filter(email__iexact=email).exists():
            return Response({"error": f"A user with email '{email}' already exists."}, status=status.HTTP_400_BAD_REQUEST)

        # Requirement 12 & 13: Strictly force role=ADMIN and company=selected_company
        new_admin = User(
            username=username,
            email=email,
            first_name=first_name,
            last_name=last_name,
            phone=phone,
            role=User.Role.ADMIN,
            company=company,
            is_active=True,
        )
        new_admin.set_password(password)
        new_admin.save()

        # Requirement 17: Audit log
        ImpersonationAuditLog.objects.create(
            super_admin=request.user,
            target_company=company,
            target_user=new_admin,
            action=ImpersonationAuditLog.Action.ADMIN_CREATED,
            ip_address=get_client_ip(request),
            user_agent=request.META.get("HTTP_USER_AGENT", ""),
            notes=f"Super Admin created Company Admin '{new_admin.username}' for {company.name}",
        )
        record_platform_audit(
            action=PlatformAuditLog.Action.COMPANY_ADMIN_CREATED,
            target_type="User",
            target_id=new_admin.id,
            target_repr=f"{new_admin.get_full_name() or new_admin.username} ({new_admin.email})",
            company=company,
            details={"email": new_admin.email, "role": new_admin.role},
            request=request,
        )

        return Response({
            "status": "success",
            "message": f"Company Administrator created successfully for {company.name}.",
            "admin": {
                "id": new_admin.id,
                "username": new_admin.username,
                "full_name": new_admin.get_full_name() or new_admin.username,
                "email": new_admin.email,
                "phone": new_admin.phone,
            },
        }, status=status.HTTP_201_CREATED)


# =========================================================================
# MONITORING REST APIS (STEP 14)
# =========================================================================

class SuperAdminUsageMetricsAPIView(APIView):
    """
    Returns platform-wide usage metrics and trends across all companies.
    Supports filters: period (today, 7d, 30d, this_month, custom), start_date, end_date.
    """
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def get(self, request):
        period = request.query_params.get("period", "30d")
        start_date = request.query_params.get("start_date")
        end_date = request.query_params.get("end_date")

        data = get_platform_usage_metrics(
            date_range_preset=period,
            start_date_str=start_date,
            end_date_str=end_date,
        )
        return Response({"status": "success", "usage": data}, status=status.HTTP_200_OK)


class SuperAdminSystemHealthAPIView(APIView):
    """
    Executes safe operational checks across all 8 platform subsystems.
    Does not leak credentials or internal secrets.
    """
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def get(self, request):
        health = get_platform_system_health()
        return Response({"status": "success", "health": health}, status=status.HTTP_200_OK)


class SuperAdminBackgroundJobsAPIView(APIView):
    """
    Returns background processing tasks from Celery and document processing pipeline.
    """
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def get(self, request):
        status_filter = request.query_params.get("status")
        search_query = request.query_params.get("search")

        jobs = get_background_jobs(status_filter=status_filter, search_query=search_query)
        return Response({"status": "success", "results": jobs, "count": len(jobs)}, status=status.HTTP_200_OK)


class SuperAdminJobRetryAPIView(APIView):
    """
    Triggers a safe retry for a failed or stalled document processing task.
    """
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def post(self, request, document_id):
        result = retry_document_job(document_id, request=request)
        if result.get("success"):
            return Response(result, status=status.HTTP_200_OK)
        return Response(result, status=status.HTTP_400_BAD_REQUEST)


class SuperAdminAuditLogListAPIView(APIView):
    """
    Lists platform-wide audit events with filtering by action, status, company, date.
    """
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def get(self, request):
        qs = PlatformAuditLog.objects.select_related("actor", "company").order_by("-timestamp")
        search = request.query_params.get("search", "").strip()
        if search:
            qs = qs.filter(
                Q(target_repr__icontains=search)
                | Q(actor_name__icontains=search)
                | Q(company_name__icontains=search)
            )
        action = request.query_params.get("action")
        if action:
            qs = qs.filter(action=action)
        comp_id = request.query_params.get("company")
        if comp_id and comp_id.isdigit():
            qs = qs.filter(company_id=int(comp_id))

        results = []
        for log in qs[:100]:
            results.append({
                "id": log.id,
                "timestamp": log.timestamp.strftime("%Y-%m-%d %H:%M:%S"),
                "actor_name": log.actor_name or (log.actor.username if log.actor else "System"),
                "actor_email": log.actor_email or (log.actor.email if log.actor else ""),
                "action": log.action,
                "action_display": log.get_action_display(),
                "target_type": log.target_type,
                "target_repr": log.target_repr,
                "company_name": log.company_name or (log.company.name if log.company else "—"),
                "status": log.status,
                "ip_address": log.ip_address,
                "details": log.details,
            })
        return Response({"status": "success", "results": results, "count": len(results)}, status=status.HTTP_200_OK)


class SuperAdminAuditLogDetailAPIView(APIView):
    """
    Returns detailed information for a single platform audit entry.
    """
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def get(self, request, pk):
        log = get_object_or_404(PlatformAuditLog.objects.select_related("actor", "company"), pk=pk)

        # Mask sensitive keys if present in details payload
        def mask_payload(data):
            if isinstance(data, dict):
                return {
                    k: ("********" if any(s in k.lower() for s in ["password", "token", "secret", "key", "auth"]) else mask_payload(v))
                    for k, v in data.items()
                }
            elif isinstance(data, list):
                return [mask_payload(item) for item in data]
            return data

        safe_details = mask_payload(log.details or {})

        return Response({
            "status": "success",
            "audit_log": {
                "id": log.id,
                "timestamp": log.timestamp.strftime("%Y-%m-%d %H:%M:%S UTC"),
                "actor_name": log.actor_name or (log.actor.username if log.actor else "System"),
                "actor_email": log.actor_email or (log.actor.email if log.actor else ""),
                "action": log.action,
                "action_display": log.get_action_display(),
                "target_type": log.target_type,
                "target_id": log.target_id,
                "target_repr": log.target_repr,
                "company_id": log.company_id,
                "company_name": log.company_name or (log.company.name if log.company else "Platform"),
                "status": log.status,
                "ip_address": log.ip_address,
                "user_agent": log.user_agent,
                "details": safe_details,
            }
        }, status=status.HTTP_200_OK)


class SuperAdminPlatformSettingsAPIView(APIView):
    """
    REST API endpoint for reading and updating Platform Settings.
    Strictly protected by IsSuperAdminPermission.
    Records updates in PlatformAuditLog.
    """
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def get(self, request):
        settings_obj = PlatformSetting.get_settings()
        serializer = PlatformSettingSerializer(settings_obj)
        return Response({
            "status": "success",
            "settings": serializer.data,
        }, status=status.HTTP_200_OK)

    def post(self, request):
        return self.put(request)

    def put(self, request):
        settings_obj = PlatformSetting.get_settings()
        serializer = PlatformSettingSerializer(settings_obj, data=request.data, partial=True)
        if not serializer.is_valid():
            return Response({
                "status": "error",
                "message": "Validation failed for submitted platform settings.",
                "errors": serializer.errors,
            }, status=status.HTTP_400_BAD_REQUEST)

        # Track changes for audit logging
        changed_fields = []
        old_data = {f: getattr(settings_obj, f) for f in serializer.validated_data.keys()}

        updated_obj = serializer.save()
        if "default_currency" in serializer.validated_data and updated_obj.default_currency:
            from companies.models import Company
            Company.objects.all().update(default_currency=updated_obj.default_currency)

        for field, old_val in old_data.items():
            new_val = getattr(updated_obj, field)
            if old_val != new_val:
                # Mask password field in audit log
                if "password" in field.lower() or "secret" in field.lower():
                    changed_fields.append({"field": field, "old": "••••••••", "new": "••••••••"})
                else:
                    changed_fields.append({"field": field, "old": str(old_val), "new": str(new_val)})

        category = request.data.get("category", "General")

        if changed_fields:
            record_platform_audit(
                actor=request.user,
                action=PlatformAuditLog.Action.SETTINGS_UPDATED,
                target_type="PlatformSetting",
                target_id=str(updated_obj.id),
                target_repr=f"Platform Settings ({category})",
                status=PlatformAuditLog.Status.SUCCESS,
                details={
                    "category": category,
                    "changed_fields_count": len(changed_fields),
                    "changes": changed_fields[:15],
                },
                request=request,
            )

        return Response({
            "status": "success",
            "message": "Platform settings updated successfully.",
            "settings": PlatformSettingSerializer(updated_obj).data,
            "changed_count": len(changed_fields),
        }, status=status.HTTP_200_OK)


class SuperAdminTestEmailConnectionAPIView(APIView):
    """
    Super Admin endpoint to safely verify outbound email server connectivity.
    Validates host, port, TLS handshake, and authentication if credentials provided.
    Never exposes passwords or sensitive keys in responses or logs.
    """
    permission_classes = [permissions.IsAuthenticated, IsSuperAdminPermission]

    def post(self, request):
        import smtplib
        import socket
        import os

        settings_obj = PlatformSetting.get_settings()

        backend_type = request.data.get("email_backend_type", settings_obj.email_backend_type)
        if backend_type in ["CONSOLE", "IN_MEMORY"]:
            return Response({
                "status": "success",
                "message": f"Active backend is '{backend_type}'. Outbound notifications are routed to console/memory for safe local operations.",
                "details": {
                    "backend": backend_type,
                    "connected": True,
                }
            }, status=status.HTTP_200_OK)

        if "smtp_host" in request.data:
            host = (request.data.get("smtp_host") or "").strip()
        else:
            host = (settings_obj.smtp_host or "").strip()
        try:
            port = int(request.data.get("smtp_port") or settings_obj.smtp_port or 587)
        except (ValueError, TypeError):
            port = 587

        use_tls = str(request.data.get("smtp_use_tls", settings_obj.smtp_use_tls)).lower() in ("true", "1", "yes")
        use_ssl = str(request.data.get("smtp_use_ssl", settings_obj.smtp_use_ssl)).lower() in ("true", "1", "yes")
        username = (request.data.get("smtp_username") or settings_obj.smtp_username or "").strip()

        submitted_pw = request.data.get("smtp_password")
        if submitted_pw and submitted_pw != "••••••••":
            password = submitted_pw
        else:
            password = settings_obj.smtp_password or os.environ.get("EMAIL_HOST_PASSWORD", "")

        if not host:
            return Response({
                "status": "error",
                "message": "SMTP Host is required to test email connectivity.",
            }, status=status.HTTP_400_BAD_REQUEST)

        # Attempt safe socket / SMTP probe with timeout
        try:
            if use_ssl:
                server = smtplib.SMTP_SSL(host, port, timeout=6.0)
            else:
                server = smtplib.SMTP(host, port, timeout=6.0)

            server.ehlo()
            if use_tls and not use_ssl:
                if server.has_extn("starttls"):
                    server.starttls()
                    server.ehlo()
                else:
                    return Response({
                        "status": "warning",
                        "message": f"Connected to {host}:{port}, but server did not advertise STARTTLS support.",
                    }, status=status.HTTP_200_OK)

            if username and password:
                server.login(username, password)

            server.noop()
            server.quit()

            return Response({
                "status": "success",
                "message": f"Successfully connected and verified SMTP server at {host}:{port}.",
                "details": {
                    "host": host,
                    "port": port,
                    "tls": use_tls,
                    "ssl": use_ssl,
                    "authenticated": bool(username and password),
                }
            }, status=status.HTTP_200_OK)

        except (socket.timeout, TimeoutError):
            return Response({
                "status": "error",
                "message": f"Connection timed out while reaching {host}:{port}. Verify host and firewall.",
            }, status=status.HTTP_200_OK)
        except smtplib.SMTPAuthenticationError:
            return Response({
                "status": "error",
                "message": "SMTP Authentication failed. Verify username and password / app password.",
            }, status=status.HTTP_200_OK)
        except Exception as exc:
            err_msg = str(exc)
            if password and password in err_msg:
                err_msg = err_msg.replace(password, "••••••••")
            return Response({
                "status": "error",
                "message": f"Unable to connect to SMTP server: {err_msg}",
            }, status=status.HTTP_200_OK)

