"""SPEC §5 — scenarios of the supervisor running tasks against fake chats and a fake GitHub."""

from dataclasses import replace

from tests.application.fakes import (
    Clock,
    FakeChat,
    FakeGitHub,
    MemoryStore,
    MemoryTranscripts,
    Session,
    good_pr,
    pr_report,
    report,
)
from web_ai_agent.application import control
from web_ai_agent.application.control import cancel
from web_ai_agent.application.supervisor import Supervisor
from web_ai_agent.domain.issue import IssueNow
from web_ai_agent.domain.prompt import WORDINGS, nudge_message
from web_ai_agent.domain.review import Check
from web_ai_agent.domain.supervision import Limits, Look, Observation
from web_ai_agent.domain.task import Task, TaskState


def task(n: int = 12, **kw: object) -> Task:
    return replace(Task(id=f"t{n:06d}", repo="octo/widgets", created_at=n, issue=n), **kw)  # type: ignore[arg-type]


COPIES = MemoryTranscripts()


def make(chat: FakeChat, gh: FakeGitHub | None = None, parallel: int = 3, *tasks: Task):
    store, clock = MemoryStore(), Clock()
    for t in tasks:
        store.save(t)
    COPIES.copies.clear()
    sup = Supervisor(
        store,
        lambda _t: chat,
        gh or FakeGitHub(),
        clock,
        Limits(),
        parallel,
        log=lambda _m: None,
        transcripts=COPIES,
    )
    return sup, store, clock


def always_pr(text: str, s: Session) -> str:
    return pr_report(7)


def test_given_an_issue_when_run_then_a_chat_is_opened_prompted_and_the_pr_reviewed_to_done() -> (
    None
):
    chat = FakeChat(always_pr)
    sup, store, _ = make(chat, None, 3, task())
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE, t.history
    assert t.pr == "https://github.com/octo/widgets/pull/7"
    session = chat.sessions[t.session_url or ""]
    assert session.connector
    assert "issue #12" in session.sent[0]
    assert [e.state for e in t.history][:4] == ["opening", "prompting", "working", "reviewing"]


def test_given_blocking_findings_then_they_go_back_into_the_same_chat() -> None:
    url = "https://github.com/octo/widgets/pull/7"
    gh = FakeGitHub()
    gh.prs[url] = [good_pr(url, checks=(Check("lint", "fail"),)), good_pr(url)]
    chat = FakeChat(always_pr)
    sup, store, _ = make(chat, gh, 3, task())
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE
    sent = chat.sessions[t.session_url or ""].sent
    assert len(sent) == 2
    assert "lint" in sent[1]
    assert t.reviews == 1


def test_given_ready_then_the_draft_is_marked_ready() -> None:
    gh = FakeGitHub()
    sup, _store, _ = make(FakeChat(always_pr), gh, 3, task(ready_when_done=True))
    sup.run()
    assert gh.ready == ["https://github.com/octo/widgets/pull/7"]


def test_given_pending_checks_then_the_review_waits_for_them() -> None:
    url = "https://github.com/octo/widgets/pull/7"
    gh = FakeGitHub()
    gh.prs[url] = [good_pr(url, checks=(Check("CI", "pending"),))] * 3 + [good_pr(url)]
    sup, store, _ = make(FakeChat(always_pr), gh, 3, task())
    sup.run()
    assert store.load("t000012").state is TaskState.DONE


def test_given_a_lost_tab_mid_answer_then_the_session_is_reopened_and_finishes() -> None:
    chat = FakeChat(always_pr, generating_ticks=4)
    sup, store, _ = make(chat, None, 3, task())
    for _ in range(4):
        sup.tick()
    t = store.load("t000012")
    assert t.state is TaskState.WORKING and t.session_url
    chat.close_tab(t.tab or 0)
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE
    assert any(e.startswith("open") and "/c/" in e for e in chat.events)


def test_a_tab_lost_during_the_review_gets_the_findings_in_the_reopened_chat_S5_6() -> None:
    # 2026-12-15: two reviews kept retrying their follow-up into a closed tab all night.
    url = "https://github.com/octo/widgets/pull/7"
    gh = FakeGitHub()
    gh.prs[url] = [good_pr(url, checks=(Check("lint", "fail"),)), good_pr(url)]
    chat = FakeChat(always_pr)
    sup, store, clock = make(chat, gh, 3, task())
    while store.load("t000012").state is not TaskState.REVIEWING:
        sup.tick()
        clock.sleep(sup.tick_seconds)
    t = store.load("t000012")
    chat.close_tab(t.tab or 0)
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE, t.history
    assert "lint" in chat.sessions[t.session_url or ""].sent[1]


