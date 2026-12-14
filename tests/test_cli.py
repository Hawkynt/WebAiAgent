"""SPEC §7 — task-scoped term exceptions from the command line."""

import json

from web_ai_agent.cli import _new_task, _tasks_for_run, parser
from web_ai_agent.domain.task import Task

from tests.application.fakes import FakeGitHub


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
    task = _new_task(FakeGitHub(), args, "octo/widgets", None, issue=12)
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
