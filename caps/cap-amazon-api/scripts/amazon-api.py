#!/usr/bin/env python3
"""The pack's command line (protocol 12.9): pull account, export amazon.ads/1, doctor.

Under --json each verb prints exactly one JSON document on stdout (invocation/result-1: ok, verb, pack, and on a failure code, error,
next) and exits 0 (ok), 2 (a named refusal) or 1 (anything else). Without --json the same answer is printed for a person.
"""

from __future__ import annotations

import argparse
import json
import sys

from amazon_ads import account, base, client

VERBS = ("pull", "export", "doctor")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise base.Refusal("usage", message, f"{base.CLI} --help")


def parser() -> Parser:
    root = Parser(prog=base.CLI, description="One Amazon advertising profile: read what is set up and what each day brought.")
    verbs = root.add_subparsers(dest="verb", required=True, parser_class=Parser)
    p = verbs.add_parser("pull", help="read the account into this pack's data folder")
    p.add_argument("source", choices=["account"])
    p.add_argument("--days", type=int, default=account.MOST_DAYS, help="how many reported days")
    p = verbs.add_parser("export", help="hand over what the last pull read")
    p.add_argument("contract", choices=["amazon.ads/1"])
    p.add_argument("--out", metavar="FILE")
    p = verbs.add_parser("doctor", help="check that the pack works")
    p.add_argument("--account", action="store_true", help="also: does the connection reach the profile")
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

    check("contracts", lambda: base.schema("amazon.ads/1")["title"])
    if with_account:
        check("data_folder", lambda: "set" if base.data_dir() else "")
        check("account", lambda: "{market}, {currency}, {timezone}".format(**client.Client().profile()))
    bad = [c for c in checks if not c["ok"]]
    return {"ok": not bad, "checks": checks, **({"code": "doctor_failed", "error": bad[0]["detail"], "next": "Set the connection the host manifest lists"} if bad else {})}


def run(a) -> dict:
    if a.verb == "pull":
        return {"ok": True, **account.pull(client.Client(), a.days)}
    if a.verb == "export":
        return {"ok": True, "contract": a.contract, **account.export(a.out)}
    return doctor(a.account)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    verb = next((x for x in argv if x in VERBS), "doctor")
    try:
        out = run(parser().parse_args(argv))
    except base.Refusal as e:
        out = {"ok": False, "code": e.code, "error": e.error, "next": e.next, **e.more}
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
    return 0 if out["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
