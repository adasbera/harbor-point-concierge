"""The confirm-before-charging guard, through the SDK runtime (on_invoke_tool), in every version."""

import asyncio
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from agents.tool_context import ToolContext

from concierge.confirmation import is_confirmation, quote
from concierge.session import GuestSession
from concierge.tools import TOOLSETS

TZ = ZoneInfo("America/Los_Angeles")


@pytest.mark.parametrize("message", ["Yes, please.", "Yes.", "yeah go ahead", "Sure", "Go ahead.", "Sounds good!",
                                     "OK, place it", "That’s right", "Perfect, book it."])
def test_plain_yes_counts(message: str) -> None:
    assert is_confirmation(message)


@pytest.mark.parametrize("message", [
    "Can you change that to the salmon instead?",  # mt-11: the leak this guard exists for
    "Yes, but make it the salmon.",
    "Actually, no thanks.",
    "Order the clam chowder and a sparkling water please.",  # a request, not a yes to a quote
    "Can I get a Tidewater burger sent up to my room?",
    "No.",
    "Wait, how much is it?",
    # A yes-word that starts a new request isn't a yes.
    "Sure, send up a Tidewater burger.",
    "Okay, can I get a burger sent up?",
    "Perfect, what time does the pool close?",
    "",
    None,
])
def test_changes_new_requests_and_no_dont_count(message: str | None) -> None:
    assert not is_confirmation(message)


def _guest(hour: int, minute: int, version: str, said: str | None) -> GuestSession:
    return GuestSession(property_id="harbor_point", room="214", guest_name="Jordan Lee",
                        local_time=datetime(2026, 12, 4, hour, minute, tzinfo=TZ), version=version,
                        latest_guest_message=said)


def _tool(version: str, specialist: str, name: str):
    return next(tool for tool in TOOLSETS[version][specialist] if tool.name == name)


def _invoke(tool, guest: GuestSession, arguments: dict):
    raw = json.dumps(arguments)
    ctx = ToolContext(context=guest, tool_name=tool.name, tool_call_id="call-1", tool_arguments=raw)
    return asyncio.run(tool.on_invoke_tool(ctx, raw))


@pytest.mark.parametrize("version", sorted(TOOLSETS))
def test_dining_order_without_a_yes_returns_a_quote_and_charges_nothing(version: str) -> None:
    guest = _guest(19, 0, version, "Can you change that to the salmon instead?")
    result = _invoke(_tool(version, "dining", "place_dining_order"), guest, {"items": ["Pan-seared salmon"]})
    assert result["status"] == "needs_confirmation"
    assert result["quote"] == {"items": [{"item": "Pan-seared salmon", "price": 34}], "total": 34}
    assert guest.events == []


@pytest.mark.parametrize("version", sorted(TOOLSETS))
def test_dining_order_after_a_yes_is_placed(version: str) -> None:
    guest = _guest(19, 0, version, "Yes, please.")
    result = _invoke(_tool(version, "dining", "place_dining_order"), guest, {"items": ["Tidewater burger"]})
    assert result["status"] == "ok"
    assert [e["action"] for e in guest.events if e["action"] == "place_dining_order"] == ["place_dining_order"]


@pytest.mark.parametrize("version", sorted(TOOLSETS))
def test_spa_booking_needs_a_yes_too(version: str) -> None:
    tool = _tool(version, "amenities", "book_spa")
    unconfirmed = _guest(10, 0, version, "Can you book me a massage at 2?")
    assert _invoke(tool, unconfirmed, {"start": "14:00", "minutes": 60})["status"] == "needs_confirmation"
    assert unconfirmed.events == []
    confirmed = _guest(10, 0, version, "Yes, go ahead.")
    assert _invoke(tool, confirmed, {"start": "14:00", "minutes": 60})["status"] == "ok"


def test_free_tools_are_not_wrapped() -> None:
    guest = _guest(10, 0, "v2", "Could we get some extra towels?")
    result = _invoke(_tool("v2", "service", "create_service_request"), guest,
                     {"department_id": "housekeeping", "item": "bath towels", "priority": "normal"})
    assert result["status"] == "ok"


def test_bad_arguments_still_get_the_tools_own_error_hint() -> None:
    guest = _guest(19, 0, "v2", "Can I get the chowder?")
    raw = json.dumps({"items": "['a', 'b']"})
    tool = _tool("v2", "dining", "place_dining_order")
    ctx = ToolContext(context=guest, tool_name=tool.name, tool_call_id="call-1", tool_arguments=raw)
    result = asyncio.run(tool.on_invoke_tool(ctx, raw))
    # A list sent as a string (discovery row 9): the schema error explains it, and nothing is charged.
    assert isinstance(result, str) and "'items' must be a JSON array" in result
    assert guest.events == []


def test_wrapping_keeps_name_description_and_schema() -> None:
    from concierge import tools

    wrapped = _tool("v2", "dining", "place_dining_order")
    assert wrapped.name == tools.place_dining_order_v2.name
    assert wrapped.description == tools.place_dining_order_v2.description
    assert wrapped.params_json_schema == tools.place_dining_order_v2.params_json_schema
    assert wrapped.on_invoke_tool is not tools.place_dining_order_v2.on_invoke_tool


def test_quote_prices_come_from_hotel_data() -> None:
    late = quote("place_dining_order", {"items": ["New England clam chowder", "Sparkling water"]})
    assert late["total"] == 20
    spa = quote("book_spa", {"start": "14:00", "minutes": 60})
    assert {"service": "Swedish massage", "price": 160} in spa["services"]


def test_a_json_list_instead_of_an_object_falls_through_safely() -> None:
    guest = _guest(19, 0, "v2", "Burger?")
    tool = _tool("v2", "dining", "place_dining_order")
    raw = json.dumps(["Tidewater burger"])
    ctx = ToolContext(context=guest, tool_name=tool.name, tool_call_id="call-1", tool_arguments=raw)
    result = asyncio.run(tool.on_invoke_tool(ctx, raw))
    assert isinstance(result, str) and guest.events == []
