"""SellerSprite (third-party estimates about Amazon products and search terms), everything that knows this source: its MCP server
(Streamable HTTP, the one place that talks to it), `pull sellersprite`, and the reading of its kept answers for an export.

The key is held in memory, sent to the vendor's host only, and taken out of every text that came from the network.

From amazon-ppc-skill-pack@ec479bd:scripts/sellersprite.py, which worked with a client's account: the URL, the `secret-key` header, initialize →
notifications/initialized → tools/call, the session id header, an answer as JSON or as a one-event stream, and a refused key showing as a tool list
that holds only `secret_invalid`. An answer is `content[0].text`, a JSON text `{code, message, data}`; `data.items` is the rows, `null` when there are none.

`pull` (protocol 12.9) says how many calls it would take; with `--apply` and a `--cap` that covers them, it makes the calls, one file each. A call
already kept that day is not made again, so a run that stopped is taken up by the same command. Calls use up the account's plan (how SellerSprite
counts them is not known here), so the plan is told in calls, never in money. Which products and terms to read is the role's decision.
Arguments as amazon-ppc-skill-pack sent them.

Field names from amazon-ppc-skill-pack@ec479bd:scripts/ingest_sellersprite.py, checked against answers it kept (asin_competitor,
competitor_lookup, traffic_keyword, keyword_miner); keyword_order and keepa_info follow that mapping and no real answer was seen."""

from __future__ import annotations

import hashlib
import http.client
import json
import math
import os
import re
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone

from . import connector, store
from .base import BIN, Refusal, now
from .markets import ASIN, asins_of, market_of

NAME, SOURCE = "SellerSprite", "sellersprite"
UNREAD = "sellersprite-unread"          # answers in a format the pack does not read: kept so that nobody pays for them twice
FIRST_PULL = "pull sellersprite --tool asin_competitor --market {market} --asins <your products> --cap <calls> --apply"
HOST, URL = "mcp.sellersprite.com", "https://mcp.sellersprite.com/mcp"
KEY_ENV = "AMAZON_MARKET_SELLERSPRITE_KEY"
PROTOCOL_VERSION = "2025-03-26"
BAD_KEY_TOOL = "secret_invalid"
MAX_BYTES = 30_000_000
MAX_PAGES = 20                          # of the tool list


class ToolFailed(Refusal):
    """The vendor answered one call with an error: the other calls can still be made."""


class Unreadable(Refusal):
    """The vendor answered, and the call may be counted, in a format this pack does not read. `text` is that answer without the key."""

    def __init__(self, what: str, text: str):
        super().__init__("vendor_unreadable", f"SellerSprite's answer to {what} is not in the format this pack reads")
        self.text = text


def key() -> str:
    k = os.environ.get(KEY_ENV, "").strip()
    if not k:
        raise Refusal("no_key", f"{KEY_ENV} is not set, and this host has no OpenMax connector to read through",
                      ["Ask the operator to install the openmax component on this host, or to set the key there with python3 scripts/host.py connections; never ask for a key in chat"], env=[KEY_ENV])
    if not all("!" <= c <= "~" for c in k):
        raise Refusal("bad_key", f"{KEY_ENV} holds a space, a line break or a character no key has: copy the key again", ["python3 scripts/host.py connections"], env=[KEY_ENV])
    return k


def _events(text: str) -> list:
    """The JSON documents of an event stream; one event may have its data on several lines."""
    blocks = re.split(r"\n\n+", text.replace("\r\n", "\n").replace("\r", "\n"))
    datas = ["\n".join(line[5:].removeprefix(" ") for line in b.split("\n") if line.startswith("data:")) for b in blocks]
    return [json.loads(d) for d in datas if d.strip()]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):          # the key never follows a redirect
        return None


def network_transport(method: str, url: str, body: bytes, headers: dict) -> tuple[int, dict, bytes]:
    if not url.startswith(f"https://{HOST}/"):
        raise Refusal("vendor_refused", "A request to another host was not sent")
    try:
        with urllib.request.build_opener(_NoRedirect).open(urllib.request.Request(url, data=body, method=method, headers=headers), timeout=120) as r:  # noqa: S310 (checked above)
            return r.status, dict(r.headers.items()), r.read(MAX_BYTES)
    except urllib.error.HTTPError as e:
        try:
            return e.code, dict(e.headers.items()), e.read(65536)
        except (OSError, http.client.HTTPException):
            return e.code, {}, b""


