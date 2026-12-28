"""The second way to the store: the OpenMax platform's connector. The platform holds the authorization and sends the request; this pack
gets no token and reads none of the platform's settings. It calls the `conn.js` of the host's openmax component.

An answer whose shape is not known is a refusal, never `nothing there`."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess

from .base import CLI, Refusal

APP_ENV, APP = "AMAZONSTORE_APP", "amazon_spapi"
JS_ENV, JS = "OPENMAX_CONN_JS", "~/zylos/.claude/skills/openmax/src/cli/conn.js"
TIMEOUT_S = 120
AGAIN = f"{CLI} doctor --account --json"

#: (method, path): the connector's action. The groups of a path are the action's parameters.
ACTIONS = (("GET", r"/sellers/v1/marketplaceParticipations", "amazon-sellers/get-marketplace-participations"),
           ("GET", r"/catalog/2022-04-01/items", "amazon-catalog/search"),
           ("GET", r"/finances/v0/financialEvents", "amazon-finances/list-events"),
           ("POST", r"/reports/2021-06-30/reports", "amazon-reports/create-report"),
           ("GET", r"/reports/2021-06-30/reports/(?P<report_id>[^/]+)", "amazon-reports/get-report"),
           ("GET", r"/reports/2021-06-30/documents/(?P<report_document_id>[^/]+)", "amazon-reports/get-report-document"))


def app() -> str:
    return os.environ.get(APP_ENV, "").strip() or APP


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


def _failure(stderr: str) -> Refusal:
    try:
        said = json.loads(stderr.strip().split("\n")[-1])
        status, code, why = said.get("status"), said.get("code"), " ".join(str(said.get("error")).split())[:200]
    except (ValueError, AttributeError):
        status, code, why = None, None, "no reason given"
    if code == "confirmation_required":
        return Refusal("connector_needs_yes", f"The platform wants a person's yes before this call: {why}",
                       f"Ask the owner to leave the {app()} connection out of the connector confirmation: this pack only reads")
    if status == 409:
        return Refusal("connector_needs_reauth", f"The authorization of {app()} does not hold any more: {why}", "Ask the owner of the store to authorize it again")
    return Refusal("connector_error", f"The platform's connector failed ({status}): {why}", AGAIN)


def run(command: str, params: dict) -> dict:
    js, node = os.path.expanduser(os.environ.get(JS_ENV) or JS), shutil.which("node")
    if not node or not os.path.isfile(js):
        raise Refusal("connector_unavailable", "No keys are set, and this host has no OpenMax connector to read through (conn.js or node is missing)",
                      "Run on a host with the openmax component, or set the three keys the host manifest lists")
    try:
        got = subprocess.run([node, js, command, json.dumps(params)], capture_output=True, text=True, timeout=TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refusal("connector_error", f"The platform's connector did not answer: {type(e).__name__}", AGAIN) from None
    if got.returncode:
        raise _failure(got.stderr)
    return _result(got.stdout)


def connection() -> str:
    """The one connection of the app this agent may use."""
    got = run("conn.check", {"app": app()})
    state, ids = got.get("state"), got.get("connection_ids") or []
    if state == "needs_reauth":
        raise Refusal("connector_needs_reauth", f"The authorization of {app()} has expired or was taken back", "Ask the owner of the store to authorize it again")
    if state != "authorized" or not ids:
        raise Refusal("connector_not_authorized", f"No {app()} connection is authorized for this agent", "Ask the owner of the store to connect it and authorize this agent for it")
    if len(ids) > 1:
        raise Refusal("connector_needs_selection", f"This agent may use {len(ids)} connections of {app()}: the pack does not pick one", "Ask the owner to leave one of them authorized for this agent")
    return ids[0]


def _snake(name: str) -> str:
    return re.sub(r"(?<=[a-z])([A-Z])", r"_\1", name).lower()


def _open(body):
    """The provider's answer: it may come as text, or once more inside {data, successful, error}."""
    if isinstance(body, str):
        try:
            body = json.loads(body)
        except ValueError:
            return None
    if isinstance(body, dict) and "successful" in body:
        if not body["successful"]:
            raise Refusal("amazon_refused", f"Amazon refused through the connector: {str(body.get('error'))[:200]}", AGAIN)
        body = body.get("data")
    return body


def send(conn: str, method: str, path: str, params: dict, body: dict | None) -> tuple[int, dict, bytes]:
    """The same shape as the direct way: (status, headers, bytes)."""
    action, inside = next(((a, m.groupdict()) for verb, pattern, a in ACTIONS if verb == method and (m := re.fullmatch(pattern, path))), (None, {}))
    if not action:
        raise AssertionError(f"no action for {method} {path}")
    got = run("conn.invoke", {"connectionId": conn, "action": action, "params": {**inside, **{_snake(k): v for k, v in params.items()}, **(body or {})}})
    status = got.get("status_code")
    if not isinstance(status, int):
        raise Refusal("connector_error", "The platform did not carry out this read", AGAIN)
    if status == 401:
        raise Refusal("connector_needs_reauth", f"Amazon does not accept the authorization of {app()}", "Ask the owner of the store to authorize it again")
    if status >= 300:
        said = got.get("body")
        return status, got.get("headers") or {}, (said if isinstance(said, str) else json.dumps(said)).encode()
    doc = _open(got.get("body"))
    if not isinstance(doc, dict) or not doc:
        raise Refusal("connector_error", f"The answer of {action} has a shape this pack does not know", AGAIN)
    return status, {}, json.dumps(doc).encode()
