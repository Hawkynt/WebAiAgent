"""GitHub through the `gh` CLI (SPEC §3, §7). `gh` must be logged in as the owner."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from ..domain.issue import IssueNow, IssueSummary
from ..domain.review import Check, Commit, PullRequestFacts
from ..ports import GitHubError, GitHubUnreachable

Runner = Callable[[Sequence[str]], str]

_PR_URL = re.compile(r"github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)")
_ISSUE_URL = re.compile(r"/issues/(\d+)\s*$")
_REF = re.compile(r"(?<![\w/])#(\d+)\b")

_FAILED = {"FAILURE", "TIMED_OUT", "CANCELLED", "ACTION_REQUIRED", "STARTUP_FAILURE", "ERROR"}


# gh failing on the network rather than on the request (S5.8)
_AWAY = re.compile(
    r"timeout|timed out|deadline exceeded|connection reset|connection refused|no such host"
    r"|could not resolve host|network is unreachable|unexpected EOF|HTTP 50[234]\b|dial tcp",
    re.IGNORECASE,
)


def raise_for(what: str, code: int, output: str) -> None:
    """The error for a failed `gh` call: GitHub away, or anything else (S5.8)."""
    text = f"gh {what}: {output.strip()}"
    raise (GitHubUnreachable if _AWAY.search(output) else GitHubError)(text)


GH_TIMEOUT = 120  # S5.8: a hanging gh would stop the whole supervisor
ALL = "10000"  # U2: every open issue (875 in PNGCrushCS took 9 s on 2026-12-16)


def run_gh(args: Sequence[str]) -> str:
    try:
        done = subprocess.run(
            ["gh", *args], capture_output=True, text=True, check=False, timeout=GH_TIMEOUT
        )
    except subprocess.TimeoutExpired as e:
        what = " ".join(args[:3])
        raise GitHubUnreachable(f"gh {what}: did not answer in {GH_TIMEOUT} s") from e
    if done.returncode != 0:
        raise_for(" ".join(args[:3]), done.returncode, done.stderr.strip() or done.stdout.strip())
    return done.stdout


def check_state(item: dict[str, Any]) -> str:
    """One entry of `statusCheckRollup` as pass, fail, pending or skipped."""
    if item.get("__typename") == "StatusContext":
        state = str(item.get("state", "")).upper()
        if state == "SUCCESS":
            return "pass"
        return "fail" if state in _FAILED else "pending"
    if str(item.get("status", "")).upper() != "COMPLETED":
        return "pending"
    conclusion = str(item.get("conclusion", "")).upper()
    if conclusion in _FAILED:
        return "fail"
    return "skipped" if conclusion in ("SKIPPED", "NEUTRAL") else "pass"


def facts_from(url: str, view: dict[str, Any], commits: list[dict[str, Any]]) -> PullRequestFacts:
    m = _PR_URL.search(url)
    repo = m.group(1) if m else ""
    head = (view.get("headRepository") or {}).get("nameWithOwner") or ""
    if not head:
        owner = (view.get("headRepositoryOwner") or {}).get("login", "")
        head = f"{owner}/{(view.get('headRepository') or {}).get('name', '')}"
    return PullRequestFacts(
        url=url,
        repo=repo,
        state=str(view.get("state", "")),
        is_draft=bool(view.get("isDraft")),
        base=str(view.get("baseRefName", "")),
        head_repo=head,
        head_branch=str(view.get("headRefName", "")),
        title=str(view.get("title", "")),
        body=str(view.get("body", "") or ""),
        commits=tuple(
            Commit(
                sha=str(c["sha"]),
                subject=str(c["commit"]["message"]).split("\n", 1)[0],
                message=str(c["commit"]["message"]),
                signed=bool(c["commit"].get("verification", {}).get("verified")),
            )
            for c in commits
        ),
        files=tuple(str(f["path"]) for f in view.get("files", [])),
        checks=tuple(
            Check(str(i.get("name") or i.get("context") or "?"), check_state(i))
            for i in view.get("statusCheckRollup", []) or []
        ),
    )


def referenced_issues(pulls: list[dict[str, Any]]) -> set[int]:
    """Issue numbers that open pull requests close or mention."""
    found: set[int] = set()
    for p in pulls:
        found.update(int(r["number"]) for r in p.get("closingIssuesReferences", []) or [])
        found.update(int(n) for n in _REF.findall(str(p.get("body", "") or "")))
    return found


class GhCli:
    """The `GitHub` port."""

    def __init__(self, run: Runner = run_gh) -> None:
        self.run = run

    def _json(self, *args: str) -> Any:
        return json.loads(self.run(args) or "null")

    def issue(self, repo: str, number: int) -> tuple[str, str]:
        data = self._json("issue", "view", str(number), "-R", repo, "--json", "title,body")
        return str(data["title"]), str(data.get("body") or "")

    def issue_now(self, repo: str, number: int) -> IssueNow:
        """S3.5b: whether the issue is still open, when it was commented on, which open pull
        requests reference it."""
        data = self._json("issue", "view", str(number), "-R", repo, "--json", "state,comments")
        pulls = self._json(
            "pr", "list", "-R", repo, "--state", "open", "--limit", ALL,
            "--json", "url,body,closingIssuesReferences",
        )  # fmt: skip
        return IssueNow(
            open=str(data.get("state", "")).upper() == "OPEN",
            comments_at=tuple(str(c.get("createdAt", "")) for c in data.get("comments") or []),
            prs=tuple(str(p["url"]) for p in pulls or [] if number in referenced_issues([p])),
        )

    def default_branch(self, repo: str) -> str:
        return str(self._json("api", f"repos/{repo}")["default_branch"])

    def can_push(self, repo: str) -> bool:
        return bool(self._json("api", f"repos/{repo}").get("permissions", {}).get("push"))

    def ensure_fork(self, repo: str) -> str:
        login = str(self._json("api", "user")["login"])
        name = repo.split("/", 1)[1]
        for fork in self._json("api", f"repos/{repo}/forks", "--paginate") or []:
            if fork.get("owner", {}).get("login") == login:
                return str(fork["full_name"])
        self.run(["repo", "fork", repo, "--clone=false"])
        return f"{login}/{name}"

    def file_issue(self, repo: str, title: str, body: str) -> int:
        out = self.run(["issue", "create", "-R", repo, "--title", title, "--body", body]).strip()
        m = _ISSUE_URL.search(out)
        if not m:
            raise GitHubError(f"gh issue create gave no issue URL: {out!r}")
        return int(m.group(1))

    def pull_request(self, url: str) -> PullRequestFacts:
        fields = (
            "state,isDraft,baseRefName,headRefName,headRepository,headRepositoryOwner,"
            "title,body,files,statusCheckRollup,number"
        )
        view = self._json("pr", "view", url, "--json", fields)
        m = _PR_URL.search(url)
        if not m:
            raise GitHubError(f"not a pull request URL: {url}")
        commits = self._json("api", f"repos/{m.group(1)}/pulls/{m.group(2)}/commits")
        return facts_from(url, view, commits)

    def mark_ready(self, url: str) -> None:
        self.run(["pr", "ready", url])

    def issue_summaries(self, repo: str, label: str | None = None) -> list[IssueSummary]:
        """Open issues, oldest first, each marked when an open pull request references it."""
        args = ["issue", "list", "-R", repo, "--state", "open", "--limit", ALL]
        args += ["--json", "number,title,labels,url,createdAt,body,milestone"]
        if label:
            args += ["--label", label]
        issues = self._json(*args)
        pulls = self._json(
            "pr", "list", "-R", repo, "--state", "open", "--limit", ALL,
            "--json", "number,body,closingIssuesReferences",
        )  # fmt: skip
        taken = referenced_issues(pulls)
        return sorted(
            (
                IssueSummary(
                    number=int(i["number"]),
                    title=str(i["title"]),
                    labels=tuple(str(lb["name"]) for lb in i.get("labels", []) or []),
                    url=str(i.get("url", "")),
                    created_at=str(i.get("createdAt", "")),
                    has_pr=int(i["number"]) in taken,
                    label_colors=tuple(
                        str(lb.get("color") or "") for lb in i.get("labels", []) or []
                    ),
                    body=str(i.get("body") or ""),
                    milestone=str((i.get("milestone") or {}).get("title") or ""),
                    milestone_due=str((i.get("milestone") or {}).get("dueOn") or ""),
                )
                for i in issues
            ),
            key=lambda i: i.number,
        )

    def pr_for_issue(self, repo: str, issue: int, since: float) -> str | None:
        """The one open pull request opened since `since` that references `issue` (S4.5)."""
        pulls = self._json(
            "pr", "list", "-R", repo, "--state", "open", "--limit", "100",
            "--json", "url,createdAt,body,closingIssuesReferences",
        )  # fmt: skip
        start = datetime.fromtimestamp(since, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        found = [
            str(p["url"])
            for p in pulls or []
            if str(p.get("createdAt", "")) >= start and issue in referenced_issues([p])
        ]
        return found[0] if len(found) == 1 else None

    def repo_names(self, owner: str = "") -> list[str]:
        """Repositories to suggest (U1): the signed-in user's, or an owner's."""
        args = ["repo", "list", *([owner] if owner else []), "--limit", "1000"]
        rows = self._json(*args, "--json", "nameWithOwner")
        return [str(r["nameWithOwner"]) for r in rows]

    def open_issue_count(self, repo: str) -> int:
        """Open issues, pull requests not counted (U1)."""
        owner, name = repo.split("/", 1)
        query = (
            "query($owner:String!,$name:String!){repository(owner:$owner,name:$name)"
            "{issues(states:OPEN){totalCount}}}"
        )
        data = self._json(
            "api", "graphql", "-f", f"query={query}", "-f", f"owner={owner}", "-f", f"name={name}"
        )
        return int(data["data"]["repository"]["issues"]["totalCount"])

    def labelled_issues(
        self, repo: str, label: str, etag: str | None
    ) -> tuple[list[tuple[int, str]] | None, str | None]:
        """S3.7: a conditional request; an unchanged list answers 304, which costs no rate limit."""
        url = f"repos/{repo}/issues?state=open&labels={quote(label)}&per_page=100"
        args = ["api", "-i", url]
        if etag:
            args += ["-H", f"If-None-Match: {etag}"]
        try:
            out = self.run(args)
        except GitHubError as e:
            if "HTTP 304" in str(e):
                return None, etag
            raise
        head, _, body = out.replace("\r\n", "\n").partition("\n\n")
        found = re.search(r"^etag:\s*(.+)$", head, re.IGNORECASE | re.MULTILINE)
        items = json.loads(body or "[]")
        issues = sorted(
            (int(i["number"]), str(i["title"])) for i in items if "pull_request" not in i
        )
        return issues, found.group(1).strip() if found else None

    def open_issues(self, repo: str, label: str | None, limit: int) -> list[tuple[int, str]]:
        free = [i for i in self.issue_summaries(repo, label) if not i.has_pr]
        return [(i.number, i.title) for i in free][:limit]
