"""SPEC §3, §7 — reading GitHub through gh; shapes recorded from gh 2.x output."""

import json
from collections.abc import Sequence

import pytest

from web_ai_agent.adapters.github import (
    GhCli,
    check_state,
    facts_from,
    raise_for,
    referenced_issues,
)
from web_ai_agent.ports import GitHubError, GitHubUnreachable

URL = "https://github.com/octo/widgets/pull/3"
VIEW = {
    "state": "OPEN",
    "isDraft": True,
    "baseRefName": "main",
    "headRefName": "feature/12-sort",
    "headRepository": {"id": "R_1", "name": "widgets", "nameWithOwner": "octo/widgets"},
    "headRepositoryOwner": {"login": "octo"},
    "title": "+ sort",
    "body": "Closes #12",
    "files": [{"path": "src/w.py"}, {"path": "tests/test_w.py"}],
    "statusCheckRollup": [
        {"__typename": "CheckRun", "name": "smoke", "status": "COMPLETED", "conclusion": "SKIPPED"},
        {"__typename": "CheckRun", "name": "CI", "status": "COMPLETED", "conclusion": "SUCCESS"},
        {"__typename": "CheckRun", "name": "lint", "status": "COMPLETED", "conclusion": "FAILURE"},
        {"__typename": "CheckRun", "name": "e2e", "status": "IN_PROGRESS", "conclusion": ""},
        {"__typename": "StatusContext", "context": "train/full", "state": "PENDING"},
    ],
}
COMMITS = [
    {
        "sha": "abc1234ffff",
        "commit": {"message": "+ sort\n\nbody", "verification": {"verified": False}},
    },
]


def test_facts_are_read_from_gh_json() -> None:
    f = facts_from(URL, VIEW, COMMITS)
    assert f.repo == "octo/widgets"
    assert f.head_repo == "octo/widgets"
    assert f.commits[0].subject == "+ sort"
    assert not f.commits[0].signed
    assert f.files == ("src/w.py", "tests/test_w.py")
    assert [(c.name, c.state) for c in f.checks] == [
        ("smoke", "skipped"),
        ("CI", "pass"),
        ("lint", "fail"),
        ("e2e", "pending"),
        ("train/full", "pending"),
    ]


def test_status_contexts_map_success_failure_and_pending() -> None:
    assert check_state({"__typename": "StatusContext", "state": "SUCCESS"}) == "pass"
    assert check_state({"__typename": "StatusContext", "state": "ERROR"}) == "fail"
    assert check_state({"__typename": "StatusContext", "state": "EXPECTED"}) == "pending"


def test_issues_referenced_by_open_pull_requests_are_found() -> None:
    pulls = [
        {"body": "Closes #4, see also #9", "closingIssuesReferences": [{"number": 4}]},
        {"body": "owner/other#77 is unrelated", "closingIssuesReferences": []},
    ]
    assert referenced_issues(pulls) == {4, 9}


class Gh:
    def __init__(self, answers: dict[str, object]) -> None:
        self.answers = answers
        self.calls: list[list[str]] = []

    def __call__(self, args: Sequence[str]) -> str:
        self.calls.append(list(args))
        for prefix, answer in self.answers.items():
            if " ".join(args).startswith(prefix):
                return answer if isinstance(answer, str) else json.dumps(answer)
        raise AssertionError(f"unexpected gh {args}")


def test_open_issues_are_oldest_first_without_those_already_in_a_pull_request() -> None:
    gh = Gh(
        {
            "issue list": [
                {"number": 9, "title": "c"},
                {"number": 2, "title": "a"},
                {"number": 5, "title": "b"},
            ],
            "pr list": [{"body": "Closes #5", "closingIssuesReferences": []}],
        }
    )
    assert GhCli(gh).open_issues("octo/widgets", None, 10) == [(2, "a"), (9, "c")]


def test_an_existing_fork_is_reused() -> None:
    gh = Gh(
        {
            "api user": {"login": "me"},
            "api repos/octo/widgets/forks": [
                {"owner": {"login": "me"}, "full_name": "me/widgets-1"}
            ],
        }
    )
    assert GhCli(gh).ensure_fork("octo/widgets") == "me/widgets-1"
    assert not any(c[:2] == ["repo", "fork"] for c in gh.calls)


def test_a_missing_fork_is_created() -> None:
    gh = Gh({"api user": {"login": "me"}, "api repos/octo/widgets/forks": [], "repo fork": ""})
    assert GhCli(gh).ensure_fork("octo/widgets") == "me/widgets"
    assert ["repo", "fork", "octo/widgets", "--clone=false"] in gh.calls


def test_filing_an_issue_returns_its_number() -> None:
    gh = Gh({"issue create": "https://github.com/octo/widgets/issues/41\n"})
    assert GhCli(gh).file_issue("octo/widgets", "t", "b") == 41


def test_issues_carry_labels_and_whether_a_pull_request_references_them() -> None:
    gh = Gh(
        {
            "issue list": [
                {
                    "number": 9,
                    "title": "c",
                    "labels": [{"name": "bug"}],
                    "url": "u9",
                    "createdAt": "2026-12-01T00:00:00Z",
                },
                {"number": 5, "title": "b", "labels": [], "url": "u5", "createdAt": "x"},
            ],
            "pr list": [{"body": "Closes #5", "closingIssuesReferences": []}],
        }
    )
    issues = GhCli(gh).issue_summaries("octo/widgets")
    assert [(i.number, i.labels, i.has_pr) for i in issues] == [(5, (), True), (9, ("bug",), False)]


