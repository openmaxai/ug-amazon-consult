"""Process 5 as the engine runs it: for the listings whose turn it is, who competes with them (D1), how close each one is (D2, the agent's
proposal; D3, the client's word, or the agent's when none comes), what the closest ones sell on (D4), what of that is worth testing (D5,
D6), and the plan the client opens the new targets by (D7).

Reading the third party uses up a plan somebody pays for: a marketplace makes at most CALLS calls a month (R41), or what the operator sets, the
weekly look at our own ratings (process 4) included. What a run came to is in the day's document under `expand`. `expand.json` in the marketplace's folder keeps the calls of each month and, by
listing, the day its competitors were asked for and the day it was last searched for; `segments.json` each listing's share of the market it
sells in, a reading a month. A run the agent leaves for KEPT days, or that the client's stop met, ends unsaid.
"""

from __future__ import annotations

import dataclasses
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import advice
import answers
import hub as hubs
import words
from account import PAGE, WINDOW, back, named
from desk import ELSEWHERE, EVERY, NOT_READY, TRIES
from engines.flow import asks, facts
from engines.flow.executor import Outcome
from engines.flow.runner import Answer, RunKey, Step
from flow_3_daily_advice import month
from flow_5_competitors import expand

SCORES = "p5_D3"                             # the step the client answers
PACK, CONTRACT = "amazon-market", "competitor.asins/1"
CALLS_ENV = "AMAZON_CONSULT_COMPETITOR_CALLS"        # how many calls to the third party a marketplace may make in a month
CALLS = 110                                  # when the operator says nothing (R41)
STAGES = ("launch", "profit", "scale", "mature")
LINKS = 3                                    # listings searched for in one run: one question to the client holds no more
CANDIDATES, MAIN, BENCHMARKS, TERMS = 10, 3, 5, 10      # of a listing: competitors to score, main keywords, competitors and terms looked up
KEPT = 28                                    # days a run waits for the agent's scores and the client's word
SILENT = 7                                   # days the client has for the scores; then the agent's count, and the plan says so (R39)
NEW = "new"                                  # the campaign and ad group of a target that has no place yet: the client opens one
AGENT_WEIGHT, DECLINING = 0.7, 3             # of a competitor only the agent scored, in the market of a listing; months in a row it has to shrink
FEW, LOWER, DEARER = 0.2, 0.5, 1.3           # clearly behind another product: ratings to its, stars below its, price to its (R40)
MONTH_DAYS = 30
STORE, SEARCHES = "amazon-store", "amazon.search_terms/1"          # what those who search a term bought; the store's own report, it costs no call
SURE = ("loyal", "unknown", "open")          # what is known of a brand, the one that rules most out first
COST = 1 + MAIN + 1 + BENCHMARKS + 1 + TERMS # the most calls one listing takes
PARAMS = Path(__file__).resolve().parents[2] / "params" / "amazon-consult.params-1.schema.json"


def interval() -> int:
    """Days between two searches for one listing."""
    said = json.loads(PARAMS.read_text(encoding="utf-8"))["properties"]["expand_interval"]["default"]
    return int(said[1:-1]) * (7 if said[-1] == "W" else 1)


def allowed(env) -> int:
    """What the operator set, CALLS when nothing is set; anything that is not a whole number allows none."""
    said = str(env.get(CALLS_ENV) or "").strip()
    return CALLS if not said else int(said) if said.isdecimal() else 0


def left(folder: Path, day: str, calls: int) -> int:
    """How many of the month's calls are not used."""
    return calls - hubs.get(folder / "expand.json", {}).get("calls", {}).get(day[:7], 0)


def ripe(folder: Path, stages: dict, day: str) -> list[str]:
    """The listings whose turn it is, the one waiting longest first."""
    last = hubs.get(folder / "expand.json", {}).get("searched", {})
    return sorted((x for x, s in stages.items() if str(s).replace("-", "_") in STAGES and last.get(x, "") <= back(day, interval())), key=lambda x: (last.get(x, ""), x))


def due(folder: Path, stages: dict, day: str, calls: int) -> bool:
    return left(folder, day, calls) >= COST and bool(ripe(folder, stages, day))


def said_scores(text: str | None, n: int) -> dict[int, int] | bool | None:
    """The client's own words about a list of n: {} for a plain yes, {number: score} for what they want different, False for a plain no;
    None for anything else."""
    text = re.sub(r"#[a-z2-7]{6}", "", text or "").strip(" \n。.!！")
    if (plain := answers.verdict({SCORES: text}, SCORES)) is not None:
        return {} if plain else False
    pairs = re.findall(r"(\d+)\s*[=＝]\s*(\d+)", text)
    rest = re.sub(r"\d+\s*[=＝]\s*\d+|同意|[\s,，;；、。.]", "", text)
    got = {int(a): int(b) for a, b in pairs}
    return got if pairs and not rest and len(got) == len(pairs) and all(1 <= a <= n and b <= 10 for a, b in got.items()) else None


def tokens(text: str) -> str:
    return f" {' '.join(re.findall(r'\w+', text.lower()))} "


# ---- the account's side

def holds(a, listing: str) -> set[tuple[str, str]]:
    """What the listing targets already, one keyword or one product each; a product it once targeted counts too."""
    return {v for t in a.ads["targets"] if a.of(t) == listing and (v := a.exact(t)) and (t["state"] != "archived" or v[0] == "asin")}


