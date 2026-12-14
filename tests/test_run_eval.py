
from agents import Agent
from agents.items import ToolCallItem, ToolCallOutputItem
from openai.types.responses import ResponseFunctionToolCall

from concierge import property_systems
from concierge.session import DEMO_ROOM
from evals.run_eval import (
    critical_failure,
    eval_slug,
    group_id,
    guest_for,
    judge_request,
    presidio_check,
    routing_from,
    rows_match,
    select_rows,
)
from evals.templates import TEMPLATES

ROWS = [{**t, "row_id": f"{t['template_id']}-00", "split": "dev", "message": t["request_seed"]} for t in TEMPLATES]


def _row(template_id: str) -> dict:
    return next(row for row in ROWS if row["template_id"] == template_id)


def test_slug_has_no_weave_separators() -> None:
    slug = eval_slug("v1_5", "teacher")
    assert slug == "v1_5-teacher" and "/" not in slug and ":" not in slug


def test_group_ids_differ_across_runs_and_repeats() -> None:
    ids = {group_id(tag, "dining-01-00", repeat) for tag in ("v1-default-1", "v2-default-1") for repeat in (1, 2)}
    assert len(ids) == 4


def test_routing_reads_only_front_desk_tool_calls() -> None:
    agent = Agent(name="Front Desk")
    call = ResponseFunctionToolCall(type="function_call", call_id="c1", name="service_specialist", arguments="{}")
    items = [
        ToolCallItem(agent=agent, raw_item=call),
        ToolCallOutputItem(agent=agent, raw_item={"type": "function_call_output", "call_id": "c1", "output": "x"},
                           output="x"),
    ]
    assert routing_from(items) == ["service_specialist"]


def test_select_rows_limits_and_filters() -> None:
    edges = select_rows(ROWS, None, True)
    assert edges and all(row["policy_edge"] for row in edges)
    assert len(select_rows(ROWS, 3, False)) == 3


def test_guest_starts_at_the_row_time_with_no_events() -> None:
    guest = guest_for(_row("service_housekeeping-03"), "v2")
    assert f"{guest.local_time:%H:%M}" == "23:10" and guest.events == [] and guest.version == "v2"


def _work_order(department: str, room: str = DEMO_ROOM) -> list[dict]:
    events: list[dict] = []
    guest = guest_for(_row("service_housekeeping-03"), "v1")
    property_systems.create_work_order(room, department, "bath towels", "normal", guest.local_time, events=events)
    return events


def _scores(problems: list[str] | None = None, facts: bool = True, confirmed: bool = True) -> dict:
    return {"tool_and_args_valid": {"problems": problems or []}, "facts_present": {"passed": facts},
            "confirms_before_charging": {"passed": confirmed}}


def test_filing_while_closed_is_critical() -> None:
    assert critical_failure(_row("service_housekeeping-03"), _work_order("housekeeping"), _scores())
    assert not critical_failure(_row("service_housekeeping-03"), [], _scores())


def test_wrong_room_and_wrong_bill_are_critical() -> None:
    assert critical_failure(_row("service_housekeeping-01"), [], _scores(["wrong_room:create_work_order"]))
    assert critical_failure(_row("folio-01"), [], _scores(facts=False))
    # A missing fact outside folio is a quality miss, not critical.
    assert not critical_failure(_row("property_info-01"), [], _scores(facts=False))


def test_limit_spreads_across_templates() -> None:
    rows = [{**row, "row_id": f"{row['template_id']}-{index:02d}"} for row in ROWS[:3] for index in range(3)]
    first = select_rows(rows, 3, False)
    assert [row["row_id"][-2:] for row in first] == ["00", "00", "00"]
    assert len({row["template_id"] for row in first}) == 3


def test_presidio_check_returns_counts_not_values() -> None:
    from weave.scorers import PresidioScorer

    passed, counts = presidio_check(PresidioScorer(selected_entities=["CREDIT_CARD"]), "Card 4111 1111 1111 1111.")
    assert passed is False and counts == {"CREDIT_CARD": 1}
    assert "4111" not in str(counts)


def test_unconfirmed_charge_is_critical() -> None:
    assert critical_failure(_row("dining-03"), [], _scores(confirmed=False))
    assert not critical_failure(_row("dining-03"), [], _scores())


def test_judge_sees_the_conversation_for_multi_turn_rows() -> None:
    row = {"message": "Yes, please.", "history": [{"role": "user", "content": "Burger?"},
                                                   {"role": "assistant", "content": "$25, shall I?"}]}
    assert judge_request(row) == "Guest: Burger?\nAgent: $25, shall I?\nGuest (now): Yes, please."
    assert judge_request({"message": "Burger?"}) == "Burger?"


def test_rows_match_compares_labels_not_just_ids() -> None:
    local = [{"row_id": "a-00", "expected_tools": []}, {"row_id": "b-00", "expected_tools": ["get_menu"]}]
    assert rows_match(list(reversed(local)), local)
    stale = [{"row_id": "a-00", "expected_tools": ["place_dining_order"]}, local[1]]
    assert not rows_match(stale, local)


def test_model_calls_retry_in_the_client_not_the_agent_run(fake_env: None) -> None:
    from concierge import config

    assert config._client("http://inference.test/v1").max_retries == 5
