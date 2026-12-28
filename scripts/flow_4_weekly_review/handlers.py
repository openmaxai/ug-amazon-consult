"""Process 4 as the engine runs it: once a week the money of a listing is moved towards what its stage asks for (C6), each listing's stage is
looked at (C7, on the ratings read in C14 for those without ads yet), and the client gets one summary (C9), which waits for nobody. A listing that is due for another stage is the client's to
decide (C8).

What the week came to is kept in the day's document under `weekly`; the budgets to move under `split_changes`.
"""

from __future__ import annotations

import dataclasses
from collections import Counter
from itertools import zip_longest
from pathlib import Path

import advice
import answers
import hub as hubs
import words
from account import RECENT, WINDOW, back, monday, span
from engines.flow import asks, facts
from engines.flow.executor import Outcome
from engines.flow.runner import Answer, Step
from flow_1_onboarding import start
from flow_3_daily_advice import budget, month
from flow_5_competitors import handlers as grow

STAGE = "p4_C8"                              # the step the client answers
WEEKS = 6                                    # the settled weeks looked at
KEPT = 28                                    # days: a stage the client kept, or has not answered about, is not asked again for so long
LOOKED_UP = 40                               # products the third party tells of in one call


def due(states: dict, market: str, today: str) -> bool:
    """Whether this week's review is to start: from Tuesday on (Sunday is read by then), when the role worked before this week and the week has
    no review yet. `states`: {(process, marketplace, day): the run's state}."""
    first = monday(today)
    return (today > first and any(f == "p3" and m == market and d < first for f, m, d in states)
            and not any(f == "p4" and m == market and d >= first for f, m, d in states))


def past(site) -> list[tuple[str, dict]]:
    """The reviews of the last weeks, oldest first: (day, what it kept)."""
    days = sorted(p for p in site.path.parent.glob("*.json") if back(site.day, KEPT) <= p.stem < site.day)
    return [(p.stem, doc["weekly"]) for p in days if "weekly" in (doc := hubs.get(p, {}))]


def settled(site) -> list[list[str]]:
    """The days of each week read in full, from Monday to Sunday, oldest first."""
    a = site.account
    if a is None or a.orders is None:
        return []
    first, last = max(a.ads["from"], a.orders["meta"]["from"]), min(a.ads["to"], a.orders["meta"]["to"], back(site.day, 1))
    return [span(d, back(d, -6)) for d in span(first, last) if d == monday(d) and back(d, -6) <= last][-WEEKS:] if first <= last else []


# ---- C6

def together(kept: list[dict], every: list[dict]) -> list[dict]:
    """`kept` without the moves of a listing that lost one of them."""
    had, has = (Counter(c["evidence"]["listingId"] for c in x) for x in (every, kept))
    return [c for c in kept if has[c["evidence"]["listingId"]] == had[c["evidence"]["listingId"]]]


def split(site) -> list[dict]:
    """The budget changes that bring each listing nearer to its stage's split. A listing is left alone without a confirmed stage and
    performance campaign, when it is short of stock, when one of its budgets is to change today anyway, or when the client declined one side of
    it: half a move would only spend more or less."""
    a = site.account
    if a is None or site.stale or site.stopped or not month.room(site):
        return []
    short = month.scarce(site)
    today = {c["target"]["campaignId"] for c in [*site.doc.get("stock_changes", []), *site.doc.get("budget_changes", [])]}
    days, every, out = a.latest(RECENT), site.budgets(), []
    for listing, main in sorted(a.performance.items()):
        mine = [c for c in every if c["listingId"] == listing]
        ids = {c["campaignId"] for c in mine}
        spent = {c: sum(r["spend"]["amount"] for r in a.readings(days, campaign=c)) for c in ids}
        total = sum(spent.values())
        if listing not in a.stages or listing in short or ids & today or not total:
            continue
        cut = sum(max(0, j["change"]["current"]["money"]["amount"] - j["change"]["proposed"]["money"]["amount"]) for j in site.journal
                  if j["at"][:7] == site.day[:7] and j["change"]["evidence"].get("reasonCode") == "REBALANCE_SPLIT" and j["change"]["target"]["campaignId"] in ids)
        average = total / len(days)
        got = budget.rebalance(listing, a.stages[listing], 1 - spent.get(main, 0) / total, a.money(average), [{k: c[k] for k in ("campaignId", "dailyBudget", "days")} for c in mine],
                               performance_campaign_id=main, used_this_month=min(1, cut / average), hands_off=a.hands_off,
                               profitable=[c["campaignId"] for c in mine if c["adProfit"]["amount"]["amount"] > 0 and not c["adProfit"]["isLoss"]])
        out += got["cardChanges"]
    said_no = advice.load(site)
    return together([c for c in out if not advice.declined(site, c, said_no)], out)


