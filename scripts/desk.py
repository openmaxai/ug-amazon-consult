"""What the daily processes and the opening of a marketplace share: one marketplace's day. The readings of the day, each taken once; the marketplace as the core
takes it (account.py); what each process worked out, kept for the others; what has to be told; the advice followed so far; the client's stop.

On disk, under the pack's data folder, `<market>/`: `days/<day>.json`, `advice.json` (advice.py), `told.json` (what was told lately),
`expand.json` (process 5: when each listing was last searched for), `segments.json` (process 5: each listing's share of the market it sells in), `brands.json` (what process 5 knows of the brands: ours, and which competitors' buyers
stay with them), `ad_orders.json` (process 4: the orders ads brought each product, day by day, since the first reading), `ad_orders_before.json` (the same as the pack before this one read it; only take_over.py writes it), `onboarding/<day>.json` (process 1 in the place of a day), `stopped.json` (there while the client's stop holds), `sent.json` (which of a day's notices went out; only run.py writes it).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import advice
import hub as hubs
import take_over
from account import WINDOW, Account, Known, back
from engines.flow import facts
from engines.flow.executor import Outcome
from engines.flow.runner import Answer
from flow_1_onboarding import start
from flow_3_daily_advice import daily

SOURCES = {"ads": ("amazon-api", "account", "amazon.ads/1"), "catalog": ("amazon-store", "catalog", "catalog/1"),
           "orders": ("amazon-store", "orders", "shop.orders/1"), "fees": ("amazon-store", "fees", "amazon.fees/1")}
DOER = "amazon-execute"
NOT_READY, ELSEWHERE = "reports_not_ready", "wrong_market"
NEEDED = {"search_terms", "changes"}         # without these the tuning would judge on half of it, or move again what just moved
SEGMENT_DAYS = 45                            # a market's share read longer ago than this says nothing of today
EVERY, TRIES = 30, 20                        # minutes between two looks at a report that is not ready, and how often before going on without
ADS_LISTS = ("campaigns", "ad_groups", "product_ads", "targets", "negatives", "search_terms", "placements", "product_days", "changes", "campaign_days")
TOLD_DAYS = 7                                # the same thing is not told again for so many days


class Site:
    """One marketplace on one day; process 1 keeps its own document, in `folder`."""

    def __init__(self, data: Path, market: str, day: str, now: str, hub: hubs.Hub, folder: str = "days"):
        self.market, self.day, self.now, self.hub = market, day, now, hub
        self.folder = Path(data) / market
        self.path = self.folder / folder / f"{day}.json"
        self.doc = hubs.get(self.path, {})
        self.entries = facts.current(facts.path_beside(Path(data) / "flow.db"))
        self.known = Known(self.entries, market)
        self._account = self._shop = self._break_even = None

    def save(self, **got) -> None:
        self.doc.update(got)
        hubs.put(self.path, self.doc)

    def suppose(self, entries: list[dict]) -> None:
        """Read the marketplace as if these were confirmed too, before everything that is."""
        self.known = Known([*self.entries, *entries], self.market)
        self._account = self._shop = self._break_even = None

    @property
    def stopped(self) -> dict | None:
        return hubs.get(brake_file(self.folder.parent, self.market))

    # ---- readings

    def fetch(self, *sources: str) -> Answer | None:
        """Every source read once a day; None when there is nothing to wait for. A source that cannot be read is noted with its code: the
        steps that need it do without, they never use a guess."""
        got, waiting = self.doc.setdefault("read", {}), []
        for name in sources:
            have = got.get(name, {})
            if "path" in have or have.get("final"):
                continue
            pack, what, contract = SOURCES[name]
            try:
                self.hub.ask(pack, "pull", what)
                path = self.hub.file(pack, contract)
                self.ours(name, hubs.parse(path, contract))
                got[name] = {"path": str(path)}
            except hubs.Unavailable as e:
                tries = have.get("tries", 0) + 1
                got[name] = {"code": e.code, "why": str(e)[:300], "tries": tries, "final": e.code != NOT_READY or tries >= TRIES}
                if not got[name]["final"]:
                    waiting.append(name)
                else:
                    self.tell("operator", f"读数没拿到：{self.market} 的{SAY[name]}（{e.code}）。{str(e)[:200]}", key=f"unread:{name}:{e.code}")
        self.save()
        if waiting:
            later = (datetime.fromisoformat(self.now) + timedelta(minutes=EVERY)).isoformat()
            return Answer(Outcome.WAITING, retry_at=later, retry_limit=TRIES + 1, code=NOT_READY, detail=", ".join(waiting))
        return None

    def ours(self, name: str, doc: dict) -> None:
        """Refuse a file of another marketplace: a capability reads the one it was set up for."""
        said = {doc["market"]} if name in ("ads", "fees") else {p["market"] for p in doc["products"]} if name == "catalog" else set()
        if (said and self.market not in said) or (name == "orders" and self.doc["read"].get("catalog", {}).get("code") == ELSEWHERE):
            raise hubs.Unavailable(SOURCES[name][0], f"it reads {', '.join(sorted(said)) or 'another marketplace'}, not {self.market}", ELSEWHERE)

    def reading(self, name: str) -> dict | None:
        path = self.doc.get("read", {}).get(name, {}).get("path")
        return hubs.parse(Path(path), SOURCES[name][2]) if path and Path(path).is_file() else None

    @property
    def stale(self) -> list[dict]:
        """The sources too old to judge by (`ads`, `sales`), with their last day and why; `ads_parts` when a part the tuning needs was not read;
        `catalog` when the store's was not: which campaigns are one listing's, and so its stage and what it costs, is told by it."""
        if "stale" not in self.doc:
            ads, orders = self.reading("ads"), self.reading("orders")
            got = daily.freshness(self.day, {"ads": ads and ads["to"], "sales": orders and orders["meta"]["to"]})
            gaps = sorted(NEEDED & set((ads or {}).get("missing", [])))
            self.save(stale=got["stale"] + ([{"source": "ads_parts", "missing": gaps}] if gaps else []) + ([] if self.reading("catalog") else [{"source": "catalog"}]))
        return self.doc["stale"]

    @property
    def ads_fresh(self) -> bool:
        return "ads" not in [s["source"] for s in self.stale]

    @property
    def account(self) -> Account | None:
        """None when the ads account was not read today."""
        if self._account is None and (ads := self.reading("ads")):
            self._account = self._of(ads)
        return self._account

    @property
    def shop(self) -> Account:
        """The account, or only the store's side of it (no campaign, nothing spent) on a day the ads account was not read."""
        if self.account is None and self._shop is None:
            self._shop = self._of({"currency": "", "market": self.market, "from": self.day, "to": self.day, **{k: [] for k in ADS_LISTS}})
        return self.account or self._shop

    def _of(self, ads: dict) -> Account:
        catalog = self.reading("catalog")
        if catalog:
            catalog = {**catalog, "products": [p for p in catalog["products"] if p["market"] == self.market]}
        return Account(ads, catalog, self.reading("orders"), self.known)

    # ---- the line a sale breaks even at

    @property
    def break_even(self) -> dict:
        """{account, links}: the arguments every daily tool takes."""
        if self._break_even is None:
            got = start.lines(self.known.get("unit_costs"), self.known.each("unit_costs"), self.account, self.account.judged(WINDOW))
            self._break_even = {"account": got["accountBreakEven"], "links": got.get("listingBreakEvens") or []}
        return self._break_even

    def acos(self, listing: str | None) -> float:
        be = self.break_even
        return next((x["acos"] for x in be["links"] if x["listingId"] == listing and x.get("acos") is not None), be["account"]["acos"])

    def rows(self) -> tuple[list[dict], dict, list[dict]]:
        """The rows of the judged days with the account's and the listings' break-even line."""
        return self.account.rows(self.account.judged(WINDOW)), self.break_even["account"], self.break_even["links"]

    def budgets(self, promo: bool = False) -> list[dict]:
        rows, be, links = self.rows()
        return self.account.budgets(daily.tiers(rows, be, links)["campaigns"] if rows else [], self.acos, promo)

    # ---- the advice followed so far

    @property
    def journal(self) -> list[dict]:
        return advice.adopted(advice.load(self))

    @property
    def segments(self) -> dict[str, dict]:
        """{listing: its share of the market it sells in, and whether that shrinks}; what is too old is left out."""
        return {k: x for k, x in hubs.get(self.folder / "segments.json", {}).items() if x["day"] >= back(self.day, SEGMENT_DAYS)}

    def ad_orders(self) -> dict | None:
        """{from, days: {day: {ASIN: orders}}}: what ads sold since the first reading, and before it what the pack this one took the place of read
        (take_over.py): from the first day read here on only the readings here count. A reading holds only the last weeks, so each is added to
        what is kept; a day read again counts as it says now. None when nothing was ever read."""
        kept, before = self._ad_orders(), hubs.get(self.folder / take_over.BEFORE)
        if not kept or not before:
            return kept or before
        return {"from": min(kept["from"], before["from"]), "days": {**{d: v for d, v in before["days"].items() if d < kept["from"]}, **kept["days"]}}

    def _ad_orders(self) -> dict | None:
        path = self.folder / "ad_orders.json"
        kept, a = hubs.get(path, None), self.account
        if a is None or "product_days" in a.ads["missing"]:
            return kept
        got = {}
        for r in a.ads["product_days"]:
            day = got.setdefault(r["date"], {})
            day[r["asin"]] = day.get(r["asin"], 0) + r["orders"]
        old = kept or {"from": a.ads["from"], "days": {}}
        days = {d: {x: n for x, n in {**old["days"].get(d, {}), **got.get(d, {})}.items() if n} for d in sorted({*old["days"], *got})}
        out = {"from": min(old["from"], a.ads["from"]), "days": {d: v for d, v in days.items() if v}}
        hubs.put(path, out)
        return out

    def stock_cuts(self) -> list[dict]:
        """The stock cuts the client made and that are still in place: the budget before the first and after the last since the last one put back."""
        out = {}
        for j in self.journal:
            c = j["change"]
            cid, why = c["target"]["campaignId"], c["evidence"].get("reasonCode")
            if c["kind"] == "budget" and why == "STOCK_CUT":
                before = out[cid]["budgetBeforeCut"] if cid in out else c["current"]["money"]
                out[cid] = {"campaignId": cid, "listingId": c["evidence"]["listingId"], "budgetBeforeCut": before, "budgetAfterCut": c["proposed"]["money"]}
            elif c["kind"] == "budget" and not (cid in out and c["proposed"]["money"]["amount"] < out[cid]["budgetBeforeCut"]["amount"] and why == "STOCK_RESTORE"):
                out.pop(cid, None)
            elif c["kind"] == "budget":                                      # put back in part
                out[cid]["budgetAfterCut"] = c["proposed"]["money"]
        return list(out.values())

    # ---- telling

    @property
    def several(self) -> bool:
        """Whether the client has more than one marketplace: what they write then has to name it."""
        said = self.known.get("ad_markets")
        return not isinstance(said, str) and len(set(said or [])) > 1

    @property
    def doer(self) -> bool:
        """Whether the role that makes the changes for the client is on this host too."""
        try:
            return bool(self.hub.command(DOER))
        except hubs.Unavailable:
            return False

    def tell(self, to: str, text: str, key: str | None = None) -> None:
        """Keep `text` for the recipient word `to`; run.py sends it after the verb. With a key, not when the same was told lately. While
        the client's stop holds, a day's run tells them nothing."""
        if to == "client" and self.path.parent.name == "days" and self.stopped:
            return
        if key:
            told = hubs.get(self.folder / "told.json", {})
            since = (datetime.fromisoformat(self.day) - timedelta(days=TOLD_DAYS)).date().isoformat()
            if told.get(key, "") > since:
                return
            hubs.put(self.folder / "told.json", {**{k: d for k, d in told.items() if d >= since}, key: self.day})
        self.save(notices=[*self.doc.get("notices", []), {"to": to, "text": text, "at": self.now}])

    def fresh(self, kind: str, keys: list[str], days: int = TOLD_DAYS) -> list[str]:
        """Those of `keys` not told in the last `days`; they count as told from now on."""
        told = hubs.get(self.folder / "told.json", {})
        since = (datetime.fromisoformat(self.day) - timedelta(days=days)).date().isoformat()
        new = [k for k in keys if told.get(f"{kind}:{k}", "") <= since]
        if new:
            hubs.put(self.folder / "told.json", {**told, **{f"{kind}:{k}": self.day for k in new}})
        return new


SAY = {"ads": "广告数据", "catalog": "商品和库存", "orders": "订单", "sales": "订单", "fees": "费用"}


def brake_file(data: Path, market: str) -> Path:
    return Path(data) / market / "stopped.json"


def stop(data: Path, market: str, by: str, now: str) -> None:
    hubs.put(brake_file(data, market), {"by": by, "at": now})
