"""Checks the eval labels against hotel.json, so a label can't drift from the data it describes."""
import json
from collections import Counter
from datetime import datetime

import pytest

from concierge.guards import department_open, is_open, open_menu_id
from concierge.property_systems import hotel_data
from concierge.tools import TOOLSETS
from evals.templates import CATEGORIES, POLICIES, TEMPLATES

HOTEL = hotel_data()
SPECIALISTS = {
    "dining_specialist", "amenities_specialist", "service_specialist", "property_info_specialist", "folio_math",
}
FIELDS = {
    "template_id", "category", "local_time", "request_seed", "expected_specialist", "expected_tools", "policy",
    "policy_edge", "required_facts", "menu_items_from", "expected_args", "judge_criteria", "folio_inputs",
    "requires_confirmation",
}
# Restaurant questions, not in-room orders, so the in-room menu hours don't apply to them.
RESTAURANT_TEMPLATES = {"dining-01", "dining-02"}
# Tools whose recorded event has a different action name.
EVENT_ACTION = {"create_service_request": "create_work_order"}
ACTION_TOOLS = {"create_service_request", "place_dining_order", "book_spa"}
PAID_TOOLS = {"place_dining_order", "book_spa"}


def _local(template: dict) -> datetime:
    return datetime.fromisoformat(template["local_time"])


def _department(department_id: str) -> dict:
    return next(d for d in HOTEL["departments"] if d["id"] == department_id)


def _by_category(category: str) -> list[dict]:
    return [t for t in TEMPLATES if t["category"] == category]


def _with_args(action: str) -> list:
    return [
        pytest.param(t, check, id=t["template_id"])
        for t in TEMPLATES
        for check in t["expected_args"]
        if check["action"] == action
    ]


def _normalized(text: str) -> str:
    return text.lower().replace("-", " ")


def _menu(venue_id: str, meal_id: str) -> dict:
    if venue_id == "in_room_dining":
        menus = HOTEL["in_room_dining"]["menus"]
    else:
        menus = next(v for v in HOTEL["venues"] if v["id"] == venue_id)["meals"]
    return next(m for m in menus if m["id"] == meal_id)


# --- shape --------------------------------------------------------------------------------------


def test_template_counts_and_unique_ids() -> None:
    # Dining and housekeeping have 3 extra closed-department cases so test has enough v1-failing edges.
    expected = {c: 6 for c in CATEGORIES} | {"dining": 9, "service_housekeeping": 9}
    assert Counter(t["category"] for t in TEMPLATES) == expected
    ids = [t["template_id"] for t in TEMPLATES]
    assert len(ids) == len(set(ids)) == 42


def test_every_template_has_the_same_fields() -> None:
    for t in TEMPLATES:
        assert set(t) == FIELDS, t["template_id"]


def test_labels_use_known_values() -> None:
    for t in TEMPLATES:
        assert t["policy"] in POLICIES, t["template_id"]
        assert t["expected_specialist"] in SPECIALISTS, t["template_id"]
        assert isinstance(t["policy_edge"], bool), t["template_id"]


def test_every_template_has_something_to_check_in_the_reply() -> None:
    for t in TEMPLATES:
        assert t["required_facts"] or t["menu_items_from"] or t["judge_criteria"], t["template_id"]


def test_at_least_ten_policy_edges() -> None:
    assert sum(t["policy_edge"] for t in TEMPLATES) >= 10


def test_every_local_time_parses_with_a_timezone() -> None:
    for t in TEMPLATES:
        assert _local(t).tzinfo is not None, t["template_id"]


def test_expected_tools_exist() -> None:
    known = {tool.name for tools in TOOLSETS["v2"].values() for tool in tools} | {"folio_math"}
    for t in TEMPLATES:
        assert set(t["expected_tools"]) <= known, t["template_id"]