# ---- C14

def wanted(a) -> dict[str, list[str]]:
    """The products of each listing that has no ads yet: {listing: products}."""
    of = {x: [] for x, s in sorted(a.stages.items()) if s == "pre_launch"} if a else {}
    for asin, listing in sorted(a.listing_of.items() if a else ()):
        if listing in of:
            of[listing].append(asin)
    return {x: mine for x, mine in of.items() if mine}


def counted(products: list[dict], of: dict[str, list[str]]) -> dict[str, int]:
    """How many ratings each listing has, as far as they were read: those of its product with the most, for sizes may share them."""
    read_ = {p["asin"]: p["ratings"] for p in products if "ratings" in p}
    return {x: max(read_[a] for a in mine if a in read_) for x, mine in of.items() if set(mine) & set(read_)}


# ---- C7

def evidence(site, listing: str, stage: str, weeks: list[list[str]]) -> tuple[dict, str | None]:
    """(what the condition to leave the stage is read on, why that cannot be told)."""
    a, days = site.account, [d for w in weeks for d in w]
    if stage == "pre_launch":
        n = site.doc.get("ratings", {}).get(listing)
        return ({}, "ratings") if n is None else ({"ratings": n}, None)
    if stage == "launch":
        kept = site.ad_orders()
        if kept is None:
            return {}, "orders"
        return {"ad_orders": sum(n for d, day in kept["days"].items() if d not in a.promo for x, n in day.items() if a.listing_of.get(x, x) == listing)}, None
    shared = {r["campaign_id"] for r in a.ads["campaign_days"] if r["date"] in set(days) and r["spend"]} - set(a.campaign_listing)
    if not days or shared & a.campaigns_of(listing):
        return {}, "shared" if days else "weeks"
    costs = {**(site.known.get("unit_costs") or {}), **(site.known.get("unit_costs", listing) or {})}
    cost = {d: 0.0 for d in days if d not in a.promo}
    for r in a.ads["campaign_days"]:
        if r["date"] in cost and a.campaign_listing.get(r["campaign_id"]) == listing:
            cost[r["date"]] += r["spend"]
    rows = []
    for d, spend in cost.items():
        revenue, units = a.sold([d]).get(listing, (0, 0))
        gross = start.break_even(costs, revenue, units, spend, a.cur)["summary"].get("grossProfit")
        if gross is None:
            return {}, "costs"
        rows.append({"date": d, "gross": gross})
    return {"daily_gross": rows}, None


def stages(site, weeks: list[list[str]]) -> dict:
    """{moves: the listings due for another stage, unknown: those that cannot be judged, waiting: those the client was asked about before,
    few: those without ads that have too few ratings for them}."""
    a, out = site.account, {"moves": [], "unknown": [], "waiting": [], "few": []}
    if a is None or site.stopped:
        return out
    before = {m["listing"]: (m, w.get("said")) for _, w in past(site) for m in w["moves"]}
    for listing, stage in sorted(a.stages.items()):
        if listing not in a.listings or stage == "decline":
            continue
        asked, said = before.get(listing, ({}, None))
        if asked.get("from") == stage:
            out["waiting"] += [asked] if said is None else []
            continue
        given, why = evidence(site, listing, stage, weeks)
        if why:
            out["unknown"].append({"listing": listing, "stage": stage, "why": why})
            continue
        got = budget.stage_gate(stage, entered_date=site.known.in_stage_since(listing), **given)
        if got["gate"] == "met":
            out["moves"].append({"listing": listing, "from": stage, "to": got["nextStage"], "weeks": got.get("recentWeeks", []), "orders": given.get("ad_orders"),
                                 **({"since": site.ad_orders()["from"]} if stage == "launch" else {}), **({"ratings": given["ratings"]} if stage == "pre_launch" else {})})
        elif stage == "pre_launch":
            out["few"].append({"listing": listing, "ratings": given["ratings"]})
    return out


