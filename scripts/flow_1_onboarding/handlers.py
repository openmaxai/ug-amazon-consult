"""Process 1 as the engine runs it: one marketplace from no access to its first day.

Nothing the client says on the way counts yet. It is kept as a draft, shown on one page, and recorded only when the client answers that
page in their own chat; the marketplace itself is recorded last, and from then on the daily processes run for it.
"""

from __future__ import annotations

import dataclasses
import re
from pathlib import Path

import hub as hubs
import words
from account import WINDOW
from engines.flow import asks, facts
from engines.flow.executor import Outcome
from engines.flow.runner import Answer, Step
from flow_1_onboarding import draft as drafts
from flow_1_onboarding import start
from flow_3_daily_advice import daily

FOLDER = "onboarding"
NUMBERS, PAGE = "p1_A3", "p1_A6"
ACCOUNTS = {"amazon-api": "广告账户", "amazon-store": "店铺后台"}
NEEDED = ("ads", "catalog", "orders")        # the fees are the client's to give when Amazon's estimate is not there


def asking(path: Path, step: str, code: str) -> str:
    """The text of a question, as its step left it, with the code to answer under."""
    return hubs.get(path)["texts"][step].replace("{code}", f"#{code}")


def agreed(site) -> str:
    """What the client writes to agree to the page as it is now."""
    n = site.doc["version"]
    return "同意" if n == 1 else f"同意第{n}版"


def unread(site) -> list[str]:
    out = []
    for pack, what in ACCOUNTS.items():
        try:
            site.hub.ask(pack, "doctor", "--account")
        except hubs.Unavailable as e:
            out.append(f"{what}（{e.code}：{str(e)[:200]}）")
    return out


def suppose(site, draft: dict) -> dict:
    """Read the site as if the draft were confirmed; Amazon's estimate of the fees, by listing."""
    site.suppose([{"key": "link_grouping", "value": draft["link_grouping"], "market": site.market, "confirmed_at": drafts.LAST}] if "link_grouping" in draft else [])
    amazon = drafts.estimates(site.reading("fees"), site.account.listing_of)
    site.suppose(drafts.entries(draft, amazon, drafts.shown(draft, site.account), site.market))
    return amazon


def look(site, draft: dict, data: object, proposal: bool, only: tuple[str, ...] | None = None) -> tuple[list[str], dict]:
    """(what is wrong or missing, the draft with `data` in it)."""
    suppose(site, draft)
    if wrong := drafts.problems(data, site.account, only):
        return wrong, draft
    new = drafts.merged(draft, data)
    if only and "link_grouping" in data:                     # the agent adds to what the client grouped
        new["link_grouping"] = {**{k: v for k, v in draft.get("link_grouping", {}).items() if f"link_grouping.{k}" in site.doc.get("taken", {})}, **new["link_grouping"]}
    return drafts.missing(new, suppose(site, new), site.account, proposal), new


