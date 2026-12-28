#!/usr/bin/env python3
"""The role's entry: the engine's verbs (start, wake, asks, answer, settle, submit, runs, show, facts, doctor) with this pack's steps, the
contract verbs of amazon-consult.py (export, import, pull), `stop` / `resume`, the client's own brake, and `decline`, what the client will not do.

`wake` runs a marketplace's day in order: stock (process 2), the ads and the one list of the day (3), once a week the
review (4), then the competitors (5) of the listings whose turn it is. The next one starts when the one before it has ended, however it ended: a run that stopped for a person does not cost the client the day.
"""

from __future__ import annotations

import argparse
import contextlib
import dataclasses
import fcntl
import importlib
import io
import json
import os
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))

import advice
import desk
import glue
import hand_over
import hub as hubs
import words
from account import Known, back
from engines.flow import asks, facts
from engines.flow.executor import Outcome
from engines.flow.refusal import Refused
from engines.flow.runner import Answer, RunKey, Runner
from engines.host import install, role
from engines.host.checks import HOOK_ENV
from engines.host.manifest import load
from engines.host.zylos import HUMAN, Host
from flow_1_onboarding import handlers as opening
from flow_2_stock_listing import handlers as stock
from flow_3_daily_advice import handlers as tune
from flow_4_weekly_review import handlers as review
from flow_5_competitors import handlers as grow

role_ = importlib.import_module("amazon-consult")          # the contract verbs: the file has the name of the command
ROOT = Path(__file__).resolve().parents[1]
DAY = ("p2", "p3")
OPEN = ("running", "waiting")
BRAKE = ("stop", "resume")
TELLS = ("start", "wake", "answer", "settle", "submit", "amend")      # the verbs after which what is left to tell goes out
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
GO_ON = "恢复"                                # the word the client writes, as `#恢复 <marketplace>`
NOT_DO = "不做"                               # `#不做 [<marketplace>] <date> <numbers>`; other words may later take the same form
LINES = re.compile(r"(?:([A-Za-z]{2})\s+)?(\d{4}-\d{2}-\d{2})((?:[\s,，、]*第?\s*\d+\s*条?)+)[\s。.!！]*")


EVERY, AWAY = 30, 6                           # the service did not answer: minutes until the step is tried again, and how often before a person decides


def patient(step, open_site):
    """The step, which waits when the service that does the calculations does not answer: nothing is advised by a guess, and the day goes on by
    itself. A key that is missing or refused is told at once, a service that stays away stops the run for a person."""
    def run(call):
        try:
            got = step.run(call)
        except Exception as e:
            if not (code := glue.trouble(e)):
                raise
            site = open_site(call)
            tries = {**site.doc.get("away", {})}
            tries[call.step] = tries.get(call.step, 0) + 1
            if tries[call.step] > AWAY:                                  # a retry a person asks for begins to count again
                del tries[call.step]
                site.save(away=tries)
                raise
            site.save(away=tries)
            if code != "core_unreachable":
                site.tell("operator", words.no_key(site.market, code, glue.SET_KEY), key=code)
            later = (datetime.fromisoformat(call.now) + timedelta(minutes=EVERY)).isoformat()
            return Answer(Outcome.WAITING, retry_at=later, retry_limit=1000, code=code, detail=str(e)[:300])
        site = open_site(call)
        if call.step in site.doc.get("away", {}):
            site.save(away={k: n for k, n in site.doc["away"].items() if k != call.step})
        return got
    return dataclasses.replace(step, run=run)


def steps(db: Path, env, heard: dict) -> dict:
    hub = hubs.Hub(env, Path(env.get("UG_HUB_DIR") or db.parent / "hub"))

    def site(call):
        return desk.Site(db.parent, call.run.obj, call.run.day, call.now, hub)

    def page(market, day, now):
        return desk.Site(db.parent, market, day, now, hub, folder=opening.FOLDER)

    def where(call):
        return page(call.run.obj, call.run.day, call.now) if call.run.flow == "p1" else site(call)
    every = {**opening.steps(page, db, heard), **stock.steps(site), **tune.steps(site), **review.steps(site, db, heard, grow.allowed(env)),
             **grow.steps(site, db, heard, grow.allowed(env))}
    return {k: patient(step, where) for k, step in every.items()}