def test_issues_carry_label_colours_their_text_and_milestone_U2() -> None:
    gh = Gh(
        {
            "issue list": [
                {
                    "number": 3,
                    "title": "t",
                    "labels": [{"name": "bug", "color": "d73a4a"}],
                    "body": "the whole text",
                    "milestone": {"title": "v1", "dueOn": "2027-01-31T00:00:00Z"},
                },
                {"number": 4, "title": "u", "labels": [], "body": None, "milestone": None},
            ],
            "pr list": [],
        }
    )
    a, b = GhCli(gh).issue_summaries("octo/widgets")
    assert (a.labels, a.label_colors, a.body, a.milestone) == (
        ("bug",),
        ("d73a4a",),
        "the whole text",
        "v1",
    )
    assert a.milestone_due == "2027-01-31T00:00:00Z"
    assert (b.body, b.milestone, b.milestone_due) == ("", "", "")


def test_repository_names_for_suggestions_U1() -> None:
    gh = Gh({"repo list octo": [{"nameWithOwner": "octo/a"}, {"nameWithOwner": "octo/b"}]})
    assert GhCli(gh).repo_names("octo") == ["octo/a", "octo/b"]
    gh = Gh({"repo list --limit": [{"nameWithOwner": "me/x"}]})
    assert GhCli(gh).repo_names() == ["me/x"]


def test_the_open_issue_count_comes_from_graphql_U1() -> None:
    gh = Gh({"api graphql": {"data": {"repository": {"issues": {"totalCount": 42}}}}})
    assert GhCli(gh).open_issue_count("octo/widgets") == 42
    assert any("owner=octo" in c for c in gh.calls[0])


@pytest.mark.parametrize(
    "stderr",
    [
        'Get "https://api.github.com/repos/o/r/pulls/4/commits": net/http: TLS handshake timeout',
        "error connecting to api.github.com: dial tcp: lookup api.github.com: no such host",
        "read tcp 10.0.0.2:5->140.82.1.1:443: read: connection reset by peer",
        "HTTP 502: Bad Gateway (https://api.github.com/graphql)",
        "context deadline exceeded (Client.Timeout exceeded while awaiting headers)",
    ],
)
def test_gh_failing_on_the_network_is_github_unreachable_S5_8(stderr: str) -> None:
    with pytest.raises(GitHubUnreachable):
        raise_for("api repos/o/r", 1, stderr)


def test_any_other_gh_failure_is_a_github_error_S5_8() -> None:
    with pytest.raises(GitHubError, match="GraphQL: Could not resolve to a Repository") as e:
        raise_for("api graphql", 1, "GraphQL: Could not resolve to a Repository")
    assert not isinstance(e.value, GitHubUnreachable)


def test_a_gh_call_that_hangs_is_stopped_and_counts_as_github_away_S5_8(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess

    from web_ai_agent.adapters import github

    seen: dict[str, object] = {}

    def hang(*args: object, **kw: object) -> object:
        seen.update(kw)
        raise subprocess.TimeoutExpired("gh", kw.get("timeout") or 0)

    monkeypatch.setattr(github.subprocess, "run", hang)
    with pytest.raises(GitHubUnreachable, match="did not answer"):
        github.run_gh(["pr", "view", "1"])
    assert seen["timeout"] == 120


def test_all_open_issues_and_pull_requests_are_asked_for_not_a_first_few_U2() -> None:
    gh = Gh({"issue list": [], "pr list": []})
    GhCli(gh).issue_summaries("octo/widgets")
    for call in gh.calls:
        assert int(call[call.index("--limit") + 1]) >= 10_000, call


def test_an_issue_now_is_its_state_comment_times_and_the_open_prs_naming_it_S3_5b() -> None:
    gh = Gh(
        {
            "issue view 12": {
                "state": "OPEN",
                "comments": [{"createdAt": "2026-12-17T07:52:03Z"}],
            },
            "pr list": [
                {"url": "u1", "body": "Closes #12", "closingIssuesReferences": []},
                {"url": "u2", "body": "", "closingIssuesReferences": [{"number": 12}]},
                {"url": "u3", "body": "Closes #13", "closingIssuesReferences": []},
            ],
        }
    )
    now = GhCli(gh).issue_now("octo/widgets", 12)
    assert now.open and now.prs == ("u1", "u2")
    assert now.comments_since("2026-12-17T00:00:00Z") == 1


# S3.7: `gh api -i` prints the status line and headers, a blank line, then the body.
LABELLED_200 = (
    'HTTP/2.0 200 OK\r\nEtag: W/"abc"\r\nX-Ratelimit-Remaining: 4881\r\n\r\n'
    + json.dumps(
        [
            {"number": 5, "title": "Dark theme"},
            {"number": 7, "title": "+ a pull request", "pull_request": {"url": "x"}},
            {"number": 4, "title": "Sort by weight"},
        ]
    )
)


def test_labelled_issues_are_read_with_their_etag_and_pull_requests_left_out_S3_7() -> None:
    calls: list[Sequence[str]] = []

    def run(args: Sequence[str]) -> str:
        calls.append(args)
        return LABELLED_200

    issues, etag = GhCli(run).labelled_issues("octo/widgets", "web ai", None)
    assert issues == [(4, "Sort by weight"), (5, "Dark theme")]
    assert etag == 'W/"abc"'
    assert "repos/octo/widgets/issues?state=open&labels=web%20ai&per_page=100" in calls[0]
    assert not any("If-None-Match" in a for a in calls[0])


def test_an_unchanged_label_answers_304_and_nothing_S3_7() -> None:
    calls: list[Sequence[str]] = []

    def run(args: Sequence[str]) -> str:
        calls.append(args)
        raise_for("api", 1, "gh: HTTP 304")
        return ""

    issues, etag = GhCli(run).labelled_issues("octo/widgets", "web-ai", 'W/"abc"')
    assert issues is None and etag == 'W/"abc"'
    assert 'If-None-Match: W/"abc"' in calls[0]
