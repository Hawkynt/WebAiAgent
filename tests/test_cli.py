"""SPEC §7, §8, §9 U0 — the command line: starting the page, status output (S8.1), allowed terms."""

import json
from pathlib import Path

import pytest

from tests.application.fakes import FakeGitHub
from web_ai_agent.adapters.store import FileStore
from web_ai_agent.application.tasks import TaskFactory
from web_ai_agent.cli import _options, _tasks_for_run, main, parse_args, parser
from web_ai_agent.domain.task import Task, TaskState


def test_no_command_starts_the_page_and_opens_it_U0() -> None:
    args = parse_args([])
    assert args.command == "ui"
    assert not args.no_open


def test_global_options_survive_the_implied_ui() -> None:
    args = parse_args(["--state-dir", "/x"])
    assert args.command == "ui" and Path(args.state_dir) == Path("/x")  # \\x on Windows


def test_the_pages_own_options_work_without_naming_it() -> None:
    args = parse_args(["--state-dir", "/x", "--parallel", "5", "--no-open"])
    assert args.command == "ui" and args.parallel == 5 and args.no_open


def test_ui_opens_the_page_unless_told_not_to() -> None:
    assert not parse_args(["ui"]).no_open
    assert parse_args(["ui", "--no-open"]).no_open
    assert not parse_args(["ui", "--open"]).no_open  # the old flag still parses


def test_supervising_commands_bring_the_page_along_U0() -> None:
    for argv in (["run", "o/r#1"], ["issues", "o/r"], ["resume"], ["answer", "t1", "B"]):
        args = parse_args(argv)
        assert args.ui_port == 8766 and not args.no_ui, argv
    assert parse_args(["resume", "--no-ui", "--ui-port", "9000"]).no_ui


def test_the_parser_still_lists_every_command() -> None:
    text = parser().format_help()
    for name in ("run", "issues", "status", "answer", "resume", "cancel", "retry", "ui", "doctor"):
        assert name in text


@pytest.fixture
def state_dir(tmp_path: Path) -> Path:
    store = FileStore(tmp_path)
    store.save(Task(id="tsecond", repo="owner/repo", created_at=2))
    store.save(
        Task(
            id="tfirst",
            repo="owner/repo",
            created_at=1,
            issue=12,
            issue_title="Status output",
            state=TaskState.NEEDS_INPUT,
            reason="waiting for input",
            pr="https://github.com/owner/repo/pull/13",
            session_url="https://example.com/session",
            chat_url="https://example.com/project",
            question="Which option?",
            findings=("first finding", "second finding"),
            notes=("a note",),
        )
    )
    return tmp_path


FIRST = {
    "id": "tfirst",
    "repo": "owner/repo",
    "issue": 12,
    "title": "Status output",
    "state": "needs-input",
    "reason": "waiting for input",
    "pr": "https://github.com/owner/repo/pull/13",
    "chat": "https://example.com/session",
    "question": "Which option?",
    "findings": ["first finding", "second finding"],
    "notes": ["a note"],
}

SECOND = {
    "id": "tsecond",
    "repo": "owner/repo",
    "issue": None,
    "title": None,
    "state": "queued",
    "reason": None,
    "pr": None,
    "chat": None,
    "question": None,
    "findings": [],
    "notes": [],
}


