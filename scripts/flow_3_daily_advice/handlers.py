"""Process 3 as the engine runs it: the day's data (B1), what is too old (B3), which advice was followed and what it did (B13), the month's
spend and the budgets (C2, C4), the tiers (B4), the proposals (B5 to B8) and the one list of the day (B9), with what process 2 wants changed on it."""

from __future__ import annotations

from datetime import datetime

import advice
import hub as hubs
import words
from account import WINDOW, back, named, span
from engines.flow.executor import Outcome
from engines.flow.runner import Answer, Step
from flow_3_daily_advice import budget, daily, month

JUDGED = ("bid_adjust", "narrow", "budget")                                         # the advice whose effect is looked at
TO_KEEP = ("STOCK_CUT", "STOCK_RESTORE", "CUT_TO_PACE", "REVERT_WORSE", "REBALANCE_SPLIT",
           "DECLINE_EXPLORATION")               # advised for stock, the cap or the stage, or an undoing: never undone
SAFE = ("STOCK_CUT", "NOT_BUYABLE")             # what is told on a day the ads data is too old: less for want of stock (R35)
MONTH_DAYS = 30
FIRST = ("STOCK_CUT", "CUT_TO_PACE", "REVERT_WORSE", "STOCK_RESTORE", "RAISE_CAPPED_PROFITABLE")      # one budget change a campaign, the first of these


def _key(c: dict) -> tuple:
    return c["target"]["campaignId"], c["target"].get("targetId")


def judge(site) -> list[dict]:
    """Every followed bid or budget advice not judged yet, once its days are there. The ones that did worse and still stand come back as advice
    to undo them, every day until it is done."""
    a, entries, undo = site.account, advice.load(site), []
    journal = advice.adopted(entries)
    for j in journal:
        c = j["change"]
        if c["kind"] not in JUDGED or not (c.get("proposed") or {}).get("money"):
            continue
        (campaign, target), why = _key(c), (c.get("evidence") or {}).get("reasonCode")
        if "verdict" not in j:
            if c["kind"] == "budget" and "campaign_days_sp" in a.ads.get("missing", []):     # a day not read would count as a day of nothing
                continue
            line = site.acos((c.get("evidence") or {}).get("listingId") or a.campaign_listing.get(campaign))

            def effect(readings, overlapped=None, at=j["at"], line=line):
                return daily.effect(a.cur, at, at, line, readings, overlapped=overlapped)
            want = effect([])
            days = [d for w in ("beforeWindow", "afterWindow") for d in span(want[w]["startDate"], want[w]["endDate"])]
            if days[-1] > a.settled:
                continue
            others = any(o is not j and o["change"]["target"].get("campaignId") == campaign and _key(o["change"])[1] in (None, target)
                         and days[0] <= o["at"][:10] <= days[-1] for o in journal)
            near = {campaign, target, a.targets.get(target, {}).get("ad_group_id")}
            others = others or any(o["object_id"] in near for o in a.by_others(days[0], back(days[-1], -1), advice.followed(entries)))
            j["verdict"] = effect(a.readings(days, target, campaign), others or None)["verdict"]
        now = a.bid(target) if target else a.money(a.campaigns.get(campaign, {}).get("budget") or 0)
        if j["verdict"] == "worse" and why not in TO_KEEP and now == c["proposed"]["money"]:
            evidence = {k: v for k, v in {"listingId": (c.get("evidence") or {}).get("listingId"), "reasonCode": "REVERT_WORSE"}.items() if v}
            undo.append({"kind": c["kind"], "target": c["target"], "current": {"money": now}, "proposed": {"money": c["current"]["money"]}, "evidence": evidence})
    advice.save(site, entries)
    return undo


def one_each(stock: list[dict], budgets: list[dict], tuned: list[dict]) -> list[dict]:
    """No two changes of the same thing: a campaign to be paused gets nothing else; of its budget changes the first of FIRST stays; of the
    changes of one target the earlier (an undone one comes before a new bid)."""
    every = [*stock, *budgets, *tuned]
    stop = {c["target"]["campaignId"] for c in every if c["kind"] == "pause" and not c["target"].get("targetId")}
    out, seen = [], set()
    every.sort(key=lambda c: FIRST.index(c["evidence"]["reasonCode"]) if c["kind"] == "budget" else -1)
    for c in every:
        campaign, target = _key(c)
        key = (campaign,) if c["kind"] == "budget" or (c["kind"] == "pause" and not target) else (campaign, target) if target and c["kind"] in (
            "bid_adjust", "narrow", "pause") else None
        if (campaign in stop and key != (campaign,)) or (campaign in stop and c["kind"] == "budget") or (key and key in seen):
            continue
        seen.add(key)
        out.append(c)
    return out