def numbers(site) -> dict:
    """Where the marketplace starts from, with the draft supposed: the account's line and each running listing's, and what the core suggests."""
    a = site.account
    days = a.judged(WINDOW)
    got = start.lines(site.known.get("unit_costs"), site.known.each("unit_costs"), a, days)
    line = {x["listingId"]: x for x in got["listingBreakEvens"]}
    holds = a.holders(daily.proven(**a.proofs(every=True, own_brands=a.brands))["targets"])
    sold, spend, titles = a.sold(days), {}, {}
    for r in a.ads["campaign_days"]:
        if r["date"] in set(days) and (x := a.campaign_listing.get(r["campaign_id"])):
            spend[x] = spend.get(x, 0) + r["spend"]
    rows = []
    for p in a.products:
        asin = next((r["value"] for r in p.get("refs", []) if r["kind"] == "asin"), None)
        if asin:
            titles.setdefault(a.listing_of[asin], p.get("title") or asin)
            units = sum(x["quantity"] for o in (a.orders or {}).get("orders", []) if o["status"] == "counted" and o["day"] in set(days)
                        for x in o["lines"] if x["variant_id"] == p["sku"])
            rows.append({k: v for k, v in (("asin", asin), ("listingId", a.listing_of[asin]), ("brand", p.get("brand")), ("sku", p["sku"]), ("unitsSold", units)) if v is not None})
    links = []
    for x in drafts.running(a):
        be = line.get(x, {}).get("breakEven") or got["accountBreakEven"]
        links.append({"listing": x, "title": titles.get(x, x)[:40], "units": sold.get(x, [0, 0])[1], "revenue": round(sold.get(x, [0, 0])[0], 2),
                      "ad_spend": round(spend.get(x, 0), 2), "break_even": be["acos"], "assumed": be["assumed"] or x not in line,
                      "campaigns": [{"id": c["campaign_id"], "name": c["name"], "budget": c["budget"]} for c in a.running() if a.campaign_listing.get(c["campaign_id"]) == x],
                      "performance": start.performance_campaign(holds[x]["campaigns"], undetermined=holds[x]["undetermined"])})
    return {"from": days[0] if days else None, "to": days[-1] if days else a.settled, "missing": a.ads.get("missing", []), "currency": a.cur, "spend": round(a.spent(days), 2),
            "sales": round(sum(r for r, _ in sold.values()), 2), "account": got["accountBreakEven"], "summary": got["summary"], "links": links,
            "shared_campaigns": [c["name"] for c in a.running() if c["campaign_id"] not in a.campaign_listing],
            "merge": start.merge_suggestions(rows)["suggestions"] if rows else []}


def keep(site, draft: dict, **more) -> None:
    """Save the draft and the numbers it makes, and `more` with them."""
    amazon = suppose(site, draft)
    site.save(draft=draft, amazon={k or "": v for k, v in amazon.items()}, start=numbers(site), **more)


def opened(site) -> list[str]:
    """The marketplaces that are on."""
    return [m for e in site.entries if e["key"] == "ad_markets" for m in ([e["value"]] if isinstance(e["value"], str) else e["value"])]


def begun(site) -> None:
    """The draft as it begins: what is confirmed already. At the first opening of a marketplace that stands and is not asked again (`taken`);
    a marketplace that is on is opened again to look at everything."""
    draft = drafts.seed(site.known)
    taken = {} if site.market in opened(site) else drafts.taken(site.known, draft)
    suppose(site, draft)
    gone = drafts.lost(draft, site.account) if taken else {}
    for listing in gone:
        draft["links"][listing]["performance_campaign"] = ""
    site.save(draft=draft, taken=taken, lost=gone)


def page(site) -> str:
    d, a, amazon = site.doc, site.account, {k or None: v for k, v in site.doc["amazon"].items()}
    titles = {p.get("group"): p.get("title") for p in reversed(a.products)}
    idle = {x: (titles.get(x) or x)[:40] for x in drafts.shown(d["draft"], a) if x not in {r["listing"] for r in d["start"]["links"]}}
    return words.opening(site.market, d["version"], d["draft"], d["start"], drafts.costs(d["draft"], amazon), idle,
                         {x: site.known.get("unit_costs", x) for x in a.listings}, amazon, words.Names(a.ads), agreed(site),
                         {k: "今天" if on == site.now[:10] else on for k, on in drafts.standing(d["draft"], d.get("taken", {})).items()},
                         d.get("remarks", {}), d.get("lost", {}), sorted(set(d["draft"].get("links", {})) - set(a.listings)))


