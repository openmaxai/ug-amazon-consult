"""问客户之前先看确认记录：本岗位要问的事在 facts.yaml，有确认记录的不再问。"""

from __future__ import annotations

import pathlib

TABLE = pathlib.Path(__file__).resolve().parents[2] / "facts.yaml"


def unanswered(step: str, records: list[dict], market: str | None = None, entity: str | None = None, table: dict | None = None) -> list[str]:
    """`step` 这一步还要问的事实键。`records` 是确认记录（client.facts/1 的 entry）。
    带市场的记录只答那个市场，不带市场的答全部；按 entity 记的事实只认同一个 entity。"""
    if table is None:
        import yaml

        table = yaml.safe_load(TABLE.read_text(encoding="utf-8"))["facts"]
    known = {r["key"] for r in records if r.get("market") in (None, market) and r.get("entity") in (None, entity)}
    return [key for key, fact in table.items() if step in fact.get("asked_by", ()) and key not in known]