def barred(a, listing: str, target: dict, past: dict) -> str | None:
    """Why a target that is not there yet is not opened: it is negated where it would go, or the listing's ads were clicked on it already, so
    the daily tuning decides on its own numbers. A launch tests its main keywords all the same."""
    text, at = target["value"].lower(), home(a, listing, target["kind"])
    words_ = f" {' '.join(text.split())} "
    if at and any(n["scopeId"] in at.values() and (n["text"].lower() == text if n["match"] == "exact" else f" {n['text'].lower()} " in words_) for n in a.negatives()):
        return "NEGATED"
    return "TRIED" if a.stages.get(listing) != "launch" and (past.get(text, NONE)["clicks"] or past.get(text, NONE)["spend"]) else None


def home(a, listing: str, kind: str) -> dict | None:
    """The ad group a new target goes to: in an exploring campaign the client has not set aside, beside targets of its kind or in an empty one."""
    want, found = "keyword" if kind == "keyword" else "product", []
    for g in a.ads["ad_groups"]:
        c = a.campaigns.get(g["campaign_id"], {})
        if (g["state"] == "enabled" == c.get("state") and c.get("targeting") != "auto" and a.of(g) == listing
                and g["campaign_id"] != a.performance.get(listing) and g["campaign_id"] not in a.hands_off):
            kinds = {t["kind"] for t in a.ads["targets"] if t["ad_group_id"] == g["ad_group_id"] and t["state"] != "archived"}
            if kinds <= {want}:
                found.append((not kinds, -(c.get("budget") or 0), g["ad_group_id"], {"campaignId": g["campaign_id"], "adGroupId": g["ad_group_id"]}))
    return min(found)[3] if found else None


def history(a, listing: str, last: str | None = None) -> dict:
    """{term: clicks, spend, orders, the days with one} of the listing's ads over the settled days (or those up to `last`) without a promotion;
    under None of all its terms."""
    out = {}
    for r in a.ads["search_terms"]:
        if a.of(r) == listing and r["date"] not in a.promo and r["date"] <= (last or a.settled):
            for k in (r["term"].lower(), None):
                at = out.setdefault(k, {"clicks": 0, "spend": 0.0, "orders": 0, "days": set()})
                at["clicks"], at["spend"], at["orders"] = at["clicks"] + r["clicks"], at["spend"] + r["spend"], at["orders"] + r["orders"]
                at["days"] |= {r["date"]} if r["orders"] else set()
    return out


NONE = {"clicks": 0, "spend": 0.0, "orders": 0, "days": set()}


def rate(past: dict) -> dict:
    """The listing's conversion rate, when anybody clicked."""
    every = past.get(None, NONE)
    return {"listingConversionRate": min(1, every["orders"] / every["clicks"])} if every["clicks"] else {}


def paid(a, listing: str) -> float | None:
    """What a piece of the listing sells for: as it sold on the judged days, else as the store asks."""
    revenue, units = a.sold(a.judged(WINDOW)).get(listing, (0, 0))
    asked = [p["price"] for p in a.products if p["currency"] == a.cur and any(a.listing_of.get(r["value"]) == listing for r in p.get("refs", []))]
    return revenue / units if revenue and units else sum(asked) / len(asked) if asked else None


def unsold(site, listing: str) -> bool:
    """Whether the listing has just begun, can be bought and has stock, and nothing of it was sold: how long the stock lasts cannot be told
    then, and that is no reason to keep its first ads back."""
    if site.account.stages.get(listing) != "launch" or site.shop.orders is None:
        return False
    x = next((x for x in site.shop.stock() if x["listingId"] == listing), None)
    return bool(x) and x["buyable"] and not any(v.get("readingStale") or v["unitsSold"] for v in x["variants"]) and any(v["fulfillable"] for v in x["variants"])


def closed(site, listing: str, stock: list[dict]) -> bool:
    """Whether nothing new may be opened for the listing now: it is in decline, it runs short, nobody can buy it, the month's money is
    spoken for, or nobody can tell (its stock, no cap agreed, the month's first days, spend not read in full)."""
    if site.account is None or site.stale or site.stopped:
        return True
    off = {x["listingId"] for x in stock if x["stock"] != "enough" and not (x["stock"] == "unknown" and unsold(site, x["listingId"]))}
    return listing in off or not month.room(site) or site.account.stages.get(listing) not in STAGES


def plan(site, listing: str, targets: list[dict]) -> dict:
    """`expand.new_targets` of one listing with today's account: the bid of each target, or why it has none."""
    a, past = site.account, history(site.account, listing)
    price = paid(a, listing)
    line = {"acos": site.acos(listing), **({"averagePrice": a.money(price)} if price else {})}
    rows = [{"kind": t["kind"], "value": t["value"], **{k: past.get(t["value"].lower(), NONE)[k] for k in ("clicks", "orders")},
             **({"relevanceSource": t.get("source", "client")} if t["kind"] == "asin" else {}), **(home(a, listing, t["kind"]) or {"campaignId": NEW, "adGroupId": NEW})} for t in targets]
    return expand.new_targets([{"listingId": listing, "breakEven": line, **rate(past), "targets": rows}], own_asins=sorted(a.listing_of))


def clicked(a, listing: str) -> dict[str, dict]:
    """The products of others whose pages the listing's own ads were clicked on: {product: clicks, orders}, the most clicked first."""
    past = history(a, listing, a.ads["to"])
    mine = {x.upper(): n for x, n in past.items() if x and PAGE.fullmatch(x) and n["clicks"] and x.upper() not in a.listing_of}
    return dict(sorted(mine.items(), key=lambda x: (-x[1]["clicks"], x[0])))