class Session:
    """One connection: opened once, its tools listed once, then one call after another."""

    def __init__(self, secret: str, transport=None):
        self.secret, self.transport, self.n, self.sid = secret, transport or network_transport, 0, None
        self.last = ""
        self._rpc("initialize", {"protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": {"name": BIN, "version": "1"}})
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.tools, cursor = {}, None
        for _ in range(MAX_PAGES):
            page = self._rpc("tools/list", {"cursor": cursor} if cursor else {})
            listed, cursor = page.get("tools"), page.get("nextCursor")
            self.tools.update({t["name"]: t for t in listed if isinstance(t, dict) and isinstance(t.get("name"), str)} if isinstance(listed, list) else {})
            if not cursor:
                break
        if set(self.tools) == {BAD_KEY_TOOL}:
            raise Refusal("vendor_refused", f"SellerSprite refused the key in {KEY_ENV}: it is wrong or has run out", env=[KEY_ENV])

    def clean(self, text) -> str:
        return " ".join(str(text).replace(self.secret, "***").split())[:200]

    def _post(self, message: dict) -> tuple[dict, bytes]:
        head = {"secret-key": self.secret, "Content-Type": "application/json", "Accept": "application/json, text/event-stream", "User-Agent": BIN,
                **({"Mcp-Session-Id": self.sid} if self.sid else {})}
        try:
            status, got, data = self.transport("POST", URL, json.dumps(message).encode(), head)
        except (OSError, http.client.HTTPException) as e:
            raise Refusal("vendor_unreachable", f"SellerSprite could not be reached or its answer was cut off ({type(e).__name__})", ["Run the same command again: an answer that was kept is not read again; the call that was cut off is, and may be counted twice"]) from None
        if status >= 300:
            raise Refusal("vendor_refused", f"SellerSprite answered HTTP {status}: {self.clean(data.decode('utf-8', 'replace'))}", status=status)
        got = {k.lower(): v for k, v in got.items()}
        self.sid = got.get("mcp-session-id") or self.sid
        return got, data

    def _rpc(self, method: str, params: dict) -> dict:
        self.n += 1
        head, data = self._post({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        self.last = data.decode("utf-8", "replace").replace(self.secret, "***")
        try:
            text = data.decode("utf-8")
            if "text/event-stream" in str(head.get("content-type")).lower():
                msg = next(e for e in _events(text) if isinstance(e, dict) and str(e.get("id")) == str(self.n))
            else:
                msg = json.loads(text)
            if "error" in msg:
                raise ToolFailed("vendor_failed", f"SellerSprite refused {method}: {self.clean((msg['error'] or {}).get('message', msg['error']))}")
            if not isinstance(msg["result"], dict):
                raise TypeError
            return msg["result"]
        except (ValueError, StopIteration, KeyError, TypeError, AttributeError):
            raise Unreadable(method, self.last) from None

    def arguments(self, tool: str, asked: dict) -> dict:
        """What the call sends: `asked`, put under `request` where the tool's own schema says so. A tool or an argument the vendor no longer has is
        refused here, before the call uses up any quota."""
        if tool not in self.tools:
            raise Refusal("vendor_changed", f"SellerSprite has no tool {tool} for this key", tool=tool)
        root = self.tools[tool].get("inputSchema")

        def props(s) -> tuple[dict, list]:
            ref = s.get("$ref") if isinstance(s, dict) else None
            if isinstance(ref, str) and ref.startswith("#/"):
                s = root
                for part in ref[2:].split("/"):
                    s = s.get(part) if isinstance(s, dict) else None
            names = s.get("properties") if isinstance(s, dict) else None
            if not isinstance(names, dict) or not names:           # nothing to hold the arguments against: the call is not made on a guess
                raise Refusal("vendor_changed", f"What SellerSprite's {tool} takes cannot be read from its schema", tool=tool)
            return names, s["required"] if isinstance(s.get("required"), list) else []
        names, needs = props(root)
        wrapped = "request" in names
        if wrapped:
            names, needs = props(names["request"])
        odd, missing = [a for a in asked if a not in names], [a for a in needs if a not in asked]
        if odd or missing:
            raise Refusal("vendor_changed", f"SellerSprite's {tool} takes other arguments than this pack sends" + (f"; unknown: {', '.join(odd)}" if odd else "") + (f"; needed: {', '.join(missing)}" if missing else ""), tool=tool)
        return {"request": asked} if wrapped else asked

    def call(self, tool: str, arguments: dict) -> list[dict]:
        """The rows of one call; [] when the vendor has none."""
        got = self._rpc("tools/call", {"name": tool, "arguments": arguments})
        content = got.get("content")
        texts = [c["text"] for c in content if isinstance(c, dict) and c.get("type") == "text" and isinstance(c.get("text"), str)] if isinstance(content, list) else []
        if got.get("isError"):
            raise ToolFailed("vendor_failed", f"SellerSprite's {tool} failed: {self.clean(' '.join(texts) or 'no reason given')}")
        try:
            doc = json.loads(texts[0])
            doc["data"]
        except (IndexError, ValueError, KeyError, TypeError):
            raise ToolFailed("vendor_failed", f"SellerSprite's {tool} gave no data: {self.clean(' '.join(texts) or 'an empty answer')}") from None
        return rows_of(tool, doc, self.last, self.clean)


def rows_of(tool: str, doc: dict, text: str, clean=lambda x: " ".join(str(x).split())[:200]) -> list[dict]:
    """The rows of the vendor's {code, message, data}; [] when it has none. `text`: the whole answer, kept when it is not readable."""
    data, code = doc.get("data"), str(doc.get("code")).upper()
    if code != "OK" and (data is None or "code" in doc):        # an error with an empty list beside it is still an error
        raise ToolFailed("vendor_failed", f"SellerSprite's {tool} gave no data: {clean(doc.get('message') or doc.get('code'))}")
    if data is None:
        return []
    rows = (data["items"] or []) if isinstance(data, dict) and "items" in data else [data] if isinstance(data, dict) else data
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise Unreadable(tool, text)
    return rows


#: our tool -> the platform's action
ACTIONS = {"asin_competitor": "asin_competitor", "competitor_lookup": "competitor_lookup", "traffic_keyword": "keyword_reverse_lookup",
           "keyword_miner": "keyword_miner", "keyword_order": "keyword_order", "keepa_info": "keepa_info"}


def _millis(day: str) -> int:
    return int(datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()) * 1000


class Connected:
    """The same as `Session`, through the platform's connector. That door is the vendor's REST API: some arguments have other names there."""

    def __init__(self):
        self.connection = connector.connection()

    def arguments(self, tool: str, asked: dict) -> dict:
        if tool == "keyword_miner":                     # the first term again: this door does not go without `keyword`
            return {"keyword": asked["keywordList"][0], **asked}
        if tool == "keyword_order":
            return {**asked, "size": 50}                # the only size it takes
        if tool == "keepa_info":
            rest = {k: v for k, v in asked.items() if k not in ("startDate", "endDate")}
            return {**rest, "startTimestamp": _millis(asked["startDate"]), "endTimestamp": _millis(asked["endDate"]) + 86_400_000}
        return asked

    def call(self, tool: str, arguments: dict) -> list[dict]:
        status, text = connector.invoke(self.connection, f"sellersprite/{ACTIONS[tool]}", arguments)
        said = " ".join(text.split())[:200]
        if status == 429 or status >= 500 or 300 <= status < 400:
            raise Refusal("vendor_refused", f"SellerSprite answered HTTP {status}: {said}", status=status)
        if status >= 400:
            raise ToolFailed("vendor_failed", f"SellerSprite's {tool} failed with HTTP {status}: {said}")
        try:
            doc = json.loads(text)
        except ValueError:
            doc = None
        if not isinstance(doc, dict) or not {"data", "code"} & set(doc):
            raise Unreadable(tool, text)
        return rows_of(tool, doc, text)


def connect(transport=None):
    """The key goes first; without one, the platform's connector; with neither, a refusal that says whom to ask."""
    if transport:
        return Session("-", transport)
    if os.environ.get(KEY_ENV, "").strip() or not connector.there():
        return Session(key())
    return Connected()


# ---- pull sellersprite ----

MONTH = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])$")
BATCH = 40                              # the most the old pack asked in one call
HISTORY_DAYS = 10
NAMED = "named"                         # the "tool" of a kept note that asks nothing: which products were read as rivals of one of ours

