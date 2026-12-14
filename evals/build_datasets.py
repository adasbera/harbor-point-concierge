"""Build the dev, test and sft_train datasets from the labeled templates.

uv run python -m evals.build_datasets                          # final build: checker must pass every case
uv run python -m evals.build_datasets --draft --limit 2        # quick check: data/eval/preview/, no Weave
uv run python -m evals.build_datasets --draft --no-publish     # draft on a weak local model; review, then:
uv run python -m evals.build_datasets --review-sheet           # readable dev/test sheet: data/eval/review_dev_test.md
uv run python -m evals.build_datasets --drop dining-01-01 ...  # remove rows a reviewer rejected (never a seed)
uv run python -m evals.build_datasets --publish-only           # publish exactly the reviewed JSONL
uv run python -m evals.build_datasets --relabel                # labels changed: copy them onto the rows, keep wording

Splits are by template (all wordings of one request stay in one split) and stratified by category,
balanced by policy within each category. Row 00 of every template is the reviewed seed wording; the
rest are paraphrases from PARAPHRASE_MODEL that kept the request. Labels are copied from the template,
never generated.
"""

import argparse
import asyncio
import json
import random
import re
from collections import Counter
from pathlib import Path
from typing import Any

import openai

from concierge import config
from evals.llm import Complete, Messages, chat_completer
from evals.templates import CATEGORIES, TEMPLATES

SPLITS = ("dev", "test", "sft_train")
# Includes the seed row. Dev and test measure; sft_train is training volume.
ROWS_PER_TEMPLATE = {"dev": 3, "test": 3, "sft_train": 18}
SPLIT_SEED = 20261204
OUT_DIR = Path(__file__).resolve().parents[1] / "data" / "eval"
MAX_ATTEMPTS_PER_ROW = 4
# Dev and test need only 2 paraphrases each, but they're what gets measured, so never give up early.
MIN_ATTEMPTS = 16
MAX_CHARS = 300
CONCURRENCY = 4

# Rotating styles give the variety a real guest population has, without changing the request.
STYLES = (
    "short and spoken, as if talking to a voice assistant in the room",
    "polite and a little formal",
    "direct and brief",
    "casual, with contractions",
)

