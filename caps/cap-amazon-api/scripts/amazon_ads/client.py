"""The Amazon Ads API over HTTP: sign-in, the profile, reads that retry.
There is no write here: this pack only reads.

The connection comes from the environment only and is never printed, written down or put into an error."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from http.client import HTTPException

from . import connector
from .base import CLI, Refusal

KEYS = ("AMAZONAPI_CLIENT_ID", "AMAZONAPI_CLIENT_SECRET", "AMAZONAPI_REFRESH_TOKEN")      # all three: straight to Amazon; none: the platform's connector
PROFILE_ENV, REGION_ENV = "AMAZONAPI_PROFILE", "AMAZONAPI_REGION"
ENDPOINTS = {"na": "https://advertising-api.amazon.com", "eu": "https://advertising-api-eu.amazon.com", "fe": "https://advertising-api-fe.amazon.com"}
SIGN_IN = "https://api.amazon.com/auth/o2/token"
TRIES = 6                                     # a read: the first and five more
LONGEST_WAIT = 120.0


def http(method: str, url: str, headers: dict, body: bytes | None) -> tuple[int, dict, bytes]:
    """Also an answer that breaks off is an OSError: no answer."""
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers or {}), e.read()
    except HTTPException as e:
        raise OSError(type(e).__name__) from None


def _json(data: bytes):
    try:
        return json.loads(data)
    except ValueError:
        return None


def _why(status: int, data: bytes) -> str:
    """Amazon's own words for a refusal, short."""
    doc = _json(data)
    words = next((str(doc[k]) for k in ("error_description", "detail", "details", "message", "code") if doc.get(k)), "") if isinstance(doc, dict) else ""
    return f"HTTP {status}{f': {words[:300]}' if words else ''}"


class Client:
    def __init__(self, send=http, sleep=time.sleep, clock=time.monotonic):
        keys = [os.environ.get(e, "").strip() for e in KEYS]
        self._profile = os.environ.get(PROFILE_ENV, "").strip()
        missing = [e for e, v in zip(KEYS, keys, strict=True) if not v and any(keys)] + ([] if self._profile else [PROFILE_ENV])
        if missing:
            raise Refusal("not_connected", f"Not set: {', '.join(missing)}", f"Ask the client or the operator for it, set it, then {CLI} doctor --account --json")
        region = os.environ.get(REGION_ENV, "").strip().lower() or "na"
        if region not in ENDPOINTS:
            raise Refusal("unknown_region", f"{REGION_ENV} is one of {', '.join(ENDPOINTS)}", f"{CLI} doctor --account --json")
        self.base, self._send, self.sleep, self.clock = ENDPOINTS[region], send, sleep, clock
        self._id, self._secret, self._refresh = keys
        self._token, self._until = "", 0.0
        self._door = None if any(keys) else connector.Door(self._profile)

    def _tried(self, method: str, url: str, headers, body: bytes | None) -> tuple[int, dict, bytes]:
        """`headers` is called each time, so that a token is fresh."""
        return self._again(lambda: self._send(method, url, headers(), body))

    def _again(self, once, tries: int = TRIES) -> tuple[int, dict, bytes]:
        """A read: again after 429, 5xx or a broken connection."""
        for n in range(tries):
            last = n == tries - 1
            try:
                status, got, data = once()
            except OSError as e:
                if last:
                    raise Refusal("amazon_unreachable", f"Amazon cannot be reached: {type(e).__name__}", f"{CLI} doctor --account --json") from None
                status, got, data = 0, {}, b""
            if status and status != 429 and status < 500 or last:
                return status, got, data
            after = {k.lower(): v for k, v in got.items()}.get("retry-after", "")
            self.sleep(min(float(after) if after.replace(".", "", 1).isdigit() else 2.0 * 2 ** n, LONGEST_WAIT))
        raise AssertionError("unreachable")

    def sign_in(self) -> None:
        """A token good for the next minutes."""
        if not self._token or self.clock() >= self._until:
            form = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": self._refresh, "client_id": self._id, "client_secret": self._secret})
            status, _, data = self._tried("POST", SIGN_IN, lambda: {"Content-Type": "application/x-www-form-urlencoded"}, form.encode())
            doc = _json(data)
            if status != 200 or not isinstance(doc, dict) or not doc.get("access_token"):
                raise Refusal("sign_in_failed", f"Amazon refused the sign-in: {_why(status, data)}", f"{CLI} doctor --account --json")
            self._token, self._until = doc["access_token"], self.clock() + max(int(doc.get("expires_in", 3600)) - 300, 60)

    def _headers(self, media: str) -> dict:
        self.sign_in()
        return {"Authorization": f"Bearer {self._token}", "Amazon-Advertising-API-ClientId": self._id, "Amazon-Advertising-API-Scope": self._profile,
                "Content-Type": media, "Accept": media}

    def ask(self, method: str, path: str, body: dict | None = None, media: str = "application/json") -> tuple[int, dict | list | None, str]:
        """(status, the answer, why not)."""
        if self._door:
            status, _, got = self._again(lambda: self._door.send(method, path, body))
            return status, _json(got), _why(status, got)
        data = None if body is None else json.dumps(body).encode()
        status, _, got = self._tried(method, self.base + path, lambda: self._headers(media), data)
        return status, _json(got), _why(status, got)

    def read(self, method: str, path: str, body: dict | None = None, media: str = "application/json"):
        status, doc, why = self.ask(method, path, body, media)
        if status != 200 or doc is None:
            raise Refusal("amazon_refused", f"{method} {path}: {why}", f"{CLI} doctor --account --json")
        return doc

    def fetch(self, url: str) -> bytes:
        """A finished report: an address that carries its own signature, so no header of ours goes there."""
        status, _, data = self._tried("GET", url, dict, None)
        if status != 200:
            raise Refusal("report_download_failed", f"A report could not be downloaded: HTTP {status}", f"{CLI} pull account --json")
        return data

    def pages(self, path: str, key: str, media: str, **body) -> list[dict]:
        """Every page of one /list."""
        out, token, seen = [], None, set()
        while True:
            doc = self.read("POST", path, {**body, "maxResults": 100, **({"nextToken": token} if token else {})}, media)
            if not isinstance(doc, dict) or not isinstance(doc.get(key), list):
                raise Refusal("amazon_answer_unknown", f"POST {path} answered without `{key}`", f"{CLI} doctor --account --json")
            out += doc[key]
            following = doc.get("nextToken")
            if not following:
                return out
            if following in seen:
                raise Refusal("amazon_answer_unknown", f"POST {path} gives the same page again", f"{CLI} doctor --account --json")
            seen.add(following)
            token = following

    def profile(self) -> dict:
        """The profile every call is made for: {market, currency, timezone}."""
        doc = self.read("GET", "/v2/profiles")
        mine = next((p for p in doc if str(p.get("profileId")) == self._profile), None) if isinstance(doc, list) else None
        if not mine:
            raise Refusal("unknown_profile", "The sign-in does not reach the profile that is set (is the region right?)", f"{CLI} doctor --account --json")
        return {"market": mine["countryCode"], "currency": mine["currencyCode"], "timezone": mine["timezone"]}