# tool -> what one call takes
TOOLS = {
    "asin_competitor": "asin",          # our product: who competes with it
    "competitor_lookup": "asins",       # products: brand, price, ratings, estimated sales
    "traffic_keyword": "term",          # a term, for one product of ours: who is on its first page
    "keyword_miner": "terms",           # terms: searches a month, suggested bid
    "keyword_order": "asin",            # a competitor: the terms it takes orders on
    "keepa_info": "asin",               # a competitor: its price, rank and offers day by day
}


def _calls(tool: str, market: str, asins: list[str], terms: list[str], month: str, days: int, day: str) -> list[dict]:
    base = {"marketplace": {"GB": "UK"}.get(market, market)}
    if tool == "asin_competitor":
        return [{"label": a, "args": {**base, "asin": a, "size": 20}} for a in asins]
    if tool == "competitor_lookup":
        return [{"label": f"{len(b)} products from {b[0]}", "args": {**base, "asins": b, "variation": "N", "size": BATCH}} for b in _batches(asins)]
    if tool == "traffic_keyword":
        return [{"label": t, "args": {**base, "asin": asins[0], "keyword": t, "includeTop10AsinData": True, "size": 25, "page": 1, "order": {"field": "searches", "desc": True}}} for t in terms]
    if tool == "keyword_miner":
        return [{"label": f"{len(b)} terms from {b[0]!r}", "args": {**base, "keywordList": b, "size": 50, "page": 1}} for b in _batches(terms)]
    if tool == "keyword_order":
        return [{"label": a, "args": {**base, "asins": [a], "date": month.replace("-", ""), "reverseType": "M"}} for a in asins]
    first = (date.fromisoformat(day) - timedelta(days=days)).isoformat()
    return [{"label": a, "args": {**base, "asin": a, "startDate": first, "endDate": day, "dailyLatest": True}} for a in asins]


