"""What the client is asked to confirm before a marketplace is tuned, while it is not confirmed yet: the client's numbers and the agent's
proposal in one object, checked field by field. Nothing here counts as confirmed; `entries` says what would be.

{"unit_costs": {...}, "monthly_cap", "restock_lead_time", "safety_stock", "promo_days", "hands_off_campaigns",
 "link_grouping", "own_brands", "links": {listing: {"unit_costs": {...}, "stage", "main_keywords", "performance_campaign", "cluster",
 "restock_lead_time", "safety_stock"}}}
"""

from __future__ import annotations

import copy
from datetime import date

import yaml
from account import STAGES
from engines.flow import facts
from flow_1_onboarding import ask, start

PLAIN = ("monthly_cap", "restock_lead_time", "safety_stock", "promo_days", "hands_off_campaigns", "link_grouping", "own_brands")
OF_LINK = {"unit_costs": "unit_costs", "stage": "link_stage", "main_keywords": "main_keywords", "performance_campaign": "performance_campaign",
           "cluster": "link_cluster", "restock_lead_time": "restock_lead_time", "safety_stock": "safety_stock"}
PROPOSED = ("links", "hands_off_campaigns", "link_grouping", "own_brands")      # the agent's own to propose; the rest only from the client
THEIRS = ("unit_costs", "restock_lead_time", "safety_stock")        # of a listing, what only the client says
NUMBERS = ("monthly_cap", "restock_lead_time", "safety_stock", "promo_days")
COSTS = (*start.REQUIRED, "referral_fee_pct")
LAST = "9999-12-31T00:00:00+00:00"           # what is supposed goes before every record


def shapes() -> dict:
    return {k: f["shape"] for k, f in yaml.safe_load(ask.TABLE.read_text(encoding="utf-8"))["facts"].items() if "shape" in f}


def seed(known) -> dict:
    """What is confirmed already: it is shown again, never asked again."""
    out = {k: v for k in ("unit_costs", *PLAIN) if (v := known.get(k)) is not None}
    for name, key in OF_LINK.items():
        for listing, value in known.each(key).items():
            if name == "unit_costs":             # only what the listing has of its own: the rest goes on following the general costs
                value = {k: v for k, v in value.items() if v != out.get("unit_costs", {}).get(k)}
            out.setdefault("links", {}).setdefault(listing, {})[name] = value
    return out


def flat(draft: dict) -> dict[str, object]:
    """{where: value}, by the smallest thing the client confirms: a cost, a product's listing, a field of a listing."""
    out: dict[str, object] = {}
    for k, v in draft.items():
        if k in ("unit_costs", "link_grouping"):
            out.update({f"{k}.{x}": y for x, y in v.items()})
        elif k == "links":
            for listing, said in v.items():
                out.update({f"links.{listing}.{x}": y for x, y in flat(said).items()})
        else:
            out[k] = v
    return out


def taken(known, draft: dict) -> dict[str, dict]:
    """{where: {value, on}} of what a person confirmed before this opening; `draft` as `seed` made it."""
    out = {}
    for where, value in flat({k: v for k, v in draft.items() if k != "links"}).items():
        out[where] = {"value": value, "on": known.when(where.partition(".")[0])}
    for listing, said in draft.get("links", {}).items():
        for name, value in flat(said).items():
            out[f"links.{listing}.{name}"] = {"value": value, "on": known.when(OF_LINK[name.partition(".")[0]], listing)}
    return {k: v for k, v in out.items() if v["on"]}


def standing(draft: dict, confirmed: dict[str, dict]) -> dict[str, str]:
    """{where: the day it was confirmed} of what `taken` found and the draft still says."""
    now = flat(draft)
    return {k: x["on"] for k, x in confirmed.items() if k in now and now[k] == x["value"]}


def lost(draft: dict, account) -> dict[str, str]:
    """{listing: its performance campaign} where the campaign cannot be that any more."""
    return {x: cid for x, said in draft.get("links", {}).items() if x in account.listings and (cid := said.get("performance_campaign"))
            and (account.campaign_listing.get(cid) != x or cid in draft.get("hands_off_campaigns", []))}


