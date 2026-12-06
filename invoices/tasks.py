import logging
from typing import Optional, Dict, Any

from celery import shared_task
from django.contrib.auth import get_user_model

from invoices.models import Invoice, InvoiceComment
from invoices.email_service import InvoiceEmailService

logger = logging.getLogger(__name__)


@shared_task(
    bind=True,
    max_retries=3,
    default_retry_delay=10,
    name="invoices.tasks.send_invoice_notification_email_task",
    ignore_result=True,
)
def send_invoice_notification_email_task(
    self,
    recipient_id: int,
    invoice_id: int,
    event: str,
    title: str,
    message: str,
    actor_id: Optional[int] = None,
    comment_id: Optional[int] = None,
    previous_status: Optional[str] = None,
    new_status: Optional[str] = None,
    remarks: Optional[str] = None,
    reason: Optional[str] = None,
    notes: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Celery background task for sending transactional invoice emails.
    Reuses existing InvoiceEmailService.send_notification_email.
    The invoice action itself must never fail because an email failed.
    """
    task_id = self.request.id or "sync"
    logger.info(
        f"[Celery Task {task_id}] Sending email notification: event={event}, invoice_id={invoice_id}, recipient_id={recipient_id}"
    )

    User = get_user_model()
    recipient = User.objects.filter(pk=recipient_id).first()
    if not recipient or not recipient.email:
        logger.warning(f"[Celery Task {task_id}] Recipient #{recipient_id} not found or has no email address.")
        return {"success": False, "error": "Recipient not found or has no email."}

    invoice = Invoice.objects.select_related("vendor", "company", "created_by").filter(pk=invoice_id).first()
    if not invoice:
        logger.warning(f"[Celery Task {task_id}] Invoice #{invoice_id} not found.")
        return {"success": False, "error": "Invoice not found."}

    actor = User.objects.filter(pk=actor_id).first() if actor_id else None
    comment = InvoiceComment.objects.filter(pk=comment_id).first() if comment_id else None

    try:
        sent = InvoiceEmailService.send_notification_email(
            recipient=recipient,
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
        logger.info(f"[Celery Task {task_id}] Email dispatch result for recipient #{recipient_id}: {sent}")
        return {"success": bool(sent), "recipient_id": recipient_id, "invoice_id": invoice_id}

    except Exception as exc:
        logger.error(
            f"[Celery Task {task_id}] Error sending email to #{recipient_id}: {exc}",
            exc_info=True,
        )
        if self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=self.default_retry_delay * (self.request.retries + 1))
        return {"success": False, "error": str(exc), "recipient_id": recipient_id, "invoice_id": invoice_id}
