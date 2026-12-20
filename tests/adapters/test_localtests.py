"""SPEC S7.4 — the head commit is cloned under ~/tmp, tested in the background, and removed."""

import time
from pathlib import Path

from web_ai_agent.adapters.localtests import LocalRunner


def wait(runner: LocalRunner, key: str, sha: str):  # type: ignore[no-untyped-def]
    for _ in range(200):
        found = runner.result(key, sha)
        if found is not None:
            return found
        time.sleep(0.01)
    raise AssertionError("no result")


def test_a_run_clones_finds_the_command_runs_it_and_cleans_up_S7_4(tmp_path: Path) -> None:
    seen: dict[str, object] = {}

    def clone(repo: str, branch: str, into: Path) -> str:
        into.mkdir(parents=True)
        (into / "AGENTS.md").write_text("Run `pytest -q` before every commit.")
        seen["clone"] = (repo, branch)
        return "abc1234"

    def run(command: str, cwd: Path, timeout: float) -> tuple[int, str]:
        seen["run"] = (command, cwd.exists())
        return 1, "FAILED tests/test_x.py::test_y"

    runner = LocalRunner(tmp_path, clone=clone, run=run)
    runner.start("t1", "octo/widgets", "feature/1-x", "abc1234", None)
    result = wait(runner, "t1", "abc1234")
    assert seen["clone"] == ("octo/widgets", "feature/1-x")
    assert seen["run"] == ("pytest -q", True)
    assert not result.ok and "FAILED" in result.output and result.command == "pytest -q"
    assert list(tmp_path.iterdir()) == []  # the worktree is gone


def test_starting_twice_runs_once_and_another_head_is_a_new_run_S7_4(tmp_path: Path) -> None:
    runs: list[str] = []

    def clone(repo: str, branch: str, into: Path) -> str:
        into.mkdir(parents=True)
        return "sha"

    def run(command: str, cwd: Path, timeout: float) -> tuple[int, str]:
        runs.append(command)
        return 0, "ok"

    runner = LocalRunner(tmp_path, clone=clone, run=run)
    runner.start("t1", "o/r", "b", "s1", "make test")
    runner.start("t1", "o/r", "b", "s1", "make test")
    assert wait(runner, "t1", "s1").ok
    assert runner.result("t1", "s2") is None  # not tested yet
    assert runs == ["make test"]


def test_without_a_command_the_run_is_skipped_with_a_note_S7_4(tmp_path: Path) -> None:
    def clone(repo: str, branch: str, into: Path) -> str:
        into.mkdir(parents=True)
        return "sha"

    runner = LocalRunner(tmp_path, clone=clone, run=lambda c, d, t: (0, ""))
    runner.start("t1", "o/r", "b", "s1", None)
    result = wait(runner, "t1", "s1")
    assert result.ok and result.skipped == "no test command found"


def test_a_tool_missing_here_is_a_note_not_the_pull_requests_fault_S7_4(tmp_path: Path) -> None:
    def clone(repo: str, branch: str, into: Path) -> str:
        into.mkdir(parents=True)
        return "sha"

    runner = LocalRunner(
        tmp_path, clone=clone, run=lambda c, d, t: (127, "/bin/sh: line 1: ruff: command not found")
    )
    runner.start("t1", "o/r", "b", "s1", "ruff check . && pytest -q")
    result = wait(runner, "t1", "s1")
    assert result.ok and result.skipped.startswith("could not run the tests here: ")
    assert "ruff: command not found" in result.skipped