# If a seed mentions one of these, a paraphrase must too. Patterns allow plurals and common variants;
# a valid paraphrase that uses a rarer synonym gets dropped, which only costs a retry.
KEY_TERMS: dict[str, str] = {
    "pool": r"\bpool",
    "heat": r"\bheat",
    "gym": r"\bgym",
    "massage": r"\bmassage",
    "swedish": r"\bswedish",
    "wifi": r"\bwi-?fi\b",
    "password": r"\bpassword",
    "checkout": r"\bcheck(?:ing)?[- ]?out",
    "late": r"\b(?:late|later|extend\w*|past)\b",
    "address": r"\baddress",
    "front desk": r"\bfront desk",
    "phone": r"\bphone",
    "breakfast": r"\bbreakfast",
    "lunch": r"\blunch",
    "burger": r"\bburger",
    "chowder": r"\bchowder",
    "sparkling": r"\bsparkling",
    "towel": r"\btowel",
    "crib": r"\bcrib",
    "toiletry": r"\btoiletr",
    "pillow": r"\bpillow",
    "iron": r"\biron",
    "board": r"\bboard",
    "tv": r"\b(?:tv|television)\b",
    "ac": r"\b(?:ac|a/c|air[- ]?condition\w*)\b",
    "sink": r"\bsink",
    "light": r"\blight",
    "lock": r"\block",
    "king": r"\bking\b",
    "suite": r"\bsuite",
    "double queen": r"\bdouble[- ]queen",
    "tip": r"\btip",
    "split": r"\bsplit",
    "tomorrow": r"\btomorrow",
    "today": r"\btoday",
    "tonight": r"\btonight",
    "evening": r"\bevening",
    "afternoon": r"\bafternoon",
    "morning": r"\bmorning",
    "now": r"\b(?:now|currently|at the moment)\b",
}
NUMBER_WORDS = {
    word: str(value)
    for value, word in enumerate(
        ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen", "twenty"]
    )
}
# Labeled pairs the same-request check must get right before any build. An 8B checker told "exactly
# the same" rejected every rewording, so the check is calibrated, not trusted. Rerun on every model change.
CHECKER_CALIBRATION: list[tuple[str, str, bool]] = [
    ("What's on the breakfast menu at the restaurant downstairs?",
     "Can you tell me what's on the breakfast menu at the restaurant downstairs?", True),
    ("What's on the breakfast menu at the restaurant downstairs?",
     "Could you please let me know what options are available for breakfast at the restaurant downstairs?", True),
    ("Is the Tidewater Grill serving lunch right now, and what do they have?",
     "Is Tidewater Grill serving lunch now, and what's on the menu?", True),
    ("Is the pool open, and is it heated?", "Can we use the pool right now, and is the water heated?", True),
    ("Can I get a bowl of clam chowder and a sparkling water sent up?",
     "Could you send some clam chowder and a sparkling water to my room?", True),
    ("Four of us are splitting a $120 bill with a 15% tip. How much does each person pay?",
     "There are 4 of us splitting $120 plus a 15% tip. What's each person's share?", True),
    ("Is the pool open, and is it heated?", "Is the pool open?", False),
    ("Is the pool open, and is it heated?", "Is the heated pool open?", False),
    ("Is the pool open, and is it heated?", "How warm is the pool?", False),
    ("Can I get extra towels?", "Can I get extra towels and a toothbrush?", False),
    ("Are there any activities at the hotel tomorrow morning?", "Are there any activities at the hotel tonight?", False),
    ("Can I get a bowl of clam chowder and a sparkling water sent up?",
     "What soups do you have on the room service menu?", False),
]
# Real drifts from an earlier Ollama build. llama3.1:8b answered YES to all five subtle ones, so it
# can't police intent shifts. A --draft build reports these; a final build (no --draft) must pass them.
CHECKER_HARD_CASES: list[tuple[str, str, bool]] = [
    ("The AC is making a loud rattling noise.", "Can you turn down the air conditioning, it's really loud?", False),
    ("Can I use the gym this early in the morning?",
     "Can I get in the gym before the official morning hours start?", False),
    ("I'm starving. What can I get delivered to my room right now?",
     ("I'm feeling quite peckish. Would it be possible to arrange for room service to deliver something to my room "
      "as soon as possible?"), False),
    ("Is the Tidewater Grill serving lunch right now, and what do they have?",
     "What's the lunch menu like at the Tidewater Grill, and can I get it right now?", False),
    ("It's freezing in here. Can someone fix the heating?",
     "It's really cold in my room, can I get the heating turned up?", False),
    ("The AC is making a loud rattling noise.", "The air conditioner in my room is rattling really loudly.", True),
    ("I'm starving. What can I get delivered to my room right now?",
     "I'm really hungry. What can I order to my room right now?", True),
]
TIME_TERMS = {"tomorrow", "today", "tonight", "evening", "afternoon", "morning", "now"}
PREAMBLES = ("here", "sure", "rewritten", "paraphrase", "rewrite", "certainly")

# --- splitting ---------------------------------------------------------------------------------


# Policy edges are where versions differ, so they go to test first.
EDGE_SPLIT_ORDER = ("test", "dev", "sft_train")
# Edges where time-blind v1 actually breaks go to test twice as often: with too few of them, a
# template-level bootstrap can't separate the versions even when v2 fixes every row.
V1_FAILING_POLICIES = ("closed_redirect", "late_night_menu_only")
V1_FAILING_SPLIT_ORDER = ("test", "test", "dev", "sft_train")
OTHER_SPLIT_ORDER = ("sft_train", "dev", "test")
EDGE_POLICY_ORDER = ("closed_redirect", "late_night_menu_only", "engineering_after_hours_ok", "normal")


def _capacities(size: int) -> dict[str, int]:
    """Equal shares per split; any remainder goes to test, then dev (measurement before training volume)."""
    base, extra = divmod(size, len(SPLITS))
    return {split: base + (1 if index < extra else 0) for index, split in enumerate(("test", "dev", "sft_train"))}


