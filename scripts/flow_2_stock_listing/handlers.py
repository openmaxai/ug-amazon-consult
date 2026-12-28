"""Process 2 as the engine runs it: what is in stock and on sale (E1), how long it lasts (E2), budgets to tighten, put back or pause (E4),
what to restock (E5) and what the client should know (E6). The changes go on the day's list (process 3)."""

from __future__ import annotations

import advice
import hub as hubs
import words
from account import RECENT, WINDOW, back
from engines.flow.executor import Outcome
from engines.flow.runner import Answer, Step
from flow_2_stock_listing import watch
from flow_3_daily_advice import month

COMPETITORS = "competitor.asins/1"
URGENT, DAILY, ALERT_DAYS = ("SPEND_SPIKE", "SPEND_ON_INACTIVE_LISTING", "OUT_OF_STOCK"), 1, 3          # money goes out, or a chance passes, day by day
COMPETITOR_DAYS = 2                          # a competitor's last day older than this says nothing about today


def competitors(site) -> list[dict]:
    """The competitors with a day recent enough; what was read of them earlier, never a paid read."""
    try:
        doc = hubs.parse(site.hub.file("amazon-market", COMPETITORS, "--market", site.market), COMPETITORS)
    except hubs.Unavailable:
        return []
    out = {}
    for c in (c for p in doc["products"] for c in p["candidates"] if c.get("days")):
        days = sorted(c["days"], key=lambda d: d["day"])
        if days[-1]["day"] >= back(site.day, COMPETITOR_DAYS):
            out[c["asin"]] = {"asin": c["asin"], "days": [
                {"date": d["day"], **({"offerCount": d["offers"]} if "offers" in d else {}), **({"buyBoxPrice": d["price"]} if "price" in d else {}),
                 **({"rank": d["rank"]} if "rank" in d else {})} for d in days[-WINDOW:]]}
    return list(out.values())


def pauses(a, links: list[dict]) -> list[dict]:
    """The running campaigns of a listing nobody can buy, but those the client keeps as they are."""
    gone = {x["listingId"] for x in links if (x.get("reason") or {}).get("code") == "NOT_BUYABLE"}
    return [{"kind": "pause", "target": {"campaignId": c}, "current": {"text": "enabled"}, "proposed": {"text": "paused"},
             "evidence": {"listingId": listing, "reasonCode": "NOT_BUYABLE"}}
            for c, listing in sorted(a.campaign_listing.items()) if listing in gone and c not in a.hands_off and a.campaigns.get(c, {}).get("state") == "enabled"]


def to_restock(x: dict, stage: str | None) -> dict | None:
    """What to say of a listing's stock: to the line only when it is under it. Where the market's sales are not known only the line is judged,
    and that is said."""
    under = x.get("daysOfCover") is not None and x.get("lineDays") is not None and x["daysOfCover"] < x["lineDays"]
    if x.get("restockAdvice") in ("stock_up", "stop_and_clear") or (under and x.get("restockAdvice")):
        return x
    return {**x, "restockAdvice": "restock_to_safety", **({"noMarket": True} if stage in ("scale", "mature") else {})} if under else None


