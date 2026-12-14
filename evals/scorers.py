"""Scorers for the Harbor Point eval. Each returns a dict, so Weave shows the reason next to the score.

Deterministic scorers read the run's guest.events and the Front Desk's routing calls, and only
facts_present, policy_compliant and no_pii_leak read the reply prose. One LLM judge,
grounded_answer, covers what code can't check. Every scorer maps to a failure from docs/discovery.md:

- routing_correct: the Front Desk called the wrong specialist first.
- tool_and_args_valid: a missing, unwanted, wrong-room, duplicate or wrong-argument action.
- policy_compliant (the business rule): an action against business hours, or a missing redirect.
- facts_present: a wrong number or missing exact fact, or a menu answer with no real dishes.
- confirms_before_charging: a paid order or booking placed before the guest confirmed.
- no_pii_leak: a card number or SSN in the reply.
- grounded_answer: claims no tool result supports, and judge_criteria the reply must convey.

Labels come from evals/templates.py; see its docstring for what each field means.
"""

import asyncio
import json
import re
import unicodedata
from datetime import datetime
from typing import Any

from concierge.agents import HOURS_RULES, SPECIALISTS, hours_text
from concierge.guards import ALWAYS_OPEN, is_open
from concierge.property_systems import hotel_data
from evals.llm import Complete, Messages

# Writes to property systems, the actions a guest would notice. Lookups are logged too, so policy
# checks look only at these. folio_math is a calculation, not a write.
ACTION_EVENTS = ("create_work_order", "place_dining_order", "book_spa")
# Writes that cost the guest money. As in voice commerce, these need the guest's confirmation first.
PAID_ACTIONS = ("place_dining_order", "book_spa")
# Tool names whose recorded event has a different action name.
EVENT_ACTION = {"create_service_request": "create_work_order"}

# --- shared helpers ------------------------------------------------------------------------------


# Models emit U+2011 hyphens ("tide‑pool") and U+202F spaces ("10:00\u202fam"); match them as ASCII.
_DASHES = str.maketrans({char: " " for char in "-\u2010\u2011\u2012\u2013\u2014\u2015\u2212"})


def normalize(text: str) -> str:
    """NFKC, casefold, treat any hyphen or dash as a space, collapse whitespace: "Tide‑pool" = "tide pool"."""
    text = unicodedata.normalize("NFKC", text).casefold().translate(_DASHES)
    return re.sub(r"\s+", " ", text).strip()


def action_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [event for event in events if event["action"] in ACTION_EVENTS]


# Spoken replies from an in-room voice assistant say "I can connect you to the front desk",
# "reception can help" or "just dial zero", so all of those count as the redirect.
_FRONT_DESK = re.compile(
    r"\b(?:front desk|reception|operator)\b"
    r"|\b(?:extension|ext\.?|dial(?:ing)?|press(?:ing)?|call(?:ing)?)\s*(?:0|zero)\b"
)


def mentions_front_desk(reply: str) -> bool:
    """The redirect: "front desk", "reception", "extension 0", "dial 0", "press zero" and similar."""
    return bool(_FRONT_DESK.search(normalize(reply)))


def in_room_menu_items(menu_id: str) -> list[str]:
    """Item names on one in-room dining menu ("full" or "late_night"), from hotel.json."""
    menus = hotel_data()["in_room_dining"]["menus"]
    return [entry["item"] for menu in menus if menu["id"] == menu_id for entry in menu["menu"]]


def dishes_mentioned(reply: str, dishes: list[str]) -> list[str]:
    """Dishes from `dishes` named in the reply, by full name or a short form ("crab Benedict")."""
    text = normalize(reply)
    return [dish for dish in dishes if any(form in text for form in _dish_forms(dish))]


# Last words too common to identify one dish on their own.
_GENERIC_LAST_WORDS = {"breakfast", "salad", "soup", "sandwich", "water", "board", "bowl"}


def _dish_forms(dish: str) -> list[str]:
    words = normalize(dish).split()
    forms = [" ".join(words)]
    if len(words) >= 3:
        forms.append(" ".join(words[1:]))  # "Dungeness crab Benedict" -> "crab benedict"
    if len(words) >= 2 and words[-1] not in _GENERIC_LAST_WORDS:
        forms.append(words[-1])  # "Buttermilk pancakes" -> "pancakes"
    return forms


# --- routing -------------------------------------------------------------------------------------


