"""The owner's interventions on a task (SPEC §8), shared by the command line and the UI."""

from __future__ import annotations

from dataclasses import replace

from ..domain.task import TaskState
from ..ports import Store


def answer(store: Store, task_id: str, text: str) -> None:
    """Queue the owner's answer; stepping in is a fresh start for recoveries and backoff."""
    t = store.load(task_id)
    if t.state is not TaskState.NEEDS_INPUT:
        raise ValueError(f"{t.id} does not wait for an answer ({t.state.value})")
    store.save(replace(t, pending_answer=text, recoveries=0, backoff=0.0, backoff_until=None))


def cancel(store: Store, task_id: str, now: float) -> None:
    t = store.load(task_id)
    if not t.state.settled:
        store.save(t.moved(TaskState.FAILED, "cancelled", now))


def resume(store: Store, task_id: str, now: float, browser: str | None = None) -> None:
    """Lift a pause; a browser chosen here becomes the task's (S5.9a)."""
    t = store.load(task_id)
    if browser:
        t = replace(t, browser=browser)
        store.save(t)
    if t.state is TaskState.PAUSED:
        back = t.paused_from or TaskState.WORKING
        store.save(
            replace(
                t.moved(back, "resumed", now),
                paused_from=None,
                paused_until=None,
                backoff_until=None,
            )
        )


def retry(store: Store, task_id: str, now: float) -> None:
    """Queue a failed task again as a fresh attempt (S3.5a)."""
    t = store.load(task_id)
    if t.state is not TaskState.FAILED:
        raise ValueError(f"{t.id} has not failed ({t.state.value})")
    store.save(t.retried(now))


def remove(store: Store, task_id: str) -> None:
    """S3.5c: a task that never opened a chat is deleted."""
    t = store.load(task_id)
    if not t.removable:
        raise ValueError(f"{t.id} opened a chat or is not waiting ({t.state.value}): cancel it")
    store.delete(task_id)
