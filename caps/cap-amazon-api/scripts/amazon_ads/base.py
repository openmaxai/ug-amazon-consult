"""Names, refusals, the pack's data folder, and a contract's document as a file (protocol 3.5, 12.9)."""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path

import ug_protocol

ug_protocol.tools_on_path()                   # the protocol's checker is also the run-time validator (stdlib)
import contract_rules  # noqa: E402
from contract_check import check_document  # noqa: E402

PACK, CLI = "amazon-api", "openmax-amazon-api"
DATA_ENV, HUB_ENV = "AMAZONAPI_DATA_DIR", "UG_HUB_DIR"
WRITTEN = re.compile(rb'^ "produced_at": "[^"\n]*",?\n', re.M)


class Refusal(Exception):
    """A refusal the pack recognises (protocol 12.9): exit 2, `code` is what a caller branches on."""

    def __init__(self, code: str, error: str, next_: str = "", **more):
        super().__init__(error)
        self.code, self.error, self.next, self.more = code, error, next_, more


def now() -> datetime:
    return datetime.now(UTC)


def data_dir() -> Path:
    folder = os.environ.get(DATA_ENV, "").strip()
    if not folder:
        raise Refusal("no_data_dir", f"{DATA_ENV} is not set", f"{CLI} doctor --json")
    return Path(folder).expanduser().resolve()


def save(path: Path, doc: dict) -> None:
    """The pack's own file, replaced whole."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        f.write(json.dumps(doc, ensure_ascii=False, indent=1) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    folder = os.open(path.parent, os.O_RDONLY)    # the name too is on the disk
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def load(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


@functools.cache
def schema(cid: str) -> dict:
    return json.loads((ug_protocol.CONTRACTS / f"{cid.replace('/', '-')}.schema.json").read_text(encoding="utf-8"))


def problems(cid: str, text: str) -> list[str]:
    """What a file of this contract breaks: the mark line, the schema, the rules a schema cannot say."""
    return check_document(text, cid, schema(cid)) or contract_rules.problems(cid, json.loads(text.partition("\n")[2]))


def _same(path: Path, data: bytes) -> bool:
    """The file says the same; when it was written does not count."""
    return path.is_file() and WRITTEN.sub(b"", path.read_bytes(), count=1) == WRITTEN.sub(b"", data, count=1)


def _put(path: Path, data: bytes) -> dict:
    """A file written once: the same document already there stays, another one is refused."""
    if path.exists():
        if not _same(path, data):
            raise Refusal("file_exists", f"{path} holds another document: a file is written once")
        data, written = path.read_bytes(), False
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        tmp.write_bytes(data)
        os.link(tmp, path)
        tmp.unlink()
        written = True
    return {"path": str(path), "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "written": written}


def deliver(cid: str, doc: dict, part: str, day: str, out: str | None) -> dict:
    """To `out`, or into the exchange folder: another text of the same day is a revision (-r02)."""
    doc = {"producer": PACK, "produced_at": now().isoformat(timespec="seconds"), **doc}
    text = f"# {cid}\n{json.dumps(doc, ensure_ascii=False, indent=1)}\n"
    if found := problems(cid, text):
        raise ValueError(f"the document does not fit {cid}: {'; '.join(found[:3])}")      # a bug of the pack: exit 1
    data = text.encode()
    if out:
        return _put(Path(out).expanduser().resolve(), data)
    hub = os.environ.get(HUB_ENV, "").strip()
    if not hub:
        raise Refusal("no_destination", f"Neither --out nor {HUB_ENV} says where the file goes", f"{CLI} export {cid} --out FILE")
    folder = Path(hub).expanduser().resolve() / "exchange" / cid
    for n in range(1, 100):
        path = folder / f"{PACK}.{part}{f'-r{n:02d}' if n > 1 else ''}" / f"{day}.json"
        following = folder / f"{PACK}.{part}-r{n + 1:02d}" / f"{day}.json"
        if not path.exists() or (not following.exists() and _same(path, data)):
            return _put(path, data)
    raise Refusal("revisions_used_up", f"{day} already has 99 files")
