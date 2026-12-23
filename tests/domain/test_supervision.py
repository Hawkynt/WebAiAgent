"""SPEC §5.3 — what a working task does with each observation of its session."""

from dataclasses import replace

import pytest

from web_ai_agent.domain.report import BEGIN, END
from web_ai_agent.domain.supervision import Act, Limits, Look, Observation, after_answer, decide
from web_ai_agent.domain.task import Task, TaskState

L = Limits()
T0 = 1_000_000.0


def working(**kw: object) -> Task:
    t = Task(id="tabc123", repo="octo/widgets", created_at=T0, issue=12, tab=5)
    t = t.moved(TaskState.WORKING, "prompt sent", T0).sent("do it", last_answer="", now=T0)
    return replace(t, **kw)  # type: ignore[arg-type]


def obs(look: Look, **kw: object) -> Observation:
    return Observation(look=look, **kw)  # type: ignore[arg-type]


def report(*lines: str) -> str:
    return "\n".join([BEGIN, *lines, END])


# S5.4 — answer done


def test_given_a_new_answer_when_idle_for_the_quiet_time_then_it_is_complete() -> None:
    t, d = decide(working(), obs(Look.IDLE, answer_id="a1", last_answer="hi"), T0 + 30, L)
    assert d.act is Act.WAIT  # first idle sighting starts the quiet clock
    t, d = decide(t, obs(Look.IDLE, answer_id="a1", last_answer="hi"), T0 + 30 + L.quiet, L)
    assert d.act is Act.COMPLETE
    assert d.answer == "hi"


def test_generating_again_restarts_the_quiet_clock() -> None:
    t, _ = decide(working(), obs(Look.IDLE, answer_id="a1"), T0 + 30, L)
    t, _ = decide(t, obs(Look.GENERATING, answer_id="a1"), T0 + 32, L)
    t, d = decide(t, obs(Look.IDLE, answer_id="a1"), T0 + 36, L)
    assert d.act is Act.WAIT


def test_idle_with_the_same_newest_answer_is_not_complete() -> None:
    _t, d = decide(working(answer_at_send="a2"), obs(Look.IDLE, answer_id="a2"), T0 + 10, L)
    assert d.act is Act.WAIT


def test_the_session_url_is_remembered_once_the_provider_assigns_it() -> None:
    url = "https://chatgpt.com/c/6b1e-44b0"
    t, _ = decide(working(), obs(Look.GENERATING, url=url), T0 + 3, L)
    assert t.session_url == url


# S5.5 — lost message


def test_given_no_answer_and_no_generating_within_the_grace_then_the_message_is_resent() -> None:
    _t, d = decide(working(), obs(Look.IDLE, answer_id=""), T0 + L.send_grace + 1, L)
    assert d.act is Act.RESEND


def test_a_second_miss_counts_as_an_error() -> None:
    t = working(resent=True)
    t, d = decide(t, obs(Look.IDLE, answer_id=""), T0 + L.send_grace + 1, L)
    assert d.act is Act.NUDGE
    assert t.recoveries == 1


def test_having_seen_generating_there_is_no_resend() -> None:
    t, _ = decide(working(), obs(Look.GENERATING), T0 + 5, L)
    t, d = decide(t, obs(Look.IDLE, answer_id=""), T0 + L.send_grace + 1, L)
    assert d.act is not Act.RESEND


# S5.5a — an answer that began but is not on the page


def test_an_answer_that_began_is_never_sent_again_S5_5a() -> None:
    begun = obs(Look.IDLE, begun="k1#1")  # no `generating` look, no answer id
    t, d = decide(working(), begun, T0 + L.send_grace + 1, L)
    assert (d.act, t.seen_generating) == (Act.WAIT, True)


def test_an_answer_missing_on_the_page_is_reloaded_once_then_counts_as_vanished_S5_5a() -> None:
    begun = obs(Look.IDLE, answer_id="a1", begun="k1#2")
    t = working(answer_at_send="a1", begun_at_send="k1#1")
    t, d = decide(t, begun, T0 + 5, L)
    assert d.act is Act.WAIT
    t, d = decide(t, begun, T0 + 6 + L.send_grace, L)
    assert (d.act, t.recoveries) == (Act.RELOAD, 0)
    t, d = decide(t, begun, T0 + 20 + L.send_grace, L)
    assert d.act is Act.WAIT  # the wait starts over after the reload
    t, d = decide(t, begun, T0 + 21 + 2 * L.send_grace, L)
    assert (d.act, t.recoveries) == (Act.NUDGE, 1)