# ---- C9

def totals(site, days: list[str]) -> dict:
    """What those days cost and brought; without the costs there is no profit."""
    a = site.account
    got = start.lines(site.known.get("unit_costs"), site.known.each("unit_costs"), a, days)["summary"]
    return {"from": days[0], "to": days[-1], "promo": bool(a.promo & set(days)), "spend": a.money(a.spent(days)),
            "sales": a.money(sum(r for r, _ in a.sold(days).values())), **{k: got[k] for k in ("tacos", "breakEvenTacos", "grossProfit") if k in got}}


def by_listing(site, weeks: list[list[str]]) -> list[dict]:
    """Each listing of the last week, the one that spent most first: its weeks as `totals` has the account's, and which checks fired. A listing
    that shares a campaign with others has its sales and what its `own` campaigns spent: all it spent cannot be told."""
    a, out = site.account, []
    if not weeks:
        return out
    sold, days = [a.sold(w) for w in weeks], {d: n for n, w in enumerate(weeks) for d in w}
    spent, shared = [{} for _ in weeks], [set() for _ in weeks]
    for r in a.ads["campaign_days"]:
        if (n := days.get(r["date"])) is not None and r["spend"]:
            if listing := a.campaign_listing.get(r["campaign_id"]):
                spent[n][listing] = spent[n].get(listing, 0) + r["spend"]
            else:
                shared[n].add(r["campaign_id"])
    for listing in sorted({*sold[-1], *spent[-1]}):
        costs, mine, rows = {**(site.known.get("unit_costs") or {}), **(site.known.get("unit_costs", listing) or {})}, a.campaigns_of(listing), []
        for n, w in enumerate(weeks):
            (revenue, units), spend = sold[n].get(listing, (0, 0)), spent[n].get(listing, 0)
            row = {"from": w[0], "to": w[-1], "promo": bool(a.promo & set(w)), "sales": a.money(revenue)}
            if shared[n] & mine:
                row.update(shared=True, own=a.money(spend))
            else:
                got = start.break_even(costs, revenue, units, spend, a.cur)["summary"]
                row.update(spend=a.money(spend), **{k: got[k] for k in ("tacos", "breakEvenTacos", "grossProfit") if k in got})
            rows.append(row)
        out.append({"listing": listing, "week": rows[-1], "alerts": alerts([r for r in rows if "shared" not in r]) if "shared" not in rows[-1] else []})
    return sorted(out, key=lambda x: (-x["week"].get("spend", x["week"].get("own"))["amount"], -x["week"]["sales"]["amount"], x["listing"]))


def alerts(weeks: list[dict]) -> list[str]:
    """Which checks of the last week fired. A week with a promotion is neither judged nor compared with."""
    if not weeks or weeks[-1]["promo"]:
        return []
    rows = [{"weekStartDate": w["from"], "spend": w["spend"], **{k: w[k] for k in ("tacos", "breakEvenTacos") if k in w},
             **({"gross": w["grossProfit"]} if "grossProfit" in w else {})} for w in weeks if not w["promo"]]
    return [k for k, v in budget.review(rows)["rules"].items() if v == "fired"]


def followed(site, since: str, names) -> dict:
    """The advice the client followed since the last review, and how that of the last weeks did as far as it is known."""
    judged = Counter(j.get("verdict") for j in site.journal if j["at"][:10] > back(site.day, WINDOW))
    return {"followed": [{"line": words.change(j["change"], names)} for j in site.journal if since <= j["at"][:10] < site.day],
            "better": judged["better"], "worse": judged["worse"]}


