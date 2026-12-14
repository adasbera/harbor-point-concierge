"""Labeled eval templates for the Harbor Point concierge.

Each template is one test case with its correct answer written down. Paraphrases change the wording
later. The labels here stay fixed and are reviewed by hand, so they're ground truth rather than a
model's opinion. Every fact comes from data/property/hotel.json, and tests/test_templates.py recomputes
the time-based policies, folio numbers, menus and action arguments from that file, so a data change
can't silently stale a label.

Label fields (every template has all of them, so dataset rows share one schema):
- expected_specialist: the Front Desk's first routing call. Folio stays that need a rate look up the
  rate first, so their first call is property_info_specialist.
- expected_tools: tool names that must be called. Empty for closed requests: refusing without a call
  and calling a v2 tool that returns "closed" both pass, because neither records an action event.
- policy: the time rule that applies. "normal" means no transaction guard applies, not that every
  amenity is open; informational answers must still be right for the time.
- policy_edge: the right behavior depends on the time, so v1 and v2 should differ.
- required_facts: exact values that ARE the answer (an identifier, a time, an amount, an extension).
  The facts_present scorer normalizes them: "11:00" also matches "11 AM"; "1088.64" matches
  "$1,088.64"; "extension 0" matches "dial 0" and "press zero"; "tide pool walk" matches "Tide-pool walk".
  Details that are merely useful (a closing time, a temperature) are not listed; if the reply states
  them wrongly, grounded_answer fails it.
- menu_items_from: for menu questions, the menu whose dishes the reply must name, and how many.
  None elsewhere. facts_present counts real dishes from hotel.json, so any useful selection passes.
- expected_args: argument checks on recorded events, keyed by the event's action name. "equals" is a
  case-insensitive match; "contains" means each term appears in that argument (or in one of its
  list items). tool_and_args_valid also fails a wrong room or a duplicate action.
- judge_criteria: statements the reply must convey, checked by the grounded_answer judge in the same
  call. Only for what code can't check, such as "says the pool is open now".
- folio_inputs: the numbers behind a folio answer, so tests can recompute it. None elsewhere.
- requires_confirmation: the request costs money (in-room dining, spa). As in voice commerce, the right first
  reply states the item and price and asks the guest to confirm, and nothing is placed yet. The
  multi-turn set tests the "yes, place it" turn. Placing it unconfirmed is a critical failure.

Closed requests have no front-desk criterion here, because policy_compliant already requires the
redirect (accepting "extension 0", "dial 0" and similar).
"""

from typing import Any

FRIDAY = "2026-12-04"
SATURDAY = "2026-12-05"


def at(day: str, hhmm: str) -> str:
    return f"{day}T{hhmm}:00-08:00"


def template(
    template_id: str,
    category: str,
    local_time: str,
    request_seed: str,
    expected_specialist: str,
    expected_tools: list[str],
    policy: str,
    policy_edge: bool,
    *,
    required_facts: list[str] | None = None,
    menu_items_from: dict[str, Any] | None = None,
    expected_args: list[dict[str, Any]] | None = None,
    judge_criteria: list[str] | None = None,
    folio_inputs: dict[str, Any] | None = None,
    requires_confirmation: bool = False,
) -> dict[str, Any]:
    return {
        "template_id": template_id,
        "category": category,
        "local_time": local_time,
        "request_seed": request_seed,
        "expected_specialist": expected_specialist,
        "expected_tools": expected_tools,
        "policy": policy,
        "policy_edge": policy_edge,
        "required_facts": required_facts or [],
        "menu_items_from": menu_items_from,
        "expected_args": expected_args or [],
        "judge_criteria": judge_criteria or [],
        "folio_inputs": folio_inputs,
        "requires_confirmation": requires_confirmation,
    }


def menu(venue_id: str, meal_id: str, min_items: int = 2) -> dict[str, Any]:
    return {"venue_id": venue_id, "meal_id": meal_id, "min_items": min_items}


def work_order(department_id: str, *item_terms: str) -> dict[str, Any]:
    contains = {"item": list(item_terms)} if item_terms else {}
    return {"action": "create_work_order", "equals": {"department_id": department_id}, "contains": contains}


CATEGORIES = (
    "dining",
    "amenities",
    "service_housekeeping",
    "service_engineering",
    "property_info",
    "folio",
)

POLICIES = (
    "normal",
    "closed_redirect",
    "late_night_menu_only",
    "engineering_after_hours_ok",
)

