from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    """
    Custom User Model for authentication and role-based access.
    Purpose: Login and users.
    """

    class Role(models.TextChoices):
        SUPER_ADMIN = "SUPER_ADMIN", "Super Admin"
        ADMIN = "ADMIN", "Administrator"
        FINANCE_MANAGER = "FINANCE_MANAGER", "Finance Manager"
        ACCOUNTANT = "ACCOUNTANT", "Accountant"
        AUDITOR = "AUDITOR", "Auditor"
        VIEWER = "VIEWER", "Viewer"

    role = models.CharField(
        max_length=20,
        choices=Role.choices,
        default=Role.ACCOUNTANT,
        help_text="User access role across invoice management workflows.",
    )
    company = models.ForeignKey(
        "companies.Company",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="users",
        help_text="Primary company/organization this user belongs to.",
    )
    phone = models.CharField(max_length=25, blank=True, help_text="Contact phone number.")
    avatar = models.ImageField(upload_to="avatars/", null=True, blank=True)

    class Meta:
        verbose_name = "User"
        verbose_name_plural = "Users"
        ordering = ["username"]

    def __str__(self):
        full_name = self.get_full_name()
        return f"{full_name} ({self.username})" if full_name else self.username

    @property
    def is_super_admin(self) -> bool:
        """
        True for platform-level Super Admins (is_superuser=True or role=SUPER_ADMIN).
        """
        return bool(self.is_superuser or self.role == self.Role.SUPER_ADMIN)

    @property
    def is_company_admin(self) -> bool:
        """
        True for company-level Administrators (role=ADMIN without platform super admin).
        """
        return not self.is_super_admin and self.role == self.Role.ADMIN
