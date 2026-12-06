from rest_framework import serializers
from django.utils import timezone
from django.db.models import Q
from accounts.models import User
from companies.models import Company
from invoices.models import Invoice, InvoiceReviewHistory

ROLE_DESCRIPTIONS = {
    User.Role.SUPER_ADMIN: "Platform-level administrator with full access across all companies and platform operations.",
    User.Role.ADMIN: "Full company administration.",
    User.Role.FINANCE_MANAGER: "Reviews invoices, approvals, payments, and financial activity.",
    User.Role.ACCOUNTANT: "Manages invoices, documents, and accounting operations.",
    User.Role.AUDITOR: "Read-only access to financial records and audit information.",
    User.Role.VIEWER: "Basic read-only access.",
}


class UserListSerializer(serializers.ModelSerializer):
    """
    Serializer for listing users with role details, company name, and avatar.
    Does NOT expose passwords or sensitive technical attributes.
    """
    full_name = serializers.SerializerMethodField()
    role_display = serializers.SerializerMethodField()
    role_description = serializers.SerializerMethodField()
    company_name = serializers.SerializerMethodField()
    avatar_url = serializers.SerializerMethodField()
    last_login_formatted = serializers.SerializerMethodField()
    date_joined_formatted = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "first_name",
            "last_name",
            "full_name",
            "email",
            "phone",
            "role",
            "role_display",
            "role_description",
            "company",
            "company_name",
            "is_active",
            "last_login",
            "last_login_formatted",
            "date_joined",
            "date_joined_formatted",
            "avatar_url",
        ]
        read_only_fields = fields

    def get_full_name(self, obj) -> str:
        name = obj.get_full_name().strip()
        return name if name else obj.username

    def get_role_display(self, obj) -> str:
        return obj.get_role_display()

    def get_role_description(self, obj) -> str:
        return ROLE_DESCRIPTIONS.get(obj.role, "")

    def get_company_name(self, obj) -> str:
        if obj.company:
            return obj.company.name
        return "System Admin / Global" if obj.is_superuser else "Unassigned"

    def get_avatar_url(self, obj) -> str:
        if obj.avatar and hasattr(obj.avatar, "url"):
            request = self.context.get("request")
            if request:
                return request.build_absolute_uri(obj.avatar.url)
            return obj.avatar.url
        return ""

    def get_last_login_formatted(self, obj) -> str:
        if not obj.last_login:
            return "Never"
        return obj.last_login.strftime("%b %d, %Y %I:%M %p")

    def get_date_joined_formatted(self, obj) -> str:
        if not obj.date_joined:
            return ""
        return obj.date_joined.strftime("%b %d, %Y")


class UserDetailSerializer(UserListSerializer):
    """
    Extended user serializer including activity telemetry and permission checks.
    """
    invoices_created_count = serializers.SerializerMethodField()
    invoices_reviewed_count = serializers.SerializerMethodField()
    total_activity_count = serializers.SerializerMethodField()
    is_last_admin = serializers.SerializerMethodField()

    class Meta(UserListSerializer.Meta):
        fields = UserListSerializer.Meta.fields + [
            "invoices_created_count",
            "invoices_reviewed_count",
            "total_activity_count",
            "is_last_admin",
        ]

    def get_invoices_created_count(self, obj) -> int:
        return Invoice.objects.filter(created_by=obj).count()

    def get_invoices_reviewed_count(self, obj) -> int:
        return InvoiceReviewHistory.objects.filter(reviewed_by=obj).count()

    def get_total_activity_count(self, obj) -> int:
        return self.get_invoices_created_count(obj) + self.get_invoices_reviewed_count(obj)

    def get_is_last_admin(self, obj) -> bool:
        if obj.role != User.Role.ADMIN or not obj.is_active:
            return False
        if obj.company:
            active_admins = User.objects.filter(
                company=obj.company, role=User.Role.ADMIN, is_active=True
            ).count()
        else:
            active_admins = User.objects.filter(
                company__isnull=True, role=User.Role.ADMIN, is_active=True
            ).count()
        return active_admins <= 1


