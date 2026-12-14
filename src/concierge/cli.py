"""Interactive Front Desk chat with one memory per guest stay.

uv run python -m concierge.cli --version v2 --time "2026-12-04 21:40"     # new stay each run
uv run python -m concierge.cli --stay-id stay-20261204-2140-153012         # resume that stay
uv run python -m concierge.cli --stay-id stay-20261204-2140-153012 --checkout   # forget it and exit

The clock is frozen at --time (or the start time) for the whole conversation, so demos repeat.
Evals and the simulator pass explicit input lists instead of SQLite memory, so they stay reproducible.
"""

import argparse
import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from agents import RunConfig, Runner, SessionSettings, SQLiteSession

from concierge import config
from concierge.agents import build_front_desk
from concierge.session import (
    DEMO_GUEST,
    DEMO_ROOM,
    PROPERTY_ID,
    PROPERTY_TZ,
    GuestSession,
)
from concierge.tools import TOOLSETS

SESSIONS_DB = Path(__file__).resolve().parents[2] / "data" / "sessions.db"
HISTORY_LIMIT = 20
# What the chat prints after each reply: writes the guest would notice, plus the folio calculation.
SHOWN_EVENTS = {"create_work_order", "place_dining_order", "book_spa", "folio_math"}


def conversation_id(property_id: str, room: str, stay_id: str) -> str:
    return f"{property_id}-{room}-{stay_id}"


def open_memory(conversation: str, db_path: Path | None = None) -> SQLiteSession:
    # The SDK's own limit: get_items() and every run load only the latest HISTORY_LIMIT items.
    return SQLiteSession(
        conversation,
        str(db_path or SESSIONS_DB),
        session_settings=SessionSettings(limit=HISTORY_LIMIT),
    )


def new_stay_id(local_time: datetime, now: datetime) -> str:
    """stay-<guest date>-<guest time>-<wall-clock HHMMSS>. The seconds keep reruns at one --time apart."""
    return f"stay-{local_time:%Y%m%d-%H%M}-{now:%H%M%S}"


def parse_local_time(value: str | None) -> datetime:
    if value is None:
        return datetime.now(PROPERTY_TZ).replace(second=0, microsecond=0)
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=PROPERTY_TZ)
    except ValueError as error:
        raise SystemExit(f'--time must look like "2026-12-04 21:40": {error}') from error


def action_events(events: list[dict[str, Any]], since: int) -> list[dict[str, Any]]:
    return [event for event in events[since:] if event["action"] in SHOWN_EVENTS]


def outcome(result: dict[str, Any]) -> str:
    # folio_math success has no status; show the number it printed instead.
    return result.get("status") or result.get("stdout", "").strip() or "ok"


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", choices=sorted(TOOLSETS), default="v2")
    parser.add_argument("--time", help='frozen guest local time, "YYYY-MM-DD HH:MM" (America/Los_Angeles); default now')
    parser.add_argument("--stay-id", help="resume this stay; default is a new stay id per run")
    parser.add_argument("--prod", action="store_true", help="trace to WANDB_PROD_PROJECT instead of the eval project")
    parser.add_argument("--checkout", action="store_true", help="clear this stay's memory and exit (needs --stay-id)")
    args = parser.parse_args(argv)
    if args.checkout and args.stay_id is None:
        # Never guess which stay to delete.
        parser.error("--checkout requires --stay-id")
    return args


async def chat(
    args: argparse.Namespace, memory: SQLiteSession, conversation: str, stay_id: str, local_time: datetime
) -> None:
    guest = GuestSession(
        property_id=PROPERTY_ID,
        room=DEMO_ROOM,
        guest_name=DEMO_GUEST,
        local_time=local_time,
        version=args.version,
    )
    front_desk = build_front_desk(args.version, config.require_env("SPIKE_MODEL"))
    run_config = RunConfig(
        group_id=conversation,
        trace_metadata={
            "version": args.version,
            "room": guest.room,
            "local_time": guest.local_time.isoformat(),
            "property_id": guest.property_id,
        },
    )
    resuming = bool(await memory.get_items(limit=1))
    print(f"{'Resuming' if resuming else 'Starting'} {conversation} | {args.version} | {guest.local_time:%A %H:%M}")
    print(f"Stay id: {stay_id} (resume with --stay-id {stay_id})")
    print("Type quit to exit.\n")

    while True:
        try:
            # input() blocks, so run it off the event loop the model clients live on.
            user_message = (await asyncio.to_thread(input, "Guest: ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if user_message == "quit":
            return
        if not user_message:
            continue
        events_before = len(guest.events)
        guest.latest_guest_message = user_message
        # Only the new message: the SDK loads history from memory and saves the turn back.
        result = await Runner.run(front_desk, input=user_message, session=memory, context=guest, run_config=run_config)
        print(f"Front Desk: {result.final_output}")
        for event in action_events(guest.events, events_before):
            print(f"  Action: {event['action']} {json.dumps(event['args'])} -> {outcome(event['result'])}")
        print()


def main(argv: list[str] | None = None) -> None:
    # Hides the SDK's per-turn "OPENAI_API_KEY is not set, skipping trace export" warning in the chat.
    # Only log output changes: tracing and Weave's trace processor stay as they are.
    logging.getLogger("openai.agents").setLevel(logging.ERROR)
    args = parse_args(argv)
    local_time = parse_local_time(args.time)
    stay_id = args.stay_id or new_stay_id(local_time, datetime.now(PROPERTY_TZ))
    conversation = conversation_id(PROPERTY_ID, DEMO_ROOM, stay_id)
    memory = open_memory(conversation)
    if args.checkout:
        # Guest privacy at checkout: delete this stay's conversation and nothing else.
        asyncio.run(memory.clear_session())
        print(f"Checked out {conversation}: conversation memory cleared.")
        return
    config.init_weave(config.prod_project() if args.prod else config.eval_project())
    asyncio.run(chat(args, memory, conversation, stay_id, local_time))


if __name__ == "__main__":
    main()
