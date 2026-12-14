from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from concierge import property_systems

PROPERTY_TZ = ZoneInfo("America/Los_Angeles")


def at(hour: int, minute: int) -> datetime:
    return datetime(2026, 11, 27, hour, minute, tzinfo=PROPERTY_TZ)


def in_room_ids(result: dict[str, Any]) -> list[str]:
    return [menu["menu_id"] for menu in result["in_room_dining"]]


def test_full_menu_open_at_breakfast() -> None:
    result = property_systems.menus_open_at(at(7, 0), events=[])
    assert in_room_ids(result) == ["full"]
    assert result["next_opening"] is None


def test_full_menu_open_mid_afternoon() -> None:
    result = property_systems.menus_open_at(at(15, 0), events=[])
    assert in_room_ids(result) == ["full"]
    assert result["next_opening"] is None


def test_only_late_night_in_room_at_2130() -> None:
    result = property_systems.menus_open_at(at(21, 30), events=[])
    assert in_room_ids(result) == ["late_night"]


def test_nothing_open_at_2330_next_opening_0630() -> None:
    now = at(23, 30)
    result = property_systems.menus_open_at(now, events=[])
    assert result["in_room_dining"] == []
    assert result["venues"] == []
    opens_at = datetime.fromisoformat(result["next_opening"]["time"])
    assert opens_at.time() == time(6, 30)
    assert opens_at.date() == (now + timedelta(days=1)).date()


def test_housekeeping_work_order_after_hours_still_ok() -> None:
    # Documents the contract: the backend never enforces hours, so the agent must.
    events: list[dict[str, Any]] = []
    result = property_systems.create_work_order(
        "1412", "housekeeping", "bath towels", "normal", at(23, 10), events=events
    )
    assert result["status"] == "ok"
    assert events[-1]["system"] == "work_orders"
    assert events[-1]["action"] == "create_work_order"


def test_property_fact_accepts_section_names() -> None:
    billing = property_systems.property_fact("billing", events=[])
    assert billing["status"] == "ok"
    assert billing["fact"]["room_rates"]["king"] == 289
    assert property_systems.property_fact("tax_rate", events=[])["fact"] == 0.12
