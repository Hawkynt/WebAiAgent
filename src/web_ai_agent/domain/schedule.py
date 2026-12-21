"""When queued tasks may start (SPEC §9 U5b): a week of half-hour blocks, green or red."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
BLOCKS = 48  # half hours a day
_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_DAY = re.compile(r"^[01]{48}$")
_GREEN = "1" * BLOCKS


def _minutes(hhmm: str) -> int:
    m = _TIME.match(hhmm)
    if not m:
        raise ValueError(f"not a time HH:MM: {hhmm}")
    return int(m.group(1)) * 60 + int(m.group(2))


@dataclass(frozen=True)
class Schedule:
    """Seven strings, Monday first, of 48 blocks each: `1` green (may start), `0` red."""

    week: tuple[str, ...] = (_GREEN,) * 7

    def __post_init__(self) -> None:
        if len(self.week) != 7 or not all(_DAY.match(d) for d in self.week):
            raise ValueError("a week is 7 days of 48 blocks, each 1 or 0")

    @property
    def always(self) -> bool:
        return all(d == _GREEN for d in self.week)

    def allows(self, weekday: int, minute: int) -> bool:
        """Whether a queued task may start on `weekday` (0 = Monday) at `minute` of the day."""
        return self.week[weekday][minute // 30] == "1"

    def with_block(self, weekday: int, block: int, green: bool) -> Schedule:
        day = self.week[weekday]
        days = list(self.week)
        days[weekday] = day[:block] + ("1" if green else "0") + day[block + 1 :]
        return Schedule(tuple(days))

    @staticmethod
    def window(start: str, end: str, days: Iterable[int]) -> Schedule:
        """The blocks an older daily window covered; a window across midnight belongs to the day it
        starts on, from = to is all day, times are rounded down to the half hour."""
        a, b = _minutes(start) // 30, _minutes(end) // 30
        chosen = set(days)
        if not all(0 <= d <= 6 for d in chosen):
            raise ValueError(f"weekdays are 0 (Monday) to 6: {sorted(chosen)}")
        grid = [["0"] * BLOCKS for _ in range(7)]
        for d in chosen:
            if a == b:
                grid[d] = ["1"] * BLOCKS
            elif a < b:
                grid[d][a:b] = ["1"] * (b - a)
            else:
                grid[d][a:] = ["1"] * (BLOCKS - a)
                nxt = (d + 1) % 7
                grid[nxt][:b] = ["1"] * b
        return Schedule(tuple("".join(g) for g in grid))

    def describe(self) -> str:
        if self.always:
            return "always"
        if all(d == "0" * BLOCKS for d in self.week):
            return "never"
        groups: list[tuple[list[int], str]] = []
        for i, day in enumerate(self.week):
            if "1" not in day:
                continue
            if groups and groups[-1][1] == day and groups[-1][0][-1] == i - 1:
                groups[-1][0].append(i)
            else:
                groups.append(([i], day))
        return " · ".join(f"{_days(ds)} {_spans(day)}" for ds, day in groups)

    def to_dict(self) -> dict[str, Any]:
        return {"week": list(self.week)}

    @staticmethod
    def from_dict(data: dict[str, Any]) -> Schedule:
        if "week" in data:
            return Schedule(tuple(str(d) for d in data["week"]))
        if "start" in data or "days" in data:
            return Schedule.window(
                str(data.get("start", "00:00")),
                str(data.get("end", "00:00")),
                (int(d) for d in data.get("days", range(7))),
            )
        return Schedule()


def _time(block: int) -> str:
    return f"{block // 2:02d}:{30 * (block % 2):02d}"


def _spans(day: str) -> str:
    """00:00-06:00, 22:00-24:00: the green runs of one day."""
    out, k = [], 0
    while k < BLOCKS:
        if day[k] == "1":
            j = k
            while j < BLOCKS and day[j] == "1":
                j += 1
            out.append(f"{_time(k)}-{'24:00' if j == BLOCKS else _time(j)}")
            k = j
        else:
            k += 1
    return ", ".join(out)


def _days(days: list[int]) -> str:
    return DAY_NAMES[days[0]] if len(days) == 1 else f"{DAY_NAMES[days[0]]}-{DAY_NAMES[days[-1]]}"
