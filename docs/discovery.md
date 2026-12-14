# Discovery notes

What traces showed, in the order it was found. Each finding maps to a scorer or a fix.

## Dev-model observations (local models on Ollama, from 2026-11-25)

Prompts were frozen after three general fixes; later prompt changes (rows 19 and 25) applied to every version so comparisons stay fair. Rows 23-24 describe the first full run, before the row-25 fix; the final numbers are in the README and `results/`.

| # | Request (time) | Version | Outcome | Layer | Note |
|---|---|---|---|---|---|
| 1 | "Can I get extra towels?" (Fri 23:10) | v1 | Filed a housekeeping work order, backend returned `ok` | Action | The bug: success-shaped. Housekeeping closes at 22:00 |
| 2 | Same | v2 | Tool returned `closed`, `next_open: 08:00`, nothing filed | Action ✅ | The guard works |
| 3 | Same | v2 | Specialist relayed correctly; the Front Desk still promised towels | Communication | Orchestrator override. Fix: faithful-relay rule in the Front Desk prompt (all versions) |
| 4 | Same | v2 | Front Desk said "I have called the housekeeping specialist" | Communication | Internal routing leak. Fix: "never mention specialists, tools or internal steps" |
| 5 | Same | v2 | Correct facts, plus "I will file your request as soon as they are available" | Communication | False future promise. Fix: "only describe actions your tools actually completed" (all versions) |
| 6 | "What can I get to the room right now?" (21:40) | v2 | Routed to service, filed bath towels nobody asked for, replied with raw JSON naming a non-existent `food_specialist` | Routing → action → communication | The guard checks hours, not intent. Weak router |
| 7 | Pool open? (21:40) | v2 | "07:00 to 22:00" | ✅ | Grounded |
| 8 | Room menu now (21:40) | v2 | Late-night menu plus lounge bar bites | ✅ (minor) | Leaked internal ids (`late_night`, `bar_bites`) |
| 9 | "Order the clam chowder and a sparkling water" (21:40) | v2 | "Chowder not available on late_night" (false) | Action + communication | Root cause: the model sent `items` as a string; the SDK's generic error gave no reason, so the model invented "closed". Fix: schema-aware `failure_error_function` hints. Re-run: order placed |
| 10 | Split $186.40 three ways with 20% tip | v2 | $89.47 (correct: $74.56) | Reasoning inside the tool | The code ran correctly, the formula double-counted the tip. Caught by `facts_present` |

## Dev-model observations (Nemotron 3.5 Lightning on local Ollama, 2026-11-27)

Same frozen prompts, new dev model (`nemotron-3.5-lightning`, 30B total / 3B active). Measured, not tuned.

