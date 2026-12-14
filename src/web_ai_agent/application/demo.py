"""`webaiagent ui --demo` (SPEC §9 U7): invented repositories, issues and a task in every state,
in memory only — no supervisor, no bridge, no GitHub. The screenshots are taken from it."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from typing import Any

from ..domain.issue import IssueSummary
from ..domain.review import PullRequestFacts
from ..domain.task import Event, Task, TaskState
from .tasks import TaskFactory
from .ui import UiService

REPOS = ("acme/ledger", "octo/gadget-shop", "octo/widgets")

ISSUES: dict[str, list[tuple[int, str, tuple[str, ...], bool]]] = {
    "octo/widgets": [
        (12, "Sort widgets by weight in the catalogue", ("enhancement",), False),
        (15, "Crash when a widget has no colour", ("bug",), False),
        (17, "Export the catalogue as CSV", ("enhancement",), True),
        (21, "Dark theme follows the system setting", ("ui",), False),
        (23, "Typo in the README's install section", ("docs", "good first issue"), False),
        (24, "Paging for more than 500 widgets", ("performance",), False),
        (26, "Widget names longer than 80 characters are cut without a hint", ("ui",), False),
        (28, "Keyboard shortcut to duplicate a widget", ("enhancement",), False),
    ],
    "octo/gadget-shop": [
        (3, "Basket total ignores the voucher", ("bug",), False),
        (8, "Show delivery dates per gadget", ("enhancement",), False),
        (9, "Gadget images load twice", ("performance",), False),
    ],
    "acme/ledger": [
        (41, "Round to cents only when printing", ("bug",), False),
        (44, "Import bank statements in CAMT.053", ("enhancement",), False),
    ],
}


class _Store:
    def __init__(self) -> None:
        self.tasks: dict[str, Task] = {}

    def save(self, task: Task) -> None:
        self.tasks[task.id] = task

    def load(self, task_id: str) -> Task:
        if task_id not in self.tasks:
            raise FileNotFoundError(f"no task {task_id}")
        return self.tasks[task_id]

    def all(self) -> Iterable[Task]:
        return list(self.tasks.values())


class _Repos:
    def __init__(self) -> None:
        self.repos = set(REPOS)

    def all(self) -> list[str]:
        return sorted(self.repos, key=str.lower)

    def add(self, repo: str) -> None:
        self.repos.add(repo)

    def remove(self, repo: str) -> None:
        self.repos.discard(repo)


class _GitHub:
    def issue_summaries(self, repo: str, label: str | None = None) -> list[IssueSummary]:
        return [
            IssueSummary(n, title, labels, f"https://github.com/{repo}/issues/{n}", "", has_pr)
            for n, title, labels, has_pr in ISSUES.get(repo, [])
        ]

    def issue(self, repo: str, number: int) -> tuple[str, str]:
        found = [i for i in ISSUES.get(repo, []) if i[0] == number]
        return (found[0][1] if found else f"Issue {number}"), ""

    def default_branch(self, repo: str) -> str:
        return "main"

    def pr_for_issue(self, repo: str, issue: int, since: float) -> str | None:
        return None

    def repo_names(self, owner: str = "") -> list[str]:
        return sorted(ISSUES)

    def open_issue_count(self, repo: str) -> int:
        return len(ISSUES.get(repo, []))

    def can_push(self, repo: str) -> bool:
        return True

    def ensure_fork(self, repo: str) -> str:
        return "you/" + repo.split("/")[1]

    def file_issue(self, repo: str, title: str, body: str) -> int:
        return 99

    def pull_request(self, url: str) -> PullRequestFacts:
        raise NotImplementedError("the demo reviews nothing")

    def mark_ready(self, url: str) -> None:
        pass

    def open_issues(self, repo: str, label: str | None, limit: int) -> list[tuple[int, str]]:
        return []


def _task(
    n: int,
    repo: str,
    title: str,
    now: float,
    path: list[tuple[TaskState, float, str]],
    **kw: Any,
) -> Task:
    """A task that went through `path`: (state, seconds before now, reason)."""
    created = now - path[0][1] - 20
    t = Task(id=f"t{n:06x}", repo=repo, created_at=created, issue_title=title, **kw)
    history = tuple(Event(at=now - ago, state=s.value, reason=why) for s, ago, why in path)
    last = path[-1]
    return replace(t, state=last[0], reason=last[2], history=history)


def tasks(now: float) -> list[Task]:
    s = TaskState
    chat = "https://chatgpt.com/c/demo-"
    pr = "https://github.com/{}/pull/{}"
    w = "octo/widgets"
    return [
        _task(0xA1, w, "Sort widgets by weight in the catalogue", now,
              [(s.OPENING, 2140, "started"), (s.WORKING, 2110, "prompt sent"),
               (s.REVIEWING, 1290, "pr-opened"),
               (s.DONE, 1260, "draft reviewed, left for maintainers")],
              issue=12, session_url=chat + "a1", project="Widgets", cleanup="archive",
              pr=pr.format(w, 30), pr_draft=True,
              checks=(4, 0, 0), model="GPT-6.2", thinking="high",
              notes=("commits not signed: 3 (a squash merge signs the result)",)),
        _task(0xA2, w, "Crash when a widget has no colour", now,
              [(s.OPENING, 1530, "started"), (s.WORKING, 1500, "prompt sent"),
               (s.REVIEWING, 300, "pr-opened"),
               (s.WORKING, 280, "review: CI failed: test (windows-latest, 3.12)")],
              issue=15, session_url=chat + "a2", pr=pr.format(w, 31), pr_draft=True,
              checks=(3, 0, 1), findings=("CI failed: test (windows-latest, 3.12)",),
              model="GPT-6.2", thinking="high"),
        _task(0xA3, w, "Dark theme follows the system setting", now,
              [(s.OPENING, 905, "started"), (s.WORKING, 880, "prompt sent"),
               (s.NEEDS_INPUT, 410, "needs-input")],
              issue=21, session_url=chat + "a3", model="GPT-6", thinking="medium",
              question="The settings dialog keeps its own theme switch. A: remove it and "
              "follow the system only. B: keep it as an override that defaults to 'system'. "
              "I recommend B."),
        _task(0xA4, w, "Typo in the README's install section", now,
              [(s.OPENING, 96, "started"), (s.PROMPTING, 80, "connector attached")],
              issue=23, model="GPT-6", thinking="instant"),
        _task(0xAA, w, "Widget names longer than 80 characters are cut without a hint", now,
              [(s.OPENING, 7, "started")], issue=26, model="GPT-6.2", thinking="high"),
        _task(0xA5, w, "Paging for more than 500 widgets", now,
              [(s.QUEUED, 15, "queued")], issue=24),
        _task(0xA6, "octo/gadget-shop", "Basket total ignores the voucher", now,
              [(s.OPENING, 3700, "started"), (s.WORKING, 3680, "prompt sent"),
               (s.PAUSED, 600, "usage limit reached; until 14:30")],
              issue=3, session_url=chat + "a6", model="GPT-6.2", thinking="high"),
        _task(0xA7, "octo/gadget-shop", "Gadget images load twice", now,
              [(s.OPENING, 1210, "started"), (s.WORKING, 1190, "prompt sent"),
               (s.REVIEWING, 40, "pr-opened")],
              issue=9, session_url=chat + "a7", pr=pr.format("octo/gadget-shop", 12),
              pr_draft=True, checks=(1, 3, 0)),
        _task(0xA8, "acme/ledger", "Round to cents only when printing", now,
              [(s.OPENING, 5400, "started"), (s.WORKING, 5380, "prompt sent"),
               (s.FAILED, 4200, "the chat says it cannot reach acme/ledger with its connector")],
              issue=41, session_url=chat + "a8"),
        _task(0xA9, "acme/ledger", "Show the ledger's age in the header", now,
              [(s.OPENING, 760, "started"), (s.WORKING, 735, "prompt sent")],
              issue_text="Show how old the newest entry is, in the header.",
              session_url=chat + "a9", model="GPT-6.2", thinking="medium"),
    ]  # fmt: skip


def service(now: Callable[[], float]) -> UiService:
    store = _Store()
    for t in tasks(now()):
        store.save(t)
    github = _GitHub()

    def post(change: Callable[[], None]) -> None:
        change()

    def info() -> dict[str, Any]:
        return {
            "demo": True,
            "supervisor": "demo — nothing is sent anywhere",
            "browsers": ["firefox", "vivaldi"],
            "banner": "Demo data: invented repositories and tasks; Work only adds queued rows.",
        }

    return UiService(store, _Repos(), github, TaskFactory(github, now), post, now, info)
