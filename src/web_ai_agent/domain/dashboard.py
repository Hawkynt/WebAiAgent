"""What the page's dashboard shows (SPEC §9 U9). Pure: time comes in as a number."""

from __future__ import annotations

from collections.abc import Iterable
from statistics import median
from typing import Any

from .task import Task, TaskState
from .view import runtime

HOUR = 3600.0
_STAGE = {
    TaskState.QUEUED: "queued",
    TaskState.OPENING: "starting",
    TaskState.PROMPTING: "starting",
    TaskState.WORKING: "working",
    TaskState.REVIEWING: "reviewing",
    TaskState.DONE: "done",
}
_ASIDE = {
    TaskState.NEEDS_INPUT: "needs_you",
    TaskState.PAUSED: "paused",
    TaskState.FAILED: "failed",
}
_IN_FLIGHT = {TaskState.OPENING, TaskState.PROMPTING, TaskState.WORKING, TaskState.REVIEWING}


def _settled_at(task: Task) -> float | None:
    if not task.state.settled:
        return None
    return next((e.at for e in reversed(task.history) if e.state == task.state.value), None)


def dashboard(tasks: Iterable[Task], now: float) -> dict[str, Any]:
    tasks = list(tasks)
    pipeline = dict.fromkeys(("queued", "starting", "working", "reviewing", "done"), 0)
    aside = dict.fromkeys(("needs_you", "paused", "failed"), 0)
    hours = [{"done": 0, "failed": 0} for _ in range(24)]
    minutes: list[float] = []
    for t in tasks:
        if t.state in _STAGE:
            pipeline[_STAGE[t.state]] += 1
        else:
            aside[_ASIDE[t.state]] += 1
        at = _settled_at(t)
        if at is not None and now - 24 * HOUR < at <= now:
            hours[23 - int((now - at) // HOUR)][t.state.value] += 1
        if t.state is TaskState.DONE:
            seconds = runtime(t, now)
            if seconds is not None:
                minutes.append(seconds / 60)
    settled = pipeline["done"] + aside["failed"]
    return {
        "total": len(tasks),
        "pipeline": pipeline,
        "aside": aside,
        "in_flight": sum(t.state in _IN_FLIGHT for t in tasks),
        "needs_you": aside["needs_you"],
        "prs": sum(bool(t.pr) for t in tasks),
        "success_rate": round(100 * pipeline["done"] / settled) if settled else None,
        "median_minutes": round(median(minutes)) if minutes else None,
        "hours": hours,
        "done_today": sum(h["done"] for h in hours),
    }
