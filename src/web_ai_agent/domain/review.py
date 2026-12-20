"""The local review of a pull request (SPEC §7)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .task import Delivery, Task

_PREFIX = re.compile(r"^[+\-*#!] \S")
_ATTRIBUTION = re.compile(
    r"co-authored-by:[^\n]*(chatgpt|openai|codex|claude|anthropic|copilot|gemini|\bai\b)"
    r"|generated (with|by)\b",
    re.IGNORECASE,
)
_TERM = re.compile(r"\b(chatgpt|openai|codex|claude|copilot|gemini)\b", re.IGNORECASE)
_TEST = re.compile(r"test|spec", re.IGNORECASE)


@dataclass(frozen=True)
class Commit:
    sha: str
    subject: str
    message: str
    signed: bool


@dataclass(frozen=True)
class Check:
    name: str
    state: str  # pass | fail | pending | skipped


@dataclass(frozen=True)
class PullRequestFacts:
    url: str
    repo: str
    state: str  # OPEN | MERGED | CLOSED
    is_draft: bool
    base: str
    head_repo: str
    head_branch: str
    title: str
    body: str
    commits: tuple[Commit, ...]
    files: tuple[str, ...]
    checks: tuple[Check, ...]


@dataclass(frozen=True)
class ReviewResult:
    blocking: tuple[str, ...]
    notes: tuple[str, ...]
    pending: bool


def _references(body: str, issue: int) -> bool:
    return re.search(rf"#{issue}\b", body) is not None


def review(pr: PullRequestFacts, task: Task) -> ReviewResult:
    blocking: list[str] = []
    notes: list[str] = []

    if pr.repo.lower() != task.repo.lower():
        blocking.append(f"the pull request belongs to {pr.repo}, not to {task.repo}")
    if pr.state == "CLOSED":
        blocking.append("the pull request was closed without merging: reopen it or open a new one")
    if pr.base != task.base:
        blocking.append(f"the base branch is {pr.base}; it must be {task.base}")
    want_head = task.fork if task.delivery is Delivery.FORK and task.fork else task.repo
    if pr.head_repo.lower() != want_head.lower():
        blocking.append(f"the branch lives in {pr.head_repo}; it must be in {want_head}")
    if task.issue and not _references(pr.body, task.issue):
        blocking.append(
            f"the pull request body does not reference #{task.issue} (Closes #{task.issue})"
        )

    if task.commit_style == "house":
        for c in pr.commits:
            if not _PREFIX.match(c.subject):
                blocking.append(
                    f"commit {c.sha[:7]} subject {c.subject!r} does not start with + - * # ! "
                    "and a space"
                )
    allowed = {term.casefold() for term in task.allowed_terms}
    traces = [
        where
        for where, text in (
            ("title", pr.title),
            ("body", pr.body),
            ("branch", pr.head_branch),
            *((f"commit {c.sha[:7]}", c.message) for c in pr.commits),
        )
        if _ATTRIBUTION.search(text)
        or any(m.group().casefold() not in allowed for m in _TERM.finditer(text))
    ]
    if traces:
        blocking.append(
            "remove prohibited AI traces (unallowed names, Co-Authored-By, 'Generated with') "
            "from: " + ", ".join(traces)
        )
    if pr.files and not any(_TEST.search(f) for f in pr.files):
        blocking.append("no test was added or changed: write the failing test first (TDD)")

    failed = [c.name for c in pr.checks if c.state == "fail"]
    if failed:
        blocking.append("these checks failed: " + ", ".join(failed) + "; read their logs and fix")
    pending = any(c.state == "pending" for c in pr.checks)

    unsigned = [c.sha[:7] for c in pr.commits if not c.signed]
    if unsigned:
        notes.append(f"commits not signed: {', '.join(unsigned)} (a squash merge signs the result)")
    return ReviewResult(tuple(blocking), tuple(notes), pending)


def check_counts(pr: PullRequestFacts) -> tuple[int, int, int]:
    """Passed, pending and failed checks; skipped ones are not counted."""
    states = [c.state for c in pr.checks]
    return states.count("pass"), states.count("pending"), states.count("fail")
