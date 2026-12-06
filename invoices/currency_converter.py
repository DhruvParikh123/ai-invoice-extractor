"""
Currency Conversion Service for Multi-Currency Accounting & Analytics.

Provides reliable, real-time and baseline exchange rate conversion across
supported global currencies (USD, EUR, GBP, INR, CAD, AUD, JPY, CHF, CNY).
Ensures that metrics, financial cards, and reports across the platform are
accurately converted into the active company or platform working currency.
"""

import logging
import json
import urllib.request
from decimal import Decimal
from typing import Optional, Union, Dict

from django.core.cache import cache

logger = logging.getLogger(__name__)

# Standard benchmark baseline exchange rates to USD (1 unit of currency in USD)
BASELINE_RATES_TO_USD: Dict[str, float] = {
    "USD": 1.0,
    "EUR": 1.085,    # 1 EUR = 1.085 USD
    "GBP": 1.280,    # 1 GBP = 1.280 USD
    "CAD": 0.740,    # 1 CAD = 0.740 USD
    "AUD": 0.660,    # 1 AUD = 0.660 USD
    "INR": 0.0120,   # 1 INR = 0.0120 USD (~83.33 INR/USD)
    "JPY": 0.0067,   # 1 JPY = 0.0067 USD
    "CHF": 1.130,    # 1 CHF = 1.130 USD
    "CNY": 0.140,    # 1 CNY = 0.140 USD
    "SGD": 0.750,    # 1 SGD = 0.750 USD
    "AED": 0.272,    # 1 AED = 0.272 USD
}

CACHE_KEY_FX_RATES = "aia_live_fx_rates_usd"
CACHE_TIMEOUT_SECONDS = 86400  # 24 hours


_MEMORY_FX_CACHE = {}

def get_rates_to_usd() -> Dict[str, float]:
    """
    Returns exchange rates table where value is the price of 1 unit in USD.
    Checks memory cache first; attempts fast background-tolerant refresh,
    and falls back to BASELINE_RATES_TO_USD seamlessly.
    """
    global _MEMORY_FX_CACHE
    if _MEMORY_FX_CACHE:
        return _MEMORY_FX_CACHE

    try:
        from django.core.cache import cache
        cached = cache.get(CACHE_KEY_FX_RATES)
        if cached and isinstance(cached, dict):
            _MEMORY_FX_CACHE = cached
            return cached
    except Exception:
        pass

    rates = dict(BASELINE_RATES_TO_USD)
    try:
        # Fast non-blocking lookup (max 1.2s timeout) to open exchange rate API
        req = urllib.request.Request(
            "https://open.er-api.com/v6/latest/USD",
            headers={"User-Agent": "AIInvoiceAssistant/1.0"}
        )
        with urllib.request.urlopen(req, timeout=1.2) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            api_rates = data.get("rates", {})
            for code, rate_from_usd in api_rates.items():
                if rate_from_usd and float(rate_from_usd) > 0:
                    code_u = code.upper()
                    # 1 USD = rate_from_usd units -> 1 unit = 1 / rate_from_usd USD
                    rates[code_u] = round(1.0 / float(rate_from_usd), 6)
        _MEMORY_FX_CACHE = rates
        try:
            from django.core.cache import cache
            cache.set(CACHE_KEY_FX_RATES, rates, CACHE_TIMEOUT_SECONDS)
        except Exception:
            pass
    except Exception as e:
        logger.debug("Live FX rate fetch skipped, using baseline FX rates: %s", e)
        _MEMORY_FX_CACHE = rates
        try:
            from django.core.cache import cache
            cache.set(CACHE_KEY_FX_RATES, rates, 3600)
        except Exception:
            pass

    return rates


def get_exchange_rate(from_curr: str, to_curr: str) -> float:
    """
    Calculates the conversion multiplier from from_curr to to_curr.
    e.g. get_exchange_rate("EUR", "USD") -> ~1.085
    """
    from_u = (from_curr or "USD").strip().upper()
    to_u = (to_curr or "USD").strip().upper()

    if from_u == to_u:
        return 1.0

    rates = get_rates_to_usd()
    from_rate_in_usd = rates.get(from_u, BASELINE_RATES_TO_USD.get(from_u, 1.0))
    to_rate_in_usd = rates.get(to_u, BASELINE_RATES_TO_USD.get(to_u, 1.0))

    if to_rate_in_usd <= 0:
        return 1.0

    return from_rate_in_usd / to_rate_in_usd


def convert_currency(
    amount: Optional[Union[float, Decimal, int]],
    from_currency: Optional[str],
    to_currency: Optional[str],
    round_digits: int = 2,
) -> float:
    """
    Converts monetary amount from from_currency into to_currency.
    Returns float rounded to round_digits (default 2).
    """
    if amount is None:
        return 0.0

    try:
        val = float(amount)
    except (ValueError, TypeError):
        return 0.0

    from_u = (from_currency or "USD").strip().upper()
    to_u = (to_currency or "USD").strip().upper()

    if from_u == to_u:
        return round(val, round_digits)

    rate = get_exchange_rate(from_u, to_u)
    return round(val * rate, round_digits)


def get_working_currency(user=None, company=None) -> str:
    """
    Resolves the active working currency for the current context:
    1. Platform default currency (from PlatformSetting) as master baseline
    2. Company default currency (if company associated and platform default not found)
    3. Fallback: USD
    """
    try:
        from super_admin.models import PlatformSetting
        ps = PlatformSetting.get_settings()
        if ps and ps.default_currency:
            return ps.default_currency.strip().upper()
    except Exception:
        pass

    target_company = company
    if not target_company and user and getattr(user, "company", None):
        target_company = user.company

    if target_company and getattr(target_company, "default_currency", None):
        return target_company.default_currency.strip().upper()

    return "USD"
