"""Fakes that behave like the outside world, for supervisor scenarios."""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from web_ai_agent.domain.issue import IssueNow, IssueSummary
from web_ai_agent.domain.review import Check, Commit, PullRequestFacts
from web_ai_agent.domain.supervision import Look, Observation
from web_ai_agent.domain.task import Task
from web_ai_agent.domain.transcript import Block, Entry, Kind, Role
from web_ai_agent.ports import (
    ChatError,
    GitHubUnreachable,
    NoBrowserChosen,
    TabMissing,
    UsageLimited,
)

_WORD = {
    "pr-opened": "done",
    "pr-updated": "updated",
    "needs-input": "question",
    "failed": "stuck",
    "working": "working",
}


def report(*lines: str) -> str:
    """An answer ending in a status line, built from `key: value` strings; flattened like the
    `innerText` of a chat answer that was not laid out."""
    f = dict(line.split(": ", 1) for line in lines)
    value = " - ".join(v for k, v in f.items() if k != "status")
    return f"ChatGPT said:Work done.Status: {_WORD[f['status']]} - {value}"


def pr_report(n: int, repo: str = "octo/widgets") -> str:
    return report("status: pr-opened", f"pr: https://github.com/{repo}/pull/{n}")


class Clock:
    def __init__(self) -> None:
        self.t = 1_000_000.0

    def now(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.t += seconds


class MemoryStore:
    def __init__(self) -> None:
        self.tasks: dict[str, Task] = {}

    def save(self, task: Task) -> None:
        self.tasks[task.id] = task

    def load(self, task_id: str) -> Task:
        return self.tasks[task_id]

    def all(self) -> Iterable[Task]:
        return sorted(self.tasks.values(), key=lambda t: t.created_at)

    def delete(self, task_id: str) -> None:
        del self.tasks[task_id]


@dataclass
class Session:
    url: str
    answers: list[tuple[str, str]] = field(default_factory=list)  # (id, text)
    generating_ticks: int = 0
    pending: str | None = None
    sent: list[str] = field(default_factory=list)
    connector: bool = False
    full: bool = False  # S5.14: answers no message any more
    full_after: int | None = None  # the chat is full once more messages than this were sent


class FakeChat:
    """A chat site: each sent message is answered by `respond` after a few generating ticks."""

    def __init__(self, respond: Callable[[str, Session], str], generating_ticks: int = 2) -> None:
        self.respond = respond
        self.generating = generating_ticks
        self.tabs: dict[int, Session] = {}
        self.sessions: dict[str, Session] = {}
        self.ids = itertools.count(100)
        self.signed_out = False
        self.fail_attach = False
        self.events: list[str] = []
        self.fail_remove = False
        self.no_browser = False
        self.limited_until: float | None = None  # S5.10: out of usage until then
        self.clock: Clock | None = None
        self.choose_limited = False  # S5.10: a new chat offers only Instant

    # test controls
    def close_tab(self, tab: int) -> None:
        del self.tabs[tab]

    # the port
    def open(self, url: str | None, say: str) -> int:
        if self.no_browser:
            raise NoBrowserChosen("several browsers are connected (firefox, vivaldi)")
        tab = next(self.ids)
        if url and url in self.sessions:
            self.tabs[tab] = self.sessions[url]
        else:
            self.tabs[tab] = Session(url="https://chatgpt.com/")
        self.events.append(f"open {tab} {url or 'new'}")
        return tab

    def reopen(self, url: str, say: str) -> int:
        return self.open(url, say)

    def wait_shown(self, tab: int, say: str) -> None:
        self._session(tab)

    def choose(self, tab: int, model: str | None, thinking: str | None, say: str) -> None:
        self.events.append(f"choose {tab} {model} {thinking}")
        if self.choose_limited:
            raise UsageLimited("thinking level high not offered (instant)")

    def _limited(self) -> bool:
        return (
            self.limited_until is not None
            and self.clock is not None
            and self.clock.now() < self.limited_until
        )

    def attach_connector(self, tab: int, say: str, repo: str = "") -> None:
        if self.fail_attach:
            raise ChatError("GitHub connector not found")
        self._session(tab).connector = True

    def send(self, tab: int, text: str, say: str, *, clear: bool = True) -> None:
        s = self._session(tab)
        if s.url == "https://chatgpt.com/":
            s.url = f"https://chatgpt.com/c/{tab}"
            self.sessions[s.url] = s
        s.sent.append(text)
        if s.full_after is not None and len(s.sent) > s.full_after:
            s.full = True
        s.pending = text
        s.generating_ticks = self.generating

    def observe(self, tab: int, say: str) -> Observation:
        if tab not in self.tabs:
            return Observation(Look.TAB_MISSING)
        if self.signed_out:
            return Observation(Look.LOGGED_OUT)
        if self._limited():
            return Observation(Look.RATE_LIMITED, limit_until=self.limited_until)
        s = self.tabs[tab]
        if s.full:
            return Observation(Look.FULL, url=s.url)
        if s.pending is not None:
            if s.generating_ticks > 0:
                s.generating_ticks -= 1
                return Observation(Look.GENERATING, url=s.url)
            s.answers.append((f"a{len(s.answers) + 1}-{tab}", self.respond(s.pending, s)))
            s.pending = None
        last = s.answers[-1] if s.answers else ("", "")
        return Observation(Look.IDLE, answer_id=last[0], last_answer=last[1], url=s.url)

    def retry(self, tab: int, say: str) -> bool:
        return False

    def reload(self, tab: int, say: str) -> None:
        pass

    def close(self, tab: int, say: str) -> None:
        self.events.append(f"close {tab}")
        self.tabs.pop(tab, None)

    def enter_project(self, tab: int, project: str, say: str) -> None:
        self.events.append(f"project {tab} {project}")

    def remove(self, tab: int, how: str, say: str) -> None:
        if self.fail_remove:
            raise ChatError("Delete not in the chat menu")
        self.events.append(f"{how} {tab}")

    def transcript(self, tab: int, say: str) -> list[Entry]:
        s = self._session(tab)
        self.events.append(f"copy {tab}")
        out: list[Entry] = []
        for sent, (_, answer) in zip(s.sent, s.answers, strict=False):
            out.append(Entry(Role.PROMPT, (Block(Kind.TEXT, sent),)))
            out.append(Entry(Role.ANSWER, (Block(Kind.TEXT, answer),)))
        return out

    def projects(self, say: str) -> list[str]:
        return ["GitHub", "Work"]

    def _session(self, tab: int) -> Session:
        if tab not in self.tabs:
            raise TabMissing(f"No tab with id: {tab}")
        return self.tabs[tab]


def good_pr(url: str, **kw: object) -> PullRequestFacts:
    repo = url.split("github.com/")[1].split("/pull/")[0]
    facts = PullRequestFacts(
        url=url,
        repo=repo,
        state="OPEN",
        is_draft=True,
        base="main",
        head_repo=repo,
        head_branch="feature/x",
        title="+ x",
        body="Closes #12 Closes #13 Closes #14",
        commits=(Commit("abc1234", "+ x", "+ x", False),),
        files=("src/x.py", "tests/test_x.py"),
        checks=(Check("CI", "pass"),),
    )
    from dataclasses import replace

    return replace(facts, **kw)  # type: ignore[arg-type]


class FakeGitHub:
    def __init__(self) -> None:
        self.prs: dict[str, list[PullRequestFacts]] = {}
        self.ready: list[str] = []
        self.issues: dict[tuple[str, int], tuple[str, str]] = {}
        self.listed: dict[str, list[IssueSummary]] = {}
        self.found: str | None = None  # S4.5
        self.away = 0  # S5.8: this many calls fail as if GitHub were unreachable
        self.now: dict[tuple[str, int], IssueNow] = {}  # S3.5b; open, no news by default
        self.labelled: dict[tuple[str, str], list[tuple[int, str]]] = {}  # S3.7
        self.etags_sent: list[str | None] = []

    def labelled_issues(
        self, repo: str, label: str, etag: str | None
    ) -> tuple[list[tuple[int, str]] | None, str | None]:
        self.etags_sent.append(etag)
        issues = list(self.labelled.get((repo, label), []))
        now = f"etag-{len(issues)}"
        return (None, etag) if etag == now else (issues, now)

    def issue_now(self, repo: str, number: int) -> IssueNow:
        return self.now.get((repo, number), IssueNow(open=True))

    def issue(self, repo: str, number: int) -> tuple[str, str]:
        return self.issues.get((repo, number), (f"Issue {number}", "body"))

    def default_branch(self, repo: str) -> str:
        return "main"

    def can_push(self, repo: str) -> bool:
        return True

    def ensure_fork(self, repo: str) -> str:
        return "me/" + repo.split("/")[1]

    def file_issue(self, repo: str, title: str, body: str) -> int:
        return 99

    def pull_request(self, url: str) -> PullRequestFacts:
        if self.away:
            self.away -= 1
            raise GitHubUnreachable("net/http: TLS handshake timeout")
        seq = self.prs.get(url) or [good_pr(url)]
        return seq.pop(0) if len(seq) > 1 else seq[0]

    def mark_ready(self, url: str) -> None:
        self.ready.append(url)

    def open_issues(self, repo: str, label: str | None, limit: int) -> list[tuple[int, str]]:
        return []

    def issue_summaries(self, repo: str, label: str | None = None) -> list[IssueSummary]:
        return list(self.listed.get(repo, []))

    def pr_for_issue(self, repo: str, issue: int, since: float) -> str | None:
        return self.found

    def repo_names(self, owner: str = "") -> list[str]:
        return ["octo/widgets", "octo/gadgets"]

    def open_issue_count(self, repo: str) -> int:
        return len(self.listed.get(repo, []))


class MemoryTranscripts:
    def __init__(self) -> None:
        self.copies: dict[str, list[Entry]] = {}

    def save(self, task_id: str, entries: list[Entry]) -> None:
        self.copies[task_id] = entries

    def load(self, task_id: str) -> list[Entry] | None:
        return self.copies.get(task_id)

    def has(self, task_id: str) -> bool:
        return task_id in self.copies


class MemoryRepos:
    def __init__(self, *repos: str) -> None:
        self.repos = set(repos)

    def all(self) -> list[str]:
        return sorted(self.repos, key=str.lower)

    def add(self, repo: str) -> None:
        self.repos.add(repo)

    def remove(self, repo: str) -> None:
        self.repos.discard(repo)


class MemorySettings:
    def __init__(self) -> None:
        from web_ai_agent.domain.schedule import Schedule

        self.saved = Schedule()

    def schedule(self):  # type: ignore[no-untyped-def]
        return self.saved

    def save_schedule(self, schedule) -> None:  # type: ignore[no-untyped-def]
        self.saved = schedule

    def watches(self) -> dict:  # type: ignore[type-arg]
        return dict(getattr(self, "_watches", {}))

    def save_watches(self, watches) -> None:  # type: ignore[no-untyped-def]
        self._watches = dict(watches)


class FakeLocalTests:
    """S7.4: a scripted local test runner; each head sha is running for `ticks` looks, then
    answers what `outcome(sha)` says."""

    def __init__(self, outcome, ticks: int = 1) -> None:  # type: ignore[no-untyped-def]
        self.outcome, self.ticks = outcome, ticks
        self.started: list[tuple[str, str, str, str, str | None]] = []
        self.looks: dict[tuple[str, str], int] = {}

    def start(self, key: str, repo: str, branch: str, sha: str, command: str | None) -> None:
        if not any(s[0] == key and s[3] == sha for s in self.started):
            self.started.append((key, repo, branch, sha, command))

    def result(self, key: str, sha: str):  # type: ignore[no-untyped-def]
        if not any(s[0] == key and s[3] == sha for s in self.started):
            return None
        n = self.looks[(key, sha)] = self.looks.get((key, sha), 0) + 1
        return self.outcome(sha) if n > self.ticks else None


class FakePatches:
    """S3.8: a scripted patch delivery; `fail` names errors to raise, in order."""

    def __init__(self, fail: list[Exception] | None = None) -> None:
        self.fail = list(fail or [])
        self.delivered: list[tuple[str, str, str]] = []

    def deliver(self, task, patch: str, summary: str):  # type: ignore[no-untyped-def]
        from web_ai_agent.ports import Delivered

        if self.fail:
            raise self.fail.pop(0)
        self.delivered.append((task.id, patch, summary))
        url = task.pr or f"https://github.com/{task.repo}/pull/77"
        return Delivered(pr=url, branch=task.branch_hint, head="head123")
