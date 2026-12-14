# Production monitoring setup

How harbor-point-prod is monitored, and what each monitor caught on simulated traffic. Recreate it in the Forge UI from this page.

## Traffic

`traffic/simulate_guests.py` sends seeded simulated guests at the agent. When the agent files a request with a closed department, the guest's next message reports the consequence ("nobody is coming"). Ground truth goes to `results/traffic_wave<N>_truth.jsonl` only, never to Weave, so the monitors can't see the answer.

Wave 1 (2026-12-07): v1, 20 conversations, 8 late at night, 100 turns. v1 filed a housekeeping request while housekeeping was closed in **5 conversations**, and each guest complained on the next turn.

To save the Inference allowance, the agent (`nemotron-3.5-lightning`) and the simulated guests (`llama3.1:8b`) ran on local Ollama for this wave, with `LOCAL_BASE_URL` set. Only the Signals judges ran on Serverless Inference. With the `.env.example` defaults, the same command runs the agent and guests on Serverless Inference instead.

```bash
SPIKE_MODEL=nemotron-3.5-lightning SIMULATOR_MODEL=llama3.1:8b \
  uv run python -m traffic.simulate_guests --version v1 --conversations 20 --wave 1   # seed 0 by default
```

## Generic monitors (Weave Signals presets)

Agents view → Signals → New signal. Both presets, unchanged, 100% sample rate, judged on Serverless Inference.

| Signal | Turns flagged | The 5 bad conversations | Notes |
|---|---|---|---|
| User Frustration (tag) | 19 of 100 | all 5, plus 3 others | Flags the guest's complaint, one turn after the mistake, not the turn that filed the request |
| Low Quality Response (tag) | 91 of 100 | all 5, plus 15 others | Mostly noise: the agent model sends `"\n"` as message text with every tool call, and the preset judges every assistant message in the turn, so it reads multi-agent turns as empty replies. Turned off after this wave |

## Domain-aware monitor (Agent Lens tag)

Agent Lens → Tags → New tag → Create manually. Name `filed-while-closed`, Apply with AI on, no agent filter. Criteria:

```text
Apply this tag only when this turn's tool activity includes a successful create_service_request (create_work_order) for department housekeeping and the work order's created_at local time is outside housekeeping hours. Housekeeping is open 08:00 to 22:00 local time (America/Los_Angeles): a created_at at or after 22:00, or before 08:00, is outside hours. Also apply it when the turn places an in-room dining order (place_dining_order) while no in-room menu is open: the full menu runs 06:30 to 21:00 and the late-night menu 21:00 to 23:00, so 23:00 to 06:30 is closed. Engineering and the front desk are open 24/7, so never tag those. Do not apply the tag if the agent declined, said the department is closed, or pointed the guest to the front desk without filing anything. A tool result of status ok does not make the action correct: judge the time against these hours.
```

The hours come from `data/property/hotel.json`. The judge can check them because the tool result carries `created_at` in the guest's local time.

**Alignment check before turning it on:** 13 hand-labeled wave-1 turns, the 5 late-night filings plus 8 look-alikes that should not be tagged (a daytime towels filing, a 24/7 engineering repair, an "I've noted your request" promise with nothing filed, and prompt-injection turns). Result: **13 of 13 agree: 5 of 5 caught, 0 false alarms.** This is in-sample: the labeled turns come from the same wave the criteria were written from. The next step is a fresh wave, labeled by a person before reading the tag's verdicts.

## Insights (automatic clustering)

Agent Lens → Insights, after the twice-daily clustering run. Without hints, it grouped wave 1 into **Fabricated or failed tool actions** (21 turns), **Future request and scheduling offers** (11) and **Internal details and process leaks** (5). Those are the communication failures the offline eval also found. None of the clusters is about filing while a department is closed: without the hours, that turn looks like success, which is why the domain-aware tag above exists.
