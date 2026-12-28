"""Amazon's markets and product numbers: the marketplace's own, the same whatever data source is read."""

from __future__ import annotations

import re

from .base import Refusal

ASIN = re.compile(r"^[A-Z0-9]{10}$")
CURRENCY = {"US": "USD", "CA": "CAD", "MX": "MXN", "BR": "BRL", "GB": "GBP", "DE": "EUR", "FR": "EUR", "IT": "EUR", "ES": "EUR", "NL": "EUR", "BE": "EUR",
            "IE": "EUR", "SE": "SEK", "PL": "PLN", "TR": "TRY", "JP": "JPY", "IN": "INR", "AU": "AUD", "SG": "SGD", "AE": "AED", "SA": "SAR"}


def market_of(code: str) -> str:
    if code not in CURRENCY:
        raise Refusal("bad_market", f"{code!r} is not a market of Amazon this pack knows (ISO two letters, upper case)", market=code)
    return code


def asins_of(text: str | None) -> list[str]:
    out = list(dict.fromkeys(a.strip().upper() for a in (text or "").split(",") if a.strip()))
    bad = [a for a in out if not ASIN.match(a)]
    if bad:
        raise Refusal("bad_input", f"{bad[0]!r} is not an ASIN (ten letters and digits)", asin=bad[0])
    return out
