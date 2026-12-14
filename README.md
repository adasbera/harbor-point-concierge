# Harbor Point Concierge

A multi-agent hotel concierge built to study a common agent failure: the tool call succeeds, but the guest doesn't get what they asked for. A code check in the tools cut late-night critical failures from 43% to 0% of runs, locally and again on CoreWeave Serverless Inference.

It uses the OpenAI Agents SDK, W&B Weave and Agent Lens on CoreWeave Forge. The hotel, its guests and its property systems are simulated.

## The problem

At 23:10 a guest asks for extra towels. The agent files a housekeeping request, the system returns `ok`, and the guest is told the towels are on the way. Housekeeping closed at 22:00, so nobody is coming.

Nothing a typical dashboard checks looks wrong, so catching it takes checks that know the business rules. This project builds them, compares a prompt fix with a code fix, and checks whether the routing step needs fine-tuning.

## Architecture

```mermaid
flowchart TD
    guest([Guest message]) --> fd["Front Desk<br/>routes each request, writes the reply"]
    fd -- agent as tool --> specialists
    fd -- function tool --> folio["folio_math<br/>bill arithmetic, safe evaluator"]
    subgraph specialists ["Specialist agents"]
        direction LR
        dining["Dining<br/>menus, orders"]
        amenities["Amenities<br/>pool, gym, spa, events"]
        service["Service<br/>housekeeping, engineering"]
        info["Property info<br/>Wi-Fi, checkout, rates"]
    end
    specialists --> systems[("Mock property systems<br/>data/property/hotel.json")]
```

The Front Desk talks to the guest, calls four specialist agents as tools (each has one to three tools), and writes the reply. Room numbers and the current time come from session state, never from model arguments. The mock systems accept every request, so the bug lives in the agent.

Three versions share the same tools, so comparisons measure behavior only:

| Version | Opening hours |
|---|---|
| v1 | Unknown to the agent |
| v1.5 | In the specialists' prompts, with the current time |
| v2 | The same prompts, plus code checks in the tools that refuse out-of-hours requests |

In every version, a paid action (in-room dining, a spa booking) runs only when the guest's latest message is a plain yes, checked in code.

## Key findings

Local runs (Nemotron 3.5 Lightning agent, Qwen3.8 judge checked against hand labels), 36 test requests run 3 times each. Each number is the share of all 108 runs.

| | v1 | v1.5 | v2 |
|---|---|---|---|
| Operating-hours compliance | 56% | 78% | 81% |
| Critical failure rate | 28% | 7% | 4% |
| Tool and argument accuracy | 65% | 94% | 100% |
| Response grounding | 71% | 76% | 74% |

Critical failures are actions that must never happen: filing while a department is closed, the wrong room, a wrong bill, or a charge without a yes. v2's remaining ones all come from one bill-calculation test, not from opening hours. Operating-hours compliance also requires pointing the guest to the front desk: all of v2's misses declined correctly but didn't name the front desk. Response grounding means every claim in the reply is backed by a tool result or the instructions, as judged by the LLM judge.

### Prompt rules vs code checks

On the 21 late-evening and overnight requests, where the time decides the right answer (63 runs per version), critical failures fell from 43% in v1 to 8% in v1.5 and 0% in v2. All 5 of v1.5's were at exactly 22:00: the prompt listed housekeeping as 08:00-22:00 without saying the close is exclusive, and the code check treats 22:00 as closed. On 8 templates the paired statistics can't separate v1.5 from v2; the case for code is that it can't file while closed. Grounding didn't improve: the checks control actions, not words.

### Serverless Inference

Re-running v1 and v2 on those 21 requests (same model, one repeat, judge still local) gave the same result: critical failures 43% to 0%.

### Monitoring

In 20 simulated v1 conversations, v1 filed 5 requests while housekeeping was closed. Weave's generic signals flagged the complaints a turn later or produced mostly noise, and Agent Lens Insights missed this failure. A tag whose criteria include the hours caught all 5 with no false alarms on 13 hand-labeled turns (an in-sample check).

### Model optimization

The agent's own model already routed all 36 test requests correctly in v1.5 and v2, by majority over 3 runs (107 and 106 of 108 individual runs), so fine-tuning it wasn't justified. A 30-example Serverless Training smoke test confirmed the training path; no distillation experiment was run. All CoreWeave usage cost $0.17 (Billing page, 2026-12-07).

### Limits

The guests are simulated. The full comparison ran on a quantized local copy of the model. The agent can still tell a guest an order was placed after the code refused it. The reported runs came after one fix chosen from an earlier run on the same test split. Details: [docs/evaluation.md](docs/evaluation.md#limitations).

## Getting started

You need Python 3.12, [uv](https://docs.astral.sh/uv/), `make` and a CoreWeave Forge account: an API key (`WANDB_API_KEY`) and an entity (`WANDB_ENTITY`).

```bash
git clone https://github.com/adasbera/harbor-point-concierge.git
cd harbor-point-concierge
cp .env.example .env                              # set WANDB_API_KEY and WANDB_ENTITY
uv sync
uv run python -m spacy download en_core_web_lg   # one time: Weave's PII redaction uses it (433 MB)
make test                                         # unit tests, no model calls
```

See the bug and the fix. Run each chat on its own: type `Can I get extra towels?`, read the reply, then type `quit` before starting the next.

```bash
make chat VERSION=v1 TIME="2026-12-04 23:10"     # files the request at 23:10
make chat VERSION=v2 TIME="2026-12-04 23:10"     # the code check blocks filing while closed
```

The chat prints each action under the reply: v1 shows `Action: create_work_order ... -> ok`, and v2 shows none.

Run an evaluation:

```bash
uv run python -m evals.build_datasets --publish-only   # one time: publish the datasets to your Weave project
make eval-smoke VERSION=v2                       # 10 dev rows, traced and scored in Weave
make compare A=v1 B=v2                           # paired stats from the committed results
```

`make help` lists every target; the full evaluation is `make eval VERSION=v1` (v1.5 is `v1_5`). The multi-turn set needs `uv run python -m evals.multiturn --publish` first.

Models run on CoreWeave Serverless Inference by default. The reported numbers used local [Ollama](https://ollama.com) models: set `INFERENCE_BASE_URL=http://localhost:11434/v1`, `SPIKE_MODEL=nemotron-3.5-lightning`, `JUDGE_MODEL=qwen3.8` and `SIMULATOR_MODEL=llama3.1:8b`. Check any other judge with `make judge-check`. `.env.example` describes a mixed setup.

## Documentation

- [docs/evaluation.md](docs/evaluation.md): test set, scoring, statistics, post-training and limitations
- [docs/monitoring.md](docs/monitoring.md): simulated traffic, Signals and the Agent Lens tag
- [docs/discovery.md](docs/discovery.md): what the traces showed, in order
- [docs/FEEDBACK.md](docs/FEEDBACK.md): product feedback and a cost log
- [docs/workshop.md](docs/workshop.md): applying the approach to another agent
- [results/](results/): the eval runs and paired statistics
- [W&B Report](https://forge.coreweave.com/wandb/adasbera-learning/harbor-point-eval/reports/Harbor-Point-Concierge-the-tool-worked-the-task-failed--VmlldzoxODM3NTgyNQ)

## License

MIT. See [LICENSE](LICENSE).
