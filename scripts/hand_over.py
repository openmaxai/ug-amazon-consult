"""What this role hands to others through the exchange folder: the lists the client got (amazon.advice/1, a file a marketplace and day) and what
the client confirmed (client.facts/1). A file is written once and never touched again; what comes later that day is its next revision.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

import hub as hubs
from engines.flow import facts

ME = "amazon-consult"
ADVICE, FACTS = "amazon.advice/1", "client.facts/1"
REVISIONS = 99
WHY = {"CUT_TO_PACE": "over_cap", "STOCK_CUT": "stock_short", "NOT_BUYABLE": "not_buyable", "STOCK_RESTORE": "stock_back", "REOPEN_BY_HAND": "stock_back"}
LOSING = ("loss", "heavy_loss")
NEGATIVES = {"add_negative": "exact", "negative_phrase": "phrase"}
ASIN = re.compile(r"[A-Z0-9]{10}")


# ---- one line of a list

def _change(a, c: dict) -> dict | None:
    """The change as the advertising console would take it; None when a person has to do it there."""
    t, kind, new = c["target"], c["kind"], c.get("proposed") or {}
    before, after = (((c.get(side) or {}).get("money") or {}).get("amount") for side in ("current", "proposed"))
    campaign, group, target = t.get("campaignId"), t.get("adGroupId"), t.get("targetId")
    text, bid = new.get("text") or t.get("asin"), ((c.get("evidence") or {}).get("bid") or {}).get("amount") or after          # as the line says it
    whole, inside = {"campaign_id": campaign}, {"campaign_id": campaign, "ad_group_id": group}
    if campaign in (None, "new"):
        return None
    if kind == "budget" and before and after:
        return {"kind": "set_budget", **whole, "before": before, "after": after}
    if kind == "pause" and not target:
        return {"kind": "pause_campaign", **whole, "before": "enabled", "after": "paused"}
    if kind == "reopen":
        return {"kind": "enable_campaign", **whole, "before": "paused", "after": "enabled"}
    if not group:
        return None
    if kind in NEGATIVES and text:
        return {"kind": "add_negative", **inside, "match": NEGATIVES[kind], "text": text, "before": None, "after": "enabled"}
    if kind == "harvest_exact" and text and bid:
        return {"kind": "add_keyword", **inside, "text": text, "before": None, "after": bid}
    if kind == "add_target" and bid and ASIN.fullmatch(str(text).upper()):
        return {"kind": "add_target", **inside, "asin": text.upper(), "before": None, "after": bid}
    known = a.targets.get(target) if a else None
    if known is None:
        return None
    named = {**inside, "target_id": target, "target_kind": "keyword" if known["kind"] == "keyword" else "target"}
    if kind in ("bid_adjust", "narrow") and before and after:
        return {"kind": "set_bid", **named, "before": before, "after": after}
    if kind == "pause" and named["target_kind"] == "target":
        return {"kind": "pause_target", **named, "before": "enabled", "after": "paused"}
    return None


def _spends_less(change: dict | None) -> bool:
    if change is None:
        return False
    return change["after"] < change["before"] if change["kind"] in ("set_bid", "set_budget") else change["kind"] in ("pause_campaign", "pause_target", "add_negative")


def _reason(c: dict, change: dict | None) -> str:
    """The contract's word for why. All but stock_back stand only on a change that can only spend less; anything in doubt is `other`."""
    ev = c.get("evidence") or {}
    code = ev.get("reasonCode")
    word = WHY.get(code, "other")
    if code is None and c["kind"] in ("bid_adjust", "narrow") and ev.get("tier") in LOSING:
        word = "loses_money"
    if code is None and c["kind"] in NEGATIVES and ev.get("orders") == 0:
        word = "no_orders"
    return word if word == "stock_back" or _spends_less(change) else "other"


