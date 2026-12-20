"""The model ledger and what it says per model (SPEC U11/U12). Pure: time comes in as a number.

The model colours follow GitHubIssueWorker's `ui/model_colors.py` (same owner, LGPL-3.0): a maker
owns a segment of the hue wheel, a model name a fixed place inside it, so a new model never
repaints an old one.
"""

from __future__ import annotations

import zlib
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from statistics import median
from typing import Any

from .task import Task, TaskState

DAY = 86400.0
WEEK = 7 * DAY
THIN_WEEK = 3  # fewer runs than this and a point is left out of the chart's line
SPAN = 4  # a point is the rate over its week and the three before it


@dataclass(frozen=True)
class Run:
    """One ledger line: a task that settled."""

    at: float
    model: str  # provider · model · thinking
    outcome: str  # done | failed | skipped
    minutes: float
    repo: str
    issue: int | None
    nudges: int
    reviews: int
    pr: str
    reason: str
    task: str

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> Run:
        known = {f: data.get(f) for f in cls.__dataclass_fields__}
        return cls(
            at=float(known["at"] or 0),
            model=str(known["model"] or "?"),
            outcome=str(known["outcome"] or "failed"),
            minutes=float(known["minutes"] or 0),
            repo=str(known["repo"] or ""),
            issue=int(known["issue"]) if known["issue"] is not None else None,
            nudges=int(known["nudges"] or 0),
            reviews=int(known["reviews"] or 0),
            pr=str(known["pr"] or ""),
            reason=str(known["reason"] or ""),
            task=str(known["task"] or ""),
        )


def model_of(task: Task) -> str:
    return f"{task.provider} · {task.model or 'default'} · {task.thinking or 'default'}"


def run_of(task: Task) -> Run | None:
    """The ledger line of a settled task, else None."""
    if task.state not in (TaskState.DONE, TaskState.FAILED) or not task.history:
        return None
    end = task.history[-1].at
    starts = [e.at for e in task.history if e.state == "opening"]
    start = starts[0] if starts else task.created_at
    outcome = task.state.value
    if task.state is TaskState.DONE and task.reason.startswith("skipped"):
        outcome = "skipped"
    return Run(
        at=end,
        model=model_of(task),
        outcome=outcome,
        minutes=max(0.0, (end - start) / 60),
        repo=task.repo,
        issue=task.issue,
        nudges=task.nudges,
        reviews=task.reviews,
        pr=task.pr or "",
        reason=task.reason[:300],
        task=task.id,
    )


def _rate(done: int, failed: int) -> int | None:
    return round(100 * done / (done + failed)) if done + failed else None


def model_stats(runs: Iterable[Run], now: float, days: float | None) -> list[dict[str, Any]]:
    """Per model over the last `days` (None: all time), most runs first."""
    by: dict[str, list[Run]] = defaultdict(list)
    for r in runs:
        if days is None or r.at >= now - days * DAY:
            by[r.model].append(r)
    out = []
    for model, rs in by.items():
        done = [r for r in rs if r.outcome == "done"]
        failed = sum(1 for r in rs if r.outcome == "failed")
        worked = [r for r in rs if r.outcome != "skipped"]
        n = len(worked) or 1
        out.append(
            {
                "model": model,
                "colour": model_colour(model),
                "runs": len(rs),
                "done": len(done),
                "failed": failed,
                "skipped": len(rs) - len(done) - failed,
                "success": _rate(len(done), failed),
                "median_minutes": round(median(r.minutes for r in done)) if done else None,
                "reviews_per_run": round(sum(r.reviews for r in worked) / n, 1),
                "nudges_per_run": round(sum(r.nudges for r in worked) / n, 1),
                "first": min(r.at for r in rs),
                "last": max(r.at for r in rs),
            }
        )
    return sorted(out, key=lambda s: (-s["runs"], s["model"]))


def weekly(runs: Iterable[Run], now: float, weeks: int = 26) -> dict[str, Any]:
    """Each model's success rate week by week, oldest first, each over `SPAN` weeks; thin points
    are None."""
    start = now - weeks * WEEK
    early = start - (SPAN - 1) * WEEK
    cells = weeks + SPAN - 1
    counts: dict[str, list[list[int]]] = defaultdict(lambda: [[0, 0] for _ in range(cells)])
    for r in runs:
        if r.at < early or r.outcome == "skipped":
            continue
        i = min(cells - 1, int((r.at - early) // WEEK))
        counts[r.model][i][0 if r.outcome == "done" else 1] += 1
    series = {}
    for m, c in counts.items():
        points: list[dict[str, int | None] | None] = []
        for i in range(weeks):
            d = sum(x[0] for x in c[i : i + SPAN])
            f = sum(x[1] for x in c[i : i + SPAN])
            points.append({"runs": d + f, "success": _rate(d, f)} if d + f >= THIN_WEEK else None)
        if any(points):
            series[m] = points
    return {
        "weeks": [start + i * WEEK for i in range(weeks)],
        "series": series,
        "colours": {m: model_colour(m) for m in series},
    }


_MAKERS = {  # the words that say which maker built a model (GitHubIssueWorker's table, cut down)
    "openai": ("chatgpt", "gpt", "openai", "codex", "o1", "o3", "o4"),
    "anthropic": ("claude", "opus", "sonnet", "haiku", "fable", "anthropic"),
    "google": ("gemini", "gemma", "google", "bard"),
}
_SEGMENTS = {"openai": (150, 70), "anthropic": (40, 50), "google": (235, 60), "other": (300, 60)}
_LIGHTNESS = (0.63, 0.49, 0.565)


def _unit(key: str) -> float:
    return (zlib.crc32(key.encode()) % 100_000) / 100_000


def model_colour(model: str) -> str:
    """`oklch()` for a model: its maker's hue segment, its name's place and shade in it."""
    parts = [p.strip() for p in model.split("·")]
    words = " ".join(parts).lower().replace("-", " ").split()
    maker = next(
        (m for m, keys in _MAKERS.items() if any(w.startswith(keys) for w in words)), "other"
    )
    name = parts[1] if len(parts) > 1 else model
    hue, width = _SEGMENTS[maker]
    place = _unit(name.lower())
    h = (hue - width / 2 + width * (0.1 + 0.8 * place)) % 360
    shade = _LIGHTNESS[int(_unit(model.lower()) * len(_LIGHTNESS)) % len(_LIGHTNESS)]
    return f"oklch({shade} 0.18 {h:.0f})"
