"""The report a provider ends every answer with (SPEC §4.3)."""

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


class ReportStatus(StrEnum):
    PR_OPENED = "pr-opened"
    PR_UPDATED = "pr-updated"
    NEEDS_INPUT = "needs-input"
    WORKING = "working"
    FAILED = "failed"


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


def _last_body(text: str) -> str | None:
    """What lies between the last pair of markers, wherever they are in the text (S4.1)."""
    end = text.rfind(END)
    if end < 0:
        return None
    begin = end
    while True:
        begin = text.rfind(BEGIN, 0, begin)
        if begin < 0:
            return None
        if text[max(0, begin - 4) : begin] != "END-":
            return text[begin + len(BEGIN) : end]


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


def parse_report(text: str, repo: str, also: tuple[str, ...] = ()) -> Report | None:
    """The answer's last report (S4.1), else a lone pull request URL of the task's repository
    (S4.2), else None."""
    body = _last_body(text)
    if body is not None:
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
    repos = {r.lower() for r in (repo, *also)}
    urls = {normalize_pr(m.group(0)) for m in _PR_URL.finditer(text) if m.group(1).lower() in repos}
    if len(urls) == 1:
        return Report(status=ReportStatus.PR_OPENED, pr=urls.pop())
    return None
