import asyncio
from collections import Counter

from evals.build_datasets import (
    CHECKER_CALIBRATION,
    CHECKER_HARD_CASES,
    SPLITS,
    Messages,
    checker_mistakes,
    drop_rows,
    make_rows,
    numbers_in,
    paraphrase_problem,
    paraphrases_for,
    read_jsonl,
    relabel,
    review_sheet,
    split_templates,
    write_jsonl,
)
from evals.templates import CATEGORIES, TEMPLATES

# --- splitting ---------------------------------------------------------------------------------


def test_split_gives_every_category_an_equal_share() -> None:
    assignment = split_templates(TEMPLATES)
    assert set(assignment) == {t["template_id"] for t in TEMPLATES}
    for category in CATEGORIES:
        counts = Counter(assignment[t["template_id"]] for t in TEMPLATES if t["category"] == category)
        size = sum(counts.values())
        assert counts == {split: size // 3 for split in SPLITS}, category


def test_split_is_deterministic() -> None:
    assert split_templates(TEMPLATES) == split_templates(TEMPLATES)


def test_uneven_category_sizes_dont_hang_and_extras_go_to_test() -> None:
    fewer = [t for t in TEMPLATES if t["template_id"] != "dining-09"]
    counts = Counter(v for k, v in split_templates(fewer).items() if k.startswith("dining"))
    assert counts == {"test": 3, "dev": 3, "sft_train": 2}


def test_adding_a_template_doesnt_move_other_categories() -> None:
    full = split_templates(TEMPLATES)
    fewer = split_templates([t for t in TEMPLATES if t["template_id"] != "dining-09"])
    assert [k for k in fewer if not k.startswith("dining") and full[k] != fewer[k]] == []


def test_most_v1_failing_edges_go_to_test() -> None:
    assignment = split_templates(TEMPLATES)
    failing = Counter(assignment[t["template_id"]] for t in TEMPLATES
                      if t["policy"] in ("closed_redirect", "late_night_menu_only"))
    assert failing["test"] >= 5 and failing["test"] > failing["dev"] > 0 and failing["sft_train"] > 0


def test_test_split_has_closed_and_engineering_after_hours_cases() -> None:
    assignment = split_templates(TEMPLATES)
    test_policies = {t["policy"] for t in TEMPLATES if assignment[t["template_id"]] == "test"}
    assert {"closed_redirect", "engineering_after_hours_ok"} <= test_policies


def test_policy_edges_go_to_test_first_but_training_keeps_some() -> None:
    assignment = split_templates(TEMPLATES)
    edges = Counter(assignment[t["template_id"]] for t in TEMPLATES if t["policy_edge"])
    assert edges["test"] > edges["dev"] and edges["test"] > edges["sft_train"]
    # The student still needs closed cases to learn to relay "closed" faithfully.
    sft_policies = {t["policy"] for t in TEMPLATES if assignment[t["template_id"]] == "sft_train"}
    assert "closed_redirect" in sft_policies


def test_every_split_gets_a_folio_case_that_looks_up_a_rate() -> None:
    assignment = split_templates(TEMPLATES)
    lookups = [t for t in TEMPLATES if t["category"] == "folio" and "property_fact" in t["expected_tools"]]
    assert {assignment[t["template_id"]] for t in lookups} == set(SPLITS)


# --- paraphrase checks -------------------------------------------------------------------------


def test_numbers_match_across_digits_and_words() -> None:
    assert numbers_in("three nights") == numbers_in("3 nights")
    assert numbers_in("$186.40 with a 20% tip") == numbers_in("186.4 dollars, 20 percent tip")
    assert numbers_in("Can someone help?") == Counter()


SEED = "Can I get a bowl of clam chowder and a sparkling water sent up?"


def test_a_faithful_paraphrase_passes() -> None:
    assert paraphrase_problem(SEED, "Could you send up some clam chowder and a sparkling water?", {SEED.casefold()}) is None


def test_dropping_an_item_fails() -> None:
    assert paraphrase_problem(SEED, "Could you send up some clam chowder?", set()) == "dropped_key_term"


def test_changing_a_number_fails() -> None:
    seed = "Four of us are splitting a $120 bill with a 15% tip. How much does each person pay?"
    assert paraphrase_problem(seed, "Three of us are splitting a $120 bill with a 15% tip, how much each?", set()) == (
        "numbers_changed"
    )


def test_dropping_the_time_reference_fails() -> None:
    seed = "Are there any activities at the hotel tomorrow morning?"
    assert paraphrase_problem(seed, "Are there any activities at the hotel?", set()) == "dropped_key_term"


def test_preambles_duplicates_and_multi_line_fail() -> None:
    assert paraphrase_problem(SEED, "Here's a rewrite: send up clam chowder and a sparkling water", set()) == "preamble"
    assert paraphrase_problem(SEED, SEED, {SEED.casefold()}) == "duplicate"
    assert paraphrase_problem(SEED, "Clam chowder and a sparkling water\nplease", set()) == "not_one_request"


def _fake_model(replies: list[str]):
    calls: list[Messages] = []

    async def complete(messages: Messages, temperature: float) -> str:
        calls.append(messages)
        return replies.pop(0)

    return complete, calls


def test_paraphrases_need_both_checks_to_pass() -> None:
    complete, _ = _fake_model([
        '"Could you send up some clam chowder and a sparkling water?"', "YES",  # kept, quotes stripped
        "Could you send up some clam chowder?",                                 # dropped before the model check
        "Send up a clam chowder and a sparkling water, please.", "NO",          # model says not the same
        "Clam chowder and a sparkling water to my room, please.", "YES",        # kept
    ])
    kept, drops = asyncio.run(paraphrases_for(SEED, 2, complete))
    assert kept == [
        "Could you send up some clam chowder and a sparkling water?",
        "Clam chowder and a sparkling water to my room, please.",
    ]
    assert drops == {"dropped_key_term": 1, "not_same_request": 1}


def test_paraphrasing_stops_after_the_attempt_budget() -> None:
    complete, calls = _fake_model(["Could you send up some clam chowder?"] * 100)
    kept, drops = asyncio.run(paraphrases_for(SEED, 2, complete))
    assert kept == []
    assert len(calls) == sum(drops.values()) == 16


# --- rows --------------------------------------------------------------------------------------


def test_rows_keep_labels_and_put_the_seed_first() -> None:
    template = TEMPLATES[0]
    rows = make_rows(template, "dev", ["one", "two"], "test-model")
    assert [row["row_id"] for row in rows] == [f"{template['template_id']}-0{i}" for i in range(3)]
    assert rows[0]["message"] == template["request_seed"]
    assert rows[0]["source"] == "seed" and rows[0]["paraphrase_model"] is None
    assert rows[1]["source"] == "paraphrase" and rows[1]["paraphrase_model"] == "test-model"
    for row in rows:
        assert {key: row[key] for key in template} == template


def test_calibration_reports_the_pairs_a_checker_gets_wrong() -> None:
    async def always_yes(messages: Messages, temperature: float) -> str:
        return "YES"

    mistakes = asyncio.run(checker_mistakes(always_yes))
    assert mistakes == [pair for pair in CHECKER_CALIBRATION if not pair[2]]
    assert any(pair[2] for pair in CHECKER_CALIBRATION) and mistakes


def test_now_accepts_currently() -> None:
    seed = "Is the Tidewater Grill serving lunch right now, and what do they have?"
    assert paraphrase_problem(seed, "Is the Tidewater Grill currently serving lunch, and what's on the menu?", set()) is None


def test_jsonl_round_trip(tmp_path) -> None:
    rows = make_rows(TEMPLATES[0], "dev", ["one"], "test-model")
    write_jsonl(tmp_path / "dev.jsonl", rows)
    assert read_jsonl(tmp_path / "dev.jsonl") == rows


def test_a_paraphrase_cant_add_a_time() -> None:
    seed = "Water is leaking from under the bathroom sink."
    assert paraphrase_problem(seed, "There's a leak under the bathroom sink, can someone fix it this afternoon?", set()) == (
        "added_time"
    )


def test_hard_cases_include_both_answers() -> None:
    answers = {should_pass for _, _, should_pass in CHECKER_HARD_CASES}
    assert answers == {True, False}


def test_rows_carry_the_draft_flag() -> None:
    assert all(row["draft"] for row in make_rows(TEMPLATES[0], "dev", ["one"], "m", draft=True))
    assert not any(row["draft"] for row in make_rows(TEMPLATES[0], "dev", ["one"], "m"))


def test_late_checkout_accepts_later_and_extend() -> None:
    seed = "Is it possible to check out late?"
    for candidate in ("Can I check out later than usual?", "Could I extend my checkout time?", "Can I stay past checkout?"):
        assert paraphrase_problem(seed, candidate, set()) is None, candidate


def _small_build() -> dict[str, list[dict]]:
    return {
        "dev": make_rows(TEMPLATES[0], "dev", ["first wording", "second wording"], "m"),
        "test": make_rows(TEMPLATES[1], "test", ["third wording"], "m"),
        "sft_train": [],
    }


def test_review_sheet_lists_every_dev_and_test_row() -> None:
    sheet = review_sheet(_small_build())
    for row_id in ("-01", "-02"):
        assert f"`{TEMPLATES[0]['template_id']}{row_id}`" in sheet
    assert TEMPLATES[0]["request_seed"] in sheet and "third wording" in sheet


def test_drop_rows_removes_paraphrases_but_never_seeds() -> None:
    build = _small_build()
    first = TEMPLATES[0]["template_id"]
    kept = drop_rows(build, {f"{first}-01"})
    assert [row["row_id"] for row in kept["dev"]] == [f"{first}-00", f"{first}-02"]
    for bad in ({f"{first}-00"}, {"no-such-row"}):
        try:
            drop_rows(build, bad)
        except ValueError:
            continue
        raise AssertionError(f"dropped {bad}")


def test_relabel_updates_labels_and_keeps_wording() -> None:
    template = next(t for t in TEMPLATES if t["template_id"] == "dining-03")
    stale = {**make_rows(template, "dev", ["Send up a Tidewater burger?"], "m")[1], "requires_confirmation": False,
             "expected_tools": ["place_dining_order"]}
    relabeled, changed = relabel({"dev": [stale], "test": [], "sft_train": []})
    row = relabeled["dev"][0]
    assert changed == 1 and row["message"] == "Send up a Tidewater burger?"
    assert row["requires_confirmation"] is True and row["expected_tools"] == []
    assert relabel(relabeled)[1] == 0  # idempotent
