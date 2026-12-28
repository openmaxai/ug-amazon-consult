"""What is read of the store: `catalog` (catalog/1), `orders` (shop.orders/1), `fees` (amazon.fees/1), `terms`
(amazon.search_terms/1). Each is kept as one document in the pack's data folder. Facts only: what to do about them is the role's."""

from __future__ import annotations

import hashlib
import itertools
import re
import shlex
from collections import Counter, defaultdict
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

from . import base, reports
from .base import CLI, Refusal
from .client import Client

SOURCES = {"catalog": "catalog/1", "orders": "shop.orders/1", "fees": "amazon.fees/1", "terms": "amazon.search_terms/1"}
MOST_DAYS, REQUEST_DAYS = 90, 29              # of orders: in all, and in one report (30 at most, and a day can have 25 hours)
LISTINGS, STOCK = "GET_MERCHANT_LISTINGS_ALL_DATA", "GET_FBA_MYI_UNSUPPRESSED_INVENTORY_DATA"
FULFILLABLE = "afn-fulfillable-quantity"
INBOUND = ("afn-inbound-working-quantity", "afn-inbound-shipped-quantity", "afn-inbound-receiving-quantity")    # as the old pack counted it
ORDERS, FEES = "GET_FLAT_FILE_ALL_ORDERS_DATA_BY_ORDER_DATE_GENERAL", "GET_FBA_ESTIMATED_FBA_FEES_TXT_DATA"
TERMS, TERM_ROWS = "GET_BRAND_ANALYTICS_SEARCH_TERMS_REPORT", "dataByDepartmentAndSearchTerm"
TERM_NEEDS = {"searchTerm", "searchFrequencyRank", "clickedAsin", "clickShareRank", "clickShare", "conversionShare"}
ASIN, CURRENCY, MOST_TOP = re.compile(r"[A-Z0-9]{10}"), re.compile(r"[A-Z]{3}"), 3      # what the contracts take
WEEK_READY = timedelta(days=2)                # after its Saturday
BATCH, CATALOG_PAUSE_S = 20, 0.6              # products in one catalog question; its quota is 2 a second
FINANCE_PAUSE_S = 2.0                         # quota: one in two seconds
BACK = ("RefundEventList", "GuaranteeClaimEventList", "ChargebackEventList")
FEES_BACK = timedelta(hours=73)               # Amazon wants the start at least 72 hours ago


def money(text: str | None) -> Decimal | None:
    """The amount of a cell; None when it is empty. A cell that is no number is a refusal, never 0."""
    if not (text or "").strip():
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        raise Refusal("report_unknown", f"{text[:40]!r} is not an amount", "Report it: Amazon changed this report") from None


def number(d: Decimal) -> float:
    return float(round(d, 2))


# ---- catalog

def _items(c: Client, asins: list[str]) -> dict[str, dict]:
    """asin: {title, image_url, parent} as far as Amazon says."""
    out = {}
    for i in range(0, len(asins), BATCH):
        if i:
            c.sleep(CATALOG_PAUSE_S)
        doc = c.read("/catalog/2022-04-01/items", marketplaceIds=c.market.id, identifiers=",".join(asins[i:i + BATCH]), identifiersType="ASIN",
                     includedData="summaries,images,relationships", pageSize=BATCH)
        for item in doc.get("items") or []:
            here = lambda key: next((x for x in item.get(key) or [] if x.get("marketplaceId") == c.market.id), {})  # noqa: B023
            main = next((x["link"] for x in here("images").get("images") or [] if x.get("variant") == "MAIN" and x.get("link")), None)
            parent = next((p for r in here("relationships").get("relationships") or [] if r.get("type") == "VARIATION" for p in r.get("parentAsins") or []), None)
            out[item["asin"]] = {"title": here("summaries").get("itemName"), "image_url": main, "parent": parent}
    return out


