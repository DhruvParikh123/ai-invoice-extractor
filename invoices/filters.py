import datetime
from decimal import Decimal, InvalidOperation
from typing import Optional, Dict, Any, List

from django.db import models
from django.db.models import Q
from django.utils import timezone

from invoices.models import Invoice


def parse_decimal_safe(val: Any) -> Optional[Decimal]:
    """
    Safely converts a value to Decimal.
    Returns None if value is empty, invalid, or cannot be parsed.
    Guarantees no floating-point arithmetic errors for financial numbers.
    """
    if val is None:
        return None
    val_str = str(val).strip()
    if not val_str:
        return None
    try:
        return Decimal(val_str)
    except (InvalidOperation, TypeError, ValueError):
        return None


def parse_date_safe(val: Any) -> Optional[datetime.date]:
    """
    Safely parse YYYY-MM-DD date, return None if invalid or empty.
    """
    if not val:
        return None
    if isinstance(val, datetime.date):
        return val
    val_str = str(val).strip()
    if not val_str:
        return None
    try:
        return datetime.datetime.strptime(val_str, "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def get_date_preset_range(preset_name: str) -> tuple[Optional[datetime.date], Optional[datetime.date]]:
    """
    Returns (start_date, end_date) for a given quick date option:
    - today
    - this_week
    - this_month
    - last_month
    - this_year
    Uses timezone-aware current date.
    """
    preset = str(preset_name).lower().strip().replace("-", "_").replace(" ", "_")
    today = timezone.now().date()

    if preset == "today":
        return today, today

    elif preset in ("this_week", "week"):
        start_week = today - datetime.timedelta(days=today.weekday())
        end_week = start_week + datetime.timedelta(days=6)
        return start_week, end_week

    elif preset in ("this_month", "month"):
        start_month = today.replace(day=1)
        # Next month calculation
        next_month_year = today.year + (1 if today.month == 12 else 0)
        next_month_num = 1 if today.month == 12 else today.month + 1
        end_month = datetime.date(next_month_year, next_month_num, 1) - datetime.timedelta(days=1)
        return start_month, end_month

    elif preset in ("last_month", "prev_month"):
        first_this_month = today.replace(day=1)
        last_day_prev_month = first_this_month - datetime.timedelta(days=1)
        first_prev_month = last_day_prev_month.replace(day=1)
        return first_prev_month, last_day_prev_month

    elif preset in ("this_year", "year"):
        start_year = datetime.date(today.year, 1, 1)
        end_year = datetime.date(today.year, 12, 31)
        return start_year, end_year

    return None, None


SORT_FIELDS_WHITELIST = {
    "invoice_date": "invoice_date",
    "-invoice_date": "-invoice_date",
    "due_date": "due_date",
    "-due_date": "-due_date",
    "total_amount": "total_amount",
    "-total_amount": "-total_amount",
    "vendor": "vendor__name",
    "-vendor": "-vendor__name",
    "vendor__name": "vendor__name",
    "-vendor__name": "-vendor__name",
    "vendor_name": "vendor__name",
    "-vendor_name": "-vendor__name",
    "ai_confidence": "ai_confidence_score",
    "-ai_confidence": "-ai_confidence_score",
    "ai_confidence_score": "ai_confidence_score",
    "-ai_confidence_score": "-ai_confidence_score",
    "created_at": "created_at",
    "-created_at": "-created_at",
    "status": "status",
    "-status": "-status",
    "invoice_number": "invoice_number",
    "-invoice_number": "-invoice_number",
}


def apply_advanced_invoice_filters(
    queryset: models.QuerySet,
    user=None,
    params: Optional[Any] = None,
    company=None,
) -> models.QuerySet:
    """
    Applies comprehensive, company-isolated search and reporting filters
    to an Invoice queryset.

    Reusable across:
    1. REST API endpoint GET /api/invoices/
    2. Accounts dashboard invoices table (HTML view)
    3. Step 30 reporting & export service (get_reporting_base_queryset)

    Supported filter parameters:
    - search: invoice number, vendor name, vendor code, vendor tax ID, invoice notes, item description, item code/SKU
    - status: single status or multi-status (comma-separated or list)
    - vendor_id / vendor: vendor id, multiple vendor ids, or vendor name
    - date_from, date_to: invoice date range
    - date_preset: today, this_week, this_month, last_month, this_year
    - due_date_from, due_date_to: payment due date range
    - min_amount, max_amount: decimal-safe total amount range
    - currency: 3-letter currency code (e.g. USD, EUR, INR)
    - min_confidence, max_confidence: AI confidence score range (0-100)
    - confidence_tier / ai_confidence: 'high' (>=90), 'medium' (70-89), 'low' (<70)
    - anomaly: 'all', 'true' / 'with', 'false' / 'without'
    - validation_status: 'passed', 'warning', 'failed'
    - payment_status: 'paid', 'unpaid', 'overdue'
    - overdue: 'true' / '1' / 'yes'
    - sort / ordering: strictly whitelisted sorting keys
    """
    if params is None:
        params = {}

    def get_param(key: str, default=None):
        if hasattr(params, "getlist"):
            # Multi-value capable (QueryDict)
            val = params.get(key, default)
            return val
        elif isinstance(params, dict):
            return params.get(key, default)
        return default

    def get_param_list(key: str) -> List[str]:
        if hasattr(params, "getlist"):
            vals = params.getlist(key)
            if vals:
                # Could be ['APPROVED,PAID'] or ['APPROVED', 'PAID']
                flattened = []
                for v in vals:
                    flattened.extend([s.strip() for s in str(v).split(",") if s.strip()])
                return flattened
        val = get_param(key)
        if val is not None:
            if isinstance(val, (list, tuple)):
                return [str(s).strip() for s in val if str(s).strip()]
            return [s.strip() for s in str(val).split(",") if s.strip()]
        return []

    # =========================================================================
    # 1. Multi-Company Tenancy Isolation
    # =========================================================================
    user_company = getattr(user, "company", None) or company
    user_company_id = getattr(user_company, "id", None) if user_company else getattr(user, "company_id", None)

    is_super = bool(getattr(user, "is_superuser", False) or getattr(user, "is_super_admin", False))
    if user and getattr(user, "is_authenticated", False) and not is_super:
        if user_company_id:
            queryset = queryset.filter(company_id=user_company_id)
        else:
            queryset = queryset.filter(created_by=user)
    elif user_company_id:
        queryset = queryset.filter(company_id=user_company_id)
    elif company:
        queryset = queryset.filter(company=company)

    # Superusers and Super Admins may explicitly filter by company if provided
    company_filter = get_param("company") or get_param("company_id")
    if company_filter and is_super:
        if str(company_filter).isdigit():
            queryset = queryset.filter(company_id=int(company_filter))

    needs_distinct = False

    # =========================================================================
    # 2. Advanced Search Query
    # Search across: invoice number, vendor name, vendor code, vendor tax ID,
    # notes, item description, item code/SKU
    # =========================================================================
    search_q = get_param("search") or get_param("q")
    if search_q:
        search_term = str(search_q).strip()
        if search_term:
            queryset = queryset.filter(
                Q(invoice_number__icontains=search_term)
                | Q(vendor__name__icontains=search_term)
                | Q(vendor__vendor_code__icontains=search_term)
                | Q(vendor__tax_id__icontains=search_term)
                | Q(notes__icontains=search_term)
                | Q(items__description__icontains=search_term)
                | Q(items__item_code__icontains=search_term)
            )
            needs_distinct = True

    # =========================================================================
    # 3. Status Filter (Single or Multi-Select)
    # Exact existing Invoice.Status choices
    # =========================================================================
    status_inputs = get_param_list("status") or get_param_list("statuses")
    if status_inputs:
        valid_statuses = []
        valid_choice_values = {choice[0].upper(): choice[0] for choice in Invoice.Status.choices}
        # Add alias for REQUEST_CHANGES <-> CHANGES_REQUESTED
        valid_choice_values["CHANGES_REQUESTED"] = Invoice.Status.REQUEST_CHANGES

        for s in status_inputs:
            s_clean = s.upper().strip()
            if s_clean == "ALL":
                valid_statuses = []
                break
            if s_clean in valid_choice_values:
                valid_statuses.append(valid_choice_values[s_clean])

        if valid_statuses:
            queryset = queryset.filter(status__in=list(set(valid_statuses)))

    # =========================================================================
    # 4. Vendor Filter
    # Specific vendor (ID), multiple vendors (IDs), or vendor name
    # =========================================================================
    vendor_inputs = get_param_list("vendor_id") or get_param_list("vendor") or get_param_list("vendors")
    if vendor_inputs:
        # Check if they are all IDs or text
        numeric_ids = []
        text_names = []
        for v in vendor_inputs:
            v_str = str(v).strip()
            if v_str.upper() == "ALL" or not v_str:
                continue
            if v_str.isdigit():
                numeric_ids.append(int(v_str))
            else:
                text_names.append(v_str)

        if numeric_ids and text_names:
            queryset = queryset.filter(Q(vendor_id__in=numeric_ids) | Q(vendor__name__icontains=text_names[0]))
        elif numeric_ids:
            if len(numeric_ids) == 1:
                queryset = queryset.filter(vendor_id=numeric_ids[0])
            else:
                queryset = queryset.filter(vendor_id__in=numeric_ids)
        elif text_names:
            q_names = Q()
            for name in text_names:
                q_names |= Q(vendor__name__icontains=name)
            queryset = queryset.filter(q_names)

    # =========================================================================
    # 5. Date Filters (Invoice Date & Presets)
    # Supports: date_from, date_to, and date_preset (Today, This Week, This Month, Last Month, This Year)
    # =========================================================================
    date_preset = get_param("date_preset") or get_param("quick_date") or get_param("period")
    if date_preset:
        p_from, p_to = get_date_preset_range(date_preset)
        if p_from:
            queryset = queryset.filter(invoice_date__gte=p_from)
        if p_to:
            queryset = queryset.filter(invoice_date__lte=p_to)
    else:
        d_from = (
            get_param("date_from")
            or get_param("invoice_date_from")
            or get_param("start_date")
            or get_param("invoice_date_after")
        )
        d_to = (
            get_param("date_to")
            or get_param("invoice_date_to")
            or get_param("end_date")
            or get_param("invoice_date_before")
        )
        parsed_d_from = parse_date_safe(d_from)
        parsed_d_to = parse_date_safe(d_to)
        if parsed_d_from:
            queryset = queryset.filter(invoice_date__gte=parsed_d_from)
        if parsed_d_to:
            queryset = queryset.filter(invoice_date__lte=parsed_d_to)

    # =========================================================================
    # 6. Due Date Filters (Due Date From / To)
    # =========================================================================
    due_from = get_param("due_date_from") or get_param("due_from")
    due_to = get_param("due_date_to") or get_param("due_to")
    parsed_due_from = parse_date_safe(due_from)
    parsed_due_to = parse_date_safe(due_to)
    if parsed_due_from:
        queryset = queryset.filter(due_date__gte=parsed_due_from)
    if parsed_due_to:
        queryset = queryset.filter(due_date__lte=parsed_due_to)

    # =========================================================================
    # 7. Amount Filters (Min Amount / Max Amount)
    # Decimal-safe filtering (no floats)
    # =========================================================================
    min_amt = get_param("min_amount") or get_param("amount_min") or get_param("total_min")
    max_amt = get_param("max_amount") or get_param("amount_max") or get_param("total_max")
    parsed_min_amt = parse_decimal_safe(min_amt)
    parsed_max_amt = parse_decimal_safe(max_amt)
    if parsed_min_amt is not None:
        queryset = queryset.filter(total_amount__gte=parsed_min_amt)
    if parsed_max_amt is not None:
        queryset = queryset.filter(total_amount__lte=parsed_max_amt)

    # =========================================================================
    # 8. Currency Filter
    # Exact case-insensitive match (e.g. USD, EUR, INR)
    # =========================================================================
    currency_param = get_param("currency")
    if currency_param:
        curr_str = str(currency_param).strip().upper()
        if curr_str and curr_str != "ALL":
            queryset = queryset.filter(currency__iexact=curr_str)

    # =========================================================================
    # 9. AI Confidence Filter
    # Minimum / Maximum AI Confidence + High / Medium / Low Categories
    # =========================================================================
    min_conf = get_param("min_confidence") or get_param("confidence_min")
    max_conf = get_param("max_confidence") or get_param("confidence_max")
    parsed_min_conf = parse_decimal_safe(min_conf)
    parsed_max_conf = parse_decimal_safe(max_conf)
    if parsed_min_conf is not None:
        queryset = queryset.filter(ai_confidence_score__gte=parsed_min_conf)
    if parsed_max_conf is not None:
        queryset = queryset.filter(ai_confidence_score__lte=parsed_max_conf)

    conf_tier = get_param("confidence_tier") or get_param("confidence_category") or get_param("ai_confidence")
    if conf_tier:
        tier_str = str(conf_tier).strip().lower()
        if tier_str == "high":
            queryset = queryset.filter(ai_confidence_score__gte=Decimal("90.00"))
        elif tier_str == "medium":
            queryset = queryset.filter(
                ai_confidence_score__gte=Decimal("70.00"),
                ai_confidence_score__lt=Decimal("90.00"),
            )
        elif tier_str == "low":
            queryset = queryset.filter(ai_confidence_score__lt=Decimal("70.00"))

    # =========================================================================
    # 10. AI Anomaly Filter
    # All / With Anomalies / Without Anomalies
    # =========================================================================
    anomaly_param = get_param("anomaly") or get_param("ai_anomaly") or get_param("ai_anomaly_detected")
    if anomaly_param is not None:
        anom_str = str(anomaly_param).strip().lower()
        if anom_str in ("true", "1", "yes", "with", "with_anomalies"):
            queryset = queryset.filter(ai_anomaly_detected=True)
        elif anom_str in ("false", "0", "no", "without", "without_anomalies"):
            queryset = queryset.filter(ai_anomaly_detected=False)

    # =========================================================================
    # 11. Validation Filter (Passed / Warning / Failed)
    # Uses persistent AI audit metrics & statuses:
    # - Passed: No anomalies, confidence >= 70%, not rejected
    # - Warning: Anomaly present OR confidence between 50% and 70%
    # - Failed: Confidence < 50% OR status = REJECTED
    # =========================================================================
    validation_param = get_param("validation_status") or get_param("validation")
    if validation_param:
        val_str = str(validation_param).strip().lower()
        if val_str == "passed":
            queryset = queryset.filter(
                Q(ai_anomaly_detected=False)
                & (Q(ai_confidence_score__gte=Decimal("70.00")) | Q(ai_confidence_score__isnull=True))
                & ~Q(status=Invoice.Status.REJECTED)
            )
        elif val_str == "warning":
            queryset = queryset.filter(
                Q(ai_anomaly_detected=True)
                | (Q(ai_confidence_score__lt=Decimal("70.00")) & Q(ai_confidence_score__gte=Decimal("50.00")))
            )
        elif val_str == "failed":
            queryset = queryset.filter(
                Q(ai_confidence_score__lt=Decimal("50.00")) | Q(status=Invoice.Status.REJECTED)
            )

    # =========================================================================
    # 12. Payment / Due Status & Overdue Filter
    # - Paid: status = PAID
    # - Unpaid: status != PAID
    # - Overdue: due_date < today AND status != PAID AND status != REJECTED
    # A PAID or REJECTED invoice will never appear as overdue.
    # =========================================================================
    today_date = timezone.now().date()
    payment_status = get_param("payment_status") or get_param("due_status")
    overdue_param = get_param("overdue")

    is_overdue_requested = (
        (payment_status and str(payment_status).strip().lower() == "overdue")
        or (overdue_param is not None and str(overdue_param).strip().lower() in ("true", "1", "yes"))
    )

    if is_overdue_requested:
        queryset = queryset.filter(
            due_date__lt=today_date
        ).exclude(
            status__in=[Invoice.Status.PAID, Invoice.Status.REJECTED]
        )
    elif payment_status:
        p_status_str = str(payment_status).strip().lower()
        if p_status_str == "paid":
            queryset = queryset.filter(status=Invoice.Status.PAID)
        elif p_status_str == "unpaid":
            queryset = queryset.exclude(status=Invoice.Status.PAID)

    # =========================================================================
    # 13. Sorting / Ordering (Strict Whitelist against field injection)
    # =========================================================================
    sort_param = get_param("sort") or get_param("ordering")
    if sort_param:
        sort_tokens = [s.strip() for s in str(sort_param).split(",") if s.strip()]
        valid_order_fields = []
        for token in sort_tokens:
            if token in SORT_FIELDS_WHITELIST:
                valid_order_fields.append(SORT_FIELDS_WHITELIST[token])

        if valid_order_fields:
            # Append -created_at tie-breaker
            if "-created_at" not in valid_order_fields and "created_at" not in valid_order_fields:
                valid_order_fields.append("-created_at")
            queryset = queryset.order_by(*valid_order_fields)
        else:
            queryset = queryset.order_by("-invoice_date", "-created_at")
    else:
        # Default order
        queryset = queryset.order_by("-invoice_date", "-created_at")

    if needs_distinct:
        queryset = queryset.distinct()

    return queryset
