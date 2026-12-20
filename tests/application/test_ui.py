"""SPEC §9 — what the local UI does, without HTTP."""

from collections.abc import Callable
from dataclasses import replace

import pytest

from tests.application.fakes import FakeGitHub, MemoryRepos, MemoryStore
from web_ai_agent.application.tasks import TaskFactory
from web_ai_agent.application.ui import UiService
from web_ai_agent.domain.issue import IssueSummary
from web_ai_agent.domain.task import Task, TaskState

NOW = 5000.0


def issue(n: int, has_pr: bool = False) -> IssueSummary:
    return IssueSummary(n, f"Issue {n}", ("bug",), f"https://x/{n}", "2026-12-01", has_pr)


def service(
    *tasks: Task, gh: FakeGitHub | None = None
) -> tuple[UiService, MemoryStore, list[Callable[[], None]]]:
    store = MemoryStore()
    for t in tasks:
        store.save(t)
    gh = gh or FakeGitHub()
    posted: list[Callable[[], None]] = []
    ui = UiService(
        store, MemoryRepos("octo/widgets"), gh, TaskFactory(gh, lambda: NOW), posted.append,
        lambda: NOW,
    )  # fmt: skip
    return ui, store, posted


def test_repositories_are_listed_added_and_removed_U1() -> None:
    ui, _, _ = service()
    ui.add_repo(" Hawkynt/WebAiAgent ")
    assert ui.state()["repos"] == ["Hawkynt/WebAiAgent", "octo/widgets"]
    ui.remove_repo("octo/widgets")
    assert ui.state()["repos"] == ["Hawkynt/WebAiAgent"]


def test_a_malformed_repository_is_refused_U1() -> None:
    ui, _, _ = service()
    with pytest.raises(ValueError):
        ui.add_repo("nope")


def test_issues_carry_the_task_already_working_on_them_U2() -> None:
    gh = FakeGitHub()
    gh.listed["octo/widgets"] = [issue(1), issue(2, has_pr=True), issue(3)]
    working = Task(id="t1", repo="octo/widgets", created_at=0, issue=3, state=TaskState.WORKING)
    done = Task(id="t2", repo="octo/widgets", created_at=0, issue=1, state=TaskState.DONE)
    ui, _, _ = service(working, done, gh=gh)
    listed = ui.issues("octo/widgets")
    assert [(i["number"], i["has_pr"], i["task"]) for i in listed] == [
        (1, False, None),
        (2, True, None),
        (3, False, {"id": "t1", "state": "working", "emoji": "🤖"}),
    ]


def test_issues_carry_the_settled_tasks_that_tried_them_newest_first_U2() -> None:
    gh = FakeGitHub()
    gh.listed["octo/widgets"] = [issue(1), issue(2)]
    failed = Task(
        id="t1", repo="octo/widgets", created_at=1, issue=1, state=TaskState.FAILED, reason="stuck"
    )
    done = Task(
        id="t2",
        repo="octo/widgets",
        created_at=2,
        issue=1,
        state=TaskState.DONE,
        pr="https://github.com/octo/widgets/pull/9",
    )
    ui, _, _ = service(failed, done, gh=gh)
    first, second = ui.issues("octo/widgets")
    assert first["task"] is None
    assert first["tried"] == [
        {
            "id": "t2",
            "state": "done",
            "emoji": "✅",
            "pr": "https://github.com/octo/widgets/pull/9",
            "reason": "",
        },
        {"id": "t1", "state": "failed", "emoji": "❌", "pr": None, "reason": "stuck"},
    ]
    assert second["tried"] == []


def test_work_creates_one_queued_task_per_basket_item_with_the_options_U4() -> None:
    ui, store, _ = service()
    result = ui.work(
        [
            {"repo": "octo/widgets", "number": 4, "title": "Sort"},
            {"repo": "octo/widgets", "title": "Dark theme", "text": "follow the system"},
        ],
        {"model": "GPT-6", "thinking": "Medium", "browser": "vivaldi", "park": True},
    )
    assert result["errors"] == []
    assert all(t.park for t in store.all())
    tasks = sorted(store.all(), key=lambda t: t.issue or 0)
    assert [(t.issue, t.issue_title, t.state) for t in tasks] == [
        (None, "Dark theme", TaskState.QUEUED),
        (4, "Sort", TaskState.QUEUED),
    ]
    assert {(t.model, t.thinking, t.browser) for t in tasks} == {("GPT-6", "medium", "vivaldi")}
    assert sorted(result["created"]) == sorted(t.id for t in tasks)


