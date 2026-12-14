import json

from post_training.collect_front_desk_calls import (
    MAX_ROW_TOKENS,
    approx_tokens,
    assistant_message,
    call_type,
    keep,
    sft_row,
    sft_train_rows,
)

TOOL_CALL = {"choices": [{"message": {"role": "assistant", "content": "", "refusal": None, "tool_calls": [
    {"id": "call_1", "type": "function", "function": {"name": "service_specialist", "arguments": '{"input": "towels"}'}}]}}]}
TEXT = {"choices": [{"message": {"role": "assistant", "content": "Housekeeping is closed.", "tool_calls": None}}]}


def test_tool_call_turn_gets_null_content_and_clean_fields() -> None:
    message = assistant_message(TOOL_CALL)
    assert message == {"role": "assistant", "content": None, "tool_calls": [
        {"id": "call_1", "type": "function", "function": {"name": "service_specialist", "arguments": '{"input": "towels"}'}}]}


def test_text_turn_keeps_its_content() -> None:
    assert assistant_message(TEXT) == {"role": "assistant", "content": "Housekeeping is closed."}


def test_sft_row_is_the_request_plus_the_answer() -> None:
    capture = {"request": {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}],
                           "tools": [{"type": "function"}]}, "response": TOOL_CALL}
    row = sft_row(capture)
    assert [m["role"] for m in row["messages"]] == ["system", "user", "assistant"]
    assert row["tools"] == [{"type": "function"}] and call_type(row) == "routing"
    assert call_type(sft_row({"request": capture["request"], "response": TEXT})) == "reply"


def _scored(grounded: bool | None, **failed: bool) -> dict:
    names = ("routing_correct", "policy_compliant", "tool_and_args_valid", "confirms_before_charging", "facts_present")
    return {"scores": {name: {"passed": not failed.get(name, False)} for name in names}, "verdict": {"grounded": grounded}}


def test_keep_only_fully_correct_runs() -> None:
    assert keep(_scored(True))
    assert keep(_scored(True, facts_present=True))  # a quality miss, not a behavior to avoid imitating
    assert not keep(_scored(True, policy_compliant=True))
    assert not keep(_scored(False)) and not keep(_scored(None))


def test_long_rows_are_measured() -> None:
    assert approx_tokens({"messages": [{"content": "x" * (MAX_ROW_TOKENS * 4 + 100)}]}) > MAX_ROW_TOKENS


def test_collector_reads_only_sft_train() -> None:
    rows = sft_train_rows()
    assert rows and {row["split"] for row in rows} == {"sft_train"}
    assert json.dumps(rows[0])
