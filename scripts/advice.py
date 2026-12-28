"""What this role advised in one marketplace and what came of it (`<market>/advice.json`): the day's list (process 3), the weekly review (4) and the
plan of new targets (5) all go through here. Nothing is written to the account; the client's people change it, or do not.

One entry a piece of advice: `key` (what is changed and which way), `change` (the core's shape), `source`, `first` and `last` (when it was first
and last told or still held), `state`: open, adopted, declined, withdrawn. An adopted one has `at` (when it was done), what was really set as its
`proposed`, `records` (the platform's records of it) and, once its days are there, `verdict`.
"""

from __future__ import annotations

from datetime import datetime

import hand_over
import hub as hubs
from account import RECENT, back, number

OPEN, ADOPTED, DECLINED, WITHDRAWN = "open", "adopted", "declined", "withdrawn"
MOVED = 0.1                                  # a value this much away from the one told is another piece of advice
HALF = 0.5                                   # the client went at least half the way: the advice was followed
QUIET = 7                                    # days: advice that stopped holding and holds again within these is not told as new
RECORD = {"budget": "budget_amount", "bid_adjust": "bid_amount", "narrow": "bid_amount", "pause": "status", "reopen": "status", "placement_adjust": "placement_group"}


def load(site) -> list[dict]:
    return hubs.get(site.folder / "advice.json", [])


def save(site, entries: list[dict]) -> None:
    hubs.put(site.folder / "advice.json", entries)


def _value(side: dict | None) -> float | None:
    side = side or {}
    return side["money"]["amount"] if "money" in side else side.get("percent")


def _thing(c: dict) -> str:
    """What the change is of."""
    t, kind = c["target"], c["kind"]
    text = str((c.get("proposed") or {}).get("text") or t.get("asin") or "").casefold()
    where = t.get("adGroupId") or t.get("campaignId")
    if kind in ("harvest_exact", "add_target"):
        ev = c.get("evidence") or {}
        moved = ev.get("fromTargetId") or ev.get("movedToTargetId")
        return f"new:{t.get('campaignId') if moved or not ev.get('listingId') else ev['listingId']}:{text}"
    if kind in ("add_negative", "negative_phrase", "add_negative_target"):
        return f"{kind}:{where}:{text}"
    if kind == "placement_adjust":
        return f"placement:{t['campaignId']}:{t.get('placement')}"
    return f"{'budget' if kind == 'budget' else 'state' if kind in ('pause', 'reopen') else 'bid'}:{t.get('targetId') or t['campaignId']}"


def _way(c: dict) -> str:
    old, new = _value(c.get("current")), _value(c.get("proposed"))
    if c["kind"] in ("pause", "reopen"):
        return c["kind"]
    return "" if old is None or new is None else "up" if new > old else "down"


def key(c: dict) -> str:
    return f"{_thing(c)}:{_way(c)}"


def _why(c: dict) -> str | None:
    return (c.get("evidence") or {}).get("reasonCode")


def wasting(a, c: dict) -> bool:
    """Money goes out for nothing every day this is not done: nothing was sold on it, and it still cost money on the last days read."""
    ev, t, kind = c.get("evidence") or {}, c["target"], c["kind"]
    zero = kind in ("add_negative", "negative_phrase", "add_negative_target", "pause") and ev.get("orders") == 0
    if a is None or not (zero or _why(c) in ("NOT_BUYABLE", "OWN_ASIN_TARGET")):
        return False
    days = set(a.latest(RECENT, promo=True))
    if kind == "pause" and not t.get("targetId"):
        return sum(a.daily_spend(t["campaignId"], days)) > 0
    text = str((c.get("proposed") or {}).get("text") or t.get("asin") or "").casefold()

    def hit(r):
        if kind == "pause":
            return r.get("target_id") == t["targetId"]
        term = r["term"].casefold()
        return r["campaign_id"] == t["campaignId"] and t.get("adGroupId") in (None, r["ad_group_id"]) and (f" {text} " in f" {term} " if kind == "negative_phrase" else term == text)
    return any(r["spend"] > 0 and r["date"] in days and hit(r) for r in a.ads["search_terms"])