def test_a_new_but_blank_answer_is_not_complete_S5_5a() -> None:
    t = working(answer_at_send="a1", idle_since=T0)
    t, d = decide(t, obs(Look.IDLE, answer_id="a2", blank=True), T0 + L.quiet, L)
    assert d.act is Act.WAIT
    t, d = decide(t, obs(Look.IDLE, answer_id="a2", blank=True), T0 + L.send_grace + 1, L)
    assert d.act is Act.RELOAD


def test_an_answer_begun_before_the_message_does_not_hide_a_lost_message_S5_5a() -> None:
    t = working(answer_at_send="a1", begun_at_send="k1#1")
    _t, d = decide(t, obs(Look.IDLE, answer_id="a1", begun="k1#1"), T0 + L.send_grace + 1, L)
    assert d.act is Act.RESEND


# S5.6 — tab lost


def test_given_the_tab_is_missing_and_a_session_url_then_it_is_reopened() -> None:
    _t, d = decide(working(session_url="https://chatgpt.com/c/x"), obs(Look.TAB_MISSING), T0, L)
    assert d.act is Act.REOPEN
    assert d.url == "https://chatgpt.com/c/x"


def test_given_the_tab_is_missing_before_a_session_url_then_the_session_restarts() -> None:
    _t, d = decide(working(), obs(Look.TAB_MISSING), T0, L)
    assert d.act is Act.RESTART


# S5.7 — provider error


def test_given_an_error_with_a_retry_control_then_it_is_retried() -> None:
    t, d = decide(working(), obs(Look.ERROR, can_retry=True), T0, L)
    assert d.act is Act.RETRY
    assert t.recoveries == 1


def test_given_an_error_without_a_retry_control_then_a_nudge_is_sent() -> None:
    _t, d = decide(working(), obs(Look.ERROR), T0, L)
    assert d.act is Act.NUDGE


def test_after_too_many_recoveries_the_task_fails() -> None:
    _t, d = decide(working(recoveries=L.max_recoveries), obs(Look.ERROR, can_retry=True), T0, L)
    assert d.act is Act.FAIL


def test_a_complete_answer_resets_the_recoveries() -> None:
    t = working(recoveries=3, idle_since=T0 + 1)
    t, d = decide(t, obs(Look.IDLE, answer_id="a1"), T0 + 1 + L.quiet, L)
    assert d.act is Act.COMPLETE
    assert t.recoveries == 0


# S5.8 — unreachable


def test_unreachable_waits_with_a_doubling_backoff_and_never_fails() -> None:
    t = working()
    waits = []
    for _ in range(8):
        t, d = decide(t, obs(Look.UNREACHABLE), T0, L)
        assert d.act is Act.WAIT
        waits.append(t.backoff)
    assert waits[:3] == [10, 20, 40]
    assert max(waits) == L.backoff_max


def test_reachable_again_clears_the_backoff() -> None:
    t, _ = decide(working(), obs(Look.UNREACHABLE), T0, L)
    t, _ = decide(t, obs(Look.GENERATING), T0 + 20, L)
    assert t.backoff == 0
    assert t.backoff_until is None


# S5.9, S5.10 — logged out, rate limit


def test_logged_out_pauses_the_provider() -> None:
    _, d = decide(working(), obs(Look.LOGGED_OUT), T0, L)
    assert d.act is Act.PAUSE_PROVIDER


def test_rate_limited_pauses_for_the_named_time_or_30_minutes() -> None:
    _, d = decide(working(), obs(Look.RATE_LIMITED), T0, L)
    assert d.act is Act.PAUSE
    assert d.until == T0 + 1800
    _, d = decide(working(), obs(Look.RATE_LIMITED, limit_until=T0 + 99), T0, L)
    assert d.until == T0 + 99


# S5.11 — stuck


def test_generating_too_long_reloads_once_then_counts_as_error() -> None:
    t, _ = decide(working(), obs(Look.GENERATING), T0, L)
    t, d = decide(t, obs(Look.GENERATING), T0 + L.max_turn + 1, L)
    assert d.act is Act.RELOAD
    t, d = decide(t, obs(Look.GENERATING), T0 + L.max_turn + 60, L)
    assert d.act is Act.WAIT
    t, d = decide(t, obs(Look.GENERATING), T0 + L.max_turn + 2 + L.reload_grace, L)
    assert d.act is Act.NUDGE


# S5.12 — the report decides


def test_a_pr_report_leads_to_review() -> None:
    a = report("status: pr-opened", "pr: https://github.com/octo/widgets/pull/3")
    t, d = after_answer(working(), a, L, T0)
    assert d.act is Act.REVIEW
    assert t.pr == "https://github.com/octo/widgets/pull/3"


