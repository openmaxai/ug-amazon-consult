#!/usr/bin/env python3
"""The pack's command line (protocol 12.9): pull catalog|orders|fees|terms, export <contract>, doctor.

Under --json each verb prints exactly one JSON document on stdout (invocation/result-1: ok, verb, pack, and on a failure code, error,
next) and exits 0 (ok), 2 (a named refusal) or 1 (anything else). Without --json the same answer is printed for a person.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import traceback

from amazon_store import base, client, markets, store

VERBS = ("pull", "export", "doctor")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise base.Refusal("usage", message, f"{base.CLI} --help")


def parser() -> Parser:
    root = Parser(prog=base.CLI, description="One Amazon store, read only: its products and stock, its orders, what Amazon charges per unit, and who is clicked for a search term.")
    verbs = root.add_subparsers(dest="verb", required=True, parser_class=Parser)
    p = verbs.add_parser("pull", help="read one part of the store into this pack's data folder")
    p.add_argument("source", choices=list(store.SOURCES))
    p.add_argument("--days", type=int, default=store.MOST_DAYS, help="orders only: how many whole days")
    p.add_argument("--terms", metavar="FILE", help="terms only: search terms to keep besides those the store's own products are in, one a line")
    p = verbs.add_parser("export", help="hand over what the last pull read")
    p.add_argument("contract", choices=list(store.SOURCES.values()))
    p.add_argument("--out", metavar="FILE")
    p = verbs.add_parser("doctor", help="check that the pack works")
    p.add_argument("--account", action="store_true", help="also: does the connection reach the store")
    for p in verbs.choices.values():
        p.add_argument("--json", action="store_true", help="print one JSON document on stdout")
    return root


def doctor(with_account: bool) -> dict:
    checks = []

    def check(name: str, run) -> None:
        try:
            checks.append({"id": name, "ok": True, "detail": run()})
        except base.Refusal as e:
            checks.append({"id": name, "ok": False, "detail": e.error})

    def reach() -> str:
        c = client.Client()
        return f"{c.market.code}, {c.currency()}, {c.market.timezone}"

    check("contracts", lambda: ", ".join(base.schema(c)["title"] for c in store.SOURCES.values()))
    if with_account:
        check("data_folder", lambda: "set" if base.data_dir() else "")
        check("account", reach)
    bad = [c for c in checks if not c["ok"]]
    return {"ok": not bad, "checks": checks, **({"code": "doctor_failed", "error": bad[0]["detail"], "next": "Set the connection the host manifest lists"} if bad else {})}


def run(a) -> dict:
    if a.verb == "pull":
        return {"ok": True, **store.pull(client.Client(), a.source, a.days, a.terms)}
    if a.verb == "export":
        market = os.environ.get(client.MARKET_ENV, "").strip()
        if not market:
            raise base.Refusal("not_connected", f"Not set: {client.MARKET_ENV}", f"{base.CLI} doctor --account --json")
        return {"ok": True, "contract": a.contract, **store.export(a.contract, markets.of(market).code, a.out)}
    return doctor(a.account)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    verb = next((x for x in argv if x in VERBS), "doctor")
    try:
        out = run(parser().parse_args(argv))
    except base.Refusal as e:
        out = {"ok": False, "code": e.code, "error": e.error, "next": e.next, **e.more}
    except Exception as e:  # noqa: BLE001  the caller still gets its one document
        traceback.print_exc()
        out = {"ok": False, "code": "internal_error", "error": f"{type(e).__name__}: {str(e)[:300]}", "next": "Report it: this is a fault of the pack"}
    out = {"ok": out.pop("ok"), "verb": verb, "pack": base.PACK, **out}
    if "--json" in argv:
        print(json.dumps(out, ensure_ascii=False))
    else:
        for f in [*out.get("files", []), *out.get("fetched", [])]:
            print(f["path"])
        for c in out.get("checks", []):
            print(f"{'ok' if c['ok'] else 'not ok'} {c['id']}: {c['detail']}")
        if out["ok"]:
            print(f"{verb}: ok")
        else:
            print(f"{verb}: {out['error']}\nnext: {out['next']}", file=sys.stderr)
    return 0 if out["ok"] else 1 if out["code"] == "internal_error" else 2


if __name__ == "__main__":
    raise SystemExit(main())