def markets(data: Path) -> list[str]:
    said = [e["value"] for e in facts.current(facts.path_beside(data / "flow.db")) if e["key"] == "ad_markets"] if (data / "flow.db").is_file() else []
    return sorted({m for v in said for m in ([v] if isinstance(v, str) else v)})


def due(data: Path, today: str, calls: int = 0) -> list[list[str]]:
    """The next process of each marketplace's day (`calls`: those to the third party a month may have, for process 5); nothing while one of them is still going, and nothing at all while the client's stop holds."""
    runner, out = Runner(data / "flow.db", {}), []
    state = {(r["run"].flow, r["run"].obj, r["run"].day): r["state"] for r in runner.runs()}
    for m in markets(data):
        if desk.brake_file(data, m).is_file():
            continue
        said = [state.get((p, m, today)) for p in DAY]
        reviewing = state.get(("p4", m, today)) in OPEN and "followed" not in hubs.get(data / m / "days" / f"{today}.json", {}).get("weekly", {})
        if any(s in OPEN for s in said) or reviewing:                # a review that told its summary only waits for the client: the day goes on
            continue
        if None in said:
            out.append(["start", DAY[said.index(None)], m, "--day", today])
        elif review.due(state, m, today):
            out.append(["start", "p4", m, "--day", today])
        elif (not any(flow == "p5" and obj == m and (day == today or s in OPEN) for (flow, obj, day), s in state.items())
              and grow.due(data / m, Known(facts.current(facts.path_beside(data / "flow.db")), m).each("link_stage"), today, calls)):
            out.append(["start", "p5", m, "--day", today])
    return out