class UnrenderedChat(FakeChat):
    """PNGCrushCS #1499: never seen generating; the answer began, its text shows on a reload."""

    def __init__(self) -> None:
        super().__init__(always_pr, generating_ticks=0)
        self.shown: set[int] = set()

    def send(self, tab: int, text: str, say: str, *, clear: bool = True) -> None:
        super().send(tab, text, say, clear=clear)
        self.shown.discard(tab)

    def observe(self, tab: int, say: str) -> Observation:
        o = super().observe(tab, say)
        s = self.tabs[tab]
        if tab in self.shown or not s.answers:
            return replace(o, begun=f"k#{len(s.answers)}")
        before = s.answers[-2][0] if len(s.answers) > 1 else ""
        return Observation(
            Look.IDLE, answer_id=before, url=s.url, begun=f"k#{len(s.answers)}", blank=True
        )

    def reload(self, tab: int, say: str) -> None:
        self.events.append(f"reload {tab}")
        self.shown.add(tab)


def test_answers_not_on_the_page_are_found_by_a_reload_without_sending_again_S5_5a() -> None:
    url = "https://github.com/octo/widgets/pull/7"
    gh = FakeGitHub()
    gh.prs[url] = [good_pr(url, checks=(Check("lint", "fail"),)), good_pr(url)]
    chat = UnrenderedChat()
    sup, store, _ = make(chat, gh, 3, task())
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE, t.history
    assert len(chat.sessions[t.session_url or ""].sent) == 2  # the work prompt and one review
    assert sum(e.startswith("reload") for e in chat.events) == 2
    assert t.recoveries == 0


def test_at_most_parallel_tasks_run_and_the_rest_wait_in_order() -> None:
    chat = FakeChat(lambda text, s: pr_report(int(s.url.rsplit("/", 1)[1])), generating_ticks=3)
    sup, store, _ = make(chat, None, 2, task(12), task(13), task(14))
    sup.tick()
    states = {t.id: t.state for t in store.all()}
    assert states["t000014"] is TaskState.QUEUED
    assert sum(s.running for s in states.values()) == 2
    sup.run()
    assert all(t.state is TaskState.DONE for t in store.all())


def test_a_question_waits_for_the_owners_answer_and_then_goes_on() -> None:
    answers = iter([report("status: needs-input", "question: A or B?"), pr_report(7)])
    chat = FakeChat(lambda text, s: next(answers))
    sup, store, _ = make(chat, None, 3, task())
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.NEEDS_INPUT
    assert t.question == "A or B?"
    store.save(replace(t, pending_answer="B, please."))
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE
    assert chat.sessions[t.session_url or ""].sent[1].startswith("B, please.")


def test_a_chat_without_a_result_is_nudged() -> None:
    answers = iter(["Let me look at the code first.", pr_report(7)])
    chat = FakeChat(lambda text, s: next(answers))
    sup, store, _ = make(chat, None, 3, task())
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE
    assert chat.sessions[t.session_url or ""].sent[1] in {nudge_message(k) for k in range(WORDINGS)}


def test_each_follow_up_takes_the_wording_drawn_for_it_S4() -> None:
    answers = iter(["Let me look at the code first.", pr_report(7)])
    chat = FakeChat(lambda text, s: next(answers))
    sup, store, _ = make(chat, None, 3, task())
    sup.vary = lambda: 2
    sup.run()
    t = store.load("t000012")
    assert chat.sessions[t.session_url or ""].sent[1] == nudge_message(2)


def test_signed_out_pauses_every_task_of_that_chat() -> None:
    chat = FakeChat(always_pr, generating_ticks=5)
    sup, store, _ = make(chat, None, 3, task(12), task(13))
    for _ in range(3):
        sup.tick()
    chat.signed_out = True
    sup.run()
    assert all(t.state is TaskState.PAUSED for t in store.all())
    chat.signed_out = False
    sup.resume_paused()
    sup.run()
    assert all(t.state is TaskState.DONE for t in store.all())


