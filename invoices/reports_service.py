import datetime
from decimal import Decimal
from typing import Optional, Dict, Any, List

from django.db import models
from django.db.models import Sum, Count, Avg, Q, F
from django.utils import timezone

from invoices.models import Invoice, InvoiceItem
from documents.models import InvoiceDocument
from vendors.models import Vendor
from invoices.currency_converter import convert_currency, get_working_currency


def parse_safe_date(date_str: Optional[str]) -> Optional[datetime.date]:
    """Parse YYYY-MM-DD date safely, return None if invalid or empty."""
    if not date_str:
        return None
    try:
        return datetime.datetime.strptime(str(date_str).strip(), "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def get_reporting_base_queryset(
    user,
    company=None,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    extra_filters: Optional[Any] = None,
) -> models.QuerySet:
    """
    Returns base Invoice queryset with mandatory multi-company tenancy isolation
    and date range filtering on invoice_date, plus optional advanced search & reporting filters.
    """
    user_company = getattr(user, "company", None) or company
    user_company_id = getattr(user_company, "id", None) if user_company else getattr(user, "company_id", None)

    qs = Invoice.objects.select_related("vendor", "company", "created_by")

    if user_company_id:
        qs = qs.filter(company_id=user_company_id)
    elif not (getattr(user, "is_superuser", False) or getattr(user, "is_super_admin", False)):
        qs = qs.filter(created_by=user)
    elif company:
        qs = qs.filter(company=company)

    if date_from:
        qs = qs.filter(invoice_date__gte=date_from)
    if date_to:
        qs = qs.filter(invoice_date__lte=date_to)

    if extra_filters:
        from invoices.filters import apply_advanced_invoice_filters
        qs = apply_advanced_invoice_filters(qs, user=user, params=extra_filters, company=company)

    return qs


