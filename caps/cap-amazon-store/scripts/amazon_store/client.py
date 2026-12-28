"""The Amazon Selling Partner API over HTTP: sign-in, the store, reads that retry. Nothing here changes the store.

With the three keys in the environment it signs in itself; without any of them it reads through the platform's connector (connector.py).
The keys come from the environment only and are never printed, written down or put into an error."""

from __future__ import annotations

import http.client
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import connector, markets
from .base import CLI, Refusal

SECRETS = ("AMAZONSTORE_CLIENT_ID", "AMAZONSTORE_CLIENT_SECRET", "AMAZONSTORE_REFRESH_TOKEN")
MARKET_ENV = "AMAZONSTORE_MARKET"
SIGN_IN = "https://api.amazon.com/auth/o2/token"
TRIES = 6                                     # a read: the first and five more
LONGEST_WAIT = 120.0
PIECE = 1 << 20


def send_http(method: str, url: str, headers: dict, body: bytes | None) -> tuple[int, dict, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers or {}), e.read()
    except http.client.HTTPException as e:        # an answer that breaks off
        raise OSError(type(e).__name__) from None


def download(url: str, path: Path) -> tuple[int, dict]:
    """A file too large for memory, to the disk: whole, or an OSError."""
    try:
        with urllib.request.urlopen(url, timeout=90) as r, path.open("wb") as f:
            while piece := r.read(PIECE):
                f.write(piece)
            length = r.headers.get("Content-Length")
            if length and f.tell() != int(length):
                raise OSError("the download broke off")
            return r.status, dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {})
    except http.client.HTTPException as e:
        raise OSError("the download broke off") from e


def _json(data: bytes):
    try:
        return json.loads(data)
    except ValueError:
        return None


def _why(status: int, data: bytes) -> str:
    """Amazon's own words for a refusal, short."""
    doc = _json(data)
    if isinstance(doc, dict) and isinstance(doc.get("errors"), list) and doc["errors"]:
        doc = doc["errors"][0]
    words = next((str(doc[k]) for k in ("error_description", "detail", "details", "message", "code") if doc.get(k)), "") if isinstance(doc, dict) else ""
    return f"HTTP {status}{f': {words[:300]}' if words else ''}"


class Client:
    def __init__(self, send=send_http, sleep=time.sleep, clock=time.monotonic, save=download):
        keys = [os.environ.get(e, "").strip() for e in SECRETS]
        missing = [e for e, v in zip((MARKET_ENV, *SECRETS), (os.environ.get(MARKET_ENV, "").strip(), *(keys if any(keys) else ())), strict=False) if not v]
        if missing:
            raise Refusal("not_connected", f"Not set: {', '.join(missing)}", f"{CLI} doctor --account --json")
        self.market = markets.of(os.environ[MARKET_ENV])
        self.base, self._send, self.sleep, self.clock, self._save = f"https://sellingpartnerapi-{self.market.region}.amazon.com", send, sleep, clock, save
        self._id, self._secret, self._refresh = keys
        self._connection = "" if any(keys) else connector.connection()
        self._token, self._until = "", 0.0

    def _tried(self, method: str, url: str, headers, body: bytes | None, send=None) -> tuple[int, dict, bytes]:
        """A read: again after 429, 5xx or a broken connection. `headers` is called each time, so that a token is fresh."""
        for n in range(TRIES):
            last = n == TRIES - 1
            try:
                status, got, data = (send or self._send)(method, url, headers(), body)
            except OSError as e:
                if last:
                    raise Refusal("amazon_unreachable", f"Amazon cannot be reached: {type(e).__name__}", f"{CLI} doctor --account --json") from None
                status, got, data = 0, {}, b""
            if status and status != 429 and status < 500 or last:
                return status, got, data
            after = {k.lower(): v for k, v in got.items()}.get("retry-after", "")
            self.sleep(min(float(after) if after.replace(".", "", 1).isdigit() else 2.0 * 2 ** n, LONGEST_WAIT))
        raise AssertionError("unreachable")

    def _headers(self) -> dict:
        if not self._token or self.clock() >= self._until:
            form = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": self._refresh, "client_id": self._id, "client_secret": self._secret})
            status, _, data = self._tried("POST", SIGN_IN, lambda: {"Content-Type": "application/x-www-form-urlencoded"}, form.encode())
            doc = _json(data)
            if status != 200 or not isinstance(doc, dict) or not doc.get("access_token"):
                raise Refusal("sign_in_failed", f"Amazon refused the sign-in: {_why(status, data)}", f"{CLI} doctor --account --json")
            self._token, self._until = doc["access_token"], self.clock() + max(int(doc.get("expires_in", 3600)) - 300, 60)
        return {"x-amz-access-token": self._token, "Content-Type": "application/json", "Accept": "application/json"}

    def ask(self, method: str, path: str, body: dict | None = None, **params) -> tuple[int, dict | list | None, str]:
        """(status, the answer, why not). It may send again: only for reads, and for ordering a report."""
        if self._connection:
            status, _, got = self._tried(method, path, dict, None, lambda *_: connector.send(self._connection, method, path, params, body))
        else:
            url = self.base + path + (f"?{urllib.parse.urlencode(params)}" if params else "")
            status, _, got = self._tried(method, url, self._headers, None if body is None else json.dumps(body).encode())
        return status, _json(got), _why(status, got)

    def read(self, path: str, **params) -> dict:
        status, doc, why = self.ask("GET", path, **params)
        if status != 200 or not isinstance(doc, dict):
            raise Refusal("amazon_refused", f"GET {path}: {why}", f"{CLI} doctor --account --json")
        return doc

    def fetch(self, url: str, path: Path | None = None) -> bytes:
        """A finished report, or with `path` that file filled with it: an address that carries its own signature, so no header of ours
        goes there."""
        status, _, data = self._tried("GET", url, dict, None, path and (lambda *_: (*self._save(url, path), b"")))
        if status != 200:
            raise Refusal("report_download_failed", f"A report could not be downloaded: HTTP {status}", "Run the same command again")
        return data

    def currency(self) -> str:
        """The store's currency; a refusal when the sign-in does not reach the store."""
        for p in self.read("/sellers/v1/marketplaceParticipations").get("payload") or []:
            if (p.get("marketplace") or {}).get("id") == self.market.id and (p.get("participation") or {}).get("isParticipating"):
                return p["marketplace"]["defaultCurrencyCode"]
        raise Refusal("unknown_store", f"The sign-in does not sell in {self.market.code}", f"{CLI} doctor --account --json")
