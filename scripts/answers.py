"""The client's yes or no to a question of this role (p4_C8, p5_D3): only their own words, in their own chat, count."""

from __future__ import annotations

import re

YES, NO = ("同意", "yes", "approve"), ("不同意", "no", "reject")


def verdict(data: dict, step: str) -> bool | None:
    """True or False for a plain yes or no, None for anything else."""
    if isinstance(data.get("yes"), bool):
        return data["yes"]
    text = re.sub(r"#[a-z2-7]{6}", "", str(data.get(step) or "").lower()).strip(" \n。.!！")
    return True if text in YES else False if text in NO else None


def own_word(heard: dict, step: str):
    """The check of an answer: what the agent hands in is what the client wrote."""
    def check(ask, data):
        own = verdict({step: heard.get(ask["code"])}, step)
        if own is None:
            return "The client has to write the code and 同意 or 不同意, nothing else, in their own chat; ask the client what they want."
        return None if verdict(data, step) is own else f"The client wrote {'同意' if own else '不同意'}; hand in exactly that."
    return check
