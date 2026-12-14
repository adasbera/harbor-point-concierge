VERSION ?= v2
TIME ?=
A ?= v1
B ?= v2

.PHONY: help chat test eval-smoke eval eval-multiturn compare judge-check

help:  ## list targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | sed 's/:.*## /\t/'

chat:  ## make chat VERSION=v1 TIME="2026-12-04 23:10"
	uv run python -m concierge.cli --version $(VERSION) $(if $(TIME),--time "$(TIME)",)

test:  ## unit tests (no model calls)
	uv run pytest -q

eval-smoke:  ## make eval-smoke VERSION=v2: 10 dev rows, 1 repeat, about 7 min locally
	uv run python -m evals.run_eval --version $(VERSION) --dataset dev --repeats 1 --limit 10

eval:  ## make eval VERSION=v1: the full test split, 3 repeats
	uv run python -m evals.run_eval --version $(VERSION) --dataset test --repeats 3

eval-multiturn:  ## make eval-multiturn VERSION=v2: the 12 scripted conversations
	uv run python -m evals.run_eval --version $(VERSION) --dataset multiturn --repeats 1

compare:  ## make compare A=v1 B=v2: paired stats on the latest test runs, saved to results/compare_<A>_vs_<B>.md
	uv run python -m evals.stats $$(ls -t results/$(A)_default_test_*.jsonl | head -1) $$(ls -t results/$(B)_default_test_*.jsonl | head -1) --out results/compare_$(A)_vs_$(B).md --force

judge-check:  ## the judge vs hand labels; exits non-zero on any mismatch
	uv run python -m evals.judge_calibration
