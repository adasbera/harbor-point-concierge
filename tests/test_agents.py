"""Prompt and wiring checks for every version. Builds agents but never calls a model."""

import asyncio
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from agents import Agent, RunContextWrapper

from concierge import agents, property_systems
from concierge.session import GuestSession

VERSIONS = ("v1", "v1_5", "v2")
TIMED_VERSIONS = ("v1_5", "v2")
CLOCK_LINE = "Current local time: Friday 23:10"
HHMM = re.compile(r"\b\d{1,2}:\d{2}\b")

pytestmark = pytest.mark.usefixtures("fake_env")


def guest_ctx() -> RunContextWrapper[GuestSession]:
    guest = GuestSession(
        property_id="harbor_point",
        room="214",
        guest_name="Jordan Lee",
        local_time=datetime(2026, 12, 4, 23, 10, tzinfo=ZoneInfo("America/Los_Angeles")),
        version="test",
    )
    return RunContextWrapper(context=guest)


def prompt(agent: Agent[GuestSession]) -> str:
    # get_system_prompt is the SDK's own path for resolving str or callable instructions.
    return asyncio.run(agent.get_system_prompt(guest_ctx()))


def specialist_prompts(version: str) -> dict[str, str]:
    return {name: prompt(agent) for name, agent in agents.build_specialists(version, "test-model").items()}


def test_specialists_expose_same_tool_names_in_every_version() -> None:
    def tool_names(version: str) -> dict[str, list[str]]:
        built = agents.build_specialists(version, "test-model")
        return {name: sorted(tool.name for tool in agent.tools) for name, agent in built.items()}

    assert tool_names("v1_5") == tool_names("v1")
    assert tool_names("v2") == tool_names("v1")


def test_front_desk_is_identical_and_static_in_every_version() -> None:
    for version in VERSIONS:
        front_desk = agents.build_front_desk(version, "test-model")
        assert front_desk.instructions == agents.FRONT_DESK_INSTRUCTIONS
        assert sorted(tool.name for tool in front_desk.tools) == [
            "amenities_specialist",
            "dining_specialist",
            "folio_math",
            "property_info_specialist",
            "service_specialist",
        ]
    assert not HHMM.search(agents.FRONT_DESK_INSTRUCTIONS)
    assert "Current local time" not in agents.FRONT_DESK_INSTRUCTIONS


def test_v1_specialists_have_no_clock_and_no_hours() -> None:
    for name, text in specialist_prompts("v1").items():
        assert "Current local time" not in text, name
        assert not HHMM.search(text), name
        assert "24/7" not in text, name


@pytest.mark.parametrize("version", TIMED_VERSIONS)
def test_timed_versions_end_with_clock_and_include_hours(version: str) -> None:
    prompts = specialist_prompts(version)
    for name, text in prompts.items():
        assert text.endswith(CLOCK_LINE), name
    assert "22:00" in prompts["service"]
    assert "21:00" in prompts["dining"]


@pytest.mark.parametrize("version", TIMED_VERSIONS)
def test_property_info_gets_the_clock_line_only(version: str) -> None:
    text = specialist_prompts(version)["property_info"]
    assert HHMM.findall(text) == ["23:10"]
    assert agents.HOURS_RULES not in text


def test_v2_differs_from_v1_5_only_by_relay_sentence() -> None:
    v1_5 = specialist_prompts("v1_5")
    for name, text in specialist_prompts("v2").items():
        assert text.count(agents.V2_RELAY) == 1, name
        assert text.replace(f"\n\n{agents.V2_RELAY}", "") == v1_5[name], name


def test_hours_text_comes_from_hotel_data() -> None:
    hotel = property_systems.hotel_data()
    service = agents.hours_text("service")
    for dept in hotel["departments"]:
        hours = dept["hours"]
        span = hours if isinstance(hours, str) else f"{hours['open']}-{hours['close']}"
        assert f"- {dept['id']}: {span}" in service
    dining = agents.hours_text("dining")
    meals = [meal for venue in hotel["venues"] for meal in venue["meals"]] + hotel["in_room_dining"]["menus"]
    for meal in meals:
        assert f"{meal['id']} menu: {meal['hours']['open']}-{meal['hours']['close']}" in dining
    assert agents.hours_text("property_info") is None


def test_unknown_version_rejected() -> None:
    with pytest.raises(ValueError, match="v3"):
        agents.build_front_desk("v3", "test-model")


@pytest.mark.parametrize("version", sorted(agents.TOOLSETS))
def test_paid_specialists_confirm_before_charging_in_every_version(version: str) -> None:
    # The resolved prompt each specialist actually gets, not the constant it's built from.
    for name, text in specialist_prompts(version).items():
        assert (agents.CONFIRM_PAID in text) == (name in agents.PAID_SPECIALISTS), name