def test_a_failing_task_does_not_stop_the_others() -> None:
    chat = FakeChat(always_pr)
    gh = FakeGitHub()
    sup, store, _ = make(chat, gh, 3, task(12), task(13, repo="octo/broken"))

    def broken(url: str):
        if "broken" in url:
            raise RuntimeError("gh exploded")
        return good_pr(url)

    gh.pull_request = broken  # type: ignore[method-assign]
    chat.respond = lambda text, s: pr_report(
        7, "octo/broken" if "octo/broken" in text else "octo/widgets"
    )
    sup.run()
    assert store.load("t000012").state is TaskState.DONE
    assert store.load("t000013").state is TaskState.FAILED


def test_a_missing_connector_fails_the_task_after_the_recoveries() -> None:
    chat = FakeChat(always_pr)
    chat.fail_attach = True
    sup, store, _ = make(chat, None, 3, task())
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.FAILED
    assert "connector" in t.reason


def test_a_named_model_and_thinking_are_chosen_before_the_connector_is_attached() -> None:
    chat = FakeChat(always_pr)
    sup, store, _ = make(chat, None, 3, task(model="GPT-6", thinking="medium"))
    sup.run()
    assert "choose 100 GPT-6 medium" in chat.events
    assert store.load("t000012").state is TaskState.DONE


def test_the_review_records_the_drafts_state_and_its_check_counts() -> None:
    url = "https://github.com/octo/widgets/pull/7"
    gh = FakeGitHub()
    gh.prs[url] = [good_pr(url, checks=(Check("a", "pass"), Check("b", "skipped")))]
    sup, store, _ = make(FakeChat(always_pr), gh, 3, task())
    sup.run()
    t = store.load("t000012")
    assert t.pr_draft is True
    assert t.checks == (1, 0, 0)


def test_changes_posted_from_another_thread_run_on_the_supervisors_next_tick() -> None:
    sup, store, _ = make(FakeChat(always_pr), None, 3, task())
    sup.post(lambda: store.save(replace(store.load("t000012"), issue_title="renamed")))
    assert store.load("t000012").issue_title == ""
    sup.tick()
    assert store.load("t000012").issue_title == "renamed"


def test_a_watching_supervisor_stops_when_asked() -> None:
    sup, _, _ = make(FakeChat(always_pr), None, 3)
    sup.post(sup.stop)
    sup.run(watch=True)  # returns instead of watching forever


def test_a_named_project_is_entered_before_model_and_connector_S3_3b() -> None:
    chat = FakeChat(always_pr)
    sup, _, _ = make(chat, None, 3, task(project="AI Experiments", model="GPT-6"))
    sup.run()
    first = [e for e in chat.events if e.startswith(("project", "choose"))]
    assert first[:2] == ["project 100 AI Experiments", "choose 100 GPT-6 None"]


def test_a_done_chat_is_deleted_before_its_tab_closes_S3_3c() -> None:
    chat = FakeChat(always_pr)
    sup, store, _ = make(chat, None, 3, task(cleanup="delete"))
    sup.run()
    assert store.load("t000012").state is TaskState.DONE
    tail = [e for e in chat.events if e.startswith(("delete", "close"))]
    assert tail == ["delete 100", "close 100"]


def test_a_chat_is_kept_by_default_S3_3c() -> None:
    chat = FakeChat(always_pr)
    sup, _, _ = make(chat, None, 3, task())
    sup.run()
    assert not [e for e in chat.events if e.startswith(("delete", "archive"))]


def test_a_cleanup_that_fails_is_a_note_and_the_task_stays_done_S3_3c() -> None:
    chat = FakeChat(always_pr)
    chat.fail_remove = True
    sup, store, _ = make(chat, None, 3, task(cleanup="archive"))
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE
    assert any("not archived" in n for n in t.notes)


def stuck(text: str, s: Session) -> str:
    return report("status: failed", "reason: no public specification")


def test_a_failed_task_is_cleaned_up_and_leaves_no_tab_open_S3_3c() -> None:
    chat = FakeChat(stuck)
    sup, store, _ = make(chat, None, 3, task(cleanup="delete"))
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.FAILED
    assert t.tab is None
    assert [e for e in chat.events if e.startswith(("delete", "close"))][-2:] == [
        "delete 100",
        "close 100",
    ]


