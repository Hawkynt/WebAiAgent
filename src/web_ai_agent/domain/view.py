"""What one row of the UI's task grid shows (SPEC §9 U5). Pure."""

from __future__ import annotations

import re
from typing import Any

from .task import Task, TaskState

STATE_LOOK: dict[TaskState, tuple[str, str]] = {
    TaskState.QUEUED: ("⏳", "grey"),
    TaskState.OPENING: ("🚪", "lightblue"),
    TaskState.PROMPTING: ("✍️", "lightblue"),
    TaskState.WORKING: ("🤖", "blue"),
    TaskState.REVIEWING: ("🔍", "violet"),
    TaskState.NEEDS_INPUT: ("❓", "amber"),
    TaskState.PAUSED: ("⏸️", "orange"),
    TaskState.DONE: ("✅", "green"),
    TaskState.FAILED: ("❌", "red"),
}

_PR_NUMBER = re.compile(r"/pull/(\d+)")


def short(text: str, limit: int) -> str:
    """One line, at most `limit` characters, a cut marked with an ellipsis."""
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def runtime(task: Task, now: float) -> int | None:
    """Seconds from the start of work (`opening`) to now, or to the settling state."""
    start = next((e.at for e in task.history if e.state == TaskState.OPENING.value), None)
    if start is None:
        return None
    end = now
    if task.state.settled:
        end = next((e.at for e in reversed(task.history) if e.state == task.state.value), now)
    return max(0, int(end - start))


def clock(seconds: int | None) -> str:
    if seconds is None:
        return ""
    h, rest = divmod(seconds, 3600)
    return f"{h}:{rest // 60:02d}:{rest % 60:02d}"


def change(task: Task) -> str:
    if not task.pr:
        return ""
    parts = ["draft" if task.pr_draft else "ready"] if task.pr_draft is not None else []
    passed, pending, failed = task.checks
    counts = " ".join(
        f"{mark}{n}" for mark, n in (("✅", passed), ("⏳", pending), ("❌", failed)) if n
    )
    if counts:
        parts.append(counts)
    return " · ".join(parts)


def actions(task: Task) -> list[str]:
    if task.state is TaskState.FAILED:
        return ["retry", "remove"]  # S3.5a, S3.5c
    if task.state.settled:
        return ["remove"]
    first = {TaskState.NEEDS_INPUT: ["answer"], TaskState.PAUSED: ["resume"]}.get(task.state, [])
    return [*first, "cancel", "remove"]  # S3.5c: anything can go


def task_row(task: Task, now: float) -> dict[str, Any]:
    emoji, colour = STATE_LOOK[task.state]
    reason = task.reason or ("waiting for a free slot" if task.state is TaskState.QUEUED else "")
    title = task.issue_title or short(task.issue_text, 200)
    explanation = task.explanation if task.explanation != task.reason else None
    full_status = "\n\n".join(
        part
        for part in (
            reason,
            f"Explanation: {explanation}" if explanation else "",
            f"Question: {task.question}" if task.question else "",
            "\n".join(f"Finding: {f}" for f in task.findings),
            "\n".join(f"Note: {n}" for n in task.notes),
        )
        if part
    )
    m = _PR_NUMBER.search(task.pr or "")
    seconds = runtime(task, now)
    return {
        "id": task.id,
        "state": task.state.value,
        "emoji": emoji,
        "colour": colour,
        "repo": task.repo,
        "issue": f"#{task.issue}" if task.issue else "text",
        "issue_url": f"https://github.com/{task.repo}/issues/{task.issue}" if task.issue else None,
        "title": short(title, 60),
        "title_full": title + (f"\n\n{task.issue_text}" if task.issue_text.strip() else ""),
        "status": short(
            f"❓ {task.question}"
            if task.state is TaskState.NEEDS_INPUT and task.question
            else reason,
            80,
        ),
        "status_full": full_status,
        "runtime": clock(seconds),
        "runtime_seconds": seconds,
        "running": seconds is not None and not task.state.settled,
        "pr": task.pr,
        "pr_number": int(m.group(1)) if m else None,
        "change": change(task),
        "chat": task.session_url,
        "model": task.model,
        "thinking": task.thinking,
        "project": task.project,
        "cleanup": task.cleanup,
        "park": task.park,
        "created_at": task.created_at,
        "actions": actions(task),
        "removable": task.removable,  # S3.5c: counted by Remove queued
        "why": "\n\n".join(p for p in (task.reason, explanation) if p)
        if task.state is TaskState.FAILED
        else "",
    }
