"""Creating tasks (SPEC §3), the same way from the command line and from the UI."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..domain.task import Delivery, Task, new_task_id
from ..ports import GitHub

CLEANUPS = ("keep", "archive", "delete")
PROVIDERS = ("chatgpt", "gemini", "claude")  # S3.3g


def _cleanup(value: str | None) -> str:
    if value and value not in CLEANUPS:
        raise ValueError(f"cleanup is one of {', '.join(CLEANUPS)}, not {value}")
    return value or "keep"


def _provider(options: WorkOptions) -> str:
    """S3.3g: a known provider, and nothing asked of Gemini or Claude that they cannot do."""
    if options.provider not in PROVIDERS:
        raise ValueError(f"provider is one of {', '.join(PROVIDERS)}, not {options.provider}")
    if options.provider != "chatgpt":
        asked = [n for n in ("project", "model", "thinking") if getattr(options, n)]
        if asked:
            raise ValueError(f"{options.provider} supports no {' or '.join(asked)}")
    return options.provider


@dataclass(frozen=True)
class WorkOptions:
    provider: str = "chatgpt"  # S3.3g
    browser: str | None = None
    fork: bool = False
    ready: bool = False
    base: str | None = None
    chat_url: str | None = None
    commit_style: str = "house"
    allowed_terms: tuple[str, ...] = ()  # S7.3
    local_tests: bool = False  # S7.4
    test_command: str | None = None
    patch: bool = False  # S3.8
    resign: bool = False  # S3.9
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
            provider=text("provider") or "chatgpt",
            browser=text("browser"),
            fork=bool(data.get("fork")),
            ready=bool(data.get("ready")),
            base=text("base"),
            chat_url=text("chat_url"),
            commit_style=text("commit_style") or "house",
            local_tests=bool(data.get("local_tests")),
            test_command=text("test_command"),
            patch=bool(data.get("patch")),
            model=text("model"),
            thinking=thinking.lower() if thinking else None,
            project=text("project"),
            cleanup=_cleanup(text("cleanup")),
            park=bool(data.get("park")),
        )


class TaskFactory:
    KEEP = 600.0  # U4a: seconds a repository's facts are kept

    def __init__(self, github: GitHub, now: Any) -> None:
        self.github = github
        self.now = now
        self._known: dict[tuple[str, str], tuple[float, Any]] = {}

    def _ask(self, what: str, repo: str, ask: Any) -> Any:
        """GitHub's answer about a repository, asked once per KEEP seconds (U4a)."""
        hit = self._known.get((what, repo))
        if hit and self.now() - hit[0] < self.KEEP:
            return hit[1]
        value = ask(repo)
        self._known[(what, repo)] = (self.now(), value)
        return value

    def _task(self, repo: str, options: WorkOptions, **kw: Any) -> Task:
        provider = _provider(options)
        delivery, fork = Delivery.DIRECT, None
        if options.fork or not self._ask("push", repo, self.github.can_push):  # S3.2
            delivery, fork = Delivery.FORK, self._ask("fork", repo, self.github.ensure_fork)
        return Task(
            id=new_task_id(),
            repo=repo,
            created_at=self.now(),
            base=options.base or self._ask("base", repo, self.github.default_branch),  # S3.3
            delivery=delivery,
            fork=fork,
            provider=provider,
            browser=options.browser,
            chat_url=options.chat_url,
            ready_when_done=options.ready,
            commit_style=options.commit_style,
            allowed_terms=options.allowed_terms,
            local_tests=options.local_tests,
            test_command=options.test_command,
            patch=options.patch or provider != "chatgpt",  # S3.3g
            resign=options.resign,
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
