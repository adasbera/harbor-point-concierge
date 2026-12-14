"""SFT smoke test: 30 Front Desk routing examples through Serverless Training.

uv run --group train python -m spike.sft_smoke            # build the JSONL only
uv run --group train python -m spike.sft_smoke --train    # also train 1 epoch on STUDENT_MODEL

Proves the plumbing before any fine-tuning depends on it: the data format, registering a trainable model, a
training run, and where the checkpoint lands. The checkpoint is served by the Serverless Training API
(chat/completions on TRAINED_MODEL_BASE_URL). Rows come from the sft_train split, so nothing here touches dev
or test.
"""

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from concierge import config
from concierge.agents import FRONT_DESK_INSTRUCTIONS, build_front_desk
from evals.build_datasets import OUT_DIR, read_jsonl

RESULTS = Path(__file__).resolve().parent / "results"
ROWS = 30
MODEL_NAME = "hp-router-smoke"
SPECIALISTS = {"dining_specialist", "amenities_specialist", "service_specialist", "property_info_specialist"}


def front_desk_tools() -> list[dict[str, Any]]:
    """The Front Desk's tool schemas in OpenAI format, exactly as the agent offers them."""
    agent = build_front_desk("v2", "schema-only")
    return [{"type": "function", "function": {"name": tool.name, "description": tool.description,
                                               "parameters": tool.params_json_schema}} for tool in agent.tools]


def routing_row(message: str, specialist: str, tools: list[dict[str, Any]], index: int) -> dict[str, Any]:
    """One example: the guest's message, then the Front Desk calling the right specialist with it."""
    call = {"id": f"call_{index}", "type": "function",
            "function": {"name": specialist, "arguments": json.dumps({"input": message})}}
    return {
        "messages": [
            {"role": "system", "content": FRONT_DESK_INSTRUCTIONS},
            {"role": "user", "content": message},
            # content null with tool_calls, as the ART SFT docs show; the last message must be the assistant's.
            {"role": "assistant", "content": None, "tool_calls": [call]},
        ],
        "tools": tools,
    }


def build_rows(limit: int = ROWS) -> list[dict[str, Any]]:
    """Specialist-routed rows from sft_train, spread across templates (round-robin over each template's wordings)."""
    by_template: dict[str, list[dict[str, Any]]] = {}
    for row in read_jsonl(OUT_DIR / "sft_train.jsonl"):
        if row["expected_specialist"] in SPECIALISTS:
            by_template.setdefault(row["template_id"], []).append(row)
    picked: list[dict[str, Any]] = []
    depth = 0
    while len(picked) < limit and any(len(rows) > depth for rows in by_template.values()):
        picked += [rows[depth] for rows in by_template.values() if len(rows) > depth]
        depth += 1
    tools = front_desk_tools()
    return [routing_row(row["message"], row["expected_specialist"], tools, i) for i, row in enumerate(picked[:limit])]


async def train(path: Path) -> None:
    # Imported here: ART lives in the optional train group.
    import art
    from art.serverless.backend import ServerlessBackend
    from art.utils.sft import train_sft_from_file

    model = art.TrainableModel(name=MODEL_NAME, project=config.require_env("WANDB_EVAL_PROJECT"),
                               base_model=config.require_env("STUDENT_MODEL"))
    backend = ServerlessBackend()  # reads WANDB_API_KEY
    await model.register(backend)
    print(f"Registered {MODEL_NAME} on {model.base_model}")
    await train_sft_from_file(model=model, file_path=str(path), epochs=1, verbose=True)
    step = await model.get_step()
    print(f"Trained. Checkpoint step {step}: wandb-artifact:///{config.require_env('WANDB_ENTITY')}/"
          f"{config.require_env('WANDB_EVAL_PROJECT')}/{MODEL_NAME}:step{step}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--train", action="store_true", help="also run 1 epoch of Serverless SFT")
    args = parser.parse_args()
    rows = build_rows()
    RESULTS.mkdir(exist_ok=True)
    path = RESULTS / "sft_smoke.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))
    routed = {row["messages"][2]["tool_calls"][0]["function"]["name"] for row in rows}
    print(f"Wrote {len(rows)} rows -> {path.relative_to(path.parents[2])} (routes: {sorted(routed)})")
    if args.train:
        asyncio.run(train(path))


if __name__ == "__main__":
    main()
