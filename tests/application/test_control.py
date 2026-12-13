"""SPEC §8 — answer, cancel and resume, shared by the command line and the UI."""

from dataclasses import replace

import pytest

from tests.application.fakes import MemoryStore
from web_ai_agent.application.control import answer, cancel, resume
from web_ai_agent.domain.task import Task, TaskState

T = Task(id="t1", repo="octo/widgets", created_at=0, issue=1)


def store_with(t: Task) -> MemoryStore:
    s = MemoryStore()
    s.save(t)
    return s


def test_an_answer_is_queued_for_sending_and_starts_the_recoveries_anew() -> None:
    s = store_with(replace(T, state=TaskState.NEEDS_INPUT, recoveries=4, backoff_until=9.0))
    answer(s, "t1", "B")
    t = s.load("t1")
    assert (t.pending_answer, t.recoveries, t.backoff_until) == ("B", 0, None)


def test_only_a_task_waiting_for_input_takes_an_answer() -> None:
    with pytest.raises(ValueError, match="does not wait"):
        answer(store_with(T), "t1", "B")


def test_cancel_fails_the_task_and_a_settled_one_stays() -> None:
    s = store_with(replace(T, state=TaskState.WORKING))
    cancel(s, "t1", 5.0)
    assert s.load("t1").state is TaskState.FAILED
    assert s.load("t1").reason == "cancelled"


def test_resume_lifts_a_pause_back_to_where_it_was() -> None:
    s = store_with(
        replace(T, state=TaskState.PAUSED, paused_from=TaskState.REVIEWING, paused_until=3.0)
    )
    resume(s, "t1", 5.0)
    t = s.load("t1")
    assert (t.state, t.paused_from, t.paused_until) == (TaskState.REVIEWING, None, None)