def suggested(a, t: dict) -> dict | None:
    """What the third party says a click on this keyword costs, in the account's own money; None when it was not read or is nothing."""
    bid = t.get("bid")
    return a.money(bid["amount"]) if bid and bid["currency"] == a.cur and round(bid["amount"], 2) > 0 else None


def lower(a, c: dict, t: dict) -> dict:
    """The change that opens a new keyword, at the third party's price when that is below what breaks even (R42); both are kept to be told."""
    if c["kind"] != "harvest_exact":
        return c
    most, there = c["proposed"]["money"], suggested(a, t)
    return {**c, "proposed": {**c["proposed"], "money": min(most, there or most, key=lambda x: x["amount"])},
            "evidence": {**c["evidence"], "mostBid": most, **({"suggestedBid": there} if there else {})}}


def first_bid(a, listing: str, t: dict, past: dict) -> dict | None:
    """The change that opens the keyword of a launch whose ads nobody has clicked on: there is no conversion rate to work a bid out from, so
    it is the third party's, and said to be an estimate (R41). None when it is another case, or no bid was read."""
    bid = suggested(a, t)
    if a.stages.get(listing) != "launch" or past.get(None, NONE)["clicks"] or not bid:
        return None
    return {"kind": "harvest_exact", "target": home(a, listing, "keyword") or {"campaignId": NEW, "adGroupId": NEW},
            "proposed": {"money": bid, "text": t["value"]}, "evidence": {"listingId": listing, "estimated": True}}


def behind(ours: dict, theirs: list[dict]) -> tuple[list[str], list[str]]:
    """(what our product is clearly behind more than half of the others of a page in, what could not be compared)."""
    out, blank = [], []
    for k, worse in (("ratings", lambda o, m: o < FEW * m), ("rating", lambda o, m: o <= m - LOWER), ("price", lambda o, m: o >= DEARER * m)):
        there = [x[k] if k != "price" else x[k]["amount"] for x in theirs if k in x and (k != "price" or x[k]["currency"] == ours.get("price", x[k])["currency"])]
        if k not in ours or not there:
            blank.append(k)
        elif 2 * sum(worse(ours[k] if k != "price" else ours[k]["amount"], x) for x in there) > len(there):
            out.append(k)
    return out, blank


def segment(kept: list[dict], month_: str, ours: int, rivals: list[tuple[float, int | None]]) -> list[dict]:
    """The readings of a listing's market with this month's: our units and the competitors', each by how close it is."""
    whole, there = sum(w for w, _ in rivals), [(w, u) for w, u in rivals if u is not None]
    if not there or not whole:
        return kept
    row = {"month": month_, "ours": ours, "theirs": round(sum(w * u for w, u in there), 2), "coverage": round(sum(w for w, _ in there) / whole, 4)}
    return [*(x for x in kept if x["month"] != month_), row][-6:]


def shrinks(rows: list[dict]) -> bool | None:
    """Whether the market got smaller DECLINING months in a row; None when so many were not read. A month with fewer competitors read is no fall."""
    last = rows[-DECLINING - 1:]
    year = [int(x["month"][:4]) * 12 + int(x["month"][5:]) for x in last]
    if len(last) <= DECLINING or year[-1] - year[0] != DECLINING:
        return None
    return all(b["ours"] + b["theirs"] < a["ours"] + a["theirs"] and b["coverage"] >= a["coverage"] for a, b in zip(last, last[1:]))


# ---- what was read of the competitors

UNASKED = {"command_missing", "usage", "bad_input", "no_key", "bad_key", "over_cap", "bad_market",                      # refused before asking, unless something was fetched first
           "connector_unavailable", "connector_not_authorized", "connector_needs_reauth", "connector_needs_selection", "connector_needs_yes"}


def read(site, tool: str, n: int, *args: str) -> bool:
    """At most n calls to the third party; False when it did not answer, or when the month has fewer left. What it answered is kept by the
    capability; what it took is counted in the month it is asked."""
    path, today = site.folder / "expand.json", site.now[:10]
    if left(site.folder, today, site.calls) < n:
        site.tell("operator", f"{site.market} 的竞品数据没读完：第三方这个月可用的次数不够了，每月上限由你在 {CALLS_ENV} 里定，现在是 {site.calls}。", key="unread:competitors:allowance")
        return False
    try:
        used = site.hub.ask(PACK, "pull", "sellersprite", "--tool", tool, "--market", site.market, *args, "--cap", str(n), "--apply").get("requested", n)
        ok = True
    except hubs.Unavailable as e:
        used, ok = 0 if e.code in UNASKED and not e.params.get("fetched") else n, False          # otherwise it may have been counted
        site.tell("operator", f"{site.market} 的竞品数据没读到（{e.code}）：{str(e)[:200]}", key=f"unread:competitors:{e.code}")
    kept = hubs.get(path, {})
    months = kept.get("calls", {})
    hubs.put(path, {**kept, "calls": {**months, today[:7]: months.get(today[:7], 0) + used}})
    return ok


def read_terms(site, tool: str, terms: list[str], n: int, *args: str) -> bool:
    path = site.folder / "terms.txt"
    path.write_text("\n".join(terms) + "\n", encoding="utf-8")
    return read(site, tool, n, *args, "--keywords-file", str(path))


def scores(site, listing: str) -> dict[str, float]:
    """{competitor: the client's score} of one listing."""
    return {k.partition("/")[2]: v for k, v in site.known.each("competitor_relevance").items() if k.startswith(f"{listing}/")}


