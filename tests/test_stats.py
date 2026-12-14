from pathlib import Path

import numpy as np
import pytest

from evals.build_datasets import write_jsonl
from evals.stats import (
    cluster_bootstrap,
    compare,
    label_for,
    majority,
    output_path,
    per_item,
    repeat_agreement,
    report,
)


def _record(row_id: str, template: str, repeat: int, edge: bool = False, run_ok: bool = True, **scores) -> dict:
    record = {"row_id": row_id, "template_id": template, "policy_edge": edge, "repeat": repeat, "run_ok": run_ok,
              "front_desk_model": "m"}
    if run_ok:
        record["scores"] = scores
    return record


def test_label_drops_the_timestamp() -> None:
    assert label_for(Path("results/v2_default_test_20261127-211344.jsonl")) == "v2_default_test"


def test_majority_ties_fail_and_empty_is_none() -> None:
    assert majority([True, True, False]) is True
    assert majority([True, False]) is False
    assert majority([]) is None
    # Lower is better (critical_failure): a tie counts as the bad outcome.
    assert majority([True, False], lower_is_better=True) is True


def test_crashed_repeats_count_only_in_run_ok_and_none_is_skipped() -> None:
    records = [
        _record("a-00", "a", 1, policy_compliant=True, grounded=None),
        _record("a-00", "a", 2, policy_compliant=True, grounded=True),
        _record("a-00", "a", 3, run_ok=False),
    ]
    items, templates, _ = per_item(records)
    assert items["a-00"]["run_ok"] is True  # 2 of 3 ran
    assert items["a-00"]["policy_compliant"] is True  # 2 of 2 usable
    assert items["a-00"]["grounded"] is True  # 1 of 1 usable
    assert templates["a-00"] == "a"


def test_constant_difference_has_a_zero_width_interval() -> None:
    assert cluster_bootstrap({"a": [1.0, 1.0], "b": [1.0]}) == (1.0, 1.0)


def test_bootstrap_is_deterministic() -> None:
    diffs = {"a": [1.0, 0.0], "b": [0.0], "c": [1.0, 1.0, -1.0]}
    assert cluster_bootstrap(diffs) == cluster_bootstrap(diffs)


def test_bootstrap_resamples_whole_templates() -> None:
    # Template x: 10 items, all +1. Template y: 1 item, 0. Drawing 2 whole templates allows only three
    # statistics: 0 (y, y), 10/11 (x, y) and 1 (x, x). A row-level bootstrap would also produce values
    # in between, so both bounds landing on that set shows the resampling unit is the template.
    low, high = cluster_bootstrap({"x": [1.0] * 10, "y": [0.0]})
    allowed = (0.0, 10 / 11, 1.0)
    assert any(np.isclose(low, value) for value in allowed) and any(np.isclose(high, value) for value in allowed)
    assert np.isclose(high, 1.0)


def test_compare_pairs_items_and_counts_flips() -> None:
    a = [_record(f"t{i}-00", f"t{i}", 1, policy_compliant=passed, critical_failure=not passed)
         for i, passed in enumerate([False, False, True, True])]
    b = [_record(f"t{i}-00", f"t{i}", 1, policy_compliant=passed, critical_failure=not passed)
         for i, passed in enumerate([True, True, True, False])]
    rows = {row["scorer"]: row for row in compare(a, b)}
    policy = rows["policy_compliant"]
    assert (policy["a"], policy["b"], policy["diff"]) == (0.5, 0.75, 0.25)
    assert (policy["fixed"], policy["broke"], policy["n_items"], policy["n_templates"]) == (2, 1, 4, 4)
    # Lower is better: B removed two critical failures and added one.
    assert (rows["critical_failure"]["fixed"], rows["critical_failure"]["broke"]) == (2, 1)
    assert next(iter(rows)) == "run_ok"


def test_only_rows_in_both_runs_are_compared() -> None:
    a = [_record("t0-00", "t0", 1, policy_compliant=True), _record("t1-00", "t1", 1, policy_compliant=True)]
    b = [_record("t0-00", "t0", 1, policy_compliant=False)]
    assert compare(a, b)[1]["n_items"] == 1


def test_edges_only_filters_rows() -> None:
    a = [_record("e-00", "e", 1, edge=True, policy_compliant=False), _record("n-00", "n", 1, policy_compliant=True)]
    b = [_record("e-00", "e", 1, edge=True, policy_compliant=True), _record("n-00", "n", 1, policy_compliant=True)]
    edge_rows = {row["scorer"]: row for row in compare(a, b, only_edges=True)}
    assert edge_rows["policy_compliant"]["n_items"] == 1 and edge_rows["policy_compliant"]["diff"] == 1.0


def test_report_has_both_tables(tmp_path: Path) -> None:
    a = [_record("e-00", "e", 1, edge=True, policy_compliant=False), _record("n-00", "n", 1, policy_compliant=True)]
    b = [_record("e-00", "e", 1, edge=True, policy_compliant=True), _record("n-00", "n", 1, policy_compliant=True)]
    path_a, path_b = tmp_path / "v1_default_test_20261127-000000.jsonl", tmp_path / "v2_default_test_20261127-000001.jsonl"
    write_jsonl(path_a, a)
    write_jsonl(path_b, b)
    text = report(path_a, path_b)
    assert "# v1_default_test vs v2_default_test" in text and "## Policy edges only" in text
    assert "| policy_compliant | 0% | 100% | +100% |" in text  # the edges-only table


def test_edges_only_run_prints_one_table(tmp_path: Path) -> None:
    a = [_record("e-00", "e", 1, edge=True, policy_compliant=False)]
    b = [_record("e-00", "e", 1, edge=True, policy_compliant=True)]
    path_a, path_b = tmp_path / "v1_default_test_x.jsonl", tmp_path / "v2_default_test_y.jsonl"
    write_jsonl(path_a, a)
    write_jsonl(path_b, b)
    assert "## Policy edges only" not in report(path_a, path_b)


def test_repeat_agreement_counts_unanimous_pairs() -> None:
    records = [
        _record("a-00", "a", 1, policy_compliant=True, grounded=True),
        _record("a-00", "a", 2, policy_compliant=True, grounded=False),
        _record("b-00", "b", 1, policy_compliant=False),  # one repeat only: not counted
    ]
    assert repeat_agreement(records) == (1, 2)


def test_output_path_refuses_to_overwrite(tmp_path: Path) -> None:
    a, b = tmp_path / "v1_default_test_20261207-134248.jsonl", tmp_path / "v2_default_test_20261207-135422.jsonl"
    default = tmp_path / "stats_v1_default_test_vs_v2_default_test.md"
    assert output_path(a, b, None, force=False) == default
    default.write_text("saved table")
    with pytest.raises(SystemExit, match="already exists"):
        output_path(a, b, None, force=False)
    assert output_path(a, b, None, force=True) == default
    assert output_path(a, b, tmp_path / "other.md", force=False) == tmp_path / "other.md"
