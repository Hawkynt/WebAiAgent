"""Local tests (SPEC S7.4): clone the head commit under ~/tmp, run the test command in the
background, remove the folder. Running a pull request's tests runs its code: opt-in only."""

from __future__ import annotations

import contextlib
import os
import shutil
import stat
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path

from ..domain.localtest import GUIDES, TestRun, test_command

TIMEOUT = 30 * 60.0

Clone = Callable[[str, str, Path], str]  # repo, branch, into -> the head sha cloned
Run = Callable[[str, Path, float], tuple[int, str]]  # command, cwd, timeout -> code, output


def gh_clone(repo: str, branch: str, into: Path) -> str:
    subprocess.run(
        ["gh", "repo", "clone", repo, str(into), "--", "--depth", "1", "--branch", branch],
        capture_output=True, text=True, check=True, timeout=600,
    )  # fmt: skip
    head = subprocess.run(
        ["git", "-C", str(into), "rev-parse", "HEAD"], capture_output=True, text=True, check=True
    )
    return head.stdout.strip()


def shell_run(command: str, cwd: Path, timeout: float) -> tuple[int, str]:
    try:
        done = subprocess.run(
            command, shell=True, cwd=cwd, capture_output=True, text=True, timeout=timeout
        )
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or "")
        return 124, f"{out}\n(stopped after {int(timeout)} s)"
    return done.returncode, done.stdout + done.stderr


def remove_tree(path: Path) -> None:
    """Remove a clone, also on Windows, where git's object files are read-only."""

    def writable(func: Callable[..., object], name: str, _exc: BaseException) -> None:
        with contextlib.suppress(OSError):
            os.chmod(name, stat.S_IWRITE)
            func(name)

    if path.exists():
        shutil.rmtree(path, onexc=writable)


def default_root() -> Path:
    return Path.home() / "tmp" / "webaiagent" / "worktrees"


class LocalRunner:
    """The `LocalTests` port: one background run per task and head commit."""

    def __init__(
        self, root: Path | None = None, clone: Clone = gh_clone, run: Run = shell_run
    ) -> None:
        self.root = root or default_root()
        self.clone, self.run = clone, run
        self._lock = threading.Lock()
        self._runs: dict[tuple[str, str], TestRun | None] = {}  # None while running

    def start(self, key: str, repo: str, branch: str, sha: str, command: str | None) -> None:
        with self._lock:
            if (key, sha) in self._runs:
                return
            self._runs[(key, sha)] = None
        threading.Thread(
            target=self._work, args=(key, repo, branch, sha, command), daemon=True
        ).start()

    def result(self, key: str, sha: str) -> TestRun | None:
        with self._lock:
            return self._runs.get((key, sha))

    def _work(self, key: str, repo: str, branch: str, sha: str, command: str | None) -> None:
        where = self.root / f"{key}-{sha[:7]}"
        remove_tree(where)
        try:
            head = self.clone(repo, branch, where)
            cmd = command or test_command(
                {
                    n: (where / n).read_text(errors="replace")
                    for n in GUIDES
                    if (where / n).is_file()
                }
            )
            if not cmd:
                found = TestRun(
                    ok=True, command="", output="", sha=sha, skipped="no test command found"
                )
            else:
                code, out = self.run(cmd, where, TIMEOUT)
                if code == 127:  # a tool missing on this machine: not the pull request's fault
                    raise OSError(
                        out.strip().splitlines()[-1] if out.strip() else "command not found"
                    )
                if head and head != sha and not head.startswith(sha):
                    out = f"(tested {head[:7]}, the branch moved on from {sha[:7]})\n{out}"
                found = TestRun(ok=code == 0, command=cmd, output=out, sha=sha)
        except (OSError, subprocess.SubprocessError) as e:
            found = TestRun(ok=True, command=command or "", output="", sha=sha,
                            skipped=f"could not run the tests here: {e}")  # fmt: skip
        finally:
            remove_tree(where)
        with self._lock:
            self._runs[(key, sha)] = found
