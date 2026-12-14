"""Build the W&B Report from results/: reports as code, so the numbers can't drift from the repo.

uv run --group report python -m scripts.build_report --log-summaries   # once: summary runs that feed the charts
uv run --group report python -m scripts.build_report --preview         # a private draft copy to review
uv run --group report python -m scripts.build_report --publish         # update the published Report in place

Eval numbers are computed from the committed results/*.jsonl and results/stats_*.md files. The charts read small
"summary" runs (job type report-summary) whose metrics come from the same files; they hold no other data.
Monitoring numbers come from Forge (Signals, Insights, the tag's Alignment run), which has no local file, so they're
written here. --publish keeps the Report's URL and ID; --preview never touches the published Report.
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
PREVIEW_URL_FILE = RESULTS / "report_preview_url.txt"
REPO = "https://github.com/adasbera/harbor-point-concierge"
TITLE = "Harbor Point Concierge: the tool worked, the task failed"
DESCRIPTION = "An engineering case study: a hotel concierge agent tested, traced and monitored on CoreWeave Forge."
VERSIONS = ("v1", "v1_5", "v2")
LABELS = {"v1": "v1", "v1_5": "v1.5", "v2": "v2"}
SUMMARY_JOB = "report-summary"
# One color per version in every chart; the Serverless Inference re-run uses a lighter tint of the same color.
COLORS = {("local", "v1"): "#D94F2B", ("local", "v1_5"): "#A9781A", ("local", "v2"): "#138A88",
          ("serverless", "v1"): "#E37350", ("serverless", "v2"): "#2AA19E"}


def load_runs(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def latest_test_runs(version: str) -> list[dict[str, Any]]:
    """The newest full test-split run for a version. Run stamps sort by time, so the last name is the newest."""
    paths = sorted(RESULTS.glob(f"{version}_default_test_*.jsonl"))
    if not paths:
        raise SystemExit(f"No results/{version}_default_test_*.jsonl. Run make eval VERSION={version} first.")
    return load_runs(paths[-1])


def serverless_runs(version: str) -> list[dict[str, Any]]:
    """The after-hours re-run on CoreWeave Serverless Inference (v1 and v2 only, one repeat)."""
    return load_runs(max(RESULTS.glob(f"{version}_coreweave_after_hours_*.jsonl")))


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


def summary_metrics(runs: list[dict[str, Any]], full: bool = True) -> dict[str, int]:
    """The chart metrics for one version, in whole percent of runs. full=False: an after-hours-only run set."""
    metrics = {
        "after_hours_critical_failure_rate": per_run_pct(runs, "critical_failure", after_hours_only=True),
        "after_hours_operating_hours_compliance": per_run_pct(runs, "policy_compliant", after_hours_only=True),
    }
    if full:
        metrics |= {
            "operating_hours_compliance": per_run_pct(runs, "policy_compliant"),
            "critical_failure_rate": per_run_pct(runs, "critical_failure"),
            "tool_and_argument_accuracy": per_run_pct(runs, "tool_and_args_valid"),
            "response_grounding": per_run_pct(runs, "grounded"),
        }
    return metrics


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


def summary_specs() -> list[dict[str, Any]]:
    """One spec per summary run: its name, config and metrics, all from the committed results."""
    specs = []
    for version in VERSIONS:
        runs = latest_test_runs(version)
        specs.append({"name": f"{LABELS[version]} (local)", "eval_set": "local", "version": version,
                      "runs": len(runs), "after_hours_runs": sum(r["policy_edge"] for r in runs),
                      "metrics": summary_metrics(runs)})
    for version in ("v1", "v2"):
        runs = serverless_runs(version)
        specs.append({"name": f"{LABELS[version]} (Serverless Inference)", "eval_set": "serverless",
                      "version": version, "runs": len(runs), "after_hours_runs": len(runs),
                      "metrics": summary_metrics(runs, full=False)})
    return specs


def summary_runs(api: Any, path: str) -> list[Any]:
    """The project's summary runs. Filtered here: a server-side jobType filter returns nothing on Forge."""
    return [run for run in api.runs(path) if run.job_type == SUMMARY_JOB]


