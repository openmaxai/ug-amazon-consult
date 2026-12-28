"""`doctor`: the protocol package holds the contracts this pack gives, the data folder is writable. A key that is not there is said, not
failed: only a paid read needs one."""

from __future__ import annotations

import os
import tempfile
import tomllib

from . import connector, sellersprite, store
from .base import PROTOCOL, ROOT, Refusal


def run() -> list[dict]:
    declared = tomllib.loads((ROOT / "skill-pack.toml").read_text("utf-8"))["contracts"]["provides"]
    missing = [c for c in declared if not (PROTOCOL / "contracts" / f"{c.replace('/', '-')}.schema.json").is_file()]
    version = (PROTOCOL / "VERSION").read_text("utf-8").strip()
    try:
        folder = store.data_dir()
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=folder):
            pass
        data = (True, "writable")
    except (Refusal, OSError) as e:
        data = (False, str(e))
    keyed = bool(os.environ.get(sellersprite.KEY_ENV, "").strip())
    return [{"id": "protocol", "ok": not missing, "detail": f"ug-protocol {version}" + (f", no schema for {', '.join(missing)}" if missing else "")},
            {"id": "data_dir", "ok": data[0], "detail": data[1]},
            {"id": "sellersprite_key", "ok": True, "detail": "set" if keyed else f"{sellersprite.KEY_ENV} is not set: pull sellersprite " + (f"reads through the platform's connector {connector.app()}" if connector.there() else "needs it, this host has no OpenMax connector"), "set": keyed}]
