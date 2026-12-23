"""SPEC §3.6, §9 U1 — tasks and the repository list on disk."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from web_ai_agent.adapters import store
from web_ai_agent.adapters.store import FileStore, Lock, RepoList
from web_ai_agent.domain.task import Task, TaskState


def test_a_task_survives_a_round_trip(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    t = Task(id="tabc123", repo="octo/widgets", created_at=1.0, issue=3, checks=(1, 2, 3))
    t = t.moved(TaskState.OPENING, "started", 2.0)
    store.save(t)
    assert FileStore(tmp_path).load("tabc123") == t
    assert [x.id for x in store.all()] == ["tabc123"]


def test_repositories_are_added_once_kept_sorted_and_removed(tmp_path: Path) -> None:
    repos = RepoList(tmp_path)
    repos.add("octo/widgets")
    repos.add("Hawkynt/WebAiAgent")
    repos.add("octo/widgets")
    assert RepoList(tmp_path).all() == ["Hawkynt/WebAiAgent", "octo/widgets"]
    repos.remove("octo/widgets")
    assert repos.all() == ["Hawkynt/WebAiAgent"]


def test_a_malformed_repository_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        RepoList(tmp_path).add("not a repo")


def test_a_task_is_deleted_S3_5c(tmp_path: Path) -> None:
    store = FileStore(tmp_path)
    store.save(Task(id="tabc123", repo="octo/widgets", created_at=1.0, issue=3))
    store.delete("tabc123")
    assert list(store.all()) == []


def test_the_schedule_survives_a_restart_U5b(tmp_path: Path) -> None:
    from web_ai_agent.adapters.store import Settings
    from web_ai_agent.domain.schedule import Schedule

    assert Settings(tmp_path).schedule() == Schedule()
    nights = Schedule.window("22:00", "06:00", [0, 1])
    Settings(tmp_path).save_schedule(nights)
    assert Settings(tmp_path).schedule() == nights


def test_watches_are_kept_with_their_options_S3_7(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from web_ai_agent.adapters.store import Settings

    assert Settings(tmp_path).watches() == {}
    w = {"octo/widgets": {"label": "web-ai", "options": {"model": "GPT-6.2"}}}
    Settings(tmp_path).save_watches(w)
    assert Settings(tmp_path).watches() == w


def test_the_ledger_appends_reads_and_is_filled_once_from_settled_tasks_U11(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from dataclasses import replace

    from web_ai_agent.adapters.store import Ledger
    from web_ai_agent.domain.task import Event, Task, TaskState
    from web_ai_agent.domain.usage import run_of

    done = replace(
        Task(id="t1", repo="o/r", created_at=0, issue=1),
        state=TaskState.DONE,
        history=(Event(0, "opening", ""), Event(600, "done", "ok")),
    )
    running = Task(id="t2", repo="o/r", created_at=0, issue=2)
    ledger = Ledger(tmp_path)
    assert ledger.backfill([done, running]) == 1
    assert ledger.backfill([done]) == 0  # once only: the file exists now
    r = run_of(replace(done, id="t3"))
    assert r is not None
    ledger.append(r)
    assert [x.task for x in Ledger(tmp_path).runs()] == ["t1", "t3"]
    (tmp_path / "history.jsonl").open("a").write("not json\n")
    assert len(Ledger(tmp_path).runs()) == 2  # a broken line is skipped


def test_a_live_process_holds_the_lock_and_a_dead_one_does_not_S5_3a(tmp_path: Path) -> None:
    lock = Lock(tmp_path)
    with subprocess.Popen([sys.executable, "-c", "input()"], stdin=subprocess.PIPE) as other:
        lock.path.write_text(str(other.pid))
        assert lock.holder() == other.pid and not lock.acquire()
        other.communicate(b"\n")
    assert lock.holder() is None and lock.acquire()
    assert lock.holder() == os.getpid()
    lock.release()
    assert not lock.path.exists()


def test_asking_who_holds_the_lock_sends_no_signal_on_windows_S5_3a(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Signal 0 is CTRL_C_EVENT there: os.kill(pid, 0) interrupts the console instead of asking.
    def kill(pid: int, sig: int) -> None:
        raise AssertionError("a Ctrl+C was sent")

    monkeypatch.setattr(store.os, "kill", kill)
    monkeypatch.setattr(store.sys, "platform", "win32")
    monkeypatch.setattr(store, "_windows_alive", lambda pid: pid == 42, raising=False)
    lock = Lock(tmp_path)
    lock.path.write_text("42")
    assert lock.holder() == 42
    lock.path.write_text("43")
    assert lock.holder() is None
