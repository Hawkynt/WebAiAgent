"""SPEC §9 U5 — what one row of the task grid shows."""

from dataclasses import replace

from web_ai_agent.domain.task import Task, TaskState
from web_ai_agent.domain.view import STATE_LOOK, runtime, short, task_row

T0 = 1_000_000.0
BASE = Task(id="t1", repo="octo/widgets", created_at=T0, issue=12, issue_title="Sort widgets")


def started(at: float = T0 + 10) -> Task:
    return BASE.moved(TaskState.OPENING, "started", at)


def test_every_state_has_an_emoji_and_a_colour() -> None:
    assert set(STATE_LOOK) == set(TaskState)
    assert STATE_LOOK[TaskState.DONE] == ("✅", "green")
    assert STATE_LOOK[TaskState.NEEDS_INPUT] == ("❓", "amber")


def test_short_texts_keep_their_head_and_mark_the_cut() -> None:
    assert short("abc", 5) == "abc"
    assert short("a" * 70, 60) == "a" * 59 + "…"
    assert short("two\nlines", 60) == "two lines"


def test_runtime_runs_from_the_start_of_work_to_now() -> None:
    assert runtime(BASE, T0 + 99) is None  # still queued
    assert runtime(started(), T0 + 10 + 3725) == 3725


def test_runtime_stops_when_the_task_settles() -> None:
    t = started().moved(TaskState.DONE, "draft reviewed", T0 + 70)
    assert runtime(t, T0 + 9999) == 60


def test_a_row_shows_state_titles_and_tooltips() -> None:
    t = replace(started(), issue_title="x" * 100, reason="r" * 200)
    row = task_row(t, T0 + 15)
    assert row["emoji"] == "🚪"
    assert row["colour"] == "lightblue"
    assert row["title"].endswith("…") and len(row["title"]) == 60
    assert row["title_full"] == "x" * 100
    assert len(row["status"]) == 80
    assert row["runtime"] == "0:00:05"
    assert row["issue_url"] == "https://github.com/octo/widgets/issues/12"


def test_the_status_tooltip_carries_the_question_or_the_findings() -> None:
    asking = replace(started(), state=TaskState.NEEDS_INPUT, reason="asks", question="A or B?")
    assert "A or B?" in task_row(asking, T0)["status_full"]
    found = replace(started(), findings=("no test changed", "lint failed"))
    assert "lint failed" in task_row(found, T0)["status_full"]


def test_the_change_column_names_the_pr_its_draft_state_and_checks() -> None:
    t = replace(
        started(), pr="https://github.com/octo/widgets/pull/13", pr_draft=True, checks=(3, 1, 0)
    )
    row = task_row(t, T0)
    assert row["pr_number"] == 13
    assert row["change"] == "draft · ✅3 ⏳1"


def test_actions_follow_the_state() -> None:
    assert task_row(replace(started(), state=TaskState.NEEDS_INPUT), T0)["actions"] == [
        "answer",
        "cancel",
    ]
    assert task_row(replace(started(), state=TaskState.PAUSED), T0)["actions"] == [
        "resume",
        "cancel",
    ]
    assert task_row(replace(started(), state=TaskState.DONE), T0)["actions"] == []
    assert task_row(replace(started(), state=TaskState.FAILED), T0)["actions"] == ["retry"]


def test_a_text_issue_has_no_issue_link() -> None:
    row = task_row(replace(started(), issue=None, issue_title="Dark theme"), T0)
    assert row["issue"] == "text"
    assert row["issue_url"] is None


def test_a_fresh_queued_task_says_it_waits_for_a_slot() -> None:
    assert task_row(BASE, T0)["status"] == "waiting for a free slot"


def test_a_task_waiting_for_input_shows_its_question_as_status() -> None:
    asking = replace(
        started(), state=TaskState.NEEDS_INPUT, reason="needs-input", question="A or B?"
    )
    assert task_row(asking, T0)["status"] == "❓ A or B?"


def test_a_task_that_never_opened_a_chat_can_be_removed_S3_5c() -> None:
    from web_ai_agent.domain.view import actions

    assert actions(BASE) == ["remove"]
    paused = replace(BASE.moved(TaskState.PAUSED, "out of usage", T0), paused_from=TaskState.QUEUED)
    assert actions(paused) == ["resume", "remove"]
    chatting = replace(paused, paused_from=TaskState.WORKING, session_url="https://c/1")
    assert actions(chatting) == ["resume", "cancel"]
    assert BASE.removable and not chatting.removable