class UserCreateSerializer(serializers.ModelSerializer):
    """
    Serializer for creating a new user with secure password handling.
    Enforces password hashing and validates uniqueness.
    Never exposes raw password in responses.
    """
    password = serializers.CharField(
        write_only=True,
        required=True,
        min_length=6,
        style={"input_type": "password"},
        help_text="Password must meet platform security policy requirements.",
    )

    def validate_password(self, value):
        from super_admin.models import PlatformSetting
        try:
            s = PlatformSetting.get_settings()
            require_strong = s.require_strong_passwords
        except Exception:
            require_strong = False

        if require_strong:
            if len(value) < 8:
                raise serializers.ValidationError("Password must be at least 8 characters long as required by platform security policy.")
            import re
            if not re.search(r"[A-Za-z]", value) or not re.search(r"\d", value):
                raise serializers.ValidationError("Password must contain both letters and numbers as required by platform security policy.")
        elif len(value) < 6:
            raise serializers.ValidationError("Password must be at least 6 characters.")
        return value

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "first_name",
            "last_name",
            "email",
            "phone",
            "role",
            "password",
            "is_active",
        ]
        read_only_fields = ["id"]

    def validate_username(self, value):
        val = value.strip()
        if not val:
            raise serializers.ValidationError("Username cannot be empty.")
        if User.objects.filter(username__iexact=val).exists():
            raise serializers.ValidationError("A user with that username already exists.")
        return val

    def validate_email(self, value):
        val = value.strip().lower()
        if not val:
            raise serializers.ValidationError("Email address is required.")
        return val

    def validate_role(self, value):
        request = self.context.get("request")
        user = getattr(request, "user", None)
        is_super = user and (user.is_superuser or getattr(user, "role", None) == User.Role.SUPER_ADMIN or getattr(user, "is_super_admin", False))
        if value == User.Role.SUPER_ADMIN and not is_super:
            raise serializers.ValidationError("Only platform Super Admins can assign the Super Admin role.")
        return value

    def create(self, validated_data):
        password = validated_data.pop("password")
        company = self.context.get("company")

        user = User(
            username=validated_data["username"],
            first_name=validated_data.get("first_name", "").strip(),
            last_name=validated_data.get("last_name", "").strip(),
            email=validated_data.get("email", "").strip().lower(),
            phone=validated_data.get("phone", "").strip(),
            role=validated_data.get("role", User.Role.ACCOUNTANT),
            is_active=validated_data.get("is_active", True),
            company=company,
        )
        user.set_password(password)
        user.save()
        return user


class UserUpdateSerializer(serializers.ModelSerializer):
    """
    Serializer for editing an existing user.
    Username is immutable. Passwords cannot be altered here.
    Enforces protection for the last active administrator.
    """
    class Meta:
        model = User
        fields = [
            "first_name",
            "last_name",
            "email",
            "phone",
            "role",
            "is_active",
        ]

    def validate(self, attrs):
        user = self.instance
        if not user:
            return attrs

        new_role = attrs.get("role", user.role)
        new_is_active = attrs.get("is_active", user.is_active)

        request = self.context.get("request")
        req_user = getattr(request, "user", None)
        is_super = req_user and (req_user.is_superuser or getattr(req_user, "role", None) == User.Role.SUPER_ADMIN or getattr(req_user, "is_super_admin", False))
        if "role" in attrs and attrs["role"] == User.Role.SUPER_ADMIN and not is_super:
            raise serializers.ValidationError({"role": "Only platform Super Admins can assign the Super Admin role."})

        # Check if this user is currently an active ADMIN
        if user.role == User.Role.ADMIN and user.is_active:
            # If changing away from ADMIN or deactivating:
            is_role_demoted = new_role != User.Role.ADMIN
            is_deactivating = not new_is_active

            if is_role_demoted or is_deactivating:
                if user.company:
                    active_admins = User.objects.filter(
                        company=user.company, role=User.Role.ADMIN, is_active=True
                    ).exclude(pk=user.pk).count()
                else:
                    active_admins = User.objects.filter(
                        company__isnull=True, role=User.Role.ADMIN, is_active=True
                    ).exclude(pk=user.pk).count()

                if active_admins == 0:
                    raise serializers.ValidationError(
                        {"role" if is_role_demoted else "is_active": "At least one active administrator is required for this company."}
                    )

        return attrs


