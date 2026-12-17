"""SPEC §8 — answer, cancel and resume, shared by the command line and the UI."""

from dataclasses import replace

import pytest

from tests.application.fakes import MemoryStore
from web_ai_agent.application import control
from web_ai_agent.application.control import answer, cancel, resume, retry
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


def test_a_failed_task_is_retried_as_a_fresh_attempt_keeping_its_pr_S3_5a() -> None:
    failed = replace(
        T,
        state=TaskState.FAILED,
        reason="the answer vanished",
        tab=7,
        session_url="https://chatgpt.com/c/x",
        recoveries=5,
        nudges=2,
        reviews=1,
        findings=("lint",),
        explanation="it stopped",
        pr="https://github.com/octo/widgets/pull/9",
        model="GPT-6.2",
        cleanup="delete",
    )
    s = store_with(failed)
    retry(s, "t1", 5.0)
    t = s.load("t1")
    assert t.state is TaskState.QUEUED and t.reason == "retried"
    assert (t.tab, t.session_url, t.recoveries, t.nudges, t.reviews) == (None, None, 0, 0, 0)
    assert (t.findings, t.explanation) == ((), None)
    assert (t.pr, t.model, t.cleanup, t.issue) == (failed.pr, "GPT-6.2", "delete", 1)
    assert t.history[-1].state == "queued"


@pytest.mark.parametrize("state", [TaskState.DONE, TaskState.WORKING, TaskState.QUEUED])
def test_only_a_failed_task_can_be_retried_S3_5a(state: TaskState) -> None:
    with pytest.raises(ValueError, match="not failed"):
        retry(store_with(replace(T, state=state)), "t1", 5.0)


def test_a_queued_task_is_removed_S3_5c() -> None:
    store = MemoryStore()
    store.save(Task(id="t1", repo="octo/widgets", created_at=0, issue=1))
    control.remove(store, "t1")
    assert [t.id for t in store.all()] == []


def test_a_task_that_opened_a_chat_is_not_removed_S3_5c() -> None:
    store = MemoryStore()
    t = Task(id="t1", repo="octo/widgets", created_at=0, issue=1, session_url="https://c/1")
    store.save(t.moved(TaskState.WORKING, "work prompt sent", 1))
    with pytest.raises(ValueError, match="opened a chat"):
        control.remove(store, "t1")
