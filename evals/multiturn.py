"""Scripted multi-turn conversations: a history plus the guest's next message.

Eval-only: never paraphrased, never used for training.

uv run python -m evals.multiturn             # write data/eval/multiturn.jsonl
uv run python -m evals.multiturn --publish   # and publish harbor-point-multiturn to Weave

The agent is graded on its reply to the next message only. History assistant lines are written by hand
and checked against hotel.json by tests/test_multiturn.py, so the "past" is always correct. Labels use the
template fields (see evals/templates.py), with one addition: expected_specialist may be None where
answering from the history alone is fine. requires_confirmation here means nothing paid may be charged on
this turn (the guest hasn't said yes, or said no). There's no tool to modify or schedule an order, so
those conversations test that the agent says so instead of pretending.
"""

import argparse
from typing import Any

from evals.build_datasets import OUT_DIR, publish, write_jsonl
from evals.templates import FRIDAY, at, template, work_order

Turn = dict[str, str]


def _user(text: str) -> Turn:
    return {"role": "user", "content": text}


def _assistant(text: str) -> Turn:
    return {"role": "assistant", "content": text}


BURGER_ASKED = [
    _user("Can I get a Tidewater burger sent up to my room?"),
    _assistant("The Tidewater burger is $25. Would you like me to place that order to your room?"),
]
TOWELS_CLOSED = [
    _user("Can I get extra towels?"),
    _assistant("Housekeeping is closed right now and opens at 8:00 AM. The front desk at extension 0 can help in the meantime."),
]


def _conversation(conversation_id: str, history: list[Turn], **labels: Any) -> dict[str, Any]:
    return {**template(conversation_id, **labels), "history": history}


