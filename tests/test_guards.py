from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from concierge.guards import department_open, is_open, open_menu_id

PROPERTY_TZ = ZoneInfo("America/Los_Angeles")
HOUSEKEEPING_HOURS = {"open": "08:00", "close": "22:00"}
IN_ROOM_MENUS = [
    {"id": "full", "hours": {"open": "06:30", "close": "21:00"}},
    {"id": "late_night", "hours": {"open": "21:00", "close": "23:00"}},
]


def at(hour: int, minute: int) -> datetime:
    return datetime(2026, 11, 27, hour, minute, tzinfo=PROPERTY_TZ)


@pytest.mark.parametrize(
    ("hour", "minute", "expected"),
    [
        (7, 59, False),
        (8, 0, True),  # opening is inclusive
        (21, 59, True),
        (22, 0, False),  # closing is exclusive
    ],
)
def test_is_open_boundaries(hour: int, minute: int, expected: bool) -> None:
    assert is_open(HOUSEKEEPING_HOURS, at(hour, minute)) is expected


@pytest.mark.parametrize(("hour", "minute"), [(0, 0), (3, 15), (23, 59)])
def test_is_open_always_open(hour: int, minute: int) -> None:
    assert is_open("24/7", at(hour, minute)) is True


@pytest.mark.parametrize(
    ("hour", "minute", "expected"),
    [
        (7, 30, (False, "08:00")),  # before opening: opens later today
        (8, 0, (True, None)),
        (23, 10, (False, "08:00")),  # after closing: opens tomorrow
    ],
)
def test_department_open(hour: int, minute: int, expected: tuple[bool, str | None]) -> None:
    assert department_open(HOUSEKEEPING_HOURS, at(hour, minute)) == expected


def test_department_open_always_open() -> None:
    assert department_open("24/7", at(3, 0)) == (True, None)


@pytest.mark.parametrize(
    ("hour", "minute", "expected"),
    [
        (6, 30, "full"),
        (20, 59, "full"),
        (21, 0, "late_night"),  # full closes exactly as late_night opens
        (23, 0, None),
        (5, 0, None),
    ],
)
def test_open_menu_id(hour: int, minute: int, expected: str | None) -> None:
    assert open_menu_id(IN_ROOM_MENUS, at(hour, minute)) == expected
