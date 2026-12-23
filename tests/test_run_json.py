"""SPEC S8.2 — `run --json`: one result for another program, nothing else on stdout."""

import json
from pathlib import Path
from typing import Any

import pytest

from tests.application.fakes import Clock, FakeChat, FakeGitHub, Session, pr_report, report
from web_ai_agent import cli
from web_ai_agent.adapters.store import FileStore, Lock
from web_ai_agent.domain.task import Task, TaskState
from web_ai_agent.ports import GitHubError

PR = "https://github.com/octo/widgets/pull/7"


def always_pr(text: str, s: Session) -> str:
    return pr_report(7)


class World:
    """The command line's outside: a fake chat, a fake GitHub, a clock that does not wait."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
        self.root, self.chat, self.gh, self.clock = root, FakeChat(always_pr), FakeGitHub(), Clock()
        monkeypatch.setattr(cli, "_chats", lambda port: lambda t: self.chat)
        monkeypatch.setattr(cli, "GhCli", lambda: self.gh)
        monkeypatch.setattr(cli, "RealClock", lambda: self.clock)
        monkeypatch.setattr(cli, "browsers", lambda port: ["vivaldi"])

        def no_page(*_a: Any, **_k: Any) -> None:
            raise AssertionError("run --json serves no page")

        monkeypatch.setattr(cli, "_page", no_page)

    def run(self, *args: str) -> int:
        return cli.main(["--state-dir", str(self.root), "run", *args, "--json"])


@pytest.fixture
def world(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> World:
    return World(monkeypatch, tmp_path)


def test_the_result_is_the_only_thing_on_stdout_S8_2(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert world.run("octo/widgets#13", "octo/widgets#12") == cli.EXIT_OK
    out, err = capsys.readouterr()
    result = json.loads(out)
    assert [(t["issue"], t["state"], t["pr"]) for t in result] == [
        (13, "done", PR),
        (12, "done", PR),
    ]
    assert set(result[0]) == set(cli._status_record(Task(id="t", repo="o/r", created_at=0)))
    assert "queued" in err and "done" in err


def test_a_question_ends_the_run_with_the_question_in_the_result_S8_2(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.chat.respond = lambda _t, _s: report("status: needs-input", "question: A or B?")
    assert world.run("octo/widgets#12") == cli.EXIT_UNSETTLED
    (task,) = json.loads(capsys.readouterr().out)
    assert task["state"] == "needs-input" and "A or B?" in task["question"]


def test_a_signed_out_chat_ends_the_run_paused_S8_2(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.chat.signed_out = True
    assert world.run("octo/widgets#12") == cli.EXIT_UNSETTLED
    (task,) = json.loads(capsys.readouterr().out)
    assert task["state"] == "paused" and "signed out" in task["reason"]


def test_it_does_not_wait_for_the_tasks_of_others_S8_2(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    store = FileStore(world.root)
    store.save(Task(id="tother", repo="octo/widgets", created_at=0, issue=99))

    def respond(text: str, s: Session) -> str:
        return "still at it" if "#99" in s.sent[0] else pr_report(7)

    world.chat.respond = respond
    assert world.run("octo/widgets#12") == cli.EXIT_OK
    assert [t["issue"] for t in json.loads(capsys.readouterr().out)] == [12]
    assert store.load("tother").state is TaskState.WORKING  # worked along, not waited for


def test_a_running_supervisor_does_the_work_and_the_result_is_awaited_S8_2(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Lock, "holder", lambda self: 1)  # another process, all the time
    store, naps = FileStore(world.root), 0

    def other_supervisor(_seconds: float) -> None:
        nonlocal naps
        naps += 1
        if naps == 3:
            (t,) = store.all()
            store.save(t.moved(TaskState.DONE, "merged", 1.0))

    monkeypatch.setattr(world.clock, "sleep", other_supervisor)
    assert world.run("octo/widgets#12") == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out)[0]["reason"] == "merged"
    assert naps == 3 and world.chat.events == []


def test_it_takes_over_when_the_other_supervisor_ends_S8_2(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    real, looks = Lock.holder, iter([1, 1, 1])
    monkeypatch.setattr(Lock, "holder", lambda self: next(looks, None) or real(self))
    assert world.run("octo/widgets#12") == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out)[0]["pr"] == PR


def test_a_task_removed_meanwhile_is_reported_failed_S8_2(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Lock, "holder", lambda self: 1)
    store = FileStore(world.root)
    monkeypatch.setattr(
        world.clock, "sleep", lambda _s: [store.delete(t.id) for t in list(store.all())]
    )
    assert world.run("octo/widgets#12") == cli.EXIT_UNSETTLED
    (task,) = json.loads(capsys.readouterr().out)
    assert (task["issue"], task["state"], task["reason"]) == (12, "failed", "removed")


@pytest.mark.parametrize("args", [["nonsense"], [], ["octo/widgets#404"]])
def test_without_a_task_the_exit_code_is_2_and_stdout_empty_S8_2(
    world: World,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    args: list[str],
) -> None:
    def unknown(repo: str, number: int) -> tuple[str, str]:
        raise GitHubError("gh issue view 404: not found")

    monkeypatch.setattr(world.gh, "issue", unknown)
    assert world.run(*args) == cli.EXIT_USAGE
    out, err = capsys.readouterr()
    assert out == "" and err.strip()
    assert list(FileStore(world.root).all()) == []


def test_several_browsers_and_none_named_is_a_usage_error_S8_2(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cli, "browsers", lambda port: ["firefox", "vivaldi"])
    assert world.run("octo/widgets#12") == cli.EXIT_USAGE
    out, err = capsys.readouterr()
    assert out == "" and "name one with --browser" in err


def test_an_interrupted_run_still_reports_S8_2(
    world: World, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupt(_seconds: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(world.clock, "sleep", interrupt)
    assert world.run("octo/widgets#12") == cli.EXIT_UNSETTLED
    assert json.loads(capsys.readouterr().out)[0]["issue"] == 12
