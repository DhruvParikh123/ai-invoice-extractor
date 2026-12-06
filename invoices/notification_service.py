import logging
from django.contrib.auth import get_user_model
from django.db import transaction
# pyrefly: ignore [missing-import]
from .models import Invoice, InvoiceNotification, InvoiceComment, UserNotificationPreference
from .email_service import InvoiceEmailService

logger = logging.getLogger(__name__)


def get_invoice_notification_users(invoice, roles=None, exclude_user_id=None):
    """
    Retrieves active, company-isolated users eligible for invoice notifications.
    Strictly enforces company tenancy: users from another company are never returned.
    """
    if not invoice or not invoice.company:
        return []
    User = get_user_model()
    qs = User.objects.filter(company=invoice.company, is_active=True)
    if roles:
        qs = qs.filter(role__in=roles)
    if exclude_user_id:
        qs = qs.exclude(id=exclude_user_id)
    return list(qs)


def get_company_users_by_roles(company, roles, exclude_user_id=None):
    """
    Returns active users from a specific company matching the given roles.
    Excludes the actor user ID if provided.
    Preserved for backward-compatibility with existing calls.
    """
    if not company:
        return []
    User = get_user_model()
    qs = User.objects.filter(company=company, role__in=roles, is_active=True)
    if exclude_user_id:
        qs = qs.exclude(id=exclude_user_id)
    return list(qs)


def create_notification_records(
    invoice,
    recipients,
    event,
    title,
    message,
    actor=None,
    comment=None,
    previous_status=None,
    new_status=None,
    remarks=None,
    reason=None,
    notes=None,
):
    """
    Creates InvoiceNotification records and schedules transactional emails for recipients.
    Deduplicates recipients, strictly enforces company isolation, excludes actor,
    and respects individual user notification preferences (both in-app and email).
    Email sending is scheduled with transaction.on_commit so notifications are never
    sent if the enclosing database transaction fails.
    """
    actor_id = actor.id if actor and getattr(actor, "id", None) else None
    unique_recipients = {}

    for user in recipients:
        if not user or not getattr(user, "id", None) or not getattr(user, "is_active", True):
            continue
        # Exclude actor from receiving notification for their own action
        if actor_id and user.id == actor_id:
            continue
        # Strict company isolation: recipient must match invoice company if invoice has one
        if invoice and invoice.company_id and user.company_id and user.company_id != invoice.company_id:
            logger.warning(
                "Company isolation: user %s (company %s) excluded from invoice #%s (company %s) notification.",
                user.username,
                user.company_id,
                getattr(invoice, "invoice_number", invoice.id),
                invoice.company_id,
            )
            continue
        unique_recipients[user.id] = user

    notifications = []
    for user in unique_recipients.values():
        pref = UserNotificationPreference.get_or_create_for_user(user)

        # 1. In-App Notification (Database record)
        if pref is None or pref.should_send_in_app(event):
            notif = InvoiceNotification.objects.create(
                user=user,
                invoice=invoice,
                actor=actor if actor and getattr(actor, "is_authenticated", False) else None,
                event=event,
                title=title,
                message=message,
                comment=comment,
            )
            notifications.append(notif)
        else:
            logger.debug("In-app notification skipped for user %s due to preferences.", user.username)

        # 2. Email Notification (Transaction safe via Celery background task)
        if (pref is None or pref.should_send_email(event)) and getattr(user, "email", None):
            def _schedule_email(u=user):
                try:
                    from invoices.tasks import send_invoice_notification_email_task
                    send_invoice_notification_email_task.delay(
                        recipient_id=u.id,
                        invoice_id=invoice.id,
                        event=event,
                        title=title,
                        message=message,
                        actor_id=actor_id,
                        comment_id=getattr(comment, "id", None),
                        previous_status=previous_status,
                        new_status=new_status,
                        remarks=remarks,
                        reason=reason,
                        notes=notes,
                    )
                except Exception as exc:
                    # Fallback to direct execution if Celery/broker is unreachable
                    logger.warning("Celery email dispatch failed, falling back to direct send: %s", exc)
                    try:
                        InvoiceEmailService.send_notification_email(
                            recipient=u,
                            invoice=invoice,
                            event=event,
                            title=title,
                            message=message,
                            actor=actor,
                            comment=comment,
                            previous_status=previous_status,
                            new_status=new_status,
                            remarks=remarks,
                            reason=reason,
                            notes=notes,
                        )
                    except Exception as fallback_exc:
                        logger.error("Email dispatch failed safely for %s: %s", u.email, fallback_exc)

            transaction.on_commit(_schedule_email)
        else:
            logger.debug("Email notification skipped for user %s (pref or no email).", user.username)

    return notifications


