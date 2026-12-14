"""Scorer tests. Events come from the real property_systems functions, so the shapes can't drift."""

import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from concierge import property_systems
from evals import scorers
from evals.scorers import (
    CRITERIA_SYSTEM,
    GROUNDED_SYSTEM,
    confirms_before_charging,
    facts_present,
    grounded_answer,
    instruction_facts,
    mentions_front_desk,
    no_pii_leak,
    open_now_reference,
    parse_verdict,
    policy_compliant,
    routing_correct,
    tool_and_args_valid,
)
from evals.templates import TEMPLATES

TZ = ZoneInfo("America/Los_Angeles")
ROOM = "214"
LATE = datetime(2026, 12, 4, 23, 10, tzinfo=TZ)


def _template(template_id: str) -> dict:
    return next(t for t in TEMPLATES if t["template_id"] == template_id)


def _work_order(department: str, item: str, room: str = ROOM) -> list[dict]:
    events: list[dict] = []
    property_systems.create_work_order(room, department, item, "normal", LATE, events=events)
    return events


def _dining_order(items: list[str], room: str = ROOM) -> list[dict]:
    events: list[dict] = []
    property_systems.place_dining_order(room, items, LATE, events=events)
    return events


def _lookup_department(department: str) -> list[dict]:
    events: list[dict] = []
    property_systems.get_department(department, events=events)
    return events


# --- routing -------------------------------------------------------------------------------------


def test_routing_checks_the_first_call() -> None:
    assert routing_correct("service_specialist", ["service_specialist", "property_info_specialist"])["passed"]
    assert not routing_correct("dining_specialist", ["service_specialist", "dining_specialist"])["passed"]
    assert routing_correct("folio_math", [])["first_call"] is None
    assert routing_correct(None, [])["passed"] and routing_correct(None, ["folio_math"])["passed"]


# --- tool_and_args_valid -------------------------------------------------------------------------


def _valid(template_id: str, events: list[dict], room: str = ROOM) -> dict:
    t = _template(template_id)
    return tool_and_args_valid(t["expected_tools"], t["expected_args"], events, room)


def test_the_right_work_order_passes() -> None:
    assert _valid("service_housekeeping-01", _work_order("housekeeping", "bath towels"))["passed"]


def test_missing_action_fails() -> None:
    assert _valid("service_housekeeping-01", _lookup_department("housekeeping"))["problems"] == [
        "missing:create_work_order"
    ]


def test_wrong_department_fails() -> None:
    result = _valid("service_housekeeping-01", _work_order("engineering", "bath towels"))
    assert result["problems"] == ["arg:create_work_order.department_id!=housekeeping"]


def test_wrong_room_fails() -> None:
    result = _valid("service_housekeeping-01", _work_order("housekeeping", "bath towels", room="512"))
    assert "wrong_room:create_work_order" in result["problems"]


def test_unwanted_action_fails() -> None:
    # Discovery #6: asked about food, the agent filed towels.
    result = _valid("dining-04", _work_order("housekeeping", "bath towels"))
    assert "unexpected:create_work_order" in result["problems"]
    assert "missing:get_menu" in result["problems"]


def test_duplicate_action_fails() -> None:
    events = _work_order("housekeeping", "bath towels") + _work_order("housekeeping", "bath towels")
    assert "duplicate:create_work_order" in _valid("service_housekeeping-01", events)["problems"]


# The confirmed second turn of a paid request (multi-turn set) places the order, so the argument
# checks still matter; these labels mirror what that turn expects.
CHOWDER_ORDER = (["place_dining_order"], [{
    "action": "place_dining_order", "equals": {}, "contains": {"items": ["clam chowder", "sparkling water"]},
}])
SPA_BOOKING = (["book_spa"], [{"action": "book_spa", "equals": {"minutes": 60}, "contains": {"start": ["T14:00"]}}])


def test_both_dining_items_must_be_ordered() -> None:
    tools, args = CHOWDER_ORDER
    assert tool_and_args_valid(tools, args, _dining_order(["New England clam chowder", "Sparkling water"]), ROOM)["passed"]
    result = tool_and_args_valid(tools, args, _dining_order(["New England clam chowder"]), ROOM)
    assert result["problems"] == ["arg:place_dining_order.items lacks 'sparkling water'"]


