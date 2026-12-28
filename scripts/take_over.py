"""The move from another pack to this one: what the client confirmed there (client.facts/1) and what the ads sold while it ran. Steps p1_A3 and
p1_A6 ask what has no record yet, so what comes in here is not asked again.

A value is recorded as it was said: by whom, when and on what basis. What the client confirmed here at that time or later stands. A file is
taken whole or not at all, and again without harm. A marketplace it names is not on by that: its opening (process 1) records it last, and
until then nothing is told to the client from here.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import hub as hubs
import yaml
from account import STAGES
from engines.flow import facts
from flow_1_onboarding import ask
from flow_1_onboarding.draft import endless, is_day

ME = "amazon-consult"
FACTS, ADS = "client.facts/1", "amazon.ads/1"
MARKETS = "ad_markets"
OF_MARKET = ("monthly_cap", "promo_days", "link_grouping", "hands_off_campaigns", "own_brands")          # never about one listing
OF_LISTING = ("link_stage", "link_stage_entered_on", "link_cluster", "main_keywords", "performance_campaign", "competitor_relevance")          # always
MARKET, RIVAL = re.compile(r"[A-Z]{2}"), re.compile(r"[^/\s]+/[A-Z0-9]{10}")
BEFORE = "ad_orders_before.json"             # beside the role's own ad_orders.json: what the other pack read


class No(Exception):
    """A refusal: its code, and everything that is wrong."""

    def __init__(self, code: str, *errors: str):
        super().__init__("; ".join(errors[:3]) + (f" (and {len(errors) - 3} more)" if len(errors) > 3 else ""))
        self.code, self.errors = code, list(errors)


def moment(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def wrong(e: dict, shape: dict, now: str) -> list[str]:
    """What keeps an entry of a fact this role has from being taken."""
    key, value, entity, market = e["key"], e["value"], e.get("entity"), e.get("market")
    out = facts.problems(shape, value, key) + [f"{key}.{x}" for x in endless(value if isinstance(value, dict | list) else [value])]
    if key == MARKETS:
        out += [f"{key}: is for the whole client, without a market or an entity"] if entity or market else []
    elif not MARKET.fullmatch(market or ""):
        out.append(f"{key}: names no marketplace (market: two capital letters)")
    if key in OF_MARKET and entity:
        out.append(f"{key}: is not about one listing (entity)")
    if key in OF_LISTING and not entity:
        out.append(f"{key}: does not say which one listing it is about (entity)")
    if key == "competitor_relevance" and entity and not RIVAL.fullmatch(entity):
        out.append(f"{key}: its entity is <listing>/<product>, not {entity}")
    if e["confirmed_by"]["kind"] != "person" or not e["confirmed_by"]["name"].strip() or not e["basis"].strip():
        out.append(f"{key}: a person confirmed it, and it says who and on what basis")
    said = moment(e["confirmed_at"])
    if said is None:
        out.append(f"{key}: {e['confirmed_at']} is not a time")
    elif said > moment(now):
        out.append(f"{key}: confirmed at {e['confirmed_at']}, later than now")
    if out:
        return out
    if key == "link_stage" and value.replace("-", "_") not in STAGES:
        out.append(f"{key}: {value!r} is not one of {', '.join(STAGES)}")
    days = value if key == "promo_days" else [value] if key == "link_stage_entered_on" else []
    out += [f"{key}: {d} is not a day" for d in days if not is_day(d)]
    if key == "link_stage_entered_on" and not out and value > moment(now).astimezone(UTC).date().isoformat():
        out.append(f"{key}: {value} is still to come")
    return out


def confirmed(path: Path, now: str) -> tuple[list[dict], dict[str, int], list[str]]:
    """(the entries to take, how many of which key are not this role's, the marketplaces it is about)."""
    doc = document(path, FACTS)
    if doc["producer"] != ME:
        raise No("wrong_producer", f"the file is of {doc['producer']}, not written for {ME}")
    table = yaml.safe_load(ask.TABLE.read_text(encoding="utf-8"))["facts"]
    mine = [e for e in doc["entries"] if e["key"] in table and e["kind"] == "fact"]
    errors = [x for e in mine for x in wrong(e, table[e["key"]]["shape"], now)]
    errors += [f"{key}: is there twice ({entity or market})" for (key, entity, market), n in Counter((e["key"], e.get("entity"), e.get("market")) for e in mine).items() if n > 1]
    if errors:
        raise No("facts_unfit", *errors)
    markets = {m for e in mine for m in (e["value"] if e["key"] == MARKETS else [e["market"]])}
    return ([e for e in mine if e["key"] != MARKETS], dict(sorted(Counter(e["key"] for e in doc["entries"] if e not in mine).items())), sorted(markets))


def document(path: Path, contract: str) -> dict:
    try:
        return hubs.parse(path, contract)
    except hubs.Unavailable as e:
        raise No(e.code, str(e)) from None
    except OSError as e:
        raise No("file_missing", f"{path} cannot be read: {type(e).__name__}") from None
    except ValueError:
        raise No("contract_unreadable", f"{path} is not text") from None


def sold(path: Path, markets: list[str]) -> tuple[str, dict]:
    """(the marketplace, {from, to, days: {day: {ASIN: orders}}}) of what the ads sold: rows as `product_days` of amazon.ads/1."""
    ads = hubs.schema(ADS)
    names = ("market", "from", "to", "product_days")
    shape = {"type": "object", "required": list(names), "properties": {k: ads["properties"][k] for k in names}, "$defs": ads.get("$defs", {})}
    try:
        doc = hubs.json.loads(path.read_text(encoding="utf-8"))
    except OSError as e:
        raise No("file_missing", f"{path} cannot be read: {type(e).__name__}") from None
    except ValueError:
        raise No("ad_orders_unfit", f"{path} is not JSON") from None
    if errors := facts.problems(shape, doc):
        raise No("ad_orders_unfit", *errors)
    errors = [f"{doc['market']}: the confirmed values are not of this marketplace"] if doc["market"] not in markets else []
    errors += [f"{d}: not a day from {doc['from']} to {doc['to']}" for d in sorted({r["date"] for r in doc["product_days"]}) if not is_day(d) or not doc["from"] <= d <= doc["to"]]
    if errors:
        raise No("ad_orders_unfit", *errors)
    days: dict[str, dict[str, int]] = {}
    for r in doc["product_days"]:
        if r["orders"]:
            at = days.setdefault(r["date"], {})
            at[r["asin"]] = at.get(r["asin"], 0) + r["orders"]
    return doc["market"], {"from": doc["from"], "to": doc["to"], "days": days}


def take(data: Path, file: Path, ad_orders: Path | None, now: str) -> dict:
    """Both files read and checked, then kept; what was done, for the verb's answer."""
    entries, left_out, markets = confirmed(file, now)
    ads = sold(ad_orders, markets) if ad_orders else None
    record = facts.path_beside(data / "flow.db")
    have = {(e["key"], e.get("entity"), e.get("market")): moment(e["confirmed_at"]) for e in facts.current(record)}
    new = [e for e in entries if (at := have.get((e["key"], e.get("entity"), e["market"]))) is None or at < moment(e["confirmed_at"])]
    for e in new:
        facts.record(record, e["key"], e["value"], e["confirmed_by"]["name"], e["confirmed_at"], e["basis"], entity=e.get("entity"), market=e["market"])
    if ads:
        hubs.put(data / ads[0] / BEFORE, ads[1])
    raw = file.read_bytes()
    return {"contract": FACTS, "file": {"path": str(file), "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}, "recorded": len(new),
            "kept": len(entries) - len(new), "left_out": left_out, "markets": markets, "ad_order_days": len(ads[1]["days"]) if ads else 0}
