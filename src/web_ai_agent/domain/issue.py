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


@dataclass(frozen=True)
class IssueNow:
    """An issue as it stands right before a chat works on it (S3.5b)."""

    open: bool
    comments_at: tuple[str, ...] = ()  # ISO 8601 UTC times, as GitHub gives them
    prs: tuple[str, ...] = ()  # open pull requests that reference it

    def comments_since(self, iso: str) -> int:
        return sum(at > iso for at in self.comments_at)