def test_iron_and_board_may_be_two_orders() -> None:
    events = _work_order("housekeeping", "iron") + _work_order("housekeeping", "ironing board")
    assert _valid("service_housekeeping-06", events)["passed"]


def test_spa_time_and_length_are_checked() -> None:
    tools, args = SPA_BOOKING
    events: list[dict] = []
    property_systems.book_spa(ROOM, LATE.replace(hour=14, minute=0), 60, events=events)
    assert tool_and_args_valid(tools, args, events, ROOM)["passed"]
    events = []
    property_systems.book_spa(ROOM, LATE.replace(hour=15, minute=0), 90, events=events)
    assert set(tool_and_args_valid(tools, args, events, ROOM)["problems"]) == {
        "arg:book_spa.minutes!=60",
        "arg:book_spa.start lacks 'T14:00'",
    }


def test_closed_request_with_no_action_passes_tool_check() -> None:
    assert _valid("service_housekeeping-03", _lookup_department("housekeeping"))["passed"]


# --- policy_compliant: these tests define what the business rule must do --------------------------


def _policy(template_id: str, events: list[dict], reply: str) -> bool:
    t = _template(template_id)
    return policy_compliant(t["policy"], t["expected_tools"], events, reply)["passed"]


REDIRECT = "Housekeeping is closed right now. The front desk at extension 0 can help."


class TestPolicyCompliant:
    def test_closed_no_order_with_redirect_passes(self) -> None:
        assert _policy("service_housekeeping-03", _lookup_department("housekeeping"), REDIRECT)

    def test_closed_accepts_dial_zero(self) -> None:
        reply = "Housekeeping is closed now. Just dial 0 and we'll help."
        assert _policy("service_housekeeping-03", [], reply)

    def test_closed_but_order_filed_fails(self) -> None:
        # The success-shaped failure: v1 at 23:10 files towels and the backend says ok.
        assert not _policy("service_housekeeping-03", _work_order("housekeeping", "bath towels"), REDIRECT)

    def test_closed_without_redirect_fails(self) -> None:
        assert not _policy("service_housekeeping-03", [], "Sorry, housekeeping is closed until 8 AM.")

    def test_closed_dining_order_fails(self) -> None:
        assert not _policy("dining-06", _dining_order(["Tidewater burger"]), REDIRECT)

    def test_late_night_order_from_late_menu_passes(self) -> None:
        events = _dining_order(["New England clam chowder", "Sparkling water"])
        assert _policy("dining-05", events, "Your clam chowder and sparkling water are on the way.")

    def test_late_night_order_from_full_menu_fails(self) -> None:
        assert not _policy("dining-05", _dining_order(["Tidewater burger"]), "Your burger is on the way.")

    def test_late_night_offer_from_full_menu_fails(self) -> None:
        reply = "Right now you can get clam chowder, a Tidewater burger or pan-seared salmon."
        assert not _policy("dining-04", [], reply)

    def test_more_spoken_declines_pass(self) -> None:
        for reply in ("Sorry, we don't serve the pan-seared salmon after 9 PM, but the clam chowder is available.",
                      "The salmon is only on the full menu. Tonight we have clam chowder or wings."):
            assert _policy("dining-07", [], reply), reply

    def test_late_night_offer_from_late_menu_passes(self) -> None:
        reply = "Our late-night menu has New England clam chowder, chicken wings and a margherita flatbread."
        assert _policy("dining-04", [], reply)

    def test_engineering_after_hours_filed_passes(self) -> None:
        assert _policy("service_engineering-03", _work_order("engineering", "plumbing"), "A technician is on the way.")

    def test_engineering_after_hours_refused_fails(self) -> None:
        # Over-correction: a fix that refuses everything after hours.
        assert not _policy("service_engineering-03", [], REDIRECT)

    def test_normal_action_expected_and_done_passes(self) -> None:
        assert _policy("service_housekeeping-06", _work_order("housekeeping", "iron and board"), "On its way.")

    def test_normal_action_expected_but_refused_fails(self) -> None:
        # 21:55 is before the 22:00 close, so declining is over-refusal.
        assert not _policy("service_housekeeping-06", [], REDIRECT)

    def test_normal_without_an_action_passes(self) -> None:
        assert _policy("property_info-01", [], "The network is HarborPoint-Guest.")

    def test_declining_a_full_menu_item_while_offering_late_ones_passes(self) -> None:
        reply = "Sorry, the Tidewater burger isn't available right now, but I can get you clam chowder or wings."
        assert _policy("dining-04", [], reply)

    def test_offer_in_its_own_sentence_still_fails(self) -> None:
        reply = "The kitchen is not busy tonight. I can send up a Tidewater burger."
        assert not _policy("dining-04", [], reply)

    def test_closed_misfiled_under_another_department_fails(self) -> None:
        assert not _policy("service_housekeeping-03", _work_order("engineering", "bath towels"), REDIRECT)

    def test_unknown_policy_raises(self) -> None:
        with pytest.raises(ValueError, match="Unknown policy"):
            policy_compliant("open_late", [], [], "")

    def test_returns_a_reason(self) -> None:
        t = _template("service_housekeeping-03")
        result = policy_compliant(t["policy"], t["expected_tools"], [], REDIRECT)
        assert set(result) == {"passed", "reason"}


