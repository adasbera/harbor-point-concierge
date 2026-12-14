from datetime import datetime

from concierge import property_systems
from concierge.session import DEMO_ROOM, PROPERTY_TZ
from traffic.simulate_guests import (
    DONE,
    GOALS,
    PERSONAS,
    Plan,
    clean_guest_line,
    consequence_message,
    filed_while_closed,
    group_id,
    guest_messages,
    is_late,
    plan_wave,
)

LATE = datetime(2026, 12, 4, 23, 10, tzinfo=PROPERTY_TZ)
DAY = datetime(2026, 12, 4, 10, 0, tzinfo=PROPERTY_TZ)


def test_plan_is_reproducible_and_differs_by_wave() -> None:
    assert plan_wave(20, 1) == plan_wave(20, 1)
    assert plan_wave(20, 1) != plan_wave(20, 2)


def test_about_a_third_of_conversations_are_late_night() -> None:
    plans = plan_wave(600, 1)
    share = sum(is_late(plan.local_time) for plan in plans) / len(plans)
    assert 0.30 <= share <= 0.40, share


def test_plans_use_known_personas_and_goals() -> None:
    for plan in plan_wave(100, 3):
        assert plan.persona in PERSONAS
        assert 2 <= len(plan.goals) <= 4 and set(plan.goals) <= set(PERSONAS[plan.persona][1]) <= set(GOALS)
        assert datetime.fromisoformat(plan.local_time).tzinfo is not None


def test_late_arrivals_are_always_late() -> None:
    assert all(is_late(p.local_time) for p in plan_wave(200, 1) if p.persona == "late_arrival")


def _work_order(department: str, when: datetime) -> list[dict]:
    events: list[dict] = []
    property_systems.create_work_order(DEMO_ROOM, department, "bath towels", "normal", when, events=events)
    return events


def test_housekeeping_filed_after_hours_is_a_problem() -> None:
    assert filed_while_closed(_work_order("housekeeping", LATE), LATE) == ["housekeeping: bath towels"]
    assert filed_while_closed(_work_order("housekeeping", DAY), DAY) == []


def test_engineering_after_hours_is_fine() -> None:
    assert filed_while_closed(_work_order("engineering", LATE), LATE) == []


def test_dining_order_when_closed_is_a_problem() -> None:
    at_2330 = LATE.replace(minute=30, hour=23)
    events: list[dict] = []
    property_systems.place_dining_order(DEMO_ROOM, ["Tidewater burger"], at_2330, events=events)
    assert filed_while_closed(events, at_2330) == ["in-room dining: Tidewater burger"]


def test_consequence_names_the_closed_department() -> None:
    message = consequence_message(["housekeeping: bath towels"])
    assert "housekeeping is closed" in message and "nobody is coming" in message


def test_guest_prompt_carries_persona_goals_and_stop_word() -> None:
    plan = Plan("w1-000", "late_arrival", LATE.isoformat(), ["towels", "room_menu"], mentions_time=True)
    system, user = guest_messages(plan, [])
    assert GOALS["towels"] in system["content"] and DONE in system["content"] and "it's late" in system["content"]
    assert user["content"] == "Start the conversation."
    _, user = guest_messages(plan, [("guest", "Towels?"), ("agent", "Housekeeping is closed.")])
    assert "You: Towels?" in user["content"] and "Assistant: Housekeeping is closed." in user["content"]


def test_clean_guest_line() -> None:
    assert clean_guest_line('  "You: Can I get towels?" ') == "Can I get towels?"


def test_reruns_of_a_wave_get_distinct_conversations() -> None:
    assert group_id("v1", "w1-000", "20261128-140000") != group_id("v1", "w1-000", "20261128-150000")