class InvoiceNotificationService:
    """
    Service responsible for dispatching role-based and collaboration notifications
    for invoice lifecycle and review events.
    """

    @classmethod
    def notify_request_changes(cls, invoice, actor=None, remarks="", previous_status=None, new_status=None):
        """
        Notify invoice creator, accountants, and auditors when changes are requested.
        """
        User = get_user_model()
        roles = [User.Role.ACCOUNTANT, User.Role.AUDITOR]
        recipients = get_invoice_notification_users(invoice, roles, exclude_user_id=actor.id if actor else None)
        if invoice.created_by and invoice.created_by.company_id == invoice.company_id:
            recipients.append(invoice.created_by)

        actor_name = actor.username if actor else "Reviewer"
        title = f"Changes Requested: Invoice #{invoice.invoice_number}"
        message = f"{actor_name} requested changes on Invoice #{invoice.invoice_number}."
        if remarks:
            message += f" Remarks: {remarks}"

        return create_notification_records(
            invoice=invoice,
            recipients=recipients,
            event=InvoiceNotification.Event.REQUEST_CHANGES,
            title=title,
            message=message,
            actor=actor,
            previous_status=previous_status,
            new_status=new_status or Invoice.Status.REQUEST_CHANGES,
            remarks=remarks,
        )

    @classmethod
    def notify_submit_for_review(cls, invoice, actor=None, previous_status=None, new_status=None):
        """
        Notify finance managers and administrators when an invoice is submitted for review.
        """
        User = get_user_model()
        roles = [User.Role.FINANCE_MANAGER, User.Role.ADMIN]
        recipients = get_invoice_notification_users(invoice, roles, exclude_user_id=actor.id if actor else None)

        actor_name = actor.username if actor else "User"
        title = f"Submitted for Review: Invoice #{invoice.invoice_number}"
        message = f"Invoice #{invoice.invoice_number} ({invoice.currency} {invoice.total_amount}) has been submitted for review by {actor_name}."

        return create_notification_records(
            invoice=invoice,
            recipients=recipients,
            event=InvoiceNotification.Event.SUBMIT_FOR_REVIEW,
            title=title,
            message=message,
            actor=actor,
            previous_status=previous_status,
            new_status=new_status or Invoice.Status.PENDING_APPROVAL,
        )

    @classmethod
    def notify_approved(cls, invoice, actor=None, notes="", previous_status=None, new_status=None):
        """
        Notify invoice creator, accountants, and finance managers when invoice is approved.
        """
        User = get_user_model()
        roles = [User.Role.ACCOUNTANT, User.Role.FINANCE_MANAGER]
        recipients = get_invoice_notification_users(invoice, roles, exclude_user_id=actor.id if actor else None)
        if invoice.created_by and invoice.created_by.company_id == invoice.company_id:
            recipients.append(invoice.created_by)

        actor_name = actor.username if actor else "Reviewer"
        title = f"Invoice Approved: #{invoice.invoice_number}"
        message = f"Invoice #{invoice.invoice_number} was approved by {actor_name}."
        if notes:
            message += f" Notes: {notes}"

        return create_notification_records(
            invoice=invoice,
            recipients=recipients,
            event=InvoiceNotification.Event.APPROVED,
            title=title,
            message=message,
            actor=actor,
            previous_status=previous_status,
            new_status=new_status or Invoice.Status.APPROVED,
            notes=notes,
        )

    @classmethod
    def notify_rejected(cls, invoice, actor=None, reason="", previous_status=None, new_status=None):
        """
        Notify invoice creator and accountants when invoice is rejected.
        """
        User = get_user_model()
        roles = [User.Role.ACCOUNTANT]
        recipients = get_invoice_notification_users(invoice, roles, exclude_user_id=actor.id if actor else None)
        if invoice.created_by and invoice.created_by.company_id == invoice.company_id:
            recipients.append(invoice.created_by)

        actor_name = actor.username if actor else "Reviewer"
        title = f"Invoice Rejected: #{invoice.invoice_number}"
        message = f"Invoice #{invoice.invoice_number} was rejected by {actor_name}."
        if reason:
            message += f" Reason: {reason}"

        return create_notification_records(
            invoice=invoice,
            recipients=recipients,
            event=InvoiceNotification.Event.REJECTED,
            title=title,
            message=message,
            actor=actor,
            previous_status=previous_status,
            new_status=new_status or Invoice.Status.REJECTED,
            reason=reason,
        )

    @classmethod
    def notify_mark_paid(cls, invoice, actor=None, notes="", previous_status=None, new_status=None):
        """
        Notify invoice creator, accountants, and finance managers when invoice is marked paid.
        """
        User = get_user_model()
        roles = [User.Role.ACCOUNTANT, User.Role.FINANCE_MANAGER]
        recipients = get_invoice_notification_users(invoice, roles, exclude_user_id=actor.id if actor else None)
        if invoice.created_by and invoice.created_by.company_id == invoice.company_id:
            recipients.append(invoice.created_by)

        actor_name = actor.username if actor else "User"
        title = f"Invoice Paid: #{invoice.invoice_number}"
        message = f"Invoice #{invoice.invoice_number} has been marked as PAID by {actor_name}."
        if notes:
            message += f" Notes: {notes}"

        return create_notification_records(
            invoice=invoice,
            recipients=recipients,
            event=InvoiceNotification.Event.MARK_PAID,
            title=title,
            message=message,
            actor=actor,
            previous_status=previous_status,
            new_status=new_status or Invoice.Status.PAID,
            notes=notes,
        )

    @classmethod
    def notify_correction(cls, invoice, actor=None, notes="", previous_status=None, new_status=None):
        """
        Notify invoice creator and finance managers when corrections are saved.
        """
        User = get_user_model()
        roles = [User.Role.FINANCE_MANAGER, User.Role.AUDITOR]
        recipients = get_invoice_notification_users(invoice, roles, exclude_user_id=actor.id if actor else None)
        if invoice.created_by and invoice.created_by.company_id == invoice.company_id:
            recipients.append(invoice.created_by)

        actor_name = actor.username if actor else "User"
        title = f"Invoice Corrected: #{invoice.invoice_number}"
        message = f"Corrections were applied to Invoice #{invoice.invoice_number} by {actor_name}."
        if notes:
            message += f" Details: {notes}"

        return create_notification_records(
            invoice=invoice,
            recipients=recipients,
            event=InvoiceNotification.Event.CORRECTION,
            title=title,
            message=message,
            actor=actor,
            previous_status=previous_status,
            new_status=new_status or invoice.status,
            notes=notes,
        )

    @classmethod
    def notify_comment(cls, comment, actor=None):
        """
        Notify mentioned users, parent comment author (if reply), and invoice creator of comments.
        """
        invoice = comment.invoice
        actor_name = actor.username if actor else "Someone"
        created_notifications = []
        already_notified_user_ids = set()
        if actor and getattr(actor, "id", None):
            already_notified_user_ids.add(actor.id)

        # 1. Mentions (@username) get MENTION notification
        mentioned_users = list(comment.mentioned_users.all())
        for user in mentioned_users:
            if user.id in already_notified_user_ids:
                continue
            notifs = create_notification_records(
                invoice=invoice,
                recipients=[user],
                event=InvoiceNotification.Event.MENTION,
                title=f"Mentioned in Invoice #{invoice.invoice_number}",
                message=f"{actor_name} mentioned you in a comment on Invoice #{invoice.invoice_number}: \"{comment.message}\"",
                actor=actor,
                comment=comment,
            )
            created_notifications.extend(notifs)
            already_notified_user_ids.add(user.id)

        # 2. Reply to parent comment author
        if comment.parent and comment.parent.user:
            parent_author = comment.parent.user
            if parent_author.id not in already_notified_user_ids:
                notifs = create_notification_records(
                    invoice=invoice,
                    recipients=[parent_author],
                    event=InvoiceNotification.Event.REPLY,
                    title=f"New Reply on Invoice #{invoice.invoice_number}",
                    message=f"{actor_name} replied to your comment on Invoice #{invoice.invoice_number}: \"{comment.message}\"",
                    actor=actor,
                    comment=comment,
                )
                created_notifications.extend(notifs)
                already_notified_user_ids.add(parent_author.id)

        # 3. Invoice creator
        if invoice.created_by and invoice.created_by.id not in already_notified_user_ids:
            notifs = create_notification_records(
                invoice=invoice,
                recipients=[invoice.created_by],
                event=InvoiceNotification.Event.COMMENT,
                title=f"New Comment on Invoice #{invoice.invoice_number}",
                message=f"{actor_name} commented on Invoice #{invoice.invoice_number}: \"{comment.message}\"",
                actor=actor,
                comment=comment,
            )
            created_notifications.extend(notifs)
            already_notified_user_ids.add(invoice.created_by.id)

        return created_notifications


