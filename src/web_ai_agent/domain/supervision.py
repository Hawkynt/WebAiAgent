"""Supervision rules (SPEC §5.3): what a working task does with each observation of its session.

Pure: `decide` and `after_answer` take a task and return the next task and one decision. The
supervisor carries the decision out through the adapters.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from enum import StrEnum

from .report import ReportStatus, parse_report
from .task import Task


class Look(StrEnum):
    """How a session looks at one moment (SPEC §5.2)."""

    GENERATING = "generating"
    IDLE = "idle"
    LOADING = "loading"
    ERROR = "error"
    RATE_LIMITED = "rate-limited"
    LOGGED_OUT = "logged-out"
    TAB_MISSING = "tab-missing"
    UNREACHABLE = "unreachable"
    FULL = "full"  # S5.14


@dataclass(frozen=True)
class Observation:
    look: Look
    answer_id: str = ""
    last_answer: str = ""
    url: str = ""
    detail: str = ""
    can_retry: bool = False
    limit_until: float | None = None
    begun: str = ""  # S5.5a: which answer has begun, also while its text is not on the page
    blank: bool = False  # S5.5a: the newest answer shows no text yet


@dataclass(frozen=True)
class Limits:
    quiet: float = 5
    send_grace: float = 90
    max_recoveries: int = 5
    max_turn: float = 90 * 60
    reload_grace: float = 10 * 60
    max_nudges: int = 3
    max_reviews: int = 4
    rate_pause: float = 30 * 60
    backoff_start: float = 10
    backoff_max: float = 5 * 60
    review_poll: float = 60
    review_max: float = 2 * 60 * 60
    explain_max: float = 10 * 60  # S3.3e
    park_after: float = 20  # S5.13
    park_wait: float = 3 * 60
    max_full_chats: int = 3  # S5.14


class Act(StrEnum):
    WAIT = "wait"
    COMPLETE = "complete"
    RESEND = "resend"
    RETRY = "retry"
    NUDGE = "nudge"
    REOPEN = "reopen"
    PARK = "park"
    RESTART = "restart"
    RELOAD = "reload"
    PAUSE = "pause"
    PAUSE_PROVIDER = "pause-provider"
    REVIEW = "review"
    DELIVER = "deliver"  # S3.8: apply the answer's patch, push, open the pull request
    CONTINUE = "continue"  # S5.14: in a new chat
    ASK = "ask"
    FAIL = "fail"


@dataclass(frozen=True)
class Decision:
    act: Act
    reason: str = ""
    until: float | None = None
    url: str | None = None
    answer: str = ""


_CONVERSATION = re.compile(  # §6.3, §6.7, §6.8: a conversation's own URL, per provider
    r"^https://(chatgpt\.com/(?:g/[^/]+/)?c/(?!local-)[^/?#]+"
    r"|gemini\.google\.com/app/[0-9a-f]+"
    r"|claude\.ai/chat/[0-9a-f-]+)"
)


def is_conversation(url: str) -> bool:
    """The URL is a conversation's own, one that can be opened again."""
    return bool(_CONVERSATION.match(url))


def _recovery(task: Task, can_retry: bool, why: str, limits: Limits) -> tuple[Task, Decision]:
    if task.recoveries >= limits.max_recoveries:
        return task, Decision(Act.FAIL, f"{why}; gave up after {task.recoveries} recoveries")
    task = replace(task, recoveries=task.recoveries + 1)
    return task, Decision(Act.RETRY if can_retry else Act.NUDGE, why)