def test_an_issue_already_in_flight_is_not_worked_twice_U4() -> None:
    working = Task(id="t1", repo="octo/widgets", created_at=0, issue=3, state=TaskState.WORKING)
    ui, store, _ = service(working)
    result = ui.work([{"repo": "octo/widgets", "number": 3}], {})
    assert result["created"] == []
    assert "t1" in result["errors"][0]
    assert len(list(store.all())) == 1


def test_a_bad_item_does_not_stop_the_others_U4() -> None:
    ui, _, _ = service()
    result = ui.work([{"repo": "bad"}, {"repo": "octo/widgets", "number": 5}], {})
    assert len(result["created"]) == 1
    assert len(result["errors"]) == 1


def test_the_grid_lists_tasks_newest_first_U5() -> None:
    old = Task(id="t1", repo="octo/widgets", created_at=1, issue=1)
    new = Task(id="t2", repo="octo/widgets", created_at=2, issue=2)
    ui, _, _ = service(old, new)
    assert [r["id"] for r in ui.state()["tasks"]] == ["t2", "t1"]


def test_work_without_a_browser_is_refused_when_several_are_connected_U4() -> None:
    ui, store, _ = service()
    ui.info = lambda: {"browsers": ["firefox", "vivaldi"]}
    with pytest.raises(ValueError, match="choose a browser"):
        ui.work([{"repo": "octo/widgets", "number": 4, "title": "Sort"}], {"browser": ""})
    assert list(store.all()) == []
    ui.info = lambda: {"browsers": ["vivaldi"]}
    assert ui.work([{"repo": "octo/widgets", "number": 4, "title": "Sort"}], {})["errors"] == []


def test_a_paused_task_is_resumed_with_a_browser_through_the_supervisor_S5_9a_U8() -> None:
    paused = replace(
        Task(id="t1", repo="o/r", created_at=0, issue=1),
        state=TaskState.PAUSED,
        paused_from=TaskState.OPENING,
    )
    ui, store, posted = service(paused)
    ui.resume("t1", browser="vivaldi")
    posted.pop()()
    assert (store.load("t1").state, store.load("t1").browser) == (TaskState.OPENING, "vivaldi")


def test_answer_cancel_and_resume_go_through_the_supervisor_U8() -> None:
    asking = Task(id="t1", repo="octo/widgets", created_at=0, issue=1, state=TaskState.NEEDS_INPUT)
    ui, store, posted = service(asking)
    ui.answer("t1", "B")
    assert store.load("t1").pending_answer is None  # not yet: the supervisor's thread runs it
    posted.pop()()
    assert store.load("t1").pending_answer == "B"
    ui.cancel("t1")
    posted.pop()()
    assert store.load("t1").state is TaskState.FAILED


def test_an_answer_to_a_task_that_does_not_wait_is_refused_at_once_U8() -> None:
    ui, _, posted = service(replace(Task(id="t1", repo="o/r", created_at=0), state=TaskState.DONE))
    with pytest.raises(ValueError, match="does not wait"):
        ui.answer("t1", "B")
    assert posted == []


def test_the_demo_shows_a_task_in_every_state_U7() -> None:
    from web_ai_agent.application import demo

    ui = demo.service(lambda: NOW)
    state = ui.state()
    assert {r["state"] for r in state["tasks"]} == {s.value for s in TaskState}
    assert state["repos"] and ui.issues(state["repos"][-1])
    assert ui.work([{"repo": "octo/widgets", "number": 28}], {"browser": "vivaldi"})["errors"] == []


def test_issues_carry_colours_text_and_milestones_U2() -> None:
    gh = FakeGitHub()
    gh.listed["octo/widgets"] = [
        replace(
            issue(3), label_colors=("d73a4a",), body="all of it", milestone="v1", milestone_due="d"
        )
    ]
    ui, _, _ = service(gh=gh)
    (row,) = ui.issues("octo/widgets")
    assert row["labels"] == [{"name": "bug", "color": "d73a4a"}]
    assert (row["body"], row["milestone"], row["milestone_due"]) == ("all of it", "v1", "d")


def test_repository_counts_and_names_are_cached_U1() -> None:
    gh = FakeGitHub()
    gh.listed["octo/widgets"] = [issue(1), issue(2)]
    ui, _, _ = service(gh=gh)
    assert ui.repo_counts() == {"octo/widgets": 2}
    gh.listed["octo/widgets"] = []
    assert ui.repo_counts() == {"octo/widgets": 2}  # five minutes not over
    assert ui.repo_names() == ["octo/widgets", "octo/gadgets"]
    with pytest.raises(ValueError):
        ui.repo_names("x y")


