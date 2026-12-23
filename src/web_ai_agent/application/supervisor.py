"""The supervisor (SPEC §5.1): many tasks at once, one step each per tick, none blocking another."""

from __future__ import annotations

import contextlib
import queue
import random
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime

from ..domain.localtest import failure
from ..domain.patch import extract_patch
from ..domain.prompt import (
    answer_message,
    explain_message,
    new_head_note,
    nudge_message,
    patch_failed_message,
    patch_missing_message,
    patch_review_message,
    review_message,
    work_prompt,
)
from ..domain.resign import Rebuild, plan
from ..domain.review import PullRequestFacts, check_counts, review
from ..domain.schedule import Schedule
from ..domain.supervision import Act, Decision, Limits, Look, Observation, after_answer, decide
from ..domain.task import Task, TaskState
from ..domain.transcript import Entry, Role
from ..domain.usage import run_of
from ..ports import (
    BranchSigner,
    BridgeUnreachable,
    Chat,
    Clock,
    GitHub,
    GitHubError,
    GitHubUnreachable,
    LocalTests,
    NoBrowserChosen,
    PatchDelivery,
    PatchRejected,
    RunLedger,
    SigningFailed,
    Store,
    TabMissing,
    Transcripts,
    UsageLimited,
)

TICK_SECONDS = 8.0
RESIGNED = "re-signed "  # S3.9: how a successful outcome begins


class _NoTranscripts:
    def save(self, task_id: str, entries: list[Entry]) -> None:
        pass

    def load(self, task_id: str) -> list[Entry] | None:
        return None

    def has(self, task_id: str) -> bool:
        return False