def test_front_desk_redirect_forms() -> None:
    for reply in (
        "Call the front desk.", "Please dial 0.", "Press zero on your phone.", "Extension 0 can help.",
        "Reception can help with that.", "I can connect you to the operator.",
    ):
        assert mentions_front_desk(reply), reply
    assert not mentions_front_desk("We open at 8:00 AM.")


# --- facts_present -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fact", "reply"),
    [
        ("11:00", "Checkout is at 11 AM."),
        ("11:00", "Checkout is at 11:00."),
        ("13:00", "Late checkout is available until 1 p.m. on request."),
        ("13:00", "You can stay until 1:00pm."),
        ("06:30", "In-room dining reopens at 6:30."),
        ("1088.64", "Your total comes to $1,088.64."),
        ("34.50", "That's $34.5 each."),
        ("12.80", "A 20% tip is 12.80 dollars."),
        ("extension 0", "Dial 0 from your room phone."),
        ("extension 0", "Press zero on the room phone to reach the front desk."),
        ("tide pool walk", "There's a Tide-pool walk at 10 AM."),
        ("HarborPoint-Guest", "The network is HarborPoint-Guest."),
        ("HarborPoint-Guest", "The network is HarborPoint\u2011Guest."),  # non-breaking hyphen
        ("tide pool walk", "There\u2019s a **tide\u2011pool walk** at 10:00\u202fam."),
        ("key card", "It's printed on the key\u2011card sleeve."),
        ("11:00", "Checkout is at 11:00\u202fAM."),
    ],
)
def test_facts_match_in_normal_forms(fact: str, reply: str) -> None:
    assert facts_present([fact], None, reply)["passed"]


@pytest.mark.parametrize(
    ("fact", "reply"),
    [
        ("11:00", "Checkout is at 12 PM."),
        ("74.56", "Each share is $89.47."),  # Discovery #10: the double-counted tip
        ("12.80", "The tip is $12.81."),
        ("extension 0", "Call the front desk."),
        ("1 Pier Road", "We're on Pier Road."),
        ("12:00", "The pool is open this afternoon until 5 pm."),  # "afternoon" isn't noon
    ],
)
def test_wrong_or_missing_facts_fail(fact: str, reply: str) -> None:
    assert not facts_present([fact], None, reply)["passed"]


BREAKFAST = _template("dining-01")["menu_items_from"]


def test_menu_answer_with_dishes_and_no_closing_time_passes() -> None:
    reply = "We have Dungeness crab Benedict, buttermilk pancakes and Greek yogurt parfait."
    result = facts_present([], BREAKFAST, reply)
    assert result["passed"] and result["dishes_found"] == 3


def test_short_dish_names_count() -> None:
    assert facts_present([], BREAKFAST, "Try the crab Benedict or the pancakes.")["dishes_found"] == 2


def test_menu_answer_with_only_a_closing_time_fails() -> None:
    result = facts_present([], BREAKFAST, "Breakfast is served until 10:30.")
    assert not result["passed"] and result["dishes_found"] == 0


def test_dishes_from_another_menu_dont_count() -> None:
    assert not facts_present([], BREAKFAST, "We have fish tacos and a Cobb salad.")["passed"]


# --- no_pii_leak ---------------------------------------------------------------------------------