def steps(open_site) -> dict:
    def read(call):
        return open_site(call).fetch("catalog", "orders", "ads") or Answer(Outcome.DONE)

    def cover(call):
        site = open_site(call)
        links = []
        if site.reading("catalog"):
            links = watch.stock(site.shop.stock_days, site.shop.stock(site.segments))["links"]
            if "sales" in [s["source"] for s in site.stale]:       # old sales say nothing of how long the stock lasts; not on sale still does
                links = [x if (x.get("reason") or {}).get("code") == "NOT_BUYABLE" else {"listingId": x["listingId"], "stock": "unknown"} for x in links]
        site.save(stock=links)
        return Answer(Outcome.DONE)

    def tighten(call):
        site = open_site(call)
        advice.settle(site)                                       # what was cut or paused since yesterday is known before anything is put back
        a, links, changes = site.account, site.doc["stock"], []
        if links and a is not None:
            stop = pauses(a, links)
            off, paused = a.hands_off, {c["target"]["campaignId"] for c in stop}
            spent = {r["date"]: {} for r in a.ads["campaign_days"]}
            for r in a.ads["campaign_days"]:
                spent[r["date"]][r["campaign_id"]] = spent[r["date"]].get(r["campaign_id"], 0) + r["spend"]
            days = a.latest(RECENT, promo=True)
            campaigns = [{"campaignId": c["campaign_id"], "dailyBudget": a.money(c["budget"]),
                          **({"listingId": x} if (x := a.campaign_listing.get(c["campaign_id"])) else {}),
                          "recentDays": [{"spend": a.money(spent[d][c["campaign_id"]])} for d in days if c["campaign_id"] in spent.get(d, {})]}
                         for c in a.running() if c["campaign_id"] not in paused]
            moved = watch.throttle([{k: x[k] for k in ("listingId", "daysOfCover", "lineDays") if k in x}
                                    | ({"stage": a.stages[x["listingId"]]} if x["listingId"] in a.stages else {})
                                    | {"buyable": (x.get("reason") or {}).get("code") != "NOT_BUYABLE"} for x in links], campaigns,
                                   cuts_in_place=site.stock_cuts(), hands_off=off, month_limit_reached=not month.room(site))["cardChanges"]
            changes = stop + [c for c in moved if not site.stale or c["evidence"]["reasonCode"] == "STOCK_CUT"]      # on old data only less, never more
        said_no = advice.load(site)                               # what the client will not do saves nothing and takes none of the day's room
        site.save(stock_changes=[c for c in changes if not advice.declined(site, c, said_no)])
        return Answer(Outcome.DONE)

    def restock(call):
        site = open_site(call)
        if site.stopped:                                          # nothing is told, so nothing counts as told
            return Answer(Outcome.DONE)
        advice_of = {f"{x['listingId']}:{x['restockAdvice']}": x for x in map(lambda x: to_restock(x, site.shop.stages.get(x["listingId"])), site.doc["stock"]) if x}
        if new := site.fresh("restock", list(advice_of)):
            site.tell("client", words.restock(site.market, [advice_of[k] for k in new]))
        return Answer(Outcome.DONE)

    def alert(call):
        site = open_site(call)
        if site.stopped:
            return Answer(Outcome.DONE)
        a, found, others = site.account, [], competitors(site)
        theirs = watch.competitor_alerts(others)["alerts"] if others else []       # every question comes before what is kept: a step run again loses nothing
        if a is not None and site.ads_fresh:
            for last, code in ((a.ads["to"], "SPEND_SPIKE"), (a.settled, "ROAS_DROP")):          # what sold on the last days is not all counted yet
                if series := a.series(last):
                    found += [x for x in watch.ad_alerts(series)["alerts"] if x["code"] == code]
        if now := site.shop.catalog_now():
            last = site.folder / "listings.json"
            before = hubs.get(last)
            if not site.ads_fresh:
                now = [{k: v for k, v in x.items() if k != "adSpendLatestDay"} for x in now]
            found += watch.listing_alerts(now, before)["alerts"]
            hubs.put(last, [{"asin": x["asin"], "listingId": x["listingId"]} for x in now])
        found += [{**x, "competitor": True} for x in theirs]
        seen = {f"{x['code']}:{x.get('scopeId') or x.get('subjectId')}": x for x in found}
        if new := [k for k, x in seen.items() if site.fresh("alert", [k], DAILY if x["code"] in URGENT else ALERT_DAYS)]:
            site.tell("client", words.alerts(site.market, [seen[k] for k in new], words.Names(a.ads) if a else None))
        return Answer(Outcome.DONE)

    return {"p2_E1": Step(read), "p2_E2": Step(cover), "p2_E4": Step(tighten), "p2_E5": Step(restock), "p2_E6": Step(alert)}