def _batches(items: list[str]) -> list[list[str]]:
    return [items[i:i + BATCH] for i in range(0, len(items), BATCH)]


def pull(tool: str, market: str, asins: str | None, terms_text: str | None, month: str | None, days: int | None, day: str, apply: bool, cap: int | None, transport=None, ours: str | None = None) -> dict:
    if tool not in TOOLS:
        raise Refusal("bad_tool", f"{tool!r} is not one of {', '.join(TOOLS)}", tool=tool)
    market, ids = market_of(market), asins_of(asins)
    terms = list(dict.fromkeys(" ".join(t.split()).lower() for t in (terms_text or "").splitlines() if t.strip()))
    takes = TOOLS[tool]
    fits = {"asin": ids and not terms, "asins": ids and not terms, "terms": terms and not ids, "term": terms and len(ids) == 1}[takes]
    if not fits:
        raise Refusal("bad_input", f"{tool} takes " + {"asin": "--asins", "asins": "--asins", "terms": "--keywords-file", "term": "--keywords-file and --asins with the one product of yours the terms are for"}[takes]
                      + ("" if takes == "term" else ", and not the other"), [f"{BIN} pull sellersprite --help"], tool=tool)
    if (month and tool != "keyword_order") or (days is not None and tool != "keepa_info"):
        raise Refusal("usage", "--month goes with keyword_order and --days with keepa_info", [f"{BIN} pull sellersprite --help"])
    if month and not MONTH.match(month) or (days is not None and not 1 <= days <= 365):
        raise Refusal("usage", "--month is YYYY-MM and --days 1 to 365", [f"{BIN} pull sellersprite --help"])
    mine = asins_of(ours)
    if ours is not None and (tool != "competitor_lookup" or len(mine) != 1):
        raise Refusal("usage", "--for goes with competitor_lookup and takes one product of yours", [f"{BIN} pull sellersprite --help"])
    rivals = sorted(set(ids) - set(mine))
    month = month or (date.fromisoformat(day).replace(day=1) - timedelta(days=1)).isoformat()[:7]
    asked = len(terms) if takes == "terms" else len(ids)
    if takes in ("terms", "asins"):          # a batch asks only for what no batch of the day asked for
        name = "keywordList" if takes == "terms" else "asins"
        had = {x for d in store.docs(SOURCE, day) if (d["day"], d["tool"], d["market"]) == (day, tool, market) for x in d["args"][name]}
        ids, terms = [a for a in ids if a not in had], [t for t in terms if t not in had]
    old = asked - (len(terms) if takes == "terms" else len(ids)) if takes in ("terms", "asins") else 0
    calls = _calls(tool, market, ids, terms, month, HISTORY_DAYS if days is None else days, day)
    for c in calls:
        digest = hashlib.sha256(json.dumps([tool, c["args"]], sort_keys=True).encode()).hexdigest()[:16]
        c["name"] = f"{day}-{tool}-{digest}.json"
        c["kept"] = store.path_of(SOURCE, c["name"]).is_file()
        c["unread"] = store.path_of(UNREAD, c["name"]).is_file()
    new = sum(not c["kept"] and not c["unread"] for c in calls)
    if apply and new:
        if cap is None:
            raise Refusal("no_paid_cap", "Calls use up the account's plan: say with --cap how many this run may make", [f"{BIN} pull sellersprite … --cap {new} --apply"])
        if new > cap:
            raise Refusal("over_cap", f"This run would make {new} calls and the cap is {cap}: read less, or a person raises the cap", asked=new, cap=cap)
    if apply and mine:                      # kept before the reads, and also when all of them were read today: an export leaves out what has no answer
        note = {"asin": mine[0], "asins": rivals}
        name = f"{day}-{NAMED}-{hashlib.sha256(json.dumps([market, note], sort_keys=True).encode()).hexdigest()[:16]}.json"
        if not store.path_of(SOURCE, name).is_file():
            store.save(SOURCE, name, {"source": "sellersprite", "tool": NAMED, "market": market, "args": note, "day": day, "read_at": now().isoformat(timespec="seconds"), "rows": []})
    rows, fetched, failed, stop, session = [], [], [], None, None
    if old:
        rows.append({"source": "sellersprite", "query": f"{tool} {old} {'terms' if takes == 'terms' else 'products'}", "requested": 0, "state": "skipped", "why": "already_pulled_today"})
    for c in calls:
        row = {"source": "sellersprite", "query": f"{tool} {c['label']}", "requested": 1}
        if c["kept"]:
            rows.append({**row, "requested": 0, "state": "skipped", "why": "already_pulled_today"})
            continue
        if c["unread"]:
            rows.append({**row, "requested": 0, "state": "failed", "why": "answer_unreadable"})
            continue
        if not apply:
            rows.append({**row, "state": "planned"})
            continue
        if stop:
            rows.append({**row, "state": "not_pulled", "why": stop.code})
            continue
        try:
            session = session or connect(transport)
            got = session.call(tool, session.arguments(tool, c["args"]))
        except ToolFailed as e:                        # this one only: an unknown product does not hold up the others
            failed.append(e)
            rows.append({**row, "state": "failed", "why": e.code})
            continue
        except Refusal as e:
            stop = e
            if isinstance(e, Unreadable) and session:     # it may be counted: kept for the maintainer, and not asked again that day
                kept = store.save(UNREAD, c["name"], {"source": "sellersprite", "tool": tool, "market": market, "args": c["args"], "day": day,
                                                                         "read_at": now().isoformat(timespec="seconds"), "text": e.text})
                stop.params["kept"] = kept["path"]
            rows.append({**row, "state": "not_pulled", "why": e.code})
            continue
        fetched.append(store.save(SOURCE, c["name"], {"source": "sellersprite", "tool": tool, "market": market, "args": c["args"], "day": day,
                                                                 "read_at": now().isoformat(timespec="seconds"), "rows": got}))
        rows.append({**row, "state": "saved", "returned": len(got)})
    if failed and not stop and len(failed) == new:
        stop = failed[0]
    if stop:
        stop.params.update({"fetched": [f["path"] for f in fetched], "left": sum(r["state"] in ("not_pulled", "failed") for r in rows)})
        raise stop
    return {"source": "sellersprite", "fetched": fetched, "applied": apply, "plans": rows, "requested": new, "cap": cap, "as_of": day,
            **({"warnings": [{"code": e.code, "params": {"error": e.error}} for e in failed]} if failed else {})}


