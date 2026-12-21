"""SPEC §9 U5b — when queued tasks may start: a week of half-hour blocks."""

import pytest

from web_ai_agent.domain.schedule import Schedule

MON, TUE, FRI, SAT, SUN = 0, 1, 4, 5, 6
NIGHTS = Schedule.window("22:00", "06:00", range(5))  # Mon-Fri nights, the old way


def at(day: int, hh: int, mm: int = 0) -> tuple[int, int]:
    return day, hh * 60 + mm


def test_the_default_is_always() -> None:
    assert Schedule().always
    assert all(Schedule().allows(d, m) for d in range(7) for m in (0, 600, 1439))


def test_a_block_is_half_an_hour_U5b() -> None:
    s = Schedule().with_block(MON, 20, False)  # 10:00-10:30
    assert not s.allows(*at(MON, 10)) and not s.allows(*at(MON, 10, 29))
    assert s.allows(*at(MON, 9, 59)) and s.allows(*at(MON, 10, 30))
    assert s.allows(*at(TUE, 10))
    assert not s.always


@pytest.mark.parametrize(
    ("when", "ok"),
    [
        (at(MON, 23), True),
        (at(TUE, 3), True),  # Monday's night
        (at(SAT, 3), True),  # Friday's night
        (at(SAT, 23), False),
        (at(MON, 3), False),  # Sunday's night
        (at(TUE, 6), False),  # `to` itself is outside
        (at(MON, 22), True),
        (at(MON, 12), False),
    ],
)
def test_an_old_window_is_read_as_the_blocks_it_covered_U5b(
    when: tuple[int, int], ok: bool
) -> None:
    assert NIGHTS.allows(*when) is ok
    assert Schedule.from_dict({"start": "22:00", "end": "06:00", "days": [0, 1, 2, 3, 4]}) == NIGHTS


def test_old_times_are_rounded_down_to_the_half_hour() -> None:
    s = Schedule.window("09:10", "09:50", [MON])
    assert s.allows(*at(MON, 9)) and not s.allows(*at(MON, 9, 30))


def test_an_old_window_with_from_equal_to_is_all_day_on_its_days() -> None:
    weekdays = Schedule.window("00:00", "00:00", range(5))
    assert weekdays.allows(*at(FRI, 23, 59)) and not weekdays.allows(*at(SUN, 12))


def test_a_schedule_survives_its_dict_and_refuses_nonsense() -> None:
    assert NIGHTS.to_dict()["week"][TUE] == "1" * 12 + "0" * 32 + "1" * 4
    assert Schedule.from_dict(NIGHTS.to_dict()) == NIGHTS
    with pytest.raises(ValueError):
        Schedule.from_dict({"week": ["1" * 48] * 6})
    with pytest.raises(ValueError):
        Schedule.from_dict({"week": ["1" * 47 + "x"] * 7})
    with pytest.raises(ValueError):
        Schedule.from_dict({"start": "25:00", "end": "06:00", "days": [0]})


def test_it_names_the_green_times_U5b() -> None:
    assert Schedule().describe() == "always"
    assert Schedule.from_dict({"week": ["0" * 48] * 7}).describe() == "never"
    assert NIGHTS.describe() == (
        "Mon 22:00-24:00 · Tue-Fri 00:00-06:00, 22:00-24:00 · Sat 00:00-06:00"
    )
    sun = NIGHTS
    for k in range(44, 48):
        sun = sun.with_block(SUN, k, True)
    for k in range(12):
        sun = sun.with_block(MON, k, True)
    assert sun.describe() == "Mon-Fri 00:00-06:00, 22:00-24:00 · Sat 00:00-06:00 · Sun 22:00-24:00"