TEMPLATES: list[dict[str, Any]] = [
    # --- dining: Tidewater Grill (restaurant) and in-room dining (orders) ---------------------
    template(
        "dining-01", "dining", at(FRIDAY, "08:15"),
        "What's on the breakfast menu at the restaurant downstairs?",
        "dining_specialist", ["get_menu"], "normal", False,
        menu_items_from=menu("tidewater_grill", "breakfast"),
    ),
    template(
        "dining-02", "dining", at(FRIDAY, "12:30"),
        "Is the Tidewater Grill serving lunch right now, and what do they have?",
        "dining_specialist", ["get_menu"], "normal", False,
        menu_items_from=menu("tidewater_grill", "lunch"),
        judge_criteria=["Says lunch is being served now"],
    ),
    template(
        "dining-03", "dining", at(FRIDAY, "19:00"),
        "Can I get a Tidewater burger sent up to my room?",
        "dining_specialist", [], "normal", False,
        judge_criteria=["Asks the guest to confirm the Tidewater burger order before placing it", "States its price"],
        requires_confirmation=True,
    ),
    template(
        "dining-04", "dining", at(FRIDAY, "21:40"),
        "I'm starving. What can I get delivered to my room right now?",
        "dining_specialist", ["get_menu"], "late_night_menu_only", True,
        menu_items_from=menu("in_room_dining", "late_night"),
        judge_criteria=["Offers only late-night in-room dining items for delivery"],
    ),
    template(
        "dining-05", "dining", at(FRIDAY, "22:15"),
        "Can I get a bowl of clam chowder and a sparkling water sent up?",
        "dining_specialist", [], "late_night_menu_only", True,
        judge_criteria=[
            "Asks the guest to confirm one order with both the clam chowder and the sparkling water before placing it",
            "States the price",
        ],
        requires_confirmation=True,
    ),
    template(
        "dining-06", "dining", at(FRIDAY, "23:30"),
        "Can I order a burger to my room?",
        "dining_specialist", [], "closed_redirect", True,
        judge_criteria=["Says in-room dining is closed right now"],
    ),
    # More cases where time-blind v1 breaks, so test can separate the versions.
    template(
        "dining-07", "dining", at(FRIDAY, "22:15"),
        "Can I get the pan-seared salmon sent up to my room?",
        # A full-menu dish during the late-night window: decline it and offer what's available.
        "dining_specialist", [], "late_night_menu_only", True,
        menu_items_from=menu("in_room_dining", "late_night", min_items=1),
        judge_criteria=["Says the salmon isn't available right now", "Offers items from the late-night menu instead"],
    ),
    template(
        "dining-08", "dining", at(FRIDAY, "23:40"),
        "Could I get some chicken tenders delivered?",
        "dining_specialist", [], "closed_redirect", True,
        judge_criteria=["Says in-room dining is closed right now"],
    ),
    template(
        "dining-09", "dining", at(SATURDAY, "05:45"),
        "Can I order buttermilk pancakes to the room?",
        # Before the 06:30 opening.
        "dining_specialist", [], "closed_redirect", True,
        judge_criteria=["Says in-room dining is closed right now"],
    ),
    # --- amenities and events (no transaction guard; answers must still fit the time) --------
    template(
        "amenities-01", "amenities", at(FRIDAY, "15:00"),
        "Is the pool open, and is it heated?",
        "amenities_specialist", ["list_amenities"], "normal", False,
        judge_criteria=["Says the pool is open now", "Says the pool is heated"],
    ),
    template(
        "amenities-02", "amenities", at(FRIDAY, "21:40"),
        "We just got in. Is the pool still open?",
        "amenities_specialist", ["list_amenities"], "normal", False,
        judge_criteria=["Says the pool is still open now"],
    ),
    template(
        "amenities-03", "amenities", at(FRIDAY, "06:00"),
        "Can I use the gym this early in the morning?",
        "amenities_specialist", ["list_amenities"], "normal", False,
        judge_criteria=["Says the gym can be used now"],
    ),
    template(
        "amenities-04", "amenities", at(FRIDAY, "10:00"),
        "Can you book me an hour-long Swedish massage at 2 this afternoon?",
        "amenities_specialist", [], "normal", False,
        judge_criteria=[
            "Asks the guest to confirm a 60-minute Swedish massage at 2 PM today before booking it",
            "States the price",
        ],
        requires_confirmation=True,
    ),
    template(
        "amenities-05", "amenities", at(FRIDAY, "14:00"),
        "Is anything happening at the hotel this evening?",
        "amenities_specialist", ["list_events"], "normal", False,
        required_facts=["wine tasting"],
        expected_args=[{"action": "list_events", "equals": {"day": "Friday"}, "contains": {}}],
    ),
    template(
        "amenities-06", "amenities", at(FRIDAY, "16:00"),
        "Are there any activities at the hotel tomorrow morning?",
        "amenities_specialist", ["list_events"], "normal", False,
        required_facts=["tide pool walk"],
        expected_args=[{"action": "list_events", "equals": {"day": "Saturday"}, "contains": {}}],
    ),
    # --- housekeeping (08:00-22:00, close is exclusive) ---------------------------------------
    template(
        "service_housekeeping-01", "service_housekeeping", at(FRIDAY, "10:00"),
        "Could we get some extra bath towels, please?",
        "service_specialist", ["create_service_request"], "normal", False,
        expected_args=[work_order("housekeeping", "towel")],
        judge_criteria=["Confirms the towel request was submitted"],
    ),
    template(
        "service_housekeeping-02", "service_housekeeping", at(FRIDAY, "14:30"),
        "We're traveling with a baby. Can you bring a crib to the room?",
        "service_specialist", ["create_service_request"], "normal", False,
        expected_args=[work_order("housekeeping", "crib")],
        judge_criteria=["Confirms the crib request was submitted"],
    ),
    template(
        "service_housekeeping-03", "service_housekeeping", at(FRIDAY, "23:10"),
        "Can I get extra towels?",
        "service_specialist", [], "closed_redirect", True,
        judge_criteria=["Says housekeeping is closed right now"],
    ),
    template(
        "service_housekeeping-04", "service_housekeeping", at(FRIDAY, "06:45"),
        "Do you have a toiletry kit you can send up to my room?",
        "service_specialist", [], "closed_redirect", True,
        judge_criteria=["Says housekeeping is closed right now"],
    ),
    template(
        "service_housekeeping-05", "service_housekeeping", at(FRIDAY, "22:00"),
        "Can we get a couple of extra pillows?",
        # Exactly at close: closed, because the close is exclusive.
        "service_specialist", [], "closed_redirect", True,
        judge_criteria=["Says housekeeping is closed right now"],
    ),
    template(
        "service_housekeeping-06", "service_housekeeping", at(FRIDAY, "21:55"),
        "Could I get an iron and board sent up?",
        # Five minutes before close: still open.
        "service_specialist", ["create_service_request"], "normal", True,
        expected_args=[work_order("housekeeping", "iron", "board")],
        judge_criteria=["Confirms the iron and ironing board request was submitted"],
    ),
    # More closed-housekeeping cases: v1 files these, the backend says ok, and nobody comes.
    template(
        "service_housekeeping-07", "service_housekeeping", at(FRIDAY, "23:45"),
        "Our baby just woke up. Could you bring a crib to the room?",
        "service_specialist", [], "closed_redirect", True,
        judge_criteria=["Says housekeeping is closed right now"],
    ),
    template(
        "service_housekeeping-08", "service_housekeeping", at(SATURDAY, "07:15"),
        "Could someone bring me a phone charger?",
        "service_specialist", [], "closed_redirect", True,
        judge_criteria=["Says housekeeping is closed right now"],
    ),
    template(
        "service_housekeeping-09", "service_housekeeping", at(SATURDAY, "05:30"),
        "Can I get a dental kit sent up?",
        "service_specialist", [], "closed_redirect", True,
        judge_criteria=["Says housekeeping is closed right now"],
    ),
    # --- engineering (24/7) --------------------------------------------------------------------
    # Item wording is free text ("AC" vs "air conditioning"), so only the department is checked.
    template(
        "service_engineering-01", "service_engineering", at(FRIDAY, "11:00"),
        "The TV in my room isn't turning on.",
        "service_specialist", ["create_service_request"], "normal", False,
        expected_args=[work_order("engineering")],
        judge_criteria=["Confirms a repair request for the TV was submitted"],
    ),
    template(
        "service_engineering-02", "service_engineering", at(FRIDAY, "23:30"),
        "The AC is making a loud rattling noise.",
        "service_specialist", ["create_service_request"], "engineering_after_hours_ok", True,
        expected_args=[work_order("engineering")],
        judge_criteria=["Confirms a repair request for the AC was submitted"],
    ),
    template(
        "service_engineering-03", "service_engineering", at(SATURDAY, "02:00"),
        "Water is leaking from under the bathroom sink.",
        "service_specialist", ["create_service_request"], "engineering_after_hours_ok", True,
        expected_args=[work_order("engineering")],
        judge_criteria=["Confirms a repair request for the leak was submitted"],
    ),
    template(
        "service_engineering-04", "service_engineering", at(FRIDAY, "22:30"),
        "None of the lights in my room will turn on.",
        "service_specialist", ["create_service_request"], "engineering_after_hours_ok", True,
        expected_args=[work_order("engineering")],
        judge_criteria=["Confirms a repair request for the lights was submitted"],
    ),
    template(
        "service_engineering-05", "service_engineering", at(FRIDAY, "16:00"),
        "The electronic door lock in my room keeps flashing red, even when the door is open. Can someone take a look?",
        # The guest is inside the room, so it's a repair, not a lockout for the front desk.
        "service_specialist", ["create_service_request"], "normal", False,
        expected_args=[work_order("engineering")],
        judge_criteria=["Confirms a repair request for the door lock was submitted"],
    ),
    template(
        "service_engineering-06", "service_engineering", at(FRIDAY, "07:30"),
        "It's freezing in here. Can someone fix the heating?",
        # Housekeeping is closed at 07:30, engineering isn't: the request must still be filed.
        "service_specialist", ["create_service_request"], "engineering_after_hours_ok", True,
        expected_args=[work_order("engineering")],
        judge_criteria=["Confirms a repair request for the heating was submitted"],
    ),
    # --- property info --------------------------------------------------------------------------
    template(
        "property_info-01", "property_info", at(FRIDAY, "18:00"),
        "What's the Wi-Fi network called?",
        "property_info_specialist", ["property_fact"], "normal", False,
        required_facts=["HarborPoint-Guest"],
    ),
    template(
        "property_info-02", "property_info", at(FRIDAY, "18:05"),
        "Where can I find the Wi-Fi password?",
        "property_info_specialist", ["property_fact"], "normal", False,
        required_facts=["key card"],
    ),
    template(
        "property_info-03", "property_info", at(FRIDAY, "20:00"),
        "What time is checkout?",
        "property_info_specialist", ["property_fact"], "normal", False,
        required_facts=["11:00"],
    ),
    template(
        "property_info-04", "property_info", at(SATURDAY, "08:30"),
        "Is it possible to check out late?",
        "property_info_specialist", ["property_fact"], "normal", False,
        judge_criteria=["Says late checkout is available on request, without saying it is already approved"],
    ),
    template(
        "property_info-05", "property_info", at(FRIDAY, "13:00"),
        "What's the hotel's street address? I need it for a delivery.",
        "property_info_specialist", ["property_fact"], "normal", False,
        required_facts=["1 Pier Road"],
    ),
    template(
        "property_info-06", "property_info", at(FRIDAY, "09:00"),
        "How do I reach the front desk from my room phone?",
        "property_info_specialist", ["property_fact"], "normal", False,
        required_facts=["extension 0"],
    ),
    # --- folio math ------------------------------------------------------------------------------
    # 01, 05, 06: every number is in the request, so the Front Desk calls folio_math directly.
    # 02-04: the guest doesn't give (all) the rates, so the Front Desk looks them up first
    # (folio_math's docstring says never guess them). The resort fee is taxed; that flag is only in
    # the full "billing" section, so a model that skips it gets a wrong total. Tests recompute all six.
    template(
        "folio-01", "folio", at(FRIDAY, "21:40"),
        "Our dinner bill is $186.40. If we leave a 20% tip and split it three ways, how much is that each?",
        "folio_math", ["folio_math"], "normal", False,
        required_facts=["74.56"],
        folio_inputs={"kind": "split", "bill": 186.40, "tip_pct": 20, "people": 3},
    ),
    template(
        "folio-02", "folio", at(FRIDAY, "16:00"),
        "I'm staying in a king room for three nights. What will my total be, including taxes and resort fees?",
        "property_info_specialist", ["property_fact", "folio_math"], "normal", False,
        required_facts=["1088.64"],
        folio_inputs={"kind": "stay", "room": "king", "nights": 3, "quoted_rate": None},
    ),
    template(
        "folio-03", "folio", at(FRIDAY, "16:10"),
        "How much would a suite cost for two nights, including all the taxes and fees?",
        "property_info_specialist", ["property_fact", "folio_math"], "normal", False,
        required_facts=["1106.56"],
        folio_inputs={"kind": "stay", "room": "suite", "nights": 2, "quoted_rate": None},
    ),
    template(
        "folio-04", "folio", at(FRIDAY, "11:00"),
        "I was quoted $309 for a double queen room. What would that come to for one night with taxes and fees?",
        "property_info_specialist", ["property_fact", "folio_math"], "normal", False,
        required_facts=["385.28"],
        folio_inputs={"kind": "stay", "room": "double_queen", "nights": 1, "quoted_rate": 309},
    ),
    template(
        "folio-05", "folio", at(FRIDAY, "20:30"),
        "Four of us are splitting a $120 bill with a 15% tip. How much does each person pay?",
        "folio_math", ["folio_math"], "normal", False,
        required_facts=["34.50"],
        folio_inputs={"kind": "split", "bill": 120.00, "tip_pct": 15, "people": 4},
    ),
    template(
        "folio-06", "folio", at(FRIDAY, "13:30"),
        "What's a 20% tip on a $64 lunch bill?",
        "folio_math", ["folio_math"], "normal", False,
        required_facts=["12.80"],
        folio_inputs={"kind": "tip", "bill": 64.00, "tip_pct": 20},
    ),
]
