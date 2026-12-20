"""SPEC S3.8 — a chat's patch applied in a clone, as the owner, pushed, pull request opened.

Real git against a local bare repository; gh is scripted. Signing is off: CI has no key."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from web_ai_agent.adapters.patches import GitPatches
from web_ai_agent.domain.task import Task
from web_ai_agent.ports import PatchRejected

ME = ("Owner Name", "owner@example.org")


def git(cwd: Path, *args: str) -> str:
    env_args = [
        "-c",
        "user.name=Someone",
        "-c",
        "user.email=s@example.com",
        "-c",
        "commit.gpgsign=false",
    ]
    done = subprocess.run(["git", *env_args, "-C", str(cwd), *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def origin(tmp_path: Path) -> Path:
    bare = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    work = tmp_path / "seed"
    subprocess.run(["git", "clone", "-q", str(bare), str(work)], check=True, capture_output=True)
    (work / "x.txt").write_bytes(b"a\n")
    git(work, "checkout", "-q", "-b", "main")
    git(work, "add", ".")
    git(work, "commit", "-q", "-m", "+ x")
    git(work, "push", "-q", "origin", "main")
    return bare


def series(tmp_path: Path, origin: Path, content: str = "b\n") -> str:
    work = tmp_path / "chat"
    subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True, capture_output=True)
    (work / "x.txt").write_bytes(content.encode())
    git(work, "commit", "-q", "-am", "* x says b")
    return git(work, "format-patch", "-1", "--stdout")


class Gh:
    def __init__(self, head: str = "") -> None:
        self.calls: list[list[str]] = []
        self.head = head

    def __call__(self, args: list[str]) -> str:
        self.calls.append(args)
        if args[:2] == ["pr", "view"]:
            return json.dumps({"headRefName": self.head})
        return "https://github.com/octo/widgets/pull/9\n"


def patches(tmp_path: Path, origin: Path, gh: Gh) -> GitPatches:
    return GitPatches(
        tmp_path / "work", gh=gh, remote=lambda r: str(origin), identity=lambda: ME, sign=False
    )


def task(**kw: object) -> Task:
    from dataclasses import replace

    base = Task(
        id="t1", repo="octo/widgets", created_at=0, issue=4, issue_title="x says b", patch=True
    )
    return replace(base, **kw)  # type: ignore[arg-type]


def test_a_series_is_applied_as_the_owner_pushed_and_a_draft_opened_S3_8(
    tmp_path: Path, origin: Path
) -> None:
    gh = Gh()
    done = patches(tmp_path, origin, gh).deliver(task(), series(tmp_path, origin), "* x says b")
    assert (
        done.pr == "https://github.com/octo/widgets/pull/9" and done.branch == "feature/4-x-says-b"
    )
    log = git(origin, "log", "--format=%an <%ae>|%s", "feature/4-x-says-b")
    assert log.splitlines()[0] == "Owner Name <owner@example.org>|* x says b"
    create = gh.calls[-1]
    assert create[:3] == ["pr", "create", "--draft"]
    body = create[create.index("--body") + 1]
    assert body.startswith("Closes #4") and "* x says b" in body
    assert create[create.index("--title") + 1] == "* x says b"
    assert not (tmp_path / "work" / "t1-patch").exists()


def test_a_plain_diff_becomes_one_commit_with_the_status_line_as_subject_S3_8(
    tmp_path: Path, origin: Path
) -> None:
    diff = "diff --git a/x.txt b/x.txt\n--- a/x.txt\n+++ b/x.txt\n@@ -1 +1 @@\n-a\n+b\n"
    patches(tmp_path, origin, Gh()).deliver(task(), diff, "x says b")
    assert (
        git(origin, "log", "-1", "--format=%an|%s", "feature/4-x-says-b").strip()
        == "Owner Name|* x says b"
    )


def test_a_patch_that_does_not_apply_is_rejected_and_nothing_pushed_S3_8(
    tmp_path: Path, origin: Path
) -> None:
    bad = series(tmp_path, origin).replace("-a\n+b", "-zzz\n+b")
    gh = Gh()
    with pytest.raises(PatchRejected) as e:
        patches(tmp_path, origin, gh).deliver(task(), bad, "x")
    assert e.value.ref == "main" and len(e.value.at) == 7
    assert "feature/4-x-says-b" not in git(origin, "branch", "--list")
    assert gh.calls == []


def test_a_later_round_goes_on_top_of_the_pull_requests_branch_S3_8(
    tmp_path: Path, origin: Path
) -> None:
    first = patches(tmp_path, origin, Gh()).deliver(task(), series(tmp_path, origin), "x")
    work = tmp_path / "chat"
    git(work, "checkout", "-q", "-b", "next", "origin/main")
    git(work, "fetch", "-q", "origin")
    git(work, "reset", "-q", "--hard", f"origin/{first.branch}")
    (work / "y.txt").write_bytes(b"y\n")
    git(work, "add", "y.txt")
    git(work, "commit", "-q", "-m", "+ y")
    more = git(work, "format-patch", "-1", "--stdout")
    gh = Gh(head=first.branch)
    done = patches(tmp_path, origin, gh).deliver(task(pr=first.pr), more, "+ y")
    assert done.pr == first.pr
    assert [c[:2] for c in gh.calls] == [["pr", "view"]]  # no second pull request
    subjects = git(origin, "log", "--format=%s", first.branch).split()
    assert subjects[:2] == ["+", "y"]
