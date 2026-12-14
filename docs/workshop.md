# Running this as a customer workshop

A 2-hour hands-on session on the customer's own agent, using this repo as the template. The goal is that they leave with their own traces, eval suite and monitoring plan, not a copy of this demo.

## Before the session

- The customer picks one agent and one workflow that matters to the business, plus 3 to 5 failures they already know about.
- A Forge account with Weave, and an OpenAI-compatible model endpoint (Serverless Inference or their own).
- One engineer who can run their agent locally.

## Agenda

| Time | Step | What they do | What this repo shows |
|---|---|---|---|
| 0:00-0:30 | Trace it | Add `weave.init` to their agent and run a few real requests. Read one trace together, span by span | `src/concierge/config.py` (`init_weave`), the Agents view, PII redaction settings |
| 0:30-1:00 | Write the test cases | Turn their known failures into about 20 hand-written cases with the right answer written down | `evals/templates.py`: the answer comes from the case, not from a model |
| 1:00-1:30 | Score and compare | Write one deterministic scorer for their business rule, run a baseline, make one fix, run again on the same rows | `evals/scorers.py` (`policy_compliant`), `evals/run_eval.py`, `evals/stats.py` |
| 1:30-1:50 | Monitor | Pick the generic Signals to keep, and write one tag whose criteria encode their rule. Check it in the Alignment tab against hand labels before turning it on | `docs/monitoring.md`: generic presets vs a rule-aware tag |
| 1:50-2:00 | Plan | Which monitors go live, which job is a candidate for a smaller model (measure the gap first), and what success looks like in 30 days | `post_training/`, and the "measure the gap" result in `docs/evaluation.md` (Post-training) |

## What to swap for a new domain

- **Domain-specific:** `data/property/hotel.json`, `src/concierge/tools.py`, `property_systems.py`, `evals/templates.py`, `evals/multiturn.py`.
- **Reusable as is:** the eval runner, the scorer structure, the cluster-bootstrap stats, judge calibration, the guest simulator with consequence turns, the confirmation guard, the teacher-call capture for SFT, and the Report builder.

## The one lesson to leave behind

The expensive failures look like success: the tool returns `ok` and the outcome is still wrong. Put business rules in code, test them with cases a person wrote, and give production a monitor that knows the rules.
