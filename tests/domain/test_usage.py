"""SPEC U11/U12 — the ledger line a settled task leaves, and what the ledger says per model."""

from dataclasses import replace

from web_ai_agent.domain.task import Event, Task, TaskState
from web_ai_agent.domain.usage import (
    Run,
    model_colour,
    model_stats,
    run_of,
    weekly,
)

DAY = 86400.0
NOW = 1_797_500_000.0


def settled(state: TaskState, minutes: float, reason: str = "x", **kw: object) -> Task:
    t = Task(
        id="t1",
        repo="octo/widgets",
        created_at=NOW - 3600,
        issue=4,
        model="GPT-6.2",
        thinking="high",
    )
    t = replace(t, **kw)  # type: ignore[arg-type]
    history = (
        Event(NOW - 3600, "queued", "new"),
        Event(NOW - minutes * 60, "opening", "go"),
        Event(NOW, state.value, reason),
    )
    return replace(
        t,
        state=state,
        history=history,
        reason=reason,
        nudges=1,
        reviews=2,
        pr="https://github.com/octo/widgets/pull/9",
    )


def test_a_settled_task_leaves_one_ledger_line_U11() -> None:
    r = run_of(settled(TaskState.DONE, 20))
    assert r is not None
    assert (r.model, r.outcome, round(r.minutes), r.reviews, r.nudges) == (
        "chatgpt · GPT-6.2 · high",
        "done",
        20,
        2,
        1,
    )
    assert r.at == NOW and r.repo == "octo/widgets" and r.issue == 4
    assert Run.from_json(r.to_json()) == r


def test_a_skipped_task_and_the_defaults_are_named_U11() -> None:
    r = run_of(
        settled(
            TaskState.DONE, 1, "skipped: the issue is closed on GitHub", model=None, thinking=None
        )
    )
    assert r is not None and r.outcome == "skipped" and r.model == "chatgpt · default · default"
    assert run_of(replace(settled(TaskState.DONE, 1), state=TaskState.WORKING)) is None


def run(model: str, outcome: str, days_ago: float, minutes: float = 10, reviews: int = 0) -> Run:
    return Run(at=NOW - days_ago * DAY, model=model, outcome=outcome, minutes=minutes,
               repo="o/r", issue=1, nudges=0, reviews=reviews, pr="", reason="",
               task="t")  # fmt: skip


def test_stats_per_model_over_a_window_U12() -> None:
    runs = [
        run("a", "done", 1, 10, 1), run("a", "done", 2, 30, 1), run("a", "failed", 3),
        run("a", "skipped", 1), run("a", "done", 100, 5),
        run("b", "failed", 1),
    ]  # fmt: skip
    stats = {s["model"]: s for s in model_stats(runs, NOW, 30)}
    a = stats["a"]
    assert (a["runs"], a["done"], a["failed"], a["skipped"]) == (4, 2, 1, 1)
    assert a["success"] == 67 and a["median_minutes"] == 20 and a["reviews_per_run"] == 0.7
    assert stats["b"]["success"] == 0
    assert {s["model"] for s in model_stats(runs, NOW, None)} == {"a", "b"}
    assert next(s for s in model_stats(runs, NOW, None) if s["model"] == "a")["done"] == 3


def test_weekly_rates_span_four_weeks_and_leave_out_thin_points_U12() -> None:
    runs = [run("a", "done", 1), run("a", "done", 2), run("a", "failed", 3), run("a", "done", 40)]
    weeks = weekly(runs, NOW, 26)
    assert len(weeks["weeks"]) == 26
    points = weeks["series"]["a"]
    assert points[-1] == {"runs": 3, "success": 67}
    # the lone run 40 days ago is never enough for a point on its own
    assert all(p is None or p["runs"] >= 3 for p in points)
    assert sum(1 for p in points if p is not None) <= 4


def test_a_model_keeps_its_makers_hue_and_its_own_place_U12() -> None:
    assert model_colour("chatgpt · GPT-6.2 · high") == model_colour("chatgpt · GPT-6.2 · high")
    hue = lambda c: float(c.split()[2].rstrip(")"))  # noqa: E731
    openai, anthropic = (
        hue(model_colour("chatgpt · GPT-6.2 · high")),
        hue(model_colour("claude · Opus 5.5 · default")),
    )
    assert abs(openai - anthropic) > 40
    assert model_colour("chatgpt · GPT-6.2 · high") != model_colour("chatgpt · GPT-6.3 · high")
