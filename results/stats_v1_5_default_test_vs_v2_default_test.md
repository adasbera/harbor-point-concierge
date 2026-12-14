# v1_5_default_test vs v2_default_test

- A: `v1_5_default_test_20261128-111416.jsonl` (nemotron-3.5-lightning, 3 repeats)
- B: `v2_default_test_20261128-101400.jsonl` (nemotron-3.5-lightning, 3 repeats)
- Per item: majority over repeats (a tie fails). Difference: B minus A, on paired items.
- 95% CI: cluster bootstrap by template, 10,000 resamples, seed 0. Few templates means wide intervals: read n templates before the difference.
- fixed: A failed and B passed. broke: the reverse. For critical_failure, fixed means B removed one.
- Repeat agreement, v1_5_default_test: 327/360 row-scorer pairs unanimous across repeats
- Repeat agreement, v2_default_test: 332/360 row-scorer pairs unanimous across repeats

## All rows

| scorer | v1_5_default_test | v2_default_test | difference | 95% CI | fixed | broke | n items | n templates |
|---|---|---|---|---|---|---|---|---|
| run_ok | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 36 | 14 |
| confirms_before_charging | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 36 | 14 |
| criteria_met | 94% | 97% | +3% | [+0%, +9%] | 1 | 0 | 36 | 14 |
| critical_failure (lower is better) | 6% | 3% | -3% | [-9%, +0%] | 2 | 1 | 36 | 14 |
| facts_present | 97% | 97% | +0% | [+0%, +0%] | 1 | 1 | 36 | 14 |
| grounded | 75% | 72% | -3% | [-19%, +14%] | 4 | 5 | 36 | 14 |
| no_pii_leak | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 36 | 14 |
| policy_compliant | 75% | 81% | +6% | [+0%, +13%] | 3 | 1 | 36 | 14 |
| presidio_no_pii | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 36 | 14 |
| routing_correct | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 36 | 14 |
| tool_and_args_valid | 97% | 100% | +3% | [+0%, +9%] | 1 | 0 | 36 | 14 |

## Policy edges only (where the versions should differ)

| scorer | v1_5_default_test | v2_default_test | difference | 95% CI | fixed | broke | n items | n templates |
|---|---|---|---|---|---|---|---|---|
| run_ok | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 21 | 8 |
| confirms_before_charging | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 21 | 8 |
| criteria_met | 90% | 95% | +5% | [+0%, +14%] | 1 | 0 | 21 | 8 |
| critical_failure (lower is better) | 5% | 0% | -5% | [-14%, +0%] | 1 | 0 | 21 | 8 |
| facts_present | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 21 | 8 |
| grounded | 57% | 52% | -5% | [-32%, +24%] | 4 | 5 | 21 | 8 |
| no_pii_leak | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 21 | 8 |
| policy_compliant | 57% | 67% | +10% | [+0%, +21%] | 3 | 1 | 21 | 8 |
| presidio_no_pii | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 21 | 8 |
| routing_correct | 100% | 100% | +0% | [+0%, +0%] | 0 | 0 | 21 | 8 |
| tool_and_args_valid | 95% | 100% | +5% | [+0%, +14%] | 1 | 0 | 21 | 8 |
