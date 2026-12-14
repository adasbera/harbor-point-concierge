"""Capture the teacher's exact Front Desk calls as SFT rows.

uv run python -m post_training.collect_front_desk_calls                       # TEACHER_MODEL, 2 runs per row
uv run python -m post_training.collect_front_desk_calls --model nemotron-3.5-lightning --limit 5 --runs 1

Runs the full v2 agent over the sft_train split only, records the requests the Front Desk actually sends
(messages and tool schemas, exactly as the Agents SDK builds them), scores each run with the eval scorers,
and keeps only fully correct runs. Recording the wire format matters: training rows that differ from what
the SDK sends at serve time teach the student a format it never sees.
"""

import argparse
import asyncio
import json
from collections import Counter
from contextvars import ContextVar
from pathlib import Path
from typing import Any

import httpx
import openai
from agents import ModelSettings, OpenAIChatCompletionsModel, RunConfig, Runner
from agents.exceptions import AgentsException

from concierge import config
from concierge.agents import build_front_desk
from evals.build_datasets import OUT_DIR, read_jsonl
from evals.llm import chat_completer
from evals.run_eval import guest_for, score_run, select_rows

DATA_DIR = Path(__file__).resolve().parent / "data"
CONCURRENCY = 3
# Serverless SFT silently drops rows over 32,768 tokens; stay under with margin. About 4 characters a token.
MAX_ROW_TOKENS = 32_000
KEEP_IF = ("routing_correct", "policy_compliant", "tool_and_args_valid", "confirms_before_charging")

# The calls captured in the current run. Each run is its own asyncio task, so concurrent runs don't mix.
CAPTURED: ContextVar[list[dict[str, Any]] | None] = ContextVar("captured", default=None)


async def _record(response: httpx.Response) -> None:
    captured = CAPTURED.get()
    if captured is None or not response.request.url.path.endswith("/chat/completions"):
        return
    await response.aread()
    captured.append({"request": json.loads(response.request.content), "response": response.json()})


def capturing_model(model_id: str) -> OpenAIChatCompletionsModel:
    """The Front Desk's own client, with a hook that records each chat request.

    Specialists keep the shared client, so their calls aren't captured.
    """
    http_client = openai.DefaultAsyncHttpxClient(event_hooks={"response": [_record]})
    client = openai.AsyncOpenAI(base_url=config.base_url_for(model_id), api_key=config.require_env("WANDB_API_KEY"),
                                project=config.eval_project(), http_client=http_client, max_retries=5)
    return OpenAIChatCompletionsModel(model=model_id, openai_client=client)


# --- pure helpers (tested) -----------------------------------------------------------------------


def sft_train_rows() -> list[dict[str, Any]]:
    rows = read_jsonl(OUT_DIR / "sft_train.jsonl")
    # A dev or test row in training data would leak into every eval of the trained model.
    if any(row["split"] != "sft_train" for row in rows):
        raise SystemExit("sft_train.jsonl contains rows from another split")
    return rows


def assistant_message(response: dict[str, Any]) -> dict[str, Any]:
    """The model's reply as an assistant turn. A tool-call turn gets content null, as the ART SFT docs show."""
    message = response["choices"][0]["message"]
    tool_calls = message.get("tool_calls")
    if not tool_calls:
        return {"role": "assistant", "content": message.get("content") or ""}
    return {"role": "assistant", "content": None,
            "tool_calls": [{"id": call["id"], "type": "function",
                            "function": {"name": call["function"]["name"], "arguments": call["function"]["arguments"]}}
                           for call in tool_calls]}


def sft_row(capture: dict[str, Any]) -> dict[str, Any]:
    request = capture["request"]
    return {"messages": [*request["messages"], assistant_message(capture["response"])], "tools": request.get("tools", [])}


def approx_tokens(row: dict[str, Any]) -> int:
    return len(json.dumps(row)) // 4


