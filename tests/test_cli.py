"""CLI memory behavior. Uses a temporary SQLite file and never calls a model."""

import asyncio
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from concierge import cli


def user_items(count: int) -> list[dict[str, Any]]:
    return [{"role": "user", "content": f"message {index}"} for index in range(count)]


def stored(memory: Any) -> list[dict[str, Any]]:
    return asyncio.run(memory.get_items())


def test_conversation_id_is_one_per_stay() -> None:
    assert cli.conversation_id("harbor_point", "214", "demo") == "harbor_point-214-demo"


def test_history_capped_at_last_20_items(tmp_path: Path) -> None:
    memory = cli.open_memory("harbor_point-214-cap", tmp_path / "sessions.db")
    asyncio.run(memory.add_items(user_items(30)))
    history = stored(memory)
    assert len(history) == cli.HISTORY_LIMIT == 20
    assert history[0]["content"] == "message 10"
    assert history[-1]["content"] == "message 29"


def test_checkout_clears_only_this_stay(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_path = tmp_path / "sessions.db"
    monkeypatch.setattr(cli, "SESSIONS_DB", db_path)

    def no_weave(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("checkout must not start tracing")

    monkeypatch.setattr(cli.config, "init_weave", no_weave)
    this_stay = cli.open_memory(cli.conversation_id("harbor_point", "214", "checkout-test"), db_path)
    other_stay = cli.open_memory(cli.conversation_id("harbor_point", "214", "other"), db_path)
    asyncio.run(this_stay.add_items(user_items(3)))
    asyncio.run(other_stay.add_items(user_items(2)))

    cli.main(["--stay-id", "checkout-test", "--checkout"])

    assert stored(cli.open_memory(cli.conversation_id("harbor_point", "214", "checkout-test"), db_path)) == []
    assert len(stored(other_stay)) == 2


def test_parse_local_time_is_property_time() -> None:
    parsed = cli.parse_local_time("2026-12-04 21:40")
    assert parsed == datetime(2026, 12, 4, 21, 40, tzinfo=cli.PROPERTY_TZ)
    with pytest.raises(SystemExit):
        cli.parse_local_time("9:40pm")


def test_action_events_only_this_turn_and_only_actions() -> None:
    events = [
        {"action": "create_work_order"},
        {"action": "get_menu"},
        {"action": "place_dining_order"},
        {"action": "folio_math"},
    ]
    assert [event["action"] for event in cli.action_events(events, since=1)] == ["place_dining_order", "folio_math"]


def test_new_stay_id_uses_guest_time_and_wall_clock_seconds() -> None:
    local_time = datetime(2026, 12, 4, 21, 40, tzinfo=cli.PROPERTY_TZ)
    now = datetime(2026, 11, 25, 15, 30, 12, tzinfo=cli.PROPERTY_TZ)
    assert cli.new_stay_id(local_time, now) == "stay-20261204-2140-153012"


def test_stay_id_defaults_to_none_so_each_run_gets_a_new_one() -> None:
    assert cli.parse_args(["--time", "2026-12-04 21:40"]).stay_id is None
    assert cli.parse_args(["--stay-id", "stay-20261204-2140-153012"]).stay_id == "stay-20261204-2140-153012"


def test_checkout_requires_stay_id(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        cli.parse_args(["--checkout"])
    assert exit_info.value.code == 2
    assert "--checkout requires --stay-id" in capsys.readouterr().err
