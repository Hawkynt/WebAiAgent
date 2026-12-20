"""SPEC S3.7 — which labelled issues a watch turns into tasks."""

from web_ai_agent.domain.task import Task, TaskState
from web_ai_agent.domain.watch import fresh

R = "octo/widgets"


def task(issue: int, state: TaskState = TaskState.QUEUED, repo: str = R) -> Task:
    return Task(id=f"t{issue}", repo=repo, created_at=0, issue=issue, state=state)


def test_an_issue_without_a_task_is_fresh_S3_7() -> None:
    assert fresh(R, [(1, "a"), (2, "b")], []) == [(1, "a"), (2, "b")]


def test_an_issue_with_a_task_in_any_state_is_left_alone_S3_7() -> None:
    tasks = [task(1, TaskState.DONE), task(2, TaskState.FAILED), task(3, TaskState.WORKING)]
    assert fresh(R, [(1, "a"), (2, "b"), (3, "c"), (4, "d")], tasks) == [(4, "d")]


def test_a_task_of_another_repository_does_not_count_S3_7() -> None:
    assert fresh(R, [(1, "a")], [task(1, repo="octo/other")]) == [(1, "a")]
