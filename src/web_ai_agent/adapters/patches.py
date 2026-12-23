"""Patch delivery (SPEC S3.8): apply a chat's patch in a clone under ~/tmp, sign every commit as
the owner, push the branch (never forced) and open the draft pull request. And re-signing (S3.9):
rebuild a chat's own commits, signed; only that replaces a branch, with a lease."""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from pathlib import Path

from ..domain.patch import is_series, own_series, subject_of
from ..domain.resign import Rebuild
from ..domain.task import Task
from ..ports import Delivered, PatchRejected, ResignRefused, SigningFailed
from .localtests import remove_tree

Gh = Callable[[list[str]], str]  # gh arguments -> its standard output
RAW = ("--config", "core.autocrlf=false")  # the repository's own line endings, as patches have


def run_gh(args: list[str]) -> str:
    done = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=300)
    if done.returncode != 0:
        raise RuntimeError(f"gh {' '.join(args[:3])}: {done.stderr.strip()}")
    return done.stdout


def github_remote(repo: str) -> str:
    return f"https://github.com/{repo}.git"


def git_identity() -> tuple[str, str]:
    def get(key: str) -> str:
        found = subprocess.run(["git", "config", key], capture_output=True, text=True)
        return found.stdout.strip()

    return get("user.name"), get("user.email")


def _tail(text: str, lines: int = 25) -> str:
    return "\n".join(text.strip().splitlines()[-lines:])[-2000:]


def _signing_failed(text: str) -> bool:
    low = text.lower()
    return ("sign" in low and ("failed" in low or "error" in low)) or "gpg failed" in low


