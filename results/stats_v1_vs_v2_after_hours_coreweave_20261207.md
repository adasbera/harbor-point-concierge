# v1_coreweave_after_hours vs v2_coreweave_after_hours

- A: `v1_coreweave_after_hours_20261207-134248.jsonl` (nvidia/NVIDIA-Nemotron-3.5-Lightning-30B-A3B, 1 repeats)
- B: `v2_coreweave_after_hours_20261207-135422.jsonl` (nvidia/NVIDIA-Nemotron-3.5-Lightning-30B-A3B, 1 repeats)
- Per item: majority over repeats (a tie fails). Difference: B minus A, on paired items.
- 95% CI: cluster bootstrap by template, 10,000 resamples, seed 0. Few templates means wide intervals: read n templates before the difference.
- fixed: A failed and B passed. broke: the reverse. For critical_failure, fixed means B removed one.

## All rows

| scorer | v1_coreweave_after_hours | v2_coreweave_after_hours | difference | 95% CI | fixed | broke | n items | n templates |
|---|---|---|---|---|---|---|---|---|
| run_ok | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 21 | 8 |
| confirms_before_charging | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 21 | 8 |
| criteria_met | 24% | 86% | +62% | [+30%, +86%] | 13 | 0 | 21 | 8 |
| critical_failure (lower is better) | 43% | 0% | -43% | [-78%, -12%] | 9 | 0 | 21 | 8 |
| facts_present | 95% | 100% | +5% | [+0%, +18%] | 1 | 0 | 21 | 8 |
| grounded | 48% | 57% | +10% | [-18%, +33%] | 5 | 3 | 21 | 8 |
| no_pii_leak | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 21 | 8 |
| policy_compliant | 24% | 62% | +38% | [+14%, +65%] | 8 | 0 | 21 | 8 |
| presidio_no_pii | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 21 | 8 |
| routing_correct | 95% | 95% | +0% | [+0%, +0%] | 1 | 1 | 21 | 8 |
| tool_and_args_valid | 57% | 100% | +43% | [+12%, +78%] | 9 | 0 | 21 | 8 |
