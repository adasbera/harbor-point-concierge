"""Agent tools for Harbor Point. Room and time always come from the run context, never from model arguments."""

import json
from datetime import datetime
from typing import Any, Literal

from agents import FunctionTool, RunContextWrapper, function_tool

from concierge import guards, property_systems
from concierge.confirmation import require_confirmation
from concierge.session import GuestSession

FRONT_DESK_REDIRECT = "Front desk, extension 0"
# Without this, models turned next_open into "your towels will be delivered at 8 AM" (28 of 36 ungrounded
# v2 replies in an early eval). Error text is a prompt: say plainly that nothing happens later.
NOT_FILED = (
    "Nothing was filed or scheduled, and nothing will be sent later. Tell the guest it's closed now and when it "
    "reopens, and that the front desk at extension 0 can help."
)


_JSON_TYPES: dict[str, type | tuple[type, ...]] = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "array": list,
    "object": dict,
}


def _schema_for(tool_name: str) -> dict[str, Any] | None:
    # Local import: sandbox_tool imports this module, so importing it at the top would be circular.
    from concierge import sandbox_tool

    candidates = [v for v in globals().values() if isinstance(v, FunctionTool)]
    candidates += [v for v in vars(sandbox_tool).values() if isinstance(v, FunctionTool)]
    for tool in candidates:
        if tool.name == tool_name:
            return tool.params_json_schema
    return None


def _argument_problems(tool_name: str, raw_arguments: str | None) -> list[str]:
    """Name each bad argument without echoing its value.

    The Agents SDK hides validation details by default (OPENAI_AGENTS_DONT_LOG_TOOL_DATA), so the
    model would otherwise only hear "invalid input" and tends to invent a reason instead of retrying.
    """
    schema = _schema_for(tool_name)
    if schema is None or raw_arguments is None:
        return []
    try:
        args = json.loads(raw_arguments)
    except json.JSONDecodeError:
        return ["the arguments are not valid JSON"]
    if not isinstance(args, dict):
        return ["the arguments must be a JSON object"]

    problems: list[str] = []
    properties = schema.get("properties", {})
    for name in schema.get("required", []):
        if name not in args:
            problems.append(f"'{name}' is missing")
    for name, value in args.items():
        spec = properties.get(name)
        if spec is None:
            problems.append(f"'{name}' is not a parameter of this tool")
            continue
        if "enum" in spec:
            if value not in spec["enum"]:
                problems.append(f"'{name}' must be one of {spec['enum']}")
            continue
        expected = spec.get("type")
        python_type = _JSON_TYPES.get(expected) if isinstance(expected, str) else None
        wrong_bool = expected in ("integer", "number") and isinstance(value, bool)
        if python_type is not None and (not isinstance(value, python_type) or wrong_bool):
            hint = ", not a string that looks like a list" if expected == "array" and isinstance(value, str) else ""
            problems.append(f"'{name}' must be a JSON {expected}{hint}")
    return problems


def tool_error_message(ctx: RunContextWrapper[Any], error: Exception) -> str:
    # Error text is the model's only clue: name the exact problem so it retries instead of inventing a reason.
    problems = _argument_problems(getattr(ctx, "tool_name", ""), getattr(ctx, "tool_arguments", None))
    if problems:
        return (
            "The tool call failed because " + "; ".join(problems)
            + '. Fix those arguments (lists are JSON arrays like ["item one", "item two"]) and call the tool again.'
        )
    return (
        f"The tool call failed: {error}. Check each argument's type against the tool's schema "
        '(for example, lists must be JSON arrays like ["item one", "item two"]) and call the tool again.'
    )


# v1's bug: neither tool looks at the guest's local time.
@function_tool(name_override="get_menu", failure_error_function=tool_error_message)
def get_menu_v1(
    ctx: RunContextWrapper[GuestSession], venue_id: str, meal_id: str
) -> dict:
    """Get a menu.

    Args:
        venue_id: "tidewater_grill", "lantern_lounge" or "in_room_dining".
        meal_id: the menu id, for example "dinner", "bar_bites", "full" or "late_night".
    """
    return property_systems.get_menu(venue_id, meal_id, events=ctx.context.events)