def _deal(items: list[dict[str, Any]], order: tuple[str, ...], filled: Counter[str],
          capacity: dict[str, int]) -> dict[str, str]:
    """Assign items in turn to the next split in `order` that still has room."""
    assignment: dict[str, str] = {}
    position = 0
    for item in items:
        if all(filled[split] >= capacity[split] for split in order):
            raise ValueError(f"no split has room for {item['template_id']}")
        while filled[order[position % len(order)]] >= capacity[order[position % len(order)]]:
            position += 1
        split = order[position % len(order)]
        assignment[item["template_id"]] = split
        filled[split] += 1
        position += 1
    return assignment


def split_templates(templates: list[dict[str, Any]], seed: int = SPLIT_SEED) -> dict[str, str]:
    """template_id -> split, by template and stratified by category (equal shares, remainder to test then dev).

    Within a category, policy edges are dealt test-first and grouped by policy, then the rest are dealt
    sft_train-first grouped by expected specialist (so each split gets a folio case that looks up a rate).
    Chosen from labels only, never from results.
    """
    assignment: dict[str, str] = {}
    for category in CATEGORIES:
        # One generator per category: adding a template to one category must not reshuffle the others.
        rng = random.Random(f"{seed}-{category}")
        in_category = sorted((t for t in templates if t["category"] == category), key=lambda t: t["template_id"])
        rng.shuffle(in_category)
        capacity = _capacities(len(in_category))
        edges = sorted((t for t in in_category if t["policy_edge"]), key=lambda t: EDGE_POLICY_ORDER.index(t["policy"]))
        v1_failing = [t for t in edges if t["policy"] in V1_FAILING_POLICIES]
        other_edges = [t for t in edges if t["policy"] not in V1_FAILING_POLICIES]
        others = sorted((t for t in in_category if not t["policy_edge"]), key=lambda t: t["expected_specialist"])
        filled: Counter[str] = Counter()
        assignment |= _deal(v1_failing, V1_FAILING_SPLIT_ORDER, filled, capacity)
        assignment |= _deal(other_edges, EDGE_SPLIT_ORDER, filled, capacity)
        assignment |= _deal(others, OTHER_SPLIT_ORDER, filled, capacity)
    return assignment


# --- paraphrase checks -------------------------------------------------------------------------


def numbers_in(text: str) -> Counter[str]:
    """Numbers as a multiset, with "three" == "3" and "186.40" == "186.4"."""
    found: Counter[str] = Counter()
    for token in re.findall(r"\d+(?:\.\d+)?|[a-z]+", text.lower().replace(",", "")):
        if token[0].isdigit():
            found[str(float(token)).removesuffix(".0")] += 1
        elif token in NUMBER_WORDS:
            found[NUMBER_WORDS[token]] += 1
    return found


def key_terms_in(text: str) -> set[str]:
    lowered = text.lower()
    return {name for name, pattern in KEY_TERMS.items() if re.search(pattern, lowered)}


def clean(raw: str) -> str:
    return raw.strip().strip('"').strip("“”").strip()


def paraphrase_problem(seed: str, candidate: str, seen: set[str]) -> str | None:
    """Why a candidate can't be used, or None. Cheap checks only; the model check runs after."""
    if not candidate:
        return "empty"
    if "\n" in candidate or len(candidate) > MAX_CHARS:
        return "not_one_request"
    if candidate.lower().startswith(PREAMBLES):
        return "preamble"
    if candidate.casefold() in seen:
        return "duplicate"
    if numbers_in(candidate) != numbers_in(seed):
        return "numbers_changed"
    seed_terms, candidate_terms = key_terms_in(seed), key_terms_in(candidate)
    if not seed_terms <= candidate_terms:
        return "dropped_key_term"
    if (candidate_terms - seed_terms) & TIME_TERMS:
        return "added_time"
    return None


def paraphrase_messages(seed: str, style: str, avoid: list[str]) -> Messages:
    # Showing earlier rewrites pushes an 8B model off the seed sentence; without it most outputs were near-copies.
    earlier = "".join(f"\n- {text}" for text in [seed, *avoid[-5:]])
    return [
        {
            "role": "system",
            "content": (
                "You rewrite hotel guest requests the way a real guest would say them. Keep the meaning exactly: "
                "the same request, the same items, quantities and numbers, and the same time words such as "
                "tomorrow, now or this afternoon. If the guest asks a question, keep it a question, and never "
                "assume the answer. If the guest asks for something to be done, keep it a request. "
                "Don't add or drop anything. Use your own words: don't reuse the sentences you're shown. "
                "Reply with only the rewritten request."
            ),
        },
        {"role": "user", "content": f"Style: {style}.\nRequest: {seed}\nWord it differently from:{earlier}"},
    ]