def get_invoice_summary_report(
    user,
    company=None,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    extra_filters: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Invoice Summary Report:
      - Total invoices count
      - Total amount, subtotal, tax, discount (grouped by currency to prevent cross-currency summing)
      - Paid amount (status == PAID)
      - Outstanding amount (unpaid, non-rejected)
      - Overdue amount (due_date < today and unpaid)
      - Average invoice amount per currency
    """
    today = timezone.now().date()
    qs = get_reporting_base_queryset(user, company, date_from, date_to, extra_filters=extra_filters)

    total_invoices_count = qs.count()

    # Aggregate by currency to strictly preserve multi-currency accuracy
    currency_aggs = (
        qs.values("currency")
        .annotate(
            count=Count("id"),
            sum_total=Sum("total_amount"),
            sum_subtotal=Sum("subtotal"),
            sum_tax=Sum("tax_amount"),
            sum_discount=Sum("discount_amount"),
            avg_amount=Avg("total_amount"),
            paid_amount=Sum("total_amount", filter=Q(status=Invoice.Status.PAID)),
            outstanding_amount=Sum(
                "total_amount",
                filter=~Q(status__in=[Invoice.Status.PAID, Invoice.Status.REJECTED]),
            ),
            overdue_amount=Sum(
                "total_amount",
                filter=Q(due_date__lt=today) & ~Q(status__in=[Invoice.Status.PAID, Invoice.Status.REJECTED]) & Q(due_date__isnull=False),
            ),
        )
        .order_by("currency")
    )

    company_obj = getattr(user, "company", None) or company
    primary_currency = get_working_currency(user=user, company=company_obj)

    by_currency = {}
    for agg in currency_aggs:
        curr = (agg["currency"] or primary_currency).upper()
        tot = float(agg["sum_total"] or 0)
        sub = float(agg["sum_subtotal"] or 0)
        tax = float(agg["sum_tax"] or 0)
        disc = float(agg["sum_discount"] or 0)
        paid = float(agg["paid_amount"] or 0)
        out = float(agg["outstanding_amount"] or 0)
        ovd = float(agg["overdue_amount"] or 0)
        by_currency[curr] = {
            "currency": curr,
            "count": agg["count"] or 0,
            "total_amount": tot,
            "total_subtotal": sub,
            "total_tax": tax,
            "total_discount": disc,
            "avg_amount": float(agg["avg_amount"] or 0),
            "paid_amount": paid,
            "outstanding_amount": out,
            "overdue_amount": ovd,
            "converted_total_amount": round(convert_currency(tot, curr, primary_currency), 2),
            "base_currency": primary_currency,
        }

    # Calculate multi-currency converted totals into active primary currency
    converted_total = sum(convert_currency(d["total_amount"], curr, primary_currency) for curr, d in by_currency.items())
    converted_subtotal = sum(convert_currency(d["total_subtotal"], curr, primary_currency) for curr, d in by_currency.items())
    converted_tax = sum(convert_currency(d["total_tax"], curr, primary_currency) for curr, d in by_currency.items())
    converted_discount = sum(convert_currency(d["total_discount"], curr, primary_currency) for curr, d in by_currency.items())
    converted_paid = sum(convert_currency(d["paid_amount"], curr, primary_currency) for curr, d in by_currency.items())
    converted_outstanding = sum(convert_currency(d["outstanding_amount"], curr, primary_currency) for curr, d in by_currency.items())
    converted_overdue = sum(convert_currency(d["overdue_amount"], curr, primary_currency) for curr, d in by_currency.items())

    paid_invoices_count = qs.filter(status=Invoice.Status.PAID).count()
    outstanding_invoices_count = qs.exclude(status__in=[Invoice.Status.PAID, Invoice.Status.REJECTED]).count()
    overdue_invoices_count = qs.filter(due_date__lt=today, due_date__isnull=False).exclude(status__in=[Invoice.Status.PAID, Invoice.Status.REJECTED]).count()

    primary_summary = {
        "currency": primary_currency,
        "count": total_invoices_count,
        "total_amount": round(converted_total, 2),
        "total_subtotal": round(converted_subtotal, 2),
        "total_tax": round(converted_tax, 2),
        "total_discount": round(converted_discount, 2),
        "avg_amount": round(converted_total / total_invoices_count, 2) if total_invoices_count > 0 else 0.0,
        "paid_amount": round(converted_paid, 2),
        "outstanding_amount": round(converted_outstanding, 2),
        "overdue_amount": round(converted_overdue, 2),
        "paid_count": paid_invoices_count,
        "outstanding_count": outstanding_invoices_count,
        "overdue_count": overdue_invoices_count,
    }

    return {
        "total_invoices": total_invoices_count,
        "paid_invoices_count": paid_invoices_count,
        "outstanding_invoices_count": outstanding_invoices_count,
        "overdue_invoices_count": overdue_invoices_count,
        "primary_currency": primary_currency,
        "primary_summary": primary_summary,
        "currencies": by_currency,
    }


def get_invoice_status_report(
    user,
    company=None,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    extra_filters: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """
    Status Report:
    Shows invoice counts and monetary amounts grouped by project status choices,
    converted to active working currency.
    """
    qs = get_reporting_base_queryset(user, company, date_from, date_to, extra_filters=extra_filters)
    company_obj = getattr(user, "company", None) or company
    primary_currency = get_working_currency(user=user, company=company_obj)

    status_data = (
        qs.values("status", "currency")
        .annotate(
            count=Count("id"),
            total_amount=Sum("total_amount"),
        )
        .order_by("status", "currency")
    )

    status_map = {}
    for st_val, st_label in Invoice.Status.choices:
        status_map[st_val] = {
            "status": st_val,
            "status_display": str(st_label),
            "count": 0,
            "total_amount": 0.0,
            "currency": primary_currency,
            "currencies": {},
            "original_amount": 0.0,
            "original_currency": primary_currency,
            "is_converted": False,
        }

    for row in status_data:
        st = row["status"]
        if st not in status_map:
            status_map[st] = {
                "status": st,
                "status_display": st,
                "count": 0,
                "total_amount": 0.0,
                "currency": primary_currency,
                "currencies": {},
                "original_amount": 0.0,
                "original_currency": primary_currency,
                "is_converted": False,
            }
        curr = (row["currency"] or primary_currency).upper()
        raw_amt = float(row["total_amount"] or 0)
        conv_amt = convert_currency(raw_amt, curr, primary_currency)

        status_map[st]["count"] += row["count"]
        status_map[st]["total_amount"] += conv_amt
        status_map[st]["currencies"][curr] = raw_amt
        status_map[st]["original_amount"] += raw_amt

        if curr != primary_currency:
            status_map[st]["is_converted"] = True
            status_map[st]["original_currency"] = curr

    for st in status_map.values():
        st["total_amount"] = round(st["total_amount"], 2)
        st["original_amount"] = round(st["original_amount"], 2)

    return list(status_map.values())


def get_vendor_spending_report(
    user,
    company=None,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    extra_filters: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """
    Vendor Spending Report:
    Vendor, Invoice Count, Total Amount, Paid Amount, Outstanding Amount, Currency.
    Amounts converted to company working currency, sorted by total amount descending.
    """
    qs = get_reporting_base_queryset(user, company, date_from, date_to, extra_filters=extra_filters)
    company_obj = getattr(user, "company", None) or company
    primary_currency = get_working_currency(user=user, company=company_obj)

    vendor_aggs = (
        qs.values("vendor_id", "vendor__name", "currency")
        .annotate(
            invoice_count=Count("id"),
            sum_total=Sum("total_amount"),
            paid_amount=Sum("total_amount", filter=Q(status=Invoice.Status.PAID)),
            outstanding_amount=Sum(
                "total_amount",
                filter=~Q(status__in=[Invoice.Status.PAID, Invoice.Status.REJECTED]),
            ),
        )
        .order_by("-sum_total")
    )

    vendor_map = {}
    for row in vendor_aggs:
        v_id = row["vendor_id"]
        v_name = row["vendor__name"] or "Unknown Vendor"
        curr = (row["currency"] or primary_currency).upper()
        raw_tot = float(row["sum_total"] or 0)
        raw_paid = float(row["paid_amount"] or 0)
        raw_out = float(row["outstanding_amount"] or 0)

        conv_tot = convert_currency(raw_tot, curr, primary_currency)
        conv_paid = convert_currency(raw_paid, curr, primary_currency)
        conv_out = convert_currency(raw_out, curr, primary_currency)

        if v_id not in vendor_map:
            vendor_map[v_id] = {
                "vendor_id": v_id,
                "vendor_name": v_name,
                "currency": primary_currency,
                "invoice_count": 0,
                "total_amount": 0.0,
                "paid_amount": 0.0,
                "outstanding_amount": 0.0,
                "original_currency": curr,
                "original_total": 0.0,
                "is_converted": False,
            }

        vendor_map[v_id]["invoice_count"] += row["invoice_count"]
        vendor_map[v_id]["total_amount"] += conv_tot
        vendor_map[v_id]["paid_amount"] += conv_paid
        vendor_map[v_id]["outstanding_amount"] += conv_out
        vendor_map[v_id]["original_total"] += raw_tot

        if curr != primary_currency:
            vendor_map[v_id]["is_converted"] = True
            vendor_map[v_id]["original_currency"] = curr

    results = list(vendor_map.values())
    for r in results:
        r["total_amount"] = round(r["total_amount"], 2)
        r["paid_amount"] = round(r["paid_amount"], 2)
        r["outstanding_amount"] = round(r["outstanding_amount"], 2)
        r["original_total"] = round(r["original_total"], 2)

    results.sort(key=lambda x: x["total_amount"], reverse=True)
    return results


def get_tax_report(
    user,
    company=None,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    extra_filters: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Tax Report:
      - Header level: subtotal, tax amount, invoice count, total amount converted to primary currency
      - Item level: grouped by tax_rate (e.g. 0%, 5%, 12%, 18%) converted to primary currency
    """
    qs = get_reporting_base_queryset(user, company, date_from, date_to, extra_filters=extra_filters)
    company_obj = getattr(user, "company", None) or company
    primary_currency = get_working_currency(user=user, company=company_obj)

    # Header-level tax summary per currency
    header_tax = (
        qs.values("currency")
        .annotate(
            invoice_count=Count("id"),
            subtotal=Sum("subtotal"),
            sum_tax_amount=Sum("tax_amount"),
            sum_total_amount=Sum("total_amount"),
        )
        .order_by("currency")
    )

    header_summary = []
    for h in header_tax:
        curr = (h["currency"] or primary_currency).upper()
        sub = float(h["subtotal"] or 0)
        tax = float(h["sum_tax_amount"] or 0)
        tot = float(h["sum_total_amount"] or 0)
        header_summary.append({
            "currency": primary_currency,
            "invoice_count": h["invoice_count"],
            "subtotal": round(convert_currency(sub, curr, primary_currency), 2),
            "tax_amount": round(convert_currency(tax, curr, primary_currency), 2),
            "total_amount": round(convert_currency(tot, curr, primary_currency), 2),
            "original_currency": curr,
            "original_subtotal": sub,
            "original_tax_amount": tax,
            "original_total_amount": tot,
            "is_converted": curr != primary_currency,
        })

    # Line-item tax rate breakdown
    items_qs = InvoiceItem.objects.filter(invoice__in=qs).select_related("invoice")
    rate_breakdown = (
        items_qs.values("tax_rate", "invoice__currency")
        .annotate(
            item_count=Count("id"),
            taxable_amount=Sum(F("quantity") * F("unit_price")),
            sum_tax=Sum("tax_amount"),
            sum_total=Sum("total_price"),
        )
        .order_by("invoice__currency", "-tax_rate")
    )

    rates = []
    for r in rate_breakdown:
        curr = (r["invoice__currency"] or primary_currency).upper()
        taxable = float(r["taxable_amount"] or 0)
        tax = float(r["sum_tax"] or 0)
        tot = float(r["sum_total"] or 0)
        rates.append({
            "tax_rate": float(r["tax_rate"] or 0),
            "currency": primary_currency,
            "item_count": r["item_count"],
            "taxable_amount": round(convert_currency(taxable, curr, primary_currency), 2),
            "tax_amount": round(convert_currency(tax, curr, primary_currency), 2),
            "total_amount": round(convert_currency(tot, curr, primary_currency), 2),
            "original_currency": curr,
            "original_total": tot,
            "is_converted": curr != primary_currency,
        })

    # Ensure any invoice with unitemized balance (e.g. shipping or adjustments) is accounted for
    for inv in qs:
        curr = (inv.currency or primary_currency).upper()
        inv_item_sum = sum(float(it.total_price) for it in inv.items.all())
        inv_tax = float(inv.tax_amount or 0)
        unitemized = float(inv.total_amount) - inv_item_sum - inv_tax
        if unitemized > 0.01:
            found = False
            for rate_item in rates:
                if rate_item["tax_rate"] == 0.0 and rate_item["original_currency"] == curr:
                    rate_item["taxable_amount"] = round(rate_item["taxable_amount"] + convert_currency(unitemized, curr, primary_currency), 2)
                    rate_item["total_amount"] = round(rate_item["total_amount"] + convert_currency(unitemized, curr, primary_currency), 2)
                    rate_item["original_total"] = round(rate_item["original_total"] + unitemized, 2)
                    found = True
                    break
            if not found:
                rates.append({
                    "tax_rate": 0.0,
                    "currency": primary_currency,
                    "item_count": 1,
                    "taxable_amount": round(convert_currency(unitemized, curr, primary_currency), 2),
                    "tax_amount": 0.0,
                    "total_amount": round(convert_currency(unitemized, curr, primary_currency), 2),
                    "original_currency": curr,
                    "original_total": round(unitemized, 2),
                    "is_converted": curr != primary_currency,
                })

    # Tax components breakdown (CGST, SGST, IGST, VAT, etc.)
    from .models import InvoiceTaxLine
    tax_lines_qs = InvoiceTaxLine.objects.filter(invoice__in=qs).select_related("invoice")
    comp_groups = (
        tax_lines_qs.values("tax_type", "name", "tax_rate", "invoice__currency")
        .annotate(
            component_count=Count("id"),
            sum_taxable=Sum("taxable_amount"),
            sum_tax=Sum("tax_amount"),
        )
        .order_by("invoice__currency", "tax_type", "-tax_rate")
    )
    component_breakdown = []
    for cg in comp_groups:
        curr = (cg["invoice__currency"] or primary_currency).upper()
        taxable = float(cg["sum_taxable"] or 0)
        tax = float(cg["sum_tax"] or 0)
        component_breakdown.append({
            "tax_type": cg["tax_type"],
            "name": cg["name"],
            "tax_rate": float(cg["tax_rate"]) if cg["tax_rate"] is not None else None,
            "currency": primary_currency,
            "component_count": cg["component_count"],
            "taxable_amount": round(convert_currency(taxable, curr, primary_currency), 2),
            "tax_amount": round(convert_currency(tax, curr, primary_currency), 2),
            "original_currency": curr,
            "original_tax_amount": tax,
            "is_converted": curr != primary_currency,
        })

    return {
        "header_summary": header_summary,
        "rate_breakdown": rates,
        "component_breakdown": component_breakdown,
    }


def get_payment_report(
    user,
    company=None,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    extra_filters: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Payment Report:
      - Paid invoices count & totals
      - Unpaid/Outstanding invoices count & totals
      - Converted into active company working currency
    """
    qs = get_reporting_base_queryset(user, company, date_from, date_to, extra_filters=extra_filters)
    company_obj = getattr(user, "company", None) or company
    primary_currency = get_working_currency(user=user, company=company_obj)

    paid_qs = qs.filter(status=Invoice.Status.PAID)
    unpaid_qs = qs.filter(~Q(status__in=[Invoice.Status.PAID, Invoice.Status.REJECTED]))
    rejected_qs = qs.filter(status=Invoice.Status.REJECTED)

    paid_by_currency = (
        paid_qs.values("currency")
        .annotate(
            count=Count("id"),
            total=Sum("total_amount"),
            avg=Avg("total_amount"),
        )
        .order_by("currency")
    )

    unpaid_by_currency = (
        unpaid_qs.values("currency")
        .annotate(
            count=Count("id"),
            total=Sum("total_amount"),
            avg=Avg("total_amount"),
        )
        .order_by("currency")
    )

    currencies = set()
    paid_map = {}
    total_paid_converted = 0.0
    for p in paid_by_currency:
        c = (p["currency"] or primary_currency).upper()
        currencies.add(c)
        raw_tot = float(p["total"] or 0)
        conv_tot = convert_currency(raw_tot, c, primary_currency)
        total_paid_converted += conv_tot
        paid_map[c] = {
            "count": p["count"],
            "total": raw_tot,
            "converted_total": conv_tot,
            "avg": float(p["avg"] or 0),
        }

    unpaid_map = {}
    total_unpaid_converted = 0.0
    for u in unpaid_by_currency:
        c = (u["currency"] or primary_currency).upper()
        currencies.add(c)
        raw_tot = float(u["total"] or 0)
        conv_tot = convert_currency(raw_tot, c, primary_currency)
        total_unpaid_converted += conv_tot
        unpaid_map[c] = {
            "count": u["count"],
            "total": raw_tot,
            "converted_total": conv_tot,
            "avg": float(u["avg"] or 0),
        }

    currency_breakdown = {}
    for c in currencies:
        p_info = paid_map.get(c, {"count": 0, "total": 0.0, "converted_total": 0.0, "avg": 0.0})
        u_info = unpaid_map.get(c, {"count": 0, "total": 0.0, "converted_total": 0.0, "avg": 0.0})
        currency_breakdown[c] = {
            "currency": c,
            "paid": p_info,
            "unpaid": u_info,
        }

    return {
        "paid_invoices_count": paid_qs.count(),
        "unpaid_invoices_count": unpaid_qs.count(),
        "rejected_invoices_count": rejected_qs.count(),
        "paid_amount": round(total_paid_converted, 2),
        "outstanding_amount": round(total_unpaid_converted, 2),
        "unpaid_amount": round(total_unpaid_converted, 2),
        "currency": primary_currency,
        "currencies": currency_breakdown,
    }


def get_overdue_report(
    user,
    company=None,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    extra_filters: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """
    Overdue Report:
    Identifies unpaid invoices where due_date < current date.
    Amounts converted to active working currency.
    """
    today = timezone.now().date()
    qs = (
        get_reporting_base_queryset(user, company, date_from, date_to, extra_filters=extra_filters)
        .filter(
            due_date__lt=today,
            due_date__isnull=False,
        )
        .exclude(status__in=[Invoice.Status.PAID, Invoice.Status.REJECTED])
        .select_related("vendor")
        .order_by("due_date")
    )
    company_obj = getattr(user, "company", None) or company
    primary_currency = get_working_currency(user=user, company=company_obj)

    overdue_list = []
    for inv in qs:
        days_overdue = (today - inv.due_date).days if inv.due_date else 0
        raw_amt = float(inv.total_amount)
        conv_amt = convert_currency(raw_amt, inv.currency, primary_currency)
        overdue_list.append({
            "id": inv.id,
            "invoice_number": inv.invoice_number,
            "vendor_name": inv.vendor.name if inv.vendor else "Unknown Vendor",
            "invoice_date": inv.invoice_date.isoformat() if inv.invoice_date else None,
            "due_date": inv.due_date.isoformat() if inv.due_date else None,
            "days_overdue": max(days_overdue, 0),
            "total_amount": conv_amt,
            "original_amount": raw_amt,
            "currency": primary_currency,
            "original_currency": inv.currency,
            "is_converted": (inv.currency or "").upper() != primary_currency.upper(),
            "status": inv.status,
            "status_display": inv.get_status_display(),
        })

    return overdue_list



def get_ai_processing_report(
    user,
    company=None,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
    extra_filters: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    AI Processing & Validation Report:
      - Total invoices processed
      - Average AI confidence score
      - Invoices with anomalies detected
      - Document pipeline statuses (COMPLETED, FAILED, PROCESSING, UPLOADED)
    """
    inv_qs = get_reporting_base_queryset(user, company, date_from, date_to, extra_filters=extra_filters)

    total_invoices = inv_qs.count()
    ai_aggs = inv_qs.aggregate(
        avg_confidence=Avg("ai_confidence_score"),
        anomalies_count=Count("id", filter=Q(ai_anomaly_detected=True)),
    )

    # Document-level ingestion telemetry
    user_company = getattr(user, "company", None) or company
    user_company_id = getattr(user_company, "id", None) if user_company else getattr(user, "company_id", None)

    doc_qs = InvoiceDocument.objects.all()
    if user_company_id:
        doc_qs = doc_qs.filter(
            Q(invoice__company_id=user_company_id) | Q(uploaded_by__company_id=user_company_id)
        )
    elif not getattr(user, "is_superuser", False):
        doc_qs = doc_qs.filter(uploaded_by=user)

    if date_from:
        doc_qs = doc_qs.filter(uploaded_at__date__gte=date_from)
    if date_to:
        doc_qs = doc_qs.filter(uploaded_at__date__lte=date_to)

    doc_status_counts = doc_qs.values("status").annotate(count=Count("id"))
    doc_statuses = {row["status"]: row["count"] for row in doc_status_counts}

    avg_conf = float(ai_aggs["avg_confidence"] or 0)
    anom_count = ai_aggs["anomalies_count"] or 0
    anom_rate = (anom_count / total_invoices * 100) if total_invoices > 0 else 0.0

    return {
        "total_invoices": total_invoices,
        "avg_confidence": round(avg_conf, 1),
        "anomalies_count": anom_count,
        "anomaly_rate": round(anom_rate, 1),
        "documents_uploaded": doc_qs.count(),
        "documents_completed": doc_statuses.get(InvoiceDocument.ProcessingStatus.COMPLETED, 0),
        "documents_failed": doc_statuses.get(InvoiceDocument.ProcessingStatus.FAILED, 0),
        "documents_processing": doc_statuses.get(InvoiceDocument.ProcessingStatus.PROCESSING, 0),
    }


def get_full_report_overview(
    user,
    company=None,
    date_from: Optional[datetime.date] = None,
    date_to: Optional[datetime.date] = None,
) -> Dict[str, Any]:
    """
    Combined report payload for the Reports Dashboard view.
    """
    return {
        "date_range": {
            "from": date_from.isoformat() if date_from else None,
            "to": date_to.isoformat() if date_to else None,
        },
        "summary": get_invoice_summary_report(user, company, date_from, date_to),
        "status_breakdown": get_invoice_status_report(user, company, date_from, date_to),
        "vendor_spending": get_vendor_spending_report(user, company, date_from, date_to),
        "tax_report": get_tax_report(user, company, date_from, date_to),
        "payment_report": get_payment_report(user, company, date_from, date_to),
        "overdue_invoices": get_overdue_report(user, company, date_from, date_to),
        "ai_processing": get_ai_processing_report(user, company, date_from, date_to),
    }