def declined(site, c: dict, entries: list[dict] | None = None) -> bool:
    """Whether the client said no to this before, for the same reason."""
    k = key(c)
    return any(e["state"] == DECLINED and e["key"] == k and _why(e["change"]) == _why(c) for e in (load(site) if entries is None else entries))


def offer(site, source: str, changes: list[dict], over=lambda e: True) -> list[dict]:
    """Take what holds now; [{change, again}] of what is to be told: new, or another value than was told, or a budget for another reason, or money still wasted. What the client
    declined is not told. An open entry of this source that `over` covers and that holds no longer is withdrawn."""
    entries, out, held = load(site), [], set()
    for c in changes:
        k, thing = key(c), _thing(c)
        if declined(site, c, entries) or k in held:
            continue
        held.add(k)
        for e in entries:
            if e["state"] == OPEN and e["key"] != k and _thing(e["change"]) == thing:          # the other way round now
                e.update(state=WITHDRAWN, last=site.day)
        mine = next((e for e in reversed(entries) if e["key"] == k), None)
        if mine and (mine["state"] == OPEN or (mine["state"] == WITHDRAWN and mine["last"] >= back(site.day, QUIET))):
            told, new = _value(mine["change"].get("proposed")), _value(c.get("proposed"))
            other = told is not None and new is not None and abs(new - told) > MOVED * abs(told)
            again = wasting(site.account, c) and mine["told"] != site.day
            cut_off = mine["told"] == site.day and k not in {x["key"] for x in site.doc.get("listed", [])}          # the step ended before it was told
            anew = c["kind"] == "budget" and _why(c) != _why(mine["change"])          # what a budget is cut for decides when it goes up again
            mine.update(state=OPEN, last=site.day)
            if other or anew:
                mine.update(change=c)
            if anew:
                mine.update(source=source)
            if other or anew or again or cut_off:
                mine["told"] = site.day
                out.append({"change": c, "again": again and not other and not anew})
            continue
        entries.append({"key": k, "change": c, "source": source, "first": site.now, "last": site.day, "told": site.day, "state": OPEN})
        out.append({"change": c, "again": False})
    for e in entries:
        if e["state"] == OPEN and e["source"] == source and e["key"] not in held and over(e):
            e.update(state=WITHDRAWN, last=site.day)
    save(site, entries)
    return out


# ---- what the client did with it

def _half(old: float | None, new: float | None, now: float | None) -> bool:
    return None not in (old, new, now) and old != new and (now - old) / (new - old) >= HALF


def _done(a, c: dict) -> tuple[bool, dict | None, str | None]:
    """(whether the account is as advised, the value really set, the object the platform's record would name)."""
    t, kind, old, new = c["target"], c["kind"], _value(c.get("current")), _value(c.get("proposed"))
    camp = a.campaigns.get(t.get("campaignId"), {})
    text = str((c.get("proposed") or {}).get("text") or t.get("asin") or "").casefold()
    if kind == "budget":
        now = camp.get("budget")
        return _half(old, new, now), now and {"money": a.money(now)}, t["campaignId"]
    if kind in ("bid_adjust", "narrow"):
        now = a.bid(t.get("targetId"))
        return _half(old, new, now and now["amount"]), now and {"money": now}, t.get("targetId")
    if kind == "pause":
        thing = a.targets.get(t["targetId"]) if t.get("targetId") else camp
        return (thing or {}).get("state") != "enabled" or camp.get("state") != "enabled", None, t.get("targetId") or t["campaignId"]
    if kind == "reopen":
        return camp.get("state") == "enabled", None, t["campaignId"]
    if kind == "placement_adjust":
        now = (camp.get("placement_bids") or {}).get(t.get("placement"), 0)
        return _half(old, new, now), {"percent": now}, t["campaignId"]
    if kind in ("add_negative", "negative_phrase", "add_negative_target"):
        match = {"add_negative": "exact", "negative_phrase": "phrase"}.get(kind, "product")
        for n in a.ads["negatives"]:
            if n["kind"] == match and str(n.get("text") or n.get("asin")).casefold() == text and n["campaign_id"] == t["campaignId"] and n.get("ad_group_id") in (None, t.get("adGroupId")):
                return True, None, n["negative_id"]
        return False, None, None
    if kind in ("harvest_exact", "add_target"):
        ev = c.get("evidence") or {}
        moved = ev.get("fromTargetId") or not ev.get("listingId")
        for x in a.ads["targets"]:
            v = a.exact(x)
            if x["state"] != "archived" and v and v[1].casefold() == text and (x["campaign_id"] == t.get("campaignId") if moved else a.of(x) == ev["listingId"]):
                return True, None, x["target_id"]
    return False, None, None


