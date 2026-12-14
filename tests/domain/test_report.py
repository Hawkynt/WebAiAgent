"""SPEC §4.3 — the report a provider ends every answer with."""

import json

import pytest

from web_ai_agent.domain.report import ReportStatus, parse_report

REPO = "octo/widgets"


def block(**fields: str) -> str:
    return "WEBAIAGENT-REPORT\n" + json.dumps(fields) + "\nEND-WEBAIAGENT-REPORT"


def lines_block(*lines: str) -> str:
    return "\n".join(["WEBAIAGENT-REPORT", *lines, "END-WEBAIAGENT-REPORT"])


def test_given_a_report_when_parsed_then_its_fields_are_read() -> None:
    text = "Done.\n\n" + block(
        status="pr-opened",
        pr="https://github.com/octo/widgets/pull/7",
        branch="feature/12-sort-order",
        summary="sorted widgets by name",
    )
    report = parse_report(text, REPO)
    assert report is not None
    assert report.status is ReportStatus.PR_OPENED
    assert report.pr == "https://github.com/octo/widgets/pull/7"
    assert report.branch == "feature/12-sort-order"
    assert report.summary == "sorted widgets by name"


def test_given_two_reports_then_the_last_one_counts_S4_1() -> None:
    text = block(status="working") + "\nmore work\n" + block(status="failed", reason="no access")
    report = parse_report(text, REPO)
    assert report is not None
    assert report.status is ReportStatus.FAILED
    assert report.reason == "no access"


def test_flattened_text_without_any_line_break_still_parses_S4_1() -> None:
    # What `innerText` gave on chatgpt.com 2026-12-13 for an answer not laid out: no line breaks,
    # the code block's language label and copy button glued to the marker.
    text = (
        "ChatGPT said:ChatGPTDone, the PR is open.jsonCopy codeWEBAIAGENT-REPORT"
        '{"status": "needs-input", "question": "Which storage?\\nA) files\\nB) sqlite"}'
        "END-WEBAIAGENT-REPORTSources"
    )
    report = parse_report(text, REPO)
    assert report is not None
    assert report.status is ReportStatus.NEEDS_INPUT
    assert report.question == "Which storage?\nA) files\nB) sqlite"


def test_json_keys_are_case_insensitive_and_unknown_keys_are_kept() -> None:
    report = parse_report(block(Status="working", Extra="x"), REPO)
    assert report is not None
    assert report.status is ReportStatus.WORKING
    assert report.extra == {"extra": "x"}


def test_a_key_value_body_is_the_fallback_with_indented_continuations_S4_1() -> None:
    text = lines_block(
        "Status: needs-input", "QUESTION: Which storage?", "  A) files", "  B) sqlite"
    )
    report = parse_report(text, REPO)
    assert report is not None
    assert report.status is ReportStatus.NEEDS_INPUT
    assert report.question == "Which storage?\nA) files\nB) sqlite"


def test_a_short_pr_reference_is_normalized() -> None:
    report = parse_report(block(status="pr-updated", pr="octo/widgets#7"), REPO)
    assert report is not None
    assert report.pr == "https://github.com/octo/widgets/pull/7"


def test_given_no_report_and_one_pr_url_of_the_repo_then_it_counts_as_opened_S4_2() -> None:
    text = "I opened https://github.com/octo/widgets/pull/31 for you."
    report = parse_report(text, REPO)
    assert report is not None
    assert report.status is ReportStatus.PR_OPENED
    assert report.pr == "https://github.com/octo/widgets/pull/31"


def test_a_pr_url_of_another_repository_does_not_count_S4_2() -> None:
    assert parse_report("see https://github.com/other/thing/pull/3", REPO) is None


def test_the_fork_counts_as_the_tasks_repository_for_the_fallback() -> None:
    text = "PR: https://github.com/octo/widgets/pull/9 from me/widgets"
    assert parse_report(text, REPO, also=("me/widgets",)) is not None


def test_several_pr_urls_without_a_report_are_ambiguous_S4_2() -> None:
    text = "https://github.com/octo/widgets/pull/1 and https://github.com/octo/widgets/pull/2"
    assert parse_report(text, REPO) is None


def test_an_unknown_status_counts_as_no_report_S4_3() -> None:
    assert parse_report(block(status="celebrating"), REPO) is None


def test_broken_json_counts_as_no_report_S4_3() -> None:
    assert (
        parse_report('WEBAIAGENT-REPORT{"status": "pr-opened",END-WEBAIAGENT-REPORT', REPO) is None
    )