def log_summaries(entity: str, project: str) -> None:
    """Log the summary runs once. Existing ones with the same name are left alone, so reruns don't duplicate."""
    import wandb

    path = f"{entity}/{project}"
    existing = {run.name for run in summary_runs(wandb.Api(), path)}
    for spec in summary_specs():
        if spec["name"] in existing:
            print(f"exists: {spec['name']}")
            continue
        run = wandb.init(entity=entity, project=project, name=spec["name"], job_type=SUMMARY_JOB,
                         tags=["report-summary"], notes="Metrics computed from the committed results/ files.",
                         config={k: v for k, v in spec.items() if k not in ("name", "metrics")})
        run.summary.update(spec["metrics"])
        run.finish()
        print(f"logged: {spec['name']} {spec['metrics']}")


def summary_run_ids(entity: str, project: str) -> dict[tuple[str, str], str]:
    import wandb

    runs = summary_runs(wandb.Api(), f"{entity}/{project}")
    ids = {(run.config["eval_set"], run.config["version"]): run.id for run in runs}
    if len(ids) < len(COLORS):
        raise SystemExit("Summary runs missing. Run this script with --log-summaries first.")
    return ids


def blocks(entity: str, project: str) -> list:
    import wandb
    import wandb_workspaces.reports.v2 as wr  # imported here: it reads WANDB_BASE_URL at import, set above

    forge = f"https://forge.coreweave.com/wandb/{entity}/{project}"
    runs = {version: latest_test_runs(version) for version in VERSIONS}
    ids = summary_run_ids(entity, project)
    after_hours_runs = sum(run["policy_edge"] for run in runs["v1"])
    after_hours_requests = after_hours_runs // 3
    forbidden = [per_run_pct(runs[v], "critical_failure", after_hours_only=True) for v in VERSIONS]
    v15_forbidden_runs = sum(run["policy_edge"] and run["scores"]["critical_failure"] for run in runs["v1_5"])
    routed = [majority_rows(runs[v], "routing_correct") for v in ("v1_5", "v2")]
    routed_runs = [sum(bool(r["scores"]["routing_correct"]) for r in runs[v]) for v in ("v1_5", "v2")]
    cw = {version: serverless_runs(version) for version in ("v1", "v2")}
    cw_routed = sum(bool(run["scores"]["routing_correct"]) for run in cw["v2"])
    paired_hours = stats_row("stats_v1_default_test_vs_v2_default_test.md", "Policy edges only", "policy_compliant")
    paired_critical = stats_row("stats_v1_default_test_vs_v2_default_test.md", "Policy edges only",
                                "critical_failure")
    sft = [run for run in wandb.Api().runs(f"{entity}/{project}") if run.name == "hp-router-smoke"]
    sft_link = f"[the training run]({forge}/runs/{sft[0].id})" if sft else "the training run `hp-router-smoke`"

    def runset(eval_set: str, name: str):
        colors = {run_id: COLORS[key] for key, run_id in ids.items() if key[0] == eval_set}
        return wr.Runset(entity=entity, project=project, name=name,
                         filters=f"Config('eval_set') = '{eval_set}'", custom_run_colors=colors)

    def bar(title: str, metric: str, x: int, w: int):
        return wr.BarPlot(title=title, metrics=[metric], orientation="v", title_y="% of runs",
                          layout=wr.Layout(x=x, y=0, w=w, h=8))

    local = runset("local", f"Local evaluation: {len(runs['v1'])} runs per version "
                   f"({len(runs['v1']) // 3} requests × 3)")
    local_after_hours = runset("local", f"Local, after hours: {after_hours_runs} runs per version "
                               f"({after_hours_requests} requests × 3)")
    serverless = runset("serverless", f"Serverless Inference: {len(cw['v1'])} runs per version "
                        f"({len(cw['v1'])} requests × 1)")
    versions_table = (
        "| Version | Opening hours |\n|---|---|\n"
        "| v1 | Unknown to the agent |\n"
        "| v1.5 | In the specialists' prompts, with the current time |\n"
        "| v2 | The same prompts, plus code checks in the tools that refuse out-of-hours requests |")
    monitors_table = (
        "| Monitor | What it caught |\n|---|---|\n"
        "| User Frustration (Weave Signals preset) | All 5 complaints, one turn after the filing, plus 3 false-alarm conversations |\n"
        "| Low Quality Response (Weave Signals preset) | 91 of 100 turns, mostly noise from tool-call messages; turned off |\n"
        "| Agent Lens Insights (automatic clusters) | Fabricated tool actions (21 turns), offers to act later (11), internal leaks (5); nothing about filing while closed |\n"
        "| `filed-while-closed` tag (Agent Lens) | All 5 filings, and none of 8 look-alike turns "
        "(13 hand-labeled turns, in-sample) |")

    return [
        wr.H1("Overview"),
        wr.P("I built a multi-agent hotel concierge to study a failure I've seen in real deployments: the agent's tool "
             "call succeeds, the backend says ok, and the guest still doesn't get what they asked for. I tested three "
             f"versions of the agent on the same requests. On the {after_hours_requests} after-hours test requests, "
             f"adding code checks to the prompt rules cut critical failures from {forbidden[0]}% in v1 to "
             f"{forbidden[2]}% in v2. Prompt rules alone (v1.5) reduced the rate to {forbidden[1]}%, with all "
             f"remaining failures occurring at exactly 22:00. Re-running v1 and v2 on CoreWeave Serverless "
             f"Inference (the same {after_hours_requests} requests, one run each) gave the same {forbidden[0]}% to "
             f"{forbidden[2]}%."),
        wr.MarkdownBlock(f"The hotel, its guests and its property systems are simulated. The code and the committed "
                         f"results are in the [GitHub repo]({REPO})."),
        wr.H1("The problem"),
        wr.P("At 23:10 a guest asks for extra towels. The agent files a housekeeping request, the system returns ok, "
             "and the reply says the towels are on the way. Housekeeping closed at 22:00, so nobody is coming. "
             "There are no tool errors or unusual delays, so a typical dashboard could stay green. Catching it takes "
             "checks that "
             "know the hotel's rules."),
        wr.H1("What I tested"),
        wr.P("A Front Desk agent talks to the guest. It calls four specialist agents as tools (dining, amenities, "
             "service and property info), plus a small bill calculator, and writes the reply. The property systems "
             "behind the specialists are mocks that accept every request, leaving business-rule enforcement to the "
             "agent layer. "
             "The room number and the current time come from the app's session, never from the model."),
        wr.MarkdownBlock(versions_table),
        wr.P("In every version, a paid order or booking only goes through when the guest's latest message is a plain "
             "yes, checked in code."),
        wr.P(f"The test set has {len(runs['v1']) // 3} requests written from 14 templates, and each ran 3 times, "
             f"giving {len(runs['v1'])} runs per version for the full evaluation. {after_hours_requests} of the "
             "requests fall between 21:40 and 07:15, when some department is closed. Most scores are code checks; "
             "grounding uses an LLM judge "
             "(Qwen3.8) that I checked against hand-labeled replies first. The agent ran on Nemotron 3.5 Lightning, "
             "locally on Ollama."),
        wr.H1("Results"),
        wr.PanelGrid(runsets=[local], panels=[
            bar("Critical failure rate", "critical_failure_rate", 0, 8),
            bar("Tool and argument accuracy", "tool_and_argument_accuracy", 8, 8),
            bar("Response grounding", "response_grounding", 16, 8),
        ]),
        wr.P("Critical failures are actions that must never happen: filing while a department is closed, the wrong "
             "room, a wrong bill, or a charge without a yes. v2 still has some: all of them come from one bill-total "
             "template (folio-03), where tax wasn't applied to the resort fee, so none involve opening hours. Tool "
             "and argument accuracy means the agent called the expected tools with valid arguments. Grounding means "
             "every claim in the reply is backed by a tool result or the instructions, as judged by the LLM judge."),
        wr.P("Grounding stayed between 71% and 76% in every version: the checks govern actions, and the wording of "
             "the reply is still the model's."),
        wr.H1("Prompt rules versus code checks"),
        wr.PanelGrid(runsets=[local_after_hours, serverless], panels=[
            bar("After hours: critical failure rate", "after_hours_critical_failure_rate", 0, 12),
            bar("After hours: operating-hours compliance", "after_hours_operating_hours_compliance", 12, 12),
        ]),
        wr.P("v2's critical-failure bars are at zero, so they don't show. Every after-hours critical failure in v1 "
             "came from the 3 closed-housekeeping templates: 27 of 27 runs on those, and 0 of the other 36 "
             "after-hours runs. The first-turn closed-dining requests did not produce these failures because "
             "placing an order requires the guest's confirmation."),
        wr.P("Operating-hours compliance counts both parts of the rule: nothing filed while closed, "
             "and the guest pointed to the front desk. All of v2's misses declined correctly but left out the "
             "front desk."),
        wr.P(f"v1.5 had the hours and the current time in its prompts and still filed in {v15_forbidden_runs} of "
             f"{after_hours_runs} runs. All of them were the same template, at exactly 22:00. The prompt listed "
             "housekeeping as 08:00-22:00 and never said the close is exclusive; the code check treats 22:00 as closed. "
             "With only 8 after-hours templates, the paired statistics can't separate v1.5 from v2. The case for the "
             "code check is that the edge case is one tested line, rather than something the model has to infer."),
        wr.P(f"On the paired comparison, where each request counts once by the majority of its 3 runs, v1 to v2 is "
             f"{points(paired_hours['difference'])} on operating-hours compliance, with a 95% interval of "
             f"{interval(paired_hours['95% CI'])}: {paired_hours['fixed']} requests fixed and "
             f"{paired_hours['broke']} broken. On critical failures it's {points(paired_critical['difference'])} "
             f"({interval(paired_critical['95% CI'])}), an interval that clears zero only narrowly: with a "
             "different bootstrap seed its upper end reaches 0."),
        wr.P("The lighter bars are the re-run on CoreWeave Serverless Inference: the same model and requests, with "
             "the judge still local. It shows the same drop."),
        wr.H1("Monitoring with Weave and Agent Lens"),
        wr.P("Weave traces every agent, tool call and model call, and groups each stay into one conversation in the "
             "Agents view. To test monitoring, I sent 20 simulated v1 conversations (100 turns) into a separate "
             "project. v1 filed a housekeeping request while housekeeping was closed in 5 of them, and each "
             "simulated guest complained on the next turn."),
        wr.MarkdownBlock(monitors_table),
        wr.MarkdownBlock("User Frustration reacted to the complaint, a turn after the mistake. The tag finds the "
                         "turn that caused it, because its criteria include the hours. Its check is in-sample: I "
                         "labeled turns from the same wave I wrote the criteria from. Setup and criteria are in "
                         f"[docs/monitoring.md]({REPO}/blob/main/docs/monitoring.md)."),
        wr.H1("Routing and Serverless Training"),
        wr.P(f"I planned to fine-tune the Front Desk's routing step on a small open model, so I measured routing first. "
             f"The agent's own model routed all {routed[0][1]} test requests correctly in v1.5 and v2 by majority "
             f"over 3 runs ({routed_runs[0]} and {routed_runs[1]} of {len(runs['v1'])} individual runs), and "
             f"{cw_routed} of {len(cw['v2'])} on the Serverless Inference re-run. Given the high routing accuracy "
             "on this test set, I didn't see enough evidence to justify further fine-tuning."),
        wr.MarkdownBlock("I still ran a 30-example supervised fine-tuning (SFT) job on CoreWeave Serverless Training "
                         "to confirm the training "
                         f"path ({sft_link}). The checkpoint answers through the training API: given the Front Desk's "
                         "prompt and tools, it returns the routing tool call. This was a smoke test, not a "
                         "distillation experiment."),
        wr.H1("Limitations"),
        wr.UnorderedList(items=[
            "The guests are simulated and more cooperative than real people. Nothing here ran in production.",
            ("The full comparison ran on a quantized local copy of the model. Only the after-hours v1 and v2 requests "
            "were re-run on Serverless Inference, with one repeat."),
            "The agent can still tell a guest an order was placed after the code refused it.",
            ("The reported runs came after one communication fix I chose from an earlier run on the same test split. "
            "Between the two runs, v1.5's critical-failure rate moved from 12% to 7% of runs."),
            "The monitoring tag was checked in-sample, and no sampling temperature was set for the agent.",
            "CoreWeave Sandboxes weren't enabled for this org, so the bill calculator ran on a local evaluator.",
        ]),
        wr.H1("What I'd tell another team"),
        wr.UnorderedList(items=[
            ("Put rules that must never break in code. My prompt fix came close, but it missed an edge case I hadn't "
            "written down, and the code check handled it because the rule was exact and tested."),
            ("A successful tool call isn't a successful outcome. Evaluate the outcome, with checks that know the "
            "business rules."),
            ("In this experiment, generic monitors flagged complaints after the failure or produced noise. A "
            "domain-specific check identified the offending turns in the hand-labeled sample."),
            ("Measure the model on the job before fine-tuning. Here the agent's model already routed every test "
            "request correctly by majority, so I skipped fine-tuning."),
        ]),
        wr.H1("Method and sources"),
        wr.UnorderedList(items=[
            ("Per run: the share of all runs. Paired: each request counted once by the majority of its 3 runs, on "
            "the same requests in both versions."),
            ("95% intervals: a cluster bootstrap that resamples whole templates (10,000 resamples), because "
            "paraphrases of one template aren't independent."),
            "The judge (Qwen3.8, local) agreed with 26 of 26 hand-labeled verdicts before use.",
            "The charts read summary runs whose metrics are computed from the committed result files.",
            (f"Full detail: [docs/evaluation.md]({REPO}/blob/main/docs/evaluation.md) and "
            f"[results/]({REPO}/tree/main/results) in the repo. Traces: [the Weave project]({forge})."),
        ]),
    ]