def test_s8_1_given_tasks_when_json_status_then_array_in_store_order(
    state_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--state-dir", str(state_dir), "status", "--json"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == [FIRST, SECOND]
    assert captured.err == ""


@pytest.mark.parametrize("args", [("tfirst", "--json"), ("--json", "tfirst")])
def test_s8_1_given_task_id_when_json_status_then_one_object(
    state_dir: Path, capsys: pytest.CaptureFixture[str], args: tuple[str, ...]
) -> None:
    assert main(["--state-dir", str(state_dir), "status", *args]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == FIRST
    assert captured.err == ""


def test_s8_1_given_empty_store_when_json_status_then_empty_array(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--state-dir", str(tmp_path), "status", "--json"]) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == []
    assert captured.err == ""


@pytest.mark.parametrize("options", [(), ("--json",)])
def test_s8_1_given_unknown_id_when_status_then_usage_error(
    state_dir: Path, capsys: pytest.CaptureFixture[str], options: tuple[str, ...]
) -> None:
    assert main(["--state-dir", str(state_dir), "status", "tmissing", *options]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "tmissing" in captured.err


def test_s8_1_given_task_when_plain_status_then_existing_output(
    state_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["--state-dir", str(state_dir), "status", "tfirst"]) == 0
    captured = capsys.readouterr()
    assert captured.out == (
        "tfirst  needs-input  owner/repo#12\n"
        "    pr: https://github.com/owner/repo/pull/13\n"
        "    chat: https://example.com/session\n"
        "    why: waiting for input\n"
        "    question: Which option?\n"
        "    finding: first finding\n"
        "    finding: second finding\n"
        "    note: a note\n"
    )
    assert captured.err == ""


def test_s7_3_run_assigns_repeatable_allowed_terms_to_each_new_task() -> None:
    args = parser().parse_args(
        [
            "run",
            "octo/widgets#12",
            "octo/other#13",
            "--allow-term",
            "ChatGPT",
            "--allow-term",
            "Gemini",
        ]
    )
    tasks = _tasks_for_run(FakeGitHub(), args, None)
    assert len(tasks) == 2
    assert all(t.allowed_terms == ("ChatGPT", "Gemini") for t in tasks)


def test_s7_3_issues_assigns_allowed_terms_to_new_tasks() -> None:
    args = parser().parse_args(["issues", "octo/widgets", "--allow-term", "ChatGPT"])
    task = TaskFactory(FakeGitHub(), lambda: 0.0).for_issue(
        "octo/widgets", 12, _options(args, None)
    )
    assert task.allowed_terms == ("ChatGPT",)


def test_s7_3_allowed_terms_survive_json_and_old_tasks_default_to_no_exceptions() -> None:
    args = parser().parse_args(["run", "octo/widgets#12", "--allow-term", "ChatGPT"])
    task = _tasks_for_run(FakeGitHub(), args, None)[0]
    saved = json.loads(json.dumps(task.to_dict()))
    assert Task.from_dict(saved) == task
    del saved["allowed_terms"]
    assert Task.from_dict(saved).allowed_terms == ()
    default_args = parser().parse_args(["run", "octo/widgets#12"])
    assert _tasks_for_run(FakeGitHub(), default_args, None)[0].allowed_terms == ()


def test_watch_takes_repositories_a_label_and_the_run_options_S3_7() -> None:
    args = parse_args(
        ["watch", "octo/widgets", "octo/other", "--label", "web-ai", "--model", "GPT-6.2"]
    )
    assert args.command == "watch" and args.repos == ["octo/widgets", "octo/other"]
    assert args.label == "web-ai" and args.interval == 120 and args.model == "GPT-6.2"


def test_stats_prints_each_model_from_the_ledger_U12(tmp_path, capsys) -> None:  # type: ignore[no-untyped-def]
    import json
    import time

    from web_ai_agent.adapters.store import Ledger
    from web_ai_agent.domain.usage import Run

    Ledger(tmp_path).append(
        Run(
            at=time.time(),
            model="chatgpt · GPT-6.2 · high",
            outcome="done",
            minutes=9,
            repo="o/r",
            issue=1,
            nudges=0,
            reviews=0,
            pr="",
            reason="",
            task="t1",
        )
    )
    assert main(["--state-dir", str(tmp_path), "stats", "--json"]) == 0
    (row,) = json.loads(capsys.readouterr().out)
    assert row["model"] == "chatgpt · GPT-6.2 · high" and row["success"] == 100
    assert main(["--state-dir", str(tmp_path), "stats"]) == 0
    assert "GPT-6.2" in capsys.readouterr().out


def test_given_version_flag_when_main_runs_then_package_version_is_printed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from web_ai_agent import __version__

    with pytest.raises(SystemExit) as exited:
        main(["--version"])
    assert exited.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_resign_is_opt_in_and_reaches_the_task_S3_9() -> None:
    def made(*more: str) -> Task:
        args = parse_args(["run", "o/r#1", *more])
        return _tasks_for_run(FakeGitHub(), args, None)[0]

    assert not made().resign
    assert made("--resign").resign
