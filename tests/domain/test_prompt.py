"""SPEC §4.1, §4.2 — what is said to the provider."""

from web_ai_agent.domain.prompt import answer_message, nudge_message, review_message, work_prompt
from web_ai_agent.domain.task import Delivery, Task

ISSUE_TASK = Task(
    id="t000001", repo="octo/widgets", created_at=0, issue=12, issue_title="Sort widgets by name"
)
TEXT_TASK = Task(
    id="t000002",
    repo="octo/widgets",
    created_at=0,
    issue_title="Add a dark theme",
    issue_text="Add a dark theme.\nIt follows the system setting.",
    delivery=Delivery.FORK,
    fork="me/widgets",
    base="develop",
)


def order(text: str, *parts: str) -> None:
    positions = [text.find(p) for p in parts]
    assert all(p >= 0 for p in positions), [
        p for p, i in zip(parts, positions, strict=True) if i < 0
    ]
    assert positions == sorted(positions), parts


def test_the_work_prompt_has_its_parts_in_the_specified_order() -> None:
    p = work_prompt(ISSUE_TASK)
    order(
        p,
        "one pull request",
        "octo/widgets",
        "GitHub connector",
        "AGENTS.md",
        "SDD",
        "BDD",
        "DDD",
        "TDD",
        "feature/12-sort-widgets-by-name",
        "draft",
        "question",
        "Status: done",
    )


def test_an_issue_task_names_the_issue_and_asks_to_close_it_on_merge() -> None:
    p = work_prompt(ISSUE_TASK)
    assert "issue #12" in p
    assert "Closes #12" in p
    assert "main" in p


def test_a_text_issue_is_quoted_in_full_and_a_fork_names_both_repositories() -> None:
    p = work_prompt(TEXT_TASK)
    assert "Add a dark theme.\nIt follows the system setting." in p
    assert "me/widgets" in p
    assert "octo/widgets:develop" in p
    assert "Closes #" not in p


def test_the_prompt_forbids_ai_traces_merging_and_pushing_to_the_base() -> None:
    p = work_prompt(ISSUE_TASK).lower()
    for phrase in ("co-authored-by", "never merge", "never push to"):
        assert phrase in p


def test_the_repository_rules_win_over_the_defaults() -> None:
    assert "they win" in work_prompt(ISSUE_TASK)


def test_every_follow_up_asks_for_the_status_line() -> None:
    for message in (
        nudge_message(),
        review_message(["checks failed: build"], "https://github.com/octo/widgets/pull/3"),
        answer_message("Take option B."),
    ):
        assert "status line" in message


def test_nothing_reads_like_a_tool_wrote_it() -> None:
    messages = (
        work_prompt(ISSUE_TASK),
        work_prompt(TEXT_TASK),
        nudge_message(),
        review_message(["no test changed"], "PR-URL"),
        answer_message("Take option B."),
    )
    for m in messages:
        for marker in ("WEBAIAGENT", "webaiagent", "```", "JSON", "You are a"):
            assert marker not in m, (marker, m[:80])


def test_the_status_line_lists_each_word_the_parser_reads() -> None:
    p = work_prompt(ISSUE_TASK)
    for word in (
        "Status: done",
        "Status: updated",
        "Status: question",
        "Status: stuck",
        "Status: working",
    ):
        assert word in p


def test_the_review_message_lists_each_finding_and_keeps_the_branch() -> None:
    m = review_message(["no test changed", "commit abc1234 lacks a prefix"], "PR-URL")
    assert "- no test changed" in m
    assert "- commit abc1234 lacks a prefix" in m
    assert "same branch" in m
    assert "PR-URL" in m


def test_the_owners_answer_is_sent_verbatim() -> None:
    assert answer_message("Take option B.\nKeep it small.").startswith(
        "Take option B.\nKeep it small."
    )


def test_the_connectors_limits_are_permitted_and_the_pull_request_stays_a_draft() -> None:
    p = work_prompt(ISSUE_TASK)
    assert "cannot be signed" in p
    assert "pull request's CI" in p
    assert "stays a draft" in p
    assert "could not be verified" in p


def test_the_permission_comes_after_the_repository_rules_and_before_the_report() -> None:
    order(work_prompt(ISSUE_TASK), "they win", "cannot be signed", "question", "Status: done")


def test_missing_samples_or_oracles_are_not_a_reason_to_ask() -> None:
    p = work_prompt(ISSUE_TASK)
    assert "samples, fixtures or a reference implementation" in p
    order(p, "cannot be signed", "samples, fixtures", "question")


def test_checks_the_connector_cannot_start_are_listed_not_asked_about() -> None:
    p = work_prompt(ISSUE_TASK)
    assert "cannot start workflows" in p
    order(p, "samples, fixtures", "cannot start workflows", "question")
