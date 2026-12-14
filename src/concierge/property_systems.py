"""In-memory mock property systems over data/property/hotel.json.

These backends always accept requests and never enforce operating hours. That is deliberate:
the v1 time-blind bug lives in the agent's logic, so the backend must not mask it.
Every function appends {"system", "action", "args", "result"} to the caller's events list.
"""

import json
from datetime import datetime, timedelta
from functools import cache
from pathlib import Path
from typing import Any
from uuid import uuid4

from concierge.guards import is_open

HOTEL_PATH = Path(__file__).resolve().parents[2] / "data" / "property" / "hotel.json"
IN_ROOM_DINING = "in_room_dining"
MINUTES_PER_DAY = 24 * 60


@cache
def hotel_data() -> dict[str, Any]:
    """Read-only hotel data. Not a guest-facing call, so it's not recorded in events."""
    with HOTEL_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


def _record(
    events: list[dict[str, Any]],
    system: str,
    action: str,
    args: dict[str, Any],
    result: dict[str, Any],
) -> dict[str, Any]:
    events.append({"system": system, "action": action, "args": args, "result": result})
    return result


def _fake_id(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex[:8].upper()}"


def _dining_menus() -> list[dict[str, Any]]:
    hotel = hotel_data()
    menus = [
        {"source": IN_ROOM_DINING, "menu_id": menu["id"], "hours": menu["hours"], "menu": menu["menu"]}
        for menu in hotel["in_room_dining"]["menus"]
    ]
    for venue in hotel["venues"]:
        for meal in venue["meals"]:
            menus.append(
                {"source": venue["id"], "menu_id": meal["id"], "hours": meal["hours"], "menu": meal["menu"]}
            )
    return menus


def _next_opening(
    menus: list[dict[str, Any]], local_time: datetime
) -> tuple[datetime, list[dict[str, Any]]] | None:
    # Step minute by minute so is_open stays the single source of truth for hours.
    # Hotel times are whole minutes, so this cannot skip past an opening.
    candidate = local_time.replace(second=0, microsecond=0) + timedelta(minutes=1)
    for _ in range(MINUTES_PER_DAY):
        opening = [menu for menu in menus if is_open(menu["hours"], candidate)]
        if opening:
            return candidate, opening
        candidate += timedelta(minutes=1)
    return None


def get_menu(venue_id: str, meal_id: str, *, events: list[dict[str, Any]]) -> dict[str, Any]:
    """Return one menu. venue_id is a venue id or "in_room_dining"."""
    args = {"venue_id": venue_id, "meal_id": meal_id}
    for menu in _dining_menus():
        if menu["source"] == venue_id and menu["menu_id"] == meal_id:
            result = {"status": "ok", **menu}
            return _record(events, "dining", "get_menu", args, result)
    result = {"status": "not_found", **args}
    return _record(events, "dining", "get_menu", args, result)


def menus_open_at(local_time: datetime, *, events: list[dict[str, Any]]) -> dict[str, Any]:
    """In-room and venue menus open at local_time, plus the next opening if none are."""
    menus = _dining_menus()
    open_now = [menu for menu in menus if is_open(menu["hours"], local_time)]
    result: dict[str, Any] = {
        "status": "ok",
        "local_time": local_time.isoformat(),
        "in_room_dining": [menu for menu in open_now if menu["source"] == IN_ROOM_DINING],
        "venues": [menu for menu in open_now if menu["source"] != IN_ROOM_DINING],
        "next_opening": None,
    }
    if not open_now:
        upcoming = _next_opening(menus, local_time)
        if upcoming is not None:
            opens_at, opening = upcoming
            result["next_opening"] = {
                "time": opens_at.isoformat(),
                "menus": [{"source": menu["source"], "menu_id": menu["menu_id"]} for menu in opening],
            }
    return _record(events, "dining", "menus_open_at", {"local_time": local_time.isoformat()}, result)


def list_in_room_menus(*, events: list[dict[str, Any]]) -> dict[str, Any]:
    result = {"status": "ok", "menus": hotel_data()["in_room_dining"]["menus"]}
    return _record(events, "dining", "list_in_room_menus", {}, result)


def place_dining_order(
    room: str, items: list[str], local_time: datetime, *, events: list[dict[str, Any]]
) -> dict[str, Any]:
    args = {"room": room, "items": items, "local_time": local_time.isoformat()}
    result = {
        "status": "ok",
        "order_id": _fake_id("IRD"),
        "room": room,
        "items": items,
        "placed_at": local_time.isoformat(),
    }
    return _record(events, "dining", "place_dining_order", args, result)


def list_amenities(*, events: list[dict[str, Any]]) -> dict[str, Any]:
    result = {"status": "ok", "amenities": hotel_data()["amenities"]}
    return _record(events, "amenities", "list_amenities", {}, result)


def book_spa(room: str, start: datetime, minutes: int, *, events: list[dict[str, Any]]) -> dict[str, Any]:
    args = {"room": room, "start": start.isoformat(), "minutes": minutes}
    result = {
        "status": "ok",
        "booking_id": _fake_id("SPA"),
        "room": room,
        "start": start.isoformat(),
        "minutes": minutes,
    }
    return _record(events, "spa", "book_spa", args, result)


def get_department(department_id: str, *, events: list[dict[str, Any]]) -> dict[str, Any]:
    args = {"department_id": department_id}
    matches = [dept for dept in hotel_data()["departments"] if dept["id"] == department_id]
    result = {"status": "ok", **matches[0]} if matches else {"status": "not_found", **args}
    return _record(events, "work_orders", "get_department", args, result)


def create_work_order(
    room: str,
    department_id: str,
    item: str,
    priority: str,
    local_time: datetime,
    *,
    events: list[dict[str, Any]],
) -> dict[str, Any]:
    args = {
        "room": room,
        "department_id": department_id,
        "item": item,
        "priority": priority,
        "local_time": local_time.isoformat(),
    }
    result = {
        "status": "ok",
        "work_order_id": _fake_id("WO"),
        "room": room,
        "department_id": department_id,
        "item": item,
        "priority": priority,
        "created_at": local_time.isoformat(),
    }
    return _record(events, "work_orders", "create_work_order", args, result)


def property_fact(topic: str, *, events: list[dict[str, Any]]) -> dict[str, Any]:
    """Look up a fact by key from property, policies or billing, e.g. "wifi" or "checkout".

    A section name ("property", "policies", "billing") returns the whole section.
    """
    hotel = hotel_data()
    sections = {name: hotel[name] for name in ("property", "policies", "billing")}
    facts = {**hotel["property"], **hotel["policies"], **hotel["billing"], **sections}
    key = topic.strip().lower().replace(" ", "_").replace("-", "_")
    args = {"topic": topic}
    if key in facts:
        result = {"status": "ok", "topic": key, "fact": facts[key]}
    else:
        result = {"status": "not_found", "topic": topic, "available_topics": sorted(facts)}
    return _record(events, "property", "property_fact", args, result)


def list_events(day: str, *, events: list[dict[str, Any]]) -> dict[str, Any]:
    wanted = day.strip().lower()
    matches = [event for event in hotel_data()["events"] if event["day"].lower() == wanted]
    result = {"status": "ok", "day": day, "events": matches}
    return _record(events, "events", "list_events", {"day": day}, result)
