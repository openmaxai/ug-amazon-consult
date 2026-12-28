"""`pull account`: the account's structure, its reports per day and its change history, kept as one document in the pack's data folder."""

from __future__ import annotations

import gzip
import hashlib
import json
import re
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import base
from .base import CLI, Refusal
from .client import Client

ENTITIES = {                                  # name: path, the answer's key, the media type's word
    "campaigns": ("/sp/campaigns/list", "campaigns", "spCampaign"),
    "ad_groups": ("/sp/adGroups/list", "adGroups", "spAdGroup"),
    "product_ads": ("/sp/productAds/list", "productAds", "spProductAd"),
    "keywords": ("/sp/keywords/list", "keywords", "spKeyword"),
    "targets": ("/sp/targets/list", "targetingClauses", "spTargetingClause"),
    "negative_keywords": ("/sp/negativeKeywords/list", "negativeKeywords", "spNegativeKeyword"),
    "campaign_negative_keywords": ("/sp/campaignNegativeKeywords/list", "campaignNegativeKeywords", "spCampaignNegativeKeyword"),
    "negative_targets": ("/sp/negativeTargets/list", "negativeTargetingClauses", "spNegativeTargetingClause"),
    "campaign_negative_targets": ("/sp/campaignNegativeTargets/list", "campaignNegativeTargetingClauses", "spCampaignNegativeTargetingClause"),
}
_IDS = ["date", "campaignId"]
_WORTH = ["impressions", "clicks", "cost", "purchases7d", "sales7d"]
REPORTS = {                                   # name: ad product, report type, grouping, columns, may be missing
    "search_terms": ("SPONSORED_PRODUCTS", "spSearchTerm", "searchTerm", [*_IDS, "adGroupId", "keywordId", "searchTerm", *_WORTH], False),
    "placements": ("SPONSORED_PRODUCTS", "spCampaigns", "campaignPlacement", [*_IDS, "placementClassification", *_WORTH], False),
    "campaign_days_sp": ("SPONSORED_PRODUCTS", "spCampaigns", "campaign", [*_IDS, "campaignBudgetAmount", *_WORTH], False),
    "product_days": ("SPONSORED_PRODUCTS", "spAdvertisedProduct", "advertiser", [*_IDS, "adGroupId", "advertisedAsin", *_WORTH], False),
    "campaign_days_sb": ("SPONSORED_BRANDS", "sbCampaigns", "campaign", [*_IDS, "clicks", "cost", "purchases", "sales"], True),
    "campaign_days_sd": ("SPONSORED_DISPLAY", "sdCampaigns", "campaign", [*_IDS, "clicks", "cost", "purchases", "sales"], True),
}
MOST_DAYS = 58                                # Amazon keeps a Sponsored Brands day for 60 days; the last two are not settled
REQUEST_DAYS = 31                             # one report request
SETTLED = 2                                   # days back from today the last reported day is
REPORT = "application/vnd.createasyncreportrequest.v3+json"
WAIT_S, POLL_S = 25 * 60, 20.0                # one run waits so long for reports, then says to come back
HISTORY_DAYS, HISTORY_IDS, HISTORY_PAUSE_S = 89, 10, 2.0
PLACEMENTS = {"Top of Search on-Amazon": "top_of_search", "Detail Page on-Amazon": "product_page", "Other on-Amazon": "rest_of_search", "Off Amazon": "off_amazon"}
BIDS = {"PLACEMENT_TOP": "top_of_search", "PLACEMENT_PRODUCT_PAGE": "product_page", "PLACEMENT_REST_OF_SEARCH": "rest_of_search"}
CHANGED = {"CAMPAIGN": "campaign", "AD_GROUP": "ad_group", "AD": "ad", "KEYWORD": "keyword", "PRODUCT_TARGETING": "target", "NEGATIVE_KEYWORD": "negative"}
ASIN = re.compile(r"[A-Z0-9]{10}")


def media(word: str) -> str:
    return f"application/vnd.{word}.v3+json"


def some(**keys) -> dict:
    """Only what there is: an absent key means the platform did not say."""
    return {k: v for k, v in keys.items() if v is not None and v != ""}


# ---- structure

