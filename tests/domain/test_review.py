"""SPEC §7 — the local review of the pull request a provider reported."""

from dataclasses import replace

from web_ai_agent.domain.review import Check, Commit, PullRequestFacts, review
from web_ai_agent.domain.task import Delivery, Task

TASK = Task(id="t1", repo="octo/widgets", created_at=0, issue=12)

GOOD = PullRequestFacts(
    url="https://github.com/octo/widgets/pull/3",
    repo="octo/widgets",
    state="OPEN",
    is_draft=True,
    base="main",
    head_repo="octo/widgets",
    head_branch="feature/12-sort",
    title="+ sort widgets by name",
    body="Closes #12\n\n+ sorting by name",
    commits=(Commit("abc1234", "+ sort widgets by name", "+ sort widgets by name", signed=False),),
    files=("src/widgets.py", "tests/test_widgets.py"),
    checks=(Check("CI", "pass"),),
)


def blocking(facts: PullRequestFacts, task: Task = TASK) -> tuple[str, ...]:
    return review(facts, task).blocking


def test_a_conforming_pull_request_has_no_blocking_findings() -> None:
    result = review(GOOD, TASK)
    assert result.blocking == ()
    assert not result.pending


def test_unsigned_commits_are_only_a_note() -> None:
    assert any("not signed" in n for n in review(GOOD, TASK).notes)


def test_a_pull_request_of_another_repository_blocks() -> None:
    assert blocking(replace(GOOD, repo="other/thing"))


def test_closed_unmerged_blocks_and_merged_is_fine() -> None:
    assert blocking(replace(GOOD, state="CLOSED"))
    assert blocking(replace(GOOD, state="MERGED")) == ()


def test_a_wrong_base_blocks() -> None:
    assert any("base" in f for f in blocking(replace(GOOD, base="develop")))


def test_the_head_must_be_where_the_delivery_says() -> None:
    assert blocking(replace(GOOD, head_repo="me/widgets"))
    fork_task = replace(TASK, delivery=Delivery.FORK, fork="me/widgets")
    assert blocking(replace(GOOD, head_repo="me/widgets"), fork_task) == ()


def test_the_body_must_reference_the_issue() -> None:
    assert any("#12" in f for f in blocking(replace(GOOD, body="sorting")))
    assert blocking(replace(GOOD, body="Fixes #12")) == ()
    text_task = replace(TASK, issue=None)
    assert blocking(replace(GOOD, body="sorting"), text_task) == ()


def test_commit_subjects_need_a_prefix_unless_the_style_is_any() -> None:
    bad = replace(GOOD, commits=(Commit("deadbee", "Add sorting", "Add sorting", True),))
    assert any("deadbee" in f for f in blocking(bad))
    assert blocking(bad, replace(TASK, commit_style="any")) == ()


def test_ai_traces_block_wherever_they_are() -> None:
    trailer = "+ sort\n\nCo-Authored-By: ChatGPT <noreply@openai.com>"
    for facts in (
        replace(GOOD, commits=(Commit("abc1234", "+ sort", trailer, True),)),
        replace(GOOD, body="Closes #12\n\nGenerated with Codex"),
        replace(GOOD, title="+ sort (by Claude)"),
        replace(GOOD, head_branch="chatgpt/sort"),
    ):
        assert any("AI" in f for f in blocking(facts)), facts


def test_a_change_without_a_test_blocks() -> None:
    assert any("test" in f for f in blocking(replace(GOOD, files=("src/widgets.py",))))
    assert blocking(replace(GOOD, files=("src/a.ts", "src/a.spec.ts"))) == ()


def test_failed_checks_block_by_name_and_pending_ones_wait() -> None:
    failed = replace(GOOD, checks=(Check("lint", "fail"), Check("build", "pass")))
    assert any("lint" in f for f in blocking(failed))
    pending = review(replace(GOOD, checks=(Check("build", "pending"),)), TASK)
    assert pending.pending
