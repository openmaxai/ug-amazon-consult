"""The pack's own data: `<AMAZON_MARKET_DATA_DIR>/raw/<source>/`, one file per read, written once and never replaced. There is no
database: an export reads these files, so a better reading of a field never needs a new paid read."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from .base import Refusal

DATA_ENV = "AMAZON_MARKET_DATA_DIR"


def data_dir() -> Path:
    folder = os.environ.get(DATA_ENV, "").strip()
    if not folder:
        raise Refusal("no_data_dir", f"{DATA_ENV} is not set", [f"export {DATA_ENV}=<this pack's data folder>"], env=DATA_ENV)
    return Path(folder).expanduser().resolve()


def put(path: Path, data: bytes) -> dict:
    """A file written once: the same bytes already there are a no-op, other bytes are refused."""
    sha = hashlib.sha256(data).hexdigest()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    try:
        os.link(tmp, path)
        written = True
    except FileExistsError:
        if path.read_bytes() != data:
            raise Refusal("file_exists", f"{path} holds another document: a file is written once", path=str(path)) from None
        written = False
    finally:
        tmp.unlink()
    return {"path": str(path), "sha256": sha, "bytes": len(data), "written": written}


def path_of(source: str, name: str) -> Path:
    return data_dir() / "raw" / source / name


def save(source: str, name: str, doc: dict) -> dict:
    return put(path_of(source, name), (json.dumps(doc, ensure_ascii=False, indent=1) + "\n").encode())


def docs(source: str, day: str) -> list[dict]:
    """The kept reads of one source dated on or before `day`."""
    folder = data_dir() / "raw" / source          # an export never creates the folder
    out = []
    for p in sorted(folder.glob("*.json") if folder.is_dir() else []):
        try:
            d = json.loads(p.read_text("utf-8"))
        except ValueError:
            raise Refusal("raw_unreadable", f"{p} is not JSON: move it away and read again", path=str(p)) from None
        if d["day"] <= day:
            out.append(d)
    return out
