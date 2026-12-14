"""Creating tasks (SPEC §3), the same way from the command line and from the UI."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..domain.task import Delivery, Task, new_task_id
from ..ports import GitHub

CLEANUPS = ("keep", "archive", "delete")


def _cleanup(value: str | None) -> str:
    if value and value not in CLEANUPS:
        raise ValueError(f"cleanup is one of {', '.join(CLEANUPS)}, not {value}")
    return value or "keep"


@dataclass(frozen=True)
class WorkOptions:
    browser: str | None = None
    fork: bool = False
    ready: bool = False
    base: str | None = None
    chat_url: str | None = None
    commit_style: str = "house"
    model: str | None = None
    thinking: str | None = None
    project: str | None = None
    cleanup: str = "keep"
    park: bool = False

    @staticmethod
    def from_json(data: dict[str, Any]) -> WorkOptions:
        def text(key: str) -> str | None:
            value = str(data.get(key) or "").strip()
            return value or None

        thinking = text("thinking")
        return WorkOptions(
            browser=text("browser"),
            fork=bool(data.get("fork")),
            ready=bool(data.get("ready")),
            base=text("base"),
            chat_url=text("chat_url"),
            commit_style=text("commit_style") or "house",
            model=text("model"),
            thinking=thinking.lower() if thinking else None,
            project=text("project"),
            cleanup=_cleanup(text("cleanup")),
            park=bool(data.get("park")),
        )


class TaskFactory:
    def __init__(self, github: GitHub, now: Any) -> None:
        self.github = github
        self.now = now

    def _task(self, repo: str, options: WorkOptions, **kw: Any) -> Task:
        delivery, fork = Delivery.DIRECT, None
        if options.fork or not self.github.can_push(repo):  # S3.2
            delivery, fork = Delivery.FORK, self.github.ensure_fork(repo)
        return Task(
            id=new_task_id(),
            repo=repo,
            created_at=self.now(),
            base=options.base or self.github.default_branch(repo),  # S3.3
            delivery=delivery,
            fork=fork,
            browser=options.browser,
            chat_url=options.chat_url,
            ready_when_done=options.ready,
            commit_style=options.commit_style,
            model=options.model,
            thinking=options.thinking,
            project=options.project,
            cleanup=options.cleanup,
            park=options.park,
            **kw,
        )

    def for_issue(self, repo: str, number: int, options: WorkOptions, title: str = "") -> Task:
        if not title:
            title, _ = self.github.issue(repo, number)
        return self._task(repo, options, issue=number, issue_title=title)

    def for_text(
        self, repo: str, text: str, options: WorkOptions, title: str = "", file: bool = False
    ) -> Task:
        """A text issue (S3.4): filed on GitHub first when `file`."""
        title = title.strip() or text.strip().splitlines()[0][:80]
        if file:
            number = self.github.file_issue(repo, title, text)
            return self._task(repo, options, issue=number, issue_title=title)
        return self._task(repo, options, issue_title=title, issue_text=text)
