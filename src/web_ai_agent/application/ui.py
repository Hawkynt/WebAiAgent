"""What the local UI does (SPEC §9), apart from HTTP."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from datetime import datetime
from typing import Any, Protocol

from ..domain.dashboard import dashboard
from ..domain.schedule import Schedule
from ..domain.task import Task, TaskState, parse_repo
from ..domain.transcript import to_json
from ..domain.usage import Run, model_stats, weekly
from ..domain.view import STATE_LOOK, task_row
from ..ports import GitHub, Repos, Store, Transcripts
from . import control
from .tasks import TaskFactory, WorkOptions


class SettingsStore(Protocol):
    def schedule(self) -> Schedule: ...

    def save_schedule(self, schedule: Schedule) -> None: ...

    def watches(self) -> dict[str, Any]: ...

    def save_watches(self, watches: dict[str, Any]) -> None: ...


class RunBook(Protocol):
    """U12: the ledger's runs."""

    def runs(self) -> list[Run]: ...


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
        transcripts: Transcripts | None = None,
        projects: Callable[[str | None], list[str]] | None = None,
        on_parallel: Callable[[int], None] | None = None,
        settings: SettingsStore | None = None,
        on_remove: Callable[[str], None] | None = None,
        ledger: RunBook | None = None,
    ) -> None:
        self.ledger = ledger  # U12
        # S3.5c, run on the supervisor's thread: it also closes the task's tab and chat
        self.on_remove = on_remove or (lambda task_id: control.remove(self.store, task_id))
        self.settings = settings  # U5b
        self.on_parallel = on_parallel or (lambda _n: None)  # U5a, run on the supervisor's thread
        self.transcripts = transcripts
        self.list_projects = projects or (lambda _browser: [])
        self._cache: dict[str, tuple[float, Any]] = {}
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
            "tasks": [self._row(t, now) for t in tasks],
            "dashboard": dashboard(tasks, now),  # U9
            "models": self._models(now),  # U12
            "watches": {
                r: w.get("label", "")
                for r, w in (self.settings.watches() if self.settings else {}).items()
            },  # S3.7
            **self._schedule(now),
            **self.info(),
        }

    def _schedule(self, now: float) -> dict[str, Any]:
        if self.settings is None:
            return {}
        s = self.settings.schedule()
        local = datetime.fromtimestamp(now)
        open_now = s.allows(local.weekday(), local.hour * 60 + local.minute)
        return {"schedule": s.to_dict(), "schedule_text": s.describe(), "schedule_open": open_now}

    def set_schedule(self, data: dict[str, Any]) -> None:
        """U5b: read by the supervisor on its next tick."""
        if self.settings is None:
            raise ValueError("this page has no schedule")
        self.settings.save_schedule(Schedule.from_dict(data))

    def _models(self, now: float) -> dict[str, Any]:
        runs = self.ledger.runs() if self.ledger is not None else []
        windows = {"30": 30.0, "90": 90.0, "365": 365.0, "all": None}
        return {
            "windows": {k: model_stats(runs, now, d) for k, d in windows.items()},
            "weekly": weekly(runs, now, 26),
        }

    def set_watch(self, repo: str, label: str, options: dict[str, Any]) -> None:
        """S3.7: watch `label` in `repo` with the basket's options; an empty label stops it."""
        if self.settings is None:
            raise ValueError("this page keeps no watches")
        repo, label = parse_repo(repo.strip()), label.strip()
        watches = self.settings.watches()
        if label:
            WorkOptions.from_json(options)  # refuses what a task would refuse
            watches[repo] = {"label": label, "options": options}
        else:
            watches.pop(repo, None)
        self.settings.save_watches(watches)

    def remove(self, task_id: str) -> None:
        self.store.load(task_id)
        self.post(lambda: self.on_remove(task_id))

    def remove_queued(self) -> int:
        """S3.5c: every task that never opened a chat; how many."""
        ids = [t.id for t in self.store.all() if t.removable]

        def change() -> None:
            for i in ids:
                with contextlib.suppress(KeyError, ValueError):
                    self.on_remove(i)

        self.post(change)
        return len(ids)

    def _row(self, t: Task, now: float) -> dict[str, Any]:
        row = task_row(t, now)
        row["transcript"] = bool(self.transcripts and self.transcripts.has(t.id))
        return row

    def _cached(self, key: str, seconds: float, make: Callable[[], Any]) -> Any:
        """GitHub and the chat site are slow to ask; their answers are kept a while."""
        hit = self._cache.get(key)
        if hit and self.now() - hit[0] < seconds:
            return hit[1]
        value = make()
        self._cache[key] = (self.now(), value)
        return value

    def _count(self, repo: str) -> int | None:
        try:
            return int(self.github.open_issue_count(repo))
        except Exception:
            return None

    def repo_counts(self) -> dict[str, int | None]:
        """Open issues of each listed repository (U1); one that cannot be read is None."""
        return {
            r: self._cached(f"count {r}", 300, lambda r=r: self._count(r))  # type: ignore[misc]
            for r in self.repos.all()
        }

    def repo_names(self, owner: str = "") -> list[str]:
        """Repositories to suggest while one is typed (U1)."""
        owner = owner.strip().strip("/")
        if owner and not owner.replace("-", "").replace("_", "").replace(".", "").isalnum():
            raise ValueError(f"not an owner: {owner}")
        return list(self._cached(f"names {owner}", 600, lambda: self.github.repo_names(owner)))

    def projects(self, browser: str | None) -> list[str]:
        """The browser's ChatGPT projects (U4), read from its sidebar."""
        return list(self._cached(f"projects {browser}", 600, lambda: self.list_projects(browser)))

    def transcript(self, task_id: str) -> dict[str, Any]:
        """The copied conversation of a task (S3.3d)."""
        t = self.store.load(task_id)
        entries = self.transcripts.load(task_id) if self.transcripts else None
        if entries is None:
            raise KeyError(f"no copy of {task_id}'s conversation")
        return {"id": t.id, "label": t.label, "title": t.issue_title, "entries": to_json(entries)}

    def _in_flight(self) -> dict[tuple[str, int], Task]:
        return {
            (t.repo, t.issue): t
            for t in self.store.all()
            if t.issue is not None and not t.state.settled
        }

    def issues(self, repo: str) -> list[dict[str, Any]]:
        repo = parse_repo(repo)
        flying = self._in_flight()
        tried: dict[int, list[Task]] = {}
        for old in sorted(self.store.all(), key=lambda o: -o.created_at):
            if old.repo == repo and old.issue is not None and old.state.settled:
                tried.setdefault(old.issue, []).append(old)
        out = []
        for i in self.github.issue_summaries(repo):
            t = flying.get((repo, i.number))
            out.append(
                {
                    "repo": repo,
                    "number": i.number,
                    "title": i.title,
                    "labels": [
                        {"name": n, "color": c}
                        for n, c in zip(
                            i.labels, (*i.label_colors, *[""] * len(i.labels)), strict=False
                        )
                    ],
                    "body": i.body,
                    "milestone": i.milestone,
                    "milestone_due": i.milestone_due,
                    "url": i.url,
                    "created_at": i.created_at,
                    "has_pr": i.has_pr,
                    "task": None
                    if t is None
                    else {"id": t.id, "state": t.state.value, "emoji": STATE_LOOK[t.state][0]},
                    "tried": [
                        {
                            "id": s.id,
                            "state": s.state.value,
                            "emoji": STATE_LOOK[s.state][0],
                            "pr": s.pr,
                            "reason": s.reason,
                        }
                        for s in tried.get(i.number, [])
                    ],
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
        connected = self.info().get("browsers") or []
        if not opts.browser and len(connected) > 1:
            raise ValueError(f"choose a browser: {', '.join(connected)} are connected")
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

    def set_parallel(self, n: int) -> None:
        if not 1 <= n <= 50:
            raise ValueError("the parallel workers are 1 to 50")
        self.post(lambda: self.on_parallel(n))

    def retry(self, task_id: str) -> None:
        t = self.store.load(task_id)
        if t.state is not TaskState.FAILED:
            raise ValueError(f"{t.id} has not failed ({t.state.value})")
        self.post(lambda: control.retry(self.store, task_id, self.now()))

    def resume(self, task_id: str, browser: str | None = None) -> None:
        self.store.load(task_id)
        self.post(lambda: control.resume(self.store, task_id, self.now(), browser or None))