def refused(run: list, market: str, day: str) -> tuple[str, str, str] | None:
    """Why a new opening of `market` on `day` does not start, (code, why, what to do); `run` is what Runner.runs() says of process 1."""
    mine = {r["run"].day: r["state"] for r in run if r["run"].obj == market}
    for d, state in sorted(mine.items()):
        if d != day and state in ("running", "waiting", "stopped"):
            return ("opening_open", f"the opening of {market} of {d} is not finished",
                    "go on with that one: `asks` shows what it waits for, `amend` changes its page, a stopped one is settled first")
    if mine.get(day) == "done":
        return "opened_today", f"{market} was confirmed today", "the client can look at everything again from tomorrow (UTC); `stop` holds the marketplace until then"
    return None


def change(site, data: object, code: str) -> list[str]:
    """The client wants the open page different: the draft changes and a new page goes out. What is wrong with `data`, or []."""
    wrong, new = look(site, site.doc["draft"], data, proposal=True)
    if not wrong:
        keep(site, new, version=site.doc["version"] + 1)               # in one go: a yes to the old page never meets the new draft
        site.doc["texts"][PAGE] = page(site)
        site.tell("client", site.doc["texts"][PAGE].replace("{code}", f"#{code}"))
    return wrong


def steps(open_site, db: Path, heard: dict) -> dict:
    """`open_site(market, day, now)`; `heard`: {ask's code: what the client wrote in their own chat}, filled before an answer is checked."""
    record = facts.path_beside(db)

    def of(call):
        return open_site(call.run.obj, call.run.day, call.now)

    def asked_of(ask):
        return open_site(ask["obj"], ask["day"], ask["since"])

    def say(site, step: str, text: str) -> None:
        site.save(texts={**site.doc.get("texts", {}), step: text})

    # A1: the client gives access; looked at again whenever the engine comes by

    def granted(ask, data) -> str | None:
        closed = unread(asked_of(ask))
        return f"it still cannot be read: {'; '.join(closed)}" if closed else None
    grant = asks.asked(db, check=granted)

    def access(call):
        site = of(call)
        if not (closed := unread(site)):
            return Answer(Outcome.DONE)
        if "p1_A1" not in site.doc.get("texts", {}):
            say(site, "p1_A1", words.access(site.market))
            site.tell("operator", f"{site.market} 还读不到：{'；'.join(closed)}。授权和连接好了会自己继续。")
        return grant.run(call)

    # A2: the readings; without one of them there is nothing to confirm by

    def read(call):
        site = of(call)
        site.doc["read"] = {k: v for k, v in site.doc.get("read", {}).items() if not v.get("final")}       # after a stop it is read again
        if waiting := site.fetch(*NEEDED, "fees"):
            return waiting
        if lost := [f"{k}: {site.doc['read'][k]['code']}" for k in NEEDED if "path" not in site.doc["read"][k]]:
            return Answer(Outcome.UNKNOWN, code="reads_missing", detail=", ".join(lost))
        return Answer(Outcome.DONE)

    # A3: the client's numbers

    def given(call, a):
        site = of(call)
        wrong, new = look(site, site.doc["draft"], a["data"], proposal=False)
        if wrong:
            return Answer(Outcome.WAITING, detail="; ".join(wrong))
        site.save(draft=new)
        if site.doc.get("taken"):                               # what they said just now is not asked again either
            now = drafts.flat({k: v for k, v in a["data"].items() if k != "links"}) | {
                f"links.{x}.{k}": v for x, said in a["data"].get("links", {}).items() for k, v in drafts.flat(said).items()}
            site.save(taken={**site.doc["taken"], **{k: {"value": v, "on": a["at"][:10]} for k, v in now.items()}})
        return Answer(Outcome.DONE)

    def fits(ask, data):
        site = asked_of(ask)
        return "; ".join(look(site, site.doc["draft"], data, proposal=False)[0]) or None
    told = asks.asked(db, given, check=fits)

    def ask_numbers(call):
        site = of(call)
        if "draft" not in site.doc:
            begun(site)
        draft = site.doc["draft"]
        amazon = suppose(site, draft)
        need = drafts.missing(draft, amazon, site.account, proposal=False)
        if not need:
            return Answer(Outcome.DONE)
        if NUMBERS not in site.doc.get("texts", {}):
            titles = {x: next((p.get("title") for p in site.account.products if p.get("group") == x), None) or x for x in drafts.running(site.account)}
            say(site, NUMBERS, words.ask_numbers(site.market, site.account.cur, {n.split(":")[0].split(".")[0] for n in need}, amazon.get(None), titles))
        return told.run(call)

    # A4: the break-even lines

    def lines(call):
        site = of(call)
        keep(site, site.doc["draft"])
        return Answer(Outcome.DONE)

    # A5: the agent's proposal

    def proposed(call, a):
        site = of(call)
        data, remarks = a["data"], {}
        if isinstance(data, dict):
            data, remarks = {k: v for k, v in data.items() if k != "remarks"}, data.get("remarks", {})
        wrong, new = look(site, site.doc["draft"], data, proposal=True, only=drafts.PROPOSED)
        if wrong := wrong or drafts.overruled(site.doc["draft"], new, site.doc.get("taken", {}), remarks):
            return Answer(Outcome.WAITING, detail="; ".join(wrong))
        keep(site, new, remarks=remarks)
        return Answer(Outcome.DONE)
    work = asks.worked(db, proposed)

    def propose(call):
        site = of(call)
        done = not drafts.missing(site.doc["draft"], suppose(site, site.doc["draft"]), site.account, proposal=True)
        return Answer(Outcome.DONE) if done else work.run(call)

    # A6: one page, and the client's yes to exactly that page

    def yes(ask, data) -> str | None:
        site, own = asked_of(ask), heard.get(ask["code"])
        if own is not None and re.sub(r"[\s。.!！]", "", own) == agreed(site):
            return None
        return (f"the client has not written {agreed(site)} with the code in their own chat. When they want something different, put it in a file and "
                "run `amend`: they get a new page. Never write their yes for them.")

    def confirmed(call, a):
        site = of(call)
        suppose(site, site.doc["draft"])
        amazon = {k or None: v for k, v in site.doc["amazon"].items()}
        have = {(e["key"], e.get("entity")): e["value"] for e in site.entries if e.get("market") == site.market and e["confirmed_by"]["kind"] == "person"}
        for e in drafts.entries(site.doc["draft"], amazon, drafts.shown(site.doc["draft"], site.account), site.market):
            if have.get((e["key"], e.get("entity"))) != e["value"]:
                facts.record(record, e["key"], e["value"], a["by"], a["at"], f"p1/{site.market}/{site.day} page {site.doc['version']}, answer #{a['code']}",
                             entity=e.get("entity"), market=site.market)
        site.save(confirmed={"by": a["by"], "at": a["at"], "code": a["code"]})
        return Answer(Outcome.DONE)
    sure = asks.asked(db, confirmed, check=yes)

    def confirm(call):
        site = of(call)
        if "version" not in site.doc:
            site.doc["version"] = 1
            suppose(site, site.doc["draft"])
            say(site, PAGE, page(site))
        return sure.run(call)

    # A7: where it starts from; the marketplace is on from here

    def begin(call):
        site = of(call)
        said = opened(site)
        if site.market not in said:
            ok = site.doc["confirmed"]
            facts.record(record, "ad_markets", sorted({*said, site.market}), ok["by"], ok["at"], f"p1/{site.market}/{site.day}, answer #{ok['code']}")
        site.tell("client", words.baseline(site.market, site.doc["start"]))        # last: a step run again after a failure does not tell it twice
        return Answer(Outcome.DONE)

    return {"p1_A1": dataclasses.replace(grant, run=access), "p1_A2": Step(read), NUMBERS: dataclasses.replace(told, run=ask_numbers), "p1_A4": Step(lines),
            "p1_A5": dataclasses.replace(work, run=propose), PAGE: dataclasses.replace(sure, run=confirm), "p1_A7": Step(begin)}
