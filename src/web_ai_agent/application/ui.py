"""What the local UI does (SPEC §9), apart from HTTP."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from ..domain.task import Task, TaskState, parse_repo
from ..domain.view import STATE_LOOK, task_row
from ..ports import GitHub, Repos, Store
from . import control
from .tasks import TaskFactory, WorkOptions


class UiService:
    def __init__(
        self,
        store: Store,
        repos: Repos,
        github: GitHub,
        factory: TaskFactory,
        post: Callable[[Callable[[], None]], None],
        now: Callable[[], float],
        info: Callable[[], dict[str, Any]] | None = None,
    ) -> None:
        self.store = store
        self.repos = repos
        self.github = github
        self.factory = factory
        self.post = post  # hands a change to the supervisor's thread (U8)
        self.now = now
        self.info = info or dict  # supervisor status, browsers, banner

    # -- reading ---------------------------------------------------------------------------

    def state(self) -> dict[str, Any]:
        now = self.now()
        tasks = sorted(self.store.all(), key=lambda t: t.created_at, reverse=True)
        return {
            "now": now,
            "repos": self.repos.all(),
            "tasks": [task_row(t, now) for t in tasks],
            **self.info(),
        }

    def _in_flight(self) -> dict[tuple[str, int], Task]:
        return {
            (t.repo, t.issue): t
            for t in self.store.all()
            if t.issue is not None and not t.state.settled
        }

    def issues(self, repo: str) -> list[dict[str, Any]]:
        repo = parse_repo(repo)
        flying = self._in_flight()
        out = []
        for i in self.github.issue_summaries(repo):
            t = flying.get((repo, i.number))
            out.append(
                {
                    "repo": repo,
                    "number": i.number,
                    "title": i.title,
                    "labels": list(i.labels),
                    "url": i.url,
                    "created_at": i.created_at,
                    "has_pr": i.has_pr,
                    "task": None
                    if t is None
                    else {"id": t.id, "state": t.state.value, "emoji": STATE_LOOK[t.state][0]},
                }
            )
        return out

    # -- changing --------------------------------------------------------------------------

    def add_repo(self, repo: str) -> None:
        self.repos.add(parse_repo(repo.strip()))

    def remove_repo(self, repo: str) -> None:
        self.repos.remove(repo)

    def work(self, items: list[dict[str, Any]], options: dict[str, Any]) -> dict[str, list[str]]:
        """One task per basket item (U4); a bad item is reported and the others go on."""
        opts = WorkOptions.from_json(options)
        flying = self._in_flight()
        created: list[str] = []
        errors: list[str] = []
        for item in items:
            try:
                repo = parse_repo(str(item.get("repo", "")))
                number = item.get("number")
                if number is not None:
                    number = int(number)
                    if (repo, number) in flying:
                        busy = flying[(repo, number)]
                        raise ValueError(f"already in flight as {busy.id} ({busy.state.value})")
                    t = self.factory.for_issue(repo, number, opts, str(item.get("title") or ""))
                else:
                    text = str(item.get("text") or "").strip()
                    title = str(item.get("title") or "").strip()
                    if not text and not title:
                        raise ValueError("a text issue needs a title or a text")
                    t = self.factory.for_text(repo, text or title, opts, title)
                self.store.save(t)
                created.append(t.id)
            except Exception as e:
                errors.append(f"{item.get('repo')}#{item.get('number', 'text')}: {e}")
        return {"created": created, "errors": errors}

    def answer(self, task_id: str, text: str) -> None:
        t = self.store.load(task_id)
        if t.state is not TaskState.NEEDS_INPUT:
            raise ValueError(f"{t.id} does not wait for an answer ({t.state.value})")
        if not text.strip():
            raise ValueError("an empty answer")
        self.post(lambda: control.answer(self.store, task_id, text))

    def cancel(self, task_id: str) -> None:
        self.store.load(task_id)
        self.post(lambda: control.cancel(self.store, task_id, self.now()))

    def resume(self, task_id: str) -> None:
        self.store.load(task_id)
        self.post(lambda: control.resume(self.store, task_id, self.now()))
