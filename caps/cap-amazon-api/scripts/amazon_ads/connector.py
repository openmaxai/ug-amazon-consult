"""The second way to read: the OpenMax platform's connector. The platform holds the authorization and sends the request; this pack gets no
token. It calls the `conn.js` of the host's openmax component. Reads only: nothing is written to an account this way.

The names of the platform's actions are not known here: an action is found by its method and path. connector/actions.json has the ones the platform's application does not have yet."""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess

from .base import CLI, Refusal

APP_ENV, APP = "AMAZONAPI_APP", "amazon_ads"
JS_ENV, JS = "OPENMAX_CONN_JS", "~/zylos/.claude/skills/openmax/src/cli/conn.js"
TIMEOUT_S = 120
AGAIN = f"{CLI} doctor --account --json"
AUTHORIZE = "Ask the client or the operator to connect Amazon Ads on the platform and authorize this agent for it"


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
                       f"Ask the owner to leave the {app()} connection out of the connector confirmation: this pack only reads through it")
    if status == 409:
        return Refusal("connector_needs_reauth", f"The authorization of {app()} does not hold any more: {why}", AUTHORIZE)
    return Refusal("connector_error", f"The platform's connector failed ({status}): {why}", AGAIN)


def run(command: str, params: dict) -> dict:
    js, node = os.path.expanduser(os.environ.get(JS_ENV) or JS), shutil.which("node")
    if not node or not os.path.isfile(js):
        raise Refusal("connector_unavailable", "No keys are set, and this host has no OpenMax connector to read through (conn.js or node is missing)",
                      "Run on a host with the openmax component, or ask the client or the operator for the three keys the host manifest lists")
    try:
        got = subprocess.run([node, js, command, json.dumps(params)], capture_output=True, text=True, timeout=TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Refusal("connector_error", f"The platform's connector did not answer: {type(e).__name__}", AGAIN) from None
    if got.returncode:
        raise _failure(got.stderr)
    return _result(got.stdout)


def _path(template) -> str:
    """The path of an action's address, without the host or `{base_url}` before it and the query after it."""
    return re.sub(r"^(https?://[^/]+|\{base_url\})", "", str(template or "")).partition("?")[0]


class Door:
    """The one connection of the app, and its actions. `send` gives what the direct way gives: (status, headers, bytes)."""

    def __init__(self, profile: str):
        got = run("conn.check", {"app": app()})
        state, ids = got.get("state"), got.get("connection_ids") or []
        if state == "needs_reauth":
            raise Refusal("connector_needs_reauth", f"The authorization of {app()} has expired or was taken back", AUTHORIZE)
        if state != "authorized" or not ids:
            raise Refusal("connector_not_authorized", f"No {app()} connection is authorized for this agent, and no keys are set", AUTHORIZE)
        if len(ids) > 1:
            raise Refusal("connector_needs_selection", f"This agent may use {len(ids)} connections of {app()}: the pack does not pick one", "Ask the owner to leave one of them authorized for this agent")
        actions = run("conn.catalog", {"app": app()}).get("actions")
        self.connection, self.profile = ids[0], profile
        self.actions = [a for a in actions if isinstance(a, dict)] if isinstance(actions, list) else []

    def _action(self, method: str, path: str) -> tuple[str, dict]:
        """(the action, what its address takes). Never a guess between two."""
        found = []
        for a in self.actions:
            if str(a.get("method")).upper() == method:
                pattern = "".join(f"(?P<{p[1:-1]}>[^/]+)" if re.fullmatch(r"\{\w+\}", p) else re.escape(p) for p in re.split(r"(\{\w+\})", _path(a.get("url_template"))))
                if m := re.fullmatch(pattern, path):
                    found.append((f"{a.get('toolkit')}/{a.get('action')}", m.groupdict()))
        if len(found) != 1:
            raise Refusal("connector_no_action", f"The {app()} application has {len(found)} actions for {method} {path}, this pack needs one",
                          "Tell the operator: until the platform adds the actions in this pack's connector/actions.json, set the three keys the host manifest lists", missing=f"{method} {path}")
        return found[0]

    def send(self, method: str, path: str, body: dict | None) -> tuple[int, dict, bytes]:
        action, inside = self._action(method, path)
        got = run("conn.invoke", {"connectionId": self.connection, "action": action, "params": {"profile_id": self.profile, **inside, **(body or {})}})
        status, said = got.get("status_code"), got.get("body")
        if not isinstance(status, int):
            raise Refusal("connector_error", "The platform did not carry out this read", AGAIN)
        if got.get("body_encoding") == "base64":
            data = base64.b64decode(said)
        else:
            data = (said if isinstance(said, str) else json.dumps(said)).encode()
        if status == 401:
            raise Refusal("connector_needs_reauth", f"Amazon does not accept the authorization of {app()}", AUTHORIZE)
        return status, got.get("headers") or {}, data
