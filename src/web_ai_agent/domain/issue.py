"""An open issue as the UI lists it (SPEC §9 U2)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class IssueSummary:
    number: int
    title: str
    labels: tuple[str, ...]
    url: str
    created_at: str
    has_pr: bool
    label_colors: tuple[str, ...] = ()  # hex without '#', in the order of `labels`
    body: str = ""
    milestone: str = ""
    milestone_due: str = ""
