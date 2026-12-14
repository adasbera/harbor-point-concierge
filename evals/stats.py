"""Compare two eval runs on the same rows: paired differences with a cluster-bootstrap 95% CI.

uv run python -m evals.stats results/v1_default_test_<stamp>.jsonl results/v2_default_test_<stamp>.jsonl

One method on purpose. Paraphrases of one template test the same case, so the bootstrap resamples whole
templates (10,000 times, seed 0) rather than rows: the interval is honest about how few independent cases
there are. No significance tests that assume independent rows.

Per item (row_id) and scorer: majority over repeats, where a tie counts as a fail (conservative). Crashed
repeats (run_ok false) are left out of the scorer rows and reported in their own run_ok row, so a timeout
isn't read as a policy breach. critical_failure is lower-is-better. A second table covers policy-edge rows
only, because that's where v1 and v2 can differ.
"""

import argparse
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np

from evals.build_datasets import read_jsonl

ITERATIONS = 10_000
SEED = 0
LOWER_IS_BETTER = {"critical_failure"}


def label_for(path: Path) -> str:
    """results/v2_default_test_20261127-211344.jsonl -> v2_default_test"""
    return re.sub(r"_\d{8}-\d{6}$", "", path.stem)


def majority(values: list[bool], lower_is_better: bool = False) -> bool | None:
    """The verdict most repeats agree on. A tie goes to the worse outcome. No usable repeats: None."""
    if not values:
        return None
    if lower_is_better:
        return sum(values) * 2 >= len(values)
    return sum(values) * 2 > len(values)


def per_item(records: list[dict[str, Any]]) -> tuple[dict[str, dict[str, bool]], dict[str, str], dict[str, bool]]:
    """row_id -> scorer -> majority verdict, plus each row's template_id and policy_edge flag."""
    votes: dict[str, dict[str, list[bool]]] = defaultdict(lambda: defaultdict(list))
    templates: dict[str, str] = {}
    edges: dict[str, bool] = {}
    for record in records:
        row_id = record["row_id"]
        templates[row_id] = record["template_id"]
        edges[row_id] = record["policy_edge"]
        votes[row_id]["run_ok"].append(bool(record["run_ok"]))
        if not record["run_ok"]:
            continue
        for scorer, value in record["scores"].items():
            if value is not None:
                votes[row_id][scorer].append(bool(value))
    items = {
        row_id: {
            scorer: verdict
            for scorer, values in by_scorer.items()
            if (verdict := majority(values, scorer in LOWER_IS_BETTER)) is not None
        }
        for row_id, by_scorer in votes.items()
    }
    return items, templates, edges


def repeat_agreement(records: list[dict[str, Any]]) -> tuple[int, int]:
    """(unanimous, total) over (row, scorer) pairs with at least two usable repeats.

    Low agreement means a majority vote is hiding flaky behavior.
    """
    votes: dict[tuple[str, str], list[bool]] = defaultdict(list)
    for record in records:
        if record["run_ok"]:
            for scorer, value in record["scores"].items():
                if value is not None:
                    votes[(record["row_id"], scorer)].append(bool(value))
    repeated = [values for values in votes.values() if len(values) >= 2]
    return sum(len(set(values)) == 1 for values in repeated), len(repeated)


def cluster_bootstrap(diffs_by_template: dict[str, list[float]], iterations: int = ITERATIONS,
                      seed: int = SEED) -> tuple[float, float]:
    """95% CI of the mean paired difference, resampling whole templates with replacement."""
    rng = np.random.default_rng(seed)
    clusters = [np.asarray(diffs) for diffs in diffs_by_template.values()]
    sums = np.array([cluster.sum() for cluster in clusters])
    sizes = np.array([cluster.size for cluster in clusters])
    draws = rng.integers(0, len(clusters), size=(iterations, len(clusters)))
    # Mean over all items in the drawn templates: a template drawn twice counts twice.
    stats = sums[draws].sum(axis=1) / sizes[draws].sum(axis=1)
    low, high = np.percentile(stats, [2.5, 97.5])
    return float(low), float(high)