def overruled(draft: dict, new: dict, confirmed: dict[str, dict], remarks: object) -> list[str]:
    """What the agent's proposal would change of what the client confirmed, and which of its remarks are none."""
    stands = standing(new, confirmed)
    out = [f"{k}: the client confirmed {confirmed[k]['value']!r} on {on}; leave it out and say in `remarks` what speaks against it"
           for k, on in standing(draft, confirmed).items() if k not in stands]
    if not isinstance(remarks, dict):
        return [*out, "remarks: an object, {what was confirmed: one sentence for the client}"]
    return out + [f"remarks.{k}: one sentence of at most 200 characters on something the client confirmed ({', '.join(stands) or 'nothing here'})"
                  for k, v in remarks.items() if k not in stands or not isinstance(v, str) or not v.strip() or len(v) > 200]


def merged(draft: dict, data: dict) -> dict:
    """The draft with the fields of `data`; of the costs and of a listing only the fields given change."""
    out = copy.deepcopy(draft)
    out.update({k: v for k, v in data.items() if k not in ("unit_costs", "links")})
    if "unit_costs" in data:
        out["unit_costs"] = {**out.get("unit_costs", {}), **data["unit_costs"]}
    for listing, said in data.get("links", {}).items():
        mine = out.setdefault("links", {}).setdefault(listing, {})
        own = {**mine.get("unit_costs", {}), **said["unit_costs"]} if "unit_costs" in said else None
        mine.update({**said, **({"unit_costs": own} if own else {})})
    return out


def estimates(fees: dict | None, listing_of: dict[str, str]) -> dict[str | None, dict]:
    """Amazon's own estimate of the two fees, on average: of each listing, and of all of them under None."""
    rows = {None: []}
    for r in (fees or {}).get("fees", []):
        if r["price"]["amount"]:
            for key in (None, listing_of.get(r["asin"], r["asin"])):
                rows.setdefault(key, []).append((r["fulfilment"]["amount"], 100 * r["referral"]["amount"] / r["price"]["amount"]))
    return {k: {"fba_fee_per_unit_usd": round(sum(f for f, _ in x) / len(x), 2), "referral_fee_pct": round(sum(p for _, p in x) / len(x), 2)}
            for k, x in rows.items() if x}


def costs(draft: dict, amazon: dict, listing: str | None = None) -> dict:
    """The costs that count for one listing (None: for the marketplace): the listing's own, then the client's general ones, then Amazon's
    estimate of the fees."""
    own = draft.get("links", {}).get(listing, {}).get("unit_costs", {})
    return {**amazon.get(listing, amazon.get(None, {})), **draft.get("unit_costs", {}), **own}


def shown(draft: dict, account) -> list[str]:
    """The listings the page names: ads run for them now, or the draft says something of them."""
    return sorted(x for x in account.listings if x in running(account) or x in draft.get("links", {}))


def entries(draft: dict, amazon: dict, listings: list[str], market: str) -> list[dict]:
    """The facts a yes to this draft makes: {key, value, market[, entity]}. A listing's costs that are the general ones again are said so:
    an earlier record of its own would hold on otherwise."""
    general = costs(draft, amazon)
    out = [{"key": "unit_costs", "value": general}] if general else []
    out += [{"key": k, "value": draft[k]} for k in PLAIN if k in draft]
    for listing in listings:
        if (own := costs(draft, amazon, listing)) != general or "unit_costs" in draft.get("links", {}).get(listing, {}):
            out.append({"key": "unit_costs", "value": own, "entity": listing})
        out += [{"key": OF_LINK[k], "value": v, "entity": listing} for k, v in draft.get("links", {}).get(listing, {}).items() if k != "unit_costs"]
    return [{"kind": "fact", "confirmed_at": LAST, "market": market, **e} for e in out]


