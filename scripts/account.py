"""One marketplace as the capabilities read it, in the shapes the core takes (scripts/glue.py): the ads account (amazon.ads/1), the store's
catalog (catalog/1) and orders (shop.orders/1), and what the client confirmed (facts). Nothing is decided here: what was read is sorted
to listings, days and targets. The days of a promotion the client named are left out of everything a judgement uses, never of the
month's spend.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

import glue

WINDOW = 30                                  # the settled days the daily judgement looks at
RECENT = 7                                   # the days a budget is compared with
SETTLE = 7                                   # days until the orders that follow a click are all counted: before that a day looks worse than it was
PAGE = re.compile(r"b0[a-z0-9]{8}|\d{9}[\dx]", re.IGNORECASE)          # a search term that is a product's page
OWN_PAGE = re.compile(r"asin_expanded_from\W+([a-z0-9]{10})\b", re.IGNORECASE)          # a target of a product and those like it, as the platform names it
SETTINGS = ("bid_amount", "budget_amount", "status", "placement_group", "smart_bidding_strategy", "created")          # the changes that move money
LISTING = "listing:"                         # before a listing's id where a campaign's id could stand too
STAGES = ("pre_launch", "launch", "profit", "scale", "mature", "decline")


def span(first: str, last: str) -> list[str]:
    a, b = date.fromisoformat(first), date.fromisoformat(last)
    return [(a + timedelta(i)).isoformat() for i in range((b - a).days + 1)]


def back(day: str, n: int) -> str:
    return (date.fromisoformat(day) - timedelta(n)).isoformat()


def monday(day: str) -> str:
    """The Monday of that day's week."""
    return back(day, date.fromisoformat(day).weekday())


def number(text) -> float | None:
    """A money value the platform sends as text."""
    try:
        return round(float(text), 2)
    except (TypeError, ValueError):
        return None


def named(text: str, brands) -> str | None:
    """The one of `brands` that `text` names, the longest first."""
    def tokens(x):
        return f" {' '.join(re.findall(r'\w+', x.lower()))} "
    return next((b for b in sorted(brands, key=lambda b: (-len(tokens(b)), b)) if tokens(b).strip() and tokens(b) in tokens(text)), None)


class Known:
    """The confirmed facts of one marketplace: a record that names a marketplace answers for that one only."""

    def __init__(self, entries: list[dict], market: str):
        self.market, self.entries = market, [e for e in entries if e.get("market") in (None, market)]

    def get(self, key: str, listing: str | None = None, default=None):
        e = self._last(key, listing)
        return e["value"] if e else default

    def _last(self, key: str, listing: str | None) -> dict | None:
        mine = [e for e in self.entries if e["key"] == key and e.get("entity") == listing]
        return max(mine, key=lambda e: (e.get("market") is not None, e["confirmed_at"]), default=None)

    def when(self, key: str, listing: str | None = None) -> str | None:
        """The day a person confirmed the value in force; None when no person did."""
        e = self._last(key, listing)
        return e["confirmed_at"][:10] if e and e["confirmed_by"]["kind"] == "person" else None

    def own(self, key: str, listing: str):
        """What was confirmed for the listing, else for the marketplace."""
        return self.get(key, listing, self.get(key))

    def in_stage_since(self, listing: str) -> str | None:
        """The day the listing entered its stage as far as somebody said it, else the day the stage was confirmed. A day said before the stage
        was confirmed is an earlier stage's."""
        stage, day = self._last("link_stage", listing), self._last("link_stage_entered_on", listing)
        if stage and day and datetime.fromisoformat(day["confirmed_at"]) >= datetime.fromisoformat(stage["confirmed_at"]):
            return day["value"]
        return stage["confirmed_at"][:10] if stage else None

    def each(self, key: str) -> dict:
        """{listing: value} of a fact confirmed listing by listing."""
        return {e["entity"]: self.get(key, e["entity"]) for e in self.entries if e["key"] == key and e.get("entity")}


