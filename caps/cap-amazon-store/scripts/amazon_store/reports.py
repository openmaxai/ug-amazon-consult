"""Amazon's reports: ordered, waited for, and read as rows."""

from __future__ import annotations

import gzip
import json
import os
import zlib
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path

from . import base
from .base import CLI, Refusal
from .client import Client

NAMES = {"stock": "catalog"}                  # the stock report belongs to `pull catalog`
PATH = "/reports/2021-06-30"
PIECE = 1 << 20                               # a document too large for memory is read in pieces of this size
WAIT_S, POLL_S = 25 * 60, 20.0                # one run waits so long, then says to come back
KEPT = timedelta(hours=12)                    # an ordered report older than this would pass old facts off as new


def rows(data: bytes, needs: set[str], name: str, market: str) -> list[dict]:
    """A tab-separated report. A column that is not there is a refusal: an empty cell and a missing column are not the same."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp932" if market == "JP" else "cp1252", "replace")
    lines = [line.split("\t") for line in text.replace("\r", "\n").split("\n") if line.strip()]
    if not lines:
        return []
    head = [h.strip().strip('"') for h in lines[0]]
    if gone := sorted(needs - set(head)):
        raise Refusal("report_unknown", f"{name} came without {', '.join(gone)}", "Report it: Amazon changed this report")
    return [{h: v.strip() for h, v in zip(head, line, strict=False)} for line in lines[1:]]


def items(path: Path, key: str) -> Iterator[dict]:
    """The objects in the list `key` of a JSON document, one at a time: a week of search terms is gigabytes. ValueError without that list,
    EOFError when the document ends inside it."""
    read, dec = json.JSONDecoder().raw_decode, f'"{key}"'
    with path.open("rb") as f:
        zipped = f.read(2) == b"\x1f\x8b"
    with (gzip.open if zipped else open)(path, "rt", encoding="utf-8-sig") as f:
        text, at = "", 0
        while not at:
            if not (more := f.read(PIECE)):
                raise ValueError(f"no {key}")
            text += more
            found = text.find(dec)
            at = text.find("[", found + len(dec)) + 1 if found >= 0 else 0
        while True:
            while at < len(text) and text[at] in " \t\r\n,":
                at += 1
            if text[at:at + 1] == "]":
                return
            try:
                item, at = read(text, at)
            except ValueError:
                if not (more := f.read(PIECE)):
                    raise EOFError(f"it ends inside {key}") from None
                text, at = text[at:] + more, 0
                continue
            yield item


def large(c: Client, where: dict, take: Callable[[Path], dict], name: str) -> dict:
    """What `take` makes of a document too large for memory. It is on the disk only while it is read."""
    path = base.data_dir() / f".{name}.{os.getpid()}.part"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        c.fetch(where["url"], path)
        return take(path)
    except (EOFError, gzip.BadGzipFile, zlib.error):
        raise Refusal("report_download_failed", f"{name} came in part only", "Run the same command again") from None
    except ValueError as e:
        raise Refusal("report_unknown", f"{name} cannot be read: {str(e)[:80]}", "Report it: Amazon changed this report") from None
    finally:
        path.unlink(missing_ok=True)


def _whole(c: Client, where: dict) -> bytes:
    data = c.fetch(where["url"])
    return gzip.decompress(data) if where.get("compressionAlgorithm") == "GZIP" else data


def _kept(source: str, market: str):
    return base.data_dir() / f"reports-{source}-{market}.json"


def ordered(source: str, market: str) -> dict[str, str]:
    """{what was asked: Amazon's id} of a run that stopped waiting, while it is fresh."""
    held = base.load(_kept(source, market))
    return held["ids"] if held and base.now() - datetime.fromisoformat(held["at"]) < KEPT else {}


def read(c: Client, source: str, wanted: list[tuple[str, str | None, str | None]], may_be_empty: bool = False, options: dict | None = None,
         take: Callable = _whole, words: str = "") -> list:
    """The documents of these reports (type, start, end), in order. What was ordered is kept, so that a run that stops waiting goes on
    with the same reports. Amazon cancels a report that has nothing in it: with `may_be_empty` that is an empty one. `take` makes of a finished document what is returned; `words` end the command to run again."""
    path, again = _kept(source, c.market.code), f"{CLI} pull {NAMES.get(source, source)}{words} --json"
    asked = [" ".join(filter(None, w)) for w in wanted]
    ids = ordered(source, c.market.code)
    ids = ids if set(ids) <= set(asked) else {}
    at = (base.load(path) or {}).get("at") if ids else base.now().isoformat()
    for key, (kind, start, end) in zip(asked, wanted, strict=True):
        if key in ids:
            continue
        status, doc, why = c.ask("POST", f"{PATH}/reports", {"reportType": kind, "marketplaceIds": [c.market.id],
                                                             **({"reportOptions": options} if options else {}),
                                                             **({"dataStartTime": start} if start else {}), **({"dataEndTime": end} if end else {})})
        if status != 202 or not isinstance(doc, dict) or not doc.get("reportId"):
            raise Refusal("report_refused", f"Amazon did not take the order for {kind}: {why}", f"{CLI} doctor --account --json")
        ids[key] = doc["reportId"]
        base.save(path, {"at": at, "ids": ids})
    got: dict = {}
    until = c.clock() + WAIT_S
    while True:
        for key in asked:
            if key in got:
                continue
            doc = c.read(f"{PATH}/reports/{ids[key]}")
            state = doc.get("processingStatus")
            if state == "DONE":
                got[key] = take(c, c.read(f"{PATH}/documents/{doc['reportDocumentId']}"))
            elif state == "CANCELLED" and may_be_empty:
                got[key] = b""
            elif state in ("CANCELLED", "FATAL"):
                path.unlink(missing_ok=True)
                raise Refusal("report_failed", f"Amazon did not make {key}: {state}", again)
        if len(got) == len(set(asked)):
            path.unlink(missing_ok=True)
            return [got[key] for key in asked]
        if c.clock() >= until:
            raise Refusal("reports_not_ready", f"Amazon is still making {len(set(asked)) - len(got)} reports; they are kept, run the same command again later", again)
        c.sleep(POLL_S)