def test_a_failed_task_with_keep_keeps_its_chat_but_closes_its_tab_S3_3c() -> None:
    chat = FakeChat(stuck)
    sup, store, _ = make(chat, None, 3, task())
    sup.run()
    assert store.load("t000012").tab is None
    assert not [e for e in chat.events if e.startswith(("delete", "archive"))]
    assert chat.events[-1] == "close 100"


def test_a_chat_that_cannot_be_prepared_closes_its_tab_every_time_S5_2() -> None:
    chat = FakeChat(always_pr)
    chat.fail_attach = True
    sup, store, _ = make(chat, None, 3, task())
    sup.run()
    assert store.load("t000012").state is TaskState.FAILED
    opened = [e.split()[1] for e in chat.events if e.startswith("open")]
    closed = [e.split()[1] for e in chat.events if e.startswith("close")]
    assert opened and sorted(opened) == sorted(closed)
    assert not chat.tabs


def test_a_cancelled_task_closes_its_tab_on_the_next_tick_S3_3c() -> None:
    chat = FakeChat(lambda n, t: None)
    sup, store, _ = make(chat, None, 3, task(cleanup="archive"))
    sup.tick()
    sup.tick()
    sup.tick()
    assert store.load("t000012").tab is not None
    cancel(store, "t000012", 0)
    sup.tick()
    assert store.load("t000012").tab is None
    assert [e for e in chat.events if e.startswith(("archive", "close"))][-2:] == [
        "archive 100",
        "close 100",
    ]


def test_the_conversation_is_copied_before_the_chat_is_deleted_S3_3d() -> None:
    chat = FakeChat(always_pr)
    sup, _, _ = make(chat, None, 3, task(cleanup="delete"))
    sup.run()
    copy = COPIES.load("t000012")
    assert copy and copy[0].blocks[0].text.startswith("Hi!")
    tail = [e for e in chat.events if e.startswith(("copy", "delete", "close"))]
    assert tail == ["copy 100", "delete 100", "close 100"]


def test_a_failure_of_our_own_asks_the_chat_to_explain_first_S3_3e() -> None:
    def respond(text: str, s: Session) -> str:
        if "what stopped you" in text:
            return "I could not read the issue: the connector timed out."
        return "Let me look."

    chat = FakeChat(respond)
    sup, store, clock = make(chat, None, 3, task())
    for _ in range(4):
        sup.tick()
    t = store.load("t000012")
    assert t.tab is not None and t.session_url
    store.save(t.moved(TaskState.FAILED, "ChatError: gave up after 5 recoveries", clock.now()))
    for _ in range(6):
        sup.tick()
        clock.sleep(10)
    t = store.load("t000012")
    assert t.explanation == "I could not read the issue: the connector timed out."
    assert t.tab is None and COPIES.has("t000012")


def test_the_chats_own_failure_is_its_explanation_and_nothing_is_asked_S3_3e() -> None:
    chat = FakeChat(stuck)
    sup, store, _ = make(chat, None, 3, task())
    sup.run()
    t = store.load("t000012")
    assert t.explanation == "no public specification"
    assert not any("what stopped you" in m for s in chat.sessions.values() for m in s.sent)


def test_a_cancel_asks_nothing_S3_3e() -> None:
    chat = FakeChat(lambda n, t: None)
    sup, store, _ = make(chat, None, 3, task())
    for _ in range(3):
        sup.tick()
    cancel(store, "t000012", 0)
    sup.tick()
    assert store.load("t000012").explanation is None
    assert not any("what stopped you" in m for s in chat.sessions.values() for m in s.sent)


def test_a_forgotten_status_line_is_covered_by_github_S4_5() -> None:
    gh = FakeGitHub()
    gh.found = "https://github.com/octo/widgets/pull/18"
    chat = FakeChat(lambda text, s: "I opened PR #18 for you.")
    sup, store, _ = make(chat, gh, 3, task())
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE
    assert t.pr == "https://github.com/octo/widgets/pull/18"
    assert any(e.reason.startswith("pull request found on GitHub") for e in t.history)


