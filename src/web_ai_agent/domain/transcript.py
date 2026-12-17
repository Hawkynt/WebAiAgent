"""A copy of a conversation, kept once its chat is gone (SPEC S3.3d, §6.6)."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class Role(StrEnum):
    PROMPT = "prompt"
    ANSWER = "answer"
    ACTIVITY = "activity"


class Kind(StrEnum):
    TEXT = "text"
    HEADING = "heading"
    LIST = "list"
    TABLE = "table"
    QUOTE = "quote"
    CODE = "code"


@dataclass(frozen=True)
class Block:
    kind: Kind
    text: str
    lang: str = ""


@dataclass(frozen=True)
class Entry:
    role: Role
    blocks: tuple[Block, ...]


def strip_code_chrome(text: str, lang: str) -> str:
    """A code block's text without the label and controls ChatGPT draws above the code."""
    lines = text.split("\n")
    chrome = {lang.lower(), "code", "run", "copy", "copy code"} - {""}
    while lines and lines[0].strip().lower() in chrome:
        lines.pop(0)
    return "\n".join(lines)


def to_json(entries: list[Entry]) -> list[dict[str, Any]]:
    return [
        {
            "role": e.role.value,
            "blocks": [{"kind": b.kind.value, "text": b.text, "lang": b.lang} for b in e.blocks],
        }
        for e in entries
    ]


def from_json(data: list[dict[str, Any]]) -> list[Entry]:
    return [
        Entry(
            Role(e["role"]),
            tuple(
                Block(Kind(b["kind"]), str(b["text"]), str(b.get("lang", ""))) for b in e["blocks"]
            ),
        )
        for e in data
    ]
