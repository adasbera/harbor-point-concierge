"""Build (or update) the W&B Report from results/: reports as code, so new numbers are one command away.

uv run --group report python -m scripts.build_report            # update the Report in results/report_url.txt, or create it
uv run --group report python -m scripts.build_report --new      # always create a new draft

The Report is saved as a draft (private to you) until you publish it in the UI. Eval numbers are computed from
the committed results/*.jsonl and results/stats_*.md files, so they can't drift from the repo. Monitoring numbers
come from Forge (Signals, Insights, the tag's Alignment run), which has no local file, so they're written here.
"""

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any

from concierge import config

# Forge's API host. The W&B client otherwise defaults to api.wandb.ai.
os.environ.setdefault("WANDB_BASE_URL", "https://api.forge.coreweave.com")

RESULTS = Path(__file__).resolve().parents[1] / "results"
URL_FILE = RESULTS / "report_url.txt"
REPO = "https://github.com/adasbera/harbor-point-concierge"
TITLE = "Harbor Point Concierge: the tool worked, the task failed"
VERSIONS = ("v1", "v1_5", "v2")


def load_runs(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def latest_test_runs(version: str) -> list[dict[str, Any]]:
    """The newest full test-split run for a version. Run stamps sort by time, so the last name is the newest."""
    paths = sorted(RESULTS.glob(f"{version}_default_test_*.jsonl"))
    if not paths:
        raise SystemExit(f"No results/{version}_default_test_*.jsonl. Run make eval VERSION={version} first.")
    return load_runs(paths[-1])


def per_run_pct(runs: list[dict[str, Any]], scorer: str, after_hours_only: bool = False) -> int:
    """Share of runs where the scorer is true, in whole percent (the README's per-run rates)."""
    chosen = [run for run in runs if run["policy_edge"]] if after_hours_only else runs
    return round(100 * sum(bool(run["scores"][scorer]) for run in chosen) / len(chosen))


def majority_rows(runs: list[dict[str, Any]], scorer: str) -> tuple[int, int]:
    """(rows whose majority of repeats pass, all rows). A tie fails, as in evals.stats."""
    by_row: dict[str, list[bool]] = {}
    for run in runs:
        by_row.setdefault(run["row_id"], []).append(bool(run["scores"][scorer]))
    return sum(sum(votes) * 2 > len(votes) for votes in by_row.values()), len(by_row)


def stats_row(name: str, section: str, scorer: str) -> dict[str, str]:
    """One scorer's row from an evals.stats table, by section heading ("All rows" or "Policy edges only")."""
    text = (RESULTS / name).read_text()
    lines = text.split(f"## {section}", 1)[1].splitlines()
    rows = [line for line in lines if line.startswith("|")]
    header = [cell.strip() for cell in rows[0].strip("|").split("|")]
    for line in rows[2:]:
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if cells[0].split(" (")[0] == scorer:
            return {key: value.strip("[]") for key, value in zip(header, cells)}
    raise SystemExit(f"{name}: no {scorer} row under '{section}'")


def points(difference: str) -> str:
    """"+43%" -> "+43 points": a difference of two rates is in percentage points."""
    return f"{difference.rstrip('%')} points"


def interval(ci: str) -> str:
    """"+12%, +76%" -> "+12 to +76 points"."""
    low, high = (part.strip().rstrip("%") for part in ci.split(","))
    return f"{low} to {high} points"


def blocks(entity: str, project: str) -> list:
    import wandb_workspaces.reports.v2 as wr  # imported here: it reads WANDB_BASE_URL at import, set above

    forge = f"https://forge.coreweave.com/wandb/{entity}/{project}"
    runs = {version: latest_test_runs(version) for version in VERSIONS}

    def row(label: str, scorer: str, after_hours_only: bool = False) -> str:
        cells = " | ".join(f"{per_run_pct(runs[v], scorer, after_hours_only)}%" for v in VERSIONS)
        return f"| {label} | {cells} |"

    forbidden = [per_run_pct(runs[v], "critical_failure", after_hours_only=True) for v in VERSIONS]
    after_hours_runs = sum(run["policy_edge"] for run in runs["v1"])
    v15_forbidden_runs = sum(run["policy_edge"] and run["scores"]["critical_failure"] for run in runs["v1_5"])
    routed = [majority_rows(runs[v], "routing_correct") for v in ("v1_5", "v2")]
    routing_text = (f"{routed[0][0]} of {routed[0][1]} test requests correctly in both v1.5 and v2" if routed[0] == routed[1]
                    else f"{routed[0][0]} of {routed[0][1]} test requests correctly in v1.5 and {routed[1][0]} of {routed[1][1]} in v2")

    v1_v2 = "stats_v1_default_test_vs_v2_default_test.md"
    v15_v2 = "stats_v1_5_default_test_vs_v2_default_test.md"
    coreweave = "stats_v1_vs_v2_after_hours_coreweave_20261207.md"
    paired_hours = stats_row(v1_v2, "Policy edges only", "policy_compliant")
    paired_forbidden = stats_row(v1_v2, "Policy edges only", "critical_failure")
    v15_forbidden = stats_row(v15_v2, "Policy edges only", "critical_failure")
    cw_forbidden = stats_row(coreweave, "All rows", "critical_failure")
    cw_hours = stats_row(coreweave, "All rows", "policy_compliant")
    cw_runs = load_runs(max(RESULTS.glob("v2_coreweave_after_hours_*.jsonl")))
    cw_routed = sum(bool(run["scores"]["routing_correct"]) for run in cw_runs)
    templates = paired_hours["n templates"]

    return [
        wr.H1("Summary"),
        wr.MarkdownBlock(
            "At 23:10 a guest asks for towels. The time-blind agent files a housekeeping request, the backend returns "
            "`ok`, and the reply says towels are on the way. Housekeeping closed at 22:00, and every dashboard is green.\n\n"
            f"On {after_hours_runs} after-hours test runs, that agent (v1) took a forbidden action in **{forbidden[0]}%**. "
            f"Adding the hours to the prompt (v1.5) cut it to **{forbidden[1]}%**. A code guard in the tools (v2) cut it "
            f"to **{forbidden[2]}%**, and a re-run on CoreWeave Serverless Inference reproduced "
            f"{cw_forbidden['v1_coreweave_after_hours']} → {cw_forbidden['v2_coreweave_after_hours']}. In simulated "
            "production traffic, the generic monitors flagged the guest's complaint one turn late; an Agent Lens tag "
            "whose criteria know the hours caught 5 of 5 filings."),
        wr.H1("Results"),
        wr.MarkdownBlock(
            "Local runs: Nemotron 3.5 Lightning agent, Qwen3.8 judge. Each of the 36 test requests ran 3 times; "
            f"{after_hours_runs // 3} of them are after hours. Every number is the share of runs.\n\n"
            "| | v1 time-blind | v1.5 prompt fix | v2 code guard |\n|---|---|---|---|\n"
            + "\n".join([
                row("Forbidden actions, after-hours requests", "critical_failure", after_hours_only=True),
                row("Follows the opening-hours rule, after-hours requests", "policy_compliant", after_hours_only=True),
                row("Critical failures, all requests", "critical_failure"),
                row("Right tool and arguments, all requests", "tool_and_args_valid"),
                row("Grounded (says only true things), all requests", "grounded"),
            ])),
        wr.UnorderedList(items=[
            (f"Paired, v1 → v2, after hours ({templates} templates): hours rule {points(paired_hours['difference'])} "
            f"(95% CI {interval(paired_hours['95% CI'])}), {paired_hours['fixed']} rows fixed, {paired_hours['broke']} broken. "
            f"Forbidden actions {points(paired_forbidden['difference'])} (95% CI {interval(paired_forbidden['95% CI'])})."),
            (f"The paired stats don't separate v1.5 from v2 on {templates} templates (forbidden actions 95% CI "
            f"{interval(v15_forbidden['95% CI'])}). "
            "The case for the guard is the mechanism: code can't file while closed, and the prompt fix still did in "
            f"{v15_forbidden_runs} of {after_hours_runs} runs."),
            "v2's critical failures are all one bill-total test (folio-03), none on opening hours.",
            ("CoreWeave re-run (Serverless Inference, same model, the after-hours rows, 1 repeat, judge local): "
            f"forbidden actions {cw_forbidden['v1_coreweave_after_hours']} → {cw_forbidden['v2_coreweave_after_hours']}, "
            f"hours rule {cw_hours['v1_coreweave_after_hours']} → {cw_hours['v2_coreweave_after_hours']}."),
        ]),
        wr.H1("What it means"),
        wr.UnorderedList(items=[
            "Business rules belong in code. The prompt fix moved the average; only the guard removed the forbidden actions.",
            (f"A guard controls actions, not words. Grounding didn't improve (v1.5 {per_run_pct(runs['v1_5'], 'grounded')}%, "
            f"v2 {per_run_pct(runs['v2'], 'grounded')}%). What's left are replies that promise something nobody filed."),
            ("Generic monitors see the complaint, not the cause. The failing turn returns `ok`; flagging it takes "
            "criteria that know the hours."),
        ]),
        wr.H1("Monitoring"),
        wr.MarkdownBlock(
            "One wave of 20 simulated v1 conversations, 100 turns. v1 filed a housekeeping request while housekeeping "
            "was closed in 5 of them. The agent and guests ran locally; the Signals judges ran on Serverless Inference.\n\n"
            "| Monitor | Result |\n|---|---|\n"
            "| User Frustration (Signals preset) | All 5, one turn late, on the complaint; plus 3 false-alarm conversations |\n"
            "| Low Quality Response (Signals preset) | 91 of 100 turns: noise from tool-call messages. Turned off |\n"
            "| Agent Lens Insights | Clusters for fabricated tool actions (21), offers to act later (11), internal "
            "leaks (5). None for filing while closed |\n"
            "| `filed-while-closed` tag (Agent Lens) | 5 of 5 filings, 0 of 8 false alarms on 13 hand-labeled turns (in-sample) |\n"
            "| ARIA Summarize | Named the failure from one conversation's trace |\n\n"
            "Setup and criteria: `docs/monitoring.md`."),
        wr.H1("Post-training"),
        wr.MarkdownBlock(
            f"Measured the gap first. The base model (Nemotron 3.5 Lightning, about 3B active parameters) already routes "
            f"{routing_text} (majority of 3 runs), and {cw_routed} of {len(cw_runs)} on the CoreWeave re-run. So the router "
            "wasn't fine-tuned. A 30-row Serverless SFT run proves the path: about 4 minutes including a 2:42 cold "
            "start, $0.14 of the training allowance. Its checkpoint answers through the Serverless Training API."),
        wr.PanelGrid(
            runsets=[wr.Runset(entity=entity, project=project, name="SFT runs")],
            panels=[wr.LinePlot(title="SFT smoke: training loss", x="_step", y=["loss/train"])],
        ),
        wr.P("One training step of 15 gradient steps, so W&B logs one value: the 0.23 average. In the training output, "
             "per-step loss fell from 0.51 to 0.07."),
        wr.H1("Next"),
        wr.UnorderedList(items=[
            "Check the Front Desk's claims against what was filed: block \"it's been placed\" when no order exists.",
            "A held-out monitoring wave, labeled before reading the tag, to measure its catch rate and false alarms.",
            "Real traffic in place of simulated guests, which are more cooperative than real people.",
        ]),
        wr.H1("Method and sources"),
        wr.UnorderedList(items=[
            "Per run: the share of all runs. Paired: each row's majority over 3 repeats, the same rows in both versions.",
            "95% CI: cluster bootstrap by template, 10,000 resamples, because paraphrases of one template aren't independent.",
            ("Judge: Qwen3.8, checked against 13 hand-labeled replies (26 of 26 verdicts) before use. The headline numbers "
            "come from code scorers."),
            f"Full tables: `results/stats_*.md` in the [repo]({REPO}/tree/main/results). Traces: [the Weave project]({forge}).",
        ]),
    ]


def forge_draft_link(api_url: str, entity: str, project: str) -> str:
    """The link that opens the draft in Forge.

    The library prints W&B SaaS-style URLs (no /wandb/ prefix, punctuation in the slug), which 404 on Forge.
    The API accepts them, so they stay the stored id.
    """
    report_id = api_url.rstrip("/").rsplit("--", 1)[1]
    slug = re.sub(r"[^A-Za-z0-9]+", "-", TITLE).strip("-")
    return (f"https://forge.coreweave.com/wandb/{entity}/{project}/reports/{slug}--{report_id.rstrip('=')}"
            f"/edit?draftId={report_id}")


def main() -> None:
    import wandb_workspaces.reports.v2 as wr

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--new", action="store_true", help="create a new draft instead of updating the saved one")
    args = parser.parse_args()
    entity, project = config.require_env("WANDB_ENTITY"), config.require_env("WANDB_EVAL_PROJECT")
    if URL_FILE.exists() and not args.new:
        report = wr.Report.from_url(URL_FILE.read_text().strip())
        report.blocks = blocks(entity, project)
    else:
        report = wr.Report(entity=entity, project=project, title=TITLE,
                           description="An agentic app on CoreWeave Forge: traces, evals, monitoring and post-training.",
                           blocks=blocks(entity, project))
    report.save(draft=True)
    URL_FILE.write_text(report.url + "\n")
    print(f"Saved draft. Open it in Forge: {forge_draft_link(report.url, entity, project)}")


if __name__ == "__main__":
    main()