def settle(site) -> None:
    """Which open advice the client has followed since it was told, by the account as it was read today and its change history."""
    a, entries = site.account, load(site)
    if a is None:
        return
    for e in entries:
        if e["state"] != OPEN:
            continue
        done, did, thing = _done(a, e["change"])
        if not done:
            continue
        what, since = RECORD.get(e["change"]["kind"], "created"), datetime.fromisoformat(e["first"])
        records = sorted((r for r in a.ads["changes"] if r["object_id"] == thing and r["change"] == what and datetime.fromisoformat(r["at"]) >= since),
                         key=lambda r: datetime.fromisoformat(r["at"]))
        e.update(state=ADOPTED, last=site.day, at=records[-1]["at"] if records else site.now, records=[[r["object_id"], r["change"], r["at"]] for r in records])
        if did:
            if records and number(records[0].get("before")) and "money" in did:          # what it was when the client began, not when it was told
                e["change"] = {**e["change"], "current": {"money": a.money(number(records[0]["before"]))}}
            e["change"] = {**e["change"], "proposed": {**(e["change"].get("proposed") or {}), **did}}
    save(site, entries)


def adopted(entries: list[dict]) -> list[dict]:
    """The advice followed, in the order it was done: {at, change, verdict?}."""
    return sorted((e for e in entries if e["state"] == ADOPTED), key=lambda e: datetime.fromisoformat(e["at"]))


def followed(entries: list[dict]) -> set[tuple]:
    """The platform's records that follow this role's advice."""
    return {tuple(r) for e in entries for r in e.get("records", [])}


# ---- the numbers the client answers by

def number_lines(site, changes: list[dict], line) -> list[tuple[int, str]]:
    """[(number, line)]: every piece of advice told on this day has a number of its own, whichever message it is in."""
    listed = [*site.doc.get("listed", []), *({"key": key(c), "line": line(c), **hand_over.line(site.account, c)} for c in changes)]
    site.save(listed=listed, **({"currency": cur} if (cur := hand_over.currency(site.account, changes)) else {}))
    first = len(listed) - len(changes) + 1
    return [(n, x["line"]) for n, x in enumerate(listed[first - 1:], first)]


def decline(site, numbers: list[int], by: str) -> list[str]:
    """The lines the client will not do; they are not told again. A number that is not on that day's lists raises ValueError."""
    listed, entries = site.doc.get("listed", []), load(site)
    if wrong := [n for n in numbers if not 1 <= n <= len(listed)]:
        raise ValueError(", ".join(map(str, wrong)))
    out = []
    for n in dict.fromkeys(numbers):
        mine = next(e for e in reversed(entries) if e["key"] == listed[n - 1]["key"])
        mine.update(state=DECLINED, by=by, last=site.now[:10])
        out.append(listed[n - 1]["line"])
    save(site, entries)
    return out