def reopen(site, stock: list[dict]) -> list[dict]:
    """The campaigns paused because nobody could buy the listing, when it can be bought again."""
    a, short = site.account, {x["listingId"]: (x.get("reason") or {}).get("code") for x in stock}
    paused = {}
    for j in site.journal:
        c = j["change"]
        if c["kind"] == "reopen":
            paused.pop(c["target"]["campaignId"], None)
        elif c["kind"] == "pause" and c["evidence"].get("reasonCode") == "NOT_BUYABLE":
            paused[c["target"]["campaignId"]] = (c["evidence"]["listingId"], datetime.fromisoformat(j["at"]))
    for r in a.ads["changes"] if a else []:                  # switched on or off by hand since: how it stands now is the client's own doing
        if r["change"] == "status" and r["object_id"] in paused and datetime.fromisoformat(r["at"]) > paused[r["object_id"]][1]:
            del paused[r["object_id"]]
    return [{"kind": "reopen", "target": {"campaignId": c}, "evidence": {"listingId": x, "reasonCode": "REOPEN_BY_HAND"}} for c, (x, _) in paused.items()
            if a.campaigns.get(c, {}).get("state") == "paused" and c not in a.hands_off and x in short and short[x] != "NOT_BUYABLE"]


def worth(a, c: dict) -> float:
    """The money the advice is about in a month: what the budget moves by, else what was spent on the thing."""
    if c["kind"] == "budget":
        return abs(c["proposed"]["money"]["amount"] - c["current"]["money"]["amount"]) * MONTH_DAYS
    if c["kind"] in ("pause", "reopen") and not c["target"].get("targetId"):
        return sum(a.daily_spend(c["target"]["campaignId"], a.latest(MONTH_DAYS, promo=True)))
    return ((c.get("evidence") or {}).get("spend") or {}).get("amount", 0)


