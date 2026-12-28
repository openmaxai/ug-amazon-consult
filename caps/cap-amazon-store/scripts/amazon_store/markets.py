"""Amazon's stores: a closed list it publishes (developer-docs.amazon/sp-api/docs/marketplace-ids)."""

from __future__ import annotations

from typing import NamedTuple

from .base import CLI, Refusal


class Market(NamedTuple):
    code: str          # ISO 3166-1 alpha-2
    id: str            # Amazon's marketplace id
    region: str        # which of the three addresses answers for it
    domain: str        # also what an order's sales-channel says
    timezone: str      # the zone its days are cut in
    tax_inside: bool   # the price a shopper sees has the tax in it


_ROWS = """
CA A2EUQ1WTGCTBG2 na amazon.ca America/Los_Angeles -
US ATVPDKIKX0DER na amazon.com America/Los_Angeles -
MX A1AM78C64UM0Y8 na amazon.com.mx America/Mexico_City tax
BR A2Q3Y263D00KWC na amazon.com.br America/Sao_Paulo tax
IE A28R8C7NBKEWEA eu amazon.ie Europe/Dublin tax
ES A1RKKUPIHCS9HS eu amazon.es Europe/Madrid tax
GB A1F83G8C2ARO7P eu amazon.co.uk Europe/London tax
FR A13V1IB3VIYZZH eu amazon.fr Europe/Paris tax
BE AMEN7PMS3EDWL eu amazon.com.be Europe/Brussels tax
NL A1805IZSGTT6HS eu amazon.nl Europe/Amsterdam tax
DE A1PA6795UKMFR9 eu amazon.de Europe/Berlin tax
IT APJ6JRA9NG5V4 eu amazon.it Europe/Rome tax
SE A2NODRKZP88ZB9 eu amazon.se Europe/Stockholm tax
ZA AE08WJ6YKNBMC eu amazon.co.za Africa/Johannesburg tax
PL A1C3SOZRARQ6R3 eu amazon.pl Europe/Warsaw tax
EG ARBP9OOSHTCHU eu amazon.eg Africa/Cairo tax
TR A33AVAJ2PDY3EV eu amazon.com.tr Europe/Istanbul tax
SA A17E79C6D8DWNP eu amazon.sa Asia/Riyadh tax
AE A2VIGQ35RCS4UG eu amazon.ae Asia/Dubai tax
IN A21TJRUUN4KGV eu amazon.in Asia/Kolkata tax
SG A19VAU5U5O7RUS fe amazon.sg Asia/Singapore tax
AU A39IBJ37TRP1C6 fe amazon.com.au Australia/Sydney tax
JP A1VC38T7YXB528 fe amazon.co.jp Asia/Tokyo tax
"""
MARKETS = {r[0]: Market(*r[:5], r[5] == "tax") for r in (line.split() for line in _ROWS.strip().splitlines())}


def of(word: str) -> Market:
    code = word.strip().upper()
    code = {"UK": "GB"}.get(code, code)
    if code not in MARKETS:
        raise Refusal("unknown_market", f"Amazon has no store in {word.strip()!r}; it is one of {', '.join(MARKETS)}", f"{CLI} doctor --account --json")
    return MARKETS[code]