class GitPatches:
    """The `PatchDelivery` and `BranchSigner` ports on git and gh."""

    def __init__(
        self,
        root: Path | None = None,
        gh: Gh = run_gh,
        remote: Callable[[str], str] = github_remote,
        identity: Callable[[], tuple[str, str]] = git_identity,
        sign: bool = True,
    ) -> None:
        self.root = root or Path.home() / "tmp" / "webaiagent" / "worktrees"
        self.gh, self.remote, self.identity, self.sign = gh, remote, identity, sign

    def deliver(self, task: Task, patch: str, summary: str) -> Delivered:
        where = self.root / f"{task.id}-patch"
        remove_tree(where)
        name, email = self.identity()
        try:
            if task.pr:  # S3.8: later rounds go on top of the pull request's head branch
                head = json.loads(self.gh(["pr", "view", task.pr, "--json", "headRefName"]))
                branch, ref = head["headRefName"], head["headRefName"]
                self._git(
                    None, "clone", *RAW, "--branch", branch, self.remote(task.head_repo), str(where)
                )
            else:
                branch, ref = task.branch_hint, task.base
                self._git(None, "clone", *RAW, "--branch", ref, self.remote(task.repo), str(where))
                self._git(where, "checkout", "-b", branch)
            at = self._git(where, "rev-parse", "HEAD").strip()
            file = where / ".git" / "chat.patch"
            sign = ["-S"] if self.sign else []
            ident = ["-c", f"user.name={name}", "-c", f"user.email={email}"]
            if is_series(patch):
                file.write_bytes(own_series(patch, name, email).encode())
                done = self._try(where, *ident, "am", "-3", *sign, str(file))
                if done.returncode != 0:
                    self._try(where, "am", "--abort")
                    self._rejected(done, ref, at)
            else:
                file.write_bytes(patch.encode())
                done = self._try(where, "apply", "--3way", "--index", str(file))
                if done.returncode != 0:
                    self._rejected(done, ref, at)
                done = self._try(where, *ident, "commit", *sign, "-m", subject_of(summary))
                if done.returncode != 0:
                    self._rejected(done, ref, at)
            new = self._git(where, "rev-parse", "HEAD").strip()
            if new == at:
                raise PatchRejected("the patch changes nothing", ref, at[:7])
            self._git(where, "push", self.remote(task.head_repo), f"HEAD:refs/heads/{branch}")
            url = task.pr or self._open(task, where, at, branch)
            return Delivered(pr=url, branch=branch, head=new)
        finally:
            remove_tree(where)

    def resign(self, key: str, repo: str, branch: str, plan: Rebuild) -> None:
        """S3.9: the same trees under new commits: no file can change, nothing can conflict."""
        where = self.root / f"{key}-resign"
        remove_tree(where)
        name, email = self.identity()
        ref = f"refs/heads/{branch}"
        try:
            self._git(None, "clone", "--no-checkout", "--single-branch", "--branch", branch,
                      self.remote(repo), str(where))  # fmt: skip
            if self._git(where, "rev-parse", "HEAD").strip() != plan.head:
                raise ResignRefused("the branch has moved")
            parent = ""
            before = ""
            for sha, message in plan.commits:
                parents = self._git(where, "log", "-1", "--format=%P", sha).split()
                if len(parents) != 1:
                    raise ResignRefused(f"{sha[:7]} is a merge commit or has no parent")
                if before and parents[0] != before:
                    raise ResignRefused("the branch's commits are not in one line")
                before = sha
                env = {
                    "GIT_AUTHOR_NAME": name,
                    "GIT_AUTHOR_EMAIL": email,
                    "GIT_AUTHOR_DATE": self._git(where, "log", "-1", "--format=%aI", sha).strip(),
                    "GIT_COMMITTER_NAME": name,
                    "GIT_COMMITTER_EMAIL": email,
                }
                done = subprocess.run(
                    ["git", "-C", str(where), "commit-tree", *(["-S"] if self.sign else []),
                     "-p", parent or parents[0], "-F", "-", f"{sha}^{{tree}}"],
                    input=message.encode(), capture_output=True, timeout=600,
                    env={**os.environ, **env},
                )  # fmt: skip
                if done.returncode != 0:
                    raise SigningFailed(_tail(done.stderr.decode(errors="replace"), 5))
                parent = done.stdout.decode().strip()
            pushed = self._try(where, "push", f"--force-with-lease={ref}:{plan.head}",
                               self.remote(repo), f"{parent}:{ref}")  # fmt: skip
            if pushed.returncode != 0:
                if "stale info" in pushed.stderr:
                    raise ResignRefused("the branch has moved")
                raise ResignRefused(f"push refused: {_tail(pushed.stderr, 5)}")
        finally:
            remove_tree(where)

    def _open(self, task: Task, where: Path, at: str, branch: str) -> str:
        subjects = self._git(where, "log", "--reverse", "--format=%s", f"{at}..HEAD").splitlines()
        lines = [f"Closes #{task.issue}", ""] if task.issue else []
        lines += [*subjects, "", "! not verified here: the tests run in this pull request's CI"]
        head = branch if task.head_repo == task.repo else f"{task.head_repo.split('/')[0]}:{branch}"
        out = self.gh(
            ["pr", "create", "--draft", "--repo", task.repo, "--base", task.base, "--head", head,
             "--title", subjects[0], "--body", "\n".join(lines)]
        )  # fmt: skip
        return out.strip().splitlines()[-1]

    def _rejected(self, done: subprocess.CompletedProcess[str], ref: str, at: str) -> None:
        text = done.stdout + done.stderr
        if _signing_failed(text):
            raise SigningFailed(_tail(text, 5))
        raise PatchRejected(_tail(text), ref, at[:7])

    def _try(self, where: Path | None, *args: str) -> subprocess.CompletedProcess[str]:
        cwd = ["-C", str(where)] if where else []
        return subprocess.run(["git", *cwd, *args], capture_output=True, text=True, timeout=600)

    def _git(self, where: Path | None, *args: str) -> str:
        done = self._try(where, *args)
        if done.returncode != 0:
            raise RuntimeError(f"git {args[0]}: {_tail(done.stderr, 5)}")
        return done.stdout
