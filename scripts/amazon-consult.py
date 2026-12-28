#!/usr/bin/env python3
"""The pack's command line (protocol 12.9): export, import, pull, doctor.

Under --json each verb prints exactly one JSON document on stdout (invocation/result-1: ok, verb, pack, and on a failure code, error,
next) and exits 0 (ok), 2 (a named refusal) or 1 (anything else). Without --json the same answer is printed for a person.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

SHORT = "amazon-consult"
CLI = "openmax-amazon-consult"
VERBS = ("export", "import", "pull", "doctor")


def _refuse(verb: str, code: str, error: str, nxt: str) -> tuple[dict, int]:
    return {"ok": False, "verb": verb, "pack": SHORT, "code": code, "error": error, "next": nxt}, 2


def unwell() -> tuple[str, str, str] | None:
    """(code, why, what to do) when the service that does the role's calculations does not answer here, else None."""
    import glue

    if (got := glue.check()) is None:
        return None
    code, why = got
    key = f"ask whoever gave you this pack for this install's own key, and in the pack's folder run `{glue.SET_KEY}`"
    check = f"ask whoever gave you this pack to check the key and that this install is registered; to store another key, run `{glue.SET_KEY}` in the pack's folder"
    return code, why, {"core_no_key": key, "core_key_refused": check, "core_unreachable": "run doctor again later; the processes try again by themselves",
                       "core_missing": "install the pack again, then run doctor"}[code]


def doctor() -> tuple[dict, int]:
    """Whether the calculation this pack asks for is answered."""
    if got := unwell():
        code, why, nxt = got
        out, rc = _refuse("doctor", code, "The calculation of the role is not answered.", nxt)
        return {**out, "checks": [{"id": "core", "ok": False, "detail": why}]}, rc
    return {"ok": True, "verb": "doctor", "pack": SHORT, "checks": [{"id": "core", "ok": True}]}, 0


def no_contract(verb: str) -> tuple[dict, int]:
    return _refuse(verb, "no_contract", "This pack has no contract to hand over yet.", f"{CLI} doctor --json")


def take(rest: list[str], ad_orders: str | None, data: Path | None, now: str | None) -> tuple[dict, int]:
    """import client.facts/1: what the client confirmed with the pack this one takes the place of."""
    import take_over

    if len(rest) != 2 or rest[0] != take_over.FACTS:
        return _refuse("import", "no_contract", f"import takes {take_over.FACTS} and its file.", f"{CLI} import {take_over.FACTS} <file> --json")
    if data is None or now is None:
        return _refuse("import", "no_data_folder", "The data folder is not set.", f"run this command as {CLI}, which sets it")
    try:
        out = take_over.take(data, Path(rest[1]), Path(ad_orders) if ad_orders else None, now)
    except take_over.No as e:
        out, code = _refuse("import", e.code, str(e), "Nothing was taken. Have the pack that wrote the file write it again, never change it by hand, then run this again.")
        return {**out, "params": {"errors": e.errors}}, code
    nxt = f"{CLI} start p1 {out['markets'][0]}" if out["markets"] else f"{CLI} facts list"
    return {"ok": True, "verb": "import", "pack": SHORT, **out, "next": nxt}, 0


def main(argv: list[str] | None = None, data: Path | None = None, now: str | None = None) -> int:
    p = argparse.ArgumentParser(prog=CLI, description="Amazon advertising adviser (read-only).")
    p.add_argument("verb", choices=VERBS)
    p.add_argument("rest", nargs="*")
    p.add_argument("--ad-orders", metavar="FILE", help="with import: what the ads sold per day and product while the other pack ran")
    p.add_argument("--json", action="store_true", help="print one JSON document on stdout")
    a = p.parse_intermixed_args(argv)
    out, code = doctor() if a.verb == "doctor" else take(a.rest, a.ad_orders, data, now) if a.verb == "import" else no_contract(a.verb)
    if a.json:
        print(json.dumps(out, ensure_ascii=False, sort_keys=True))
    elif out["ok"]:
        print(f"{a.verb}: ok")
    else:
        print(f"{a.verb}: {out['error']}\nnext: {out['next']}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