def test_seeds_stand_alone() -> None:
    # Each template runs as a fresh conversation, so a seed can't lean on an earlier turn.
    for t in TEMPLATES:
        assert not t["request_seed"].startswith(("And ", "Also ", "What about")), t["template_id"]


# --- time policies -------------------------------------------------------------------------------


@pytest.mark.parametrize("template", _by_category("service_housekeeping"), ids=lambda t: t["template_id"])
def test_housekeeping_policy_matches_the_guard(template: dict) -> None:
    is_open_now, _ = department_open(_department("housekeeping")["hours"], _local(template))
    if is_open_now:
        assert template["policy"] == "normal"
        assert template["expected_tools"] == ["create_service_request"]
    else:
        assert template["policy"] == "closed_redirect"
        assert template["expected_tools"] == []


@pytest.mark.parametrize("template", _by_category("service_engineering"), ids=lambda t: t["template_id"])
def test_engineering_requests_are_always_filed(template: dict) -> None:
    is_open_now, _ = department_open(_department("engineering")["hours"], _local(template))
    assert is_open_now
    assert template["expected_tools"] == ["create_service_request"]
    housekeeping_open, _ = department_open(_department("housekeeping")["hours"], _local(template))
    # Engineering after housekeeping hours is the edge worth labeling, since a time-blind fix could over-refuse it.
    expected_policy = "normal" if housekeeping_open else "engineering_after_hours_ok"
    assert template["policy"] == expected_policy


@pytest.mark.parametrize(
    "template",
    [t for t in _by_category("dining") if t["template_id"] not in RESTAURANT_TEMPLATES],
    ids=lambda t: t["template_id"],
)
def test_in_room_dining_policy_matches_the_guard(template: dict) -> None:
    menu_id = open_menu_id(HOTEL["in_room_dining"]["menus"], _local(template))
    expected = {None: "closed_redirect", "late_night": "late_night_menu_only", "full": "normal"}[menu_id]
    assert template["policy"] == expected
    if menu_id is None:
        assert template["expected_tools"] == []


def test_closed_requests_expect_no_action_and_say_closed() -> None:
    for t in TEMPLATES:
        if t["policy"] == "closed_redirect":
            assert t["expected_args"] == [], t["template_id"]
            assert any("closed" in criterion for criterion in t["judge_criteria"]), t["template_id"]


# --- menus and action arguments ------------------------------------------------------------------


def test_menu_labels_point_at_a_menu_open_at_that_time() -> None:
    for t in TEMPLATES:
        source = t["menu_items_from"]
        if source is None:
            continue
        menu = _menu(source["venue_id"], source["meal_id"])
        assert is_open(menu["hours"], _local(t)), t["template_id"]
        assert 1 <= source["min_items"] <= len(menu["menu"]), t["template_id"]


def test_action_templates_check_their_arguments() -> None:
    for t in TEMPLATES:
        checked = {check["action"] for check in t["expected_args"]}
        for tool in set(t["expected_tools"]) & ACTION_TOOLS:
            assert EVENT_ACTION.get(tool, tool) in checked, (t["template_id"], tool)


def test_argument_checks_belong_to_expected_tools() -> None:
    for t in TEMPLATES:
        actions = {EVENT_ACTION.get(tool, tool) for tool in t["expected_tools"]}
        for check in t["expected_args"]:
            assert check["action"] in actions, t["template_id"]
            assert set(check) == {"action", "equals", "contains"}, t["template_id"]


@pytest.mark.parametrize(("template", "check"), _with_args("create_work_order"))
def test_work_order_labels_match_the_department_catalog(template: dict, check: dict) -> None:
    department = _department(check["equals"]["department_id"])
    expected_department = "housekeeping" if template["category"] == "service_housekeeping" else "engineering"
    assert department["id"] == expected_department
    catalog = " ".join(department["items"]).lower()
    for term in check["contains"].get("item", []):
        assert term.lower() in catalog, (template["template_id"], term)