def told_of(site, asins: list[str]) -> dict | None:
    """What was read about these products of ours; None when it cannot be had."""
    try:
        return hubs.parse(site.hub.file(PACK, CONTRACT, "--market", site.market, "--asins", ",".join(asins)), CONTRACT)
    except hubs.Unavailable as e:
        site.tell("operator", f"{site.market} 的竞品清单拿不到（{e.code}）：{str(e)[:200]}", key=f"unread:competitors:{e.code}")
        return None


def competitors(site, asin: str, stay=()) -> tuple[list[dict] | None, dict, dict[str, str]]:
    """(the competitors of one product of ours, one of each family of variants, None when the list cannot be had; {term: what is known of
    it}; {product: its brand}, our own and every variant included). `stay`: those that stand for their family whatever was read since."""
    doc = told_of(site, [asin])
    if doc is None:
        return None, {}, {}
    out, every = {}, [c for p in doc["products"] if p["asin"] == asin for c in p["candidates"]]
    brand = {c["asin"]: c["brand"] for c in every if tokens(c.get("brand") or "").strip()}
    mine = [c for c in every if c["asin"] not in site.account.listing_of]
    for c in sorted(mine, key=lambda c: (c["asin"] not in stay, -len(c["evidence"]), -c.get("units_month", 0), c["asin"])):
        out.setdefault(c.get("parent", c["asin"]), {**c, **({"converts_on": [t.lower() for t in c["converts_on"]]} if "converts_on" in c else {})})
    return list(out.values()), {k["keyword"].lower(): k for k in doc.get("keywords", [])}, brand


def pages(site, asin: str) -> dict[str, dict]:
    """{product: what its page says} of every product read for one of ours, our own included."""
    doc = hubs.parse(site.hub.file(PACK, CONTRACT, "--market", site.market, "--asins", asin), CONTRACT)
    return {c["asin"]: c for p in doc["products"] if p["asin"] == asin for c in [*p["candidates"], p]}


def own_brands(site, brand: dict[str, str]) -> list[str]:
    return sorted({*site.account.brands, *(b for x, b in brand.items() if x in site.account.listing_of)})


def searched(site, brands: dict[str, dict[str, str]]) -> dict | None:
    """{listing: {brand: what those who search its name bought last week}} (R21), None while the store's report is made. `brands`: {listing:
    {product: brand}} of the competitors. The core draws the line, on a product of the brand; `share` is what is known to be the brand's
    own, so where a product of an unknown brand could take it over the line the verdict is unknown, like where the search is not listed."""
    names = sorted({b for mine in brands.values() for b in mine.values()})
    terms, doc = site.folder / "brands.txt", None
    if names:
        terms.write_text("\n".join(sorted({x for b in names for x in (b.strip().lower(), tokens(b).strip())})) + "\n", encoding="utf-8")
        try:
            site.hub.ask(STORE, "pull", "terms", "--terms", str(terms))
            doc = hubs.parse(site.hub.file(STORE, SEARCHES), SEARCHES)
            if doc["market"] != site.market:
                raise hubs.Unavailable(STORE, f"it reads {doc['market']}, not {site.market}", ELSEWHERE)
        except hubs.Unavailable as e:
            tries = site.doc["expand"].get("tries", 0) + 1
            site.save(expand={**site.doc["expand"], "tries": tries})
            if e.code == NOT_READY and tries < TRIES:
                return None
            doc = None
            site.tell("operator", f"{site.market} 搜竞品牌子的人买了谁的，没读到（{e.code}）：{str(e)[:200]}。这些品牌词这次不投。", key=f"unread:terms:{e.code}")
    found = {tokens(t["term"]): t for t in (doc or {"terms": []})["terms"]}
    out, own = {}, dict.fromkeys(site.account.listing_of, "")
    for listing, mine in brands.items():
        of = {**{x: tokens(b) for x, b in mine.items()}, **own}
        for x, b in sorted(mine.items()):
            t = found.get(tokens(b))
            if b in out.setdefault(listing, {}):
                continue
            if not t or not t["top"]:
                out[listing][b] = {"verdict": "unknown"}
                continue
            share = sum(p.get("purchase_share", 0) for p in t["top"] if of.get(p["asin"]) == tokens(b))
            blank = any("purchase_share" not in p for p in t["top"] if of.get(p["asin"], tokens(b)) == tokens(b))
            most = 1 if blank else share + sum(p["purchase_share"] for p in t["top"] if p["asin"] not in of)
            loyal, may = (expand.gate([x], [{"kind": "asin", "value": x, "competitorBrand": b, "brandOwnPurchaseShare": min(1, round(n, 6))}])["candidates"][0]["decision"] == "blocked"
                          for n in (share, most))
            out[listing][b] = {"verdict": "loyal" if loyal else "unknown" if may else "open", "share": round(min(1, share), 6), "term": t["term"], "from": doc["from"], "to": doc["to"],
                               "top": [{**p, **({"brand": mine[p["asin"]]} if p["asin"] in mine else {})} for p in t["top"]]}
    return out