def _expression(raw: dict) -> tuple[str | None, str | None, str | None]:
    """(kind, asin, words) of a target's expression."""
    parts = raw.get("expression") or []
    first = parts[0] if parts else {}
    word, value = str(first.get("type") or ""), str(first.get("value") or "")
    if word == "ASIN_SAME_AS" and len(parts) == 1 and ASIN.fullmatch(value.upper()):
        return "product", value.upper(), None
    return ("auto" if raw.get("expressionType") == "AUTO" else "other"), None, " ".join(f"{p.get('type')}={p.get('value')}" if p.get("value") else str(p.get("type")) for p in parts)


def target(raw: dict) -> dict:
    kind, asin, words = _expression(raw)
    return some(target_id=str(raw["targetId"]), ad_group_id=str(raw["adGroupId"]), campaign_id=str(raw["campaignId"]), kind=kind,
                match=words.lower() if kind == "auto" else None, text=words if kind == "other" else None, asin=asin, bid=raw.get("bid"), state=raw["state"].lower())


def keyword(raw: dict) -> dict:
    return some(target_id=str(raw["keywordId"]), ad_group_id=str(raw["adGroupId"]), campaign_id=str(raw["campaignId"]), kind="keyword",
                match=raw["matchType"].lower(), text=raw.get("keywordText"), bid=raw.get("bid"), state=raw["state"].lower())


def negative(raw: dict) -> dict:
    ids = dict(campaign_id=str(raw["campaignId"]), ad_group_id=str(raw["adGroupId"]) if raw.get("adGroupId") else None)
    if "keywordId" in raw:
        kind = {"NEGATIVE_EXACT": "exact", "NEGATIVE_PHRASE": "phrase"}.get(raw.get("matchType"), "other")
        return some(negative_id=str(raw["keywordId"]), **ids, kind=kind, text=raw.get("keywordText"))
    kind, asin, words = _expression(raw)
    return some(negative_id=str(raw["targetId"]), **ids, kind="product" if asin else "other", asin=asin, text=words)


def campaign(raw: dict) -> dict:
    bidding = raw.get("dynamicBidding") or {}
    raised = {BIDS[p["placement"]]: p["percentage"] for p in bidding.get("placementBidding") or [] if p.get("placement") in BIDS and p.get("percentage")}
    return some(campaign_id=str(raw["campaignId"]), name=raw["name"], state=raw["state"].lower(), targeting=raw["targetingType"].lower(),
                budget=(raw.get("budget") or {}).get("budget"), start_date=raw.get("startDate"), bidding=bidding.get("strategy")) | {"placement_bids": raised}


def ad_group(raw: dict) -> dict:
    return some(ad_group_id=str(raw["adGroupId"]), campaign_id=str(raw["campaignId"]), name=raw["name"], state=raw["state"].lower(), default_bid=raw.get("defaultBid"))


def product_ad(raw: dict) -> dict:
    return some(ad_id=str(raw["adId"]), ad_group_id=str(raw["adGroupId"]), campaign_id=str(raw["campaignId"]), state=raw["state"].lower(), asin=raw["asin"], sku=raw.get("sku"))


def structure(c: Client) -> dict:
    raw = {name: [x for x in c.pages(path, key, media(word)) if x.get("state") != "ARCHIVED"] for name, (path, key, word) in ENTITIES.items()}
    on = [x for n in ("negative_keywords", "campaign_negative_keywords", "negative_targets", "campaign_negative_targets") for x in raw[n] if x.get("state") == "ENABLED"]
    return {"campaigns": [campaign(x) for x in raw["campaigns"]], "ad_groups": [ad_group(x) for x in raw["ad_groups"]],
            "product_ads": [product_ad(x) for x in raw["product_ads"] if x.get("asin")],
            "targets": [keyword(x) for x in raw["keywords"]] + [target(x) for x in raw["targets"]], "negatives": [negative(x) for x in on]}


# ---- reports

def windows(first: date, last: date) -> list[tuple[str, str]]:
    out = []
    while first <= last:
        end = min(first + timedelta(days=REQUEST_DAYS - 1), last)
        out.append((first.isoformat(), end.isoformat()))
        first = end + timedelta(days=1)
    return out