def test_without_a_chosen_browser_the_task_pauses_until_resumed_with_one_S5_9a() -> None:
    chat = FakeChat(always_pr)
    chat.no_browser = True
    sup, store, _ = make(chat, None, 3, task())
    sup.tick()
    t = store.load("t000012")
    assert t.state is TaskState.PAUSED
    assert "choose a browser" in t.reason
    assert t.paused_until is None  # not retried on its own
    sup.tick()
    assert store.load("t000012").history == t.history
    control.resume(store, "t000012", 0, browser="vivaldi")
    t = store.load("t000012")
    assert (t.state, t.browser) == (TaskState.OPENING, "vivaldi")


def test_github_away_makes_a_task_wait_without_counting_a_recovery_S5_8() -> None:
    url = "https://github.com/octo/widgets/pull/7"
    gh = FakeGitHub()
    gh.away = 3
    gh.prs[url] = [good_pr(url)]
    sup, store, clock = make(FakeChat(always_pr), gh, 3, task())
    for _ in range(30):
        sup.tick()
        clock.t += 400
    t = store.load("t000012")
    assert t.state is TaskState.DONE, t.history
    assert (t.recoveries, gh.away) == (0, 0)


def test_a_parking_task_closes_its_tab_while_the_chat_answers_and_looks_again_later_S5_13() -> None:
    chat = FakeChat(always_pr, generating_ticks=6)
    sup, store, _ = make(chat, None, 3, task(park=True))
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE
    url = t.session_url or ""
    first = int(url.rsplit("/", 1)[1])
    assert f"close {first}" in chat.events  # parked while generating
    reopened = [e for e in chat.events if e.startswith("open ") and e.endswith(url)]
    assert reopened  # looked again at the same chat
    assert t.parked_until is None


def test_a_parked_chat_is_reopened_to_be_cleaned_up_S5_13() -> None:
    chat = FakeChat(always_pr, generating_ticks=50)
    sup, store, clock = make(chat, None, 3, task(park=True, cleanup="delete"))
    for _ in range(40):
        sup.tick()
        clock.sleep(sup.tick_seconds)
        if store.load("t000012").parked_until:
            break
    assert store.load("t000012").tab is None
    control.cancel(store, "t000012", clock.now())
    sup.run()
    assert store.load("t000012").state is TaskState.FAILED
    assert any(e.startswith("delete ") for e in chat.events)
    assert not chat.tabs  # no tab left open


def test_raising_parallel_starts_queued_tasks_on_the_next_tick_lowering_stops_none_U5a() -> None:
    chat = FakeChat(always_pr, generating_ticks=50)
    sup, store, _ = make(chat, None, 1, task(12), task(13), task(14))
    sup.tick()
    assert sum(t.state.running for t in store.all()) == 1
    sup.post(lambda: sup.set_parallel(3))
    sup.tick()
    assert sum(t.state.running for t in store.all()) == 3
    sup.post(lambda: sup.set_parallel(1))
    sup.tick()
    assert sum(t.state.running for t in store.all()) == 3  # running tasks finish


def test_an_error_while_handling_one_task_neither_stops_the_tick_nor_the_others_S5_2a() -> None:
    chat = FakeChat(always_pr)
    sup, store, _ = make(chat, None, 3, task(12), task(13))
    real = sup._step
    broken = {"t000012"}

    def step(t: Task) -> Task:
        if t.id in broken:
            raise OSError("disk hiccup")
        return real(t)

    sup._step = step  # type: ignore[method-assign]
    logged: list[str] = []
    sup.log = logged.append
    for _ in range(3):
        sup.tick()
    assert store.load("t000013").state is not TaskState.QUEUED
    assert any("t000012" in m and "disk hiccup" in m for m in logged)
    broken.clear()
    sup.run()
    assert store.load("t000012").state is TaskState.DONE


def test_a_full_chat_is_copied_removed_and_the_pr_continued_in_a_new_chat_S5_14() -> None:
    pr = "https://github.com/octo/widgets/pull/7"

    def respond(text: str, s: Session) -> str:
        if "continue on its branch" in text:
            return pr_report(7)
        s.full_after = len(s.sent)  # the next message is too much for this chat
        return report("status: working", f"pr: {pr}", "summary: more to do")

    chat = FakeChat(respond)
    sup, store, _ = make(chat, None, 3, task(cleanup="delete"))
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE, t.history
    assert t.pr == pr and t.full_chats == 1
    assert "the chat is full" in [e.reason for e in t.history]
    first, _second = [u for u in chat.sessions if "/c/" in u]
    assert len(chat.sessions[first].sent) == 2  # the nudge that found it full, nothing after
    tab1 = int(first.rsplit("/", 1)[1])
    assert chat.events.index(f"copy {tab1}") < chat.events.index(f"delete {tab1}")
    assert f"close {tab1}" in chat.events
    prompts = [e for e in COPIES.copies["t000012"] if e.role.value == "prompt"]
    assert len(prompts) == 2  # the first chat's copy is kept ahead of the second's