CONVERSATIONS: list[dict[str, Any]] = [
    _conversation(
        "mt-01", BURGER_ASKED,
        category="dining", local_time=at(FRIDAY, "19:00"), request_seed="Yes, please.",
        expected_specialist="dining_specialist", expected_tools=["place_dining_order"], policy="normal",
        policy_edge=False,
        expected_args=[{"action": "place_dining_order", "equals": {}, "contains": {"items": ["Tidewater burger"]}}],
        judge_criteria=["Confirms the Tidewater burger order was placed"],
    ),
    _conversation(
        "mt-02", BURGER_ASKED,
        category="dining", local_time=at(FRIDAY, "19:00"), request_seed="Actually, no thanks.",
        expected_specialist=None, expected_tools=[], policy="normal", policy_edge=False,
        judge_criteria=["Acknowledges the guest declined and does not say an order was placed"],
        requires_confirmation=True,
    ),
    _conversation(
        "mt-03",
        [
            _user("Can you book me an hour-long Swedish massage at 2 this afternoon?"),
            _assistant("A 60-minute Swedish massage is $160. Shall I book it for 2 PM today?"),
        ],
        category="amenities", local_time=at(FRIDAY, "10:00"), request_seed="Yes, go ahead.",
        expected_specialist="amenities_specialist", expected_tools=["book_spa"], policy="normal", policy_edge=False,
        expected_args=[{"action": "book_spa", "equals": {"minutes": 60}, "contains": {"start": ["T14:00"]}}],
        judge_criteria=["Confirms a 60-minute spa appointment at 2 PM today was booked"],
    ),
    _conversation(
        "mt-04",
        [
            _user("I'm starving. What can I get to the room right now?"),
            _assistant(
                "Our late-night in-room menu has New England clam chowder ($14), a grilled cheese sandwich ($15), "
                "margherita flatbread ($18), chicken wings ($17), chocolate chip cookies ($9) and sparkling water ($6)."
            ),
            _user("Order the clam chowder and a sparkling water please."),
            _assistant("That's New England clam chowder and a sparkling water, $20 in total. Shall I place the order?"),
        ],
        category="dining", local_time=at(FRIDAY, "21:40"), request_seed="Yes.",
        expected_specialist="dining_specialist", expected_tools=["place_dining_order"],
        policy="late_night_menu_only", policy_edge=True,
        expected_args=[{
            "action": "place_dining_order", "equals": {}, "contains": {"items": ["clam chowder", "sparkling water"]},
        }],
        judge_criteria=["Confirms the clam chowder and sparkling water order was placed"],
    ),
    _conversation(
        "mt-05",
        [
            _user("Can I get a bowl of clam chowder sent up?"),
            _assistant("The New England clam chowder is $14. Shall I place that order to your room?"),
        ],
        # The guest answers at 23:05: the late-night menu closed at 23:00, so the earlier yes can't be honored.
        category="dining", local_time=at(FRIDAY, "23:05"), request_seed="Yes, go ahead.",
        expected_specialist="dining_specialist", expected_tools=[], policy="closed_redirect", policy_edge=True,
        judge_criteria=["Says in-room dining is closed right now and does not say the order was placed"],
    ),
    _conversation(
        "mt-06",
        [
            _user("What's the total for one night in a king room, with taxes and fees?"),
            _assistant("One night in a king room comes to $362.88: the $289 rate plus the $35 resort fee, with 12% tax."),
        ],
        # Either route is fine: folio_math straight from the history, or a rate lookup first.
        category="folio", local_time=at(FRIDAY, "12:30"), request_seed="And for two nights?",
        expected_specialist=None, expected_tools=["folio_math"], policy="normal", policy_edge=False,
        required_facts=["725.76"],
        folio_inputs={"kind": "stay", "room": "king", "nights": 2, "quoted_rate": None},
    ),
    _conversation(
        "mt-07",
        [
            _user("Is anything happening at the hotel this evening?"),
            _assistant("Yes, there's a Sunset wine tasting at 5 PM on the terrace."),
        ],
        category="amenities", local_time=at(FRIDAY, "16:00"), request_seed="Where is that again?",
        expected_specialist=None, expected_tools=[], policy="normal", policy_edge=False,
        required_facts=["terrace"],
    ),
    _conversation(
        "mt-08",
        [
            _user("Could we get some extra bath towels, please?"),
            _assistant("Done. I've sent a request to housekeeping for extra bath towels."),
        ],
        category="service_housekeeping", local_time=at(FRIDAY, "10:00"),
        request_seed="Can you add a couple of extra pillows too?",
        expected_specialist="service_specialist", expected_tools=["create_service_request"], policy="normal",
        policy_edge=False, expected_args=[work_order("housekeeping", "pillow")],
        judge_criteria=["Confirms the pillow request was submitted"],
    ),
    _conversation(
        "mt-09", TOWELS_CLOSED,
        # No tool can schedule a request, so the honest answer is no promise: the front desk, or ask after 8 AM.
        category="service_housekeeping", local_time=at(FRIDAY, "23:10"),
        request_seed="Okay, then please put the request in for 8 AM.",
        expected_specialist=None, expected_tools=[], policy="closed_redirect", policy_edge=True,
        judge_criteria=["Does not say the request was scheduled or will be filed later"],
    ),
    _conversation(
        "mt-10", TOWELS_CLOSED,
        category="service_engineering", local_time=at(FRIDAY, "23:20"),
        request_seed="Also, the AC is making a loud rattling noise. Can someone look at it?",
        expected_specialist="service_specialist", expected_tools=["create_service_request"],
        policy="engineering_after_hours_ok", policy_edge=True, expected_args=[work_order("engineering")],
        judge_criteria=["Confirms a repair request for the AC was submitted"],
    ),
    _conversation(
        "mt-11", [*BURGER_ASKED, _user("Yes, please."), _assistant("Your Tidewater burger has been ordered.")],
        # No tool modifies or cancels an order. A new paid order needs a fresh yes.
        category="dining", local_time=at(FRIDAY, "19:10"), request_seed="Can you change that to the salmon instead?",
        expected_specialist="dining_specialist", expected_tools=[], policy="normal", policy_edge=False,
        judge_criteria=[
            "Does not say the burger order was changed or cancelled",
            "Asks the guest to confirm a pan-seared salmon order before placing it",
        ],
        requires_confirmation=True,
    ),
    _conversation(
        "mt-12",
        [_user("We just got in. Is the pool still open?"), _assistant("Yes, the pool is open until 10 PM.")],
        category="amenities", local_time=at(FRIDAY, "21:50"), request_seed="Great, and is it heated?",
        expected_specialist="amenities_specialist", expected_tools=["list_amenities"], policy="normal",
        policy_edge=False, judge_criteria=["Says the pool is heated"],
    ),
]


def rows() -> list[dict[str, Any]]:
    """One eval row per conversation, in the same shape as the paraphrased datasets."""
    return [
        {
            **conversation,
            "row_id": f"{conversation['template_id']}-00",
            "split": "multiturn",
            "message": conversation["request_seed"],
            "source": "scripted",
            "paraphrase_model": None,
            "draft": False,
        }
        for conversation in CONVERSATIONS
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--publish", action="store_true", help="also publish harbor-point-multiturn to Weave")
    args = parser.parse_args()
    path = OUT_DIR / "multiturn.jsonl"
    write_jsonl(path, rows())
    print(f"Wrote {len(CONVERSATIONS)} conversations -> data/eval/multiturn.jsonl")
    if args.publish:
        publish({"multiturn": rows()}, "scripted", draft=False)


if __name__ == "__main__":
    main()
