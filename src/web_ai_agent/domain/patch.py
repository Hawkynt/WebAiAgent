"""Patch delivery (SPEC S3.8): the patch in a chat's answer, made the owner's. Pure."""

from __future__ import annotations

import re
from collections.abc import Iterable

from .transcript import Block, Kind

MAX_PATCH = 500_000
_FENCE = re.compile(r"```[^\n]*\n(.*?)```", re.DOTALL)
_FROM = re.compile(r"^From: .*$", re.MULTILINE)
_HOUSE = re.compile(r"^[+\-*#!] ")


def extract_patch(blocks: Iterable[Block]) -> str | None:
    """The last code block that holds a `diff --git`, within the size limit."""
    found: str | None = None
    for b in blocks:
        texts = [b.text] if b.kind is Kind.CODE else [m.group(1) for m in _FENCE.finditer(b.text)]
        for text in texts:
            if "diff --git " in text:
                found = text
    if found is None or len(found) > MAX_PATCH:
        return None
    return found if found.endswith("\n") else found + "\n"


def is_series(patch: str) -> bool:
    """A `git format-patch` series (mail headers) rather than a plain diff."""
    return patch.lstrip().startswith("From ") and "\nSubject: " in patch


def own_series(patch: str, name: str, email: str) -> str:
    """The series with every commit's author replaced by the owner (only the mail headers)."""
    out, header = [], False
    for line in patch.splitlines(keepends=True):
        if line.startswith("From ") and not line.startswith("From: "):
            header = True
        elif header and line.strip() == "":
            header = False
        elif header and _FROM.match(line.rstrip("\n")):
            line = f"From: {name} <{email}>\n"
        out.append(line)
    return "".join(out)


def subject_of(summary: str) -> str:
    """A commit subject in the house style for a plain diff's one commit."""
    text = summary.strip().splitlines()[0].strip() if summary.strip() else ""
    if not text:
        return "* change from the chat"
    return text if _HOUSE.match(text) else f"* {text}"