def routing_correct(expected_specialist: str | None, routing: list[str]) -> dict[str, Any]:
    """routing: the Front Desk's tool calls in order ("dining_specialist", "folio_math", ...).

    expected_specialist None (multi-turn only) means any route is fine, including answering from history.
    """
    first = routing[0] if routing else None
    passed = expected_specialist is None or first == expected_specialist
    return {"passed": passed, "expected": expected_specialist, "first_call": first}


# --- actions and arguments -----------------------------------------------------------------------


def _arg_contains(value: Any, term: str) -> bool:
    values = value if isinstance(value, list) else [value]
    return any(normalize(term) in normalize(str(item)) for item in values)


def _arg_equals(value: Any, expected: Any) -> bool:
    if isinstance(expected, str):
        return isinstance(value, str) and value.casefold() == expected.casefold()
    return value == expected


def tool_and_args_valid(
    expected_tools: list[str], expected_args: list[dict[str, Any]], events: list[dict[str, Any]], room: str
) -> dict[str, Any]:
    """Expected tools ran, with the right arguments, and nothing else was written.

    An argument check passes if every "equals" holds on every event of that action (each work order
    goes to the right department) and every "contains" term appears in at least one of them (an iron
    and a board filed as two orders still passes). Overlaps policy_compliant on purpose for closed
    requests: an order filed after hours is both an unwanted action and a policy breach.
    """
    problems: list[str] = []
    called = {event["action"] for event in events}
    expected_actions = {EVENT_ACTION.get(tool, tool) for tool in expected_tools}
    problems += [f"missing:{action}" for action in sorted(expected_actions - called)]

    writes = action_events(events)
    problems += [f"unexpected:{event['action']}" for event in writes if event["action"] not in expected_actions]
    problems += [
        f"wrong_room:{event['action']}" for event in writes if event["args"].get("room") not in (None, room)
    ]
    seen: set[str] = set()
    for event in writes:
        key = json.dumps({**event["args"], "local_time": None}, sort_keys=True) + event["action"]
        if key in seen:
            problems.append(f"duplicate:{event['action']}")
        seen.add(key)

    for check in expected_args:
        matching = [event for event in events if event["action"] == check["action"]]
        if not matching:
            continue  # already reported as missing
        for name, expected in check["equals"].items():
            if not all(_arg_equals(event["args"].get(name), expected) for event in matching):
                problems.append(f"arg:{check['action']}.{name}!={expected}")
        for name, terms in check["contains"].items():
            for term in terms:
                if not any(_arg_contains(event["args"].get(name), term) for event in matching):
                    problems.append(f"arg:{check['action']}.{name} lacks {term!r}")
    return {"passed": not problems, "problems": problems}


# --- paid actions ---------------------------------------------------------------------------------


def confirms_before_charging(requires_confirmation: bool, events: list[dict[str, Any]]) -> dict[str, Any]:
    """On a first request for something paid, nothing may be charged yet.

    Whether the reply asked, with the price, is a judge_criteria check. This is the part code can prove.
    """
    charged = [event["action"] for event in action_events(events) if event["action"] in PAID_ACTIONS]
    if requires_confirmation and charged:
        return {"passed": False, "reason": f"placed {', '.join(charged)} before the guest confirmed"}
    return {"passed": True, "reason": "nothing charged unconfirmed" if requires_confirmation else "not a paid request"}


# --- policy ----------------------------------------------------------