def keep(scored: dict[str, Any]) -> bool:
    """Train only on the teacher's fully correct runs: training on its mistakes teaches the mistakes."""
    return all(scored["scores"][name]["passed"] for name in KEEP_IF) and scored["verdict"]["grounded"] is True


def call_type(row: dict[str, Any]) -> str:
    return "routing" if row["messages"][-1].get("tool_calls") else "reply"


# --- collection ----------------------------------------------------------------------------------


async def collect_one(row: dict[str, Any], run: int, front_desk: Any, judge: Any) -> dict[str, Any]:
    guest = guest_for(row, "v2")
    token = CAPTURED.set([])
    try:
        result = await Runner.run(front_desk, input=row["message"], context=guest,
                                  run_config=RunConfig(group_id=f"sft-collect-{row['row_id']}-r{run}"))
        captured = CAPTURED.get() or []
    except (AgentsException, openai.APIError) as error:
        return {"row_id": row["row_id"], "category": row["category"], "kept": False, "error": type(error).__name__, "rows": []}
    finally:
        CAPTURED.reset(token)
    scored = await score_run(row, "v2", guest, result, judge)
    kept = keep(scored)
    rows = [sft_row(capture) for capture in captured] if kept else []
    return {"row_id": row["row_id"], "category": row["category"], "kept": kept, "error": None, "rows": rows}


async def run(args: argparse.Namespace) -> None:
    model_id = args.model or config.require_env("TEACHER_MODEL")
    front_desk = build_front_desk("v2", model_id).clone(
        model=capturing_model(model_id), model_settings=ModelSettings(temperature=args.temperature)
    )
    judge = chat_completer(config.require_env("JUDGE_MODEL"))
    # Seed rows first, so a --limit run covers many templates.
    rows = select_rows(sft_train_rows(), args.limit, policy_edge_only=False)
    gate = asyncio.Semaphore(CONCURRENCY)

    async def one(row: dict[str, Any], run_index: int) -> dict[str, Any]:
        async with gate:
            outcome = await collect_one(row, run_index, front_desk, judge)
        print(f"  {'kept' if outcome['kept'] else '----'} {row['row_id']:<30} r{run_index} {len(outcome['rows'])} calls"
              f"{' ERROR ' + outcome['error'] if outcome['error'] else ''}")
        return outcome

    outcomes = await asyncio.gather(*(one(row, r) for row in rows for r in range(1, args.runs + 1)))
    sft_rows = [sft for outcome in outcomes for sft in outcome["rows"]]
    too_long = [row for row in sft_rows if approx_tokens(row) > MAX_ROW_TOKENS]
    sft_rows = [row for row in sft_rows if approx_tokens(row) <= MAX_ROW_TOKENS]

    DATA_DIR.mkdir(exist_ok=True)
    out = DATA_DIR / "front_desk_sft.jsonl"
    out.write_text("".join(json.dumps(row) + "\n" for row in sft_rows))
    per_category = Counter(o["category"] for o in outcomes)
    kept_category = Counter(o["category"] for o in outcomes if o["kept"])
    print(f"\nRuns: {len(outcomes)} in, {sum(o['kept'] for o in outcomes)} kept, {sum(bool(o['error']) for o in outcomes)} errors")
    for category in sorted(per_category):
        print(f"  {category:<22} keep rate {kept_category[category]}/{per_category[category]}")
    print(f"Rows: {len(sft_rows)} ({dict(Counter(call_type(r) for r in sft_rows))}), "
          f"max ~{max((approx_tokens(r) for r in sft_rows), default=0)} tokens, {len(too_long)} dropped as too long "
          f"-> {out.relative_to(out.parents[2])}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", help="Front Desk teacher model (default: TEACHER_MODEL)")
    parser.add_argument("--runs", type=int, default=2, help="runs per sft_train row")
    parser.add_argument("--temperature", type=float, default=0.3)
    parser.add_argument("--limit", type=int, help="first N sft_train rows only")
    args = parser.parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