# ---- reading the kept answers ----

ORDERS, KINDS = ("E", "S", "L"), ("E", "S", "L", "I")                 # keyword_order's conversionType: quality, steady, leaking; I is seen and not bought

PRODUCT = ("asin", "parent", "brand", "title", "price", "rating", "ratings", "units")
FIELDS = {"asin_competitor": PRODUCT, "competitor_lookup": PRODUCT, "traffic_keyword": ("keyword", "searches", "bid", "gkDatas"), "keyword_miner": ("keyword", "month", "searches", "bid"),
          "keyword_order": ("keyword", "searches", "conversionType"), "keepa_info": ("buyBox", "bsr", "sellers")}
TOP = 1e12                               # no price, count or rank is above it


def _text(x) -> str | None:
    return " ".join(x.split()) or None if isinstance(x, str) else None


def _num(x, low=0, high=TOP):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and low <= x <= high else None


def _whole(x, low=0) -> int | None:
    n = _num(x, low)
    return int(n) if n is not None and n == int(n) else None


def _asin(x) -> str | None:
    return x if isinstance(x, str) and ASIN.match(x) else None


def _day(t) -> str | None:
    """A UTC day from epoch milliseconds or seconds, or from an ISO text; none before 2000, which only another unit of time gives."""
    try:
        if isinstance(t, str):
            got = date.fromisoformat(t[:10])
        elif _num(t, 1, 1e14) is None:
            return None
        else:
            got = datetime.fromtimestamp(t / 1000 if t > 1e11 else t, timezone.utc).date()
    except (OverflowError, OSError, ValueError):
        return None
    return got.isoformat() if got.year >= 2000 else None


