"""流程 3 里本月花费的几件事（p3_C2、p3_C4），流程 2 和 4 也看：这个月还有没有余地、哪些链接不该再加钱、当天别的建议已经动了多少预算。"""

from __future__ import annotations

from account import RECENT
from flow_3_daily_advice import budget


def pace(site) -> dict | None:
    """`budget.pace` of the month; None when it cannot be told: no cap confirmed, ads data too old, or nothing settled of this month yet."""
    cap, a = site.known.get("monthly_cap"), site.account
    if not cap or a is None or not site.ads_fresh or a.ads["to"][:7] != site.day[:7]:
        return None
    return budget.pace(a.month(), a.money(cap), a.ads["to"], known_incomplete=a.spend_incomplete or None)


def room(site) -> bool:
    """Whether the month is known to have money left: its spend read in full and not on the way past the cap."""
    now = pace(site)
    return bool(now) and not now["needsCut"] and not now["lowerBound"]


def scarce(site) -> set[str]:
    """The listings no more money goes to: short of stock, cut for it, or nobody can tell how long it lasts."""
    return {x["listingId"] for x in site.doc.get("stock", []) if x["stock"] != "enough"} | {x["listingId"] for x in site.stock_cuts()}


def swing(site) -> dict | None:
    """How much the budgets proposed today already move: the tools share one day's limit."""
    moved = sum(abs(c["proposed"]["money"]["amount"] - c["current"]["money"]["amount"]) for c in site.doc.get("stock_changes", []) if c["kind"] == "budget")
    return site.account.money(moved) if moved else None


def saved(site) -> tuple[float, set[str]]:
    """(what the changes advised for stock today would save a day already, the campaigns they are of)."""
    a, total, changes = site.account, 0.0, [c for c in site.doc.get("stock_changes", []) if c["evidence"]["reasonCode"] in ("STOCK_CUT", "NOT_BUYABLE")]
    for c in changes:
        days, new = a.daily_spend(c["target"]["campaignId"], a.latest(RECENT, promo=True)), 0 if c["kind"] == "pause" else c["proposed"]["money"]["amount"]
        total += sum(max(0, x - new) for x in days) / len(days) if days else 0
    return total, {c["target"]["campaignId"] for c in changes}
