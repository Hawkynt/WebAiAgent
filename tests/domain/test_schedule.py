"""SPEC §9 U5b — when queued tasks may start."""

import pytest

from web_ai_agent.domain.schedule import Schedule

MON, TUE, FRI, SAT, SUN = 0, 1, 4, 5, 6
NIGHTS = Schedule(start="22:00", end="06:00", days=frozenset(range(5)))  # Mon-Fri nights


def at(day: int, hh: int, mm: int = 0) -> tuple[int, int]:
    return day, hh * 60 + mm


def test_the_default_is_always() -> None:
    assert Schedule().always
    assert all(Schedule().allows(d, m) for d in range(7) for m in (0, 600, 1439))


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
def test_a_window_across_midnight_belongs_to_the_day_it_starts_U5b(
    when: tuple[int, int], ok: bool
) -> None:
    assert NIGHTS.allows(*when) is ok


def test_a_window_within_a_day() -> None:
    office = Schedule(start="09:00", end="17:00", days=frozenset({MON}))
    assert office.allows(*at(MON, 9)) and not office.allows(*at(MON, 17))
    assert not office.allows(*at(TUE, 10))


def test_from_equal_to_is_all_day_on_the_checked_days() -> None:
    weekdays = Schedule(start="00:00", end="00:00", days=frozenset(range(5)))
    assert weekdays.allows(*at(FRI, 23, 59)) and not weekdays.allows(*at(SUN, 12))


def test_a_schedule_survives_its_dict_and_refuses_nonsense() -> None:
    assert Schedule.from_dict(NIGHTS.to_dict()) == NIGHTS
    with pytest.raises(ValueError):
        Schedule.from_dict({"start": "25:00", "end": "06:00", "days": [0]})
    with pytest.raises(ValueError):
        Schedule.from_dict({"start": "22:00", "end": "06:00", "days": [7]})


def test_it_describes_itself() -> None:
    assert NIGHTS.describe() == "22:00-06:00 Mon-Fri"
    assert Schedule().describe() == "always"
