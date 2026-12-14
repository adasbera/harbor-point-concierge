"""Spike: the Agents SDK on Serverless Inference, traced to the Weave Agents view.

Runs both multi-agent patterns, agents-as-tools and handoff, to see which renders as a sub-agent.
"""

import asyncio
import uuid

from agents import Agent, RunConfig, Runner, function_tool

from concierge import config

model = config.model(config.require_env("SPIKE_MODEL"))


@function_tool
def pool_hours() -> str:
    """Return today's pool hours."""
    return "The pool is open 7:00 AM to 10:00 PM."


specialist = Agent(
    name="Amenities agent",
    instructions="Answer amenity questions using your tools. Be brief.",
    tools=[pool_hours],
    model=model,
)

# Pattern A: agents-as-tools. The orchestrator stays in control and gets the answer back.
front_desk_tools = Agent(
    name="Front Desk (as-tool)",
    instructions="You are a hotel front desk. For amenity questions, call amenities_specialist.",
    tools=[
        specialist.as_tool(
            tool_name="amenities_specialist",
            tool_description="Answers questions about hotel amenities like the pool, gym and spa.",
        )
    ],
    model=model,
)

# Pattern B: handoff. Control transfers to the specialist for the rest of the turn.
front_desk_handoff = Agent(
    name="Front Desk (handoff)",
    instructions="You are a hotel front desk. Hand off amenity questions to the Amenities agent.",
    handoffs=[specialist],
    model=model,
)


async def run_conversation(agent: Agent, label: str) -> None:
    run_config = RunConfig(group_id=f"{label}-{uuid.uuid4()}")  # groups turns into one conversation
    history: list = []
    for question in ["When is the pool open?", "Thanks. And is it heated?"]:
        history.append({"role": "user", "content": question})
        result = await Runner.run(agent, input=history, run_config=run_config)
        print(f"[{label}] {question} → {result.final_output}")
        history = result.to_input_list()  # carry context into the next turn


async def main() -> None:
    await run_conversation(front_desk_tools, "as-tool")
    await run_conversation(front_desk_handoff, "handoff")


if __name__ == "__main__":
    config.init_weave(config.eval_project())
    asyncio.run(main())