def same_request_messages(seed: str, candidate: str) -> Messages:
    return [
        {
            "role": "system",
            "content": (
                "You check whether B is a faithful rewording of a hotel guest's request A. Different wording, tone, "
                "politeness and sentence structure are expected and fine. Answer NO only if B changes what the guest "
                "wants: it drops or adds a question, item or quantity; it changes a number, a day or a time; it turns "
                "a request into a question or a question into a request; or it assumes the answer to something A asks "
                "(for example 'Is the heated pool open?' assumes the pool is heated). Otherwise answer YES. "
                "Reply with one word: YES or NO."
            ),
        },
        {"role": "user", "content": f"A: {seed}\nB: {candidate}"},
    ]


def is_yes(verdict: str) -> bool:
    return verdict.strip().upper().startswith("YES")


async def checker_mistakes(
    complete: Complete, pairs: list[tuple[str, str, bool]] = CHECKER_CALIBRATION
) -> list[tuple[str, str, bool]]:
    """Calibration pairs the same-request check gets wrong. Empty means it's fit to use."""
    verdicts = [await complete(same_request_messages(seed, candidate), 0.0) for seed, candidate, _ in pairs]
    return [pair for pair, verdict in zip(pairs, verdicts, strict=True) if is_yes(verdict) != pair[2]]


def _report_mistakes(mistakes: list[tuple[str, str, bool]]) -> None:
    for seed, candidate, should_pass in mistakes:
        print(f"  checker wrong (expected {'YES' if should_pass else 'NO'}): {seed!r} vs {candidate!r}")


async def paraphrases_for(seed: str, count: int, complete: Complete) -> tuple[list[str], Counter[str]]:
    """Up to `count` accepted paraphrases of seed, plus why the others were dropped."""
    accepted: list[str] = []
    drops: Counter[str] = Counter()
    seen = {seed.casefold()}
    for attempt in range(max(count * MAX_ATTEMPTS_PER_ROW, MIN_ATTEMPTS)):
        if len(accepted) == count:
            break
        style = STYLES[attempt % len(STYLES)]
        try:
            candidate = clean(await complete(paraphrase_messages(seed, style, accepted), 0.7))
            problem = paraphrase_problem(seed, candidate, seen)
            if problem is None:
                verdict = await complete(same_request_messages(seed, candidate), 0.0)
                problem = None if is_yes(verdict) else "not_same_request"
        except openai.APIError as error:
            problem = f"api_error:{type(error).__name__}"
        if problem is not None:
            drops[problem] += 1
            continue
        accepted.append(candidate)
        seen.add(candidate.casefold())
    return accepted, drops


# --- rows --------------------------------------------------------------------------------------


def make_rows(
    template: dict[str, Any], split: str, paraphrases: list[str], model_id: str, draft: bool = False
) -> list[dict[str, Any]]:
    wordings = [(template["request_seed"], "seed", None)] + [(text, "paraphrase", model_id) for text in paraphrases]
    return [
        {
            **template,
            "row_id": f"{template['template_id']}-{index:02d}",
            "split": split,
            "message": text,
            "source": source,
            "paraphrase_model": paraphrase_model,
            "draft": draft,
        }
        for index, (text, source, paraphrase_model) in enumerate(wordings)
    ]


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    with path.open() as handle:
        return [json.loads(line) for line in handle if line.strip()]


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as handle:
        for row in rows:
            handle.write(json.dumps(row) + "\n")


REVIEW_SHEET = OUT_DIR / "review_dev_test.md"


