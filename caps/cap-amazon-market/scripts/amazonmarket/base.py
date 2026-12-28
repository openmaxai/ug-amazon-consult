"""What every module here shares: the protocol package, the pack's names, the refusal."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import ug_protocol  # the protocol package: scripts/ug_protocol in a release, .venv (uv.lock) in a checkout

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL = ug_protocol.ROOT
ug_protocol.tools_on_path()     # the protocol's checker is also the run-time validator (stdlib)
PACK = "amazon-market"
BIN = "openmax-amazon-market"


class Refusal(Exception):
    """A refusal the pack recognises (protocol 12.9): exit 2, `code` is what a caller branches on."""

    def __init__(self, code: str, error: str, next_: list[str] | None = None, **params):
        super().__init__(error)
        self.code, self.error, self.next, self.params = code, error, next_ or [], params


def now() -> datetime:
    return datetime.now(timezone.utc)
