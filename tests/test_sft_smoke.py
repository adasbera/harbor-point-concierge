import json

from spike.sft_smoke import SPECIALISTS, build_rows, routing_row


def test_row_matches_the_art_sft_format(fake_env: None) -> None:
    row = routing_row("Extra towels, please.", "service_specialist", [{"type": "function"}], 0)
    system, user, assistant = row["messages"]
    assert (system["role"], user["role"], assistant["role"]) == ("system", "user", "assistant")
    assert assistant["content"] is None  # the ART docs' format for a tool-call turn
    call = assistant["tool_calls"][0]
    assert call["function"]["name"] == "service_specialist"
    assert json.loads(call["function"]["arguments"]) == {"input": "Extra towels, please."}


def test_rows_come_from_sft_train_and_route_to_specialists(fake_env: None) -> None:
    rows = build_rows()
    assert len(rows) == 30
    routed = [row["messages"][2]["tool_calls"][0]["function"]["name"] for row in rows]
    assert set(routed) <= SPECIALISTS and len(set(routed)) == 4
    names = {tool["function"]["name"] for tool in rows[0]["tools"]}
    assert SPECIALISTS <= names