def notify_invoice_event(event_type, invoice, actor=None, **kwargs):
    """
    Notification Event Helper.
    Dispatches to the appropriate InvoiceNotificationService method.
    Supports both action verbs (APPROVE, REJECT) and event names (APPROVED, REJECTED).
    """
    event_key = str(event_type).upper()
    previous_status = kwargs.get("previous_status")
    new_status = kwargs.get("new_status")

    event_map = {
        "REQUEST_CHANGES": lambda: InvoiceNotificationService.notify_request_changes(
            invoice,
            actor=actor,
            remarks=kwargs.get("remarks") or kwargs.get("notes", ""),
            previous_status=previous_status,
            new_status=new_status,
        ),
        "SUBMIT_FOR_REVIEW": lambda: InvoiceNotificationService.notify_submit_for_review(
            invoice,
            actor=actor,
            previous_status=previous_status,
            new_status=new_status,
        ),
        "APPROVE": lambda: InvoiceNotificationService.notify_approved(
            invoice,
            actor=actor,
            notes=kwargs.get("notes", ""),
            previous_status=previous_status,
            new_status=new_status,
        ),
        "APPROVED": lambda: InvoiceNotificationService.notify_approved(
            invoice,
            actor=actor,
            notes=kwargs.get("notes", ""),
            previous_status=previous_status,
            new_status=new_status,
        ),
        "REJECT": lambda: InvoiceNotificationService.notify_rejected(
            invoice,
            actor=actor,
            reason=kwargs.get("reason", ""),
            previous_status=previous_status,
            new_status=new_status,
        ),
        "REJECTED": lambda: InvoiceNotificationService.notify_rejected(
            invoice,
            actor=actor,
            reason=kwargs.get("reason", ""),
            previous_status=previous_status,
            new_status=new_status,
        ),
        "MARK_PAID": lambda: InvoiceNotificationService.notify_mark_paid(
            invoice,
            actor=actor,
            notes=kwargs.get("notes", ""),
            previous_status=previous_status,
            new_status=new_status,
        ),
        "CORRECTION": lambda: InvoiceNotificationService.notify_correction(
            invoice,
            actor=actor,
            notes=kwargs.get("notes", ""),
            previous_status=previous_status,
            new_status=new_status,
        ),
        "COMMENT": lambda: InvoiceNotificationService.notify_comment(
            kwargs.get("comment"),
            actor=actor,
        ),
    }

    handler = event_map.get(event_key)
    if handler:
        return handler()
    logger.warning("Unrecognized invoice notification event type: %s", event_type)
    return []
