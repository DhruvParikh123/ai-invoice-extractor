from decimal import Decimal
from unittest.mock import patch
from django.core import mail
from django.db import transaction, IntegrityError
from django.test import TestCase
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import User
from companies.models import Company
from vendors.models import Vendor
from invoices.models import Invoice, InvoiceNotification, InvoiceComment, UserNotificationPreference
from invoices.notification_service import notify_invoice_event, InvoiceNotificationService


class InvoiceNotificationSystemTests(TestCase):
    def setUp(self):
        # Company A
        self.company_a = Company.objects.create(name="Acme Corp", tax_id="TAX-A01")
        # Company B (for isolation tests)
        self.company_b = Company.objects.create(name="Beta Logistics", tax_id="TAX-B02")

        # Users in Company A
        self.admin_a = User.objects.create_user(
            username="admin_a", email="admin_a@acme.com", password="password123",
            role=User.Role.ADMIN, company=self.company_a
        )
        self.finance_mgr_a = User.objects.create_user(
            username="fm_a", email="fm_a@acme.com", password="password123",
            role=User.Role.FINANCE_MANAGER, company=self.company_a
        )
        self.accountant_a = User.objects.create_user(
            username="accountant_a", email="acc_a@acme.com", password="password123",
            role=User.Role.ACCOUNTANT, company=self.company_a
        )
        self.creator_a = User.objects.create_user(
            username="creator_a", email="creator_a@acme.com", password="password123",
            role=User.Role.ACCOUNTANT, company=self.company_a
        )

        # User in Company B
        self.accountant_b = User.objects.create_user(
            username="accountant_b", email="acc_b@beta.com", password="password123",
            role=User.Role.ACCOUNTANT, company=self.company_b
        )

        # Vendor
        self.vendor = Vendor.objects.create(name="Quantum Cloud Services LLC", company=self.company_a)

        # Invoice in Company A
        self.invoice = Invoice.objects.create(
            company=self.company_a,
            vendor=self.vendor,
            created_by=self.creator_a,
            invoice_number="INV-2026-9042",
            invoice_date="2026-10-01",
            due_date="2026-10-15",
            total_amount=Decimal("14850.00"),
            currency="USD",
            status=Invoice.Status.PENDING_APPROVAL,
        )

        self.client = APIClient()

    # -------------------------------------------------------------------------
    # 1. NOTIFICATION CREATED FOR WORKFLOW EVENTS
    # -------------------------------------------------------------------------

    def test_notification_created_for_request_changes(self):
        """Notification created for REQUEST_CHANGES event."""
        notify_invoice_event(
            "REQUEST_CHANGES",
            self.invoice,
            actor=self.finance_mgr_a,
            remarks="Tax calculation needs adjustment.",
            previous_status="PENDING_APPROVAL",
            new_status="REQUEST_CHANGES",
        )
        notifs = InvoiceNotification.objects.filter(invoice=self.invoice, event=InvoiceNotification.Event.REQUEST_CHANGES)
        self.assertTrue(notifs.exists())
        notif = notifs.first()
        self.assertIn("INV-2026-9042", notif.title)
        self.assertIn("Tax calculation", notif.message)
        # Actor is excluded
        self.assertFalse(notifs.filter(user=self.finance_mgr_a).exists())

    def test_notification_created_for_submit_for_review(self):
        """Notification created for SUBMIT_FOR_REVIEW event."""
        notify_invoice_event(
            "SUBMIT_FOR_REVIEW",
            self.invoice,
            actor=self.accountant_a,
            previous_status="REQUEST_CHANGES",
            new_status="PENDING_APPROVAL",
        )
        notifs = InvoiceNotification.objects.filter(invoice=self.invoice, event=InvoiceNotification.Event.SUBMIT_FOR_REVIEW)
        self.assertTrue(notifs.exists())
        # Finance manager and Admin receive review requests
        recipient_usernames = [n.user.username for n in notifs]
        self.assertIn(self.finance_mgr_a.username, recipient_usernames)
        self.assertIn(self.admin_a.username, recipient_usernames)
        self.assertNotIn(self.accountant_a.username, recipient_usernames)

    def test_notification_created_for_approve(self):
        """Notification created for APPROVE event."""
        notify_invoice_event(
            "APPROVE",
            self.invoice,
            actor=self.finance_mgr_a,
            notes="Approved by Finance Manager.",
            previous_status="PENDING_APPROVAL",
            new_status="APPROVED",
        )
        notifs = InvoiceNotification.objects.filter(invoice=self.invoice, event=InvoiceNotification.Event.APPROVED)
        self.assertTrue(notifs.exists())
        recipient_usernames = [n.user.username for n in notifs]
        self.assertIn(self.creator_a.username, recipient_usernames)

    def test_notification_created_for_reject(self):
        """Notification created for REJECT event."""
        notify_invoice_event(
            "REJECT",
            self.invoice,
            actor=self.finance_mgr_a,
            reason="Unapproved duplicate PO.",
            previous_status="PENDING_APPROVAL",
            new_status="REJECTED",
        )
        notifs = InvoiceNotification.objects.filter(invoice=self.invoice, event=InvoiceNotification.Event.REJECTED)
        self.assertTrue(notifs.exists())
        self.assertIn("Unapproved duplicate PO", notifs.first().message)

    def test_notification_created_for_mark_paid(self):
        """Notification created for MARK_PAID event."""
        notify_invoice_event(
            "MARK_PAID",
            self.invoice,
            actor=self.accountant_a,
            notes="Bank transfer #TXN990 completed.",
            previous_status="APPROVED",
            new_status="PAID",
        )
        notifs = InvoiceNotification.objects.filter(invoice=self.invoice, event=InvoiceNotification.Event.MARK_PAID)
        self.assertTrue(notifs.exists())
        recipient_usernames = [n.user.username for n in notifs]
        self.assertIn(self.creator_a.username, recipient_usernames)

    def test_notification_created_for_correction(self):
        """Notification created for CORRECTION event."""
        notify_invoice_event(
            "CORRECTION",
            self.invoice,
            actor=self.accountant_a,
            notes="Updated line item 2 unit price.",
            previous_status="REQUEST_CHANGES",
            new_status="REQUEST_CHANGES",
        )
        notifs = InvoiceNotification.objects.filter(invoice=self.invoice, event=InvoiceNotification.Event.CORRECTION)
        self.assertTrue(notifs.exists())

    def test_notification_created_for_comment(self):
        """Notification created for COMMENT event."""
        comment = InvoiceComment.objects.create(
            invoice=self.invoice,
            user=self.accountant_a,
            message="Please double-check invoice date.",
        )
        notify_invoice_event("COMMENT", self.invoice, actor=self.accountant_a, comment=comment)
        notifs = InvoiceNotification.objects.filter(invoice=self.invoice, comment=comment)
        self.assertTrue(notifs.exists())
        # Creator received comment notification
        self.assertTrue(notifs.filter(user=self.creator_a).exists())
        # Comment author excluded
        self.assertFalse(notifs.filter(user=self.accountant_a).exists())

    # -------------------------------------------------------------------------
    # 2. EMAIL NOTIFICATIONS & PREFERENCES
    # -------------------------------------------------------------------------

    def test_email_notification_generated(self):
        """Email notification is generated with recipient, invoice details, vendor, link."""
        mail.outbox = []
        with self.captureOnCommitCallbacks(execute=True):
            notify_invoice_event(
                "APPROVE",
                self.invoice,
                actor=self.finance_mgr_a,
                notes="Approved for payment.",
                previous_status="PENDING_APPROVAL",
                new_status="APPROVED",
            )
        self.assertGreater(len(mail.outbox), 0)
        sent_email = mail.outbox[0]
        self.assertIn("INV-2026-9042", sent_email.subject)
        self.assertIn("Approved", sent_email.subject)
        # Check email body content
        self.assertIn("Quantum Cloud Services LLC", sent_email.body)
        self.assertIn(str(self.invoice.id), sent_email.body)

    def test_disabled_email_preference_prevents_email(self):
        """Disabled email preference prevents email delivery."""
        # Disable email for creator
        pref = UserNotificationPreference.get_or_create_for_user(self.creator_a)
        pref.email_enabled = False
        pref.save()

        # Also disable for all accountants so no emails go to them
        pref_acc = UserNotificationPreference.get_or_create_for_user(self.accountant_a)
        pref_acc.email_enabled = False
        pref_acc.save()

        mail.outbox = []
        with self.captureOnCommitCallbacks(execute=True):
            notify_invoice_event(
                "APPROVE",
                self.invoice,
                actor=self.finance_mgr_a,
                notes="Approved.",
            )
        # Verify no email was sent to creator_a or accountant_a
        recipient_emails = [e.to[0] for e in mail.outbox]
        self.assertNotIn(self.creator_a.email, recipient_emails)
        self.assertNotIn(self.accountant_a.email, recipient_emails)

    def test_disabled_in_app_preference_prevents_in_app_notification(self):
        """Disabled in-app preference prevents InvoiceNotification record creation."""
        pref = UserNotificationPreference.get_or_create_for_user(self.creator_a)
        pref.in_app_enabled = False
        pref.save()

        notify_invoice_event(
            "APPROVE",
            self.invoice,
            actor=self.finance_mgr_a,
            notes="Approved.",
        )
        creator_notifs = InvoiceNotification.objects.filter(invoice=self.invoice, user=self.creator_a)
        self.assertFalse(creator_notifs.exists())

    def test_event_level_preference_toggles_work(self):
        """Event-level preference toggle prevents notification for that specific event."""
        pref = UserNotificationPreference.get_or_create_for_user(self.creator_a)
        pref.approval_rejection_in_app = False
        pref.save()

        notify_invoice_event(
            "APPROVE",
            self.invoice,
            actor=self.finance_mgr_a,
            notes="Approved.",
        )
        creator_notifs = InvoiceNotification.objects.filter(invoice=self.invoice, user=self.creator_a, event=InvoiceNotification.Event.APPROVED)
        self.assertFalse(creator_notifs.exists())

    # -------------------------------------------------------------------------
    # 3. PREFERENCE API TESTS
    # -------------------------------------------------------------------------

    def test_user_can_update_own_preferences(self):
        """User can retrieve and update their own notification preferences."""
        self.client.force_authenticate(user=self.creator_a)
        get_res = self.client.get("/api/invoices/notification-preferences/")
        self.assertEqual(get_res.status_code, status.HTTP_200_OK)
        self.assertTrue(get_res.data["email_enabled"])

        # Patch preference
        patch_res = self.client.patch(
            "/api/invoices/notification-preferences/",
            {"email_enabled": False, "comment_notifications": False},
            format="json",
        )
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        self.assertFalse(patch_res.data["preferences"]["email_enabled"])

        # Verify DB
        pref = UserNotificationPreference.objects.get(user=self.creator_a)
        self.assertFalse(pref.email_enabled)
        self.assertFalse(pref.comment_notifications)

    def test_user_cannot_update_another_users_preferences(self):
        """A user cannot modify another user's preferences."""
        pref_other = UserNotificationPreference.get_or_create_for_user(self.accountant_b)
        pref_other.email_enabled = True
        pref_other.save()

        self.client.force_authenticate(user=self.creator_a)
        # Attempt to modify another user's preference by passing their ID or data
        self.client.patch(
            "/api/invoices/notification-preferences/",
            {"user": self.accountant_b.id, "email_enabled": False},
            format="json",
        )

        pref_other.refresh_from_db()
        # Other user's preferences remain unchanged
        self.assertTrue(pref_other.email_enabled)

    # -------------------------------------------------------------------------
    # 4. COMPANY ISOLATION & ACTOR EXCLUSION
    # -------------------------------------------------------------------------

    def test_company_isolation_works(self):
        """Users from other companies never receive notifications for an invoice."""
        notify_invoice_event(
            "REQUEST_CHANGES",
            self.invoice,
            actor=self.finance_mgr_a,
            remarks="Review needed.",
        )
        notifs_b = InvoiceNotification.objects.filter(invoice=self.invoice, user=self.accountant_b)
        self.assertFalse(notifs_b.exists())

    def test_actor_exclusion_works(self):
        """Actor is never notified of their own action."""
        notify_invoice_event(
            "SUBMIT_FOR_REVIEW",
            self.invoice,
            actor=self.admin_a,
        )
        admin_notifs = InvoiceNotification.objects.filter(invoice=self.invoice, user=self.admin_a)
        self.assertFalse(admin_notifs.exists())

    # -------------------------------------------------------------------------
    # 5. TRANSACTION SAFETY & FAILURE HANDLING
    # -------------------------------------------------------------------------

    def test_email_failure_does_not_break_invoice_workflow(self):
        """Email sending failure must NOT cause invoice review action to fail."""
        self.client.force_authenticate(user=self.finance_mgr_a)
        with patch("invoices.email_service.InvoiceEmailService.send_notification_email", side_effect=Exception("SMTP Out of service")):
            response = self.client.post(
                f"/api/invoices/{self.invoice.id}/review/",
                {"action": "APPROVE", "notes": "Approved successfully."},
                format="json",
            )
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.invoice.refresh_from_db()
            # Invoice remains APPROVED despite email failure
            self.assertEqual(self.invoice.status, Invoice.Status.APPROVED)

    def test_transaction_failure_does_not_create_notification(self):
        """Transaction rollback ensures no notifications or emails are dispatched."""
        mail.outbox = []
        initial_notif_count = InvoiceNotification.objects.count()

        try:
            with transaction.atomic():
                notify_invoice_event(
                    "APPROVE",
                    self.invoice,
                    actor=self.finance_mgr_a,
                )
                raise IntegrityError("Simulated rollback error")
        except IntegrityError:
            pass

        # Since transaction rolled back, notifications should not exist
        self.assertEqual(InvoiceNotification.objects.count(), initial_notif_count)

    # -------------------------------------------------------------------------
    # 6. NOTIFICATION LINKS & READ/UNREAD APIS
    # -------------------------------------------------------------------------

    def test_notification_links_to_correct_invoice(self):
        """Notification records correctly point to the related invoice."""
        notify_invoice_event(
            "APPROVE",
            self.invoice,
            actor=self.finance_mgr_a,
        )
        notif = InvoiceNotification.objects.filter(invoice=self.invoice).first()
        self.assertIsNotNone(notif)
        self.assertEqual(notif.invoice.id, self.invoice.id)
        self.assertEqual(notif.invoice.invoice_number, "INV-2026-9042")

    def test_read_unread_functionality_works(self):
        """Mark single and mark all notifications as read works correctly."""
        notif = InvoiceNotification.objects.create(
            user=self.creator_a,
            invoice=self.invoice,
            actor=self.finance_mgr_a,
            event=InvoiceNotification.Event.APPROVED,
            title="Invoice Approved",
            message="Invoice approved.",
        )
        self.assertFalse(notif.read)

        self.client.force_authenticate(user=self.creator_a)

        # Mark single as read
        patch_res = self.client.patch(f"/api/invoices/notifications/{notif.id}/read/")
        self.assertEqual(patch_res.status_code, status.HTTP_200_OK)
        notif.refresh_from_db()
        self.assertTrue(notif.read)
        self.assertIsNotNone(notif.read_at)

        # Create another unread notification
        notif2 = InvoiceNotification.objects.create(
            user=self.creator_a,
            invoice=self.invoice,
            actor=self.finance_mgr_a,
            event=InvoiceNotification.Event.MARK_PAID,
            title="Invoice Paid",
            message="Invoice marked as paid.",
        )
        self.assertFalse(notif2.read)

        # Mark all as read
        all_res = self.client.patch("/api/invoices/notifications/read-all/")
        self.assertEqual(all_res.status_code, status.HTTP_200_OK)
        notif2.refresh_from_db()
        self.assertTrue(notif2.read)