def _availability(status: str, stock: int | None) -> str | None:
    """None: not on sale here. Amazon turns a listing that ran out `Inactive`; one it or the seller took down is `Inactive` with stock."""
    if status == "Active":
        return "out_of_stock" if stock == 0 else "in_stock"
    return "out_of_stock" if status == "Inactive" and stock == 0 else None


def _units(r: dict, *columns: str) -> int | None:
    """Their sum; None when one is empty: not told is not 0."""
    got = [money(r[k]) for k in columns]
    return None if None in got else int(sum(got))


def catalog(c: Client, _days: int) -> tuple[dict, list[dict]]:
    currency, code = c.currency(), c.market.code
    listed = reports.rows(reports.read(c, "catalog", [(LISTINGS, None, None)])[0],
                          {"seller-sku", "asin1", "item-name", "price", "quantity", "fulfillment-channel", "status"}, LISTINGS, code)
    by_amazon = {r["seller-sku"] for r in listed if r["fulfillment-channel"] not in ("", "DEFAULT")}
    held = {}
    if by_amazon:
        held = {r["sku"]: (_units(r, FULFILLABLE), _units(r, *INBOUND)) for r in reports.rows(
            reports.read(c, "stock", [(STOCK, None, None)], may_be_empty=True)[0], {"sku", FULFILLABLE, *INBOUND}, STOCK, code)}
    rows, left = [], Counter()
    for r in listed:
        sku, price = r["seller-sku"], money(r["price"])
        count, coming = held.get(sku, (None, None)) if sku in by_amazon else (int(money(r["quantity"])) if r["quantity"] else None, None)
        can = _availability(r["status"], count)
        if not can or not price or not r["asin1"] or not sku:
            left["not_on_sale" if not can else "no_price_or_product"] += 1
            continue
        rows.append((sku, r["asin1"], r["item-name"], price, can, count, coming))
    more = _items(c, sorted({r[1] for r in rows}))
    products = []
    for sku, asin, name, price, can, count, coming in rows:
        known = more.get(asin, {})
        parent = known.get("parent")
        ids = [("asin", asin), *([("parent_asin", parent)] if parent else [])]
        products.append({"sku": sku, "market": code, "currency": currency, "price": number(price), "availability": can, "store": "amazon",
                         "group": parent or asin, "url": f"https://www.{c.market.domain}/dp/{asin}", "promotions": [],
                         "refs": [{"platform": "amazon", "kind": k, "value": v} for k, v in ids],
                         **{k: v for k, v in (("title", known.get("title") or name), ("image_url", known.get("image_url"))) if v},
                         **{k: v for k, v in (("stock", count), ("inbound", coming)) if v is not None}})
    unread = sum(r[1] not in more for r in rows)
    return {"products": products}, _warnings(left_out=left, listing_not_read=unread)


def _warnings(**counts) -> list[dict]:
    return [{"code": code, "params": dict(n) if isinstance(n, Counter) else {"count": n}} for code, n in counts.items() if n]


# ---- orders

