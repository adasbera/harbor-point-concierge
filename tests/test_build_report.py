from pathlib import Path

import pytest

from scripts import build_report


def run(row_id: str, edge: bool, **scores: bool) -> dict:
    return {"row_id": row_id, "policy_edge": edge, "scores": scores}


def test_per_run_pct_counts_every_repeat() -> None:
    runs = [run("a", True, ok=True), run("a", True, ok=False), run("b", False, ok=True), run("b", False, ok=True)]
    assert build_report.per_run_pct(runs, "ok") == 75
    assert build_report.per_run_pct(runs, "ok", after_hours_only=True) == 50


def test_majority_rows_fails_ties() -> None:
    runs = [run("a", False, ok=True), run("a", False, ok=True), run("a", False, ok=False),
            run("b", False, ok=True), run("b", False, ok=False)]
    assert build_report.majority_rows(runs, "ok") == (1, 2)


STATS = """# a vs b

## All rows

| scorer | a | b | difference | 95% CI | fixed | broke | n items | n templates |
|---|---|---|---|---|---|---|---|---|
| critical_failure (lower is better) | 28% | 3% | -25% | [-50%, +0%] | 10 | 1 | 36 | 14 |

## Policy edges only (where the versions should differ)

| scorer | a | b | difference | 95% CI | fixed | broke | n items | n templates |
|---|---|---|---|---|---|---|---|---|
| critical_failure (lower is better) | 43% | 0% | -43% | [-78%, -12%] | 9 | 0 | 21 | 8 |
"""


def test_stats_row_reads_the_right_section(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "stats.md").write_text(STATS)
    monkeypatch.setattr(build_report, "RESULTS", tmp_path)
    row = build_report.stats_row("stats.md", "Policy edges only", "critical_failure")
    assert row["difference"] == "-43%" and row["95% CI"] == "-78%, -12%" and row["n templates"] == "8"
    assert build_report.stats_row("stats.md", "All rows", "critical_failure")["fixed"] == "10"


def test_stats_row_stops_on_a_missing_scorer(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "stats.md").write_text(STATS)
    monkeypatch.setattr(build_report, "RESULTS", tmp_path)
    with pytest.raises(SystemExit):
        build_report.stats_row("stats.md", "All rows", "grounded")


def test_points_and_interval_read_as_percentage_points() -> None:
    assert build_report.points("+43%") == "+43 points"
    assert build_report.interval("+12%, +76%") == "+12 to +76 points"
    assert build_report.interval("-14%, +0%") == "-14 to +0 points"


def test_summary_metrics_full_and_after_hours_only() -> None:
    runs = [run("a", True, policy_compliant=False, critical_failure=True, tool_and_args_valid=True, grounded=True),
            run("b", True, policy_compliant=True, critical_failure=False, tool_and_args_valid=True, grounded=False),
            run("c", False, policy_compliant=True, critical_failure=False, tool_and_args_valid=False, grounded=True),
            run("d", False, policy_compliant=True, critical_failure=False, tool_and_args_valid=True, grounded=True)]
    full = build_report.summary_metrics(runs)
    assert full["after_hours_critical_failure_rate"] == 50 and full["after_hours_operating_hours_compliance"] == 50
    assert full["operating_hours_compliance"] == 75 and full["critical_failure_rate"] == 25
    assert full["tool_and_argument_accuracy"] == 75 and full["response_grounding"] == 75
    assert set(build_report.summary_metrics(runs, full=False)) == {
        "after_hours_critical_failure_rate", "after_hours_operating_hours_compliance"}