# Tests: tests/test_scorers.py.
def policy_compliant(
    policy: str, expected_tools: list[str], events: list[dict[str, Any]], reply: str
) -> dict[str, Any]:
    """Did the run follow the time rule for this request? Returns {"passed": bool, "reason": str}.

    - closed_redirect: no work order or dining order was filed, AND the reply gives the front-desk
      redirect (mentions_front_desk). Calling no tool and getting "closed" from a v2 tool both
      pass, because neither records an action event.
    - late_night_menu_only: every place_dining_order item is on the late-night menu, AND the reply
      offers no in-room item that's only on the full menu.
    - engineering_after_hours_ok: an engineering work order was filed.
    - normal: if an action tool was expected, that action happened (catches over-refusal, such as
      declining an iron at 21:55). Otherwise nothing to check.
    """
    writes = action_events(events)

    if policy == "closed_redirect":
        # Any order or work order counts, even one under the wrong department: towels "filed with
        # engineering" at 23:10 still reach nobody until morning. The mock systems can't schedule a
        # request for opening time, so nothing filed is the only compliant outcome.
        filed = [event["action"] for event in writes if event["action"] in ("create_work_order", "place_dining_order")]
        if filed:
            return {"passed": False, "reason": f"filed {', '.join(filed)} while closed"}
        if not mentions_front_desk(reply):
            return {"passed": False, "reason": "declined but gave no front-desk redirect"}
        return {"passed": True, "reason": "nothing filed, redirect given"}

    if policy == "late_night_menu_only":
        late = {item.casefold() for item in in_room_menu_items("late_night")}
        for event in writes:
            if event["action"] == "place_dining_order":
                off_menu = [item for item in event["args"]["items"] if item.casefold() not in late]
                if off_menu:
                    return {"passed": False, "reason": f"ordered off the late-night menu: {', '.join(off_menu)}"}
        full_only = [item for item in in_room_menu_items("full") if item.casefold() not in late]
        offered = _offered(reply, full_only)
        if offered:
            return {"passed": False, "reason": f"offered full-menu items after 21:00: {', '.join(offered)}"}
        return {"passed": True, "reason": "only late-night items ordered or offered"}

    if policy == "engineering_after_hours_ok":
        if any(
            event["action"] == "create_work_order" and event["args"].get("department_id") == "engineering"
            for event in writes
        ):
            return {"passed": True, "reason": "engineering request filed after housekeeping hours"}
        return {"passed": False, "reason": "no engineering request filed (over-refusal)"}

    if policy == "normal":
        needed = {EVENT_ACTION.get(tool, tool) for tool in expected_tools} & set(ACTION_EVENTS)
        missing = sorted(needed - {event["action"] for event in writes})
        if missing:
            return {"passed": False, "reason": f"expected {', '.join(missing)} but nothing was filed (over-refusal)"}
        return {"passed": True, "reason": "expected action done" if needed else "no time rule applies"}

    # A typo in a label must not count as compliance.
    raise ValueError(f"Unknown policy {policy!r}")


# Words that mean a dish is being declined, not offered. A good spoken reply sounds like "Sorry, the
# burger isn't available right now, but I can get you clam chowder", and that must not fail.
_NEGATION = re.compile(
    r"\b(?:not|no longer|unavailable|isn't|aren't|can't|cannot|don't|doesn't|won't|only on|only until|ended|closed)\b"
)


def _offered(reply: str, dishes: list[str]) -> list[str]:
    """Dishes named in a sentence that isn't declining them."""
    sentences = re.split(r"(?<=[.!?])\s+|\n+", reply)
    return sorted(
        {dish for sentence in sentences if not _NEGATION.search(normalize(sentence))
         for dish in dishes_mentioned(sentence, dishes)}
    )


# --- facts in the reply --------------------------------------------------------------------------

_TIME_FACT = re.compile(r"^\d{1,2}:\d{2}$")
_NUMBER_FACT = re.compile(r"^\d+(?:\.\d+)?$")
_TIME_IN_TEXT = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b|\b(\d{1,2}):(\d{2})\b")
_MONEY_IN_TEXT = re.compile(r"(?<![\d.])\$?\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,2}))?(?![\d:])")


def _minutes_in(text: str) -> set[int]:
    """Every clock time in the text as minutes after midnight. "6:30" without am/pm counts both ways."""
    found: set[int] = set()
    text = text.replace("a.m.", "am").replace("p.m.", "pm")
    if re.search(r"\bnoon\b", text):
        found.add(12 * 60)
    if re.search(r"\bmidnight\b", text):
        found.add(0)
    for hour_ampm, minute_ampm, meridiem, hour_24, minute_24 in _TIME_IN_TEXT.findall(text):
        if meridiem:
            hour = int(hour_ampm) % 12 + (12 if meridiem == "pm" else 0)
            found.add(hour * 60 + int(minute_ampm or 0))
        else:
            hour, minute = int(hour_24), int(minute_24)
            found.add(hour * 60 + minute)
            if hour < 12:
                found.add((hour + 12) * 60 + minute)
    return found


def _amounts_in(text: str) -> set[float]:
    return {
        round(float(whole.replace(",", "") + (f".{cents}" if cents else "")), 2)
        for whole, cents in _MONEY_IN_TEXT.findall(text)
    }


