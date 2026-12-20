"""The report a provider ends every answer with: its status line (SPEC §4.3)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from enum import StrEnum

BEGIN = "WEBAIAGENT-REPORT"
END = "END-WEBAIAGENT-REPORT"

_PR_URL = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)", re.IGNORECASE)
_PR_SHORT = re.compile(r"^([\w.-]+/[\w.-]+)#(\d+)$")
_KEY = re.compile(r"^([A-Za-z][\w-]*)\s*:\s?(.*)$")
_STATUS_LINE = re.compile(
    r"\bstatus\s*:\s*(done|opened|updated|question|stuck|failed|blocked|working|patch)\b",
    re.IGNORECASE,
)
_PR_CHIP = re.compile(r"(?:\b(?:PR|pull request)\s*)?#(\d+)\b", re.IGNORECASE)
_SEPARATOR = re.compile("^[\\s:\\-\u2013\u2014]+|[\\s\\-\u2013\u2014]+$")


class ReportStatus(StrEnum):
    PR_OPENED = "pr-opened"
    PR_UPDATED = "pr-updated"
    NEEDS_INPUT = "needs-input"
    WORKING = "working"
    FAILED = "failed"
    PATCH = "patch"  # S3.8: the change is in the answer, for WebAiAgent to deliver


@dataclass(frozen=True)
class Report:
    status: ReportStatus
    pr: str | None = None
    branch: str | None = None
    question: str | None = None
    reason: str | None = None
    summary: str | None = None
    extra: dict[str, str] = field(default_factory=dict)


def normalize_pr(value: str | None) -> str | None:
    """A pull request as its canonical URL; `owner/repo#n` is accepted too."""
    if not value:
        return None
    value = value.strip().strip("<>()[]")
    m = _PR_URL.search(value)
    if m:
        return f"https://github.com/{m.group(1)}/pull/{m.group(2)}"
    m = _PR_SHORT.match(value)
    if m:
        return f"https://github.com/{m.group(1)}/pull/{m.group(2)}"
    return None


def _fields(body: list[str]) -> dict[str, str]:
    fields: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in body:
        if current is not None and line[:1] in (" ", "\t") and line.strip():
            current.append(line.strip())
            continue
        m = _KEY.match(line.strip())
        if m:
            current = fields.setdefault(m.group(1).lower(), [])
            current.clear()
            if m.group(2).strip():
                current.append(m.group(2).strip())
        else:
            current = None
    return {k: "\n".join(v) for k, v in fields.items()}


def _last_body(text: str) -> tuple[str, int] | None:
    """What lies between the last pair of old-style markers, wherever they are in the text, and
    where the pair ends (S4.1)."""
    end = text.rfind(END)
    if end < 0:
        return None
    begin = end
    while True:
        begin = text.rfind(BEGIN, 0, begin)
        if begin < 0:
            return None
        if text[max(0, begin - 4) : begin] != "END-":
            return text[begin + len(BEGIN) : end], end


def _json_fields(body: str) -> dict[str, str] | None:
    """The body's JSON object, keys lowercased; None when the body is not JSON at all (no `{`),
    {} when it is broken JSON."""
    start, stop = body.find("{"), body.rfind("}")
    if start < 0:
        return None
    try:
        data = json.loads(body[start : stop + 1])
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k).lower(): "" if v is None else str(v) for k, v in data.items()}


_WORDS = {
    "done": ReportStatus.PR_OPENED,
    "opened": ReportStatus.PR_OPENED,
    "updated": ReportStatus.PR_UPDATED,
    "question": ReportStatus.NEEDS_INPUT,
    "stuck": ReportStatus.FAILED,
    "failed": ReportStatus.FAILED,
    "blocked": ReportStatus.FAILED,
    "working": ReportStatus.WORKING,
    "patch": ReportStatus.PATCH,
}


def _lone_pr(text: str, repos: set[str]) -> str | None:
    urls = {normalize_pr(m.group(0)) for m in _PR_URL.finditer(text) if m.group(1).lower() in repos}
    return urls.pop() if len(urls) == 1 else None


def _status_line(text: str, at: int, word: str, repo: str, repos: set[str]) -> Report:
    """The status line whose word ends at `at`: its value runs to the end of the answer."""
    status = _WORDS[word.lower()]
    value = _SEPARATOR.sub("", text[at:].strip())
    pr = None
    if status in (ReportStatus.PR_OPENED, ReportStatus.PR_UPDATED):
        m = _PR_URL.search(value) or _PR_CHIP.search(value)
        if m and m.re is _PR_URL:
            pr = normalize_pr(m.group(0))
        elif m:  # a link drawn as its number: the task's repository's pull request
            pr = f"https://github.com/{repo}/pull/{m.group(1)}"
        else:
            pr = _lone_pr(text, repos)
    else:  # S4.1: a working or stuck line may name the pull request it left behind
        m = _PR_URL.search(value)
        if m and m.group(1).lower() in repos:
            pr = normalize_pr(m.group(0))
        else:
            m = None
    if m:
        value = _SEPARATOR.sub("", value[: m.start()]) + " " + _SEPARATOR.sub("", value[m.end() :])
        value = value.strip()
    text_or_none = value or None
    match status:
        case ReportStatus.NEEDS_INPUT:
            return Report(status, question=text_or_none)
        case ReportStatus.FAILED:
            return Report(status, pr=pr, reason=text_or_none)
        case _:
            return Report(status, pr=pr, summary=text_or_none)


def parse_report(text: str, repo: str, also: tuple[str, ...] = ()) -> Report | None:
    """The answer's last status line or old-style report block, whichever comes later (S4.1),
    else a lone pull request URL of the task's repository (S4.2), else None."""
    repos = {r.lower() for r in (repo, *also)}
    found = _last_body(text)
    line = None
    for line in _STATUS_LINE.finditer(text):  # noqa: B007  the last one counts
        pass
    if line is not None and (found is None or line.start() > found[1]):
        return _status_line(text, line.end(), line.group(1), repo, repos)
    if found is not None:
        body = found[0]
        f = _json_fields(body)
        if f is None:
            f = _fields(body.splitlines())
        try:
            status = ReportStatus(f.get("status", "").strip().lower())
        except ValueError:
            return None  # S4.3
        known = {"status", "pr", "branch", "question", "reason", "summary"}
        return Report(
            status=status,
            pr=normalize_pr(f.get("pr")),
            branch=f.get("branch") or None,
            question=f.get("question") or None,
            reason=f.get("reason") or None,
            summary=f.get("summary") or None,
            extra={k: v for k, v in f.items() if k not in known},
        )
    if line is None:
        pr = _lone_pr(text, repos)
        if pr:
            return Report(status=ReportStatus.PR_OPENED, pr=pr)
    return None