def test_a_usage_limit_pauses_every_task_of_that_chat_until_its_time_then_goes_on_S5_10() -> None:
    chat = FakeChat(always_pr, generating_ticks=5)
    sup, store, clock = make(chat, None, 2, task(12), task(13), task(14))
    chat.clock = clock
    for _ in range(3):
        sup.tick()
        clock.sleep(sup.tick_seconds)
    until = clock.now() + 3600
    chat.limited_until = until
    sup.tick()
    tasks = list(store.all())
    assert all(t.state is TaskState.PAUSED and t.paused_until == until for t in tasks), [
        (t.state, t.paused_until) for t in tasks
    ]
    assert {t.paused_from for t in tasks} >= {TaskState.QUEUED}  # the third had not started
    sup.run()
    assert all(t.state is TaskState.DONE for t in store.all()), [t.history for t in store.all()]
    assert clock.now() >= until


def test_a_new_chat_offering_only_instant_pauses_every_task_for_30_minutes_S5_10() -> None:
    chat = FakeChat(always_pr)
    sup, store, clock = make(chat, None, 1, task(12), task(13))
    chat.choose_limited = True
    sup.tick()
    tasks = list(store.all())
    assert all(t.state is TaskState.PAUSED for t in tasks), [t.reason for t in tasks]
    assert all(t.paused_until == clock.now() + Limits().rate_pause for t in tasks)
    chat.choose_limited = False
    sup.run()
    assert all(t.state is TaskState.DONE for t in store.all())


def test_a_closed_issue_is_skipped_without_opening_a_chat_S3_5b() -> None:
    chat, gh = FakeChat(always_pr), FakeGitHub()
    gh.now[("octo/widgets", 12)] = IssueNow(open=False)
    sup, store, _ = make(chat, gh, 3, task(12), task(13))
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE and t.reason == "skipped: the issue is closed on GitHub"
    assert len([e for e in chat.events if e.startswith("open")]) == 1  # only #13 got a chat
    assert store.load("t000013").pr  # the other went on


def test_an_issue_in_someone_elses_pull_request_is_skipped_S3_5b() -> None:
    other = "https://github.com/octo/widgets/pull/40"
    chat, gh = FakeChat(always_pr), FakeGitHub()
    gh.now[("octo/widgets", 12)] = IssueNow(open=True, prs=(other,))
    sup, store, _ = make(chat, gh, 3, task(12))
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE and t.reason == f"skipped: already in {other}"
    assert not chat.events


def test_its_own_earlier_pull_request_does_not_skip_a_retried_task_S3_5b() -> None:
    own = "https://github.com/octo/widgets/pull/7"
    chat, gh = FakeChat(always_pr), FakeGitHub()
    gh.now[("octo/widgets", 12)] = IssueNow(open=True, prs=(own,))
    sup, store, _ = make(chat, gh, 3, task(12, pr=own))
    sup.run()
    assert store.load("t000012").reason != f"skipped: already in {own}"
    assert chat.events


def test_after_a_pause_new_comments_are_pointed_out_in_the_nudge_S3_5b() -> None:
    chat, gh = FakeChat(always_pr, generating_ticks=5), FakeGitHub()
    sup, store, clock = make(chat, gh, 3, task(12))
    chat.clock = clock
    for _ in range(3):
        sup.tick()
        clock.sleep(sup.tick_seconds)
    chat.limited_until = clock.now() + 600
    sup.tick()
    gh.now[("octo/widgets", 12)] = IssueNow(open=True, comments_at=("2999-01-01T00:00:00Z",))
    sup.run()
    t = store.load("t000012")
    sent = chat.sessions[t.session_url or ""].sent
    assert "1 new comment" in sent[1], sent