class Supervisor:
    def __init__(
        self,
        store: Store,
        chat_for: Callable[[Task], Chat],
        github: GitHub,
        clock: Clock,
        limits: Limits | None = None,
        parallel: int = 3,
        log: Callable[[str], None] = print,
        tick_seconds: float = TICK_SECONDS,
        transcripts: Transcripts | None = None,
        vary: Callable[[], int] | None = None,
        schedule: Callable[[], Schedule] | None = None,
        local: LocalTests | None = None,
        patches: PatchDelivery | None = None,
        ledger: RunLedger | None = None,
        signer: BranchSigner | None = None,
    ) -> None:
        self.signer = signer  # S3.9: only tasks that ask for it use it
        self.ledger = ledger  # U11
        self.patches = patches  # S3.8: only tasks in patch mode use it
        self.local = local  # S7.4: only tasks that ask for local tests use it
        self.schedule = schedule or Schedule  # U5b: read every tick
        self.vary = vary or (lambda: random.randrange(1 << 16))  # S4: a follow-up's wording
        self.transcripts = transcripts or _NoTranscripts()
        self.store = store
        self.chat_for = chat_for
        self.github = github
        self.clock = clock
        self.limits = limits or Limits()
        self.parallel = parallel
        self.log = log
        self.tick_seconds = tick_seconds
        self.only: set[str] | None = None
        self.inbox: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()
        self.woken = threading.Event()
        self.stopping = False

    def post(self, change: Callable[[], None]) -> None:
        """Run a change on the supervisor's own thread, at once (SPEC §9 U8)."""
        self.inbox.put(change)
        self.woken.set()

    def discard(self, task_id: str) -> None:
        """S3.5c: delete a task whatever its state; a tab it has open is closed, after its chat is
        archived or deleted as its cleanup says. Run on the supervisor's own thread (U8)."""
        try:
            t = self.store.load(task_id)
        except KeyError:
            return
        if t.tab is not None:
            chat = self.chat_for(t)
            if t.cleanup in ("archive", "delete") and t.session_url:
                with contextlib.suppress(Exception):
                    chat.remove(t.tab, t.cleanup, self._say(t, f"removed, {t.cleanup} the chat"))
            with contextlib.suppress(Exception):
                chat.close(t.tab, self._say(t, "removed, close the tab"))
        self.store.delete(task_id)
        self.log(f"[{t.id} {t.label}] removed")

    def nap(self) -> None:
        """Wait for the next tick; a handed-over change cuts it short (U8)."""
        wait = getattr(self.clock, "wait", None)
        if wait is not None:
            wait(self.tick_seconds, self.woken)
        else:
            self.clock.sleep(self.tick_seconds)
        self.woken.clear()

    def _apply_changes(self) -> None:
        while not self.inbox.empty():
            change = self.inbox.get()
            try:
                change()
            except Exception as e:
                self.log(f"a change from outside failed: {type(e).__name__}: {e}")

    def stop(self) -> None:
        self.stopping = True

    # -- the loop -----------------------------------------------------------------------------

    def _tasks(self) -> list[Task]:
        return [t for t in self.store.all() if self.only is None or t.id in self.only]

    @staticmethod
    def alive(t: Task) -> bool:
        """Keeps `run` going (S5.3): queued, running, waiting for a pending answer to be sent,
        or paused with a time to resume."""
        return (
            t.state is TaskState.QUEUED
            or t.state.running
            or (t.state is TaskState.NEEDS_INPUT and t.pending_answer is not None)
            or (t.state is TaskState.PAUSED and t.paused_until is not None)
        )

    def run(
        self, only: set[str] | None = None, watch: bool = False, until: set[str] | None = None
    ) -> list[Task]:
        """Tick until nothing goes on by itself; with `until`, until none of those tasks does,
        whatever the others do (S8.2)."""
        self.only = only
        self.stopping = False
        while True:
            self.tick()
            tasks = self._tasks()
            mine = [t for t in tasks if until is None or t.id in until]
            if self.stopping or (not watch and not any(self.alive(t) for t in mine)):
                return tasks
            self.nap()

    def tick(self) -> None:
        self._apply_changes()
        tasks = self._tasks()
        running = sum(t.state.running for t in tasks)
        local = datetime.fromtimestamp(self.clock.now())
        may_start = self.schedule().allows(local.weekday(), local.hour * 60 + local.minute)
        for t in tasks:
            if t.state is TaskState.QUEUED and running < self.parallel and may_start:
                self._save(t.moved(TaskState.OPENING, "started", self.clock.now()))
                running += 1
        for listed in self._tasks():
            self._apply_changes()  # U8: a change handed over meanwhile goes first
            try:
                before = self.store.load(listed.id)  # as it is now, not as listed
            except KeyError:
                continue  # removed meanwhile
            try:
                t = before
                if t.state.running or t.state in (TaskState.NEEDS_INPUT, TaskState.PAUSED):
                    t = self._step(t)
                if t.state.settled and (t.tab is not None or t.parked_until is not None):  # S3.3c
                    t = self._settle(t)
                if t is not before:
                    self._save(t)
            except Exception as e:  # S5.2a: tried again next tick; the others go on
                what = f"{type(e).__name__}: {e}"
                self.log(f"[{before.id} {before.label}] error, tried again next tick: {what}")

    def set_parallel(self, n: int) -> None:
        """U5a: more starts queued tasks on the next tick; fewer stops none of the running ones."""
        self.parallel = n

    def resume_paused(self, only: set[str] | None = None) -> None:
        """Lift every pause (S5.9: after the owner signed in again)."""
        now = self.clock.now()
        for t in self.store.all():
            if t.state is TaskState.PAUSED and (only is None or t.id in only):
                self._save(
                    replace(
                        t.moved(t.paused_from or TaskState.WORKING, "resumed", now),
                        paused_from=None,
                        paused_until=None,
                    )
                )

    def _save(self, t: Task) -> None:
        old = None
        with contextlib.suppress(KeyError):
            old = self.store.load(t.id)
        if old != t:
            if old is None or old.state is not t.state:
                self.log(f"[{t.id} {t.label}] {t.state.value}: {t.reason}")
            self.store.save(t)
            if self.ledger is not None and (old is None or not old.state.settled):
                run = run_of(t)
                if run is not None:  # U11: the task just settled
                    self.ledger.append(run)

    # -- one step -----------------------------------------------------------------------------

    def _say(self, t: Task, what: str) -> str:
        return f"WebAiAgent {t.id} ({t.label}): {what}"

    def _step(self, t: Task) -> Task:
        now = self.clock.now()
        if t.backoff_until and now < t.backoff_until:
            return t
        try:
            return self._advance(t, now)
        except UsageLimited as e:  # S5.10: a new chat could not get the wanted thinking
            until = e.until or now + self.limits.rate_pause
            self._pause_provider(t, str(e), now, until)
            return replace(
                t.moved(TaskState.PAUSED, str(e), now), paused_from=t.state, paused_until=until
            )
        except NoBrowserChosen as e:
            reason = f"choose a browser: {e}"
            return replace(t.moved(TaskState.PAUSED, reason, now), paused_from=t.state)
        except BridgeUnreachable as e:
            backoff = min(
                self.limits.backoff_max, t.backoff * 2 if t.backoff else self.limits.backoff_start
            )
            return replace(t, backoff=backoff, backoff_until=now + backoff, reason=str(e))
        except GitHubUnreachable as e:
            backoff = min(
                self.limits.backoff_max, t.backoff * 2 if t.backoff else self.limits.backoff_start
            )
            reason = f"GitHub not reachable, retrying: {e}"
            return replace(t, backoff=backoff, backoff_until=now + backoff, reason=reason)
        except TabMissing:
            if t.state in (TaskState.OPENING, TaskState.PROMPTING):
                return replace(t.moved(TaskState.OPENING, "tab lost while opening", now), tab=None)
            # S5.6: the next step reopens the chat at its address (or starts over without one)
            return replace(t, tab=None, reason="tab lost: reopening the chat")
        except Exception as e:  # S5.2: a failure in one task never stops another
            what = f"GitHub: {e}" if isinstance(e, GitHubError) else f"{type(e).__name__}: {e}"
            if t.recoveries >= self.limits.max_recoveries:
                return t.moved(TaskState.FAILED, what, now)
            backoff = self.limits.backoff_start * (2**t.recoveries)
            return replace(
                t,
                recoveries=t.recoveries + 1,
                backoff_until=now + backoff,
                reason=f"{what} (recovery {t.recoveries + 1})",
            )

    def _advance(self, t: Task, now: float) -> Task:
        match t.state:
            case TaskState.OPENING:
                return self._open(t, now)
            case TaskState.PROMPTING:
                chat = self.chat_for(t)
                assert t.tab is not None
                prompt = work_prompt(t)
                chat.send(t.tab, prompt, self._say(t, "send the work prompt"), clear=False)
                return t.sent(prompt, "", now).moved(TaskState.WORKING, "work prompt sent", now)
            case TaskState.WORKING:
                return self._work(t, now)
            case TaskState.REVIEWING:
                return self._review(t, now)
            case TaskState.NEEDS_INPUT if t.pending_answer is not None:
                return self._send_follow_up(
                    replace(t, pending_answer=None, question=None, nudges=0),
                    answer_message(t.pending_answer, self.vary()),
                    now,
                    "owner answered",
                )
            case TaskState.PAUSED if t.paused_until is not None and now >= t.paused_until:
                back = t.paused_from
                t = replace(t, paused_until=None, paused_from=None)
                match back:  # S5.10: each goes back to where it was
                    case TaskState.WORKING:
                        return self._after_pause(t, now)
                    case TaskState.QUEUED | TaskState.OPENING | None:
                        return replace(t.moved(TaskState.QUEUED, "pause over", now), recoveries=0)
                    case TaskState.PROMPTING:
                        return t.moved(TaskState.OPENING, "pause over", now)
                    case _:
                        return t.moved(back, "pause over", now)
        return t

    def _after_pause(self, t: Task, now: float) -> Task:
        """S3.5b: a closed issue ends the task; new comments are pointed out in the nudge."""
        nudge = nudge_message(self.vary())
        if t.issue is not None:
            news = self.github.issue_now(t.repo, t.issue)
            if not news.open:
                return t.moved(TaskState.DONE, "skipped: the issue is closed on GitHub", now)
            working = [e.at for e in t.history if e.state == TaskState.WORKING.value]
            started = working[0] if working else t.created_at
            since = datetime.fromtimestamp(started, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            if n := news.comments_since(since):
                these = (
                    "1 new comment on GitHub: please read it"
                    if n == 1
                    else (f"{n} new comments on GitHub: please read them")
                )
                nudge = (
                    f"Meanwhile the issue got {these} first, it may change what is needed. {nudge}"
                )
        return self._send_follow_up(t, nudge, now, "pause over")

    def _skip(self, t: Task) -> str | None:
        """S3.5b: why the task's issue needs no chat any more, if so; else None."""
        if t.issue is None:
            return None
        news = self.github.issue_now(t.repo, t.issue)
        if not news.open:
            return "skipped: the issue is closed on GitHub"
        others = [u for u in news.prs if u != t.pr]
        return f"skipped: already in {others[0]}" if others else None

    def _open(self, t: Task, now: float) -> Task:
        if t.tab is None and (why := self._skip(t)):  # S3.5b: checked right before a chat
            return t.moved(TaskState.DONE, why, now)
        chat = self.chat_for(t)
        if t.tab is not None:
            with contextlib.suppress(Exception):
                chat.close(t.tab, self._say(t, "close the old tab"))
        tab = chat.open(t.chat_url, self._say(t, "open a new chat"))
        t = replace(t, tab=tab, session_url=None)
        try:
            if t.project:
                chat.enter_project(tab, t.project, self._say(t, f"open project {t.project}"))
            chat.choose(tab, t.model, t.thinking, self._say(t, "choose the model and thinking"))
            chat.attach_connector(tab, self._say(t, "attach the GitHub connector"), repo=t.repo)
        except Exception:  # the next attempt opens its own tab: never leave this one behind
            with contextlib.suppress(Exception):
                chat.close(tab, self._say(t, "close the tab that could not be prepared"))
            raise
        return t.moved(TaskState.PROMPTING, "chat open, connector attached", now)

    def _settle(self, t: Task) -> Task:
        """A failed task's chat explains first (S3.3e), then the chat is copied and cleaned up."""
        now = self.clock.now()
        wants = (
            t.state is TaskState.FAILED
            and t.explanation is None
            and t.reason != "cancelled"
            and t.session_url is not None
        )
        if wants and t.tab is not None:
            chat = self.chat_for(t)
            try:
                if t.explain_asked_at is None:
                    o = chat.observe(t.tab, self._say(t, "look before asking why"))
                    text = explain_message()
                    chat.send(t.tab, text, self._say(t, "ask the chat why it failed"))
                    return replace(
                        t.sent(text, o.answer_id, now, begun=o.begun), explain_asked_at=now
                    )
                if now - t.explain_asked_at < self.limits.explain_max:
                    o = chat.observe(t.tab, self._say(t, "wait for the explanation"))
                    new = o.answer_id and o.answer_id != t.answer_at_send
                    if o.look is not Look.IDLE or not new or o.blank:
                        return t
                    t = replace(t, explanation=o.last_answer.strip() or None)
                else:
                    t = replace(t, notes=(*t.notes, "the chat did not explain in time"))
            except Exception as e:  # an explanation is worth a try, not a stuck task
                t = replace(t, notes=(*t.notes, f"no explanation: {type(e).__name__}: {e}"))
        return replace(self._clean_up(t), tab=None, parked_until=None)

    def _clean_up(self, t: Task) -> Task:
        """Copy the conversation (S3.3d), archive or delete the settled task's chat if asked to
        (S3.3c), then close its tab."""
        tab = t.tab
        chat = self.chat_for(t)
        if tab is None and t.park and t.session_url and t.cleanup != "keep":  # S5.13
            try:
                tab = chat.reopen(t.session_url, self._say(t, "reopen the chat to clean it up"))
                chat.wait_shown(tab, self._say(t, "wait for the chat"))
            except Exception as e:
                return replace(t, notes=(*t.notes, f"chat not {t.cleanup}d: {e}"))
            t = replace(t, tab=tab)
        if tab is None:
            return t
        if t.session_url:
            try:
                copy = chat.transcript(tab, self._say(t, "copy the chat"))
                earlier = (self.transcripts.load(t.id) or []) if t.full_chats else []
                self.transcripts.save(t.id, [*earlier, *copy])  # S5.14: earlier chats first
            except Exception as e:
                t = replace(t, notes=(*t.notes, f"chat not copied: {type(e).__name__}: {e}"))
        if t.cleanup in ("archive", "delete"):
            try:
                chat.remove(tab, t.cleanup, self._say(t, f"done, {t.cleanup} the chat"))
            except Exception as e:  # a chat left over is not worth failing a done task
                t = replace(t, notes=(*t.notes, f"chat not {t.cleanup}d: {e}"))
        with contextlib.suppress(Exception):
            chat.close(tab, self._say(t, "done, close the tab"))
        return t

    def _send_follow_up(self, t: Task, text: str, now: float, why: str) -> Task:
        chat = self.chat_for(t)
        if t.tab is None and t.session_url:
            t = replace(t, tab=chat.reopen(t.session_url, self._say(t, "reopen the chat")))
        if t.tab is None:
            return t.moved(TaskState.OPENING, "no chat to continue: starting over", now)
        o = chat.observe(t.tab, self._say(t, "look before writing"))
        if o.look is Look.TAB_MISSING and t.session_url:  # S5.6
            t = replace(t, tab=chat.reopen(t.session_url, self._say(t, "reopen the chat")))
            chat.wait_shown(t.tab or 0, self._say(t, "wait for the chat"))
            o = chat.observe(t.tab or 0, self._say(t, "look before writing"))
        assert t.tab is not None
        chat.send(t.tab, text, self._say(t, why))
        return t.sent(text, o.answer_id, now, begun=o.begun).moved(TaskState.WORKING, why, now)

    def _work(self, t: Task, now: float) -> Task:
        chat = self.chat_for(t)
        if t.tab is None:  # S5.13: parked
            if t.parked_until is not None and now < t.parked_until:
                return t
            if not t.session_url:
                return t.moved(TaskState.OPENING, "no chat to look at: starting over", now)
            tab = chat.reopen(t.session_url, self._say(t, "look at the parked chat again"))
            return replace(t, tab=tab, parked_until=None, reason="looking at the chat again")
        o = chat.observe(t.tab, self._say(t, "watch the answer"))
        t, d = decide(t, o, now, self.limits)
        return self._carry_out(t, d, o, now)

    def _carry_out(self, t: Task, d: Decision, o: Observation, now: float) -> Task:
        chat = self.chat_for(t)
        tab = t.tab
        assert tab is not None
        match d.act:
            case Act.WAIT:
                return t
            case Act.COMPLETE:
                t, d2 = after_answer(t, d.answer, self.limits, now)
                return self._carry_out(t, d2, o, now)
            case Act.RESEND:
                if not t.session_url:
                    return t.moved(
                        TaskState.OPENING, "message lost in a new chat: starting over", now
                    )
                chat.send(tab, t.last_message, self._say(t, "send again"))
                return t.sent(t.last_message, o.answer_id, now, resend=True, begun=o.begun)
            case Act.RETRY:
                if chat.retry(tab, self._say(t, "retry the failed answer")):
                    return t.sent(t.last_message, o.answer_id, now, begun=o.begun)
                nudge = nudge_message(self.vary())
                chat.send(tab, nudge, self._say(t, "continue after an error"))
                return t.sent(nudge, o.answer_id, now, begun=o.begun)
            case Act.NUDGE:
                found = self._pr_on_github(t)
                if found:  # S4.5: the chat forgot its status line, GitHub knows
                    t = replace(t, pr=found, notes=(*t.notes, f"found on GitHub: {found}"))
                    return replace(
                        t.moved(TaskState.REVIEWING, f"pull request found on GitHub: {found}", now),
                        review_started_at=now,
                    )
                nudge = nudge_message(self.vary())
                chat.send(tab, nudge, self._say(t, d.reason))
                return t.sent(nudge, o.answer_id, now, begun=o.begun)
            case Act.PARK:  # S5.13
                chat.close(tab, self._say(t, "close the tab while the chat answers"))
                return replace(t, tab=None, parked_until=d.until, reason=d.reason)
            case Act.REOPEN:
                assert d.url
                return replace(t, tab=chat.reopen(d.url, self._say(t, "reopen the lost chat")))
            case Act.RESTART:
                return replace(t.moved(TaskState.OPENING, d.reason, now), tab=None)
            case Act.RELOAD:
                chat.reload(tab, self._say(t, d.reason))
                return t
            case Act.PAUSE:  # S5.10: the usage limit holds every task of that chat
                self._pause_provider(t, d.reason, now, d.until)
                return replace(
                    t.moved(TaskState.PAUSED, d.reason, now),
                    paused_from=t.state,
                    paused_until=d.until,
                )
            case Act.PAUSE_PROVIDER:
                self._pause_provider(t, d.reason, now)
                return replace(t.moved(TaskState.PAUSED, d.reason, now), paused_from=t.state)
            case Act.REVIEW:
                return replace(t.moved(TaskState.REVIEWING, d.reason, now), review_started_at=now)
            case Act.DELIVER:  # S3.8
                return self._deliver(t, d.reason, now)
            case Act.ASK:
                return t.moved(TaskState.NEEDS_INPUT, d.reason, now)
            case Act.FAIL:
                return t.moved(TaskState.FAILED, d.reason, now)
            case Act.CONTINUE:  # S5.14
                return self._clean_up(t).continued(now, d.reason)
        raise AssertionError(d.act)  # pragma: no cover

    def _deliver(self, t: Task, summary: str, now: float) -> Task:
        """S3.8: the answer's patch becomes a signed branch and a draft pull request."""
        if self.patches is None:
            return t.moved(TaskState.FAILED, "patch delivery is not available here", now)
        chat = self.chat_for(t)
        entries = chat.transcript(t.tab or 0, self._say(t, "read the patch"))
        answers = [e for e in entries if e.role is Role.ANSWER]
        patch = extract_patch(answers[-1].blocks) if answers else None
        if patch is None:
            return self._send_follow_up(t, patch_missing_message(), now, "no patch found")
        try:
            done = self.patches.deliver(t, patch, summary)
        except SigningFailed as e:
            return t.moved(TaskState.FAILED, f"signing failed: {e}", now)
        except PatchRejected as e:
            if t.reviews >= self.limits.max_reviews:
                q = f"the patch still does not apply on {e.ref}:\n{e.error}"
                return replace(t, question=q).moved(
                    TaskState.NEEDS_INPUT, "patch does not apply", now
                )
            t = replace(t, reviews=t.reviews + 1)
            message = patch_failed_message(e.error, e.ref, e.at)
            return self._send_follow_up(t, message, now, "patch does not apply")
        t = replace(t, pr=done.pr)
        why = f"patch pushed to {done.branch}: {done.pr}"
        return replace(t.moved(TaskState.REVIEWING, why, now), review_started_at=now)

    def _pr_on_github(self, t: Task) -> str | None:
        if t.pr or t.issue is None:
            return None
        try:
            return self.github.pr_for_issue(t.repo, t.issue, t.created_at)
        except Exception:  # GitHub being away is no reason to stop nudging
            return None

    def _pause_provider(
        self, origin: Task, reason: str, now: float, until: float | None = None
    ) -> None:
        for t in self.store.all():
            same = t.provider == origin.provider and t.browser == origin.browser
            if (
                same
                and t.id != origin.id
                and not t.state.settled
                and t.state is not TaskState.PAUSED
            ):
                paused = t.moved(TaskState.PAUSED, reason, now)
                self._save(replace(paused, paused_from=t.state, paused_until=until))

    def _resign(self, t: Task, facts: PullRequestFacts) -> Task:
        """S3.9: the outcome is kept on the task, so it is tried only once."""
        found = plan(facts, t)
        if found is None:
            return t
        if not isinstance(found, Rebuild):
            return replace(t, resigned=f"not re-signed: {found.why}")
        if self.signer is None:
            return replace(t, resigned="not re-signed: not available here")
        try:
            self.signer.resign(t.id, facts.head_repo, facts.head_branch, found)
        except Exception as e:  # the pull request is reviewed as it is
            return replace(t, resigned=f"not re-signed: {e}")
        n = len(found.commits)
        return replace(t, resigned=f"{RESIGNED}{n} commit{'' if n == 1 else 's'}")

    def _review(self, t: Task, now: float) -> Task:
        pr = t.pr
        assert pr
        facts = self.github.pull_request(pr)
        if facts.state == "MERGED":
            return t.moved(TaskState.DONE, "merged", now)
        if t.resign and not t.resigned and facts.state == "OPEN":
            t = self._resign(t, facts)
            if t.resigned.startswith(RESIGNED):  # its checks start over: look again later
                poll = now + self.limits.review_poll
                return replace(t, backoff_until=poll, review_started_at=now)
        result = review(facts, t)
        if t.resigned:
            result = replace(result, notes=(*result.notes, t.resigned))
        if t.local_tests and self.local is not None and facts.commits and not result.blocking:
            sha = facts.commits[-1].sha  # S7.4: the head commit, tested once
            run = self.local.result(t.id, sha)
            if run is None:
                self.local.start(t.id, facts.head_repo, facts.head_branch, sha, t.test_command)
                return replace(t, backoff_until=now + self.limits.review_poll)
            if run.skipped:
                result = replace(result, notes=(*result.notes, f"local tests: {run.skipped}"))
            elif (found := failure(run)) is not None:
                result = replace(result, blocking=(*result.blocking, found))
        t = replace(
            t,
            findings=result.blocking,
            notes=result.notes,
            pr_draft=facts.is_draft,
            checks=check_counts(facts),
        )
        if result.blocking:
            if t.reviews >= self.limits.max_reviews:
                q = "review findings remain:\n" + "\n".join(f"- {f}" for f in result.blocking)
                return replace(t, question=q).moved(
                    TaskState.NEEDS_INPUT, "review limit reached", now
                )
            t = replace(t, reviews=t.reviews + 1)
            if t.patch and facts.commits:  # S3.8: new commits on top, nothing force-pushed
                message = patch_review_message(
                    result.blocking, facts.head_branch, facts.commits[-1].sha, self.vary()
                )
            else:
                message = review_message(result.blocking, pr, self.vary())
                if t.resigned.startswith(RESIGNED) and facts.commits:
                    message = f"{new_head_note(facts.commits[-1].sha)}\n\n{message}"
            return self._send_follow_up(t, message, now, "review findings")
        if result.pending:
            if now - (t.review_started_at or now) > self.limits.review_max:
                t = replace(t, notes=(*t.notes, "checks still pending after the review time"))
            else:
                return replace(t, backoff_until=now + self.limits.review_poll)
        if t.ready_when_done and facts.is_draft:
            self.github.mark_ready(pr)
        t = self._clean_up(t)
        ready = t.ready_when_done or not facts.is_draft
        what = "marked ready" if ready else "draft reviewed, left for maintainers"
        return replace(t.moved(TaskState.DONE, f"{what}: {pr}", now), tab=None)