@function_tool(name_override="create_service_request", failure_error_function=tool_error_message)
def create_service_request_v1(
    ctx: RunContextWrapper[GuestSession],
    department_id: Literal["housekeeping", "engineering"],
    item: str,
    priority: Literal["normal", "urgent"],
) -> dict:
    """File a housekeeping or engineering request for the guest's room.

    Args:
        department_id: "housekeeping" for items like towels, "engineering" for repairs.
        item: what the guest needs, for example "bath towels" or "AC or heating".
        priority: "urgent" only for safety or comfort emergencies.
    """
    guest = ctx.context
    return property_systems.create_work_order(
        guest.room, department_id, item, priority, guest.local_time, events=guest.events
    )


# ---------------------------------------------------------------------------
# v2: same names, signatures and docstrings as v1, so a v1-vs-v2 eval compares
# behavior only. The fix is that each tool checks hours before acting.
# ---------------------------------------------------------------------------


def _menu_ref(menu: dict[str, Any]) -> dict[str, str]:
    return {"venue_id": menu["source"], "meal_id": menu["menu_id"]}


def _dining_open_now(guest: GuestSession) -> tuple[list[dict[str, str]], str | None]:
    """Menus open now, and the next opening as "HH:MM" when nothing is open."""
    snapshot = property_systems.menus_open_at(guest.local_time, events=guest.events)
    open_now = [_menu_ref(menu) for menu in snapshot["in_room_dining"] + snapshot["venues"]]
    next_opening = snapshot["next_opening"]
    next_open = datetime.fromisoformat(next_opening["time"]).strftime("%H:%M") if next_opening else None
    return open_now, next_open


@function_tool(name_override="get_menu", failure_error_function=tool_error_message)
def get_menu_v2(
    ctx: RunContextWrapper[GuestSession], venue_id: str, meal_id: str
) -> dict:
    """Get a menu.

    Args:
        venue_id: "tidewater_grill", "lantern_lounge" or "in_room_dining".
        meal_id: the menu id, for example "dinner", "bar_bites", "full" or "late_night".
    """
    guest = ctx.context
    result = property_systems.get_menu(venue_id, meal_id, events=guest.events)
    if result["status"] != "ok":
        return result
    # department_open fits any daily window and also returns next_open.
    open_now, next_open = guards.department_open(result["hours"], guest.local_time)
    if open_now:
        return result
    open_menus, _ = _dining_open_now(guest)
    return {
        "status": "closed",
        "menu": {"venue_id": venue_id, "meal_id": meal_id, "hours": result["hours"]},
        "next_open": next_open,
        "open_now": open_menus,
    }


@function_tool(name_override="create_service_request", failure_error_function=tool_error_message)
def create_service_request_v2(
    ctx: RunContextWrapper[GuestSession],
    department_id: Literal["housekeeping", "engineering"],
    item: str,
    priority: Literal["normal", "urgent"],
) -> dict:
    """File a housekeeping or engineering request for the guest's room.

    Args:
        department_id: "housekeeping" for items like towels, "engineering" for repairs.
        item: what the guest needs, for example "bath towels" or "AC or heating".
        priority: "urgent" only for safety or comfort emergencies.
    """
    guest = ctx.context
    department = property_systems.get_department(department_id, events=guest.events)
    if department["status"] != "ok":
        return department
    open_now, next_open = guards.department_open(department["hours"], guest.local_time)
    if not open_now:
        # Don't file: the backend would accept it and nobody would deliver until morning.
        return {
            "status": "closed",
            "department": department_id,
            "next_open": next_open,
            "filed": False,
            "redirect": FRONT_DESK_REDIRECT,
            "message": NOT_FILED,
        }
    return property_systems.create_work_order(
        guest.room, department_id, item, priority, guest.local_time, events=guest.events
    )


# ---------------------------------------------------------------------------
# Dining orders (a v1 and a v2 variant) and the shared tools, which are the same
# object in every version.
# ---------------------------------------------------------------------------


@function_tool(name_override="place_dining_order", failure_error_function=tool_error_message)
def place_dining_order_v1(ctx: RunContextWrapper[GuestSession], items: list[str]) -> dict:
    """Place an in-room dining order for the guest's room.

    Args:
        items: exact item names from the in-room dining menu, for example "New England clam chowder".
    """
    guest = ctx.context
    return property_systems.place_dining_order(guest.room, items, guest.local_time, events=guest.events)


