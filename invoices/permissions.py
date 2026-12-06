"""
Role-Based Access Control and Company Isolation Permissions for AI Invoice Assistant.
"""
from rest_framework import permissions
from rest_framework.exceptions import PermissionDenied, NotFound, NotAuthenticated
from accounts.models import User


def check_invoice_company_access(user, invoice):
    """
    Strict company multi-tenant isolation for invoices:
    - If unauthenticated, raises NotAuthenticated (401).
    - If superuser or platform super admin, cross-company access allowed.
    - If non-superuser attempts to access another company's invoice, raises NotFound (404)
      to prevent resource discovery or enumeration.
    """
    if not user or not user.is_authenticated:
        raise NotAuthenticated("Authentication credentials were not provided.")
    if user.is_superuser or getattr(user, "is_super_admin", False):
        return

    user_company_id = getattr(user, "company_id", None)
    invoice_company_id = getattr(invoice, "company_id", None)
    if not user_company_id:
        if invoice.created_by_id != user.id or invoice_company_id is not None:
            raise NotFound("Invoice not found.")
        return
    if user_company_id != invoice_company_id:
        raise NotFound("Invoice not found.")


def check_document_company_access(user, document):
    """
    Strict company multi-tenant isolation for invoice documents:
    - If unauthenticated, raises NotAuthenticated (401).
    - If superuser or platform super admin, allowed.
    - If non-superuser attempts cross-company access, raises NotFound (404).
    """
    if not user or not user.is_authenticated:
        raise NotAuthenticated("Authentication credentials were not provided.")
    if user.is_superuser or getattr(user, "is_super_admin", False):
        return

    user_company_id = getattr(user, "company_id", None)
    if not user_company_id:
        # User not assigned to a company: can only view own uploaded document
        if document.uploaded_by_id != user.id:
            raise NotFound("Document not found.")
        return

    if document.invoice:
        invoice_company_id = getattr(document.invoice, "company_id", None)
        if invoice_company_id and user_company_id != invoice_company_id:
            raise NotFound("Document not found.")
        if invoice_company_id is None and document.uploaded_by:
            uploader_company_id = getattr(document.uploaded_by, "company_id", None)
            if uploader_company_id and user_company_id != uploader_company_id:
                raise NotFound("Document not found.")
    elif document.uploaded_by:
        uploader_company_id = getattr(document.uploaded_by, "company_id", None)
        if uploader_company_id and user_company_id != uploader_company_id:
            raise NotFound("Document not found.")
    else:
        raise NotFound("Document not found.")


def can_user_review_action(user, action: str) -> bool:
    """
    Validates if user role is authorized to perform a review action:
    - APPROVE, REJECT, MARK_PAID: ADMIN, FINANCE_MANAGER
    - REQUEST_CHANGES, SUBMIT_FOR_REVIEW: ADMIN, FINANCE_MANAGER, ACCOUNTANT
    - AUDITOR, VIEWER: Read-only, cannot perform any review action
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True

    role = getattr(user, "role", User.Role.ACCOUNTANT)
    action_upper = (action or "").upper()

    if action_upper in ("APPROVE", "REJECT", "MARK_PAID"):
        return role in (User.Role.ADMIN, User.Role.FINANCE_MANAGER)
    elif action_upper in ("REQUEST_CHANGES", "SUBMIT_FOR_REVIEW"):
        return role in (User.Role.ADMIN, User.Role.FINANCE_MANAGER, User.Role.ACCOUNTANT)
    return False


def can_user_correct_invoice(user) -> bool:
    """
    Validates if user role is authorized to correct invoice fields and line items:
    - ADMIN, FINANCE_MANAGER, ACCOUNTANT: Allowed
    - AUDITOR, VIEWER: Forbidden (Read-only)
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    role = getattr(user, "role", User.Role.ACCOUNTANT)
    return role in (User.Role.ADMIN, User.Role.FINANCE_MANAGER, User.Role.ACCOUNTANT)


def can_user_create_or_edit_invoice(user) -> bool:
    """
    Validates if user role is authorized to create or edit invoices:
    - ADMIN, FINANCE_MANAGER, ACCOUNTANT: Allowed
    - AUDITOR, VIEWER: Forbidden (Read-only)
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    role = getattr(user, "role", User.Role.ACCOUNTANT)
    return role in (User.Role.ADMIN, User.Role.FINANCE_MANAGER, User.Role.ACCOUNTANT)


def can_user_delete_invoice(user) -> bool:
    """
    Validates if user is authorized to delete invoices:
    - Only ADMIN (and superusers)
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    role = getattr(user, "role", User.Role.ACCOUNTANT)
    return role == User.Role.ADMIN


def can_user_upload_or_process_document(user) -> bool:
    """
    Validates if user role is authorized to upload or trigger AI processing on documents:
    - ADMIN, FINANCE_MANAGER, ACCOUNTANT: Allowed
    - AUDITOR, VIEWER: Forbidden (Read-only)
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    role = getattr(user, "role", User.Role.ACCOUNTANT)
    return role in (User.Role.ADMIN, User.Role.FINANCE_MANAGER, User.Role.ACCOUNTANT)


def can_user_delete_document(user) -> bool:
    """
    Validates if user role is authorized to delete invoice documents:
    - ADMIN, FINANCE_MANAGER: Allowed
    - ACCOUNTANT, AUDITOR, VIEWER: Forbidden
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    role = getattr(user, "role", User.Role.ACCOUNTANT)
    return role in (User.Role.ADMIN, User.Role.FINANCE_MANAGER)


def can_user_override_po_discrepancies(user) -> bool:
    """
    Validates if user role is authorized to override PO discrepancies:
    - ADMIN, FINANCE_MANAGER: Allowed
    - ACCOUNTANT, AUDITOR, VIEWER: Forbidden
    """
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    role = getattr(user, "role", User.Role.ACCOUNTANT)
    return role in (User.Role.ADMIN, User.Role.FINANCE_MANAGER)