def decide(task: Task, o: Observation, now: float, limits: Limits) -> tuple[Task, Decision]:
    """The next step of a working task, given how its session looks now."""
    if o.look is Look.UNREACHABLE:  # S5.8
        backoff = min(
            limits.backoff_max, task.backoff * 2 if task.backoff else limits.backoff_start
        )
        task = replace(task, backoff=backoff, backoff_until=now + backoff)
        return task, Decision(Act.WAIT, o.detail or "bridge or browser not reachable")
    if task.backoff:
        task = replace(task, backoff=0.0, backoff_until=None)

    if o.look is not Look.LOADING and task.loading_since is not None:
        task = replace(task, loading_since=None)
    if o.url and is_conversation(o.url) and o.url != task.session_url:
        task = replace(task, session_url=o.url)

    match o.look:
        case Look.TAB_MISSING:  # S5.6
            if task.session_url:
                return task, Decision(Act.REOPEN, "tab lost", url=task.session_url)
            return task, Decision(Act.RESTART, "tab lost before the chat had an address")
        case Look.FULL:  # S5.14
            if task.full_chats >= limits.max_full_chats:
                why = f"the chat was full {task.full_chats + 1} times"
                return replace(task, explanation=why), Decision(Act.FAIL, why)  # it answers no more
            return task, Decision(Act.CONTINUE, "the chat is full")
        case Look.LOGGED_OUT:  # S5.9
            return task, Decision(Act.PAUSE_PROVIDER, "signed out of the chat site")
        case Look.RATE_LIMITED:  # S5.10
            until = o.limit_until or now + limits.rate_pause
            return task, Decision(Act.PAUSE, o.detail or "usage limit reached", until=until)
        case Look.ERROR:  # S5.7
            return _recovery(task, o.can_retry, o.detail or "the chat failed to answer", limits)
        case Look.GENERATING:
            return _generating(task, now, limits)
        case Look.LOADING:
            return _loading(task, o, now, limits)
        case Look.IDLE:
            return _idle(task, o, now, limits)
    raise AssertionError(o.look)  # pragma: no cover


def _generating(task: Task, now: float, limits: Limits) -> tuple[Task, Decision]:
    task = replace(
        task,
        seen_generating=True,
        idle_since=None,
        generating_since=task.generating_since or now,
    )
    assert task.generating_since is not None
    if now - task.generating_since <= limits.max_turn:
        if task.park and task.session_url and now - task.generating_since >= limits.park_after:
            return task, Decision(Act.PARK, "parked while it answers", until=now + limits.park_wait)
        return task, Decision(Act.WAIT, "generating")
    if task.reloaded_at is None:  # S5.11
        return replace(task, reloaded_at=now), Decision(Act.RELOAD, "answer takes too long")
    if now - task.reloaded_at <= limits.reload_grace:
        return task, Decision(Act.WAIT, "generating after reload")
    task = replace(task, generating_since=now, reloaded_at=None)
    return _recovery(task, False, "answer still running after a reload", limits)


def _loading(task: Task, o: Observation, now: float, limits: Limits) -> tuple[Task, Decision]:
    """The page shows no composer yet: wait, and reload when that lasts."""
    if task.loading_since is None:
        return replace(task, loading_since=now), Decision(Act.WAIT, "page loading")
    if now - task.loading_since <= limits.send_grace:
        return task, Decision(Act.WAIT, "page loading")
    if task.recoveries >= limits.max_recoveries:
        if task.loading_waits >= 3:
            return task, Decision(Act.FAIL, o.detail or "the chat page never showed its composer")
        task = replace(  # S5.11a: mostly the provider's doing; wait, then recover again
            task,
            loading_since=None,
            recoveries=0,
            loading_waits=task.loading_waits + 1,
            backoff_until=now + limits.rate_pause,
        )
        why = o.detail or "the chat page shows no composer"
        return task, Decision(Act.WAIT, f"{why}; tried again in {limits.rate_pause / 60:.0f} min")
    task = replace(task, loading_since=None, recoveries=task.recoveries + 1)
    return task, Decision(Act.RELOAD, o.detail or "the chat page shows no composer")