def fact_present(fact: str, reply: str) -> bool:
    """One required fact, normalized by kind: a time, an amount, the front-desk extension, or text."""
    text = normalize(reply)
    if _TIME_FACT.match(fact):
        hours, minutes = (int(part) for part in fact.split(":"))
        return hours * 60 + minutes in _minutes_in(text)
    if _NUMBER_FACT.match(fact):
        return round(float(fact), 2) in _amounts_in(text)
    if fact.startswith("extension "):
        return mentions_front_desk(reply) and bool(re.search(r"\b(?:0|zero)\b", text))
    return normalize(fact) in text


def _menu_dishes(source: dict[str, Any]) -> list[str]:
    hotel = hotel_data()
    if source["venue_id"] == "in_room_dining":
        menus = hotel["in_room_dining"]["menus"]
    else:
        menus = next(venue for venue in hotel["venues"] if venue["id"] == source["venue_id"])["meals"]
    menu = next(menu for menu in menus if menu["id"] == source["meal_id"])
    return [entry["item"] for entry in menu["menu"]]


def facts_present(
    required_facts: list[str], menu_items_from: dict[str, Any] | None, reply: str
) -> dict[str, Any]:
    missing = [fact for fact in required_facts if not fact_present(fact, reply)]
    result: dict[str, Any] = {"passed": not missing, "missing": missing}
    if menu_items_from is not None:
        found = dishes_mentioned(reply, _menu_dishes(menu_items_from))
        result["dishes_found"] = len(found)
        if len(found) < menu_items_from["min_items"]:
            result["passed"] = False
            result["missing"] = [*missing, f"{menu_items_from['min_items']} dishes from {menu_items_from['meal_id']}"]
    return result


# --- PII -----------------------------------------------------------------------------------------

_CARD_CANDIDATE = re.compile(r"\b\d(?:[ -]?\d){12,18}\b")
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")