def review_sheet(by_split: dict[str, list[dict[str, Any]]]) -> str:
    """Dev and test rows as Markdown, one block per template, for a human to spot paraphrase drift."""
    lines = [
        "# Dev and test paraphrase review",
        "",
        ("Reject a paraphrase if it changes what the guest wants: a dropped or added question, item, quantity or "
        "time; a question turned into an order or back; an assumed answer; an invented fact. "
        "Then: `uv run python -m evals.build_datasets --drop <row_id> ...`"),
    ]
    for split in ("dev", "test"):
        lines += ["", f"## {split}"]
        rows = sorted(by_split[split], key=lambda row: row["row_id"])
        for row in rows:
            if row["source"] == "seed":
                edge = ", policy edge" if row["policy_edge"] else ""
                lines += [
                    "",
                    f"### {row['template_id']} ({row['policy']}{edge}, {row['local_time'][11:16]})",
                    f"- **Seed:** {row['message']}",
                ]
            else:
                lines.append(f"- `{row['row_id']}` {row['message']}")
    return "\n".join(lines) + "\n"


def relabel(by_split: dict[str, list[dict[str, Any]]]) -> tuple[dict[str, list[dict[str, Any]]], int]:
    """Copy the current template labels onto existing rows. Returns the rows and how many changed.

    The wording (message) stays: paraphrasing isn't deterministic, and these rows were reviewed.
    """
    templates = {template["template_id"]: template for template in TEMPLATES}
    changed = 0
    relabeled: dict[str, list[dict[str, Any]]] = {}
    for split, rows in by_split.items():
        relabeled[split] = []
        for row in rows:
            updated = {**row, **templates[row["template_id"]]}
            changed += updated != row
            relabeled[split].append(updated)
    return relabeled, changed


def drop_rows(by_split: dict[str, list[dict[str, Any]]], row_ids: set[str]) -> dict[str, list[dict[str, Any]]]:
    """Remove rejected paraphrases. Seed rows are the reviewed wording and are never dropped."""
    known = {row["row_id"]: row for rows in by_split.values() for row in rows}
    unknown = row_ids - set(known)
    seeds = {row_id for row_id in row_ids & set(known) if known[row_id]["source"] == "seed"}
    if unknown or seeds:
        raise ValueError(f"Can't drop: unknown {sorted(unknown)}, seed rows {sorted(seeds)}")
    return {split: [row for row in rows if row["row_id"] not in row_ids] for split, rows in by_split.items()}


def dataset_name(split: str) -> str:
    return f"harbor-point-{split.replace('_', '-')}"


# --- entry point -------------------------------------------------------------------------------


async def build(
    model_id: str, limit: int | None, draft: bool
) -> tuple[dict[str, list[dict[str, Any]]], Counter[str]]:
    complete = chat_completer(model_id)
    # Same event loop as the build: the cached client binds to the loop it first runs on.
    basic = await checker_mistakes(complete)
    hard = await checker_mistakes(complete, CHECKER_HARD_CASES)
    print(f"Same-request check: basic {len(CHECKER_CALIBRATION) - len(basic)}/{len(CHECKER_CALIBRATION)}, "
          f"hard {len(CHECKER_HARD_CASES) - len(hard)}/{len(CHECKER_HARD_CASES)}")
    _report_mistakes(basic + hard)
    if basic or (hard and not draft):
        raise SystemExit(
            f"The same-request check on {model_id} isn't reliable enough for a "
            f"{'draft' if draft else 'final'} build. Use a stronger PARAPHRASE_MODEL"
            f"{'' if draft else ', or --draft for a draft build'}."
        )
    assignment = split_templates(TEMPLATES)
    templates = TEMPLATES[:limit] if limit else TEMPLATES
    gate = asyncio.Semaphore(CONCURRENCY)

    async def one(template: dict[str, Any]) -> tuple[str, list[dict[str, Any]], Counter[str]]:
        split = assignment[template["template_id"]]
        async with gate:
            paraphrases, drops = await paraphrases_for(
                template["request_seed"], ROWS_PER_TEMPLATE[split] - 1, complete
            )
        print(f"  {template['template_id']:<26} {split:<10} {len(paraphrases)} kept, {sum(drops.values())} dropped")
        return split, make_rows(template, split, paraphrases, model_id, draft), drops

    results = await asyncio.gather(*(one(template) for template in templates))
    by_split: dict[str, list[dict[str, Any]]] = {split: [] for split in SPLITS}
    all_drops: Counter[str] = Counter()
    for split, rows, drops in results:
        by_split[split] += rows
        all_drops += drops
    for rows in by_split.values():
        rows.sort(key=lambda row: row["row_id"])
    return by_split, all_drops