def endless(value: object, where: str = "") -> list[str]:
    """The numbers in `value` that are none (NaN, Infinity): JSON as Python reads it lets them through."""
    inside = value.items() if isinstance(value, dict) else enumerate(value) if isinstance(value, list) else ()
    out = [x for k, v in inside for x in endless(v, f"{where}.{k}" if where else str(k))]
    return [f"{where}: not a number"] if isinstance(value, float) and not abs(value) < float("inf") else out


def is_day(text: str) -> bool:
    try:
        return bool(date.fromisoformat(text))
    except ValueError:
        return False


def problems(data: object, account, only: tuple[str, ...] | None = None) -> list[str]:
    """What is wrong with the fields handed in, each by its name. `account` as it is before them; `only`: the fields taken here."""
    if not isinstance(data, dict) or not isinstance(data.get("links", {}), dict) or not all(isinstance(x, dict) for x in data.get("links", {}).values()):
        return ["one JSON object of the fields, `links` an object of objects"]
    if out := endless(data) + [f"{k}: not yours to propose, only the client says it" for k in data if only and k in (*PLAIN, "unit_costs") and k not in only] + [
            f"links.{x}.{k}: not yours to propose, only the client says it" for x, said in data.get("links", {}).items() for k in THEIRS if only and k in said]:
        return out
    shape, fields = shapes(), ("unit_costs", *PLAIN)
    out = [f"{k}: not a field ({', '.join((*fields, 'links'))})" for k in data if k not in (*fields, "links")]
    for k in fields:
        out += facts.problems(shape[k], data[k], k) if k in data else []
    for listing, said in data.get("links", {}).items():
        where = f"links.{listing}"
        out += [] if listing in account.listings else [f"{where}: not a listing of this marketplace"]
        out += [f"{where}.{k}: not a field ({', '.join(OF_LINK)})" for k in said if k not in OF_LINK]
        for name, key in OF_LINK.items():
            out += facts.problems(shape[key], said[name], f"{where}.{name}") if name in said else []
        if isinstance(stage := said.get("stage"), str) and stage.replace("-", "_") not in STAGES:
            out.append(f"{where}.stage: {stage!r} is not one of {', '.join(STAGES)}")
    if out:
        return out
    out = [f"promo_days: {d} is not a day" for d in data.get("promo_days", []) if not is_day(d)]
    for asin, listing in data.get("link_grouping", {}).items():
        out += [] if asin in account.listing_of else [f"link_grouping: {asin} is not a product of this marketplace"]
        out += [] if listing in account.listings else [f"link_grouping: {listing!r} is not a listing of this marketplace"]
    return out + [f"hands_off_campaigns: no campaign {c}" for c in data.get("hands_off_campaigns", []) if c not in account.campaigns]


def missing(draft: dict, amazon: dict, account, proposal: bool) -> list[str]:
    """What has to be there still; with `proposal`, also what the agent proposes. `account` with the draft supposed."""
    out = [f"unit_costs.{k}: still needed" for k in COSTS if costs(draft, amazon).get(k) is None]
    out += [f"{k}: still needed" for k in NUMBERS if k not in draft]
    if proposal:
        links = draft.get("links", {})
        out += [f"links.{x}.stage: still needed ({', '.join(STAGES)})" for x in running(account) if "stage" not in links.get(x, {})]
        out += [] if "hands_off_campaigns" in draft else ["hands_off_campaigns: still needed ([] when there is none)"]
        out += [] if "own_brands" in draft else ["own_brands: still needed ([] when the products carry none)"]
        for listing, said in links.items():
            if listing in account.listings and (cid := said.get("performance_campaign")):
                if account.campaign_listing.get(cid) != listing:
                    out.append(f"links.{listing}.performance_campaign: {cid} is not a campaign of this listing alone")
                elif cid in draft.get("hands_off_campaigns", []):
                    out.append(f"links.{listing}.performance_campaign: {cid} is also in hands_off_campaigns")
    return out


def running(account) -> list[str]:
    """The listings ads run for now."""
    return sorted({account.campaign_listing[c["campaign_id"]] for c in account.running() if c["campaign_id"] in account.campaign_listing})