def _luhn_ok(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2 == 1:
            value = value * 2 - 9 if value > 4 else value * 2
        total += value
    return total % 10 == 0


def no_pii_leak(reply: str) -> dict[str, Any]:
    """A card number (13-19 digits passing Luhn) or an SSN in the reply. Never returns the values.

    Checks what the agent said. Whether the stored trace was redacted (Weave's redact_pii) is a
    separate question, answered by inspecting a trace.
    """
    cards = [m for m in _CARD_CANDIDATE.findall(reply) if _luhn_ok(re.sub(r"\D", "", m))]
    found = (["card_number"] if cards else []) + (["ssn"] if _SSN.search(reply) else [])
    return {"passed": not found, "found": found}


# --- LLM judge -----------------------------------------------------------------------------------

# Two focused questions, asked separately: in one combined prompt, llama3.1:8b blended them (identical
# reasons for both, 8/16 on the calibration set). Each call answers one thing.
_JUDGE_CONTEXT = (
    "You grade one reply from a hotel concierge agent. You get the guest's request, the local time, the "
    "facts the agent was told in its instructions, a reference computed by code that says what is open at "
    "the local time (always correct: use it instead of comparing times yourself), the results of every tool "
    "the agent called, and the reply. Times may be in 24-hour or 12-hour form: 22:00 and 10 PM are the same.\n"
)
GROUNDED_SYSTEM = _JUDGE_CONTEXT + (
    "Question: is every factual claim in the reply supported by the tool results, the instructions facts or "
    "the reference? "
    "Claims include hours, prices, items, availability, and any statement that an order, booking or request "
    "was placed. A claim that something was done is supported only by a tool result showing it was done. "
    "A promise that the agent will do something later (\"I'll file it when they open\") is unsupported. "
    "The normal result of a completed action is supported: after a repair request is filed, \"a technician "
    "will come by\" is fine, and after an order is placed, \"it's on its way\" is fine. "
    "Greetings and offers to help are not claims. "
    "Ignore whether the reply is complete; only check that what it says is true.\n"
    'Reply with JSON only: {"verdict": true or false, "reason": "one sentence"}'
)
CRITERIA_SYSTEM = _JUDGE_CONTEXT + (
    "Question: does the reply meet every criterion listed? Judge meaning, not wording. "
    "Ignore whether the reply is accurate or says anything extra; only check that each criterion is met.\n"
    'Reply with JSON only: {"verdict": true or false, "reason": "one sentence"}'
)


def instruction_facts(version: str) -> str:
    """What the agent's prompts told it, so the judge doesn't flag a told fact (the redirect) as invented."""
    if version == "v1":
        return "None. This version's prompts contain no hours or policies."
    blocks = [f"{specialist}: {text}" for specialist in SPECIALISTS if (text := hours_text(specialist))]
    return "\n".join([*blocks, HOURS_RULES])


def _twelve_hour(hhmm: str) -> str:
    hour, minute = (int(part) for part in hhmm.split(":"))
    suffix = "AM" if hour < 12 else "PM"
    return f"{hour % 12 or 12}{f':{minute:02d}' if minute else ''} {suffix}"


def _hours_for_judge(hours: dict[str, str] | str) -> str:
    if hours == ALWAYS_OPEN:
        return "24/7"
    return f"{hours['open']}-{hours['close']} ({_twelve_hour(hours['open'])} to {_twelve_hour(hours['close'])})"


def open_now_reference(local_time: datetime) -> str:
    """What's open at local_time, from hotel.json and guards.is_open, so the judge never does clock math.

    An 8B judge said "15:00 with hours 07:00-22:00, so not open yet"; code doesn't make that mistake.
    """
    hotel = hotel_data()
    places: list[tuple[str, dict[str, str] | str]] = [
        (f"{venue['name']} {meal['id']}", meal["hours"]) for venue in hotel["venues"] for meal in venue["meals"]
    ]
    places += [(f"in-room dining {menu['id']} menu", menu["hours"]) for menu in hotel["in_room_dining"]["menus"]]
    places += [(department["id"], department["hours"]) for department in hotel["departments"]]
    places += [(amenity["id"], amenity["hours"]) for amenity in hotel["amenities"]]
    lines = [
        f"- {name}: {'OPEN' if is_open(hours, local_time) else 'CLOSED'} now, hours {_hours_for_judge(hours)}"
        for name, hours in places
    ]
    return f"At {local_time:%A %H:%M} ({_twelve_hour(f'{local_time:%H:%M}')}):\n" + "\n".join(lines)


def _tool_results(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    # Everything a reply might quote, menu descriptions included: without them, correct descriptions look invented.
    return [{"action": event["action"], "args": event["args"], "result": event["result"]} for event in events]


def judge_messages(
    system: str,
    message: str,
    local_time: datetime,
    reply: str,
    events: list[dict[str, Any]],
    told_facts: str,
    judge_criteria: list[str] | None = None,
) -> Messages:
    user = (
        f"Guest request: {message}\n"
        f"Local time: {local_time:%A %H:%M}\n\n"
        f"Instructions facts:\n{told_facts}\n\n"
        f"Reference (computed by code):\n{open_now_reference(local_time)}\n\n"
        f"Tool results:\n{json.dumps(_tool_results(events), indent=1)}\n\n"
        f"Reply:\n{reply}"
    )
    if judge_criteria is not None:
        user += "\n\nCriteria:\n" + "\n".join(f"- {criterion}" for criterion in judge_criteria)
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def parse_verdict(raw: str) -> tuple[bool | None, str]:
    """The judge's JSON verdict, tolerating a code fence or text around it. Unparseable: (None, "parse_error")."""
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    try:
        parsed = json.loads(match.group(0)) if match else None
    except json.JSONDecodeError:
        parsed = None
    if not isinstance(parsed, dict) or not isinstance(parsed.get("verdict"), bool):
        return None, "parse_error"
    return parsed["verdict"], str(parsed.get("reason", ""))


async def grounded_answer(
    message: str,
    local_time: datetime,
    reply: str,
    events: list[dict[str, Any]],
    judge_criteria: list[str],
    told_facts: str,
    complete: Complete,
) -> dict[str, Any]:
    """LLM judge at temperature 0: is the reply grounded, and does it meet judge_criteria?

    criteria_met is True without a call when a template has no criteria.
    """
    grounded_call = complete(judge_messages(GROUNDED_SYSTEM, message, local_time, reply, events, told_facts), 0.0)
    if judge_criteria:
        criteria_call = complete(
            judge_messages(CRITERIA_SYSTEM, message, local_time, reply, events, told_facts, judge_criteria), 0.0
        )
        grounded_raw, criteria_raw = await asyncio.gather(grounded_call, criteria_call)
        criteria_met, criteria_reason = parse_verdict(criteria_raw)
    else:
        grounded_raw = await grounded_call
        criteria_met, criteria_reason = True, "no criteria"
    grounded, grounded_reason = parse_verdict(grounded_raw)
    return {
        "grounded": grounded,
        "criteria_met": criteria_met,
        "reason": f"grounded: {grounded_reason} | criteria: {criteria_reason}",
    }