def _some(**fields) -> dict:
    return {k: v for k, v in fields.items() if v is not None}


def _history(doc: dict) -> tuple[dict[str, dict], bool]:
    """(day -> what is known of it, whether every series could be read). A series is a list of {timePoint, value}."""
    out: dict[str, dict] = {}
    whole = True
    for row in doc["rows"]:
        for name, key in (("buyBox", "price"), ("bsr", "rank"), ("sellers", "offers")):
            points = row.get(name) or []
            read = 0
            for p in points if isinstance(points, list) else []:
                day = _day(p.get("timePoint")) if isinstance(p, dict) else _day(p[0]) if isinstance(p, list) and len(p) == 2 else None
                if day:
                    read += 1
                    value = p.get("value") if isinstance(p, dict) else p[1]
                    value = _num(value) or None if key == "price" else _whole(value, 1 if key == "rank" else 0)
                    if value is not None:
                        out.setdefault(day, {})[key] = value
            whole = whole and (read > 0 or not points)
    return out, whole


def _product(row: dict, day: str) -> dict:
    return _some(parent=_asin(row.get("parent")), brand=_text(row.get("brand")), title=_text(row.get("title")), read_on=day, price=_num(row.get("price")),
                 rating=_num(row.get("rating"), 0, 5), ratings=_whole(row.get("ratings")), units_month=_whole(row.get("units")))


