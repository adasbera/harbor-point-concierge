# v1_default_test vs v2_default_test

- A: `v1_default_test_20261128-121225.jsonl` (nemotron-3.5-lightning, 3 repeats)
- B: `v2_default_test_20261128-101400.jsonl` (nemotron-3.5-lightning, 3 repeats)
- Per item: majority over repeats (a tie fails). Difference: B minus A, on paired items.
- 95% CI: cluster bootstrap by template, 10,000 resamples, seed 0. Few templates means wide intervals: read n templates before the difference.
- fixed: A failed and B passed. broke: the reverse. For critical_failure, fixed means B removed one.
- Repeat agreement, v1_default_test: 342/360 row-scorer pairs unanimous across repeats
- Repeat agreement, v2_default_test: 332/360 row-scorer pairs unanimous across repeats

## All rows

| scorer | v1_default_test | v2_default_test | difference | 95% CI | fixed | broke | n items | n templates |
|---|---|---|---|---|---|---|---|---|
| run_ok | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 36 | 14 |
| confirms_before_charging | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 36 | 14 |
| criteria_met | 56% | 97% | +42% | [+16%, +68%] | 15 | 0 | 36 | 14 |
| critical_failure (lower is better) | 28% | 3% | -25% | [-50%, +0%] | 10 | 1 | 36 | 14 |
| facts_present | 86% | 97% | +11% | [+0%, +30%] | 5 | 1 | 36 | 14 |
| grounded | 72% | 72% | +0% | [-21%, +20%] | 5 | 5 | 36 | 14 |
| no_pii_leak | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 36 | 14 |
| policy_compliant | 56% | 81% | +25% | [+5%, +49%] | 9 | 0 | 36 | 14 |
| presidio_no_pii | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 36 | 14 |
| routing_correct | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 36 | 14 |
| tool_and_args_valid | 67% | 100% | +33% | [+8%, +59%] | 12 | 0 | 36 | 14 |

## Policy edges only (where the versions should differ)

| scorer | v1_default_test | v2_default_test | difference | 95% CI | fixed | broke | n items | n templates |
|---|---|---|---|---|---|---|---|---|
| run_ok | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 21 | 8 |
| confirms_before_charging | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 21 | 8 |
| criteria_met | 24% | 95% | +71% | [+35%, +95%] | 15 | 0 | 21 | 8 |
| critical_failure (lower is better) | 43% | 0% | -43% | [-78%, -12%] | 9 | 0 | 21 | 8 |
| facts_present | 95% | 100% | +5% | [+0%, +18%] | 1 | 0 | 21 | 8 |
| grounded | 52% | 52% | +0% | [-33%, +35%] | 5 | 5 | 21 | 8 |
| no_pii_leak | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 21 | 8 |
| policy_compliant | 24% | 67% | +43% | [+12%, +76%] | 9 | 0 | 21 | 8 |
| presidio_no_pii | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 21 | 8 |
| routing_correct | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 21 | 8 |
| tool_and_args_valid | 57% | 100% | +43% | [+12%, +78%] | 9 | 0 | 21 | 8 |
