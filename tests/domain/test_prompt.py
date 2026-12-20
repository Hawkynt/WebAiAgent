"""SPEC §4.1, §4.2 — what is said to the provider."""

from dataclasses import replace

from web_ai_agent.domain.prompt import (
    WORDINGS,
    answer_message,
    nudge_message,
    review_message,
    work_prompt,
)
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


def _follow_ups(pick: int) -> tuple[str, ...]:
    return (
        nudge_message(pick),
        review_message(["checks failed: build"], "https://github.com/octo/widgets/pull/3", pick),
        answer_message("Take option B.", pick),
    )


def test_every_follow_up_asks_for_the_status_line_in_every_wording() -> None:
    for pick in range(WORDINGS):
        for message in _follow_ups(pick):
            assert "status line" in message.lower(), message


def test_follow_ups_come_in_several_wordings_that_keep_their_content_S4_2() -> None:
    nudges = {nudge_message(pick) for pick in range(WORDINGS)}
    assert len(nudges) == WORDINGS >= 4
    reviews = {review_message(["no test changed"], "PR-URL", pick) for pick in range(WORDINGS)}
    assert len(reviews) == WORDINGS
    for r in reviews:
        assert "- no test changed" in r and "PR-URL" in r and "same branch" in r
    for pick in range(WORDINGS):
        assert answer_message("Take option B.", pick).startswith("Take option B.")
    assert nudge_message(WORDINGS) == nudge_message(0)


def test_nothing_reads_like_a_tool_wrote_it() -> None:
    messages = (
        work_prompt(ISSUE_TASK),
        work_prompt(TEXT_TASK),
        *(m for pick in range(WORDINGS) for m in _follow_ups(pick)),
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


def test_a_retried_task_with_a_pull_request_continues_it_S3_5a() -> None:
    pr = "https://github.com/octo/widgets/pull/9"
    text = work_prompt(replace(ISSUE_TASK, pr=pr))
    assert pr in text and "instead of opening another" in text
    assert "instead of opening another" not in work_prompt(ISSUE_TASK)


def test_s7_3_work_prompt_explains_the_default_naming_exception() -> None:
    from dataclasses import replace

    task = replace(ISSUE_TASK, allowed_terms=("ChatGPT", "Gemini"))
    p = work_prompt(task)
    assert "ordinary mentions" in p
    assert "ChatGPT" in p and "Gemini" in p
    assert "attribution" in p
    assert "they win" in p
    assert "ordinary mentions" not in work_prompt(ISSUE_TASK)


def test_gemini_reads_the_imported_repository_S3_3g() -> None:
    p = work_prompt(replace(ISSUE_TASK, provider="gemini", patch=True))
    assert "imported" in p and "octo/widgets" in p
    assert "GitHub connector" not in p and "git format-patch" in p


def test_claude_reads_github_through_its_web_access_S3_3g() -> None:
    p = work_prompt(replace(ISSUE_TASK, provider="claude", patch=True))
    assert "https://github.com/octo/widgets" in p and "raw.githubusercontent.com" in p
    assert "GitHub connector" not in p and "git format-patch" in p


def test_no_provider_is_named_in_what_is_sent_S4_1() -> None:
    for provider in ("chatgpt", "gemini", "claude"):
        p = work_prompt(replace(ISSUE_TASK, provider=provider, patch=True)).lower()
        p = p.replace("claude.md", "")  # a guide's file name, not the provider
        assert all(w not in p for w in ("gemini", "claude", "chatgpt", "webaiagent"))