def _order(c: Client, name: str, start: str, end: str) -> tuple[str | None, str]:
    """(the report's id, why not)."""
    product, kind, group, columns, _ = REPORTS[name]
    status, doc, why = c.ask("POST", "/reporting/reports", {"name": f"{name}-{start}-{end}", "startDate": start, "endDate": end, "configuration": {
        "adProduct": product, "reportTypeId": kind, "groupBy": [group], "columns": columns, "timeUnit": "DAILY", "format": "GZIP_JSON"}}, REPORT)
    if status in (200, 202) and isinstance(doc, dict) and doc.get("reportId"):
        return doc["reportId"], ""
    same = re.search(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", json.dumps(doc)) if status == 425 else None    # asked for already: Amazon names it
    return (same[0], "") if same else (None, why)


def reports(c: Client, first: date, last: date) -> tuple[dict[str, list[dict]], list[str]]:
    """Every report's rows, and the ones Amazon does not give. What was ordered is kept, so that a run that stops waiting goes on with the same reports."""
    path = base.data_dir() / "reports.json"
    span = [first.isoformat(), last.isoformat()]
    held = base.load(path) or {}
    ids: dict[str, str] = held.get("ids", {}) if held.get("span") == span else {}
    rows: dict[str, list[dict]] = {name: [] for name in REPORTS}
    wanted = [(name, start, end) for name in REPORTS for start, end in windows(first, last)]
    missing: set[str] = set()

    def without(name: str, why: str) -> None:
        if not REPORTS[name][4]:
            path.unlink(missing_ok=True)
            raise Refusal("report_failed", f"Amazon did not make the report {name}: {why}", f"{CLI} pull account --json")
        missing.add(name)

    for name, start, end in wanted:
        key = f"{name} {start} {end}"
        if name in missing or key in ids:
            continue
        made, why = _order(c, name, start, end)
        if made:
            ids[key] = made
            base.save(path, {"span": span, "ids": ids})
        else:
            without(name, why)
    left, until = [w for w in wanted if w[0] not in missing], c.clock() + WAIT_S
    while left:
        waiting = []
        for name, start, end in left:
            if name in missing:
                continue
            key = f"{name} {start} {end}"
            status, doc, why = c.ask("GET", f"/reporting/reports/{ids[key]}")
            if status == 404:                     # kept too long: the next run orders it again
                del ids[key]
                base.save(path, {"span": span, "ids": ids})
                raise Refusal("reports_not_ready", f"Amazon no longer has the report {name}; run the same command again", f"{CLI} pull account --json")
            if status != 200 or not isinstance(doc, dict):
                raise Refusal("amazon_refused", f"The report {name}: {why}", f"{CLI} doctor --account --json")
            state = doc.get("status")
            if state == "COMPLETED" and doc.get("url"):
                data = c.fetch(doc["url"])
                rows[name] += json.loads(gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data)
            elif state in ("FAILURE", "FAILED", "FATAL", "CANCELLED"):
                without(name, str(doc.get("failureReason") or state)[:300])
            else:
                waiting.append((name, start, end))
        left = waiting
        if left:
            if c.clock() >= until:
                raise Refusal("reports_not_ready", f"Amazon is still making {len(left)} reports; they are kept, run the same command again later", f"{CLI} pull account --json")
            c.sleep(POLL_S)
    return {k: v for k, v in rows.items() if k not in missing}, sorted(missing)


def _given(r: dict, key: str):
    """A cell that was asked for and must be there: one that is not is a refusal, never 0."""
    if r.get(key) is None:
        raise Refusal("report_unknown", f"A report has a row without {key}", "Report it: Amazon changed this report")
    return r[key]


def _worth(r: dict, orders: str = "purchases7d", sales: str = "sales7d") -> dict:
    return some(impressions=r.get("impressions"), clicks=_given(r, "clicks"), spend=_given(r, "cost"), orders=_given(r, orders), sales=_given(r, sales))


def day_rows(rows: dict[str, list[dict]]) -> dict:
    ids = lambda r: {"date": _given(r, "date"), "campaign_id": str(_given(r, "campaignId"))}  # noqa: E731
    days = [{**ids(r), "ad_product": p, **some(budget=r.get("campaignBudgetAmount")), **_worth(r, *more)}
            for p, more in (("sp", ()), ("sb", ("purchases", "sales")), ("sd", ("purchases", "sales"))) for r in rows.get(f"campaign_days_{p}", [])]
    for d in days:
        d.pop("impressions", None)
    products = [{**ids(r), "ad_group_id": str(_given(r, "adGroupId")), "asin": r["advertisedAsin"], **_worth(r)} for r in rows["product_days"] if r.get("advertisedAsin")]
    for d in products:
        d.pop("impressions", None)
    return {"search_terms": [{**ids(r), "ad_group_id": str(_given(r, "adGroupId")), "target_id": str(_given(r, "keywordId")), "term": r["searchTerm"], **_worth(r)}
                             for r in rows["search_terms"] if r.get("searchTerm")],
            "placements": [{**ids(r), "placement": PLACEMENTS.get(r.get("placementClassification"), "other"), **_worth(r)} for r in rows["placements"]],
            "campaign_days": days, "product_days": products}


# ---- change history

def _event(raw: dict) -> dict | None:
    ms = raw.get("timestamp")
    if not isinstance(ms, (int, float)) or raw.get("entityType") not in CHANGED or not raw.get("entityId") or not raw.get("changeType"):
        return None
    text = lambda v: None if v is None else str(v)  # noqa: E731
    return some(at=datetime.fromtimestamp(ms / 1000, UTC).isoformat(timespec="seconds"), object=CHANGED[raw["entityType"]], object_id=str(raw["entityId"]),
                campaign_id=text((raw.get("metadata") or {}).get("campaignId")), change=raw["changeType"].lower(), before=text(raw.get("previousValue")), after=text(raw.get("newValue")))


def history(c: Client, campaigns: list[str], upto: datetime) -> list[dict]:
    """Every change of these campaigns in the last 89 days, whoever made it, oldest first."""
    end = int(upto.timestamp() * 1000)
    start, seen = end - HISTORY_DAYS * 86_400_000, {}
    for i in range(0, len(campaigns), HISTORY_IDS):
        ids, token, pages = campaigns[i:i + HISTORY_IDS], None, set()
        while True:
            c.sleep(HISTORY_PAUSE_S)              # Amazon's quota for this call is small
            doc = c.read("POST", "/history", {"fromDate": start, "toDate": end, "count": 200, "sort": {"key": "DATE", "direction": "ASC"}, "eventTypes": {
                "CAMPAIGN": {"eventTypeIds": ids}, **{t: {"parents": [{"campaignId": x} for x in ids]} for t in CHANGED if t != "CAMPAIGN"}},
                **({"nextToken": token} if token else {})})
            if not isinstance(doc, dict) or not isinstance(doc.get("events"), list):
                raise Refusal("amazon_answer_unknown", "POST /history answered without `events`", f"{CLI} doctor --account --json")
            for e in filter(None, map(_event, doc["events"])):
                seen[json.dumps(e, sort_keys=True)] = e
            token = doc.get("nextToken")
            if not token or token in pages:
                break
            pages.add(token)
    return sorted(seen.values(), key=lambda e: e["at"])


# ---- the whole

def pull(c: Client, days: int) -> dict:
    if not 1 <= days <= MOST_DAYS:
        raise Refusal("usage", f"--days is 1 to {MOST_DAYS}: Amazon does not keep more for every report", f"{CLI} pull account --json")
    who, at = c.profile(), base.now()
    last = at.astimezone(ZoneInfo(who["timezone"])).date() - timedelta(days=SETTLED)
    first = last - timedelta(days=days - 1)
    rows, missing = reports(c, first, last)
    now_set = structure(c)                        # after the reports, which can take long: what is set now is read last
    changes = history(c, [x["campaign_id"] for x in now_set["campaigns"]], base.now())
    doc = {"read_at": base.now().isoformat(timespec="seconds"), "body": {
        "market": who["market"], "currency": who["currency"], "from": first.isoformat(), "to": last.isoformat(), "missing": missing,
        **now_set, **day_rows(rows), "changes": changes}}
    path = base.data_dir() / "account.json"
    base.save(path, doc)
    (base.data_dir() / "reports.json").unlink(missing_ok=True)      # kept until here: a run that stops goes on with them
    data = path.read_bytes()
    return {"source": "account", "fetched": [{"path": str(path), "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}],
            **({"warnings": [{"code": "report_missing", "params": {"reports": missing}}]} if missing else {})}


def export(out: str | None) -> dict:
    held = base.load(base.data_dir() / "account.json")
    if not held:
        raise Refusal("nothing_read", "The account was not read yet", f"{CLI} pull account --json")
    body = held["body"]
    return {"files": [base.deliver("amazon.ads/1", body, body["market"].lower(), held["read_at"][:10], out)]}