def test_a_failed_tasks_row_says_why_with_the_chats_explanation_U5() -> None:
    t = replace(
        Task(id="t000009", repo="octo/widgets", created_at=1, issue=9),
        state=TaskState.FAILED,
        reason="ChatError: gave up",
        explanation="The connector timed out.",
    )
    ui, _, _ = service(t)
    (row,) = ui.state()["tasks"]
    assert row["why"] == "ChatError: gave up\n\nThe connector timed out."
    assert "Explanation: The connector timed out." in row["status_full"]
    assert row["transcript"] is False


def test_a_failed_task_is_retried_through_the_supervisor_S3_5a_U5() -> None:
    failed = replace(Task(id="t1", repo="o/r", created_at=0, issue=1), state=TaskState.FAILED)
    ui, store, posted = service(failed)
    ui.retry("t1")
    posted.pop()()
    assert store.load("t1").state is TaskState.QUEUED


def test_retrying_a_task_that_did_not_fail_is_refused_at_once_S3_5a() -> None:
    ui, _, posted = service(replace(Task(id="t1", repo="o/r", created_at=0), state=TaskState.DONE))
    with pytest.raises(ValueError, match="not failed"):
        ui.retry("t1")
    assert posted == []


def test_the_parallel_number_goes_through_the_supervisor_U5a() -> None:
    ui, _, posted = service()
    got: list[int] = []
    ui.on_parallel = got.append
    ui.set_parallel(7)
    assert got == []
    posted.pop()()
    assert got == [7]


@pytest.mark.parametrize("n", [0, 51, -2])
def test_a_parallel_number_out_of_range_is_refused_U5a(n: int) -> None:
    ui, _, posted = service()
    with pytest.raises(ValueError, match="1 to 50"):
        ui.set_parallel(n)
    assert posted == []


def test_queued_tasks_are_removed_one_or_all_at_once_S3_5c() -> None:
    q1 = Task(id="t1", repo="octo/widgets", created_at=0, issue=1)
    q2 = Task(id="t2", repo="octo/widgets", created_at=0, issue=2)
    run = Task(id="t3", repo="octo/widgets", created_at=0, issue=3, state=TaskState.WORKING,
               session_url="https://c/3")  # fmt: skip
    ui, store, posted = service(q1, q2, run)
    ui.remove("t1")
    posted.pop()()
    assert ui.remove_queued() == 1
    posted.pop()()
    assert [t.id for t in store.all()] == ["t3"]
    ui.remove("t3")  # S3.5c: a working one too
    posted.pop()()
    assert list(store.all()) == []


def test_the_schedule_is_shown_set_and_checked_U5b() -> None:
    from tests.application.fakes import MemorySettings

    ui, _, _ = service()
    ui.settings = MemorySettings()
    ui.set_schedule({"start": "22:00", "end": "06:00", "days": [0, 1, 2, 3, 4]})
    state = ui.state()
    assert state["schedule"] == {"start": "22:00", "end": "06:00", "days": [0, 1, 2, 3, 4]}
    assert state["schedule_text"] == "22:00-06:00 Mon-Fri"
    with pytest.raises(ValueError):
        ui.set_schedule({"start": "nope", "end": "06:00", "days": []})


def test_the_state_carries_the_dashboard_U9() -> None:
    ui, _store, _posted = service(Task(id="t1", repo="octo/widgets", created_at=0, issue=1))
    d = ui.state()["dashboard"]
    assert d["pipeline"]["queued"] == 1 and len(d["hours"]) == 24


def test_a_repository_is_watched_and_unwatched_S3_7() -> None:
    from tests.application.fakes import MemorySettings

    ui, _, _ = service()
    ui.settings = MemorySettings()
    ui.set_watch("octo/widgets", " web-ai ", {"model": "GPT-6.2"})
    assert ui.state()["watches"] == {"octo/widgets": "web-ai"}
    assert ui.settings.watches()["octo/widgets"]["options"]["model"] == "GPT-6.2"
    ui.set_watch("octo/widgets", "", {})
    assert ui.state()["watches"] == {}
    with pytest.raises(ValueError):
        ui.set_watch("not a repo", "web-ai", {})


def test_the_state_carries_the_models_from_the_ledger_U12() -> None:
    from web_ai_agent.domain.usage import Run

    run = Run(at=NOW - 3600, model="chatgpt · GPT-6.2 · high", outcome="done", minutes=12,
              repo="octo/widgets", issue=1, nudges=0, reviews=1, pr="", reason="",
              task="t1")  # fmt: skip

    class Book:
        def runs(self) -> list[Run]:
            return [run]

    ui, _, _ = service()
    ui.ledger = Book()
    models = ui.state()["models"]
    (row,) = models["windows"]["30"]
    assert row["model"] == "chatgpt · GPT-6.2 · high" and row["success"] == 100
    assert set(models["windows"]) == {"30", "90", "365", "all"}
    assert len(models["weekly"]["weeks"]) == 26
