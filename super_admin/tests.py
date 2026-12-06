import datetime
from django.test import TestCase, Client
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework import status

from accounts.models import User
from companies.models import Company
from invoices.models import Invoice
from documents.models import InvoiceDocument
from vendors.models import Vendor
from super_admin.models import Package, Subscription
from super_admin.services import is_last_active_super_admin, ensure_default_packages_and_subscriptions
from accounts.serializers import UserCreateSerializer, UserUpdateSerializer


class SuperAdminPlatformTests(TestCase):
    """
    Test suite for Step 12 & Step 13: Super Admin foundation, security isolation,
    Companies management, Platform Users management, Subscriptions and Packages.
    """

    def setUp(self):
        # 1. Create Companies
        self.company_a = Company.objects.create(name="Company Alpha", default_currency="USD")
        self.company_b = Company.objects.create(name="Company Beta", default_currency="EUR")

        # 2. Create Users for all roles
        self.super_admin_user = User.objects.create_user(
            username="platform_superadmin",
            password="Password123!",
            role=User.Role.SUPER_ADMIN,
            is_staff=True,
        )

        self.superuser_account = User.objects.create_superuser(
            username="root_superuser",
            password="Password123!",
            email="root@platform.io",
        )

        self.company_admin = User.objects.create_user(
            username="alpha_company_admin",
            password="Password123!",
            role=User.Role.ADMIN,
            company=self.company_a,
        )

        self.finance_manager = User.objects.create_user(
            username="alpha_fm",
            password="Password123!",
            role=User.Role.FINANCE_MANAGER,
            company=self.company_a,
        )

        self.accountant = User.objects.create_user(
            username="alpha_acct",
            password="Password123!",
            role=User.Role.ACCOUNTANT,
            company=self.company_a,
        )

        self.auditor = User.objects.create_user(
            username="alpha_auditor",
            password="Password123!",
            role=User.Role.AUDITOR,
            company=self.company_a,
        )

        self.viewer = User.objects.create_user(
            username="alpha_viewer",
            password="Password123!",
            role=User.Role.VIEWER,
            company=self.company_a,
        )

        today = datetime.date.today()
        self.vendor_a = Vendor.objects.create(company=self.company_a, name="Vendor Alpha")
        self.vendor_b = Vendor.objects.create(company=self.company_b, name="Vendor Beta")

        # 3. Create Sample Invoices & Documents across companies
        self.inv_a = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor_a,
            invoice_number="INV-ALPHA-001",
            invoice_date=today,
            status=Invoice.Status.APPROVED,
            total_amount=1500.00,
        )
        self.doc_a = InvoiceDocument.objects.create(
            invoice=self.inv_a,
            file_name="inv_a.pdf",
            status=InvoiceDocument.ProcessingStatus.COMPLETED,
            ocr_extracted_text="Sample OCR text for invoice A",
        )

        self.inv_b = Invoice.objects.create(
            company=self.company_b,
            vendor=self.vendor_b,
            invoice_number="INV-BETA-001",
            invoice_date=today,
            status=Invoice.Status.PENDING_APPROVAL,
            total_amount=3200.00,
        )
        self.doc_b = InvoiceDocument.objects.create(
            invoice=self.inv_b,
            file_name="inv_b.pdf",
            status=InvoiceDocument.ProcessingStatus.FAILED,
        )

        # 4. Ensure packages and subscriptions exist
        ensure_default_packages_and_subscriptions()

        self.client = Client()
        self.api_client = APIClient()

    def test_unauthenticated_user_redirected_to_login(self):
        """Unauthenticated requests to /super-admin/ should redirect to login."""
        response = self.client.get(reverse("super_admin:dashboard"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.url)

    def test_super_admin_can_access_dashboard(self):
        """Platform Super Admin role can access /super-admin/ with 200 OK."""
        self.client.force_login(self.super_admin_user)
        response = self.client.get(reverse("super_admin:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "super_admin/dashboard.html")
        self.assertContains(response, "Platform Overview")
        self.assertContains(response, "Total Companies")
        self.assertContains(response, "Company Alpha")
        self.assertContains(response, "Company Beta")

    def test_superuser_can_access_dashboard(self):
        """Django is_superuser can access /super-admin/ with 200 OK."""
        self.client.force_login(self.superuser_account)
        response = self.client.get(reverse("super_admin:dashboard"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Platform Overview")

    def test_company_admin_forbidden_from_super_admin(self):
        """Company Admin (role='ADMIN') MUST be forbidden (403) from /super-admin/."""
        self.client.force_login(self.company_admin)
        response = self.client.get(reverse("super_admin:dashboard"))
        self.assertEqual(response.status_code, 403)

    def test_finance_manager_forbidden_from_super_admin(self):
        """Finance Manager MUST be forbidden (403) from /super-admin/."""
        self.client.force_login(self.finance_manager)
        response = self.client.get(reverse("super_admin:dashboard"))
        self.assertEqual(response.status_code, 403)

    def test_accountant_forbidden_from_super_admin(self):
        """Accountant MUST be forbidden (403) from /super-admin/."""
        self.client.force_login(self.accountant)
        response = self.client.get(reverse("super_admin:dashboard"))
        self.assertEqual(response.status_code, 403)

    def test_auditor_forbidden_from_super_admin(self):
        """Auditor MUST be forbidden (403) from /super-admin/."""
        self.client.force_login(self.auditor)
        response = self.client.get(reverse("super_admin:dashboard"))
        self.assertEqual(response.status_code, 403)

    def test_viewer_forbidden_from_super_admin(self):
        """Viewer MUST be forbidden (403) from /super-admin/."""
        self.client.force_login(self.viewer)
        response = self.client.get(reverse("super_admin:dashboard"))
        self.assertEqual(response.status_code, 403)

    def test_super_admin_management_workspaces_access(self):
        """
        Super Admin can view Companies, Company Detail, Users, User Detail,
        Subscriptions, and Packages management workspaces.
        Company Admin is strictly forbidden (403).
        """
        routes_to_test = [
            ("super_admin:companies", {}),
            ("super_admin:company_detail", {"company_id": self.company_a.id}),
            ("super_admin:users", {}),
            ("super_admin:user_detail", {"user_id": self.company_admin.id}),
            ("super_admin:subscriptions", {}),
            ("super_admin:packages", {}),
        ]

        # 1. Super Admin access
        self.client.force_login(self.super_admin_user)
        for route_name, kwargs in routes_to_test:
            url = reverse(route_name, kwargs=kwargs)
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200, f"Super Admin failed for {url}")

        # 2. Company Admin forbidden
        self.client.force_login(self.company_admin)
        for route_name, kwargs in routes_to_test:
            url = reverse(route_name, kwargs=kwargs)
            response = self.client.get(url)
            self.assertEqual(response.status_code, 403, f"Company admin was not blocked for {url}")

    def test_super_admin_metrics_api_security(self):
        """Super Admin API endpoints require platform-level authorization."""
        # Unauthenticated -> 401 or 403
        response = self.api_client.get(reverse("super_admin:api_metrics"))
        self.assertIn(response.status_code, [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])

        # Company Admin -> 403
        self.api_client.force_authenticate(user=self.company_admin)
        response = self.api_client.get(reverse("super_admin:api_metrics"))
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        # Super Admin -> 200 with platform metrics
        self.api_client.force_authenticate(user=self.super_admin_user)
        response = self.api_client.get(reverse("super_admin:api_metrics"))
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["status"], "success")
        self.assertIn("metrics", data)
        self.assertIn("health", data)
        self.assertGreaterEqual(data["metrics"]["total_companies"], 2)
        self.assertGreaterEqual(data["metrics"]["total_invoices"], 2)

    def test_role_escalation_prevention(self):
        """A Company Admin cannot create or elevate users to SUPER_ADMIN."""
        # Non-superadmin cannot assign SUPER_ADMIN in UserCreateSerializer
        context = {"request": type("Req", (), {"user": self.company_admin})()}
        serializer = UserCreateSerializer(
            data={
                "username": "hacked_admin",
                "email": "hacked@example.com",
                "role": User.Role.SUPER_ADMIN,
                "password": "Password123!",
            },
            context=context,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("role", serializer.errors)

        # Superadmin CAN assign SUPER_ADMIN
        context_super = {"request": type("Req", (), {"user": self.super_admin_user})()}
        serializer_super = UserCreateSerializer(
            data={
                "username": "legit_admin",
                "email": "legit@example.com",
                "role": User.Role.SUPER_ADMIN,
                "password": "Password123!",
            },
            context=context_super,
        )
        self.assertTrue(serializer_super.is_valid(), serializer_super.errors)

    def test_company_deactivation_and_login_blocking(self):
        """
        Deactivating a company preserves its records but prevents normal users from logging in.
        """
        self.api_client.force_authenticate(user=self.super_admin_user)
        # Deactivate company A
        res = self.api_client.post(reverse("super_admin:api_company_toggle_status", kwargs={"pk": self.company_a.id}))
        self.assertEqual(res.status_code, 200)
        self.company_a.refresh_from_db()
        self.assertFalse(self.company_a.is_active)

        # Normal user belonging to inactive company cannot log in
        login_res = self.client.post(reverse("login"), {
            "username": "alpha_company_admin",
            "password": "Password123!",
        })
        self.assertEqual(login_res.status_code, 200)
        self.assertContains(login_res, "deactivated")

        # Invoices and documents remain intact
        self.assertTrue(Invoice.objects.filter(company=self.company_a).exists())

    def test_last_super_admin_protection(self):
        """
        Protect against accidentally demoting or deactivating the last Super Admin.
        """
        self.api_client.force_authenticate(user=self.super_admin_user)

        # Attempt to deactivate sole super admin (when root_superuser is deactivated)
        self.superuser_account.is_active = False
        self.superuser_account.save()

        # Try to deactivate via toggle API
        toggle_res = self.api_client.post(
            reverse("super_admin:api_user_toggle_status", kwargs={"pk": self.super_admin_user.id})
        )
        self.assertEqual(toggle_res.status_code, 400)
        self.assertIn("error", toggle_res.json())

        # Try to demote via patch API
        patch_res = self.api_client.patch(
            reverse("super_admin:api_user_detail", kwargs={"pk": self.super_admin_user.id}),
            data={"role": User.Role.ADMIN}
        )
        self.assertEqual(patch_res.status_code, 400)
        self.assertIn("error", patch_res.json())

    def test_subscription_and_package_apis(self):
        """
        Super Admin can create packages and assign subscriptions.
        Company Admin cannot call these endpoints.
        """
        # 1. Company Admin blocked
        self.api_client.force_authenticate(user=self.company_admin)
        res_blocked = self.api_client.post(reverse("super_admin:api_packages"), data={
            "name": "Hacked Tier", "price_monthly": 10.00
        })
        self.assertEqual(res_blocked.status_code, 403)

        # 2. Super Admin can create package
        self.api_client.force_authenticate(user=self.super_admin_user)
        res_pkg = self.api_client.post(reverse("super_admin:api_packages"), data={
            "name": "Custom Growth Tier",
            "price_monthly": 89.00,
            "max_users": 15,
            "max_invoices_per_month": 500,
        })
        self.assertEqual(res_pkg.status_code, 201)
        pkg_id = res_pkg.json()["package"]["id"]

        # 3. Super Admin can assign subscription
        res_sub = self.api_client.post(reverse("super_admin:api_subscriptions"), data={
            "company": self.company_b.id,
            "package": pkg_id,
            "status": "ACTIVE",
            "auto_renew": True,
        })
        self.assertEqual(res_sub.status_code, 201)
        self.assertEqual(res_sub.json()["subscription"]["package_name"], "Custom Growth Tier")


class SuperAdminImpersonationCorrectionTests(TestCase):
    """
    Test suite for Step 12/13 Correction:
    Super Admin Login, Company Impersonation, and Company Admin Creation.
    Covers the 10 exact scenarios specified in the requirements.
    """

    def setUp(self):
        self.client = Client()
        self.api_client = APIClient()

        # Company Alpha WITH an Admin
        self.company_alpha = Company.objects.create(name="ABC Technologies", default_currency="USD")
        self.alpha_admin = User.objects.create_user(
            username="john_doe",
            email="john@example.com",
            first_name="John",
            last_name="Doe",
            password="AdminPassword123!",
            role=User.Role.ADMIN,
            company=self.company_alpha,
            is_active=True,
        )

        # Company Beta WITHOUT an Admin
        self.company_beta = Company.objects.create(name="Beta Innovations", default_currency="EUR")

        # Company Gamma for switching test (WITH an Admin)
        self.company_gamma = Company.objects.create(name="Gamma Labs", default_currency="USD")
        self.gamma_admin = User.objects.create_user(
            username="alice_gamma",
            email="alice@gamma.com",
            first_name="Alice",
            last_name="Smith",
            password="AdminPassword123!",
            role=User.Role.ADMIN,
            company=self.company_gamma,
            is_active=True,
        )

        # Super Admin without any company assignment
        self.super_admin = User.objects.create_user(
            username="global_super_admin",
            email="superadmin@platform.io",
            password="SuperPassword123!",
            role=User.Role.SUPER_ADMIN,
            company=None,  # Requirement 1: company = NULL
            is_staff=True,
            is_active=True,
        )

        # Normal company users for verification
        self.finance_user = User.objects.create_user(
            username="finance_user",
            password="UserPassword123!",
            role=User.Role.FINANCE_MANAGER,
            company=self.company_alpha,
            is_active=True,
        )

    # TEST 1 & TEST 2:
    def test_scenario_1_and_2_super_admin_login_redirect_and_no_company(self):
        """
        TEST 1 & 2: Super Admin logs in without a company assigned.
        Expected:
        - Login succeeds normally without company assignment errors.
        - Redirects to Super Admin Dashboard (/super-admin/), NOT Company Portal (/dashboard/).
        - super_admin.company is None.
        """
        self.assertIsNone(self.super_admin.company)

        login_res = self.client.post(reverse("login"), {
            "username": "global_super_admin",
            "password": "SuperPassword123!",
        })
        self.assertEqual(login_res.status_code, 302)
        self.assertRedirects(login_res, reverse("super_admin:dashboard"))

        # Accessing dashboard page directly also redirects to super-admin dashboard
        dash_res = self.client.get(reverse("dashboard"))
        self.assertEqual(dash_res.status_code, 302)
        self.assertRedirects(dash_res, reverse("super_admin:dashboard"))

    def test_company_users_login_to_company_dashboard(self):
        """
        Requirement 2 & 21: Non-superadmin users continue redirecting to company dashboard.
        """
        login_res = self.client.post(reverse("login"), {
            "username": "john_doe",
            "password": "AdminPassword123!",
        })
        self.assertEqual(login_res.status_code, 302)
        self.assertRedirects(login_res, reverse("dashboard"))

    # TEST 3:
    def test_scenario_3_select_company_with_active_admin_and_impersonate(self):
        """
        TEST 3: Super Admin selects a company WITH an active Admin.
        Expected:
        - Admin check returns has_admin = True with admin details.
        - Impersonation starts successfully.
        - Super Admin enters company context.
        - Impersonation banner is rendered in template.
        - Super Admin's actual DB role and company remain untouched (SUPER_ADMIN, None).
        """
        self.client.force_login(self.super_admin)

        # 1. Check company admin status
        check_res = self.client.get(
            reverse("super_admin:api_company_admin_check", kwargs={"company_id": self.company_alpha.id})
        )
        self.assertEqual(check_res.status_code, 200)
        data = check_res.json()
        self.assertTrue(data["has_admin"])
        self.assertEqual(data["admin"]["email"], "john@example.com")
        self.assertEqual(data["company"]["name"], "ABC Technologies")

        # 2. Enter Company Portal (start impersonation)
        start_res = self.client.post(
            reverse("super_admin:impersonate_start"),
            data={"company_id": self.company_alpha.id},
            content_type="application/json",
        )
        self.assertEqual(start_res.status_code, 200)
        self.assertEqual(start_res.json()["redirect_url"], "/dashboard/")

        # 3. Request Company Portal
        portal_res = self.client.get(reverse("dashboard"))
        self.assertEqual(portal_res.status_code, 200)
        self.assertContains(portal_res, "Impersonating Company Admin")
        self.assertContains(portal_res, "ABC Technologies")
        self.assertContains(portal_res, "Return to Super Admin")

        # 4. Super Admin DB identity check
        self.super_admin.refresh_from_db()
        self.assertEqual(self.super_admin.role, User.Role.SUPER_ADMIN)
        self.assertIsNone(self.super_admin.company)

    # TEST 4:
    def test_scenario_4_return_to_super_admin(self):
        """
        TEST 4: Super Admin clicks 'Return to Super Admin'.
        Expected:
        - Impersonation session ends.
        - Redirects to /super-admin/.
        - Super Admin remains authenticated.
        """
        self.client.force_login(self.super_admin)

        # Start impersonation
        self.client.post(
            reverse("super_admin:impersonate_start"),
            data={"company_id": self.company_alpha.id},
            content_type="application/json",
        )

        # Return to super admin
        exit_res = self.client.get(reverse("super_admin:impersonate_exit"))
        self.assertEqual(exit_res.status_code, 302)
        self.assertRedirects(exit_res, reverse("super_admin:dashboard"))

        # Subsequent dashboard request opens platform dashboard again
        overview_res = self.client.get(reverse("super_admin:dashboard"))
        self.assertEqual(overview_res.status_code, 200)
        self.assertEqual(overview_res.context["user"].id, self.super_admin.id)

    # TEST 5:
    def test_scenario_5_select_company_without_admin(self):
        """
        TEST 5: Super Admin selects a company WITHOUT an Admin.
        Expected:
        - Returns has_admin = False.
        - Message indicates no active administrator.
        """
        self.client.force_login(self.super_admin)

        check_res = self.client.get(
            reverse("super_admin:api_company_admin_check", kwargs={"company_id": self.company_beta.id})
        )
        self.assertEqual(check_res.status_code, 200)
        data = check_res.json()
        self.assertFalse(data["has_admin"])
        self.assertIsNone(data["admin"])
        self.assertIn("no active administrator", data["message"])

    # TEST 6:
    def test_scenario_6_create_company_admin_by_super_admin(self):
        """
        TEST 6: Super Admin creates Company Admin.
        Expected:
        - User created with role = ADMIN.
        - Company = selected company.
        - Admin can log in normally.
        - Super Admin can enter that company.
        """
        self.client.force_login(self.super_admin)

        create_res = self.client.post(
            reverse("super_admin:api_company_create_admin", kwargs={"company_id": self.company_beta.id}),
            data={
                "first_name": "Bob",
                "last_name": "Innovator",
                "email": "bob@beta.io",
                "phone": "+1234567890",
                "password": "BetaAdminPass123!",
                "confirm_password": "BetaAdminPass123!",
            },
            content_type="application/json",
        )
        self.assertEqual(create_res.status_code, 201)
        data = create_res.json()
        self.assertEqual(data["status"], "success")

        # Verify created in DB
        new_admin = User.objects.get(email="bob@beta.io")
        self.assertEqual(new_admin.role, User.Role.ADMIN)
        self.assertEqual(new_admin.company, self.company_beta)
        self.assertTrue(new_admin.is_active)

        # Verify created admin can log in normally
        self.client.logout()
        admin_login = self.client.post(reverse("login"), {
            "username": new_admin.username,
            "password": "BetaAdminPass123!",
        })
        self.assertEqual(admin_login.status_code, 302)
        self.assertRedirects(admin_login, reverse("dashboard"))

        # Verify Super Admin can now impersonate this company
        self.client.force_login(self.super_admin)
        start_res = self.client.post(
            reverse("super_admin:impersonate_start"),
            data={"company_id": self.company_beta.id},
            content_type="application/json",
        )
        self.assertEqual(start_res.status_code, 200)

    # TEST 7:
    def test_scenario_7_duplicate_admin_creation_prevented(self):
        """
        TEST 7: Company already has an Admin.
        Expected:
        - Attempting to create another Admin returns 400 Bad Request.
        - Existing Admin information returned.
        """
        self.client.force_login(self.super_admin)

        dup_res = self.client.post(
            reverse("super_admin:api_company_create_admin", kwargs={"company_id": self.company_alpha.id}),
            data={
                "first_name": "Second",
                "last_name": "Admin",
                "email": "second@example.com",
                "password": "Password123!",
                "confirm_password": "Password123!",
            },
            content_type="application/json",
        )
        self.assertEqual(dup_res.status_code, 400)
        data = dup_res.json()
        self.assertIn("already has an active administrator", data["error"])
        self.assertEqual(data["existing_admin"]["email"], "john@example.com")

    # TEST 8:
    def test_scenario_8_normal_company_admin_accessing_super_admin_blocked(self):
        """
        TEST 8: Normal Company Admin opens /super-admin/.
        Expected:
        - HTTP 403 Forbidden.
        """
        self.client.force_login(self.alpha_admin)
        res = self.client.get(reverse("super_admin:dashboard"))
        self.assertEqual(res.status_code, 403)

    # TEST 9:
    def test_scenario_9_normal_company_admin_impersonation_api_blocked(self):
        """
        TEST 9: Normal Company Admin attempts impersonation API.
        Expected:
        - HTTP 403 Forbidden.
        """
        self.client.force_login(self.alpha_admin)
        res = self.client.post(
            reverse("super_admin:impersonate_start"),
            data={"company_id": self.company_beta.id},
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 403)

    # TEST 10:
    def test_scenario_10_switching_from_company_a_to_company_b(self):
        """
        TEST 10: Super Admin switches from Company A to Company B.
        Expected:
        - Direct nested impersonation is blocked (must return to super admin first).
        - After returning, enter Company B.
        - Context reflects Company B, no Company A data remains.
        """
        self.client.force_login(self.super_admin)

        # 1. Impersonate Company Alpha
        self.client.post(
            reverse("super_admin:impersonate_start"),
            data={"company_id": self.company_alpha.id},
            content_type="application/json",
        )
        portal_a = self.client.get(reverse("dashboard"))
        self.assertContains(portal_a, "ABC Technologies")

        # 2. Attempting nested impersonation while active is blocked
        nested_res = self.client.post(
            reverse("super_admin:impersonate_start"),
            data={"company_id": self.company_gamma.id},
            content_type="application/json",
        )
        # Blocked either by middleware redirect or by API 400
        self.assertTrue(nested_res.status_code in [302, 400])

        # 3. Exit Company Alpha
        self.client.get(reverse("super_admin:impersonate_exit"))

        # 4. Impersonate Company Gamma
        start_b = self.client.post(
            reverse("super_admin:impersonate_start"),
            data={"company_id": self.company_gamma.id},
            content_type="application/json",
        )
        self.assertEqual(start_b.status_code, 200)

        # 5. Check portal reflects Gamma, NOT Alpha
        portal_b = self.client.get(reverse("dashboard"))
        self.assertContains(portal_b, "Gamma Labs")
        self.assertNotContains(portal_b, "ABC Technologies")


class SuperAdminMonitoringStep14Tests(TestCase):
    """
    Test suite for Step 14: Platform Monitoring Layer.
    Usage Telemetry, System Health Subsystems, Background Processing Jobs & Retries,
    Platform Audit Logs & Impersonation Auditing, and Security Access Controls.
    """

    def setUp(self):
        # 1. Platform Super Admin
        self.super_admin = User.objects.create_user(
            username="monitoring_superadmin",
            email="superadmin@platform.io",
            password="Password123!",
            role=User.Role.SUPER_ADMIN,
            is_staff=True,
        )

        # 2. Companies
        self.company_1 = Company.objects.create(name="Omega Corp", default_currency="USD")
        self.company_2 = Company.objects.create(name="Zeta Logistics", default_currency="EUR")

        # 3. Company Admin
        self.company_admin = User.objects.create_user(
            username="omega_admin",
            email="admin@omega.com",
            password="Password123!",
            role=User.Role.ADMIN,
            company=self.company_1,
        )

        # 4. Normal Users
        self.accountant = User.objects.create_user(
            username="omega_accountant",
            email="acct@omega.com",
            password="Password123!",
            role=User.Role.ACCOUNTANT,
            company=self.company_1,
        )

        # 5. Vendors & Invoices
        today = datetime.date.today()
        self.vendor_1 = Vendor.objects.create(company=self.company_1, name="Vendor Omega")
        self.vendor_2 = Vendor.objects.create(company=self.company_2, name="Vendor Zeta")

        self.inv_1 = Invoice.objects.create(
            company=self.company_1,
            vendor=self.vendor_1,
            invoice_number="INV-OMEGA-001",
            invoice_date=today,
            status=Invoice.Status.APPROVED,
            total_amount=500.0,
            ai_confidence_score=0.95,
        )

        self.doc_1 = InvoiceDocument.objects.create(
            invoice=self.inv_1,
            file_name="invoice_omega.pdf",
            file_size=204800,  # 200 KB
            status=InvoiceDocument.ProcessingStatus.COMPLETED,
            ocr_extracted_text="Omega invoice valid text",
            processing_attempts=0,
        )

        self.inv_2 = Invoice.objects.create(
            company=self.company_2,
            vendor=self.vendor_2,
            invoice_number="INV-ZETA-001",
            invoice_date=today,
            status=Invoice.Status.DRAFT,
            total_amount=1200.0,
        )

        self.doc_2 = InvoiceDocument.objects.create(
            invoice=self.inv_2,
            file_name="corrupt_invoice.pdf",
            file_size=102400,  # 100 KB
            status=InvoiceDocument.ProcessingStatus.FAILED,
            last_processing_error="Invalid PDF syntax or corrupt byte stream.",
            processing_attempts=1,
        )

        self.client = Client()

    def test_super_admin_can_access_all_monitoring_pages(self):
        """Super Admin can access /usage/, /system/, /jobs/, and /audit-logs/."""
        self.client.force_login(self.super_admin)

        for route_name in ["super_admin:usage", "super_admin:system", "super_admin:jobs", "super_admin:audit_logs"]:
            res = self.client.get(reverse(route_name))
            self.assertEqual(res.status_code, 200, f"Failed accessing {route_name}")

    def test_company_admin_forbidden_from_monitoring_pages(self):
        """Company Admin receives 403 Forbidden on all monitoring pages."""
        self.client.force_login(self.company_admin)

        for route_name in ["super_admin:usage", "super_admin:system", "super_admin:jobs", "super_admin:audit_logs"]:
            res = self.client.get(reverse(route_name))
            self.assertEqual(res.status_code, 403, f"Expected 403 for {route_name}")

    def test_company_admin_forbidden_from_monitoring_apis(self):
        """Company Admin receives 403 Forbidden on all monitoring REST APIs."""
        self.client.force_login(self.company_admin)

        for api_name in ["super_admin:api_usage_metrics", "super_admin:api_system_health", "super_admin:api_background_jobs", "super_admin:api_audit_log_list"]:
            res = self.client.get(reverse(api_name))
            self.assertEqual(res.status_code, 403, f"Expected 403 for {api_name}")

    def test_usage_metrics_aggregation_and_filters(self):
        """Platform usage metrics aggregate invoices, documents, AI/OCR, and storage."""
        self.client.force_login(self.super_admin)

        res = self.client.get(reverse("super_admin:api_usage_metrics") + "?period=30d")
        self.assertEqual(res.status_code, 200)
        data = res.json()["usage"]

        self.assertEqual(data["invoices"]["total"], 2)
        self.assertEqual(data["documents"]["total"], 2)
        self.assertEqual(data["documents"]["completed"], 1)
        self.assertEqual(data["documents"]["failed"], 1)
        self.assertGreater(data["storage"]["total_bytes"], 0)
        self.assertEqual(len(data["company_breakdown"]), 2)

    def test_system_health_probes_and_security(self):
        """System health checks execute safely without exposing credentials."""
        self.client.force_login(self.super_admin)

        res = self.client.get(reverse("super_admin:api_system_health"))
        self.assertEqual(res.status_code, 200)
        health = res.json()["health"]

        self.assertEqual(health["total_services"], 8)
        self.assertIn("service_list", health)

        # Subsystems exist
        service_keys = [s["key"] for s in health["service_list"]]
        for expected in ["api", "database", "redis", "celery", "celery_beat", "ocr", "ai", "storage"]:
            self.assertIn(expected, service_keys)

        # Guarantee no credentials or secrets leaked in JSON
        content_str = res.content.decode("utf-8").lower()
        self.assertNotIn("password", content_str)
        self.assertNotIn("secret", content_str)
        self.assertNotIn("api_key", content_str)

    def test_background_jobs_inspection_and_safe_retry(self):
        """Background jobs list failed tasks and allow safe retry."""
        self.client.force_login(self.super_admin)

        # 1. Fetch jobs
        res = self.client.get(reverse("super_admin:api_background_jobs"))
        self.assertEqual(res.status_code, 200)
        results = res.json()["results"]
        self.assertEqual(len(results), 2)

        # 2. Filter failed jobs
        res_failed = self.client.get(reverse("super_admin:api_background_jobs") + "?status=failed")
        self.assertEqual(res_failed.status_code, 200)
        self.assertEqual(len(res_failed.json()["results"]), 1)
        failed_job = res_failed.json()["results"][0]
        self.assertEqual(failed_job["document_id"], self.doc_2.id)

        # 3. Safe retry
        retry_res = self.client.post(
            reverse("super_admin:api_job_retry", kwargs={"document_id": self.doc_2.id}),
            content_type="application/json",
        )
        self.assertEqual(retry_res.status_code, 200)
        self.assertTrue(retry_res.json()["success"])

        # Check DB was updated and retry attempt recorded
        self.doc_2.refresh_from_db()
        self.assertIn(self.doc_2.status, [InvoiceDocument.ProcessingStatus.PROCESSING, InvoiceDocument.ProcessingStatus.FAILED])
        self.assertGreaterEqual(self.doc_2.processing_attempts, 2)

    def test_audit_logs_recording_and_filtering(self):
        """Platform audit logs capture events and support search/filter."""
        from super_admin.models import PlatformAuditLog
        from super_admin.services import record_platform_audit

        # Record sample audit event
        record_platform_audit(
            actor=self.super_admin,
            action=PlatformAuditLog.Action.COMPANY_CREATED,
            target_type="Company",
            target_id=self.company_1.id,
            target_repr=self.company_1.name,
            company=self.company_1,
            status="SUCCESS",
            details={"notes": "Test creation"},
        )

        self.client.force_login(self.super_admin)
        res = self.client.get(reverse("super_admin:api_audit_log_list"))
        self.assertEqual(res.status_code, 200)
        results = res.json()["results"]
        self.assertGreaterEqual(len(results), 1)

        # Check detail endpoint
        log_id = results[0]["id"]
        detail_res = self.client.get(reverse("super_admin:api_audit_log_detail", kwargs={"pk": log_id}))
        self.assertEqual(detail_res.status_code, 200)
        self.assertEqual(detail_res.json()["audit_log"]["target_repr"], self.company_1.name)

    def test_impersonation_events_logged_in_audit_trail(self):
        """Impersonation start and exit create immutable PlatformAuditLog records."""
        from super_admin.models import PlatformAuditLog

        self.client.force_login(self.super_admin)

        # Start impersonation
        self.client.post(
            reverse("super_admin:impersonate_start"),
            data={"company_id": self.company_1.id},
            content_type="application/json",
        )

        start_log = PlatformAuditLog.objects.filter(action=PlatformAuditLog.Action.IMPERSONATION_STARTED).first()
        self.assertIsNotNone(start_log)
        self.assertEqual(start_log.actor, self.super_admin)
        self.assertEqual(start_log.company, self.company_1)

        # Exit impersonation
        self.client.get(reverse("super_admin:impersonate_exit"))

        end_log = PlatformAuditLog.objects.filter(action=PlatformAuditLog.Action.IMPERSONATION_ENDED).first()
        self.assertIsNotNone(end_log)
        self.assertEqual(end_log.actor, self.super_admin)
        self.assertEqual(end_log.company, self.company_1)


