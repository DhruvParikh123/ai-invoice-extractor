"""
Custom template filters for dynamic platform settings formatting (Dates, Currencies, Brand).
"""
import datetime
from django import template
from django.utils import timezone
from super_admin.models import PlatformSetting

register = template.Library()

# Date format mapping from UI choice to strftime format
DATE_FORMAT_MAP = {
    "YYYY-MM-DD": "%Y-%m-%d",
    "DD/MM/YYYY": "%d/%m/%Y",
    "MM/DD/YYYY": "%m/%d/%Y",
    "DD-MMM-YYYY": "%d-%b-%Y",
}

CURRENCY_SYMBOLS = {
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
    "INR": "₹",
    "CAD": "CA$",
    "AUD": "A$",
}


@register.filter(name="platform_date")
def platform_date(value, custom_format=None):
    """
    Formats a date or datetime object in real-time according to the active
    PlatformSetting.date_format preference (e.g. YYYY-MM-DD, DD/MM/YYYY, etc.).
    """
    if not value:
        return "—"

    fmt_key = custom_format
    if not fmt_key:
        try:
            s = PlatformSetting.get_settings()
            fmt_key = s.date_format or "YYYY-MM-DD"
        except Exception:
            fmt_key = "YYYY-MM-DD"

    strftime_fmt = DATE_FORMAT_MAP.get(fmt_key, "%Y-%m-%d")

    # If datetime object, convert to current active timezone
    if isinstance(value, datetime.datetime):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return value.strftime(strftime_fmt)
    elif isinstance(value, datetime.date):
        return value.strftime(strftime_fmt)

    # String date fallback
    try:
        parsed = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if timezone.is_aware(parsed):
            parsed = timezone.localtime(parsed)
        return parsed.strftime(strftime_fmt)
    except Exception:
        return str(value)


@register.filter(name="platform_datetime")
def platform_datetime(value, include_seconds=False):
    """
    Formats a datetime object according to the active PlatformSetting timezone
    and PlatformSetting.date_format preference (e.g. DD/MM/YYYY HH:MM).
    """
    if not value:
        return "—"

    try:
        s = PlatformSetting.get_settings()
        fmt_key = s.date_format or "YYYY-MM-DD"
    except Exception:
        fmt_key = "YYYY-MM-DD"

    base_fmt = DATE_FORMAT_MAP.get(fmt_key, "%Y-%m-%d")
    time_fmt = "%H:%M:%S" if include_seconds else "%H:%M"
    strftime_fmt = f"{base_fmt} {time_fmt}"

    if isinstance(value, datetime.datetime):
        if timezone.is_aware(value):
            value = timezone.localtime(value)
        return value.strftime(strftime_fmt)
    elif isinstance(value, datetime.date):
        return value.strftime(base_fmt)

    try:
        parsed = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if timezone.is_aware(parsed):
            parsed = timezone.localtime(parsed)
        return parsed.strftime(strftime_fmt)
    except Exception:
        return str(value)


@register.filter(name="currency_symbol")
def currency_symbol(code=None):
    """Returns the currency symbol for a currency code (e.g. USD -> $, INR -> ₹). Defaulting to active platform currency."""
    if not code:
        try:
            s = PlatformSetting.get_settings()
            code = s.default_currency or "USD"
        except Exception:
            code = "USD"
    return CURRENCY_SYMBOLS.get(str(code).upper(), str(code))


@register.filter(name="format_currency")
def format_currency(amount, currency_code=None):
    """Formats amount with currency symbol or code, defaulting to platform currency."""
    if not currency_code:
        try:
            s = PlatformSetting.get_settings()
            currency_code = s.default_currency or "USD"
        except Exception:
            currency_code = "USD"
    sym = currency_symbol(currency_code)
    try:
        amt_float = float(amount)
        return f"{sym}{amt_float:,.2f}"
    except (ValueError, TypeError):
        return f"{sym}{amount}"


@register.filter(name="convert_to_currency")
def convert_to_currency(amount, args):
    """
    Converts amount from source currency to target currency.
    Usage: {{ inv.total_amount|convert_to_currency:"EUR,USD" }}
    or {{ inv.total_amount|convert_to_currency:inv.currency }}
    """
    from invoices.currency_converter import convert_currency
    try:
        if "," in str(args):
            from_c, to_c = str(args).split(",", 1)
        else:
            from_c = str(args)
            try:
                s = PlatformSetting.get_settings()
                to_c = s.default_currency or "USD"
            except Exception:
                to_c = "USD"
        res = convert_currency(amount, from_c.strip(), to_c.strip())
        sym = currency_symbol(to_c.strip())
        return f"{sym}{res:,.2f}"
    except Exception:
        return str(amount)


@register.filter(name="elided_pages")
def elided_pages(page_obj, on_each_side=2, on_ends=1):
    """
    Returns an elided list of page information dicts for rendering pagination buttons:
    [{'num': 1, 'is_active': False, 'is_ellipsis': False}, ...]
    """
    if not page_obj or not hasattr(page_obj, "paginator"):
        return []
    try:
        raw_range = page_obj.paginator.get_elided_page_range(
            number=page_obj.number,
            on_each_side=int(on_each_side),
            on_ends=int(on_ends),
        )
    except Exception:
        raw_range = getattr(page_obj.paginator, "page_range", [])

    items = []
    for p in raw_range:
        if isinstance(p, int):
            items.append({
                "num": p,
                "is_active": (p == page_obj.number),
                "is_ellipsis": False,
            })
        else:
            items.append({
                "num": None,
                "is_active": False,
                "is_ellipsis": True,
            })
    return items


@register.simple_tag(takes_context=True, name="query_transform")
def query_transform(context, **kwargs):
    """
    Returns updated GET query string preserving other parameters.
    Usage: <a href="?{% query_transform page=p.num %}">
    """
    request = context.get("request")
    if not request:
        from urllib.parse import urlencode
        return urlencode({k: v for k, v in kwargs.items() if v is not None})
    updated = request.GET.copy()
    for k, v in kwargs.items():
        if v is not None:
            updated[k] = v
        else:
            updated.pop(k, None)
    return updated.urlencode()
