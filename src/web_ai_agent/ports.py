"""What the application needs from the outside world. Adapters implement these; tests fake them."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Protocol

from .domain.issue import IssueNow, IssueSummary
from .domain.localtest import TestRun
from .domain.resign import Rebuild
from .domain.review import PullRequestFacts
from .domain.supervision import Observation
from .domain.task import Task
from .domain.transcript import Entry
from .domain.usage import Run


class BridgeUnreachable(Exception):
    """The bridge does not answer, or the browser is not connected (SPEC §6.1)."""


class NoBrowserChosen(BridgeUnreachable):
    """Several browsers are connected and the task names none (S5.9a)."""


class GitHubError(RuntimeError):
    """`gh` failed (S5.8)."""


class GitHubUnreachable(GitHubError):
    """`gh` could not reach GitHub: the network, not the request (S5.8)."""


class TabMissing(Exception):
    """The session's tab no longer exists."""


class ChatError(Exception):
    """The chat page did not do what was expected (a selector missed, a control never appeared)."""


class UsageLimited(ChatError):
    """The provider's usage limit stops a new chat (S5.10), until the time given if known."""

    def __init__(self, message: str, until: float | None = None) -> None:
        super().__init__(message)
        self.until = until


class Chat(Protocol):
    """One provider in one browser (SPEC §6)."""

    def open(self, url: str | None, say: str) -> int:
        """Open a new chat (or the given URL) in a new tab; wait for its composer; the tab id."""

    def enter_project(self, tab: int, project: str, say: str) -> None:
        """Start the chat in the provider's project of that name (S3.3b)."""

    def remove(self, tab: int, how: str, say: str) -> None:
        """Archive or delete the conversation in `tab` (S3.3c)."""

    def choose(self, tab: int, model: str | None, thinking: str | None, say: str) -> None:
        """Pick the provider's model and thinking effort; None keeps the current choice."""

    def attach_connector(self, tab: int, say: str, repo: str = "") -> None:
        """Attach the GitHub connector to the message being written; `repo` is the repository
        a provider imports into the chat (Gemini, §6.7)."""

    def send(self, tab: int, text: str, say: str, *, clear: bool = True) -> None:
        """Write the text into the composer and send it."""

    def observe(self, tab: int, say: str) -> Observation:
        """How the session looks now; never raises for tab-missing or unreachable."""

    def retry(self, tab: int, say: str) -> bool:
        """Use the provider's retry control; False when there is none."""

    def reload(self, tab: int, say: str) -> None: ...

    def reopen(self, url: str, say: str) -> int:
        """Open an existing session's URL in a new tab; the tab id."""

    def wait_shown(self, tab: int, say: str) -> None:
        """Wait until the reopened conversation in `tab` shows its messages."""

    def close(self, tab: int, say: str) -> None: ...

    def transcript(self, tab: int, say: str) -> list[Entry]:
        """The whole conversation shown in `tab` (S3.3d)."""

    def projects(self, say: str) -> list[str]:
        """The provider's project names (U4)."""


class GitHub(Protocol):
    def issue(self, repo: str, number: int) -> tuple[str, str]:
        """Title and body."""

    def issue_now(self, repo: str, number: int) -> IssueNow:
        """Open or closed, comment times, open pull requests that reference it (S3.5b)."""

    def default_branch(self, repo: str) -> str: ...

    def can_push(self, repo: str) -> bool: ...

    def ensure_fork(self, repo: str) -> str:
        """The owner's fork of the repository, created when missing."""

    def file_issue(self, repo: str, title: str, body: str) -> int: ...

    def pull_request(self, url: str) -> PullRequestFacts: ...

    def mark_ready(self, url: str) -> None: ...

    def issue_summaries(self, repo: str, label: str | None = None) -> list[IssueSummary]:
        """Open issues, oldest first, each marked when an open pull request references it."""

    def pr_for_issue(self, repo: str, issue: int, since: float) -> str | None:
        """The one open pull request opened since `since` that references `issue` (S4.5)."""

    def repo_names(self, owner: str = "") -> list[str]:
        """Repositories to suggest (U1)."""

    def open_issue_count(self, repo: str) -> int: ...

    def labelled_issues(
        self, repo: str, label: str, etag: str | None
    ) -> tuple[list[tuple[int, str]] | None, str | None]:
        """S3.7: the open issues carrying `label`, and the answer's ETag; `None` while the list is
        unchanged since `etag` (a 304, free of rate limit)."""
        ...

    def open_issues(self, repo: str, label: str | None, limit: int) -> list[tuple[int, str]]:
        """Open issues, oldest first, without those an open pull request already references."""


class Store(Protocol):
    def save(self, task: Task) -> None: ...

    def load(self, task_id: str) -> Task: ...

    def all(self) -> Iterable[Task]: ...

    def delete(self, task_id: str) -> None: ...


class Transcripts(Protocol):
    """Copies of conversations (S3.3d)."""

    def save(self, task_id: str, entries: list[Entry]) -> None: ...

    def load(self, task_id: str) -> list[Entry] | None: ...

    def has(self, task_id: str) -> bool: ...


class Repos(Protocol):
    """The repositories the UI offers (SPEC §9 U1)."""

    def all(self) -> list[str]: ...

    def add(self, repo: str) -> None: ...

    def remove(self, repo: str) -> None: ...


class Clock(Protocol):
    def now(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...


class LocalTests(Protocol):
    """S7.4: the tests of a pull request's head commit, run on this machine in the background."""

    def start(self, key: str, repo: str, branch: str, sha: str, command: str | None) -> None:
        """Begin a run for `key` at `sha` unless one is running or done."""
        ...

    def result(self, key: str, sha: str) -> TestRun | None:
        """The finished run, or `None` while it runs or has not begun."""
        ...


@dataclass(frozen=True)
class Delivered:
    """S3.8: what a delivered patch left: the pull request, its branch and head commit."""

    pr: str
    branch: str
    head: str


class PatchRejected(Exception):
    """S3.8: the patch did not apply on `ref` at commit `at`."""

    def __init__(self, error: str, ref: str, at: str) -> None:
        super().__init__(error)
        self.error, self.ref, self.at = error, ref, at


class SigningFailed(Exception):
    """S3.8: a commit could not be signed; nothing was pushed."""


class PatchDelivery(Protocol):
    """S3.8: apply a chat's patch, sign, push the branch and open the draft pull request."""

    def deliver(self, task: Task, patch: str, summary: str) -> Delivered: ...


class ResignRefused(Exception):
    """S3.9: the branch is not what was read, or cannot be rebuilt; nothing was pushed."""


class BranchSigner(Protocol):
    """S3.9: rebuild a branch's last commits, signed, and replace them on GitHub."""

    def resign(self, key: str, repo: str, branch: str, plan: Rebuild) -> None:
        """Raises ResignRefused or SigningFailed, with the branch as it was."""
        ...


class RunLedger(Protocol):
    """U11: where a settled task's ledger line goes."""

    def append(self, run: Run) -> None: ...
