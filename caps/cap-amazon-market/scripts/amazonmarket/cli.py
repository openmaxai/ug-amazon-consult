"""The verbs of protocol 12.9: `pull sellersprite`, `export competitor.asins/1`, `doctor`. With `--json`, one result document on stdout
(the protocol's invocation/result-1.schema.json); exit 0 ok, 2 a refusal the pack recognises, 1 anything else."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from . import asins, doctor, sellersprite
from .base import BIN, PACK, Refusal, now


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Refusal("usage", message, [f"{self.prog} --help"])


def parser() -> Parser:
    root = Parser(prog=BIN, description="Market data of Amazon's storefront: competing products, search terms, daily price and rank.")
    verbs = root.add_subparsers(dest="verb", required=True, parser_class=Parser)
    export = verbs.add_parser("export").add_subparsers(dest="contract", required=True, parser_class=Parser)
    e = export.add_parser(asins.CONTRACT, help="the competing products of yours in one market, from the kept answers")
    e.add_argument("--market", required=True, help="ISO two letters, upper case")
    e.add_argument("--asins", help="only these products of yours, comma-separated (default: every one asked about)")
    e.add_argument("--day", help="the answers up to this day (default: today, UTC)")
    where = e.add_mutually_exclusive_group()
    where.add_argument("--hub", help="the hub folder the file goes under (default: $UG_HUB_DIR)")
    where.add_argument("--out")
    e.add_argument("--json", action="store_true")
    sources = verbs.add_parser("pull").add_subparsers(dest="source", required=True, parser_class=Parser)
    n = sources.add_parser("sellersprite", help="Amazon competitors and search terms, a third party's estimates (SellerSprite); calls use up the account's plan")
    n.add_argument("--tool", required=True, help=", ".join(sellersprite.TOOLS))
    n.add_argument("--market", required=True, help="ISO two letters, upper case")
    n.add_argument("--asins", help="products, comma-separated")
    n.add_argument("--for", dest="ours", help="competitor_lookup: the one product of yours that the others in --asins are rivals of")
    n.add_argument("--keywords-file", help="one search term a line")
    n.add_argument("--month", help="keyword_order: YYYY-MM (default: the month before)")
    n.add_argument("--days", type=int, help=f"keepa_info: how many days back (default {sellersprite.HISTORY_DAYS})")
    n.add_argument("--cap", type=int, help="most calls this run may make")
    n.add_argument("--apply", action="store_true", help="really read; without it, only how many calls it would take")
    n.add_argument("--day", help="the day the reads are dated (default: today, UTC)")
    n.add_argument("--json", action="store_true")
    dr = verbs.add_parser("doctor")
    dr.add_argument("--json", action="store_true")
    return root


def _day(text: str | None) -> str:
    if not text:
        return now().date().isoformat()
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise Refusal("usage", f"{text!r} is not a day (YYYY-MM-DD)", [f"{BIN} --help"]) from None


def run(a, transport) -> dict:
    if a.verb == "doctor":
        checks = doctor.run()
        ok = all(c["ok"] for c in checks)
        return {"ok": ok, "checks": checks, **({} if ok else {"code": "doctor_failed", "error": "A check failed", "next": []})}
    day = _day(a.day)
    if a.verb == "export":
        return {"ok": True, "contract": a.contract, **asins.export(sellersprite, a.market, a.asins, day, a.out, a.hub)}
    try:
        words = Path(a.keywords_file).expanduser().read_text("utf-8") if a.keywords_file else None
    except (OSError, UnicodeDecodeError):
        raise Refusal("bad_input", f"{a.keywords_file} cannot be read as text", path=a.keywords_file) from None
    return {"ok": True, **sellersprite.pull(a.tool, a.market, a.asins, words, a.month, a.days, day, a.apply, a.cap, transport, a.ours)}


def main(argv: list[str] | None = None, transport=None) -> int:
    """`transport` is for tests: it stands in for the vendor."""
    argv = list(sys.argv[1:] if argv is None else argv)
    verb = argv[0] if argv and argv[0] in ("export", "pull", "doctor") else "doctor"       # an unknown verb is still one result document
    try:
        result = run(parser().parse_args(argv), transport)
    except Refusal as e:
        result = {"ok": False, "code": e.code, "error": e.error, "next": e.next, **({"params": e.params} if e.params else {})}
        if verb == "pull":
            result["source"] = sellersprite.SOURCE
        if verb == "doctor":
            result["checks"] = []
    result = {"ok": result.pop("ok"), "verb": verb, "pack": PACK, **result}
    if "--json" in argv:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    elif not result["ok"]:
        print(f"{result['code']}: {result['error']}", file=sys.stderr)
        for line in [*result.get("next", []), *[f"{c['id']}: {c['detail']}" for c in result.get("checks", []) if not c["ok"]]]:
            print(f"  {line}", file=sys.stderr)
    else:
        for f in [*result.get("files", []), *result.get("fetched", [])]:
            print(f"{'wrote' if f['written'] else 'already there:'} {f['path']}")
        for r in result.get("plans", []):
            print(f"{r['state']:<8} {r['source']:<11} {r['query'][:60]} {r['requested']} call")
        if result.get("applied") is False:
            print(f"nothing sent: {result['requested']} calls. Add --apply to read.")
        for c in result.get("checks", []):
            print(f"ok {c['id']}: {c['detail']}")
        for w in result.get("warnings", []):
            print(f"warning {w['code']}: {w['params']}", file=sys.stderr)
    return 0 if result["ok"] else 2
