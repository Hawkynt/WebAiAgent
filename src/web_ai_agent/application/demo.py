"""`webaiagent ui --demo` (SPEC §9 U7): invented repositories, issues and a task in every state,
in memory only — no supervisor, no bridge, no GitHub. The screenshots are taken from it."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from typing import Any

from ..domain.issue import IssueNow, IssueSummary
from ..domain.review import PullRequestFacts
from ..domain.schedule import Schedule
from ..domain.task import Event, Task, TaskState
from ..domain.transcript import Block, Entry, Kind, Role
from ..domain.usage import Run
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


COLOURS = {
    "bug": "d73a4a",
    "enhancement": "a2eeef",
    "docs": "0075ca",
    "good first issue": "7057ff",
    "performance": "fbca04",
    "ui": "c5def5",
}
MILESTONES = {  # issue → (milestone, due)
    12: ("v2.0 Catalogue", "2027-02-01T00:00:00Z"),
    17: ("v2.0 Catalogue", "2027-02-01T00:00:00Z"),
    24: ("v2.0 Catalogue", "2027-02-01T00:00:00Z"),
    15: ("v1.4 Fixes", "2027-01-10T00:00:00Z"),
    26: ("v1.4 Fixes", "2027-01-10T00:00:00Z"),
}

TALK = [
    Entry(
        Role.PROMPT,
        (
            Block(
                Kind.TEXT,
                "Hi! Could you take on an issue for me? I'd like one "
                "pull request that fully resolves it, ready for review.",
            ),
        ),
    ),
    Entry(Role.ACTIVITY, (Block(Kind.TEXT, "Worked for 4m 12s"),)),
    Entry(
        Role.ANSWER,
        (
            Block(Kind.HEADING, "Sorting by weight"),
            Block(
                Kind.TEXT,
                "The catalogue sorts in `Catalogue.sorted()`; weight joins name and price "
                "as a key. The flow:",
            ),
            Block(
                Kind.CODE,
                "flowchart LR\n  A[request] --> B{key}\n  B -->|weight| C[by grams]\n"
                "  B -->|name| D[by name]",
                "mermaid",
            ),
            Block(
                Kind.CODE,
                'def sorted(self, key: str = "name") -> list[Widget]:\n'
                "    # weight is in grams; ties keep the name order\n"
                "    return sorted(self.items, key=KEYS[key])",
                "python",
            ),
            Block(Kind.TABLE, "Check\tResult\nSmoke\t✅\nTests\t✅ 42 passed"),
            Block(Kind.TEXT, "Status: done - #30 - sorted the catalogue by weight"),
        ),
    ),
]


class _Transcripts:
    def save(self, task_id: str, entries: list[Entry]) -> None:
        pass

    def load(self, task_id: str) -> list[Entry] | None:
        return TALK if task_id == "t0000a1" else None

    def has(self, task_id: str) -> bool:
        return task_id == "t0000a1"


class _Settings:
    def __init__(self) -> None:
        self.saved = Schedule(start="22:00", end="06:00", days=frozenset(range(5)))
        self._watches: dict[str, Any] = {"octo/widgets": {"label": "web-ai", "options": {}}}

    def schedule(self) -> Schedule:
        return self.saved

    def save_schedule(self, schedule: Schedule) -> None:
        self.saved = schedule

    def watches(self) -> dict[str, Any]:
        return self._watches

    def save_watches(self, watches: dict[str, Any]) -> None:
        self._watches = dict(watches)


class _Store:
    def __init__(self) -> None:
        self.tasks: dict[str, Task] = {}

    def save(self, task: Task) -> None:
        self.tasks[task.id] = task

    def load(self, task_id: str) -> Task:
        if task_id not in self.tasks:
            raise FileNotFoundError(f"no task {task_id}")
        return self.tasks[task_id]

    def delete(self, task_id: str) -> None:
        self.tasks.pop(task_id, None)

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
    def issue_now(self, repo: str, number: int) -> IssueNow:
        return IssueNow(open=True)

    def labelled_issues(
        self, repo: str, label: str, etag: str | None
    ) -> tuple[list[tuple[int, str]] | None, str | None]:
        return None, etag  # the demo's watch finds nothing new

    def issue_summaries(self, repo: str, label: str | None = None) -> list[IssueSummary]:
        return [
            IssueSummary(
                n,
                title,
                labels,
                f"https://github.com/{repo}/issues/{n}",
                "",
                has_pr,
                label_colors=tuple(COLOURS.get(lb, "") for lb in labels),
                body=f"{title}.\n\nGiven the catalogue, when this is done, then it works.",
                milestone=MILESTONES.get(n, ("", ""))[0] if repo == "octo/widgets" else "",
                milestone_due=MILESTONES.get(n, ("", ""))[1] if repo == "octo/widgets" else "",
            )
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
               (s.FAILED, 4200, "ChatError: the message was not answered twice")],
              issue=41, session_url=chat + "a8",
              explanation="I could not open acme/ledger: the GitHub connector has no access to "
              "that organisation, so I could not read the issue or push a branch."),
        _task(0xA9, "acme/ledger", "Show the ledger's age in the header", now,
              [(s.OPENING, 760, "started"), (s.WORKING, 735, "prompt sent")],
              issue_text="Show how old the newest entry is, in the header.",
              session_url=chat + "a9", model="GPT-6.2", thinking="medium"),
        *_earlier(now),
    ]  # fmt: skip


_EARLIER = (  # U9: the day behind the demo, so the dashboard's chart has a history
    ("octo/widgets", 2, "Widget list flickers on resize", 23.2, 18, True),
    ("acme/ledger", 7, "Currency symbol before negative amounts", 21.6, 26, True),
    ("octo/gadget-shop", 4, "Search ignores accents", 20.9, 14, True),
    ("octo/widgets", 5, "Keyboard focus lost after saving", 19.4, 31, True),
    ("acme/ledger", 9, "CSV export drops the last row", 17.8, 12, True),
    ("octo/gadget-shop", 6, "Voucher codes are case sensitive", 16.1, 22, False),
    ("octo/widgets", 8, "Tooltips stay after the widget is gone", 14.7, 17, True),
    ("acme/ledger", 11, "Year-end report times out", 12.3, 41, True),
    ("octo/widgets", 10, "Drag handle too small on touch", 11.5, 9, True),
    ("octo/gadget-shop", 7, "Gadget page title is the slug", 9.8, 15, True),
    ("acme/ledger", 13, "Opening balance shown twice", 8.2, 24, True),
    ("octo/widgets", 11, "Empty catalogue shows an error", 6.9, 11, True),
    ("octo/gadget-shop", 8, "Shipping estimate ignores weekends", 5.3, 33, False),
    ("acme/ledger", 15, "Account names cut in the sidebar", 3.6, 13, True),
    ("octo/widgets", 14, "Sorting by date is reversed", 2.2, 19, True),
    ("octo/widgets", 16, "Duplicate widgets after import", 23.6, 21, True),
    ("acme/ledger", 17, "Invoice numbers skip after a restart", 21.9, 16, True),
    ("octo/gadget-shop", 10, "Cart badge shows zero after login", 20.6, 12, True),
    ("octo/widgets", 18, "Colour picker forgets recent colours", 20.4, 27, True),
    ("acme/ledger", 19, "Budget bar exceeds 100 percent", 12.6, 18, True),
    ("octo/gadget-shop", 11, "Wishlist lost on another device", 12.1, 35, False),
    ("octo/widgets", 20, "Help link points to the old wiki", 9.4, 6, True),
    ("acme/ledger", 21, "Rounding differs between screen and PDF", 5.6, 29, True),
    ("octo/gadget-shop", 12, "Out-of-stock gadgets can be ordered", 5.1, 22, True),
    ("octo/widgets", 22, "Widget preview ignores dark mode", 2.6, 14, True),
    ("acme/ledger", 23, "Tags cannot contain a hyphen", 0.7, 10, True),
    ("octo/gadget-shop", 13, "Order emails show UTC times", 0.4, 17, True),
)


def _earlier(now: float) -> list[Task]:
    s = TaskState
    pr = "https://github.com/{}/pull/{}"
    out = []
    for i, (repo, issue, title, hours_ago, minutes, ok) in enumerate(_EARLIER):
        end = int(hours_ago * 3600)
        start = end + minutes * 60
        last = (
            (s.DONE, end, "draft reviewed, left for maintainers")
            if ok
            else (s.FAILED, end, "ChatError: the connector could not push the branch")
        )
        out.append(_task(0xB0 + i, repo, title, now,
                         [(s.OPENING, start, "started"), (s.WORKING, start - 20, "prompt sent"),
                          (s.REVIEWING, end + 30, "pr-opened"), last],
                         issue=issue, pr=pr.format(repo, 100 + i) if ok else None,
                         pr_draft=True if ok else None, checks=(4, 0, 0) if ok else (0, 0, 0),
                         model="GPT-6.2", thinking="high"))  # fmt: skip
    return out


class _Ledger:
    """U12: half a year of invented runs; models come, improve and go."""

    MODELS = (  # model, first week, last week (of 26), success at the start, at the end
        ("chatgpt · GPT-6.1 Terra · high", 0, 12, 48, 58),
        ("chatgpt · GPT-6.2 · high", 6, 25, 60, 82),
        ("chatgpt · GPT-6.3 · extra high", 19, 25, 74, 88),
        ("claude · Opus 5.5 · default", 10, 25, 70, 84),
        ("gemini · Gemini 3 Pro · default", 14, 25, 55, 66),
    )

    def __init__(self, now: float) -> None:
        self.now = now

    def runs(self) -> list[Run]:
        start = self.now - 26 * 7 * 86400.0
        found = []
        for m, (model, first, last, p0, p1) in enumerate(self.MODELS):
            for week in range(first, last + 1):
                share = (week - first) / max(1, last - first)
                rate = p0 + (p1 - p0) * share
                for k in range(3 + (week * 7 + m * 3) % 6):
                    roll = (week * 37 + k * 53 + m * 71) % 100
                    outcome = "done" if roll < rate else "failed"
                    at = start + (week + (k + 0.5) / 9) * 7 * 86400.0
                    found.append(Run(at=at, model=model, outcome=outcome,
                                     minutes=8 + (roll * 7) % 40, repo="octo/widgets", issue=10 + k,
                                     nudges=roll % 3 // 2, reviews=roll % 4 // 2, pr="", reason="",
                                     task=f"d{m}{week}{k}"))  # fmt: skip
        return found


def service(now: Callable[[], float]) -> UiService:
    store = _Store()
    for t in tasks(now()):
        store.save(t)
    github = _GitHub()

    workers = [3]

    def post(change: Callable[[], None]) -> None:
        change()

    def set_parallel(n: int) -> None:
        workers[0] = n

    def info() -> dict[str, Any]:
        return {
            "demo": True,
            "supervisor": "demo — nothing is sent anywhere",
            "browsers": ["firefox", "vivaldi"],
            "banner": "Demo data: invented repositories and tasks; Work only adds queued rows.",
            "parallel": workers[0],
        }

    return UiService(
        store,
        _Repos(),
        github,
        TaskFactory(github, now),
        post,
        now,
        info,
        transcripts=_Transcripts(),
        projects=lambda _browser: ["GitHub", "Widgets", "Work"],
        on_parallel=set_parallel,
        settings=_Settings(),
        ledger=_Ledger(now()),
    )