def _idle(task: Task, o: Observation, now: float, limits: Limits) -> tuple[Task, Decision]:
    new = bool(o.answer_id) and o.answer_id != task.answer_at_send
    if new and not o.blank:  # S5.4
        if task.idle_since is None:
            return replace(task, idle_since=now, generating_since=None), Decision(Act.WAIT, "quiet")
        if now - task.idle_since >= limits.quiet:
            task = replace(task, recoveries=0)
            return task, Decision(Act.COMPLETE, "answer complete", answer=o.last_answer)
        return task, Decision(Act.WAIT, "quiet")

    idle_since = task.idle_since if task.idle_since is not None else now
    task = replace(task, idle_since=idle_since, generating_since=None)
    begun = new or bool(o.begun and o.begun != task.begun_at_send)
    if begun:  # S5.5a: the message was received, whether `generating` was seen or not
        task = replace(task, seen_generating=True)
    grace = limits.send_grace * 2**task.recoveries  # S5.5: each used recovery doubles it
    if not task.seen_generating:  # S5.5
        if now - (task.sent_at or now) <= grace:
            return task, Decision(Act.WAIT, "waiting for the answer to start")
        if not task.resent:
            return task, Decision(Act.RESEND, "the message seems lost")
        return _recovery(task, o.can_retry, "the message was not answered twice", limits)
    if now - idle_since <= grace:
        return task, Decision(Act.WAIT, "answer ended without a new message")
    if begun and task.reloaded_at is None:  # S5.5a
        task = replace(task, reloaded_at=now, idle_since=None)
        return task, Decision(Act.RELOAD, "the answer is not on the page")
    return _recovery(task, o.can_retry, "the answer vanished", limits)


_CHECKS = r"\b(?:ci|checks?|smoke|workflows?|build|tests?)\b"
_WAITING = r"\b(?:pending|running|queued|in progress|waiting|not finished|not yet finished)\b"
_WAITS = re.compile(rf"{_CHECKS}[^.;]*{_WAITING}|{_WAITING}[^.;]*{_CHECKS}", re.IGNORECASE)
_LEFT = re.compile(
    r"\b(?:remaining|left|todo|to do|still (?:to|need)|missing|not (?:yet )?implemented)\b",
    re.IGNORECASE,
)


def waits_for_checks(summary: str) -> bool:
    """S5.12b: a working summary that only waits for the pull request's checks."""
    return bool(_WAITS.search(summary)) and not _LEFT.search(_WAITS.sub("", summary))


def after_answer(task: Task, answer: str, limits: Limits, now: float) -> tuple[Task, Decision]:
    """S5.12: what the report at the end of a complete answer means."""
    report = parse_report(answer, task.repo, also=(task.head_repo,))
    asks = report is not None and report.status is ReportStatus.NEEDS_INPUT
    if task.patch and "diff --git " in answer and not asks:
        # S3.8: a patch is delivered whatever the line says ("stuck: I cannot push", seen with
        # claude.ai 2026-12-20, which took the guides' push rule for its own).
        summary = report.summary if report is not None and report.summary else "patch"
        return replace(task, nudges=0), Decision(Act.DELIVER, summary)
    if report is not None:
        match report.status:
            case ReportStatus.PR_OPENED | ReportStatus.PR_UPDATED if report.pr:
                task = replace(task, pr=report.pr, nudges=0)
                return task, Decision(Act.REVIEW, f"{report.status.value}: {report.pr}")
            case ReportStatus.PATCH if task.patch:
                return replace(task, nudges=0), Decision(Act.DELIVER, report.summary or "patch")
            case ReportStatus.NEEDS_INPUT:
                q = report.question or "the chat asks for input without saying what"
                return replace(task, question=q, nudges=0), Decision(Act.ASK, q)
            case ReportStatus.FAILED:
                # A draft left behind stays visible on the failed task.
                task = replace(task, pr=report.pr or task.pr, explanation=report.reason)
                return task, Decision(Act.FAIL, report.reason or "the chat reports a failure")
    if report is not None and report.status is ReportStatus.WORKING and report.pr:
        task = replace(task, pr=report.pr)  # remembered for S5.12a
        if waits_for_checks(report.summary or ""):  # S5.12b
            return replace(task, nudges=0), Decision(Act.REVIEW, f"checks running: {report.pr}")
    if task.nudges >= limits.max_nudges:
        if task.pr:
            # S5.12a: a draft that will not get further is reviewed as it stands.
            why = report.summary if report is not None and report.summary else ""
            note = f"stopped short: {why or 'the chat kept reporting working'}"
            task = replace(task, nudges=0, notes=(*task.notes, note))
            return task, Decision(Act.REVIEW, f"working, reviewed as it stands: {task.pr}")
        q = f"the chat stopped without a result after {task.nudges} nudges"
        return replace(task, question=q), Decision(Act.ASK, q)
    return replace(task, nudges=task.nudges + 1), Decision(Act.NUDGE, "no result yet")
