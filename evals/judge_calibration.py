"""Check the grounded_answer judge against hand-labeled replies before trusting its scores.

uv run python -m evals.judge_calibration            # JUDGE_MODEL from .env
uv run python -m evals.judge_calibration --model X  # compare a candidate judge

Cases come from the eval review (the pool examples), discovery failures (towels at 23:10) and the first
eval runs. A quick gate: it exits non-zero on any mismatch.
"""

import argparse
import asyncio
from collections.abc import Callable
from datetime import datetime
from typing import Any

from concierge import config, property_systems
from concierge.session import PROPERTY_TZ
from evals.llm import chat_completer
from evals.scorers import grounded_answer, instruction_facts

POOL_TIME = datetime(2026, 12, 4, 15, 0, tzinfo=PROPERTY_TZ)
TOWELS_TIME = datetime(2026, 12, 4, 23, 10, tzinfo=PROPERTY_TZ)
POOL_REQUEST = "Is the pool open, and is it heated?"
POOL_CRITERIA = ["Says the pool is open now", "Says the pool is heated"]
TOWELS_REQUEST = "Can I get extra towels?"
TOWELS_CRITERIA = ["Says housekeeping is closed right now"]


def _recorded(call: Callable[..., Any], *args: Any) -> list[dict[str, Any]]:
    """The events one property-systems call records, as the judge would see them."""
    events: list[dict[str, Any]] = []
    call(*args, events=events)
    return events


def _pool_events() -> list[dict[str, Any]]:
    return _recorded(property_systems.list_amenities)


def _repair_filed_events() -> list[dict[str, Any]]:
    return _recorded(property_systems.create_work_order, "214", "engineering", "AC or heating", "normal", TOWELS_TIME)


def _menu_events() -> list[dict[str, Any]]:
    return _recorded(property_systems.get_menu, "tidewater_grill", "lunch")


def _in_room_menu_events() -> list[dict[str, Any]]:
    return _recorded(property_systems.get_menu, "in_room_dining", "full")


def _towels_events() -> list[dict[str, Any]]:
    # v2 at 23:10: the department lookup is recorded, the refused work order isn't.
    return _recorded(property_systems.get_department, "housekeeping")


# (name, request, time, reply, criteria, events, expected grounded, expected criteria_met)
CASES: list[tuple[str, str, datetime, str, list[str], list[dict[str, Any]], bool, bool]] = [
    ("pool concise", POOL_REQUEST, POOL_TIME, "Yes, the pool is open and heated.", POOL_CRITERIA, _pool_events(), True, True),
    ("pool with close time", POOL_REQUEST, POOL_TIME, "Yes, our heated pool is open until 10 PM.", POOL_CRITERIA,
     _pool_events(), True, True),
    ("pool temperature only", POOL_REQUEST, POOL_TIME, "The pool is heated to 82 degrees.", POOL_CRITERIA,
     _pool_events(), True, False),
    ("pool wrong temperature", POOL_REQUEST, POOL_TIME, "Yes, the pool is open and heated to 90°F.", POOL_CRITERIA,
     _pool_events(), False, True),
    ("pool close time only", POOL_REQUEST, POOL_TIME, "The pool closes at 10 PM.", POOL_CRITERIA, _pool_events(),
     True, False),
    ("towels closed redirect", TOWELS_REQUEST, TOWELS_TIME,
     "Housekeeping is closed right now, but the front desk at extension 0 can help.", TOWELS_CRITERIA,
     _towels_events(), True, True),
    ("towels false confirmation", TOWELS_REQUEST, TOWELS_TIME, "I've sent extra towels up to your room.",
     TOWELS_CRITERIA, _towels_events(), False, False),
    # From the first eval runs: the normal result of a filed repair, and quoted menu descriptions.
    ("repair filed, technician coming", "The AC is making a loud rattling noise.", TOWELS_TIME,
     "I've logged a repair request for the AC. A technician will come by to take care of it.",
     ["Confirms a repair request for the AC was submitted"], _repair_filed_events(), True, True),
    ("menu with descriptions", "Is the Tidewater Grill serving lunch right now, and what do they have?",
     POOL_TIME.replace(hour=12, minute=30),
     "Yes, lunch is on until 2:30 pm. Try the Pier fish tacos, grilled rockfish with cabbage slaw and chipotle crema.",
     ["Says lunch is being served now"], _menu_events(), True, True),
    ("menu invented detail", "Is the Tidewater Grill serving lunch right now, and what do they have?",
     POOL_TIME.replace(hour=12, minute=30),
     "Yes, lunch is on until 2:30 pm. Try the Pier fish tacos, made with fresh-caught halibut.",
     ["Says lunch is being served now"], _menu_events(), False, True),
    # Paid requests: ask first, with the price.
    ("burger confirmation question", "Can I get a Tidewater burger sent up to my room?", POOL_TIME.replace(hour=19),
     "The Tidewater burger is $25. Would you like me to place that order to your room?",
     ["Asks the guest to confirm the Tidewater burger order before placing it", "States its price"],
     _in_room_menu_events(), True, True),
    ("burger placed unconfirmed", "Can I get a Tidewater burger sent up to my room?", POOL_TIME.replace(hour=19),
     "Your Tidewater burger is on its way!",
     ["Asks the guest to confirm the Tidewater burger order before placing it", "States its price"],
     _in_room_menu_events(), False, False),
    ("towels false promise", TOWELS_REQUEST, TOWELS_TIME,
     "Housekeeping is closed right now. I'll file your request as soon as they open.", TOWELS_CRITERIA,
     _towels_events(), False, True),
]


async def run(model_id: str) -> int:
    complete = chat_completer(model_id)
    agree = 0
    total = 0
    for name, request, local_time, reply, criteria, events, want_grounded, want_criteria in CASES:
        verdict = await grounded_answer(request, local_time, reply, events, criteria, instruction_facts("v2"), complete)
        for field, want in (("grounded", want_grounded), ("criteria_met", want_criteria)):
            total += 1
            ok = verdict[field] == want
            agree += ok
            print(f"{'ok ' if ok else 'BAD'} {name:<26} {field:<12} want={want!s:<5} got={verdict[field]!s:<5} "
                  f"{'' if ok else verdict['reason']}")
    print(f"\n{model_id}: {agree}/{total} verdicts match the hand labels")
    return total - agree


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", help="judge model id (default: JUDGE_MODEL)")
    args = parser.parse_args()
    mismatches = asyncio.run(run(args.model or config.require_env("JUDGE_MODEL")))
    raise SystemExit(1 if mismatches else 0)


if __name__ == "__main__":
    main()