def steps(open_site, db: Path, heard: dict, calls: int) -> dict:
    record = facts.path_beside(db)

    def move(call):
        site = open_site(call)
        if waiting := site.fetch("ads", "catalog", "orders"):
            return waiting
        site.save(split_changes=split(site))
        return Answer(Outcome.DONE)

    def ratings(call):
        """At most one call to the third party a week; without an answer the client is asked to say it."""
        site = open_site(call)
        site.calls, of = calls, wanted(site.account)
        if not of or not calls or site.stopped:
            return Answer(Outcome.DONE)
        asked = [x for row in zip_longest(*of.values()) for x in row if x][:LOOKED_UP]          # each listing's first, then the rest
        if grow.read(site, "competitor_lookup", 1, "--asins", ",".join(asked)):
            site.save(ratings=counted((grow.told_of(site, asked) or {"products": []})["products"], of))
        return Answer(Outcome.DONE)

    def look(call):
        site = open_site(call)
        weeks = settled(site)
        site.ad_orders()                                                # kept every week, whatever the stages, also by a review the client's stop overtook
        got = stages(site, weeks)
        site.save(weekly={**got, "weeks": [totals(site, w) for w in weeks], "links": by_listing(site, weeks)})
        return Answer(Outcome.DONE, data={"stage_due": bool(got["moves"])})

    def summary(call):
        site = open_site(call)
        a, w = site.account, site.doc["weekly"]
        since = max([d for d, _ in past(site)], default=back(site.day, 7))
        cap, read = site.known.get("monthly_cap"), a and min([a.ads["to"], *([a.orders["meta"]["to"]] if a.orders else [])])
        names, entries = words.Names(a.ads) if a else None, advice.load(site)
        w.update(alerts=alerts(w["weeks"]), promo=bool(w["weeks"] and w["weeks"][-1]["promo"]),
                 late=read if read and read < back(monday(site.day), 1) else None, unread=[k for k in ("ads", "orders", "catalog") if site.reading(k) is None],
                 parts=sorted(a.ads["missing"]) if a else [],
                 part=bool(a and a.spend_incomplete), cap=cap, month=month.pace(site), new_month=bool(a and site.ads_fresh and a.ads["to"][:7] < site.day[:7]), followed=[])
        moved, left = [], []
        if a:
            w.update(followed(site, since, names), others=a.by_others(since, site.day, advice.followed(entries)), others_unread="changes" in a.ads["missing"])
            if not site.stopped:
                line = lambda c: words.change(c, names)
                moved = advice.number_lines(site, [x["change"] for x in advice.offer(site, "weekly", site.doc["split_changes"], over=lambda e: not site.stale)], line)
                short = month.scarce(site)                       # nothing new is opened for these now, nor anything done to a campaign the client keeps as it is
                old = [e for e in advice.load(site) if e["state"] == advice.OPEN and e["first"][:10] < site.day and e["change"]["target"].get("campaignId") not in a.hands_off
                       and not (e["source"] == "competitors" and (e["change"].get("evidence") or {}).get("listingId") in short)]
                left = advice.number_lines(site, [e["change"] for e in old], line)
        site.save(weekly=w)
        site.tell("client", words.weekly(site.market, site.day, a.cur if a else "", w, moved, left, names, site.several, site.doer))
        return Answer(Outcome.DONE)

    def put(site, by: str, at: str, basis: str) -> None:
        """Record the new stages; one that was set to something else since stays."""
        now = {k: str(v).replace("-", "_") for k, v in site.known.each("link_stage").items()}
        for m in site.doc["weekly"]["moves"]:
            if now.get(m["listing"]) == m["from"]:
                facts.record(record, "link_stage", m["to"], by, at, basis, entity=m["listing"], market=site.market, by_kind="person")

    def decided(call, a):
        site = open_site(call)
        yes = answers.verdict(a["data"], STAGE) is True
        if yes:
            put(site, a["by"], a["at"], f"p4/{site.market}/{site.day}, answer #{a['code']}")
        site.save(weekly={**site.doc["weekly"], "said": yes})
        return Answer(Outcome.DONE)
    told = asks.asked(db, decided, check=answers.own_word(heard, STAGE))

    def ask(call):
        site = open_site(call)
        if site.day < back(call.now[:10], KEPT):                        # the listing is asked about afresh by now: an answer to this one is too old
            return Answer(Outcome.DONE)
        if STAGE not in site.doc.get("texts", {}):
            site.save(texts={**site.doc.get("texts", {}), STAGE: words.ask_stage(site.market, site.doc["weekly"]["moves"])})
        return told.run(call)

    return {"p4_C6": Step(move), "p4_C14": Step(ratings), "p4_C7": Step(look), "p4_C9": Step(summary), STAGE: dataclasses.replace(told, run=ask)}