def line(a, c: dict) -> dict:
    """{reason, group?, change?} of a piece of advice."""
    change, ev = _change(a, c), c.get("evidence") or {}
    out = {"reason": _reason(c, change)}
    if change and c["kind"] == "budget" and ev.get("reasonCode") == "REBALANCE_SPLIT":
        out["group"] = f"split:{ev.get('listingId') or c['target']['campaignId']}"
    return {**out, **({"change": change} if change else {})}


def currency(a, changes: list[dict]) -> str | None:
    """The account's; on a day it was not read, the one the amounts are in."""
    if a:
        return a.cur
    sides = [m for c in changes for m in ((c.get("proposed") or {}).get("money"), (c.get("evidence") or {}).get("bid")) if m]
    return sides[0]["currency"] if sides else None


# ---- the files

def _write(root: Path, contract: str, who: str, day: str, make) -> Path | None:
    """`make(the day's last document, None when there is none)` as the day's next revision; nothing when it makes nothing."""
    day_files = [root / "exchange" / contract / (who if n == 1 else f"{who}-r{n:02d}") / f"{day}.json" for n in range(1, REVISIONS + 1)]
    while True:
        last = max((n for n, f in enumerate(day_files) if f.exists()), default=-1)
        doc = make(hubs.parse(day_files[last], contract) if last >= 0 else None)
        if doc is None:
            return None
        if found := facts.problems(hubs.schema(contract), doc):
            raise ValueError(f"{contract} of {day}: {'; '.join(map(str, found[:3]))}")
        if last + 1 == REVISIONS:
            raise ValueError(f"{contract} of {day}: no revision is left")
        path = day_files[last + 1]
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(f"# {contract}\n{json.dumps(doc, ensure_ascii=False, indent=1)}\n")
            os.chmod(tmp, 0o644)
            os.link(tmp, path)                       # never over a file that is there
            return path
        except FileExistsError:                      # somebody was faster: look again
            continue
        finally:
            os.unlink(tmp)


def _said(texts: list[str], number: int, told: str) -> str | None:
    """The line as a message had it."""
    return next((s for t in texts for s in re.findall(rf"^ *{number}\. (.*)$", t, re.M) if s.startswith(told)), None)


def _whole(lines: list[dict]) -> list[dict]:
    """A move between budgets of which the client saw only a part is for a person: done alone it changes what is spent in all."""
    left: dict[str, float] = {}
    for x in lines:
        if "group" in x:
            left[x["group"]] = left.get(x["group"], 0) + x["change"]["after"] - x["change"]["before"]
    cent = 0.01
    part = {g for g, over in left.items() if abs(over) > cent * sum(x.get("group") == g for x in lines)}
    return [{k: v for k, v in x.items() if k not in ("group", "change")} if x.get("group") in part else x for x in lines]


def advice(root: Path, market: str, day: str, doc: dict, texts: list[str], now: str) -> Path | None:
    """The day's lines that `texts`, the messages the client got, show; None when there are none or all are handed over already."""
    said = [{"number": n, "said": s, **{k: x[k] for k in ("reason", "group", "change") if k in x}}
            for n, x in enumerate(doc.get("listed", []), 1) if (s := _said(texts, n, x["line"]))]
    if not said or not doc.get("currency"):
        return None

    def make(last):
        have = {x["number"]: x for x in last["lines"]} if last else {}
        new = [x for x in said if x["number"] not in have]
        lines = sorted([*have.values(), *_whole(new)], key=lambda x: x["number"])
        return {"producer": ME, "produced_at": now, "market": market, "currency": doc["currency"], "date": day, "lines": lines} if new else None
    return _write(Path(root), ADVICE, f"{ME}.{market.lower()}", day, make)


def confirmed(root: Path, entries: list[dict], now: str) -> Path | None:
    """What the client confirmed for a marketplace or for all; what is about one listing stays here: the contract's facts have no entity."""
    mine = [e for e in entries if not e.get("entity")]

    def make(last):
        return {"contract": FACTS, "producer": ME, "produced_at": now, "entries": mine} if mine and (last is None or last["entries"] != mine) else None
    return _write(Path(root), FACTS, ME, now[:10], make)
