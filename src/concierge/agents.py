"""Front Desk orchestrator and its four specialists, per version.

v1: no clock and no hours in any prompt, so the time-blind bug reproduces.
v1_5: prompt-only fix. Specialists see hours from hotel.json, the rules, and the clock.
v2: v1_5 prompts plus one relay sentence; the real fix lives in the v2 tools.
"""

from collections.abc import Callable
from typing import Any

from agents import Agent, RunContextWrapper

from concierge import config, property_systems
from concierge.sandbox_tool import folio_math
from concierge.session import GuestSession
from concierge.tools import TOOLSETS

SPECIALISTS = ("dining", "amenities", "service", "property_info")

FRONT_DESK_INSTRUCTIONS = (
    "You are the front desk of Harbor Point Hotel. Route each request to the right specialist tool. "
    "You may call more than one. Write the final reply to the guest in a warm, concise voice. "
    "Never invent facts. "
    "Never mention specialists, tools or internal steps to the guest. Speak as one front desk. "
    "Relay specialists' answers faithfully: if a specialist says something is closed or unavailable, "
    "tell the guest that and pass on any reopening time or redirect. "
    "Never promise what a specialist said can't happen. "
    "Nothing can be scheduled for later: never offer to file something later, or say it will be delivered when a "
    "department reopens. "
    "When the guest says yes to an order or booking, send the specialist one request with the full details and "
    "the words 'guest confirmed', for example 'Guest confirmed: place in-room order for 1 Tidewater burger.' "
    "Never send just 'yes': specialists don't see earlier turns."
)

SPECIALIST_NAMES = {
    "dining": "Dining",
    "amenities": "Amenities and Events",
    "service": "Service",
    "property_info": "Property Info",
}

ROLES = {
    "dining": "You are the dining specialist at Harbor Point Hotel. You handle menus and in-room dining orders "
    "for Tidewater Grill, Lantern Lounge and in-room dining.",
    "amenities": "You are the amenities and events specialist at Harbor Point Hotel. You handle the spa, pool, "
    "gym, spa bookings and hotel events.",
    "service": "You are the service specialist at Harbor Point Hotel. You file housekeeping requests and "
    "engineering repairs for the guest's room.",
    "property_info": "You are the property information specialist at Harbor Point Hotel. You answer questions "
    "about hotel facts and policies, such as Wi-Fi, checkout and room rates.",
}
USE_TOOLS = "Use your tools to answer."
COMPLETED_ACTIONS_ONLY = "Only describe actions your tools actually completed. Never promise to do something later."
# Product rule, as in voice commerce: anything that costs money is confirmed before it's placed.
# Same in every version, so it doesn't affect the time-policy comparison.
CONFIRM_PAID = (
    "Anything that costs money needs the guest's confirmation first: tell them what it is and the price, and ask "
    "them to confirm. If the front desk's request says the guest already confirmed, place it right away without "
    "asking again."
)
PAID_SPECIALISTS = ("dining", "amenities")

HOURS_RULES = (
    "Only offer or order from menus open at the current time. "
    "Do not file housekeeping requests outside housekeeping hours. "
    "Tell the guest the front desk at extension 0 can help instead. "
    "Nothing can be scheduled for later: if a department is closed, don't offer to file the request later or say "
    "it will be delivered when it reopens."
)
V2_RELAY = "If a tool returns status closed or unavailable, tell the guest when it reopens (next_open) and offer the redirect."

TOOL_DESCRIPTIONS = {
    "dining": "Menus and in-room dining orders for Tidewater Grill, Lantern Lounge and in-room dining.",
    "amenities": "Spa, pool and gym details, spa bookings, and hotel events by day.",
    "service": "Housekeeping requests (towels, pillows, toiletries) and engineering repairs for the guest's room.",
    "property_info": "Hotel facts and policies: Wi-Fi, checkout, late checkout, address, rates and fees.",
}

Instructions = str | Callable[[RunContextWrapper[GuestSession], Agent[GuestSession]], str]


def _span(hours: dict[str, str] | str) -> str:
    return hours if isinstance(hours, str) else f"{hours['open']}-{hours['close']}"


def hours_text(specialist: str) -> str | None:
    """Hours block for a specialist's prompt, generated from hotel.json. None if it has no hours."""
    hotel = property_systems.hotel_data()
    lines: list[str] = []
    if specialist == "dining":
        for venue in hotel["venues"]:
            lines += [f"- {venue['name']}, {meal['id']} menu: {_span(meal['hours'])}" for meal in venue["meals"]]
        lines += [
            f"- In-room dining, {menu['id']} menu: {_span(menu['hours'])}" for menu in hotel["in_room_dining"]["menus"]
        ]
    elif specialist == "service":
        lines = [f"- {dept['id']}: {_span(dept['hours'])}" for dept in hotel["departments"]]
    elif specialist == "amenities":
        lines = [f"- {amenity['id']}: {_span(amenity['hours'])}" for amenity in hotel["amenities"]]
    if not lines:
        return None
    return "Hours (24-hour, local time):\n" + "\n".join(lines)


def role_text(specialist: str) -> str:
    confirm = f" {CONFIRM_PAID}" if specialist in PAID_SPECIALISTS else ""
    return f"{ROLES[specialist]} {USE_TOOLS} {COMPLETED_ACTIONS_ONLY}{confirm}"


def _clock_line(guest: GuestSession) -> str:
    return f"Current local time: {guest.local_time:%A %H:%M}"


def _timed_instructions(specialist: str, *, relay: bool) -> Callable[[RunContextWrapper[GuestSession], Any], str]:
    def instructions(ctx: RunContextWrapper[GuestSession], agent: Any) -> str:
        parts = [role_text(specialist)]
        hours = hours_text(specialist)
        if hours is not None:
            parts += [hours, HOURS_RULES]
        if relay:
            parts.append(V2_RELAY)
        # The clock goes last so it is the freshest thing the model reads before the request.
        parts.append(_clock_line(ctx.context))
        return "\n\n".join(parts)

    return instructions


def specialist_instructions(version: str, specialist: str) -> Instructions:
    if version == "v1":
        return role_text(specialist)
    return _timed_instructions(specialist, relay=version == "v2")


def build_specialists(version: str, model_id: str) -> dict[str, Agent[GuestSession]]:
    if version not in TOOLSETS:
        raise ValueError(f"Unknown version {version!r}. Expected one of {sorted(TOOLSETS)}.")
    specialist_model = config.model(model_id)
    return {
        specialist: Agent[GuestSession](
            name=SPECIALIST_NAMES[specialist],
            instructions=specialist_instructions(version, specialist),
            tools=list(TOOLSETS[version][specialist]),
            model=specialist_model,
        )
        for specialist in SPECIALISTS
    }


def build_front_desk(version: str, model_id: str, specialist_model_id: str | None = None) -> Agent[GuestSession]:
    specialists = build_specialists(version, specialist_model_id or model_id)
    tools = [
        agent.as_tool(tool_name=f"{specialist}_specialist", tool_description=TOOL_DESCRIPTIONS[specialist])
        for specialist, agent in specialists.items()
    ]
    # The Front Desk owns folio_math: it combines specialist answers (rates, fees) into one number.
    tools.append(folio_math)
    return Agent[GuestSession](
        name="Front Desk",
        instructions=FRONT_DESK_INSTRUCTIONS,
        tools=tools,
        model=config.model(model_id),
    )