def test_a_question_asks_the_owner() -> None:
    t, d = after_answer(working(), report("status: needs-input", "question: A or B?"), L, T0)
    assert d.act is Act.ASK
    assert t.question == "A or B?"


def test_a_failure_fails_the_task() -> None:
    _t, d = after_answer(working(), report("status: failed", "reason: no access"), L, T0)
    assert d.act is Act.FAIL
    assert d.reason == "no access"


def test_no_report_nudges_until_the_limit_then_asks() -> None:
    t, d = after_answer(working(), "I will now start working.", L, T0)
    assert d.act is Act.NUDGE
    assert t.nudges == 1
    t, d = after_answer(working(nudges=L.max_nudges), "still nothing", L, T0)
    assert d.act is Act.ASK
    assert "stopped without a result" in (t.question or "")


def test_a_working_report_with_a_pr_is_reviewed_once_the_nudges_are_used_up_S5_12a() -> None:
    pr = "https://github.com/octo/widgets/pull/7"
    answer = report(f'{{"status": "working", "pr": "{pr}", "summary": "blocked by the spec"}}')
    t, d = after_answer(working(), answer, L, T0)
    assert d.act is Act.NUDGE
    t, d = after_answer(working(nudges=L.max_nudges), answer, L, T0)
    assert d.act is Act.REVIEW
    assert t.pr == pr
    assert any("stopped short: blocked by the spec" in n for n in t.notes)


def test_a_pr_named_in_an_earlier_working_report_is_reviewed_when_the_chat_stalls_S5_12a() -> None:
    pr = "https://github.com/octo/widgets/pull/7"
    t, d = after_answer(working(), report(f'{{"status": "working", "pr": "{pr}"}}'), L, T0)
    assert (d.act, t.pr) == (Act.NUDGE, pr)
    t, d = after_answer(replace(t, nudges=L.max_nudges), "I'll check CI first.", L, T0)
    assert d.act is Act.REVIEW
    assert any(n.startswith("stopped short") for n in t.notes)


def test_a_failed_report_keeps_the_pull_request_it_left_behind_S5_12() -> None:
    pr = "https://github.com/octo/widgets/pull/7"
    t, d = after_answer(
        working(), report(f'{{"status": "failed", "pr": "{pr}", "reason": "no spec"}}'), L, T0
    )
    assert (d.act, d.reason, t.pr) == (Act.FAIL, "no spec", pr)


def test_a_pr_report_without_a_url_nudges() -> None:
    _t, d = after_answer(working(), report("status: pr-opened"), L, T0)
    assert d.act is Act.NUDGE


def test_a_retried_answer_in_the_same_turn_is_new_because_its_id_changed() -> None:
    t = working(answer_at_send="a1", idle_since=T0)
    t, d = decide(t, obs(Look.IDLE, answer_id="a1b"), T0 + L.quiet, L)
    assert d.act is Act.COMPLETE


# loading — no composer yet


def test_loading_waits_then_reloads_when_it_lasts_too_long() -> None:
    t, d = decide(working(), obs(Look.LOADING), T0, L)
    assert d.act is Act.WAIT
    t, d = decide(t, obs(Look.LOADING), T0 + L.send_grace + 1, L)
    assert d.act is Act.RELOAD
    assert t.recoveries == 1


@pytest.mark.parametrize(
    "summary",
    [
        "corrective commits compile successfully; Smoke tests still running.",
        "CI still running; no new failures reported.",
        "pending CI completion.",
        "Both reported failures addressed; Release build passed, smoke tests pending.",
    ],
)
def test_a_working_report_waiting_only_for_ci_is_reviewed_at_once_S5_12b(summary: str) -> None:
    pr = "https://github.com/octo/widgets/pull/7"
    t, d = after_answer(working(), f"All pushed.\nStatus: working - {pr} - {summary}", L, T0)
    assert (d.act, t.pr, t.nudges) == (Act.REVIEW, pr, 0)


def test_a_working_report_with_work_left_is_still_nudged_S5_12b() -> None:
    pr = "https://github.com/octo/widgets/pull/7"
    answer = f"Status: working - {pr} - Remaining format variants and CI validation."
    _, d = after_answer(working(), answer, L, T0)
    assert d.act is Act.NUDGE


def test_a_temporary_chat_address_is_not_taken_as_the_session_url_S5_6() -> None:
    o = Observation(
        Look.GENERATING, answer_id="a1", url="https://chatgpt.com/c/local-chatgpt%3A10a9"
    )
    t, _ = decide(working(), o, T0, L)
    assert t.session_url is None
    real = "https://chatgpt.com/c/6b202eb9-21fc-83ed-9760-17097ebb4373"
    t, _ = decide(t, Observation(Look.GENERATING, answer_id="a1", url=real), T0, L)
    assert t.session_url == real