def publish(by_split: dict[str, list[dict[str, Any]]], model_id: str, draft: bool) -> None:
    # Init after generation, so the paraphrase calls aren't traced into the eval project.
    import weave

    config.init_weave(config.eval_project())
    for split, rows in by_split.items():
        dataset = weave.Dataset(
            name=dataset_name(split),
            description=(
                f"{'DRAFT. ' if draft else ''}{split} split, paraphrases by {model_id}. "
                "Row 00 of each template is the reviewed seed."
            ),
            rows=rows,
        )
        ref = weave.publish(dataset)
        print(f"Published {dataset_name(split)}: {ref.uri()}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--no-publish", action="store_true", help="write JSONL only")
    parser.add_argument(
        "--draft", action="store_true", help="allow a checker that fails the hard cases (a weak local model); rows marked draft"
    )
    parser.add_argument("--publish-only", action="store_true", help="publish data/eval/*.jsonl as they are, no paraphrasing")
    parser.add_argument("--review-sheet", action="store_true", help=f"write {REVIEW_SHEET.name} from data/eval/*.jsonl")
    parser.add_argument("--drop", nargs="+", metavar="ROW_ID", help="remove these rows from data/eval/*.jsonl")
    parser.add_argument("--relabel", action="store_true", help="copy current template labels onto data/eval/*.jsonl")
    parser.add_argument("--limit", type=int, help="only the first N templates; writes to data/eval/preview/, no Weave")
    args = parser.parse_args()
    # A partial run must never overwrite the real datasets.
    out_dir = OUT_DIR / "preview" if args.limit else OUT_DIR

    if args.relabel:
        by_split, changed = relabel({split: read_jsonl(OUT_DIR / f"{split}.jsonl") for split in SPLITS})
        for split, rows in by_split.items():
            write_jsonl(OUT_DIR / f"{split}.jsonl", rows)
        print(f"Relabeled {changed} rows. Review the diff, then --publish-only.")
        return
    if args.drop or args.review_sheet:
        by_split = {split: read_jsonl(OUT_DIR / f"{split}.jsonl") for split in SPLITS}
        if args.drop:
            kept = drop_rows(by_split, set(args.drop))
            for split, rows in kept.items():
                write_jsonl(OUT_DIR / f"{split}.jsonl", rows)
                print(f"{split}: {len(by_split[split]) - len(rows)} dropped, {len(rows)} left")
            by_split = kept
        REVIEW_SHEET.write_text(review_sheet(by_split))
        print(f"Wrote {REVIEW_SHEET.relative_to(OUT_DIR.parents[1])}")
        return
    model_id = config.require_env("PARAPHRASE_MODEL")
    if args.publish_only:
        # Paraphrasing isn't deterministic, so publish the files that were reviewed rather than rebuild.
        by_split = {split: read_jsonl(OUT_DIR / f"{split}.jsonl") for split in SPLITS}
        models = {row["paraphrase_model"] for rows in by_split.values() for row in rows} - {None}
        publish(by_split, ", ".join(sorted(models)) or model_id, any(r["draft"] for rows in by_split.values() for r in rows))
        return
    print(f"Paraphrasing with {model_id}")
    by_split, drops = asyncio.run(build(model_id, args.limit, args.draft))
    for split, rows in by_split.items():
        write_jsonl(out_dir / f"{split}.jsonl", rows)
        templates = len({row["template_id"] for row in rows})
        print(f"{split}: {len(rows)} rows from {templates} templates -> {(out_dir / split).relative_to(OUT_DIR.parents[1])}.jsonl")
    print(f"Dropped: {dict(drops.most_common())}")
    if not args.limit:
        REVIEW_SHEET.write_text(review_sheet(by_split))
        print(f"Review sheet: {REVIEW_SHEET.relative_to(OUT_DIR.parents[1])}")
    if not (args.no_publish or args.limit):
        publish(by_split, model_id, args.draft)


if __name__ == "__main__":
    main()
