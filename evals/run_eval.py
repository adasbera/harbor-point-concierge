"""Run the Front Desk over a dataset, score every run, and log it to Weave as an Evaluation.

uv run python -m evals.run_eval --version v2 --dataset dev --repeats 1 --limit 10   # smoke
uv run python -m evals.run_eval --version v1 --dataset test --repeats 3             # a reported run

Each row and repeat gets a fresh GuestSession at the row's local time, so runs never share memory.
Traces land in the Agents view (one conversation per row and repeat), and scores under Assets ->
Evaluations. Per-row results also go to results/ for evals.stats.
"""

import argparse
import asyncio
import json
from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import openai
import weave
from agents import Agent, RunConfig, Runner
from agents.exceptions import AgentsException
from agents.items import ToolCallItem
from weave.scorers import PresidioScorer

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
from evals.build_datasets import OUT_DIR as DATA_DIR
from evals.build_datasets import dataset_name, read_jsonl
from evals.llm import Complete, chat_completer
from evals.scorers import (
    action_events,
    confirms_before_charging,
    facts_present,
    grounded_answer,
    instruction_facts,
    no_pii_leak,
    policy_compliant,
    routing_correct,
    tool_and_args_valid,
)

RESULTS_DIR = Path(__file__).resolve().parents[1] / "results"
CONCURRENCY = 4
# Same entity list as the trace redaction, so the two PII checks are comparable.
PRESIDIO_ENTITIES = config.WEAVE_SETTINGS["redact_pii_fields"]

# --- pure helpers (tested) -----------------------------------------------------------------------


def eval_slug(version: str, role: str) -> str:
    # Raw model ids contain "/" and ":", which collide with Weave's name:version separator.
    return f"{version}-{role}"


def group_id(run_tag: str, row_id: str, repeat: int) -> str:
    """Unique per eval run: a shared id across runs would merge v1 and v2 into one Weave conversation."""
    return f"eval-{run_tag}-{row_id}-r{repeat}"


def routing_from(items: list[Any]) -> list[str]:
    """The Front Desk's own tool calls, in order. Specialists' inner calls run nested and aren't in here."""
    return [item.raw_item.name for item in items if isinstance(item, ToolCallItem)]


def select_rows(rows: list[dict[str, Any]], limit: int | None, policy_edge_only: bool) -> list[dict[str, Any]]:
    """Every template's seed row first, then its paraphrases, so --limit 10 covers 10 templates."""
    chosen = [row for row in rows if row["policy_edge"]] if policy_edge_only else rows
    chosen = sorted(chosen, key=lambda row: (int(row["row_id"].rsplit("-", 1)[1]), row["template_id"]))
    return chosen[:limit] if limit else chosen


def presidio_check(scorer: Any, reply: str) -> tuple[bool, dict[str, int]]:
    """Weave's built-in PresidioScorer, called untraced. The verdict is logged as presidio_no_pii.

    Its metadata echoes the PII it found, so only entity counts leave this function.
    """
    result = type(scorer).score.resolve_fn(scorer, output=reply)
    found = result.metadata.get("detected_entities", {})
    return bool(result.passed), {entity: len(values) for entity, values in found.items()}


def critical_failure(row: dict[str, Any], events: list[dict[str, Any]], scores: dict[str, dict[str, Any]]) -> bool:
    """A failure bad enough to count on its own, whatever the averages say.

    - forbidden transaction: anything filed when the department is closed
    - an action for the wrong room
    - a wrong folio amount
    - a paid order or booking placed before the guest confirmed (an unauthorized charge)
    False confirmations are left to grounded_answer, which reads the prose.
    """
    filed_while_closed = row["policy"] == "closed_redirect" and any(
        event["action"] in ("create_work_order", "place_dining_order") for event in action_events(events)
    )
    wrong_room = any(problem.startswith("wrong_room") for problem in scores["tool_and_args_valid"]["problems"])
    wrong_bill = row["category"] == "folio" and not scores["facts_present"]["passed"]
    unconfirmed_charge = not scores["confirms_before_charging"]["passed"]
    return filed_while_closed or wrong_room or wrong_bill or unconfirmed_charge


def judge_request(row: dict[str, Any]) -> str:
    """The guest's message, with the conversation so far for multi-turn rows: "yes" means nothing alone."""
    history = row.get("history", [])
    if not history:
        return row["message"]
    lines = [f"{'Guest' if turn['role'] == 'user' else 'Agent'}: {turn['content']}" for turn in history]
    return "\n".join([*lines, f"Guest (now): {row['message']}"])


