"""Which labelled issues a watch turns into tasks (SPEC S3.7). Pure."""

from __future__ import annotations

from collections.abc import Iterable

from .task import Task


def fresh(
    repo: str, issues: Iterable[tuple[int, str]], tasks: Iterable[Task]
) -> list[tuple[int, str]]:
    """The issues of `repo` that have no task yet, in any state (a failed one is the owner's)."""
    taken = {t.issue for t in tasks if t.repo == repo and t.issue is not None}
    return [(n, title) for n, title in issues if n not in taken]