class UserProfileSerializer(serializers.ModelSerializer):
    """
    Serializer for the currently authenticated user's profile view and update.
    Read-only fields protect role, company, active status, username, and timestamps.
    Allows editing only personal info: first_name, last_name, email, phone.
    """
    full_name = serializers.SerializerMethodField()
    role_display = serializers.SerializerMethodField()
    role_description = serializers.SerializerMethodField()
    company_name = serializers.SerializerMethodField()
    avatar_url = serializers.SerializerMethodField()
    last_login_formatted = serializers.SerializerMethodField()
    date_joined_formatted = serializers.SerializerMethodField()
    can_view_company = serializers.SerializerMethodField()
    can_edit_company = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            "id",
            "username",
            "first_name",
            "last_name",
            "full_name",
            "email",
            "phone",
            "role",
            "role_display",
            "role_description",
            "company",
            "company_name",
            "is_active",
            "last_login",
            "last_login_formatted",
            "date_joined",
            "date_joined_formatted",
            "avatar_url",
            "can_view_company",
            "can_edit_company",
        ]
        read_only_fields = [
            "id",
            "username",
            "role",
            "role_display",
            "role_description",
            "company",
            "company_name",
            "is_active",
            "last_login",
            "last_login_formatted",
            "date_joined",
            "date_joined_formatted",
            "avatar_url",
            "can_view_company",
            "can_edit_company",
        ]

    def get_full_name(self, obj) -> str:
        name = obj.get_full_name().strip()
        return name if name else obj.username

    def get_role_display(self, obj) -> str:
        return obj.get_role_display()

    def get_role_description(self, obj) -> str:
        return ROLE_DESCRIPTIONS.get(obj.role, "")

    def get_company_name(self, obj) -> str:
        if obj.company:
            return obj.company.name
        return "System Admin / Global" if obj.is_superuser else "Unassigned"

    def get_avatar_url(self, obj) -> str:
        if obj.avatar and hasattr(obj.avatar, "url"):
            request = self.context.get("request")
            if request:
                return request.build_absolute_uri(obj.avatar.url)
            return obj.avatar.url
        return ""

    def get_last_login_formatted(self, obj) -> str:
        if not obj.last_login:
            return "Never"
        return obj.last_login.strftime("%b %d, %Y %I:%M %p")

    def get_date_joined_formatted(self, obj) -> str:
        if not obj.date_joined:
            return ""
        return obj.date_joined.strftime("%b %d, %Y")

    def get_can_view_company(self, obj) -> bool:
        return bool(obj.company_id or obj.is_superuser)

    def get_can_edit_company(self, obj) -> bool:
        if obj.is_superuser:
            return True
        return obj.role in (User.Role.ADMIN, User.Role.FINANCE_MANAGER)

    def validate_email(self, value):
        val = value.strip().lower()
        if not val:
            raise serializers.ValidationError("Email address is required.")
        user = self.instance
        if user and User.objects.filter(email__iexact=val).exclude(pk=user.pk).exists():
            raise serializers.ValidationError("This email address is already in use by another user.")
        return val


class ProfileChangePasswordSerializer(serializers.Serializer):
    """
    Serializer for changing current user's password.
    Enforces current password verification, new password length, and confirmation matching.
    """
    current_password = serializers.CharField(write_only=True, required=True)
    new_password = serializers.CharField(write_only=True, required=True, min_length=6)
    confirm_password = serializers.CharField(write_only=True, required=True, min_length=6)

    def validate_current_password(self, value):
        user = self.context.get("user")
        if not user or not user.check_password(value):
            raise serializers.ValidationError("Current password is incorrect.")
        return value

    def validate(self, attrs):
        if attrs["new_password"] != attrs["confirm_password"]:
            raise serializers.ValidationError({"confirm_password": "New passwords do not match."})
        if attrs["current_password"] == attrs["new_password"]:
            raise serializers.ValidationError({"new_password": "New password cannot be the same as current password."})

        from super_admin.models import PlatformSetting
        try:
            s = PlatformSetting.get_settings()
            require_strong = s.require_strong_passwords
        except Exception:
            require_strong = False

        if require_strong:
            new_pwd = attrs["new_password"]
            if len(new_pwd) < 8:
                raise serializers.ValidationError({"new_password": "Password must be at least 8 characters long as required by platform security policy."})
            import re
            if not re.search(r"[A-Za-z]", new_pwd) or not re.search(r"\d", new_pwd):
                raise serializers.ValidationError({"new_password": "Password must contain both letters and numbers as required by platform security policy."})
        return attrs