def test_an_unterminated_block_is_not_a_report() -> None:
    assert parse_report('WEBAIAGENT-REPORT\n{"status": "pr-opened"}\n', REPO) is None


# -- the status line (S4.1 to S4.3) ---------------------------------------------------------------


def test_given_a_done_status_line_then_the_pr_and_summary_are_read() -> None:
    text = (
        "I added the sort and its tests.\n\n"
        "Status: done - https://github.com/octo/widgets/pull/7 - sorted the widgets by name"
    )
    report = parse_report(text, REPO)
    assert report is not None
    assert report.status is ReportStatus.PR_OPENED
    assert report.pr == "https://github.com/octo/widgets/pull/7"
    assert report.summary == "sorted the widgets by name"


def test_the_status_line_is_found_in_flattened_text_and_its_word_is_case_insensitive() -> None:
    text = "ChatGPT said:Pushed the fix.STATUS: Updated: https://github.com/octo/widgets/pull/7"
    report = parse_report(text, REPO)
    assert report is not None
    assert report.status is ReportStatus.PR_UPDATED
    assert report.pr == "https://github.com/octo/widgets/pull/7"


def test_a_question_keeps_everything_after_the_word() -> None:
    text = "Two ways.\nStatus: question - Which storage?\nA) files\nB) sqlite\nI would take A."
    report = parse_report(text, REPO)
    assert report is not None
    assert report.status is ReportStatus.NEEDS_INPUT
    assert report.question == "Which storage?\nA) files\nB) sqlite\nI would take A."


def test_stuck_failed_and_blocked_all_mean_failed_with_the_reason() -> None:
    for word in ("stuck", "failed", "blocked"):
        report = parse_report(f"Status: {word} - no public spec exists", REPO)
        assert report is not None
        assert report.status is ReportStatus.FAILED, word
        assert report.reason == "no public spec exists"


def test_working_carries_what_is_left_as_the_summary() -> None:
    report = parse_report("Status: working \u2014 the encoder is still missing", REPO)
    assert report is not None
    assert report.status is ReportStatus.WORKING
    assert report.summary == "the encoder is still missing"


def test_the_last_status_line_counts_and_the_pr_may_come_from_the_text() -> None:
    text = (
        "Status: working - tests next. Opened https://github.com/octo/widgets/pull/9 meanwhile."
        "\nStatus: done - all green"
    )
    report = parse_report(text, REPO)
    assert report is not None
    assert report.status is ReportStatus.PR_OPENED
    assert report.pr == "https://github.com/octo/widgets/pull/9"
    assert report.summary == "all green"


def test_status_with_another_word_is_no_report_S4_3() -> None:
    assert parse_report("CI status: green, nothing else to say", REPO) is None
    assert parse_report("Status: celebrating", REPO) is None


def test_the_later_of_an_old_block_and_a_status_line_counts_S4_1() -> None:
    text = block(status="working") + "\nThen I finished.\nStatus: stuck - no access"
    report = parse_report(text, REPO)
    assert report is not None and report.status is ReportStatus.FAILED
    text = "Status: stuck - no access\n" + block(status="working")
    report = parse_report(text, REPO)
    assert report is not None and report.status is ReportStatus.WORKING


def test_a_pr_link_rendered_as_its_number_counts_for_the_tasks_repository() -> None:
    # chatgpt.com 2026-12-14 shows a pull request link as a chip reading "PR #18".
    text = "Status: done - PR #18 - Implemented configurable term allowances"
    report = parse_report(text, REPO)
    assert report is not None
    assert report.pr == "https://github.com/octo/widgets/pull/18"
    assert report.summary == "Implemented configurable term allowances"
    report = parse_report("Status: updated - #7", REPO)
    assert report is not None and report.pr == "https://github.com/octo/widgets/pull/7"


@pytest.mark.parametrize(("word", "status"), [("working", "working"), ("stuck", "failed")])
def test_a_working_or_stuck_line_keeps_the_pull_request_it_names_S4_1(
    word: str, status: str
) -> None:
    r = parse_report(
        f"Status: {word} - https://github.com/octo/widgets/pull/7 - CI still running.",
        "octo/widgets",
    )
    assert r is not None
    assert (r.status.value, r.pr) == (status, "https://github.com/octo/widgets/pull/7")
    assert (r.summary or r.reason) == "CI still running."


def test_a_working_line_ignores_another_repositorys_pull_request_S4_1() -> None:
    r = parse_report("Status: working - see https://github.com/x/y/pull/1 first", "octo/widgets")
    assert r is not None and r.pr is None