class Account:
    def __init__(self, ads: dict, catalog: dict | None = None, orders: dict | None = None, known: Known | None = None):
        self.ads, self.cur, self.market = ads, ads["currency"], ads["market"]
        self.known = known or Known([], self.market)
        self.products = (catalog or {}).get("products", [])
        self.orders = orders
        self.promo = set(self.known.get("promo_days", default=[]))
        self.stages = {k: v for k, v in ((k, str(v).replace("-", "_")) for k, v in self.known.each("link_stage").items()) if v in STAGES}
        self.performance = {k: v for k, v in self.known.each("performance_campaign").items() if v}          # "" says the listing has none
        self.hands_off = list(self.known.get("hands_off_campaigns", default=[]))
        self.campaigns = {c["campaign_id"]: c for c in ads["campaigns"]}
        self.groups = {g["ad_group_id"]: g for g in ads["ad_groups"]}
        self.targets = {t["target_id"]: t for t in ads["targets"]}
        self.listing_of = self._listings()
        self.campaign_listing = self._listing_by("campaign_id")
        self.group_listing = self._listing_by("ad_group_id")

    def money(self, x) -> dict:
        return glue.cash(round(x, 4), self.cur)

    # ---- listings

    def _listings(self) -> dict[str, str]:
        """{ASIN: the listing it is sold under}; the client's own grouping wins."""
        out = {}
        for p in self.products:
            for ref in p.get("refs", []):
                if ref["kind"] == "asin":
                    out[ref["value"]] = p.get("group") or ref["value"]
        return {**out, **self.known.get("link_grouping", default={})}

    def _listing_by(self, what: str) -> dict[str, str]:
        """{campaign, or ad group: its listing}; one for several listings belongs to none."""
        found = defaultdict(set)
        for ad in self.ads["product_ads"]:
            if ad["state"] != "archived" and ad.get("asin"):
                found[ad[what]].add(self.listing_of.get(ad["asin"], ad["asin"]))
        return {c: next(iter(x)) for c, x in found.items() if len(x) == 1}

    def of(self, x: dict) -> str | None:
        """The listing a row, a target or a negative belongs to: its ad group's, also in a campaign for several listings, else its campaign's."""
        return self.group_listing.get(x.get("ad_group_id")) or self.campaign_listing.get(x["campaign_id"])

    def campaigns_of(self, listing: str) -> set[str]:
        """Every campaign that advertises something of the listing, also one it shares with others."""
        return {ad["campaign_id"] for ad in self.ads["product_ads"] if ad.get("asin") and self.listing_of.get(ad["asin"], ad["asin"]) == listing}

    @property
    def brands(self) -> list[str]:
        """The client's own brands, as confirmed: the store's catalog names none."""
        return self.known.get("own_brands", default=[])

    @property
    def cluster(self) -> dict[str, str]:
        """{listing: the cluster it is confirmed in}; "" says it is in none."""
        return {k: v for k, v in self.known.each("link_cluster").items() if v}

    @property
    def listings(self) -> list[str]:
        return sorted({*self.listing_of.values(), *self.group_listing.values(), *self.campaign_listing.values()})

    # ---- days

    @property
    def settled(self) -> str:
        """The last day whose orders are all counted."""
        return min(self.ads["to"], back(self.ads["produced_at"][:10], SETTLE))

    def judged(self, n: int) -> list[str]:
        """The last n settled days without a promotion: what orders, sales and the cost of a sale are read on."""
        return self._days(n, self.settled, False)

    def latest(self, n: int, promo: bool = False) -> list[str]:
        """The last n days read: what is spent is known at once. `promo`: with those of a promotion."""
        return self._days(n, self.ads["to"], promo)

    def _days(self, n: int, last: str, promo: bool) -> list[str]:
        return [d for d in span(max(self.ads["from"], back(last, n - 1)), last) if promo or d not in self.promo]

    def month(self) -> list[dict]:
        """Each day's whole ad spend in the month of the last day read. A day without a row was read and cost nothing."""
        first = max(self.ads["from"], self.ads["to"][:8] + "01")
        spent = defaultdict(float)
        for r in self.ads["campaign_days"]:
            spent[r["date"]] += r["spend"]
        return [{"date": d, "spend": self.money(spent[d])} for d in span(first, self.ads["to"])]

    @property
    def spend_incomplete(self) -> bool:
        return any(m.startswith("campaign_days") for m in self.ads.get("missing", []))

    # ---- rows of search terms

    def _states(self, group: str, campaign: str) -> dict:
        return glue.drop({"adGroupState": self.groups.get(group, {}).get("state"), "campaignState": self.campaigns.get(campaign, {}).get("state")})

    def bid(self, target_id: str) -> dict | None:
        t = self.targets.get(target_id)
        bid = t and (t.get("bid") or self.groups.get(t["ad_group_id"], {}).get("default_bid"))
        return self.money(bid) if bid else None

    def rows(self, days: list[str], targets: set[str] | None = None) -> list[dict]:
        """The search terms of those days, one row per term and target."""
        keep, sums = set(days), {}
        for r in self.ads["search_terms"]:
            if r["date"] in keep and (targets is None or r.get("target_id") in targets):
                at = sums.setdefault((r["campaign_id"], r["ad_group_id"], r.get("target_id"), r["term"]), [0, 0.0, 0, 0.0])
                for i, k in enumerate(("clicks", "spend", "orders", "sales")):
                    at[i] += r[k]
        out = []
        for (campaign, group, target, term), (clicks, spend, orders, sales) in sums.items():
            t = self.targets.get(target, {})
            out.append(glue.drop({
                "campaignId": campaign, "adGroupId": group, "targetId": target, "matchType": t["match"].upper() if t.get("match") else None,
                "searchTerm": term, "clicks": clicks, "spend": self.money(spend), "orders": orders, "sales": self.money(sales),
                "bid": self.bid(target), "state": t.get("state"), **self._states(group, campaign), "listingId": self.of({"ad_group_id": group, "campaign_id": campaign})}))
        return out

    def changed(self, days: list[str], start_of) -> list[dict]:
        """The targets whose bid was changed, by anyone, with the rows of the judged days after it took hold; start_of(time) is the first."""
        last = {}
        for c in self.ads["changes"]:
            if c["object"] in ("keyword", "target") and c["change"] == "bid_amount" and c["object_id"] in self.targets:
                last[c["object_id"]] = max(c["at"], last.get(c["object_id"], c["at"]), key=datetime.fromisoformat)
        out = []
        for target, at in last.items():
            since = self.rows([d for d in days if d >= start_of(at)], {target})
            out.append({"targetId": target, "lastChangeTime": at, **({"rowsSinceChange": since} if since else {})})
        return out

    def by_others(self, since: str, until: str, followed: set[tuple]) -> list[dict]:
        """What was changed from `since` up to the day before `until` and follows none of this role's advice (`followed`: the platform's records
        that do, as advice.mark names them). One entry per object and setting, from its first value to its last; a setting that is back where it was is none."""
        out = {}
        for c in self.ads["changes"]:
            if c["change"] in SETTINGS and since <= c["at"][:10] < until and (c["object_id"], c["change"], c["at"]) not in followed:
                key = (c["object_id"], c["change"], c["at"] + str(c.get("before")) if c["change"] == "placement_group" else "")          # which placement is not said
                first = out.get(key, c)
                out[key] = {**{k: v for k, v in c.items() if k != "before"}, **({"before": first["before"]} if "before" in first else {})}
        return [c for c in out.values() if c["change"] == "created" or c.get("before") is None or c.get("before") != c.get("after")]

    # ---- break-even inputs

    def sold(self, days: list[str]) -> dict[str, list[float]]:
        """{listing: [revenue, units]} of the store's counted orders on those days."""
        out, keep = defaultdict(lambda: [0.0, 0]), set(days)
        for o in (self.orders or {}).get("orders", []):
            if o["status"] == "counted" and o["day"] in keep and o["currency"] == self.cur:
                for line in o["lines"]:
                    at = out[self.listing_of.get(line["product_id"], line["product_id"])]
                    at[0], at[1] = at[0] + line["net"], at[1] + line["quantity"]
        return dict(out)

    def spent(self, days: list[str]) -> float:
        keep = set(days)
        return sum(r["spend"] for r in self.ads["campaign_days"] if r["date"] in keep)

    def readings(self, days: list[str], target: str | None = None, campaign: str | None = None) -> list[dict]:
        """What one target (with no target: one campaign) cost and sold on each of those days that were read; no row is a day of nothing."""
        rows = self.ads["search_terms"] if target else self.ads["campaign_days"]
        at = {d: [0.0, 0, 0.0] for d in days if self.ads["from"] <= d <= self.ads["to"] and d not in self.promo}
        for r in rows:
            if r["date"] in at and (r.get("target_id") == target if target else r["campaign_id"] == campaign):
                for i, k in enumerate(("spend", "clicks", "sales")):
                    at[r["date"]][i] += r.get(k, 0)
        return [{"date": d, "spend": self.money(s), "clicks": c, "sales": self.money(x)} for d, (s, c, x) in at.items()]

    def price(self) -> float | None:
        prices = [p["price"] for p in self.products if p["currency"] == self.cur]
        return sum(prices) / len(prices) if prices else None

    # ---- campaigns with a daily budget

    def running(self) -> list[dict]:
        return [c for c in self.ads["campaigns"] if c["state"] == "enabled" and c.get("budget")]

    def budgets(self, tiers: list[dict], acos_of, promo: bool = False) -> list[dict]:
        """The running campaigns for the budget tools: the recent days they ran against the budget (`promo`: with those of a promotion, for the
        month's limit), and what the window's sales left after the ads at the listing's break-even line (acos_of(listing)). A campaign for
        several listings stands for itself."""
        tier = {t["campaignId"]: t["tier"] for t in tiers}
        recent, judged = self.latest(RECENT, promo), set(self.judged(WINDOW))
        by = defaultdict(dict)
        left = defaultdict(float)
        for r in self.ads["campaign_days"]:
            by[r["campaign_id"]][r["date"]] = r
            if r["date"] in judged:
                left[r["campaign_id"]] += r.get("sales", 0) * acos_of(self.campaign_listing.get(r["campaign_id"])) - r["spend"]
        out = []
        for c in self.running():
            cid, rows = c["campaign_id"], by[c["campaign_id"]]
            days = [{"spend": self.money(rows[d]["spend"]), "budget": self.money(rows[d].get("budget") or c["budget"])} for d in recent if d in rows]
            out.append({"campaignId": cid, "listingId": self.campaign_listing.get(cid, cid), "dailyBudget": self.money(c["budget"]),
                        "tier": tier.get(cid, "weak"), "days": days, "adProfit": {"amount": self.money(abs(left[cid])), "isLoss": left[cid] < 0}})
        return out

    def rebudgeted(self) -> set[str]:
        """The campaigns whose budget was changed, by anyone, within the recent days: what they spend against the new one is not told yet."""
        since = min(self.latest(RECENT), default="")
        return {c["object_id"] for c in self.ads["changes"] if c["change"] == "budget_amount" and c["at"][:10] >= since}

    # ---- negatives, exact keywords, moves

    def negatives(self) -> list[dict]:
        return [{"scopeId": n.get("ad_group_id") or n["campaign_id"], "match": n["kind"], "text": n["text"]}
                for n in self.ads["negatives"] if n["kind"] in ("exact", "phrase") and n.get("text")]

    def siblings(self, rows: list[dict]) -> tuple[list[dict], list[dict]]:
        """What another listing of the same confirmed cluster already negated (R22): exact terms this listing's ads were shown for, and phrases.
        A listing in no cluster takes nothing from another: what does not sell there says nothing of it."""
        cluster = self.cluster
        who = {"exact": defaultdict(set), "phrase": defaultdict(set)}
        for n in self.ads["negatives"]:
            listing = self.of(n)
            if listing and n["kind"] in who and n.get("text"):
                who[n["kind"]][n["text"].lower()].add(listing)
        seen = defaultdict(set)
        for r in rows:
            if r.get("listingId"):
                seen[r["listingId"]].add(r["searchTerm"].lower())

        def of(kind, fits):
            return [{"listingId": listing, "text": text, "negatedByListingIds": same}
                    for listing, terms in sorted(seen.items()) if listing in cluster for text, by in sorted(who[kind].items())
                    if (same := sorted(x for x in by - {listing} if cluster.get(x) == cluster[listing])) and fits(text, terms)]
        return of("exact", lambda text, terms: text in terms), of("phrase", lambda text, terms: any(f" {text} " in f" {t} " for t in terms))

    def main_keywords(self) -> list[dict]:
        return [{"listingId": listing, "term": t} for listing, terms in self.known.each("main_keywords").items() for t in terms]

    def _live(self, t: dict) -> bool:
        return all(x.get("state") == "enabled" for x in (t, self.groups.get(t["ad_group_id"], {}), self.campaigns.get(t["campaign_id"], {})))

    def live_targets(self) -> list[dict]:
        return [t for t in self.ads["targets"] if self._live(t)]

    def group_words(self) -> list[dict]:
        """The words of an ad group's keywords, the paused ones too: what the client once bid on is not off its topic."""
        words = defaultdict(set)
        for t in self.ads["targets"]:
            if t["kind"] == "keyword" and t["state"] != "archived":
                words[t["ad_group_id"]] |= set(t["text"].lower().split())
        return [{"adGroupId": g, "words": sorted(w)} for g, w in words.items()]

    @staticmethod
    def exact(t: dict) -> tuple[str, str] | None:
        """(kind, value) of a target for one keyword or one product; None of any other."""
        if t["kind"] == "keyword" and t.get("match") == "exact":
            return "keyword", t["text"].lower()
        return ("asin", t["asin"].upper()) if t["kind"] == "product" and t.get("asin") else None

    def exact_keywords(self) -> tuple[list[dict], list[dict]]:
        """The exact keywords that are there: per ad group, and per listing."""
        mine = [(t, v) for t in self.ads["targets"] if t["state"] != "archived" and (v := self.exact(t)) and v[0] == "keyword"]
        return ([{"adGroupId": t["ad_group_id"], "text": v[1]} for t, v in mine],
                [{"listingId": x, "text": v[1]} for t, v in mine if (x := self.of(t))])

    def _copies(self, every: bool = False) -> dict[tuple, list[dict]]:
        """{(listing, kind, value): its live targets} of the listings whose performance campaign is confirmed, or of every listing. Own
        products are no targets."""
        out = defaultdict(list)
        for t in self.live_targets():
            listing, value = self.of(t), self.exact(t)
            if listing and (every or listing in self.performance) and value and value[1] not in self.listing_of:
                out[listing, *value].append(t)
        return out

    def holders(self, judged: list[dict]) -> dict[str, dict]:
        """{listing: the arguments of `start.performance_campaign`}: which of its campaigns the proven targets and their orders are in."""
        copies = self._copies(every=True)
        sums = defaultdict(lambda: [0, 0.0])
        for r in self.ads["search_terms"]:
            at = sums[r.get("target_id")]
            at[0], at[1] = at[0] + r["orders"], at[1] + r["spend"]
        out = {x: {"campaigns": defaultdict(lambda: [0, 0, 0.0]), "undetermined": False} for x in {*self.campaign_listing.values(), *self.group_listing.values()}}
        for t in judged:
            mine = out[t["listingId"]]
            mine["undetermined"] |= t["status"] == "undetermined"
            for c in copies[t["listingId"], t["kind"], t["value"]] if t["status"] == "certain" else ():
                if c["campaign_id"] not in self.hands_off:
                    at, (orders, spend) = mine["campaigns"][c["campaign_id"]], sums[c["target_id"]]
                    at[0], at[1], at[2] = at[0] + 1, at[1] + orders, at[2] + spend
        return {x: {"undetermined": got["undetermined"], "campaigns": [
            {"campaignId": c, "certainTargets": n, "certainOrders": o, "spend": self.money(s)} for c, (n, o, s) in sorted(got["campaigns"].items())]}
            for x, got in out.items()}

    def _read(self) -> list[str]:
        """The settled days without a promotion that were read: a day somebody clicked on that has no search term was not, it proves nothing."""
        clicked = {r["date"] for r in self.ads["campaign_days"] if r.get("clicks")}
        there = {r["date"] for r in self.ads["search_terms"]} | {r["date"] for r in self.ads["campaign_days"]} - clicked
        return [d for d in span(self.ads["from"], self.settled) if d in there and d not in self.promo] if self.ads["from"] <= self.settled else []

    def pages(self) -> dict | None:
        """The arguments of `daily.proven` for the product pages the listings' ads were shown on without a target for that page."""
        days = self._read()
        keep, by = set(days), defaultdict(dict)
        for r in self.ads["search_terms"]:
            listing = self.of(r)
            if r["date"] in keep and listing and PAGE.fullmatch(r["term"]) and not self.exact(self.targets.get(r.get("target_id"), {"kind": ""})):
                at = by[listing, r["term"]].setdefault(r["date"], [0, 0, 0.0, 0.0])
                for i, k in enumerate(("clicks", "orders", "spend", "sales")):
                    at[i] += r[k]
        return {"currency": self.cur, "start_date": days[0], "end_date": days[-1], "days_with_data": days, "targets": [
            {"listingId": x, "kind": "asin", "value": term, "inPerformance": False, "startCertain": False, "ownBrand": False,
             "days": [{"date": d, "clicks": c, "orders": o, "spend": self.money(s), "sales": self.money(y)} for d, (c, o, s, y) in sorted(got.items())]}
            for (x, term), got in sorted(by.items())]} if by else None

    def proofs(self, every: bool = False, own_brands: list[str] = ()) -> dict:
        """The arguments of `daily.proven`: every exact target with its days, over all the settled days read. `own_brands`: the client's, as
        `named` takes them: who searches for them would have come anyway, so their orders prove nothing."""
        days = self._read()
        keep, first, last = set(days), self.ads["from"], max(self.settled, self.ads["from"])
        created = {c["object_id"] for c in self.ads["changes"] if c["change"] == "created"}
        by = defaultdict(dict)
        for r in self.ads["search_terms"]:
            if r["date"] in keep and r.get("target_id"):
                at = by[r["target_id"]].setdefault(r["date"], [0, 0, 0.0, 0.0])
                for i, k in enumerate(("clicks", "orders", "spend", "sales")):
                    at[i] += r[k]
        targets = []
        for (listing, kind, value), copies in self._copies(every).items():
            sums = defaultdict(lambda: [0, 0, 0.0, 0.0])
            for t in copies:
                for d, n in by[t["target_id"]].items():
                    sums[d] = [a + b for a, b in zip(sums[d], n, strict=True)]
            there = [t for t in copies if t["campaign_id"] == self.performance.get(listing)]
            targets.append({"listingId": listing, "kind": kind, "value": value, "inPerformance": bool(there), "ownBrand": kind == "keyword" and bool(named(value, own_brands)),
                            "startCertain": any(t["target_id"] not in created for t in there),
                            "days": [{"date": d, "clicks": c, "orders": o, "spend": self.money(s), "sales": self.money(x)}
                                     for d, (c, o, s, x) in sorted(sums.items())]})
        return {"currency": self.cur, "start_date": first, "end_date": last, "days_with_data": days, "targets": targets}

    def moving(self, judged: list[dict]) -> list[dict]:
        """The judged targets with their copies and the campaigns a copy may go to."""
        copies = self._copies()
        spent = defaultdict(float)
        for r in self.ads["search_terms"]:
            spent[r.get("target_id")] += r["spend"]
        by_group = defaultdict(list)
        for t in self.ads["targets"]:
            if t["state"] != "archived":
                by_group[t["ad_group_id"]].append(t)

        def campaign(cid):
            groups = [g for g in self.ads["ad_groups"] if g["campaign_id"] == cid]
            return {"campaignId": cid, "adGroups": [{
                "adGroupId": g["ad_group_id"], "state": g["state"],
                "kinds": sorted({"keyword" if t["kind"] == "keyword" else "asin" if t["kind"] == "product" else t["kind"] for t in by_group[g["ad_group_id"]]}),
                "targets": [{"kind": v[0], "value": v[1]} for t in by_group[g["ad_group_id"]] if (v := self.exact(t))]} for g in groups]}
        out = []
        for j in judged:
            listing, home = j["listingId"], self.performance[j["listingId"]]
            others = [c["campaign_id"] for c in self.ads["campaigns"] if c["state"] == "enabled" and c.get("targeting") != "auto"
                      and c["campaign_id"] != home and self.campaign_listing.get(c["campaign_id"]) == listing]
            out.append({**{k: j[k] for k in ("listingId", "kind", "value", "status", "lossVerdict", "ownBrand", "proof")},
                        "copies": [glue.drop({"campaignId": t["campaign_id"], "adGroupId": t["ad_group_id"], "targetId": t["target_id"],
                                              "bid": self.bid(t["target_id"]), "spend": self.money(spent[t["target_id"]])})
                                   for t in copies[listing, j["kind"], j["value"]]],
                        "performanceCampaign": campaign(home), "discoveryCampaigns": [campaign(c) for c in others]})
        return out

    def exploring(self) -> list[dict]:
        """The running campaigns of one listing that explore: all but its confirmed performance campaign, and every automatic one."""
        out = []
        for c, listing in sorted(self.campaign_listing.items()):
            why = [*(["NOT_PERFORMANCE_CAMPAIGN"] if c != self.performance.get(listing) else []), *(["AUTOMATIC"] if self.campaigns.get(c, {}).get("targeting") == "auto" else [])]
            if why and self.campaigns.get(c, {}).get("state") == "enabled":
                out.append({"campaignId": c, "reasons": why})
        return out

    def own_targets(self) -> list[dict]:
        """The targets on the account's own products, also those on a product and the ones like it."""
        def asin(t):
            wide = OWN_PAGE.search(t.get("text") or "") if t["kind"] != "keyword" else None
            return t.get("asin") if t["kind"] == "product" and t.get("asin") else wide and wide[1].upper()
        return [{"campaignId": t["campaign_id"], "adGroupId": t["ad_group_id"], "targetId": t["target_id"], "asin": x, "state": t["state"],
                 **self._states(t["ad_group_id"], t["campaign_id"])}
                for t in self.ads["targets"] if (x := asin(t)) in self.listing_of]

    # ---- placements and product pages

    def daily_spend(self, campaign: str, days: list[str]) -> list[float]:
        """What the campaign spent on each of those days it ran."""
        keep = set(days)
        return [r["spend"] for r in self.ads["campaign_days"] if r["campaign_id"] == campaign and r["date"] in keep]

    def placements(self, days: list[str]) -> dict:
        """The arguments of `daily.placements` the account gives."""
        keep, homes = set(days), set(self.performance.values())
        return {
            "placement_days": [{"campaignId": r["campaign_id"], "placement": r["placement"], "date": r["date"], "clicks": r["clicks"],
                                "orders": r["orders"], "spend": self.money(r["spend"]), "sales": self.money(r["sales"])}
                               for r in self.ads["placements"] if r["date"] in keep and r["placement"] not in ("off_amazon", "other")],
            "placement_campaigns": [glue.drop({
                "campaignId": c["campaign_id"], "listingId": self.campaign_listing.get(c["campaign_id"]), "performance": c["campaign_id"] in homes,
                "state": c["state"], "placements": [{"placement": p, "boostPercent": int((c.get("placement_bids") or {}).get(p, 0))}
                                                    for p in ("top_of_search", "product_page", "rest_of_search")]}) for c in self.ads["campaigns"]],
            "own_asins": sorted(self.listing_of),
            "targeted_products": [{"adGroupId": t["ad_group_id"], "asin": t["asin"]} for t in self.ads["targets"] if t["kind"] == "product" and t.get("asin")],
            "negated_products": [{"scopeId": n.get("ad_group_id") or n["campaign_id"], "asin": n["asin"]}
                                 for n in self.ads["negatives"] if n["kind"] == "product" and n.get("asin")]}

    # ---- stock and alerts

    @property
    def stock_days(self) -> int:
        """The days the pace of sales is read on: a week, or what there is of one. A longer average hides that it picked up."""
        return max(1, min(RECENT, len(span(self.orders["meta"]["from"], self.orders["meta"]["to"])))) if self.orders else RECENT

    def stock(self, segments: dict[str, dict] | None = None) -> list[dict]:
        """Every listing with its variants, for `watch.stock` over `stock_days`. `segments`: {listing: {share, declining}} of the market it sells in. A variant whose stock was not read makes the listing unknown,
        not empty."""
        by = defaultdict(list)
        for p in self.products:
            asin = next((r["value"] for r in p.get("refs", []) if r["kind"] == "asin"), None)
            by[self.listing_of.get(asin, p.get("group") or asin)].append((asin, p))
        units = defaultdict(int)
        since = self.orders and back(self.orders["meta"]["to"], self.stock_days - 1)
        for o in (self.orders or {}).get("orders", []):
            if o["status"] == "counted" and o["day"] >= since:
                for line in o["lines"]:
                    units[line.get("variant_id")] += line["quantity"]
        out = []
        for listing, items in sorted(by.items()):
            out.append(glue.drop({
                "listingId": listing, "variants": [{"fulfillable": p.get("stock") or 0, "inbound": p.get("inbound", 0), "unitsSold": units[p["sku"]],
                                                       **({} if p.get("stock") is not None else {"readingStale": True})} for _, p in items],
                "buyable": any(p["availability"] == "in_stock" for _, p in items), "leadTimeDays": self.known.own("restock_lead_time", listing),
                "safetyDays": self.known.own("safety_stock", listing), "stage": self.stages.get(listing),
                "segmentShare": (segments or {}).get(listing, {}).get("share"), "segmentDeclining": (segments or {}).get(listing, {}).get("declining")}))
        return out

    def series(self, last: str) -> list[dict]:
        """The account, every campaign and every listing with several campaigns of its own (`listing:<id>`) day by day up to `last`, for
        `watch.ad_alerts`. A campaign comes with its clicks: few of them say nothing."""
        days = self._days(WINDOW, last, False)
        if not days or days[-1] != last:          # the last day is a promotion: nothing to compare it with
            return []
        by, clicks = defaultdict(lambda: defaultdict(lambda: [0.0, 0.0])), defaultdict(int)
        mine = Counter(self.campaign_listing.get(c) for c in {r["campaign_id"] for r in self.ads["campaign_days"]})
        for r in self.ads["campaign_days"]:
            listing = self.campaign_listing.get(r["campaign_id"])
            for scope in ("account", r["campaign_id"], *([LISTING + listing] if listing and mine[listing] > 1 else [])):
                at = by[scope][r["date"]]
                at[0], at[1] = at[0] + r["spend"], at[1] + r.get("sales", 0)
                clicks[scope] += r.get("clicks", 0) if r["date"] == days[-1] else 0
        return [{"scopeId": scope, "days": [{"date": d, "spend": self.money(x[d][0]), "adSales": self.money(x[d][1])} for d in days],
                 **({} if scope == "account" or scope.startswith(LISTING) else {"latestDayClicks": clicks[scope]})} for scope, x in by.items()]

    def catalog_now(self) -> list[dict]:
        """The products on sale with the listing the platform has them under (the client's own grouping is no split) and the last day's ad
        spend, for `watch.listing_alerts`; an advertised product that is no longer on sale is there with no active SKU."""
        spent = defaultdict(float)
        for r in self.ads["product_days"]:
            if r["date"] == self.ads["to"]:
                spent[r["asin"]] += r["spend"]
        sold = {ref["value"]: p.get("group") or ref["value"] for p in self.products for ref in p.get("refs", []) if ref["kind"] == "asin"}
        if not sold:
            return []
        return [{"asin": a, "listingId": sold.get(a, a), "skuStatuses": ["Active" if a in sold else "Inactive"],
                 **({"adSpendLatestDay": self.money(spent[a])} if spent[a] else {})} for a in sorted({*sold, *(a for a, x in spent.items() if x)})]