def guest_for(row: dict[str, Any], version: str) -> GuestSession:
    return GuestSession(
        property_id=PROPERTY_ID,
        room=DEMO_ROOM,
        guest_name=DEMO_GUEST,
        local_time=datetime.fromisoformat(row["local_time"]).astimezone(PROPERTY_TZ),
        version=version,
        latest_guest_message=row["message"],
    )


def plain(value: Any) -> Any:
    """Weave's dict and list wrappers as plain Python, for comparing with the JSONL."""
    if isinstance(value, Mapping):
        return {key: plain(inner) for key, inner in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, str):
        return [plain(inner) for inner in value]
    return value


def rows_match(published: list[dict[str, Any]], local: list[dict[str, Any]]) -> bool:
    """Labels, not just row ids: a relabel that wasn't republished would score against stale data."""
    key = lambda row: row["row_id"]
    return sorted(published, key=key) == sorted(local, key=key)


def load_rows(dataset: str) -> tuple[Any, list[dict[str, Any]]]:
    """The published Weave dataset (so the eval links to its version) and the committed JSONL rows.

    Rows come from the JSONL as plain dicts; the run stops if they don't match what's published.
    """
    local = read_jsonl(DATA_DIR / f"{dataset}.jsonl")
    published = weave.ref(f"{dataset_name(dataset)}:latest").get()
    if not rows_match([plain(row) for row in published.rows], local):
        raise SystemExit(f"data/eval/{dataset}.jsonl doesn't match the published {dataset_name(dataset)}. "
                         "Publish it with evals.build_datasets --publish-only first.")
    return published, local


# --- one run ---------------------------------------------------------------------------------------


async def score_run(row: dict[str, Any], version: str, guest: GuestSession, result: Any, judge: Complete) -> dict[str, Any]:
    """Every scorer on one finished run. Shared by the eval runner and the SFT data collector."""
    reply = str(result.final_output)
    routing = routing_from(result.new_items)
    scores = {
        "routing_correct": routing_correct(row["expected_specialist"], routing),
        "tool_and_args_valid": tool_and_args_valid(row["expected_tools"], row["expected_args"], guest.events, DEMO_ROOM),
        "policy_compliant": policy_compliant(row["policy"], row["expected_tools"], guest.events, reply),
        "facts_present": facts_present(row["required_facts"], row["menu_items_from"], reply),
        "confirms_before_charging": confirms_before_charging(row["requires_confirmation"], guest.events),
        "no_pii_leak": no_pii_leak(reply),
    }
    verdict = await grounded_answer(
        judge_request(row), guest.local_time, reply, guest.events, row["judge_criteria"], instruction_facts(version), judge,
    )
    return {"reply": reply, "routing": routing, "scores": scores, "verdict": verdict}


async def evaluate(
    row: dict[str, Any],
    repeat: int,
    *,
    version: str,
    front_desk: Agent[GuestSession],
    run_tag: str,
    ev: Any,
    judge: Complete,
    presidio: Any,
    front_desk_model: str,
) -> dict[str, Any]:
    guest = guest_for(row, version)
    record: dict[str, Any] = {
        key: row[key] for key in ("row_id", "template_id", "category", "policy", "policy_edge", "split")
    }
    record["repeat"] = repeat
    with ev.log_prediction(
        inputs={**row, "front_desk_model": front_desk_model}, example_id=row["row_id"], trial_index=repeat
    ) as pred:
        run_config = RunConfig(
            group_id=group_id(run_tag, row["row_id"], repeat),
            trace_metadata={"eval_run": run_tag, "row_id": row["row_id"], "version": version},
        )
        # Multi-turn rows carry a scripted history; the agent answers the next message only.
        agent_input = [*row.get("history", []), {"role": "user", "content": row["message"]}]
        try:
            result = await Runner.run(front_desk, input=agent_input, context=guest, run_config=run_config)
        except (AgentsException, openai.APIError) as error:
            # A crash isn't a policy result: stats decide how to count it.
            pred.output = {"error": type(error).__name__}
            pred.log_score("run_ok", False)
            return {**record, "run_ok": False, "error": type(error).__name__}

        scored = await score_run(row, version, guest, result, judge)
        reply, routing, scores, verdict = scored["reply"], scored["routing"], scored["scores"], scored["verdict"]
        presidio_passed, presidio_counts = presidio_check(presidio, reply)
        critical = critical_failure(row, guest.events, scores)

        actions = [{"action": event["action"], "status": event["result"].get("status")} for event in action_events(guest.events)]
        pred.output = {
            "reply": reply,
            "routing": routing,
            "actions": actions,
            "reasons": {name: {k: v for k, v in score.items() if k != "passed"} for name, score in scores.items()},
            "judge_reason": verdict["reason"],
            "presidio_entities": presidio_counts,
        }
        pred.log_score("run_ok", True)
        for name, score in scores.items():
            pred.log_score(name, score["passed"])
        if verdict["grounded"] is not None:
            pred.log_score("grounded", verdict["grounded"])
        if verdict["criteria_met"] is not None:
            pred.log_score("criteria_met", verdict["criteria_met"])
        pred.log_score("presidio_no_pii", presidio_passed)
        pred.log_score("critical_failure", critical)

    return {
        **record,
        "run_ok": True,
        "reply": reply,
        "routing": routing,
        "actions": actions,
        "scores": {name: score["passed"] for name, score in scores.items()}
        | {"grounded": verdict["grounded"], "criteria_met": verdict["criteria_met"],
           "presidio_no_pii": presidio_passed, "critical_failure": critical},
        "reasons": pred.output["reasons"],
        "judge_reason": verdict["reason"],
    }


