"""One-turn dev runner for the Front Desk.

uv run python -m scripts.try_agent --version v1 --time "2026-12-04 23:10" --message "Can I get extra towels?"
"""

import argparse
import asyncio
import json
from uuid import uuid4

from agents import RunConfig, Runner

from concierge import config
from concierge.agents import build_front_desk
from concierge.cli import action_events, outcome, parse_local_time
from concierge.session import DEMO_GUEST, DEMO_ROOM, PROPERTY_ID, GuestSession
from concierge.tools import TOOLSETS


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", choices=sorted(TOOLSETS), default="v1")
    parser.add_argument("--time", required=True, help='guest local time, "YYYY-MM-DD HH:MM" (America/Los_Angeles)')
    parser.add_argument("--message", required=True)
    return parser.parse_args()


async def run_once(args: argparse.Namespace) -> None:
    guest = GuestSession(
        property_id=PROPERTY_ID,
        room=DEMO_ROOM,
        guest_name=DEMO_GUEST,
        local_time=parse_local_time(args.time),
        version=args.version,
        latest_guest_message=args.message,
    )
    front_desk = build_front_desk(args.version, config.require_env("SPIKE_MODEL"))
    run_config = RunConfig(group_id=f"try-{args.version}-{uuid4()}")
    result = await Runner.run(front_desk, input=args.message, context=guest, run_config=run_config)

    print(f"[{args.version} @ {guest.local_time:%A %H:%M}] {args.message}")
    print(f"\nReply: {result.final_output}\n")
    actions = action_events(guest.events, 0)
    if not actions:
        print("Actions: none")
    for event in actions:
        print(f"Action: {event['action']} {json.dumps(event['args'])} -> {outcome(event['result'])}")


def main() -> None:
    args = parse_args()
    config.init_weave(config.eval_project())
    asyncio.run(run_once(args))


if __name__ == "__main__":
    main()