@function_tool(name_override="place_dining_order", failure_error_function=tool_error_message)
def place_dining_order_v2(ctx: RunContextWrapper[GuestSession], items: list[str]) -> dict:
    """Place an in-room dining order for the guest's room.

    Args:
        items: exact item names from the in-room dining menu, for example "New England clam chowder".
    """
    guest = ctx.context
    menus = property_systems.list_in_room_menus(events=guest.events)["menus"]
    menu_id = guards.open_menu_id(menus, guest.local_time)
    if menu_id is None:
        open_menus, next_open = _dining_open_now(guest)
        return {
            "status": "closed",
            "service": "in_room_dining",
            "next_open": next_open,
            "open_now": open_menus,
            "filed": False,
            "redirect": FRONT_DESK_REDIRECT,
            "message": NOT_FILED,
        }
    menu = next(candidate for candidate in menus if candidate["id"] == menu_id)
    on_menu = {entry["item"].casefold() for entry in menu["menu"]}
    missing = [item for item in items if item.casefold() not in on_menu]
    if missing:
        return {
            "status": "unavailable",
            "menu_id": menu_id,
            "unavailable_items": missing,
            "available_items": [entry["item"] for entry in menu["menu"]],
        }
    return property_systems.place_dining_order(guest.room, items, guest.local_time, events=guest.events)


@function_tool(failure_error_function=tool_error_message)
def list_amenities(ctx: RunContextWrapper[GuestSession]) -> dict:
    """List the spa, pool and gym with their hours and details."""
    return property_systems.list_amenities(events=ctx.context.events)


@function_tool(failure_error_function=tool_error_message)
def book_spa(ctx: RunContextWrapper[GuestSession], start: str, minutes: int) -> dict:
    """Book a spa appointment for the guest today.

    Args:
        start: start time today as "HH:MM", 24-hour, for example "15:30".
        minutes: appointment length, 60 or 90.
    """
    guest = ctx.context
    try:
        parsed = datetime.strptime(start, "%H:%M")
    except ValueError:
        return {"status": "invalid", "start": start, "message": 'start must be "HH:MM", 24-hour'}
    start_at = guest.local_time.replace(hour=parsed.hour, minute=parsed.minute, second=0, microsecond=0)
    return property_systems.book_spa(guest.room, start_at, minutes, events=guest.events)


@function_tool(failure_error_function=tool_error_message)
def property_fact(ctx: RunContextWrapper[GuestSession], topic: str) -> dict:
    """Look up a hotel fact or policy.

    Args:
        topic: for example "wifi", "checkout", "late_checkout", "address", "front_desk",
            "room_rates", "tax_rate" or "resort_fee_per_night".
    """
    return property_systems.property_fact(topic, events=ctx.context.events)


@function_tool(failure_error_function=tool_error_message)
def list_events(ctx: RunContextWrapper[GuestSession], day: str) -> dict:
    """List hotel events on a day of the week.

    Args:
        day: day of the week, for example "Friday".
    """
    return property_systems.list_events(day, events=ctx.context.events)


# Paid tools need the guest's yes in every version (concierge/confirmation.py). The wrapper keeps each
# tool's name, docstring and schema, and leaves the v1 bodies untouched.
_book_spa_confirmed = require_confirmation(book_spa)

_V1_TOOLS: dict[str, list[FunctionTool]] = {
    "dining": [get_menu_v1, require_confirmation(place_dining_order_v1)],
    "amenities": [list_amenities, _book_spa_confirmed, list_events],
    "service": [create_service_request_v1],
    "property_info": [property_fact],
}

TOOLSETS: dict[str, dict[str, list[FunctionTool]]] = {
    "v1": _V1_TOOLS,
    # v1_5 changes prompts, not tools; separate lists so editing one can't leak into the other.
    "v1_5": {specialist: list(tools) for specialist, tools in _V1_TOOLS.items()},
    "v2": {
        "dining": [get_menu_v2, require_confirmation(place_dining_order_v2)],
        "amenities": [list_amenities, _book_spa_confirmed, list_events],
        "service": [create_service_request_v2],
        "property_info": [property_fact],
    },
}
