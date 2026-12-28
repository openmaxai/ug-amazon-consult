"""The second way to SellerSprite: the OpenMax platform's connector, for a host without a key. The platform holds the key and sends the request;
this pack gets no key and reads none of the platform's settings. It calls the `conn.js` of the host's openmax component.

An answer whose shape is not known is a refusal, never `nothing there`."""

from __future__ import annotations

import json
import os
import shutil
import subprocess

from .base import BIN, Refusal

APP_ENV, APP = "AMAZON_MARKET_SELLERSPRITE_APP", "sellersprite"
JS_ENV, JS = "OPENMAX_CONN_JS", "~/zylos/.claude/skills/openmax/src/cli/conn.js"
TIMEOUT_S = 150
AGAIN = [f"{BIN} doctor --json"]


def app() -> str:
    return os.environ.get(APP_ENV, "").strip() or APP


def _node() -> tuple[str | None, str]:
    return shutil.which("node"), os.path.expanduser(os.environ.get(JS_ENV) or JS)


def there() -> bool:
    """Whether this host has the platform's connector at all; it does not say that a connection is authorized."""
    node, js = _node()
    return bool(node) and os.path.isfile(js)


def _result(text: str) -> dict:
    """What the command printed: lines of a log, then the result."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        if line.startswith("{"):
            try:
                got = json.loads("\n".join(lines[i:]))
            except ValueError:
                continue
            if isinstance(got, dict):
                return got
    raise Refusal("connector_error", "The platform's answer cannot be read", AGAIN)


def authorize(why: str, code: str) -> Refusal:
    return Refusal(code, why, [f"Ask the client or the operator to connect {app()} on the platform and authorize this agent for it; the key is filled in there, never in chat"], app=app())


def _failure(stderr: str) -> Refusal:
    try:
        said = json.loads(stderr.strip().split("\n")[-1])
        status, code, why = said.get("status"), said.get("code"), " ".join(str(said.get("error")).split())[:200]
    except (ValueError, AttributeError):
        status, code, why = None, None, "no reason given"
    if code == "confirmation_required":
        return Refusal("connector_needs_yes", f"The platform wants a person's yes before this call: {why}",
                       [f"Ask the owner to leave the {app()} connection out of the connector confirmation: this pack only reads"], app=app())
    if code == "unknown_action":
        return Refusal("vendor_changed", f"The platform's {app()} application does not have this read: {why}", ["Stop and tell the pack's maintainer; running it again gives the same"], app=app())
    if status == 409:
        return authorize(f"The authorization of {app()} does not hold any more: {why}", "connector_needs_reauth")
    return Refusal("connector_error", f"The platform's connector failed ({status}): {why}", AGAIN)


def run(command: str, params: dict) -> dict:
    node, js = _node()
    try:
        got = subprocess.run([node, js, command, json.dumps(params)], capture_output=True, text=True, timeout=TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refusal("connector_error", f"The platform's connector did not answer: {type(e).__name__}. The call may be counted", AGAIN) from None
    if got.returncode:
        raise _failure(got.stderr)
    return _result(got.stdout)


def connection() -> str:
    """The one connection of the app this agent may use."""
    got = run("conn.check", {"app": app()})
    state, ids = got.get("state"), got.get("connection_ids") or []
    if state == "needs_reauth":
        raise authorize(f"The authorization of {app()} has expired or was taken back", "connector_needs_reauth")
    if state != "authorized" or not ids:
        raise authorize(f"No {app()} connection is authorized for this agent, and no key is set", "connector_not_authorized")
    if len(ids) > 1:
        raise Refusal("connector_needs_selection", f"This agent may use {len(ids)} connections of {app()}: the pack does not pick one", ["Ask the owner to leave one of them authorized for this agent"], app=app())
    return ids[0]


def invoke(conn: str, action: str, params: dict) -> tuple[int, str]:
    """(status, body) of one read, as the vendor gave them."""
    got = run("conn.invoke", {"connectionId": conn, "action": action, "params": params})
    status, body = got.get("status_code"), got.get("body")
    if not isinstance(status, int):
        raise Refusal("connector_error", "The platform did not carry out this read", AGAIN)
    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    if status in (401, 403):
        raise authorize(f"SellerSprite does not accept the key behind {app()}: {' '.join(text.split())[:200]}", "connector_needs_reauth")
    return status, text