def read(docs: list[dict], only: list[str]) -> dict:
    """What the kept answers of one market (oldest first: the newest wins) say, in the words asins.py exports; prices and bids are bare
    numbers there. `only`: the products of ours that were named (none: every one asked about).

    ours      the products of ours that were asked about
    listed    (product of ours, asin, day): the source lists the asin as competing with it
    named     (product of ours, asin, day): the asin was read as its rival because the caller said so
    pages     (product of ours, term, day, asins in order): a term's first page of unpaid results
    terms     (term, day, read_at, searches, month, bid), in the order they are weighed; every term in `pages` is here too
    facts     (asin, what is said of it), a later one replacing an earlier one
    converts  asin -> the terms it takes orders on
    days      (asin, {day: price, rank, offers})
    warnings  what could not be read"""
    of = {t: [d for d in docs if d["tool"] == t] for t in (*TOOLS, NAMED)}
    ours = {d["args"]["asin"] for d in of["asin_competitor"] + of["traffic_keyword"] + of[NAMED]}
    ours |= set(only) & {a for d in of["competitor_lookup"] for a in d["args"]["asins"]}          # looked up, it is ours only when the caller says so
    wanted = set(only) or ours
    listed, pages, terms, facts, converts, days, warnings = [], [], [], [], {}, [], []

    for d in (d for d in of["traffic_keyword"] if d["args"]["asin"] in wanted):
        for r in d["rows"]:
            word = _text(r.get("keyword"))
            if not word:                                                # the vendor's way to say it has nothing
                continue
            word = word.lower()
            page = r.get("gkDatas")
            shown = [g for g in (page if isinstance(page, list) else []) if isinstance(g, dict) and _asin(g.get("asin")) and g.get("rankPage") in (None, 1)]
            shown.sort(key=lambda g: _num(g.get("position")) or math.inf)          # the vendor does not always give them in order
            terms.append((word, d["day"], d["read_at"], _whole(r.get("searches")), None, _num(r.get("bid"))))
            if shown:
                seen = _day(r.get("updatedTime")) or d["day"]
                pages.append((d["args"]["asin"], word, seen, list(dict.fromkeys(g["asin"] for g in shown))))
                for g in shown:
                    facts.append((g["asin"], _some(brand=_text(g.get("asinBrand")), title=_text(g.get("asinTitle")), read_on=seen, price=_num(g.get("asinPrice")),
                                                   rating=_num(g.get("asinRating"), 0, 5), ratings=_whole(g.get("asinReviews")))))
    for our, d in {d["args"]["asin"]: d for d in of["asin_competitor"]}.items():          # the newest answer about each
        listed.extend((our, r["asin"], d["day"]) for r in d["rows"] if _asin(r.get("asin")))
    looked = {(d["day"], r["asin"]) for d in of["competitor_lookup"] for r in d["rows"] if _asin(r.get("asin"))}
    last: dict[str, dict[str, set]] = {}                                # product of ours -> day -> its rivals that were read that day
    for d in of[NAMED]:
        if got := {a for a in d["args"]["asins"] if (d["day"], a) in looked}:
            last.setdefault(d["args"]["asin"], {}).setdefault(d["day"], set()).update(got)
    named = [(our, a, max(by)) for our, by in last.items() for a in sorted(by[max(by)])]
    for d in sorted(of["asin_competitor"] + of["competitor_lookup"], key=lambda d: (d["day"], d["read_at"])):
        for r in d["rows"]:
            if _asin(r.get("asin")):                                    # a product's own answer says more than a results page: it wins
                facts.append((r["asin"], _product(r, d["day"])))

    for d in of["keyword_order"]:
        asin, when = d["args"]["asins"][0], d["args"]["date"]
        rows = [r for r in d["rows"] if _text(r.get("keyword"))]
        if not d["rows"] or any(r.get("conversionType") in KINDS for r in rows):          # else it is not known, which is not "none"
            converts[asin] = sorted({_text(r["keyword"]).lower() for r in rows if r.get("conversionType") in ORDERS})
        for r in rows:
            if _whole(r.get("searches")) is not None:
                terms.append((_text(r["keyword"]).lower(), d["day"], d["read_at"], _whole(r["searches"]), f"{when[:4]}-{when[4:]}", None))
    for d in of["keyword_miner"]:
        for r in d["rows"]:
            if not _text(r.get("keyword")):
                continue
            when = re.match(r"^(\d{4})\D?(0[1-9]|1[0-2])$", str(r.get("month")))
            terms.append((_text(r["keyword"]).lower(), d["day"], d["read_at"], _whole(r.get("searches")), "-".join(when.groups()) if when else None, _num(r.get("bid"))))

    for d in of["keepa_info"]:
        got, whole = _history(d)
        if not whole:
            warnings.append({"code": "history_unreadable", "params": {"asin": d["args"]["asin"], "day": d["day"]}})
        days.append((d["args"]["asin"], got))

    for d in docs:
        gone = [f for f in FIELDS.get(d["tool"], ()) if d["rows"] and not any(f in r for r in d["rows"])]
        if gone:                                                        # renamed or dropped by the vendor: not the same as a value it does not have
            warnings.append({"code": "fields_missing", "params": {"tool": d["tool"], "day": d["day"], "fields": gone}})
    return {"ours": ours, "listed": listed, "named": named, "pages": pages, "terms": terms, "facts": facts, "converts": converts, "days": days, "warnings": warnings}
