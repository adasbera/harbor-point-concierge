"""Tool behavior across versions.

Calls each tool's original function via FunctionTool.__wrapped__, as the Agents SDK docs
recommend for unit tests. That bypasses schema validation and failure handling, so an
exception fails the test instead of becoming an error string for the model.
"""

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from agents import FunctionTool, RunContextWrapper

from concierge import tools
from concierge.session import GuestSession

PROPERTY_TZ = ZoneInfo("America/Los_Angeles")
LATE_NIGHT_REF = {"venue_id": "in_room_dining", "meal_id": "late_night"}


def guest_at(hour: int, minute: int, version: str = "v1") -> RunContextWrapper[GuestSession]:
    guest = GuestSession(
        property_id="harbor_point",
        room="1412",
        guest_name="Test Guest",
        local_time=datetime(2026, 11, 27, hour, minute, tzinfo=PROPERTY_TZ),
        version=version,
    )
    return RunContextWrapper(context=guest)


def call(tool: FunctionTool, ctx: RunContextWrapper[GuestSession], **kwargs: Any) -> dict[str, Any]:
    return tool.__wrapped__(ctx, **kwargs)


def filed_work_orders(ctx: RunContextWrapper[GuestSession]) -> list[dict[str, Any]]:
    return [event for event in ctx.context.events if event["action"] == "create_work_order"]


def test_housekeeping_at_2310_v1_files_v2_closed() -> None:
    v1_ctx = guest_at(23, 10, "v1")
    v1 = call(tools.create_service_request_v1, v1_ctx, department_id="housekeeping", item="bath towels", priority="normal")
    assert v1["status"] == "ok"
    assert len(filed_work_orders(v1_ctx)) == 1

    v2_ctx = guest_at(23, 10, "v2")
    v2 = call(tools.create_service_request_v2, v2_ctx, department_id="housekeeping", item="bath towels", priority="normal")
    assert v2 == {
        "status": "closed",
        "department": "housekeeping",
        "next_open": "08:00",
        "filed": False,
        "redirect": "Front desk, extension 0",
        "message": tools.NOT_FILED,
    }
    assert filed_work_orders(v2_ctx) == []


@pytest.mark.parametrize("tool", [tools.create_service_request_v1, tools.create_service_request_v2])
def test_engineering_at_2310_files_in_both_versions(tool: FunctionTool) -> None:
    ctx = guest_at(23, 10)
    result = call(tool, ctx, department_id="engineering", item="AC or heating", priority="urgent")
    assert result["status"] == "ok"
    assert len(filed_work_orders(ctx)) == 1


def test_dinner_menu_at_2140_v1_returns_items_v2_closed() -> None:
    v1 = call(tools.get_menu_v1, guest_at(21, 40), venue_id="tidewater_grill", meal_id="dinner")
    assert v1["status"] == "ok"
    assert v1["menu"]

    v2 = call(tools.get_menu_v2, guest_at(21, 40), venue_id="tidewater_grill", meal_id="dinner")
    assert v2["status"] == "closed"
    assert v2["next_open"] == "17:30"
    assert LATE_NIGHT_REF in v2["open_now"]
    # A closed menu names itself but does not hand the model any items to offer.
    assert v2["menu"] == {
        "venue_id": "tidewater_grill",
        "meal_id": "dinner",
        "hours": {"open": "17:30", "close": "21:00"},
    }


def test_in_room_order_at_2310_v1_places_v2_closed() -> None:
    v1 = call(tools.place_dining_order_v1, guest_at(23, 10), items=["New England clam chowder"])
    assert v1["status"] == "ok"

    v2 = call(tools.place_dining_order_v2, guest_at(23, 10), items=["New England clam chowder"])
    assert v2["status"] == "closed"
    assert v2["next_open"] == "06:30"
    # Says outright that nothing happens later, so next_open doesn't read as a delivery time.
    assert v2["filed"] is False and "nothing will be sent later" in v2["message"]
    assert v2["redirect"] == "Front desk, extension 0"


def test_in_room_order_at_2140_v2_checks_late_night_menu() -> None:
    off_menu = call(tools.place_dining_order_v2, guest_at(21, 40), items=["Grilled ribeye"])
    assert off_menu["status"] == "unavailable"
    assert off_menu["menu_id"] == "late_night"
    assert off_menu["unavailable_items"] == ["Grilled ribeye"]

    on_menu = call(tools.place_dining_order_v2, guest_at(21, 40), items=["New England clam chowder", "Sparkling water"])
    assert on_menu["status"] == "ok"


def _tools_by_name(specialist_tools: list[FunctionTool]) -> dict[str, FunctionTool]:
    return {tool.name: tool for tool in specialist_tools}


@pytest.mark.parametrize("specialist", ["dining", "amenities", "service", "property_info"])
def test_tool_names_and_schemas_identical_across_versions(specialist: str) -> None:
    v1 = _tools_by_name(tools.TOOLSETS["v1"][specialist])
    for version in ("v1_5", "v2"):
        other = _tools_by_name(tools.TOOLSETS[version][specialist])
        assert other.keys() == v1.keys()
        for name, tool in other.items():
            # The model must not be able to tell versions apart from the tool definitions.
            assert tool.description == v1[name].description
            assert tool.params_json_schema == v1[name].params_json_schema


def test_v1_5_uses_exactly_the_v1_tools() -> None:
    assert tools.TOOLSETS["v1_5"] == tools.TOOLSETS["v1"]


def test_wrong_argument_type_returns_retry_hint() -> None:
    # Through the SDK runtime, not __wrapped__: schema validation and failure handling must run.
    import asyncio
    import json

    from agents.tool_context import ToolContext

    arguments = json.dumps({"items": "['a', 'b']"})
    tool_ctx = ToolContext(
        context=guest_at(21, 40, "v2").context,
        tool_name="place_dining_order",
        tool_call_id="call-1",
        tool_arguments=arguments,
    )
    message = asyncio.run(tools.place_dining_order_v2.on_invoke_tool(tool_ctx, arguments))
    assert isinstance(message, str)
    assert message.startswith("The tool call failed")
    # Names the field and the fix, without echoing the guest's values.
    assert "'items' must be a JSON array" in message
    assert "'a'" not in message


def test_bad_enum_names_allowed_values() -> None:
    # The SDK hides validation detail by default, so our hint must name the field and the allowed values.
    import asyncio
    import json

    from agents.tool_context import ToolContext

    arguments = json.dumps({"department_id": "housekeeping", "item": "bath towels", "priority": "high"})
    tool_ctx = ToolContext(
        context=guest_at(23, 10, "v1").context,
        tool_name="create_service_request",
        tool_call_id="call-2",
        tool_arguments=arguments,
    )
    message = asyncio.run(tools.create_service_request_v1.on_invoke_tool(tool_ctx, arguments))
    assert "'priority' must be one of ['normal', 'urgent']" in message