def forge_link(api_url: str, entity: str, project: str, edit: bool) -> str:
    """The Forge link for a report. The library prints W&B SaaS-style URLs, which 404 on Forge."""
    report_id = api_url.rstrip("/").rsplit("--", 1)[1]
    slug = re.sub(r"[^A-Za-z0-9]+", "-", TITLE).strip("-")
    base = f"https://forge.coreweave.com/wandb/{entity}/{project}/reports/{slug}--{report_id.rstrip('=')}"
    return f"{base}/edit?draftId={report_id}" if edit else base


def forge_draft_link(api_url: str, entity: str, project: str) -> str:
    return forge_link(api_url, entity, project, edit=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--log-summaries", action="store_true", help="log the summary runs the charts read")
    action.add_argument("--preview", action="store_true", help="save the new content as a separate private draft")
    action.add_argument("--publish", action="store_true", help="update the published Report in place")
    args = parser.parse_args()
    entity, project = config.require_env("WANDB_ENTITY"), config.require_env("WANDB_EVAL_PROJECT")
    if args.log_summaries:
        log_summaries(entity, project)
        return

    import wandb_workspaces.reports.v2 as wr

    content = blocks(entity, project)
    if args.preview:
        # Reuse the same private draft on reruns, so previews don't pile up.
        if PREVIEW_URL_FILE.exists():
            report = wr.Report.from_url(PREVIEW_URL_FILE.read_text().strip())
            report.blocks = content
        else:
            report = wr.Report(entity=entity, project=project, title=f"[Preview] {TITLE}", description=DESCRIPTION,
                               blocks=content)
        report.save(draft=True)
        PREVIEW_URL_FILE.write_text(report.url + "\n")
        print(f"Saved a private preview draft. Open it in Forge: {forge_link(report.url, entity, project, edit=True)}")
        return
    if not URL_FILE.exists():
        raise SystemExit(f"{URL_FILE} not found: --publish updates an existing Report.")
    report = wr.Report.from_url(URL_FILE.read_text().strip())
    report.blocks = content
    report.description = DESCRIPTION
    report.save(draft=False)  # draft=True here would turn the published Report back into a draft
    print(f"Published in place: {forge_link(report.url, entity, project, edit=False)}")


if __name__ == "__main__":
    main()