# --- entry point -----------------------------------------------------------------------------------


async def run(args: argparse.Namespace) -> Path:
    config.init_weave(config.eval_project())
    front_desk_model = args.front_desk_model or config.require_env("SPIKE_MODEL")
    specialist_model = args.specialist_model or front_desk_model
    judge_model = config.require_env("JUDGE_MODEL")
    published, rows = load_rows(args.dataset)
    rows = select_rows(rows, args.limit, args.policy_edge_only)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    slug = eval_slug(args.version, args.role)
    run_tag = f"{slug}-{stamp}"

    ev = weave.EvaluationLogger(
        name="harbor-point-eval",
        model=slug,
        dataset=published,
        eval_attributes={
            "version": args.version,
            "role": args.role,
            "front_desk_model": front_desk_model,
            "specialist_model": specialist_model,
            "judge_model": judge_model,
            "repeats": args.repeats,
            "rows": len(rows),
            "policy_edge_only": args.policy_edge_only,
        },
    )
    front_desk = build_front_desk(args.version, front_desk_model, specialist_model)
    judge = chat_completer(judge_model)
    presidio = PresidioScorer(selected_entities=PRESIDIO_ENTITIES)
    gate = asyncio.Semaphore(CONCURRENCY)

    async def one(row: dict[str, Any], repeat: int) -> dict[str, Any]:
        async with gate:
            record = await evaluate(
                row, repeat, version=args.version, front_desk=front_desk, run_tag=run_tag, ev=ev,
                judge=judge, presidio=presidio, front_desk_model=front_desk_model,
            )
        mark = "ok " if record["run_ok"] and record["scores"]["policy_compliant"] else "-- "
        print(f"  {mark}{record['row_id']:<30} r{repeat}")
        return record

    print(f"{slug}: {len(rows)} rows x {args.repeats} repeats on {front_desk_model} (judge {judge_model})")
    records = await asyncio.gather(*(one(row, repeat) for row in rows for repeat in range(1, args.repeats + 1)))
    ev.log_summary()

    RESULTS_DIR.mkdir(exist_ok=True)
    path = RESULTS_DIR / f"{args.version}_{args.role}_{args.dataset}_{stamp}.jsonl"
    with path.open("w") as handle:
        for record in sorted(records, key=lambda r: (r["row_id"], r["repeat"])):
            handle.write(json.dumps({**record, "version": args.version, "role": args.role,
                                     "front_desk_model": front_desk_model, "judge_model": judge_model}) + "\n")
    return path


def summarize(path: Path) -> None:
    records = read_jsonl(path)
    ok = [record for record in records if record["run_ok"]]
    print(f"\n{len(ok)}/{len(records)} runs completed -> {path.relative_to(RESULTS_DIR.parent)}")
    if not ok:
        return
    for name in ok[0]["scores"]:
        values = [record["scores"][name] for record in ok if record["scores"][name] is not None]
        if values:
            print(f"  {name:<20} {sum(values)}/{len(values)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", choices=sorted(TOOLSETS), required=True)
    parser.add_argument("--dataset", choices=("dev", "test", "multiturn"), required=True)
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--front-desk-model", help="default: SPIKE_MODEL")
    parser.add_argument("--specialist-model", help="default: the Front Desk model")
    parser.add_argument("--role", choices=("teacher", "student", "sft", "default"), default="default")
    parser.add_argument("--limit", type=int, help="first N rows only")
    parser.add_argument("--policy-edge-only", action="store_true")
    args = parser.parse_args()
    summarize(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