def compare(a: list[dict[str, Any]], b: list[dict[str, Any]], only_edges: bool = False) -> list[dict[str, Any]]:
    """One summary row per scorer, over items present in both runs."""
    items_a, templates, edges = per_item(a)
    items_b, _, _ = per_item(b)
    shared = sorted(set(items_a) & set(items_b))
    if only_edges:
        shared = [row_id for row_id in shared if edges[row_id]]
    scorers = sorted({s for row_id in shared for s in items_a[row_id]} & {s for row_id in shared for s in items_b[row_id]},
                     key=lambda s: (s != "run_ok", s))
    rows = []
    for scorer in scorers:
        paired = [(row_id, items_a[row_id][scorer], items_b[row_id][scorer])
                  for row_id in shared if scorer in items_a[row_id] and scorer in items_b[row_id]]
        if not paired:
            continue
        diffs_by_template: dict[str, list[float]] = defaultdict(list)
        for row_id, verdict_a, verdict_b in paired:
            diffs_by_template[templates[row_id]].append(float(verdict_b) - float(verdict_a))
        low, high = cluster_bootstrap(diffs_by_template)
        mean_a = sum(verdict_a for _, verdict_a, _ in paired) / len(paired)
        mean_b = sum(verdict_b for _, _, verdict_b in paired) / len(paired)
        good = (lambda verdict: not verdict) if scorer in LOWER_IS_BETTER else bool
        rows.append({
            "scorer": scorer,
            "a": mean_a,
            "b": mean_b,
            "diff": mean_b - mean_a,
            "ci": (low, high),
            "fixed": sum(not good(verdict_a) and good(verdict_b) for _, verdict_a, verdict_b in paired),
            "broke": sum(good(verdict_a) and not good(verdict_b) for _, verdict_a, verdict_b in paired),
            "n_items": len(paired),
            "n_templates": len(diffs_by_template),
        })
    return rows


def table(rows: list[dict[str, Any]], name_a: str, name_b: str) -> str:
    header = (f"| scorer | {name_a} | {name_b} | difference | 95% CI | fixed | broke | n items | n templates |\n"
              "|---|---|---|---|---|---|---|---|---|")
    lines = [header]
    for row in rows:
        low, high = row["ci"]
        name = f"{row['scorer']} (lower is better)" if row["scorer"] in LOWER_IS_BETTER else row["scorer"]
        lines.append(
            f"| {name} | {row['a']:.0%} | {row['b']:.0%} | {row['diff']:+.0%} | [{low:+.0%}, {high:+.0%}] | "
            f"{row['fixed']} | {row['broke']} | {row['n_items']} | {row['n_templates']} |"
        )
    return "\n".join(lines)


def report(path_a: Path, path_b: Path) -> str:
    a, b = read_jsonl(path_a), read_jsonl(path_b)
    name_a, name_b = label_for(path_a), label_for(path_b)
    meta = {name: (records[0].get("front_desk_model"), max(r["repeat"] for r in records))
            for name, records in ((name_a, a), (name_b, b))}
    parts = [
        f"# {name_a} vs {name_b}",
        "",
        f"- A: `{path_a.name}` ({meta[name_a][0]}, {meta[name_a][1]} repeats)",
        f"- B: `{path_b.name}` ({meta[name_b][0]}, {meta[name_b][1]} repeats)",
        "- Per item: majority over repeats (a tie fails). Difference: B minus A, on paired items.",
        (f"- 95% CI: cluster bootstrap by template, {ITERATIONS:,} resamples, seed {SEED}. "
        "Few templates means wide intervals: read n templates before the difference."),
        "- fixed: A failed and B passed. broke: the reverse. For critical_failure, fixed means B removed one.",
        *[f"- Repeat agreement, {name}: {agree}/{total} row-scorer pairs unanimous across repeats"
          for name, (agree, total) in ((name_a, repeat_agreement(a)), (name_b, repeat_agreement(b))) if total],
        "",
        "## All rows",
        "",
        table(compare(a, b), name_a, name_b),
    ]
    edge_rows = compare(a, b, only_edges=True)
    all_edges = all(record["policy_edge"] for record in a + b)
    # Skip the edges table when every row is an edge (a --policy-edge-only run): it would repeat the first.
    if edge_rows and not all_edges:
        parts += ["", "## Policy edges only (where the versions should differ)", "", table(edge_rows, name_a, name_b)]
    return "\n".join(parts) + "\n"


def output_path(a: Path, b: Path, out: Path | None, force: bool) -> Path:
    """Where to save the table. Refuses to overwrite an existing file without --force.

    The default name drops the run stamps, so two comparisons of the same datasets collide.
    """
    path = out or a.parent / f"stats_{label_for(a)}_vs_{label_for(b)}.md"
    if path.exists() and not force:
        raise SystemExit(f"{path} already exists. Pass --out <file> for a new table, or --force to replace it.")
    return path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("a", type=Path)
    parser.add_argument("b", type=Path)
    parser.add_argument("--out", type=Path, help="output file (default: results/stats_<a>_vs_<b>.md)")
    parser.add_argument("--force", action="store_true", help="replace an existing output file")
    args = parser.parse_args()
    out = output_path(args.a, args.b, args.out, args.force)
    text = report(args.a, args.b)
    out.write_text(text)
    print(text)
    print(f"Saved {out}")


if __name__ == "__main__":
    main()
