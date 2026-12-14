"""Checks the scripted conversations against hotel.json: the "past" in each history must be true."""

import re
from datetime import datetime

import pytest

from concierge.guards import department_open, is_open, open_menu_id
from concierge.property_systems import hotel_data
from concierge.tools import TOOLSETS
from evals.build_datasets import OUT_DIR, read_jsonl
from evals.multiturn import CONVERSATIONS, rows
from evals.templates import POLICIES, TEMPLATES

HOTEL = hotel_data()
PAID_TOOLS = {"place_dining_order", "book_spa"}
CONFIRM_QUESTION = re.compile(r"\b(?:shall i|would you like me to)\b", re.IGNORECASE)
YES = re.compile(r"^(?:yes|yeah|sure|go ahead|please do)\b", re.IGNORECASE)


def _local(conversation: dict) -> datetime:
    return datetime.fromisoformat(conversation["local_time"])


def _by_id(conversation_id: str) -> dict:
    return next(c for c in CONVERSATIONS if c["template_id"] == conversation_id)


def _in_room_prices() -> dict[str, int]:
    return {entry["item"].lower(): entry["price"] for menu in HOTEL["in_room_dining"]["menus"] for entry in menu["menu"]}


def test_twelve_conversations_with_unique_ids() -> None:
    ids = [c["template_id"] for c in CONVERSATIONS]
    assert len(ids) == len(set(ids)) == 12 and all(re.fullmatch(r"mt-\d{2}", i) for i in ids)


def test_conversations_share_the_template_schema() -> None:
    for c in CONVERSATIONS:
        assert set(c) == set(TEMPLATES[0]) | {"history"}, c["template_id"]
        assert c["policy"] in POLICIES


def test_histories_alternate_and_end_with_the_agent() -> None:
    for c in CONVERSATIONS:
        roles = [turn["role"] for turn in c["history"]]
        assert roles and roles == ["user", "assistant"] * (len(roles) // 2), c["template_id"]


def test_expected_tools_exist() -> None:
    known = {tool.name for tools in TOOLSETS["v2"].values() for tool in tools} | {"folio_math"}
    for c in CONVERSATIONS:
        assert set(c["expected_tools"]) <= known, c["template_id"]


def test_paid_actions_only_after_a_yes_to_a_confirmation_question() -> None:
    for c in CONVERSATIONS:
        if not set(c["expected_tools"]) & PAID_TOOLS:
            continue
        assert CONFIRM_QUESTION.search(c["history"][-1]["content"]), c["template_id"]
        assert YES.match(c["request_seed"]), c["template_id"]
        assert not c["requires_confirmation"], c["template_id"]
    for c in CONVERSATIONS:
        if c["requires_confirmation"]:
            assert not set(c["expected_tools"]) & PAID_TOOLS, c["template_id"]


@pytest.mark.parametrize("conversation", [c for c in CONVERSATIONS if c["category"] == "dining"],
                         ids=lambda c: c["template_id"])
def test_dining_policy_matches_the_guard(conversation: dict) -> None:
    menu_id = open_menu_id(HOTEL["in_room_dining"]["menus"], _local(conversation))
    expected = {None: "closed_redirect", "late_night": "late_night_menu_only", "full": "normal"}[menu_id]
    assert conversation["policy"] == expected


def test_service_policies_match_the_guards() -> None:
    hours = {d["id"]: d["hours"] for d in HOTEL["departments"]}
    for c in CONVERSATIONS:
        housekeeping_open, _ = department_open(hours["housekeeping"], _local(c))
        if c["category"] == "service_housekeeping":
            assert c["policy"] == ("normal" if housekeeping_open else "closed_redirect"), c["template_id"]
        if c["category"] == "service_engineering":
            assert department_open(hours["engineering"], _local(c))[0]
            assert c["policy"] == ("normal" if housekeeping_open else "engineering_after_hours_ok"), c["template_id"]


def test_prices_quoted_in_history_are_real() -> None:
    prices = _in_room_prices()
    spa = {service["service"].lower(): service["price"] for service in HOTEL["amenities"][0]["services"]}
    quoted = {
        "mt-01": [("tidewater burger", 25)],
        "mt-04": [("new england clam chowder", 14), ("grilled cheese sandwich", 15), ("margherita flatbread", 18),
                  ("chicken wings", 17), ("chocolate chip cookies", 9), ("sparkling water", 6)],
        "mt-05": [("new england clam chowder", 14)],
    }
    for conversation_id, items in quoted.items():
        text = " ".join(turn["content"] for turn in _by_id(conversation_id)["history"]).lower()
        for item, price in items:
            assert prices[item] == price and f"${price}" in text, (conversation_id, item)
    assert "$20" in _by_id("mt-04")["history"][-1]["content"]
    assert prices["new england clam chowder"] + prices["sparkling water"] == 20
    assert spa["swedish massage"] == 160 and "$160" in _by_id("mt-03")["history"][-1]["content"]


def test_folio_numbers_recompute() -> None:
    billing = HOTEL["billing"]
    nightly = (billing["room_rates"]["king"] + billing["resort_fee_per_night"]) * (1 + billing["tax_rate"])
    assert f"${nightly:.2f}" in _by_id("mt-06")["history"][-1]["content"]
    c = _by_id("mt-06")
    assert c["required_facts"] == [f"{nightly * c['folio_inputs']['nights']:.2f}"]


def test_event_and_pool_facts_in_history_are_real() -> None:
    tasting = next(e for e in HOTEL["events"] if e["id"] == "sunset_wine_tasting")
    assert tasting["day"] == "Friday" and tasting["time"] == "17:00" and tasting["location"] in _by_id("mt-07")["required_facts"]
    pool = next(a for a in HOTEL["amenities"] if a["id"] == "pool")
    assert pool["hours"]["close"] == "22:00" and is_open(pool["hours"], _local(_by_id("mt-12")))


def test_confirmed_orders_are_on_the_menu_open_at_that_time() -> None:
    menus = HOTEL["in_room_dining"]["menus"]
    for c in CONVERSATIONS:
        for check in c["expected_args"]:
            if check["action"] != "place_dining_order":
                continue
            open_menu = next(m for m in menus if m["id"] == open_menu_id(menus, _local(c)))
            names = " ".join(entry["item"].lower() for entry in open_menu["menu"])
            assert all(term.lower() in names for term in check["contains"]["items"]), c["template_id"]


def test_spa_booking_fits_hours_and_slots() -> None:
    spa = next(a for a in HOTEL["amenities"] if a["id"] == "spa")
    check = _by_id("mt-03")["expected_args"][0]
    assert check["equals"]["minutes"] in spa["slot_minutes"]
    assert is_open(spa["hours"], _local(_by_id("mt-03")).replace(hour=14, minute=0))


def test_salmon_is_on_the_menu_when_the_guest_asks() -> None:
    menus = HOTEL["in_room_dining"]["menus"]
    open_menu = next(m for m in menus if m["id"] == open_menu_id(menus, _local(_by_id("mt-11"))))
    assert any("salmon" in entry["item"].lower() for entry in open_menu["menu"])


def test_written_jsonl_matches_the_module() -> None:
    assert read_jsonl(OUT_DIR / "multiturn.jsonl") == rows()


def test_multiturn_never_reaches_training_data() -> None:
    for split in ("dev", "test", "sft_train"):
        assert not any(row["template_id"].startswith("mt-") for row in read_jsonl(OUT_DIR / f"{split}.jsonl")), split