def _refunds(c: Client, since: datetime) -> dict[str, dict[str, Decimal]]:
    """order: {sku: what was given back, below 0}: the price and its promotions, without tax, shipping and fees."""
    out: dict[str, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    params = {"MaxResultsPerPage": 100, "PostedAfter": since.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")}
    seen = set()
    while True:
        doc = c.read("/finances/v0/financialEvents", **params).get("payload") or {}
        for event in (e for name in BACK for e in (doc.get("FinancialEvents") or {}).get(name) or []):
            for item in event.get("ShipmentItemAdjustmentList") or []:
                amounts = [x["ChargeAmount"] for x in item.get("ItemChargeAdjustmentList") or [] if x.get("ChargeType") == "Principal"]
                amounts += [x["PromotionAmount"] for x in item.get("PromotionAdjustmentList") or [] if x.get("PromotionAmount")]
                out[str(event.get("AmazonOrderId"))][str(item.get("SellerSKU"))] += sum((Decimal(str(a["CurrencyAmount"])) for a in amounts), Decimal())
        token = doc.get("NextToken")
        if not token:
            return out
        if token in seen:
            raise Refusal("amazon_answer_unknown", "The refunds give the same page again", f"{CLI} pull orders --json")
        seen.add(token)
        params = {"NextToken": token}
        c.sleep(FINANCE_PAUSE_S)


def _at(text: str) -> datetime:
    at = datetime.fromisoformat(text)
    if at.tzinfo is None:
        raise Refusal("report_unknown", f"An order's time has no zone: {text!r}", "Report it: Amazon changed this report")
    return at


def orders(c: Client, days: int) -> tuple[dict, list[dict]]:
    if not 1 <= days <= MOST_DAYS:
        raise Refusal("usage", f"--days is 1 to {MOST_DAYS}", f"{CLI} pull orders --json")
    currency, zone = c.currency(), ZoneInfo(c.market.timezone)
    last = base.now().astimezone(zone).date() - timedelta(days=1)
    first = last - timedelta(days=days - 1)
    midnight = lambda d: datetime.combine(d, time(), zone)
    wanted, start = [], first
    while start <= last:
        end = min(start + timedelta(days=REQUEST_DAYS), last + timedelta(days=1))
        wanted.append((ORDERS, midnight(start).isoformat(), midnight(end).isoformat()))
        start = end
    needs = {"amazon-order-id", "purchase-date", "order-status", "sales-channel", "sku", "asin", "item-status", "quantity", "currency",
             "item-price", "item-tax", "item-promotion-discount", "ship-country"}
    bought: dict[str, list[dict]] = defaultdict(list)
    for (_, start, end), data in zip(wanted, reports.read(c, "orders", wanted, may_be_empty=True), strict=True):
        for r in reports.rows(data, needs, ORDERS, c.market.code):
            if _at(start) <= _at(r["purchase-date"]) < _at(end):                 # a line on the border of two reports comes twice: it is the later one's
                bought[r["amazon-order-id"]].append(r)
    back, out, left = _refunds(c, midnight(first)), [], Counter()
    for order_id, lines in bought.items():
        got = _order(c, order_id, lines, back.get(order_id, {}), currency, zone)
        if isinstance(got, str):
            left[got] += 1
        else:
            out.append(got)
            left["tax_not_given"] += c.market.tax_inside and got["status"] == "counted" and any(not x["item-tax"] for x in lines)
    untaxed = left.pop("tax_not_given", 0)
    body = {"meta": {"timezone": c.market.timezone, "from": first.isoformat(), "to": last.isoformat(), "history_complete": False},
            "orders": sorted(out, key=lambda o: (o["created_at"], o["order_id"]))}
    return body, _warnings(left_out=left, tax_not_given=untaxed)


def _order(c: Client, order_id: str, rows: list[dict], back: dict[str, Decimal], currency: str, zone: ZoneInfo) -> dict | str:
    """One order, or why it is left out."""
    one = rows[0]
    if one["sales-channel"].casefold() != c.market.domain:
        return "other_channel"                                                  # another store's, or sent from Amazon's warehouse for another shop
    at = _at(one["purchase-date"]).astimezone(zone)
    cancelled = one["order-status"].casefold() == "cancelled"
    lines = []
    for r in () if cancelled else rows:
        if r["item-status"].casefold() == "cancelled":
            continue
        price = money(r["item-price"])
        if price is None:
            return "no_price_yet"                                               # a pending order: Amazon gives its money later
        if r["currency"] != currency:
            return "other_currency"
        net = price - abs(money(r["item-promotion-discount"]) or 0) - ((money(r["item-tax"]) or 0) if c.market.tax_inside else 0)
        lines.append({"product_id": r["asin"], "variant_id": r["sku"], "quantity": int(money(r["quantity"]) or 0), "net": net})
    back = dict(back)
    for line in lines:
        line["net"] += back.pop(line["variant_id"], Decimal())
    if lines:
        lines[0]["net"] += sum(back.values(), Decimal())                        # a refund that names no line of the order is still the order's
    country = one["ship-country"].upper()
    return {"order_id": order_id, "created_at": at.isoformat(timespec="seconds"), "day": at.date().isoformat(), "hour": at.hour,
            "status": "cancelled" if cancelled or not lines else "counted", "currency": currency, "net_revenue": number(sum((x["net"] for x in lines), Decimal())), "utm": {},
            **({"country": country} if len(country) == 2 else {}),
            "lines": [{k: number(v) if k == "net" else v for k, v in x.items() if v != ""} for x in lines]}


# ---- fees

def fees(c: Client, _days: int) -> tuple[dict, list[dict]]:
    c.currency()
    start = (base.now() - FEES_BACK).isoformat(timespec="seconds")
    waiting = reports.ordered("fees", c.market.code)
    if waiting:                                                                 # go on with the one ordered: there is one a day
        start = next(iter(waiting)).split(" ")[1]
    data = reports.read(c, "fees", [(FEES, start, None)])[0]
    listed = reports.rows(data, {"asin", "your-price", "sales-price", "currency", "estimated-referral-fee-per-unit"}, FEES, c.market.code)
    at, seen, left = base.now().isoformat(timespec="seconds"), {}, Counter()
    here = {c.market.code, c.market.domain.upper(), *({"UK"} if c.market.code == "GB" else ())}
    for r in listed:
        if r.get("amazon-store") and r["amazon-store"].upper() not in here:
            left["other_store"] += 1
            continue
        price = money(_given(r["sales-price"])) or money(_given(r["your-price"]))
        referral = money(_given(r["estimated-referral-fee-per-unit"]))
        sending = money(_given(r.get("expected-fulfillment-fee-per-unit") or r.get("expected-domestic-fulfilment-fee-per-unit")))
        if not price or referral is None or sending is None or not ASIN.fullmatch(r["asin"]) or not CURRENCY.fullmatch(r["currency"]):
            left["fee_not_given"] += 1
            continue
        amount = lambda d: {"amount": number(d), "currency": r["currency"]}  # noqa: B023
        seen[r["asin"], price] = {"asin": r["asin"], "price": amount(price), "referral": amount(referral), "fulfilment": amount(sending), "read_at": at}
    return {"market": c.market.code, "fees": [seen[k] for k in sorted(seen)]}, _warnings(left_out=left)


def _given(text: str | None) -> str | None:
    return None if (text or "").strip() in ("", "--", "N/A") else text


# ---- search terms

def _words(file: str | None) -> set[str]:
    try:
        lines = Path(file).expanduser().read_text(encoding="utf-8-sig").splitlines() if file else []
    except (OSError, UnicodeDecodeError) as e:
        raise Refusal("words_unreadable", f"The file of search terms cannot be read: {type(e).__name__}", f"{CLI} pull terms --terms FILE --json") from None
    return {_word(line) for line in lines if line.strip()}


def _word(text: str) -> str:
    return text.strip().lower()


def _share(row: dict, key: str) -> float | None:
    """0 to 1, or None where Amazon gives none. Another scale is a refusal: what it would be as a fraction is a guess."""
    x = row.get(key)
    if x is not None and (isinstance(x, bool) or not isinstance(x, (int, float)) or not 0 <= x <= 1):
        raise Refusal("report_unknown", f"{key} {x!r} is not a share from 0 to 1", "Report it: Amazon changed this report")
    return x


def _kept_terms(path: Path, words: set[str], own: set[str]) -> dict:
    """The terms of the week that are in `words` or have a product of the store among their three."""
    out, seen, left, looked = [], set(), Counter(), False
    for (_, term), group in itertools.groupby(reports.items(path, TERM_ROWS), lambda r: (r.get("departmentName"), r.get("searchTerm"))):
        rows = list(group)
        if not looked and (gone := sorted(TERM_NEEDS - set(rows[0]))):          # the week's most searched term: it has them all
            raise Refusal("report_unknown", f"{TERMS} came without {', '.join(gone)}", "Report it: Amazon changed this report")
        looked = True
        if not term or not (_word(term) in words or own.intersection(r.get("clickedAsin") for r in rows)):
            continue
        if _word(term) in seen:
            left["term_twice"] += 1
            continue
        seen.add(_word(term))
        top = []
        for r in sorted(rows, key=lambda r: r.get("clickShareRank") or len(rows)):
            if not ASIN.fullmatch(str(r.get("clickedAsin"))) or len(top) == MOST_TOP:
                left["no_product_given"] += 1
                continue
            shares = {"click_share": _share(r, "clickShare"), "purchase_share": _share(r, "conversionShare")}
            top.append({"asin": r["clickedAsin"], **{k: v for k, v in shares.items() if v is not None}})
        rank = rows[0].get("searchFrequencyRank")
        out.append({"term": term, **({"rank": rank} if type(rank) is int and rank > 0 else {}), "top": top})
    return {"terms": out, "left": {**left, "word_not_listed": len(words - seen)}}


def terms(c: Client, file: str | None, held: dict | None) -> tuple[dict, list[dict]] | None:
    """The last whole week (Sunday to Saturday); None when what is `held` has it all."""
    words, code = _words(file), c.market.code
    listed = base.load(_path("catalog", code))
    if not listed:
        raise Refusal("catalog_not_read", "Which products are the store's is not known yet", f"{CLI} pull catalog --json")
    own = {r["value"] for p in listed["body"]["products"] for r in p["refs"] if r["kind"] == "asin"}
    ready = base.now().astimezone(ZoneInfo(c.market.timezone)).date() - WEEK_READY
    last = ready - timedelta(days=(ready.weekday() - 5) % 7)
    first = last - timedelta(days=6)
    if held and held["body"]["from"] == first.isoformat() and words <= set(held["words"]) and own <= set(held["own"]):
        return None
    got = reports.read(c, "terms", [(TERMS, f"{first}T00:00:00Z", f"{last}T23:59:59Z")], options={"reportPeriod": "WEEK"},
                       words=f" --terms {shlex.quote(file)}" if file else "",
                       take=lambda c, where: reports.large(c, where, lambda path: _kept_terms(path, words, own), TERMS))[0]
    body = {"market": code, "from": first.isoformat(), "to": last.isoformat(), "terms": got["terms"]}
    return {"body": body, "words": sorted(words), "own": sorted(own)}, _warnings(**got["left"])


# ---- keep and hand over

def _path(source: str, market: str):
    return base.data_dir() / f"{source}-{market}.json"


def pull(c: Client, source: str, days: int, words: str | None = None) -> dict:
    path = _path(source, c.market.code)
    held = base.load(path)
    warnings: list[dict] = []
    at = {"read_at": base.now().isoformat(timespec="seconds")}
    if source == "terms":
        if got := terms(c, words, held):
            doc, warnings = got
            base.save(path, {**at, **doc})
    elif not (source == "fees" and held and held["read_at"][:10] == base.now().date().isoformat()):      # Amazon makes the fee report once a day
        body, warnings = {"catalog": catalog, "orders": orders, "fees": fees}[source](c, days)
        base.save(path, {**at, "body": body})
    data = path.read_bytes()
    return {"source": source, "fetched": [{"path": str(path), "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}],
            **({"warnings": warnings} if warnings else {})}


def export(contract: str, market: str, out: str | None) -> dict:
    source = next(s for s, cid in SOURCES.items() if cid == contract)
    held = base.load(_path(source, market))
    if not held:
        raise Refusal("nothing_read", f"{source} of {market} was not read yet", f"{CLI} pull {source} --json")
    return {"files": [base.deliver(contract, held["body"], market.lower(), held["read_at"][:10], out)]}
