"""Watch mode (SPEC S3.7): newly labelled issues become tasks; an idle label costs no rate limit."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from ..domain.task import Task
from ..domain.watch import fresh
from ..ports import GitHub, GitHubError, Store
from .tasks import TaskFactory, WorkOptions

INTERVAL = 120.0  # seconds between looks at a label


class Watcher:
    def __init__(self, github: GitHub, store: Store, factory: TaskFactory) -> None:
        self.github = github
        self.store = store
        self.factory = factory
        self.etags: dict[tuple[str, str], str | None] = {}

    def poll(self, watches: dict[str, tuple[str, WorkOptions]]) -> list[Task]:
        """The tasks to create now; the caller saves them (on the supervisor's thread, U8)."""
        made: list[Task] = []
        for repo, (label, options) in watches.items():
            key = (repo, label)
            issues, self.etags[key] = self.github.labelled_issues(repo, label, self.etags.get(key))
            if issues is None:
                continue  # unchanged since the last look
            for number, title in fresh(repo, issues, [*self.store.all(), *made]):
                if self.github.issue_now(repo, number).prs:
                    continue  # an open pull request already references it
                made.append(self.factory.for_issue(repo, number, options, title))
        return made


def watches_from(raw: dict[str, Any]) -> dict[str, tuple[str, WorkOptions]]:
    """The page's saved watches (S3.7) as labels and options; a watch without a label is none."""
    found = {}
    for repo, w in raw.items():
        label = str((w or {}).get("label") or "").strip()
        if label:
            found[repo] = (label, WorkOptions.from_json(dict(w.get("options") or {})))
    return found


def watch_loop(
    watcher: Watcher,
    watches: Callable[[], dict[str, tuple[str, WorkOptions]]],
    post: Callable[[Callable[[], None]], None],
    halt: threading.Event,
    log: Callable[[str], None] = print,
    interval: float = INTERVAL,
) -> None:
    """Look at the labels until `halt`; new tasks are saved on the supervisor's thread (U8)."""
    while not halt.is_set():
        try:
            for t in watcher.poll(watches()):
                post(_saver(watcher.store, t))
                log(f"[{t.id} {t.label}] watched label: queued")
        except (GitHubError, ValueError) as e:
            log(f"watch: {e}")
        halt.wait(interval)


def _saver(store: Store, task: Task) -> Callable[[], None]:
    return lambda: store.save(task)
