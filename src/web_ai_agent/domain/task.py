"""Tasks (SPEC §3): what to do, where, and how far it has come."""

from __future__ import annotations

import re
import secrets
from dataclasses import asdict, dataclass, replace
from enum import StrEnum
from typing import Any

_REPO = re.compile(r"^[\w.-]+/[\w.-]+$")
_ISSUE = re.compile(r"^([\w.-]+/[\w.-]+)#(\d+)$")


class TaskState(StrEnum):
    QUEUED = "queued"
    OPENING = "opening"
    PROMPTING = "prompting"
    WORKING = "working"
    REVIEWING = "reviewing"
    NEEDS_INPUT = "needs-input"
    PAUSED = "paused"
    DONE = "done"
    FAILED = "failed"

    @property
    def settled(self) -> bool:
        return self in (TaskState.DONE, TaskState.FAILED)

    @property
    def running(self) -> bool:
        return self in (
            TaskState.OPENING,
            TaskState.PROMPTING,
            TaskState.WORKING,
            TaskState.REVIEWING,
        )


class Delivery(StrEnum):
    DIRECT = "direct"
    FORK = "fork"


def parse_repo(value: str) -> str:
    if not _REPO.match(value):
        raise ValueError(f"not a repository (owner/name): {value!r}")
    return value


def parse_issue(value: str) -> tuple[str, int]:
    m = _ISSUE.match(value.strip())
    if not m:
        raise ValueError(f"not an issue (owner/name#number): {value!r}")
    return m.group(1), int(m.group(2))


def new_task_id() -> str:
    return "t" + secrets.token_hex(3)


def slug(text: str, limit: int = 40) -> str:
    words = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return words[:limit].rstrip("-") or "change"


@dataclass(frozen=True)
class Event:
    at: float
    state: str
    reason: str


@dataclass(frozen=True)
class Task:
    """One unit of work. Immutable: every change makes a new value (`dataclasses.replace`)."""

    id: str
    repo: str
    created_at: float
    issue: int | None = None
    issue_title: str = ""
    issue_text: str = ""
    base: str = "main"
    delivery: Delivery = Delivery.DIRECT
    fork: str | None = None
    provider: str = "chatgpt"
    browser: str | None = None
    chat_url: str | None = None
    model: str | None = None
    thinking: str | None = None
    project: str | None = None  # S3.3b
    cleanup: str = "keep"  # S3.3c: keep | archive | delete
    park: bool = False  # S3.3f: close the tab while the answer runs (S5.13)
    ready_when_done: bool = False
    commit_style: str = "house"
    allowed_terms: tuple[str, ...] = ()
    local_tests: bool = False  # S7.4: run the pull request's tests on this machine
    patch: bool = False  # S3.8: the chat sends a patch; WebAiAgent pushes and opens the PR
    resign: bool = False  # S3.9: rebuild the chat's unsigned commits once, signed
    test_command: str | None = None  # S7.4: else read from the repository's guides

    state: TaskState = TaskState.QUEUED
    paused_from: TaskState | None = None
    paused_until: float | None = None
    reason: str = ""
    history: tuple[Event, ...] = ()

    # Session (SPEC §5)
    tab: int | None = None
    session_url: str | None = None
    last_message: str = ""
    sent_at: float | None = None
    answer_at_send: str = ""
    begun_at_send: str = ""  # S5.5a
    resent: bool = False
    seen_generating: bool = False
    generating_since: float | None = None
    idle_since: float | None = None
    loading_since: float | None = None
    reloaded_at: float | None = None
    recoveries: int = 0
    nudges: int = 0
    full_chats: int = 0  # S5.14
    loading_waits: int = 0  # S5.11a
    reviews: int = 0
    backoff_until: float | None = None
    parked_until: float | None = None  # S5.13: no tab until then
    backoff: float = 0.0

    # Result
    pr: str | None = None
    pr_draft: bool | None = None
    checks: tuple[int, int, int] = (0, 0, 0)  # passed, pending, failed at the last review
    question: str | None = None
    pending_answer: str | None = None
    findings: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    resigned: str = ""  # S3.9: what came of it; set once it was tried
    review_started_at: float | None = None
    explanation: str | None = None  # S3.3e: the chat's own account of a failure
    explain_asked_at: float | None = None

    @property
    def label(self) -> str:
        return f"{self.repo}#{self.issue}" if self.issue else f"{self.repo} ({self.issue_title})"

    @property
    def branch_hint(self) -> str:
        name = slug(self.issue_title or self.issue_text[:60])
        return f"feature/{self.issue}-{name}" if self.issue else f"feature/{name}"

    @property
    def head_repo(self) -> str:
        return self.fork if self.delivery is Delivery.FORK and self.fork else self.repo

    def moved(self, state: TaskState, reason: str, now: float) -> Task:
        """The task in a new state, the change appended to its history (S3.5)."""
        return replace(
            self,
            state=state,
            reason=reason,
            history=(*self.history, Event(now, state.value, reason)),
        )

    @property
    def removable(self) -> bool:
        """S3.5c: it never opened a chat."""
        before = (TaskState.QUEUED, TaskState.OPENING)
        if self.session_url is not None:
            return False
        return self.state is TaskState.QUEUED or (
            self.state is TaskState.PAUSED and self.paused_from in before
        )

    def continued(self, now: float, why: str) -> Task:
        """A task whose chat is full as a fresh attempt in a new chat (S5.14)."""
        return replace(self.retried(now, why), full_chats=self.full_chats + 1)

    def retried(self, now: float, why: str = "retried") -> Task:
        """A failed task as a fresh attempt (S3.5a): a new chat; its identity, options, history and
        pull request stay."""
        fresh = Task(id=self.id, repo=self.repo, created_at=self.created_at)
        keep = {
            f: getattr(self, f)
            for f in (
                "issue",
                "issue_title",
                "issue_text",
                "base",
                "delivery",
                "fork",
                "provider",
                "browser",
                "chat_url",
                "model",
                "thinking",
                "project",
                "cleanup",
                "park",
                "ready_when_done",
                "commit_style",
                "allowed_terms",
                "local_tests",
                "test_command",
                "patch",
                "resign",
                "history",
                "pr",
            )
        }
        return replace(fresh, **keep).moved(TaskState.QUEUED, why, now)

    def sent(
        self, message: str, last_answer: str, now: float, *, resend: bool = False, begun: str = ""
    ) -> Task:
        """A message went into the session: the answer to beat (the newest one before it, and the
        last one begun) and the clocks restart."""
        return replace(
            self,
            last_message=message,
            sent_at=now,
            answer_at_send=last_answer,
            begun_at_send=begun,
            resent=resend,
            seen_generating=False,
            generating_since=None,
            idle_since=None,
            loading_since=None,
            reloaded_at=None,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(data: dict[str, Any]) -> Task:
        d = dict(data)
        d["state"] = TaskState(d["state"])
        d["delivery"] = Delivery(d["delivery"])
        if d.get("paused_from"):
            d["paused_from"] = TaskState(d["paused_from"])
        d["history"] = tuple(Event(**e) for e in d.get("history", ()))
        for key in ("findings", "notes", "allowed_terms"):
            d[key] = tuple(d.get(key, ()))
        d["checks"] = tuple(d.get("checks", (0, 0, 0)))
        known = Task.__dataclass_fields__
        return Task(**{k: v for k, v in d.items() if k in known})