def tell(m, host, data: Path, today: str, root: Path, now: str) -> None:
    """Send what the steps of the last days left to be told; what could not be sent is tried again at the next wake. What was sent is kept in
    a file of its own, which only this writes and one at a time: a step that saves its day meanwhile loses nothing. A run may have waited for weeks
    (process 5): what it tells is as old as the notice, not as the day it began on. While the client's stop holds nothing goes to them. The lists they got by then
    are handed over (hand_over.py): only what was sent is.
    """
    since, begun = back(today, desk.TOLD_DAYS), back(today, desk.TOLD_DAYS + grow.KEPT)
    with open(data / "telling.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        days = [(p.stem, p) for p in data.glob("*/days/*.json") if p.stem > begun]
        for key, path in sorted([*days, *((f"{opening.FOLDER}/{p.stem}", p) for p in data.glob(f"*/{opening.FOLDER}/*.json"))]):
            record = path.parents[1] / "sent.json"
            sent = {k: v for k, v in hubs.get(record, {}).items() if k > begun}          # an opening may take weeks: its key is after every day
            for n, notice in enumerate(hubs.get(path).get("notices", [])):
                daily = path.parent.name == "days"
                if n in sent.get(key, []) or (daily and notice["at"][:10] <= since):
                    continue
                if daily and notice["to"] == "client" and desk.brake_file(data, path.parents[1].name).is_file():
                    continue
                got = install.tell(m, host, [notice["to"]], notice["text"])
                if got and all(x["ok"] for x in got):
                    sent.setdefault(key, []).append(n)
                    hubs.put(record, sent)
        for day, path in days:
            doc, market = hubs.get(path), path.parents[1]
            got = [doc["notices"][n] for n in hubs.get(market / "sent.json", {}).get(day, [])]
            hand_over.advice(root, market.name, day, doc, [n["text"] for n in got if n["to"] == "client"], now)


def renderer(data: Path):
    def render(notice: dict) -> str:
        if notice["kind"] == "answer":
            return opening.asking(data / notice["obj"] / ("days" if notice["step"] in (review.STAGE, grow.SCORES) else opening.FOLDER) / f"{notice['day']}.json", notice["step"], notice["code"])
        where = f"{notice['obj']}，{notice['day']}"
        return f"【{notice['name']}】停下了，要人裁定（{where}）：{notice.get('detail') or ''}\n回复 #{notice['code']} done、#{notice['code']} failed 或 #{notice['code']} retry。"
    return render


def own_words(m, host, ask: dict, word: str) -> str | None:
    """What the person in `word`'s own chat wrote last with the ask's code, the code taken out; None when nobody did."""
    said = [h["sender"]["said"] for h in role.heard(m, host, ask) if h["word"] == word and h["sender"]["kind"] == HUMAN]
    return re.sub(rf"#{re.escape(ask['code'])}", "", said[-1], flags=re.IGNORECASE).strip() if said else None


def commanded(m, host, word: str, since: str, market: str, day: str, several: bool) -> set[int]:
    """The numbers of `day`'s lists the client named in messages of their own that are nothing but `#<word> [<marketplace>] <date>
    <numbers>`, written since `since`. With several marketplaces the message has to name its own."""
    out = set()
    for h in role.heard(m, host, {"code": word, "since": since}):
        if h["word"] != "client" or h["sender"]["kind"] != HUMAN:
            continue
        got = LINES.fullmatch(re.sub(rf"#{word}", "", h["sender"]["said"], flags=re.IGNORECASE).strip())
        if got and got[2] == day and (got[1].upper() == market.upper() if got[1] else not several):
            out.update(map(int, re.findall(r"\d+", got[3])))
    return out


def may_answer(m, host, heard: dict):
    """Only the client's side agrees to the page of an opening, a new stage or who competes; the rest goes to those the engine would tell. `heard` gets the client's own words, by which the
    ask's check judges the answer the agent hands in."""
    def may(word, ask):
        if ask["step"] not in (opening.PAGE, review.STAGE, grow.SCORES):
            return word in role.route(m, ask)
        if word == "client":
            heard[ask["code"]] = own_words(m, host, ask, word)
        return word == "client"
    return may


def brake(argv: list[str], m, host, data: Path, now: str) -> int:
    """Anyone may stop a marketplace; only the client's own message lets it go on."""
    p = argparse.ArgumentParser(prog=role_.CLI)
    p.add_argument("verb", choices=BRAKE)
    p.add_argument("market")
    p.add_argument("--by", required=True, help="who said so")
    p.add_argument("--json", action="store_true", help="accepted and ignored: the output is JSON already")
    a = p.parse_args(argv)
    out = {"ok": True, "verb": a.verb, "pack": role_.SHORT, "market": a.market}
    if a.market not in markets(data):
        out.update(ok=False, code="unknown_market", error=f"{a.market} is not one of the confirmed marketplaces", next=f"{role_.CLI} facts list")
    elif a.verb == "stop":
        desk.stop(data, a.market, a.by, now)
        out["next"] = f"to go on, the client writes exactly `#{GO_ON} {a.market}` in their own chat; then {role_.CLI} resume {a.market} --by client"
    elif held := hubs.get(desk.brake_file(data, a.market)):
        try:
            said = own_words(m, host, {"code": GO_ON, "since": held["at"]}, "client")
        except Refused as e:
            said, why = None, str(e)
        else:
            why = f"the client has not written `#{GO_ON} {a.market}` in their own chat since the stop"
        if said is None or said.upper() != a.market.upper():
            out.update(ok=False, code="resume_not_heard", error=why, next=f"ask the client to write exactly `#{GO_ON} {a.market}`")
        else:
            desk.brake_file(data, a.market).unlink()
            out["was_stopped"] = True
    else:
        out["was_stopped"] = False
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out["ok"] else 2


def amend(argv: list[str], data: Path, hub, now: str, waiting: list[dict]) -> int:
    """What the client wants different on the open page of an opening; the client gets a new page, and only the yes to that one counts."""
    p = argparse.ArgumentParser(prog=f"{role_.CLI} amend")
    p.add_argument("market")
    p.add_argument("--file", required=True, type=Path, help="one JSON object: the fields the client wants different")
    p.add_argument("--json", action="store_true", help="accepted and ignored: the output is JSON already")
    a = p.parse_args(argv)
    out = {"ok": False, "verb": "amend", "pack": role_.SHORT, "market": a.market}
    ask = next((x for x in waiting if x["step"] == opening.PAGE and x["obj"] == a.market and x["kind"] == "answer"), None)
    try:
        said = json.loads(a.file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        said = None
        out.update(code="amend_refused", error=f"{a.file.name} is not readable: {type(e).__name__}", next="write the fields as one JSON object")
    if ask is None:
        out.update(code="no_page_open", error=f"no page of {a.market} waits for the client", next=f"{role_.CLI} start p1 {a.market} shows the client a page")
    elif asks.answered(data / "flow.db", RunKey(ask["flow"], ask["obj"], ask["day"]), ask["step"]):
        out.update(code="page_answered", error="the client agreed to this page already", next=f"{role_.CLI} wake goes on with it; what they want different now is another opening")
    elif said is not None:
        site = desk.Site(data, a.market, ask["day"], now, hub, folder=opening.FOLDER)
        try:
            wrong, away = opening.change(site, said, ask["code"]), None
        except Exception as e:
            if not (away := glue.trouble(e)):
                raise
            wrong = [str(e)[:300]]
        if away:
            out.update(code=away, error=f"the page could not be worked out: {wrong[0]}", next="nothing was changed; run doctor and do what it says, then this command again")
        elif wrong:
            out.update(code="amend_refused", error="; ".join(wrong), next="correct the file and run the command again")
        else:
            out.update(ok=True, version=site.doc["version"])
            a.file.unlink()
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out["ok"] else 2


def decline(argv: list[str], m, host, data: Path, hub, now: str) -> int:
    """What the client will not do, by the numbers of one day's lists; it is not told again."""
    p = argparse.ArgumentParser(prog=f"{role_.CLI} decline")
    p.add_argument("market")
    p.add_argument("numbers", nargs="+", type=int, help="the numbers of the lines")
    p.add_argument("--day", required=True, help="the date the message gives beside 不做")
    p.add_argument("--by", required=True, choices=("client",), help="whose word it is")
    p.add_argument("--json", action="store_true", help="accepted and ignored: the output is JSON already")
    a = p.parse_args(argv)
    out = {"ok": False, "verb": "decline", "pack": role_.SHORT, "market": a.market}
    several = len(markets(data)) > 1
    form = f"#{NOT_DO} {a.market + ' ' if several else ''}{a.day} <numbers>"
    doc = hubs.get(data / a.market / "days" / f"{a.day}.json", {}) if DATE.fullmatch(a.day) else {}
    if a.market not in markets(data):
        out.update(code="unknown_market", error=f"{a.market} is not one of the confirmed marketplaces", next=f"{role_.CLI} facts list")
    elif not doc.get("listed"):
        out.update(code="unknown_day", error=f"no list of {a.market} is of {a.day}", next="take the date the message the client answers gives beside 不做")
    else:
        since = min((n["at"] for n in doc.get("notices", []) if n["to"] == "client"), default=now)
        try:
            said, why = commanded(m, host, NOT_DO, since, a.market, a.day, several), "the client has not written that in their own chat since the list"
        except Refused as e:
            said, why = set(), str(e)
        if missing := [n for n in a.numbers if n not in said]:
            out.update(code="decline_not_heard", error=f"{why}: {', '.join(map(str, missing))}", next=f"ask the client to write exactly `{form}`; nothing was recorded")
            print(json.dumps(out, ensure_ascii=False))
            return 2
        try:
            out.update(ok=True, declined=advice.decline(desk.Site(data, a.market, a.day, now, hub), a.numbers, a.by))
        except ValueError as e:
            out.update(code="unknown_number", error=f"not on the lists of {a.day}: {e}", next="ask the client which lines they mean; nothing was recorded")
    print(json.dumps(out, ensure_ascii=False))
    return 0 if out["ok"] else 2


def doctor(engine) -> int:
    """The engine's checks and whether the calculations are answered. While the pack is being installed or upgraded that only warns: the key
    may come after, and a service that is away for a moment is no reason to take the pack back."""
    with contextlib.redirect_stdout(io.StringIO()) as said:
        engine()
    out = json.loads(said.getvalue())
    if got := role_.unwell():
        code, why, nxt = got
        level = "warn" if os.environ.get(HOOK_ENV) and code != "core_missing" else "fail"
        out["findings"].append({"check": "core", "level": level, "text": f"{code}: {why}. {nxt}"})
    else:
        out["findings"].append({"check": "core", "level": "ok", "text": "the calculations are answered"})
    out["ok"] = not any(f["level"] == "fail" for f in out["findings"])
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["ok"] else 1


def opened(argv: list[str], data: Path, today: str) -> dict | None:
    """The refusal of a `start p1` beside an opening that is still going, or a second one on the same day; else None."""
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("flow", nargs="?")
    p.add_argument("market", nargs="?")
    p.add_argument("--day", default=today)
    a, _ = p.parse_known_args(argv)
    why = opening.refused(Runner(data / "flow.db", {}).runs(flow="p1"), a.market, a.day) if a.flow == "p1" and (data / "flow.db").is_file() else None
    return why and {"ok": False, "verb": "start", "pack": role_.SHORT, "market": a.market, "code": why[0], "error": why[1], "next": why[2]}


def main(argv=None, env=None, host: Host | None = None, now: str | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    values = dict(os.environ if env is None else env)
    data = Path(values["AMAZON_CONSULT_DATA_DIR"]) if values.get("AMAZON_CONSULT_DATA_DIR") else None
    at = now or datetime.now(UTC).isoformat(timespec="seconds")
    if argv and argv[0] in ("export", "import", "pull"):
        return role_.main(argv, data, at)
    root = Path(values.get("UG_HUB_DIR") or (data or ROOT) / "hub")
    host, m, heard = host or Host.here(), load(ROOT), {}
    if argv and argv[0] in BRAKE and data is not None:
        return brake(argv, m, host, data, at)

    if argv and argv[0] == "decline" and data is not None:
        return decline(argv[1:], m, host, data, hubs.Hub(values, root), at)

    today = datetime.fromisoformat(at).astimezone(UTC).date().isoformat()
    if argv and argv[0] == "start" and data is not None and (no := opened(argv[1:], data, today)):
        print(json.dumps(no, ensure_ascii=False))
        return 2

    def engine(args: list[str]) -> int:
        return role.main(args, ROOT, steps=lambda db: steps(db, values, heard), render=renderer(data) if data else None, host=host, env=env, now=now, answers=may_answer(m, host, heard),
                         on_facts_changed=lambda entries, t: hand_over.confirmed(root, entries, t) if data or values.get("UG_HUB_DIR") else None)
    if argv and argv[0] == "amend" and data is not None:
        with contextlib.redirect_stdout(io.StringIO()) as said:
            engine(["asks"])
        rc = amend(argv[1:], data, hubs.Hub(values, root), at, json.loads(said.getvalue()).get("asks", []))
    elif argv and argv[0] == "doctor" and not {"-h", "--help"} & set(argv):
        rc = doctor(lambda: engine(argv))
    else:
        rc = engine(argv)
    if rc == 0 and data is not None and argv[0] in TELLS:
        for _ in range(len(DAY) + 3 if argv[0] == "wake" else 0):
            todo = due(data, today, grow.allowed(values))
            for args in todo:
                with contextlib.redirect_stdout(io.StringIO()) as said:                # wake prints its own answer only
                    if engine(args):
                        print(said.getvalue(), file=sys.stderr)
            if not todo:
                break
        tell(m, host, data, today, root, at)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
