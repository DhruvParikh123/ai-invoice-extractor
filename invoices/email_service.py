import logging
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils.html import strip_tags

logger = logging.getLogger(__name__)


def _get_status_display(status_val):
    if not status_val:
        return ""
    # Map raw enum to human readable title
    clean = str(status_val).replace("_", " ").title()
    if clean.upper() == "PAID":
        return "Paid"
    if clean.upper() == "APPROVED":
        return "Approved"
    if clean.upper() == "REJECTED":
        return "Rejected"
    if clean.upper() in ("REQUEST CHANGES", "CHANGES REQUESTED"):
        return "Changes Requested"
    if clean.upper() == "PENDING APPROVAL":
        return "Pending Approval"
    return clean


class InvoiceEmailService:
    """
    Service responsible for constructing and dispatching transactional
    invoice workflow and collaboration emails.
    """

    @classmethod
    def send_notification_email(
        cls,
        recipient,
        invoice,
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
        Sends an email notification to the specified recipient.
        Catches and logs all errors safely so caller never fails.
        """
        if not recipient or not getattr(recipient, "email", None):
            logger.debug("Skipping email for user %s: no email address configured.", getattr(recipient, "username", "Unknown"))
            return False

        # Check user notification preferences
        pref = getattr(recipient, "notification_preferences", None)
        if pref and not pref.should_send_email(event):
            logger.debug("Skipping email for user %s: preference disabled for event %s.", recipient.username, event)
            return False

        try:
            frontend_base = getattr(settings, "FRONTEND_URL", "http://localhost:8000").rstrip("/")
            invoice_url = f"{frontend_base}/invoices/{invoice.id}/"
            preferences_url = f"{frontend_base}/dashboard/?tab=settings"

            recipient_name = recipient.get_full_name() or recipient.username
            vendor_name = invoice.vendor.name if invoice.vendor else "Unknown Vendor"
            actor_name = actor.get_full_name() or actor.username if actor else "System"

            # Format total amount
            if invoice.total_amount is not None:
                currency = invoice.currency or "USD"
                total_formatted = f"{currency} {invoice.total_amount:,.2f}"
            else:
                total_formatted = ""

            prev_status_disp = _get_status_display(previous_status)
            new_status_disp = _get_status_display(new_status or invoice.status)

            # Determine subject and templates based on event
            event_upper = str(event).upper()
            if event_upper == "REQUEST_CHANGES":
                subject = f"Invoice #{invoice.invoice_number} Changes Requested"
                html_template = "emails/invoices/invoice_request_changes.html"
                txt_template = "emails/invoices/invoice_request_changes.txt"
                context = {
                    "recipient_name": recipient_name,
                    "invoice_number": invoice.invoice_number,
                    "vendor_name": vendor_name,
                    "actor_name": actor_name,
                    "remarks": remarks or notes or message,
                    "previous_status": prev_status_disp,
                    "new_status": new_status_disp,
                    "total_formatted": total_formatted,
                    "invoice_url": invoice_url,
                    "preferences_url": preferences_url,
                }
            elif event_upper in ("COMMENT", "REPLY", "MENTION"):
                comment_type = "Mention" if event_upper == "MENTION" else ("Reply" if event_upper == "REPLY" else "Comment")
                subject = f"{comment_type} on Invoice #{invoice.invoice_number}"
                html_template = "emails/invoices/invoice_comment.html"
                txt_template = "emails/invoices/invoice_comment.txt"
                comment_text = comment.message if comment else (remarks or notes or message)
                context = {
                    "recipient_name": recipient_name,
                    "invoice_number": invoice.invoice_number,
                    "vendor_name": vendor_name,
                    "actor_name": actor_name,
                    "comment_text": comment_text,
                    "comment_type": comment_type,
                    "invoice_url": invoice_url,
                    "preferences_url": preferences_url,
                }
            else:
                # Status changed (APPROVED, REJECTED, SUBMIT_FOR_REVIEW, MARK_PAID, CORRECTION)
                action_word = _get_status_display(event_upper)
                if event_upper in ("APPROVE", "APPROVED"):
                    subject = f"Invoice {invoice.invoice_number} Approved"
                    event_title = "Approved"
                elif event_upper in ("REJECT", "REJECTED"):
                    subject = f"Invoice {invoice.invoice_number} Rejected"
                    event_title = "Rejected"
                elif event_upper in ("SUBMIT_FOR_REVIEW",):
                    subject = f"Invoice {invoice.invoice_number} Submitted for Review"
                    event_title = "Submitted for Review"
                elif event_upper in ("MARK_PAID", "PAID"):
                    subject = f"Invoice {invoice.invoice_number} Marked as Paid"
                    event_title = "Marked as Paid"
                elif event_upper in ("CORRECTION",):
                    subject = f"Invoice {invoice.invoice_number} Corrected"
                    event_title = "Corrected"
                else:
                    subject = f"Invoice {invoice.invoice_number} - {title}"
                    event_title = action_word

                html_template = "emails/invoices/invoice_status_changed.html"
                txt_template = "emails/invoices/invoice_status_changed.txt"
                context = {
                    "recipient_name": recipient_name,
                    "invoice_number": invoice.invoice_number,
                    "vendor_name": vendor_name,
                    "actor_name": actor_name,
                    "event_title": event_title,
                    "previous_status": prev_status_disp,
                    "new_status": new_status_disp,
                    "total_formatted": total_formatted,
                    "comment": comment.message if comment else None,
                    "notes": notes,
                    "remarks": remarks,
                    "reason": reason,
                    "invoice_url": invoice_url,
                    "preferences_url": preferences_url,
                }

            html_content = render_to_string(html_template, context)
            try:
                text_content = render_to_string(txt_template, context)
            except Exception:
                text_content = strip_tags(html_content)

            conn = None
            try:
                from super_admin.models import PlatformSetting
                s = PlatformSetting.get_settings()
                from_email = s.default_from_email or getattr(settings, "DEFAULT_FROM_EMAIL", "AI Invoice Assistant <noreply@ai-invoice-assistant.local>")
                b_type = (s.email_backend_type or "").upper()
                from django.core.mail import get_connection
                if b_type == "CONSOLE":
                    conn = get_connection("django.core.mail.backends.console.EmailBackend")
                elif b_type == "IN_MEMORY":
                    conn = get_connection("django.core.mail.backends.locmem.EmailBackend")
                elif b_type == "SMTP" and s.smtp_host and "locmem" not in getattr(settings, "EMAIL_BACKEND", ""):
                    conn = get_connection(
                        backend="django.core.mail.backends.smtp.EmailBackend",
                        host=s.smtp_host,
                        port=s.smtp_port or 587,
                        username=s.smtp_username or "",
                        password=s.smtp_password or "",
                        use_tls=s.smtp_use_tls,
                        use_ssl=s.smtp_use_ssl,
                    )
            except Exception:
                from_email = getattr(settings, "DEFAULT_FROM_EMAIL", "AI Invoice Assistant <noreply@ai-invoice-assistant.local>")

            email_msg = EmailMultiAlternatives(
                subject=subject,
                body=text_content,
                from_email=from_email,
                to=[recipient.email],
                connection=conn,
            )
            email_msg.attach_alternative(html_content, "text/html")
            email_msg.send(fail_silently=False)

            logger.info("Sent %s email to %s for invoice #%s", event, recipient.email, invoice.invoice_number)
            return True

        except Exception as exc:
            logger.error("Failed to send notification email to %s for invoice #%s: %s", getattr(recipient, 'email', 'unknown'), getattr(invoice, 'invoice_number', 'unknown'), exc, exc_info=True)
            return False