def test_after_a_pause_a_closed_issue_ends_the_task_S3_5b() -> None:
    chat, gh = FakeChat(always_pr, generating_ticks=5), FakeGitHub()
    sup, store, clock = make(chat, gh, 3, task(12))
    chat.clock = clock
    for _ in range(3):
        sup.tick()
        clock.sleep(sup.tick_seconds)
    chat.limited_until = clock.now() + 600
    sup.tick()
    gh.now[("octo/widgets", 12)] = IssueNow(open=False)
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE and t.reason == "skipped: the issue is closed on GitHub"


def test_outside_the_schedule_no_queued_task_starts_U5b() -> None:
    from datetime import datetime

    from web_ai_agent.domain.schedule import Schedule

    chat = FakeChat(always_pr)
    sup, store, clock = make(chat, None, 3, task(12))
    hour = datetime.fromtimestamp(clock.now()).hour
    sup.schedule = lambda: Schedule.window(  # a one-hour window that is not now
        f"{(hour + 2) % 24:02d}:00", f"{(hour + 3) % 24:02d}:00", range(7)
    )
    sup.tick()
    assert store.load("t000012").state is TaskState.QUEUED
    assert not chat.events
    sup.schedule = lambda: Schedule()
    sup.run()
    assert store.load("t000012").state is TaskState.DONE


def test_a_change_handed_over_mid_tick_applies_before_the_next_task_U8() -> None:
    chat = FakeChat(always_pr, generating_ticks=5)
    sup, store, clock = make(chat, None, 3, task(12), task(13))
    sup.tick()  # both are opening now
    real = chat.observe

    def observe(tab: int, say: str):  # type: ignore[no-untyped-def]
        if store.load("t000012").state is TaskState.WORKING:
            sup.post(lambda: cancel(store, "t000013", clock.now()))
        return real(tab, say)

    chat.observe = observe  # type: ignore[method-assign]
    for _ in range(3):
        sup.tick()
        clock.sleep(sup.tick_seconds)
    assert store.load("t000013").reason == "cancelled"  # not written back as it was


def test_a_change_wakes_a_waiting_supervisor_U8() -> None:
    import threading

    from web_ai_agent.application.supervisor import Supervisor as S

    class Waiting(Clock):
        def __init__(self) -> None:
            super().__init__()
            self.woken = False

        def wait(self, seconds: float, event: threading.Event) -> None:
            self.woken = event.wait(0.5)

    clock = Waiting()
    sup = S(MemoryStore(), lambda _t: FakeChat(always_pr), FakeGitHub(), clock, log=lambda _m: None)
    sup.post(lambda: None)
    sup.nap()
    assert clock.woken


def test_a_working_task_removed_has_its_chat_deleted_and_its_tab_closed_S3_5c() -> None:
    chat = FakeChat(always_pr, generating_ticks=50)
    sup, store, clock = make(chat, None, 3, task(12, cleanup="delete"))
    for _ in range(4):
        sup.tick()
        clock.sleep(sup.tick_seconds)
    t = store.load("t000012")
    assert t.state is TaskState.WORKING and t.tab is not None
    sup.discard("t000012")
    assert list(store.all()) == []
    assert f"delete {t.tab}" in chat.events and f"close {t.tab}" in chat.events


def test_local_tests_that_fail_go_back_into_the_chat_and_the_next_head_is_tested_S7_4() -> None:
    from tests.application.fakes import FakeLocalTests
    from web_ai_agent.domain.localtest import TestRun
    from web_ai_agent.domain.review import Commit

    url = "https://github.com/octo/widgets/pull/7"
    gh = FakeGitHub()
    first = good_pr(url, commits=(Commit("sha1111", "+ x", "+ x", False),))
    fixed = good_pr(url, commits=(Commit("sha2222", "# y", "# y", False),))
    gh.prs[url] = [first, first, first, fixed]
    local = FakeLocalTests(
        lambda sha: TestRun(
            ok=sha != "sha1111", command="pytest -q", output="FAILED test_x", sha=sha
        )
    )
    chat = FakeChat(always_pr)
    sup, store, _ = make(chat, gh, 3, task(local_tests=True, test_command="pytest -q"))
    sup.local = local
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE, t.history
    sent = chat.sessions[t.session_url or ""].sent
    assert "local tests failed: pytest -q" in sent[1] and "FAILED test_x" in sent[1]
    assert [s[3] for s in local.started] == ["sha1111", "sha2222"]
    assert local.started[0][1:3] == ("octo/widgets", "feature/x")