def steps(open_site) -> dict:
    def read(call):
        site = open_site(call)
        if waiting := site.fetch("ads", "catalog", "orders"):
            return waiting
        site.save(proposals=[], budget_changes=[], brand_held=[])
        return Answer(Outcome.DONE, data={"data_fresh": site.account is not None and not site.stale})

    def stale(call):
        site = open_site(call)
        key = "stale:" + ",".join(sorted(s["source"] for s in site.stale))
        kept = any(c["evidence"]["reasonCode"] in SAFE for c in site.doc.get("stock_changes", []))
        site.tell("client", words.stale(site.market, site.stale, kept), key=key)
        return Answer(Outcome.DONE)

    def followed(call):
        site = open_site(call)
        advice.settle(site)
        site.save(proposals=judge(site))
        return Answer(Outcome.DONE)

    def pace(call):
        site = open_site(call)
        site.save(month=month.pace(site))
        if not site.known.get("monthly_cap"):
            site.tell("client", f"【{site.market}】还没有确认每月广告最多花多少：确认之前我不会建议给任何活动加预算。", key="no_cap")
        return Answer(Outcome.DONE)

    def budgets(call):
        """Less where the cap would be passed, else more where money is made and the day's budget runs out."""
        site = open_site(call)
        a, now = site.account, site.doc["month"]
        if now and now["needsCut"]:
            less, there = month.saved(site)
            no = {e["change"]["target"]["campaignId"] for e in advice.load(site) if e["state"] == advice.DECLINED
                  and (e["change"].get("evidence") or {}).get("reasonCode") == "CUT_TO_PACE"}          # the others have to make up for it
            now = {**now, "projectedSpend": a.money(max(0, now["projectedSpend"]["amount"] - less * now["daysLeft"]))}
            got = budget.cuts(now, a.money(site.known.get("monthly_cap")), site.budgets(promo=True),          # the cap holds on the days of a promotion too
                              hands_off=sorted({*a.hands_off, *there, *no}), swing_used=month.swing(site))
            site.save(budget_changes=got["cardChanges"])
        elif now:
            moving = {e["change"]["target"]["campaignId"] for e in advice.load(site) if e["state"] == advice.OPEN and e["source"] == "weekly"}
            got = budget.raises(now, a.money(site.known.get("monthly_cap")), site.budgets(), stages=a.stages,
                                hands_off=sorted({*a.hands_off, *a.rebudgeted(), *moving}), throttled=sorted(month.scarce(site)), swing_used=month.swing(site))
            site.save(budget_changes=got["cardChanges"])
            if untold := sorted(x["listingId"] for x in site.doc.get("stock", []) if x["stock"] == "unknown"):
                site.tell("client", words.stock_untold(site.market, untold), key="stock_untold:" + ",".join(untold))
        return Answer(Outcome.DONE)

    def propose(work):
        """A step that adds its changes to the day's proposals."""
        def run(call):
            site = open_site(call)
            rows, be, links = site.rows()
            site.save(proposals=[*site.doc["proposals"], *work(site, site.account, rows, be, links)])
            return Answer(Outcome.DONE)
        return Step(run)

    def tiers(call):
        site = open_site(call)
        rows, be, links = site.rows()
        site.save(tiers=daily.tiers(rows, be, links) if rows else None)
        return Answer(Outcome.DONE)

    def bids(site, a, rows, be, links):
        def after(at):
            return daily.effect(a.cur, at, at, be["acos"], [])["afterWindow"]["startDate"]
        return daily.bids(rows, be, site.now, links, stages=a.stages, exploring=a.exploring(), changed=a.changed(a.judged(WINDOW), after),
                          own_targets=a.own_targets())["changes"]

    def negatives(site, a, rows, be, links):
        terms, phrases = a.siblings(rows)
        return daily.negatives(rows, be, links, existing=a.negatives(), main_keywords=a.main_keywords(), group_words=a.group_words(),
                               sibling_terms=terms, sibling_phrases=phrases)["changes"]

    def brand_held(site, changes):
        """The new exact keywords that name a competitor's brand and may not be opened (R21): (the changes that stay, those held with why)."""
        a, known = site.account, hubs.get(site.folder / "brands.json", {})
        own, theirs = [*a.brands, *known.get("own", [])], known.get("theirs", {})
        stay, held = [], []
        for c in changes:
            text = (c.get("proposed") or {}).get("text") or ""
            brand = c["kind"] == "harvest_exact" and not (c.get("evidence") or {}).get("fromTargetId") and not named(text, own) and named(text, theirs)
            why = None if not brand else {"loyal": "BRAND_LOYAL", "unknown": "BRAND_SHARE_UNKNOWN"}.get(theirs[brand]["verdict"]) or (
                "BRAND_IN_PERFORMANCE" if c["target"].get("campaignId") in a.performance.values() else None)
            held.append({"change": c, "reason": {"code": why}}) if why else stay.append(c)
        return stay, held

    def moves(site, a, rows, be, links):
        proofs = a.proofs(own_brands=[*a.brands, *hubs.get(site.folder / "brands.json", {}).get("own", [])])
        moving = a.moving(daily.proven(**proofs)["targets"]) if proofs["targets"] else None
        in_group, in_listing = a.exact_keywords()
        got = daily.moves(rows, be, links, existing_exact=in_group, listing_exact=in_listing, existing_negatives=a.negatives(), moving=moving)["changes"]
        for c in got:                                       # a move touches two campaigns: the other one may be one the client keeps as it is
            other = a.targets.get(c["evidence"].get("fromTargetId") or c["evidence"].get("movedToTargetId"))
            if other:
                c["evidence"].setdefault("fromCampaignId", other["campaign_id"])
        stay, held = brand_held(site, got)
        site.save(brand_held=held)
        return stay

    def placements(site, a, rows, be, links):
        pages = a.pages()
        sold = [{"listingId": t["listingId"], "searchTerm": t["value"]} for t in daily.proven(**pages)["targets"] if t["status"] == "certain"] if pages else []
        return daily.placements(be, rows, links, stages=a.stages, proven_pages=sold or None, **a.placements(a.judged(WINDOW)))["changes"]

    def tell(call):
        site = open_site(call)
        a, stock = site.account, site.doc.get("stock", [])
        if a is None or site.stopped:
            return Answer(Outcome.DONE)
        changes = site.doc.get("stock_changes", [])
        if site.stale:
            every = one_each([c for c in changes if c["evidence"]["reasonCode"] in SAFE], [], [])
        else:
            every = one_each(changes, site.doc["budget_changes"], site.doc["proposals"])
        names, gone = words.Names(a.ads), [x["listingId"] for x in stock if (x.get("reason") or {}).get("code") == "NOT_BUYABLE"]
        got = daily.merge(every, a.hands_off, gone)
        told = advice.offer(site, "daily", [*got["items"], *got["advice"], *([] if site.stale else reopen(site, stock))], over=lambda e: not site.stale)
        if told:
            told.sort(key=lambda x: -worth(a, x["change"]))
            again = {id(x["change"]) for x in told if x["again"]}
            rows = advice.number_lines(site, [x["change"] for x in told], lambda c: words.change(c, names) + (words.AGAIN if id(c) in again else ""))
            held = [f"{words.change(x['change'], names)}——{words.HELD.get(x['reason']['code'], x['reason']['code'])}" for x in [*got["skipped"], *site.doc["brand_held"]]
                    if x["reason"]["code"] != "HANDS_OFF"]
            for text in words.advice(site.market, site.day, rows, site.fresh("held", list(dict.fromkeys(held))), site.several, site.doer):
                site.tell("client", text)
        return Answer(Outcome.DONE)

    return {"p3_B1": Step(read), "p3_B3": Step(stale), "p3_B13": Step(followed), "p3_C2": Step(pace), "p3_C4": Step(budgets), "p3_B4": Step(tiers),
            "p3_B5": propose(bids), "p3_B6": propose(negatives), "p3_B7": propose(moves), "p3_B8": propose(placements), "p3_B9": Step(tell)}