def test_a_parking_task_closes_its_tab_once_the_answer_runs_S5_13() -> None:
    url = "https://chatgpt.com/c/6b202eb9-21fc-83ed-9760-17097ebb4373"
    t = replace(working(), park=True, session_url=url)
    o = Observation(Look.GENERATING, answer_id="a1", url=url)
    t, d = decide(t, o, T0, L)
    assert d.act is Act.WAIT
    t, d = decide(t, o, T0 + L.park_after + 1, L)
    assert d.act is Act.PARK
    assert d.until == T0 + L.park_after + 1 + L.park_wait


def test_a_task_that_does_not_park_keeps_its_tab_S5_13() -> None:
    url = "https://chatgpt.com/c/6b202eb9-21fc-83ed-9760-17097ebb4373"
    t = replace(working(), session_url=url, generating_since=T0)
    _, d = decide(t, Observation(Look.GENERATING, answer_id="a1", url=url), T0 + 600, L)
    assert d.act is Act.WAIT


def test_each_used_recovery_doubles_the_wait_before_the_next_S5_5() -> None:
    t = working(recoveries=2, seen_generating=True, idle_since=T0)
    idle = Observation(Look.IDLE, answer_id="", url="https://chatgpt.com/c/x")
    _, d = decide(t, idle, T0 + 4 * L.send_grace - 1, L)
    assert d.act is Act.WAIT
    _, d = decide(t, idle, T0 + 4 * L.send_grace + 1, L)
    assert d.act is Act.NUDGE


def test_an_unanswered_message_waits_longer_after_earlier_recoveries_S5_5() -> None:
    t = working(recoveries=1)
    idle = Observation(Look.IDLE, answer_id="", url="https://chatgpt.com/c/x")
    _, d = decide(t, idle, T0 + L.send_grace + 1, L)
    assert d.act is Act.WAIT
    _, d = decide(t, idle, T0 + 2 * L.send_grace + 1, L)
    assert d.act is Act.RESEND


# S5.14 — full chat


def test_a_full_chat_is_continued_in_a_new_one_S5_14() -> None:
    _, d = decide(working(), obs(Look.FULL), T0, L)
    assert d.act is Act.CONTINUE


def test_after_max_full_chats_the_task_fails_S5_14() -> None:
    t, d = decide(working(full_chats=L.max_full_chats), obs(Look.FULL), T0, L)
    assert d.act is Act.FAIL
    assert "full" in d.reason
    assert t.explanation == d.reason  # a full chat is not asked why (S3.3e)


def test_a_continued_task_is_queued_as_a_fresh_attempt_keeping_its_pr_S5_14() -> None:
    t = working(pr="https://github.com/octo/widgets/pull/7", nudges=2, cleanup="delete")
    c = t.continued(T0 + 5, "the chat is full")
    assert c.state is TaskState.QUEUED and c.reason == "the chat is full"
    assert c.full_chats == 1 and c.pr == t.pr and c.cleanup == "delete"
    assert c.nudges == 0 and c.tab is None and c.session_url is None


# S5.11a — a composer gone for good waits instead of failing at once


def test_used_up_recoveries_without_a_composer_wait_and_start_again_S5_11a() -> None:
    t = working(recoveries=L.max_recoveries, loading_since=T0)
    t, d = decide(t, obs(Look.LOADING), T0 + L.send_grace + 1, L)
    assert d.act is Act.WAIT
    assert t.backoff_until == T0 + L.send_grace + 1 + L.rate_pause
    assert t.recoveries == 0 and t.loading_waits == 1


def test_after_three_waits_without_a_composer_the_task_fails_S5_11a() -> None:
    t = working(recoveries=L.max_recoveries, loading_since=T0, loading_waits=3)
    _, d = decide(t, obs(Look.LOADING), T0 + L.send_grace + 1, L)
    assert d.act is Act.FAIL


def test_a_conversation_url_is_known_for_every_provider_S5_2() -> None:
    from web_ai_agent.domain.supervision import is_conversation

    assert is_conversation("https://chatgpt.com/c/68a1-ff")
    assert not is_conversation("https://chatgpt.com/c/local-abc")
    assert is_conversation("https://gemini.google.com/app/2e5db17a8e77b4a2")
    assert not is_conversation("https://gemini.google.com/app")
    assert is_conversation("https://claude.ai/chat/ae5295bc-54df-3a2a-bdd7-1d719e3509c7")
    assert not is_conversation("https://claude.ai/new?incognito")
