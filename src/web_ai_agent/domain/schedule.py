"""When queued tasks may start (SPEC §9 U5b): a daily window and the weekdays it runs on."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _minutes(hhmm: str) -> int:
    m = _TIME.match(hhmm)
    if not m:
        raise ValueError(f"not a time HH:MM: {hhmm}")
    return int(m.group(1)) * 60 + int(m.group(2))


@dataclass(frozen=True)
class Schedule:
    start: str = "00:00"
    end: str = "00:00"  # equal to start: all day
    days: frozenset[int] = field(default_factory=lambda: frozenset(range(7)))  # 0 = Monday

    def __post_init__(self) -> None:
        _minutes(self.start), _minutes(self.end)
        if not all(0 <= d <= 6 for d in self.days):
            raise ValueError(f"weekdays are 0 (Monday) to 6: {sorted(self.days)}")

    @property
    def always(self) -> bool:
        return self.start == self.end and self.days == frozenset(range(7))

    def allows(self, weekday: int, minute: int) -> bool:
        """Whether a queued task may start on `weekday` (0 = Monday) at `minute` of the day; a
        window across midnight belongs to the day it starts on."""
        start, end = _minutes(self.start), _minutes(self.end)
        if start == end:
            return weekday in self.days
        if start < end:
            return weekday in self.days and start <= minute < end
        if minute >= start:
            return weekday in self.days
        return minute < end and (weekday - 1) % 7 in self.days

    def describe(self) -> str:
        if self.always:
            return "always"
        hours = "all day" if self.start == self.end else f"{self.start}-{self.end}"
        return f"{hours} {_days(self.days)}"

    def to_dict(self) -> dict[str, Any]:
        return {"start": self.start, "end": self.end, "days": sorted(self.days)}

    @staticmethod
    def from_dict(data: dict[str, Any]) -> Schedule:
        return Schedule(
            start=str(data.get("start", "00:00")),
            end=str(data.get("end", "00:00")),
            days=frozenset(int(d) for d in data.get("days", range(7))),
        )


def _days(days: frozenset[int]) -> str:
    """Mon-Fri, Mon, Wed, Sat-Sun: runs of following days joined by a dash."""
    if not days:
        return "on no day"
    runs: list[list[int]] = []
    for d in sorted(days):
        if runs and d == runs[-1][-1] + 1:
            runs[-1].append(d)
        else:
            runs.append([d])
    return ", ".join(
        DAY_NAMES[r[0]] if len(r) == 1 else f"{DAY_NAMES[r[0]]}-{DAY_NAMES[r[-1]]}" for r in runs
    )
