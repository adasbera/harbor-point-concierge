"""Confirm before charging, enforced in code (a product rule, as in voice commerce).

A paid tool runs only when the guest's latest message, set by the app and not by any agent, is a plain yes.
Otherwise it returns a quote with prices from hotel.json and charges nothing. The prompt-only version leaked
in the multi-turn eval. The SDK's needs_approval pauses the run for a host, not a guest's spoken yes.
"""

import dataclasses
import json
import re
from typing import Any

from agents import FunctionTool
from agents.tool_context import ToolContext

from concierge.property_systems import hotel_data

# The whole message must be a yes, optionally with fillers: "Sure, send up a burger" is a request, not a yes.
_YES_WORD = (r"(?:yes|yeah|yep|yup|sure|ok|okay|go ahead|please do|do it|confirm(?:ed)?|sounds good|that's right|"
             r"that works|correct|absolutely|definitely|place it|book it|perfect)")
_FILLER = r"(?:please|thanks|thank you|go ahead|do it|place it|book it|that's fine|sounds good|go for it)"
_YES = re.compile(rf"{_YES_WORD}(?:[ ,.!]+{_FILLER})*[ .!]*")

NEEDS_CONFIRMATION = (
    "Not placed: the guest hasn't confirmed. Tell the guest what it is and the price, and ask them to "
    "confirm. It can be placed after they say yes."
)


def is_confirmation(message: str | None) -> bool:
    """A plain yes ("Yes, please.", "Go ahead") counts. A change or new request doesn't."""
    if not message:
        return False
    return bool(_YES.fullmatch(message.casefold().replace("’", "'").strip()))


def _in_room_prices() -> dict[str, int]:
    return {entry["item"].casefold(): entry["price"]
            for menu in hotel_data()["in_room_dining"]["menus"] for entry in menu["menu"]}


def quote(tool_name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """What the guest would be charged, from hotel.json, for the agent to read back."""
    if tool_name == "place_dining_order":
        prices = _in_room_prices()
        items = [{"item": item, "price": prices.get(str(item).casefold())} for item in arguments.get("items", [])]
        known = [entry["price"] for entry in items if entry["price"] is not None]
        return {"items": items, "total": sum(known) if len(known) == len(items) else None}
    if tool_name == "book_spa":
        spa = next(amenity for amenity in hotel_data()["amenities"] if amenity["id"] == "spa")
        return {"start": arguments.get("start"), "minutes": arguments.get("minutes"), "services": spa["services"]}
    raise ValueError(f"no quote for {tool_name!r}")


def require_confirmation(tool: FunctionTool) -> FunctionTool:
    """The same tool (name, description, schema), but it refuses to charge without the guest's yes."""
    invoke = tool.on_invoke_tool

    async def guarded(ctx: ToolContext[Any], input_json: str) -> Any:
        if is_confirmation(ctx.context.latest_guest_message):
            return await invoke(ctx, input_json)
        try:
            arguments = json.loads(input_json or "{}")
        except json.JSONDecodeError:
            arguments = None
        if not isinstance(arguments, dict) or (
            tool.name == "place_dining_order" and not isinstance(arguments.get("items"), list)
        ):
            # Bad arguments: the tool's own schema check names the problem, and nothing is charged.
            return await invoke(ctx, input_json)
        return {"status": "needs_confirmation", "quote": quote(tool.name, arguments), "message": NEEDS_CONFIRMATION}

    return dataclasses.replace(tool, on_invoke_tool=guarded)
