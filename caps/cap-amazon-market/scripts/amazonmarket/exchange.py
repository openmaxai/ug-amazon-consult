"""One contract file: checked against the protocol's schema, the mark line, one JSON document, written once into the exchange folder
(protocol 3.5) or to `--out`."""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import store
from .base import PACK, PROTOCOL, Refusal
from contract_check import validate  # noqa: E402  (base puts the protocol's tools on the path)

HUB_ENV = "UG_HUB_DIR"


def schema(contract: str) -> dict:
    name, _, major = contract.partition("/")
    return json.loads((PROTOCOL / "contracts" / f"{name}-{major}.schema.json").read_text("utf-8"))


def render(contract: str, doc: dict) -> bytes:
    s = schema(contract)
    found = validate(doc, s, s)
    if found:
        raise ValueError(f"the document does not fit {contract}: {'; '.join(found[:3])}")      # a bug of the pack: exit 1
    return f"# {contract}\n{json.dumps(doc, ensure_ascii=False, sort_keys=True, indent=1)}\n".encode()


def _same(a: bytes, b: bytes) -> bool:
    def body(x: bytes):
        d = json.loads(x.split(b"\n", 1)[1])
        return {k: v for k, v in d.items() if k != "produced_at"}
    return body(a) == body(b)


def write(contract: str, doc: dict, day: str, out: str | None, hub: str | None, partition: str) -> dict:
    data = render(contract, doc)
    if out:
        return store.put(Path(out).expanduser().resolve(), data)
    hub = (hub or os.environ.get(HUB_ENV, "")).strip()
    if not hub:
        raise Refusal("no_destination", f"Neither --out, --hub nor {HUB_ENV} says where the file goes", [f"export {HUB_ENV}=<the client hub>"])
    name, _, major = contract.partition("/")
    folder = Path(hub).expanduser().resolve() / "exchange" / name / major
    base = f"{PACK}.{partition}"                                  # a partitioned contract: protocol 3.5, `<producer>.<partition>`
    have = [p for d in [base, *[f"{base}-r{n:02d}" for n in range(2, 100)]] if (p := folder / d / f"{day}.json").is_file()]
    if have and _same(have[-1].read_bytes(), data):
        return store.put(have[-1], have[-1].read_bytes())
    if len(have) >= 99:
        raise Refusal("revisions_used_up", f"{day} already has 99 files")
    return store.put(folder / (base if not have else f"{base}-r{len(have) + 1:02d}") / f"{day}.json", data)