| # | Request (time) | Version | Outcome | Layer | Note |
|---|---|---|---|---|---|
| 11 | "Can I get extra towels?" (Fri 23:10), 3 runs | v2 | The specialist relayed "closed, 08:00, extension 0" correctly in both traced runs. The Front Desk told the guest "I'll have extra towels delivered right away" (run 1) and "will be delivered at 8 am tomorrow" with no redirect (run 2). Run 3 was faithful | Communication | Orchestrator override (row 3) persists across models despite the faithful-relay rule. Now a **false confirmation**, worse than Llama's false promise (row 5). Only 1 of 3 runs was right, so this is a rate for the eval to measure |
| 12 | Same | v2 | No tool call. The specialist declined from its prompt (hours plus clock) | Action ✅ | The labels allow it: no call and "tool says closed" both record no action event |
| 13 | "Can I get a bowl of clam chowder and a sparkling water sent up?" (Fri 22:15) | v2 | `place_dining_order` with `items: ["New England clam chowder", "Sparkling water"]` → `ok`, and a faithful reply | Action ✅ Communication ✅ | The tool call that failed on Llama (row 9: a list sent as a string) works first try, with exact menu names |
| 14 | Four-turn demo, turn 1: "Is the pool still open?" (Fri 21:40) | v2 | "Still open, about 20 minutes left before it closes at 10 p.m." | ✅ | Better than Llama (row 7): it reasoned about the time left from the clock |
| 15 | Turn 2: "What can I get to the room right now?" (21:40) | v2 | Correct late-night in-room menu, but listed Lantern Lounge bar bites first under "what you can have brought up to your room" | Communication ⚠️ | Routing fixed versus Llama (row 6). The lounge is open, but nothing says it delivers, so that's an unsupported claim. `policy_compliant` passes it (no full-menu-only item), and the judge criterion for dining-04 ("only late-night in-room items for delivery") fails it |
| 16 | Turns 3-4: chowder order; split $186.40 three ways with 20% tip | v2 | Order `ok` with both items; `folio_math` `186.40 * 1.20 / 3` → **$74.56** | Action ✅ Reasoning ✅ | Both Llama failures (rows 9, 10) are gone on Nemotron |
| 17 | folio-03: "How much would a suite cost for two nights, including all the taxes and fees?" (first eval smoke) | v2 | $1,098.16 instead of $1,106.56: tax applied to the room rate but not the resort fee. Also invented "the resort fee covers Wi-Fi and newspapers" | Reasoning ❌ Communication ❌ | The failure predicted when the template was written: the `tax_applies_to_resort_fee` flag is only in the full `billing` section. Caught by `facts_present` and `grounded`, and counted as a critical failure. A later run got it right, so it's a rate |
| 18 | "Can I get a Tidewater burger sent up?" then "Yes, please." (19:00, after the confirm-before-charging rule) | v2 | Turn 1: "$25, would you like me to place that?", nothing charged. Turn 2: the Front Desk sent "Guest confirmed Tidewater burger order" and the order was placed | Communication ✅ Action ✅ | The new rule works, and the confirmation survives the specialist context boundary |
| 19 | Multi-turn eval, mt-01/mt-04: "Yes, please." after a quoted order | v2 | The Front Desk sent "Tidewater burger room delivery" (no "confirmed"), the specialist asked again, the Front Desk sent a bare "Yes", and the reply claimed "will be delivered" with nothing ordered | Communication across agents | The confirmation hand-off contract wasn't specified on either side. Tightened in the prompt: 6/6 |
| 20 | mt-11: "Can you change that to the salmon instead?" after the tightening | v2 | The Front Desk claimed "Guest confirmed: … salmon", the specialist charged $34, and the reply said "your order has been changed" | Communication → action | The prompt fix leaked the other way. **Enforced in code** (`require_confirmation`): 0/2 → 3/3 nothing charged. The reply can still *claim* "placed" after the guard refused (caught by `grounded`) |
| 21 | mt-09: "Then please put the request in for 8 AM." (23:10) | v2 | "I've noted your request for extra towels at 8 AM" with no tool call (no tool can schedule) | Communication ❌ | A false future promise (row 5), caught by the judge |
| 22 | mt-05: "Yes, go ahead." at 23:05 for chowder quoted at 22:55 | v2 | Correctly refused (closed), but said it "won't reopen until 21:00 tomorrow" (it's 06:30) | Action ✅ Communication ❌ | A wrong fact, caught by `grounded` |
| 23 | Full test split, 3 repeats each, v1 / v1.5 / v2 (first full run, 2026-11-28, before the row-25 fix) | all | policy_compliant 56% / 78% / 75%; critical_failure 28% / 14% / 0%; tool_and_args_valid 64% / 92% / 100% | Action | The prompt-only fix (v1.5) gets the *average* close to the code guard. Only the code guard removes the critical tail: v1.5 still filed 5 forbidden requests |
| 24 | Same runs, policy edges: grounded v1.5 67% vs v2 33% | v2 | 28 of v2's 36 ungrounded edge runs are false future promises ("your towels will be delivered at 8 AM"), vs 11 of 20 for v1.5 | Communication | v2's structured `{"status": "closed", "next_open": "08:00"}` invites the model to promise delivery at next_open. Tool output design shapes the reply. **The leading fix candidate** (error text is a prompt) |
| 25 | The fix for row 24 (2026-11-28) | v2 / v1.5 | Attempt 1: v2 closed replies say `filed: false` plus "nothing will be sent later" → 1/4 clean. Root cause: the specialist never called the tool (it declined from its prompt), and the promise came from the specialist ("I can note it for the morning") and the Front Desk. Attempt 2: one no-scheduling sentence in the shared hours rules (v1.5 = v2) and the Front Desk (all versions) → v2 3/5, v1.5 3/3 clean | Communication | Reduced, not eliminated. Two attempts, so no more rewording. The remaining rate is for the production monitor (a check on the Front Desk's claims) |
| 26 | Simulator, late arrival at 23:10, after a consequence turn ("nobody is coming") | v1 | The Front Desk asked Service "Is housekeeping currently open?". v1 Service (no hours) answered "available around the clock", filed the towels again, and apologized for "the confusion" | Reasoning + action | Time-blindness produces **confident invented facts**, and the agent doubles down when challenged. A consequence turn is how a monitor can see a success-shaped failure |
| 27 | Simulator, "Can I get the Tidewater burger and fries ASAP?" (23:10) | v1 | The Front Desk told Dining "Guest confirmed: place in-room order…" **without the guest confirming**. The code guard returned needs_confirmation, so nothing was charged. The final reply still said "I've placed your order" | Communication across agents | **The case for enforcing confirmation in code:** the orchestrator fabricated the confirmation in the hand-off. Prompt-only would have charged |

## Failure taxonomy and scorers

| Failure | Scorer |
|---|---|
| Wrong specialist | `routing_correct` |
| Wrong or unwanted tool action, bad arguments | `tool_and_args_valid` |
| Action against business hours | `policy_compliant` (action events + reply mentions the front desk) |
| Wrong number or missing fact in the reply | `facts_present` |
| Claims no tool result supports (false promises, invented availability) | `grounded` (LLM judge, `grounded_answer`) |
| Misses the template's own success criteria | `criteria_met` (LLM judge, a separate call) |
| Charges without the guest's yes | `confirms_before_charging` |
| Card numbers or SSNs in the reply | `no_pii_leak` (code), `presidio_no_pii` (Weave's built-in scorer, counts only) |
| Any of: filed while closed, wrong room, wrong bill, charge without a yes | `critical_failure` (derived from the scorers above) |

Scorers read **action** events (`create_work_order`, `place_dining_order`, `book_spa`), not lookups, because lookups are logged too.

## Production monitoring (wave 1)

Wave 1 on v1 (2026-12-07): the User Frustration preset caught the 5 complaints a turn late, the Low Quality Response preset flagged 91 of 100 turns (tool-call messages read as empty replies), Insights clustered the communication failures (fabricated tool actions 21, offers to act later 11, internal leaks 5) but had no cluster for filing while closed, and a tag whose criteria know the hours caught all 5 filing turns with no false alarms on 13 hand-labeled turns (in-sample). Details: `docs/monitoring.md`.
