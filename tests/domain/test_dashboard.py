"""SPEC §9 U9 — the dashboard's numbers."""

from dataclasses import replace

from web_ai_agent.domain.dashboard import dashboard
from web_ai_agent.domain.task import Task, TaskState

NOW = 1_000_000.0
HOUR = 3600.0


def task(i: int, *moves: tuple[TaskState, float], pr: str = "") -> Task:
    t = Task(id=f"t{i}", repo="octo/widgets", created_at=NOW - 30 * HOUR, issue=i)
    for state, at in moves:
        t = t.moved(state, "x", at)
    return replace(t, pr=pr or None)


def test_the_pipeline_counts_each_stage_and_what_left_it_U9() -> None:
    d = dashboard(
        [
            task(1),
            task(2, (TaskState.OPENING, NOW - 50)),
            task(3, (TaskState.OPENING, NOW - 90), (TaskState.PROMPTING, NOW - 80)),
            task(4, (TaskState.OPENING, NOW - 90), (TaskState.WORKING, NOW - 70)),
            task(5, (TaskState.OPENING, NOW - 90), (TaskState.REVIEWING, NOW - 10)),
            task(6, (TaskState.OPENING, NOW - 90), (TaskState.NEEDS_INPUT, NOW - 10)),
            task(7, (TaskState.OPENING, NOW - 90), (TaskState.PAUSED, NOW - 10)),
        ],
        NOW,
    )
    assert d["pipeline"] == {"queued": 1, "starting": 2, "working": 1, "reviewing": 1, "done": 0}
    assert d["aside"] == {"needs_you": 1, "paused": 1, "failed": 0}
    assert d["in_flight"] == 4 and d["needs_you"] == 1 and d["total"] == 7


def test_success_rate_and_median_runtime_count_only_settled_tasks_U9() -> None:
    done = [
        task(i, (TaskState.OPENING, NOW - 9000), (TaskState.DONE, NOW - 9000 + m * 60), pr=f"p{i}")
        for i, m in ((1, 10), (2, 20), (3, 40))
    ]
    failed = task(4, (TaskState.OPENING, NOW - 500), (TaskState.FAILED, NOW - 100), pr="p4")
    d = dashboard([*done, failed, task(5)], NOW)
    assert d["success_rate"] == 75
    assert d["median_minutes"] == 20
    assert d["prs"] == 4


def test_nothing_settled_has_no_rate_and_no_median_U9() -> None:
    d = dashboard([task(1)], NOW)
    assert d["success_rate"] is None and d["median_minutes"] is None


def test_the_chart_puts_settled_tasks_into_their_hour_of_the_last_day_U9() -> None:
    d = dashboard(
        [
            task(1, (TaskState.OPENING, NOW - 2 * HOUR), (TaskState.DONE, NOW - 10)),
            task(2, (TaskState.OPENING, NOW - 2 * HOUR), (TaskState.DONE, NOW - HOUR - 10)),
            task(3, (TaskState.OPENING, NOW - 2 * HOUR), (TaskState.FAILED, NOW - 20)),
            task(4, (TaskState.OPENING, NOW - 30 * HOUR), (TaskState.DONE, NOW - 25 * HOUR)),
        ],
        NOW,
    )
    hours = d["hours"]
    assert len(hours) == 24
    assert hours[-1] == {"done": 1, "failed": 1}  # the hour up to now is the last bar
    assert hours[-2] == {"done": 1, "failed": 0}
    assert sum(h["done"] + h["failed"] for h in hours) == 3  # older than a day is left out
    assert d["done_today"] == 2