def test_without_local_tests_nothing_runs_here_S7_4() -> None:
    from tests.application.fakes import FakeLocalTests

    local = FakeLocalTests(lambda sha: None)
    sup, store, _ = make(FakeChat(always_pr), None, 3, task())
    sup.local = local
    sup.run()
    assert store.load("t000012").state is TaskState.DONE and local.started == []


def test_a_repository_without_a_test_command_gets_a_note_S7_4() -> None:
    from tests.application.fakes import FakeLocalTests
    from web_ai_agent.domain.localtest import TestRun

    local = FakeLocalTests(
        lambda sha: TestRun(
            ok=True, command="", output="", sha=sha, skipped="no test command found"
        )
    )
    sup, store, _ = make(FakeChat(always_pr), None, 3, task(local_tests=True))
    sup.local = local
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE and "local tests: no test command found" in t.notes


SERIES_ANSWER = (
    "Here you go:\n\n```patch\nFrom 1 Mon Sep 17 00:00:00 2001\nFrom: X <x@y>\n"
    "Subject: [PATCH] + x\n"
    "\ndiff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n```\n\nStatus: patch - + x"
)


def test_a_patch_answer_is_pushed_as_a_pull_request_and_reviewed_S3_8() -> None:
    from tests.application.fakes import FakePatches

    patches = FakePatches()
    chat = FakeChat(lambda text, s: SERIES_ANSWER)
    sup, store, _ = make(chat, None, 3, task(patch=True))
    sup.patches = patches
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE, t.history
    assert t.pr == "https://github.com/octo/widgets/pull/77"
    ((_tid, patch, summary),) = patches.delivered
    assert "diff --git a/x b/x" in patch and summary == "+ x"


def test_a_patch_that_does_not_apply_goes_back_into_the_chat_S3_8() -> None:
    from tests.application.fakes import FakePatches
    from web_ai_agent.ports import PatchRejected

    patches = FakePatches([PatchRejected("error: patch failed: x:1", "main", "abc1234")])
    chat = FakeChat(lambda text, s: SERIES_ANSWER)
    sup, store, _ = make(chat, None, 3, task(patch=True))
    sup.patches = patches
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.DONE, t.history
    sent = chat.sessions[t.session_url or ""].sent
    assert "does not apply on `main` at abc1234" in sent[1] and "patch failed: x:1" in sent[1]


def test_signing_that_fails_fails_the_task_and_pushes_nothing_S3_8() -> None:
    from tests.application.fakes import FakePatches
    from web_ai_agent.ports import SigningFailed

    patches = FakePatches([SigningFailed("no ssh agent")])
    sup, store, _ = make(FakeChat(lambda text, s: SERIES_ANSWER), None, 3, task(patch=True))
    sup.patches = patches
    sup.run()
    t = store.load("t000012")
    assert t.state is TaskState.FAILED and "signing failed: no ssh agent" in t.reason


def test_findings_on_a_patch_pull_request_ask_for_new_commits_on_the_head_S3_8() -> None:
    from tests.application.fakes import FakePatches

    url = "https://github.com/octo/widgets/pull/77"
    gh = FakeGitHub()
    gh.prs[url] = [good_pr(url, checks=(Check("lint", "fail"),)), good_pr(url)]
    chat = FakeChat(lambda text, s: SERIES_ANSWER)
    sup, store, _ = make(chat, gh, 3, task(patch=True))
    sup.patches = FakePatches()
    sup.run()
    t = store.load("t000012")
    sent = chat.sessions[t.session_url or ""].sent
    assert "on top of `feature/x` at abc1234" in sent[1] and "lint" in sent[1]


def test_a_task_that_settles_leaves_one_ledger_line_U11() -> None:
    class Book:
        def __init__(self) -> None:
            self.runs: list[object] = []

        def append(self, run: object) -> None:
            self.runs.append(run)

    book = Book()
    sup, store, _ = make(FakeChat(always_pr), None, 3, task())
    sup.ledger = book
    sup.run()
    sup.tick()
    assert store.load("t000012").state is TaskState.DONE
    assert [r.outcome for r in book.runs] == ["done"]  # type: ignore[attr-defined]
