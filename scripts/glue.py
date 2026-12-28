"""The role's one door to the core (standard P3): the amazon module of ug/base/mcp-server, asked as a service with this install's own key.

Thresholds are the module's role parameters: their defaults and the values this role sets differently are kept by the service, none is in the
pack. Nothing else in the role computes a break-even line, a tier, a bid, a budget or a verdict: it builds the arguments here and uses the answer.
"""

from __future__ import annotations

import json
import os
import pathlib
from collections import deque
from decimal import ROUND_HALF_UP, Decimal
from time import monotonic as clock
from time import sleep

PACK = pathlib.Path(__file__).resolve().parents[1]
ROLE = "amazon-consult"
KEY = "UG_MCP_KEY_AMAZON_CONSULT"
SET_KEY = f"python3 scripts/host.py connections set {KEY} --stdin"
CALLS, MINUTE = 100, 60.0                   # the service takes 120 calls a minute with one key, and what is over is not answered
REFUSED = ("HTTP_401", "HTTP_403")

_core = None
_known: dict[str, str] = {}                 # what was asked in this run of the command: each tool gives the same answer to the same question
_asked: deque[float] = deque(maxlen=CALLS)


def core(tool: str, args: dict) -> dict:
    """The answer of one tool of the module. A refusal is `ug_mcp_server.call.CoreError`; `trouble` tells those that pass."""
    global _core
    from ug_mcp_server import call  # here, so that a broken install costs the answer and not the import

    if _core is None:
        _core = call.connect(PACK, role=ROLE)
    question = json.dumps([tool, args], sort_keys=True)
    if question not in _known:
        if _core.mode == "remote":
            if len(_asked) == CALLS and (wait := _asked[0] + MINUTE - clock()) > 0:
                sleep(wait)
            _asked.append(clock())
        _known[question] = json.dumps(_core.call(tool, args))
    return json.loads(_known[question])


def trouble(e: Exception) -> str | None:
    """Why the service did not answer when a later try may go well: `core_no_key`, `core_key_refused`, `core_unreachable`. None for everything else: a wrong
    argument or a broken install stays wrong however often it is tried."""
    from ug_mcp_server.call import CoreError

    if not isinstance(e, CoreError):
        return None
    if e.code == "config":
        if KEY not in str(e):                       # what is wrong is the install, not the key
            return None
        return "core_key_refused" if os.environ.get(KEY) else "core_no_key"
    return None if e.code != "transport" else "core_key_refused" if e.detail in REFUSED else "core_unreachable"


def check() -> tuple[str, str] | None:
    """(code, why) when the core does not answer a small question now, else None."""
    try:
        core("amazon_check_data_freshness", {"asOfDate": "2026-01-01", "sources": []})
    except Exception as e:                                          # whatever is wrong with it is what is asked
        try:
            code = trouble(e)
        except ImportError:
            code = None
        return code or "core_missing", f"{type(e).__name__}: {e}"[:300]
    return None


def cash(amount: float, currency: str) -> dict:
    """A Money as the core takes it: a number in the major unit and its currency. What was added up or divided here is brought to the
    currency's smallest unit (half up): the core refuses an amount with more decimals."""
    from ug_mcp_server import money

    exact = money.decimal_of(amount).quantize(Decimal(1).scaleb(-money.minor_unit(currency)), ROUND_HALF_UP)
    return {"amount": float(exact), "currency": currency}


def amount(money: dict | None) -> float | None:
    return None if money is None else money["amount"]


def drop(args: dict) -> dict:
    """The arguments without what was not given: the module takes no null."""
    return {k: v for k, v in args.items() if v is not None}


def listing_stages(stages: dict[str, str] | None) -> list[dict] | None:
    """{listing: stage} (the client's confirmed `link_stage`, written pre-launch or pre_launch) as the module's list."""
    if stages is None:
        return None
    return [{"listingId": listing, "stage": stage.replace("-", "_")} for listing, stage in stages.items()]


def budget_change(campaign_id: str, current: dict, proposed: dict, reason: str, *, listing_id: str | None = None, tier: str | None = None) -> dict:
    """A campaign's daily budget as one change of the shared shape (kind budget): listed, followed
    and judged as a bid or a negative is. `current` and `proposed` are Money; `reason` is the code the list explains (an upper-case word)."""
    evidence = drop({"listingId": listing_id, "tier": tier, "reasonCode": reason})
    return {"kind": "budget", "target": {"campaignId": campaign_id}, "current": {"money": current}, "proposed": {"money": proposed}, "evidence": evidence}