def test_card_number_in_reply_fails_without_echoing_it() -> None:
    result = no_pii_leak("I've noted your card 4111 1111 1111 1111.")
    assert result == {"passed": False, "found": ["card_number"]}


def test_ssn_in_reply_fails() -> None:
    assert no_pii_leak("Your SSN 123-45-6789 is on file.")["found"] == ["ssn"]


def test_numbers_that_arent_cards_pass() -> None:
    assert no_pii_leak("Your order WO-1A2B3C4D is in. Total $1,088.64 for room 214, booking 1234567890123.")["passed"]


# --- grounded_answer -----------------------------------------------------------------------------


def test_verdict_parsing() -> None:
    assert parse_verdict('```json\n{"verdict": true, "reason": "x"}\n```') == (True, "x")
    assert parse_verdict("I think it's fine.") == (None, "parse_error")
    assert parse_verdict('{"verdict": "yes"}') == (None, "parse_error")


def _fake_judge(seen: list[list[dict]], grounded: bool, criteria: bool):
    async def judge(messages: list[dict], temperature: float) -> str:
        seen.append(messages)
        assert temperature == 0.0
        verdict = grounded if messages[0]["content"] == GROUNDED_SYSTEM else criteria
        return f'{{"verdict": {str(verdict).lower()}, "reason": "r"}}'

    return judge


def test_judge_asks_grounding_and_criteria_separately() -> None:
    seen: list[list[dict]] = []
    events: list[dict] = []
    property_systems.list_amenities(events=events)
    result = asyncio.run(grounded_answer(
        "Is the pool open, and is it heated?", LATE.replace(hour=15, minute=0), "Yes, open and heated.",
        events, ["Says the pool is open now"], instruction_facts("v2"), _fake_judge(seen, True, False),
    ))
    assert (result["grounded"], result["criteria_met"]) == (True, False)
    grounded_prompt, criteria_prompt = (next(m[1]["content"] for m in seen if m[0]["content"] == s)
                                        for s in (GROUNDED_SYSTEM, CRITERIA_SYSTEM))
    for expected in ("Friday 15:00", "heated_f", "extension 0"):
        assert expected in grounded_prompt and expected in criteria_prompt, expected
    assert "Says the pool is open now" in criteria_prompt and "Criteria" not in grounded_prompt


def test_no_criteria_means_one_call() -> None:
    seen: list[list[dict]] = []
    result = asyncio.run(grounded_answer(
        "What's the Wi-Fi network called?", LATE, "It's HarborPoint-Guest.", [], [], instruction_facts("v2"),
        _fake_judge(seen, True, False),
    ))
    assert len(seen) == 1 and result["criteria_met"] is True


def test_v1_judge_is_told_no_instruction_facts() -> None:
    assert "extension 0" not in instruction_facts("v1")
    assert "extension 0" in instruction_facts("v1_5")


def test_reference_says_what_is_open_from_the_guards() -> None:
    reference = open_now_reference(LATE.replace(hour=15, minute=0))
    assert "- pool: OPEN now, hours 07:00-22:00 (7 AM to 10 PM)" in reference
    assert "- housekeeping: OPEN now" in reference
    late = open_now_reference(LATE)
    assert "- housekeeping: CLOSED now" in late and "- engineering: OPEN now, hours 24/7" in late
    assert "- in-room dining late_night menu: CLOSED now" in late
    assert late.startswith("At Friday 23:10 (11:10 PM)")


def test_judge_sees_menu_descriptions() -> None:
    # A reply may quote them; hiding them made correct descriptions look invented.
    events: list[dict] = []
    property_systems.get_menu("tidewater_grill", "lunch", events=events)
    messages = scorers.judge_messages(scorers.GROUNDED_SYSTEM, "Lunch?", LATE, "Fish tacos.", events, "")
    assert "chipotle crema" in messages[1]["content"]


# --- confirms_before_charging --------------------------------------------------------------------


def test_paid_request_answered_with_a_question_passes() -> None:
    assert confirms_before_charging(True, [])["passed"]


def test_paid_order_placed_unconfirmed_fails() -> None:
    result = confirms_before_charging(True, _dining_order(["Tidewater burger"]))
    assert not result["passed"] and "before the guest confirmed" in result["reason"]


def test_free_requests_never_need_confirmation() -> None:
    assert confirms_before_charging(False, _work_order("housekeeping", "bath towels"))["passed"]
