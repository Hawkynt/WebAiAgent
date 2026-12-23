"""Re-signing the chat's own unmerged branch (SPEC S3.9): which commits, with what message. Pure."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .patch import subject_of
from .review import PullRequestFacts
from .task import Task

_KEPT = re.compile(r"^(?:[+\-*#!] \S|(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?|refs?) #\d)", re.I)


@dataclass(frozen=True)
class Rebuild:
    """The commits to make again, oldest first, as (id, new message); `head` is the last one."""

    head: str
    commits: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class LeftAlone:
    why: str


def house_message(message: str) -> str:
    """The subject with a house prefix; of the body only change lines and issue links."""
    subject, _, body = message.partition("\n")
    kept = [line.rstrip() for line in body.splitlines() if _KEPT.match(line)]
    return "\n".join([subject_of(subject), *([""] if kept else []), *kept]) + "\n"


def plan(pr: PullRequestFacts, task: Task) -> Rebuild | LeftAlone | None:
    """What to rebuild; None when every commit is signed already."""
    first = next((i for i, c in enumerate(pr.commits) if not c.signed), None)
    if first is None:
        return None
    if pr.repo.lower() != task.repo.lower():
        return LeftAlone(f"the pull request belongs to {pr.repo}")
    if pr.head_repo.lower() != task.head_repo.lower():
        return LeftAlone(f"the branch lives in {pr.head_repo}")
    if pr.head_branch in ("", "main", "master", pr.base, task.base):
        return LeftAlone(f"{pr.head_branch or 'it'} is not a feature branch")
    todo = pr.commits[first:]
    if any(c.signed for c in todo):
        return LeftAlone("a signed commit follows an unsigned one")
    house = task.commit_style == "house"
    return Rebuild(
        head=todo[-1].sha,
        commits=tuple((c.sha, house_message(c.message) if house else c.message) for c in todo),
    )