def steps(open_site, db: Path, heard: dict, calls: int) -> dict:
    record = facts.path_beside(db)

    def opened(call):
        site = open_site(call)
        site.calls = calls
        return site

    def over(site) -> bool:
        """Whether the run is to end here: the client's stop holds, the day it began on is too long ago, or its account is gone. What it had
        begun is dropped without a word, and its listings have their turn again."""
        if not (site.stopped or site.day < back(site.now[:10], KEPT) or site.account is None):
            return False
        path, links = site.folder / "expand.json", site.doc.get("expand", {}).get("links", {})
        kept = hubs.get(path, {})
        if links:
            hubs.put(path, {**kept, "searched": {x: d for x, d in kept.get("searched", {}).items() if x not in links}})
            site.save(expand={"links": {}})
        return True

    # D1

    def scan(call):
        site = opened(call)
        if waiting := site.fetch("ads", "catalog", "orders"):
            return waiting
        a, room = site.account, left(site.folder, call.now[:10], calls) // COST
        if "expand" not in site.doc:
            site.save(expand={"links": {}})
        if not room:
            site.tell("operator", f"{site.market} 没有找新投放：第三方竞品数据这个月可用的次数不够。一个链接最多要 {COST} 次，每月上限由你在 {CALLS_ENV} 里定，现在是 {calls}。")
            return Answer(Outcome.DONE)
        turn = [x for x in ripe(site.folder, a.stages, site.day) if (x in a.campaign_listing.values() or a.stages[x] == "launch") and not closed(site, x, site.doc.get("stock", []))] if a else []
        units, mine = {}, site.doc["expand"]
        for o in (a.orders or {}).get("orders", []) if a else []:
            for line in o["lines"]:
                units[line["product_id"]] = units.get(line["product_id"], 0) + line["quantity"]
        for listing in turn[:max(0, min(room, LINKS - len(mine["links"])))]:
            own = [x for x, of in a.listing_of.items() if of == listing]
            if not own:
                continue
            asin = min(own, key=lambda x: (-units.get(x, 0), x))                    # the product of the listing that sells most stands for it
            main = (site.known.get("main_keywords", listing) or [])[:MAIN]
            known, seen, path = scores(site, listing), clicked(a, listing), site.folder / "expand.json"
            if hubs.get(path, {}).get("asked", {}).get(listing, "") <= back(site.day, interval()):          # else the capability has it already
                if not read(site, "asin_competitor", 1, "--asins", asin):
                    break
                kept = hubs.get(path, {})
                hubs.put(path, {**kept, "asked": {**kept.get("asked", {}), listing: site.day}})
                if main:
                    read_terms(site, "traffic_keyword", main, len(main), "--asins", asin)
                read(site, "competitor_lookup", 1, "--asins", ",".join([asin, *list(seen)[:CANDIDATES]]), "--for", asin)
            found, _, brand = competitors(site, asin, known)
            if found is None:
                break
            hit = {x: [f"自己的广告在它的页面上被点了 {n['clicks']} 次，出了 {n['orders']} 单"] for x, n in seen.items()}
            there = {c["asin"] for c in found} | set(known) | set(brand)
            rows = [{**{k: c[k] for k in ("asin", "brand", "title", "price", "rating", "ratings", "units_month") if k in c}, "evidence": [*hit.get(c["asin"], []), *c["evidence"]][:5]}
                    for c in found if c["asin"] not in known]
            rows += [{"asin": x, "evidence": said} for x, said in hit.items() if x not in there]
            mine["links"][listing] = {"asin": asin, "candidates": rows[:CANDIDATES], "clicked": list(seen)}
            site.save(expand=mine)
            kept = hubs.get(path, {})
            hubs.put(path, {**kept, "searched": {**kept.get("searched", {}), listing: site.day}})
        return Answer(Outcome.DONE)

    def listed(site) -> list[tuple[str, dict]]:
        """The competitors nobody has scored, in the order the client sees them."""
        return [(x, c) for x, link in site.doc["expand"]["links"].items() for c in link["candidates"]]

    # D2

    def proposed(call, a):
        site = opened(call)
        given, wrong = (a["data"] or {}).get("scores"), []
        for listing, c in listed(site):
            one = ((given.get(listing) or {}) if isinstance(given, dict) else {}).get(c["asin"])
            if not isinstance(one, dict) or type(one.get("score")) is not int or not 0 <= one["score"] <= 10 or not str(one.get("why") or "").strip():
                wrong.append(f"{listing} {c['asin']}: give a whole score from 0 to 10 and why")
            else:
                c.update(score=one["score"], why=" ".join(str(one["why"]).split())[:80])
        if wrong:
            return Answer(Outcome.WAITING, detail="; ".join(wrong))
        site.save()
        return Answer(Outcome.DONE)
    work = asks.worked(db, proposed)

    def score(call):
        site = opened(call)
        return Answer(Outcome.DONE) if over(site) or not listed(site) else work.run(call)

    # D3

    def handed(data, n: int):
        return ({} if data["yes"] else False) if isinstance(data.get("yes"), bool) else said_scores(str(data.get(SCORES) or ""), n)

    def fits(ask, data) -> str | None:
        n = len(listed(opened(SimpleNamespace(run=RunKey(ask["flow"], ask["obj"], ask["day"]), now=ask["since"]))))
        own = said_scores(heard.get(ask["code"]), n)
        if own is None:
            return f"The client has to write the code and 同意, 不同意, or only what they want different as number=score (1 to {n}, 0 to 10), in their own chat."
        return None if handed(data, n) == own else "Hand in exactly what the client wrote, as text."

    def confirmed(call, a):
        site = opened(call)
        rows = listed(site)
        own = handed(a["data"], len(rows))
        for n, (listing, c) in enumerate(rows, 1):                          # a plain no: none of them competes
            facts.record(record, "competitor_relevance", own.get(n, c["score"]) if own is not False else 0, a["by"], a["at"], f"p5/{site.market}/{site.day}, answer #{a['code']}",
                         entity=f"{listing}/{c['asin']}", market=site.market)
        return Answer(Outcome.DONE)
    told = asks.asked(db, confirmed, check=fits)

    def confirm(call):
        site = opened(call)
        if over(site) or not (rows := listed(site)):
            return Answer(Outcome.DONE)
        if SCORES not in site.doc.get("texts", {}):
            site.save(texts={**site.doc.get("texts", {}), SCORES: words.ask_scores(site.market, rows)})
        today = call.now[:10]
        if "asked" not in site.doc["expand"]:
            site.save(expand={**site.doc["expand"], "asked": today})
        got = told.run(call)
        if got.outcome is Outcome.WAITING and site.doc["expand"]["asked"] <= back(today, SILENT):          # no word: the agent's scores, said as such, and no fact
            for link in site.doc["expand"]["links"].values():
                link["unconfirmed"] = bool(link["candidates"])
            site.save()
            return Answer(Outcome.DONE)
        return got

    # D4

    def market(site, listing: str, rivals: list[tuple[float, int | None]]) -> None:
        """How big the listing's market is and how much of it is ours, for the restocking advice (process 2)."""
        a, path = site.account, site.folder / "segments.json"
        _, ours = a.sold(a.latest(MONTH_DAYS, promo=True)).get(listing, (0, 0))
        kept = hubs.get(path, {})
        rows = segment(kept.get(listing, {}).get("months", []), site.day[:7], ours, rivals)
        if rows and rows[-1]["month"] == site.day[:7]:
            whole = rows[-1]["ours"] + rows[-1]["theirs"]
            shrink = shrinks(rows)
            hubs.put(path, {**kept, listing: {"day": site.day, "months": rows, **({"share": round(rows[-1]["ours"] / whole, 4)} if whole else {}),
                                              **({} if shrink is None else {"declining": shrink})}})

    def research(call):
        site = opened(call)
        if over(site):
            return Answer(Outcome.DONE)
        mine, theirs = site.doc["expand"], {}

        def once(link, what: str, ask) -> bool:
            """Asked for once, also when the step has to be run again."""
            if what not in link.setdefault("read", []) and ask():
                link["read"].append(what)
                site.save(expand=mine)
            return what in link["read"]

        for listing, link in mine["links"].items():
            asin, known = link["asin"], scores(site, listing)
            found, _, _ = competitors(site, asin, known)
            agent = {c["asin"]: c["score"] for c in link["candidates"] if "score" in c and c["asin"] not in known} if link.get("unconfirmed") else {}
            units = {c["asin"]: c.get("units_month") for c in found or []}
            rows = [{"asin": x, **({"clientScore": known[x]} if x in known else {"agentScore": agent[x]}), **({"monthlyUnits": units[x]} if units.get(x) is not None else {})}
                    for x in dict.fromkeys([*units, *link.get("clicked", [])]) if x in known or x in agent]
            if "benchmarks" not in link:
                got = expand.benchmarks(rows) if rows else {"competitors": [], "benchmarks": []}
                link.update(benchmarks=[b["asin"] for b in got["benchmarks"]][:BENCHMARKS], close=[c["asin"] for c in got["competitors"] if c["tier"] == "invest"])
                link["byAgent"] = sorted(x for x in agent if x in link["close"] or x in link["benchmarks"])
                if found is not None:
                    market(site, listing, [((known[x] if x in known else agent[x] * AGENT_WEIGHT) / 10, units.get(x)) for x in (r["asin"] for r in rows) if (known.get(x) or agent.get(x))])
            on_top = link["benchmarks"]
            got = found is not None and (not on_top or once(link, "keyword_order", lambda: read(site, "keyword_order", len(on_top), "--asins", ",".join(on_top))))
            found, _, brand = competitors(site, asin, on_top) if got and on_top else (found, {}, {})
            if not got or found is None:
                link.update(benchmarks=[], unread=True)
            if not link["benchmarks"]:
                continue
            mine["own"] = sorted({*mine.get("own", []), *own_brands(site, brand)})
            ours = {tokens(b) for b in own_brands(site, brand)}
            theirs[listing] = {x: b for x, b in brand.items() if x not in site.account.listing_of and tokens(b) not in ours}

        # what the buyers who search the brands of the competitors buy: one report for every listing
        if theirs and "brands" not in mine:
            got = searched(site, theirs)
            if got is None:
                later = (datetime.fromisoformat(call.now) + timedelta(minutes=EVERY)).isoformat()
                return Answer(Outcome.WAITING, retry_at=later, retry_limit=TRIES + 1, code=NOT_READY, detail="terms")
            for listing, x in got.items():
                mine["links"][listing]["brands"] = x
            mine["brands"] = True
            site.save(expand=mine)
            path, seen = site.folder / "brands.json", {}
            for b, x in (one for of in got.values() for one in of.items()):          # the daily tuning opens no keyword on a brand these rule out (R21)
                if b not in seen or SURE.index(x["verdict"]) < SURE.index(seen[b]["verdict"]):
                    seen[b] = {k: x[k] for k in ("verdict", "share", "from", "to") if k in x}
            kept = hubs.get(path, {})
            hubs.put(path, {"own": sorted({*kept.get("own", []), *mine["own"]}), "theirs": {**kept.get("theirs", {}), **seen}})

        for listing in theirs:
            link = mine["links"][listing]
            asin, on_top = link["asin"], link["benchmarks"]
            found, terms, _ = competitors(site, asin, on_top)
            if found is None:
                link.update(benchmarks=[], unread=True)
                continue
            on = {c["asin"]: c.get("converts_on", []) for c in found if c["asin"] in on_top}
            for b in theirs[listing].values():
                link.setdefault("brands", {}).setdefault(b, {"verdict": "unknown"})
            there = {v for k, v in holds(site.account, listing) if k == "keyword"}
            link["already"] = sorted({t for ts in on.values() for t in ts} & there)
            every = sorted({t for ts in on.values() for t in ts} - there)
            link["branded"] = {t: b for t in every if (b := named(t, link["brands"]))}          # the longest name in the term is its brand
            link["brands"] = {b: x for b, x in link["brands"].items() if b in {*link["branded"].values(), *(theirs[listing].get(x) for x in on_top)}}          # the others change nothing
            launch = site.account.stages.get(listing) == "launch"                                              # it tests what the market searches, not a brand
            every = [t for t in every if t not in link["branded"] or (not launch and link["brands"][link["branded"][t]]["verdict"] == "open")]
            shared = {t: sum(t in ts for ts in on.values()) for t in every}
            if blank := sorted((t for t in every if "searches" not in terms.get(t, {})), key=lambda t: (-shared[t], t))[:40]:
                once(link, "keyword_miner", lambda: read_terms(site, "keyword_miner", blank, 1))          # so many terms go in one call
                terms = competitors(site, asin, on_top)[1]
            if every:                                                                                          # the terms looked up are few: none is spent on one that cannot pass
                looked = expand.gate([], [{"kind": "keyword", "value": t, **({"monthlySearches": terms[t]["searches"]} if "searches" in terms.get(t, {}) else {})} for t in every],
                                     own_brands=mine["own"] or None)["candidates"]
                link["dropped"] = {x["value"]: x["reason"]["code"] for x in looked if "reason" in x and x["reason"]["code"] in ("VOLUME_UNKNOWN", "BELOW_VOLUME_FLOOR", "OWN_BRAND")}
                every = [t for t in every if t not in link["dropped"]]
            if launch:
                pool = [{"asin": x, "terms": [{"keyword": t, **({"monthlySearches": terms[t]["searches"]} if "searches" in terms.get(t, {}) else {})} for t in ts if t in every]} for x, ts in on.items()]
                every = [t["keyword"] for t in expand.launch_terms(pool)["terms"]]
            link.setdefault("terms", sorted(every, key=lambda t: (-shared[t], -terms.get(t, {}).get("searches", 0), t))[:TERMS])
            if link["terms"]:
                once(link, "traffic_keyword", lambda: read_terms(site, "traffic_keyword", link["terms"], len(link["terms"]), "--asins", asin))
        site.save(expand=mine)
        return Answer(Outcome.DONE)

    # D5

    def gate(call):
        site = opened(call)
        mine = site.doc["expand"]
        for listing, link in ((k, x) for k, x in mine["links"].items() if x.get("benchmarks")):
            found, terms, brand = competitors(site, link["asin"], link["benchmarks"])
            if found is None:
                link.update(benchmarks=[], unread=True)
                continue
            shares, page = link.get("brands", {}), pages(site, link["asin"])
            link["facts"] = {x: {**{k: page[x][k] for k in ("price", "rating", "ratings", "read_on") if k in page[x]},
                                 **{k: d[k] for d in page[x].get("days", []) for k in ("price", "rank", "day") if k in d}} for x in link["benchmarks"] if x in page}

            def of(name) -> dict:
                """The brand as the core takes it: no share where it cannot be told."""
                got = shares.get(name, {"verdict": "unknown"})
                return {"competitorBrand": name, **({"brandOwnPurchaseShare": got["share"]} if got["verdict"] != "unknown" else {})}
            rows = [{"kind": "asin", "value": x, **(of(brand[x]) if x in brand else {})} for x in link["benchmarks"]]
            for t in link["terms"]:
                known = terms.get(t, {})
                rows.append({"kind": "keyword", "value": t, **({"monthlySearches": known["searches"]} if "searches" in known else {}),
                             **({"pageOneAsins": known["page_one"]["asins"]} if "page_one" in known else {}), **(of(link["branded"][t]) if t in link["branded"] else {})})
            said = {"loyal": "BRAND_LOYAL", "unknown": "BRAND_SHARE_UNKNOWN", "open": "BRAND_NOT_NOW"}
            link["judged"] = [{**x, **({"bid": terms[x["value"]]["suggested_bid"]} if "suggested_bid" in terms.get(x["value"], {}) else {}), **({"searches": terms[x["value"]]["searches"]} if "searches" in terms.get(x["value"], {}) else {}), **({"reason": x["reason"]["code"]} if "reason" in x else {})}
                              for x in expand.gate(link["close"], rows, own_brands=own_brands(site, brand) or None)["candidates"]]
            link["judged"] += [{"kind": "keyword", "value": t, "decision": "blocked", "reason": said[shares.get(b, {"verdict": "unknown"})["verdict"]]} for t, b in link["branded"].items() if t not in link["terms"] and t not in link.get("dropped", {})]
            link["judged"] += [{"kind": "keyword", "value": t, "decision": "blocked", "reason": why} for t, why in link.get("dropped", {}).items()]
            price = paid(site.account, listing)
            family = [link["asin"], *(x for x, of_ in site.account.listing_of.items() if of_ == listing)]
            shown = [{k: page[x][k] for k in ("price", "rating", "ratings", "read_on") if k in page[x]} for x in family if x in page]
            link["ours"] = next((x for x in shown if x.keys() & {"rating", "ratings"}), {})
            ours = {**({"price": site.account.money(price)} if price else {}), **link["ours"]}
            for x in link["judged"]:
                if x["decision"] == "targetable":
                    top = [x["value"]] if x["kind"] == "asin" else [y for y in terms.get(x["value"], {}).get("page_one", {}).get("asins", []) if y not in site.account.listing_of]
                    x["behind"], x["blank"] = behind(ours, [page[y] for y in top if y in page])
        site.save(expand=mine)
        return Answer(Outcome.DONE)

    # D6

    def focus(site, listing: str, good: list[dict]) -> list[dict]:
        """A launch tests one main keyword at a time: none while one that runs has no verdict yet, else the best of the new ones."""
        a, past = site.account, history(site.account, listing)
        every = past.get(None, NONE)

        def row(t, searches=0):
            at = past.get(t, NONE)
            return {"keyword": t, "monthlySearches": searches, "clicks": at["clicks"], "spend": a.money(at["spend"]), "orders": at["orders"], "orderDays": len(at["days"]),
                    **rate(past), **({"listingClickPrice": a.money(every["spend"] / every["clicks"])} if every["clicks"] and every["spend"] else {})}
        running = [row(v) for k, v in sorted({v for v in map(a.exact, (t for t in a.live_targets() if a.of(t) == listing)) if v}) if k == "keyword"]
        if running and expand.focus_keyword(running)["status"] == "picked":
            return []
        if not every["clicks"]:                                         # no rate of its own to weigh them by: what the market searches most
            return [] if running else sorted(good, key=lambda t: (-t.get("searches", 0), t["value"]))[:1]
        got = expand.focus_keyword([row(t["value"], t.get("searches", 0)) for t in good]) if good else {"status": "none_open"}
        return [t for t in good if got["status"] == "picked" and t["value"] == got["focus"]["keyword"]]

    def of_today(call):
        """The account as it is when the plan is made: the client may have taken days to answer."""
        site = opened(call)
        today = opened(SimpleNamespace(run=RunKey(call.run.flow, call.run.obj, call.now[:10]), now=call.now)) if site.day < call.now[:10] else site
        return site, today

    def choose(call):
        site, today = of_today(call)
        if over(site):
            return Answer(Outcome.DONE)
        mine = site.doc["expand"]
        if mine["links"] and today is not site and (waiting := today.fetch("ads", "catalog", "orders")):
            return waiting
        a, said_no = today.account, advice.load(today)
        for listing, link in mine["links"].items():
            link.update(chosen=[], left=[])
            if link.get("unread") or not link.get("benchmarks"):
                continue
            if a is None or closed(today, listing, today.doc.get("stock") or site.doc.get("stock", [])):
                link["closed"] = True
                continue
            good = [t for t in link.get("judged", []) if t["decision"] == "targetable" and (t["kind"], t["value"]) not in holds(a, listing)]
            if a.stages.get(listing) == "launch":
                good = focus(today, listing, [t for t in good if t["kind"] == "keyword"])
            past = history(a, listing, a.ads["to"])
            no = {t["value"]: why for t in good if (why := barred(a, listing, t, past))}
            rows = {t["value"]: {**t, **({"source": "agent"} if t["value"] in link.get("byAgent", []) else {})} for t in good if t["value"] not in no}
            for t in plan(today, listing, list(rows.values()))["targets"] if rows else []:
                of = rows[t["value"]]
                c = lower(a, t["change"], of) if t["status"] == "proposed" else first_bid(a, listing, of, past) if t["reason"]["code"] == "NO_BID" else None
                if c is None:
                    no[t["value"]] = t["reason"]["code"]
                    continue
                c = {**c, "evidence": {**c["evidence"], "reasonCode": "NEW_FROM_COMPETITOR" if c["kind"] == "harvest_exact" else "NEW_COMPETITOR_PRODUCT",
                                       **{k: of[k] for k in ("behind", "blank") if of.get(k)}}}
                if advice.declined(today, c, said_no):
                    no[t["value"]] = "DECLINED"
                else:
                    link["chosen"].append(c)
            link["left"] = [{"kind": t["kind"], "value": t["value"], "why": no[t["value"]]} for t in link.get("judged", []) if t["value"] in no]
        site.save(expand=mine)
        return Answer(Outcome.DONE)

    # D7

    def hand_over(call):
        site, today = of_today(call)
        links = site.doc["expand"]["links"]
        if not links or over(site):
            return Answer(Outcome.DONE)
        sure = {x for x, link in links.items() if not link.get("unread") and not link.get("closed")}
        names = words.Names(today.account.ads) if today.account else None
        told = advice.offer(today, "competitors", [c for link in links.values() for c in link["chosen"]], over=lambda e: e["change"]["evidence"].get("listingId") in sure)
        rows = advice.number_lines(today, [x["change"] for x in told], lambda c: words.change(c, names))
        by = {}
        for (n, line), x in zip(rows, told):
            by.setdefault(x["change"]["evidence"]["listingId"], []).append((n, line, x["change"]))
        today.tell("client", words.expanded(today.market, today.day, links, by, today.several, today.doer))
        return Answer(Outcome.DONE)

    return {"p5_D1": Step(scan), "p5_D2": dataclasses.replace(work, run=score), SCORES: dataclasses.replace(told, run=confirm), "p5_D4": Step(research),
            "p5_D5": Step(gate), "p5_D6": Step(choose), "p5_D7": Step(hand_over)}