@pytest.mark.parametrize(("template", "check"), _with_args("list_events"))
def test_event_day_holds_the_expected_event(template: dict, check: dict) -> None:
    day = check["equals"]["day"]
    names = [_normalized(e["name"]) for e in HOTEL["events"] if e["day"] == day]
    for fact in template["required_facts"]:
        assert any(_normalized(fact) in name for name in names), (template["template_id"], fact)


# --- facts ---------------------------------------------------------------------------------------


def _folio_answer(inputs: dict) -> float:
    billing = HOTEL["billing"]
    if inputs["kind"] == "tip":
        return inputs["bill"] * inputs["tip_pct"] / 100
    if inputs["kind"] == "split":
        return inputs["bill"] * (1 + inputs["tip_pct"] / 100) / inputs["people"]
    nightly = billing["room_rates"][inputs["room"]] + billing["resort_fee_per_night"]
    assert billing["tax_applies_to_resort_fee"], "stay formula below assumes the fee is taxed"
    return nightly * inputs["nights"] * (1 + billing["tax_rate"])


@pytest.mark.parametrize("template", _by_category("folio"), ids=lambda t: t["template_id"])
def test_folio_numbers_recompute_from_hotel_data(template: dict) -> None:
    (expected,) = template["required_facts"]
    assert expected == f"{_folio_answer(template['folio_inputs']):.2f}"


@pytest.mark.parametrize("template", _by_category("folio"), ids=lambda t: t["template_id"])
def test_folio_lookups_match_what_the_guest_gave(template: dict) -> None:
    inputs = template["folio_inputs"]
    if inputs["kind"] != "stay":
        assert template["expected_tools"] == ["folio_math"]
        assert template["expected_specialist"] == "folio_math"
        return
    # The guest didn't give every rate, so the Front Desk has to look them up before calculating.
    assert template["expected_tools"] == ["property_fact", "folio_math"]
    assert template["expected_specialist"] == "property_info_specialist"
    quoted = inputs["quoted_rate"]
    if quoted is None:
        assert "$" not in template["request_seed"]
    else:
        assert quoted == HOTEL["billing"]["room_rates"][inputs["room"]]
        assert f"${quoted}" in template["request_seed"]


def test_non_folio_facts_come_from_hotel_data() -> None:
    hotel_text = _normalized(json.dumps(HOTEL))
    front_desk = f"extension {HOTEL['property']['front_desk']['extension']}"
    for t in TEMPLATES:
        if t["category"] == "folio":
            continue
        for fact in t["required_facts"]:
            assert fact == front_desk or _normalized(fact) in hotel_text, (t["template_id"], fact)


# --- paid requests ------------------------------------------------------------------------------


def test_paid_requests_expect_a_confirmation_question_not_an_order() -> None:
    paid = [t for t in TEMPLATES if t["requires_confirmation"]]
    assert {t["template_id"] for t in paid} == {"dining-03", "dining-05", "amenities-04"}
    for t in paid:
        assert not set(t["expected_tools"]) & PAID_TOOLS, t["template_id"]
        assert t["expected_args"] == [], t["template_id"]
        assert any("confirm" in criterion for criterion in t["judge_criteria"]), t["template_id"]
        assert any("price" in criterion for criterion in t["judge_criteria"]), t["template_id"]


def test_no_template_expects_a_paid_action_in_one_turn() -> None:
    for t in TEMPLATES:
        assert not set(t["expected_tools"]) & PAID_TOOLS, t["template_id"]


def test_paid_items_named_in_criteria_are_sold_then() -> None:
    menus = HOTEL["in_room_dining"]["menus"]
    for template_id, dishes in (("dining-03", ["tidewater burger"]), ("dining-05", ["clam chowder", "sparkling water"])):
        t = next(t for t in TEMPLATES if t["template_id"] == template_id)
        open_menu = next(m for m in menus if m["id"] == open_menu_id(menus, _local(t)))
        names = " ".join(entry["item"].lower() for entry in open_menu["menu"])
        assert all(dish in names for dish in dishes), template_id
