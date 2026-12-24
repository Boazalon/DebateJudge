import json
from collections import Counter

import pytest

from debatejudge.motions import (
    CATEGORIES,
    QUOTAS,
    Family,
    add_motions,
    assign_splits,
    check_bank,
    find_leaks,
    generate_bank,
    parse_motion_batch,
)
from debatejudge.teacher import Reply, Unavailable

GOOD = "Cities should ban private cars from historic centers."


def families(per_category=16):
    return [Family(f"{c}-{i}", c) for c in CATEGORIES for i in range(per_category)]


def row(motion_id, motion, split="train", family=None, category="education"):
    return {"motion_id": motion_id, "family_id": family or motion_id, "category": category,
            "motion": motion, "split": split, "review_status": "pending", "note": ""}


# --- parsing and adding ---


@pytest.mark.parametrize("wrap", ["{}", "```json\n{}\n```"])
def test_batch_is_parsed(wrap):
    text = wrap.replace("{}", json.dumps({"motions": [GOOD]}))
    assert parse_motion_batch(text) == [GOOD]


def test_motions_breaking_the_input_rules_are_dropped():
    batch = {"motions": [GOOD, "Too short.", 5, "word " * 26, "  "]}
    assert parse_motion_batch(json.dumps(batch)) == [GOOD]


@pytest.mark.parametrize("text", ["", "nonsense", "[]", '{"motions": "x"}', '{"other": []}'])
def test_unusable_batch_raises(text):
    with pytest.raises(ValueError):
        parse_motion_batch(text)


def test_exact_duplicates_are_not_added_twice():
    rows = add_motions([], [GOOD, GOOD.upper().rstrip(".")], "environment")
    rows = add_motions(rows, [GOOD], "health")
    assert len(rows) == 1
    assert rows[0]["family_id"] == rows[0]["motion_id"]
    assert rows[0]["review_status"] == "pending"


# --- splits ---


def test_splits_fill_the_quotas_and_cover_every_category():
    splits = assign_splits(families(), QUOTAS, seed=1)
    assert Counter(splits.values()) == {**QUOTAS, "reserve": 35}
    for name in QUOTAS:
        covered = {f.category for f in families() if splits[f.family_id] == name}
        assert covered == set(CATEGORIES)


def test_splits_are_reproducible():
    assert assign_splits(families(), QUOTAS, 1) == assign_splits(families(), QUOTAS, 1)


def test_a_family_with_several_motions_gets_one_split():
    splits = assign_splits(families() + families(), QUOTAS, seed=1)
    assert len(splits) == 160


def test_too_few_families_is_an_error():
    with pytest.raises(ValueError, match="125"):
        assign_splits(families(per_category=12), QUOTAS, seed=1)


# --- leakage ---


def test_reversed_polarity_is_flagged_across_splits():
    rows = [
        row("m1", GOOD, "train"),
        row("m2", "Historic centers should stay open to private cars.", "test"),
        row("m3", "Public transport should be free for everyone.", "test"),
    ]
    leaks = find_leaks(rows)
    assert [(l.id_a, l.id_b, l.cross_split) for l in leaks] == [("m1", "m2", True)]


def test_motions_of_one_family_are_not_flagged():
    rows = [row("m1", GOOD, family="f"), row("m2", GOOD, family="f")]
    assert find_leaks(rows) == []


def test_family_in_two_splits_is_reported():
    rows = [row("m1", GOOD, "train", "f"), row("m2", "Another one entirely here now.", "test", "f")]
    assert any("f" in p and "two splits" in p for p in check_bank(rows))


# --- generation ---


class FakeTeacher:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def complete(self, messages, *, reasoning, **options):
        self.calls.append(messages)
        item = self.replies.pop(0)
        if isinstance(item, Exception):
            raise item
        return Reply(item, f"gen-{len(self.calls)}", "m", "p", 1, 1, 0.0)


def batch(*motions):
    return json.dumps({"motions": list(motions)})


def test_each_category_is_one_small_request_that_lists_earlier_motions(tmp_path):
    teacher = FakeTeacher(batch(GOOD), batch("Schools should abolish homework for young children."))
    rows = generate_bank(teacher, [], ["environment", "education"], 16, log=tmp_path / "log.jsonl")
    assert [r["category"] for r in rows] == ["environment", "education"]
    assert GOOD in teacher.calls[1][-1]["content"]


def test_a_rerun_does_not_request_finished_categories(tmp_path):
    log = tmp_path / "log.jsonl"
    generate_bank(FakeTeacher(batch(GOOD)), [], ["environment"], 1, log=log)
    teacher = FakeTeacher()
    rows = generate_bank(teacher, [], ["environment"], 1, log=log)
    assert teacher.calls == [] and len(rows) == 1


def test_a_failure_stops_the_run_and_keeps_earlier_batches(tmp_path):
    log = tmp_path / "log.jsonl"
    teacher = FakeTeacher(batch(GOOD), Unavailable("429"), batch(GOOD))
    with pytest.raises(Unavailable):
        generate_bank(teacher, [], ["environment", "education", "health"], 1, log=log)
    assert len(teacher.calls) == 2
    assert len(generate_bank(FakeTeacher(), [], ["environment"], 1, log=log)) == 1


SECOND = "Schools should abolish homework for young children."
THIRD = "Governments should tax sugary drinks heavily."


def test_a_short_batch_is_topped_up_with_only_the_missing_motions(tmp_path):
    log = tmp_path / "log.jsonl"
    first = generate_bank(FakeTeacher(batch(GOOD, "Too short.")), [], ["health"], 3, log=log)
    teacher = FakeTeacher(batch(GOOD, SECOND, THIRD, "A surplus motion that nobody asked for."))
    rows = generate_bank(teacher, [], ["health"], 3, log=log)
    assert "Number of motions: 2" in teacher.calls[0][-1]["content"]
    assert rows[:1] == first
    assert [r["motion"] for r in rows] == [GOOD, SECOND, THIRD]
    assert generate_bank(FakeTeacher(), [], ["health"], 3, log=log) == rows


def test_the_request_limit_of_one_run(tmp_path):
    log = tmp_path / "log.jsonl"
    teacher = FakeTeacher(batch(GOOD), batch(SECOND))
    rows = generate_bank(teacher, [], ["health", "education"], 1, log=log, limit=1)
    assert len(teacher.calls) == len(rows) == 1


def test_a_merged_family_takes_the_category_of_its_first_motion():
    merged = [Family(f"{c}-{i}", c) for c in CATEGORIES for i in range(13)]
    # the first category's families each also hold a later motion filed under another category
    later = [Family(f.family_id, CATEGORIES[1]) for f in merged if f.category == CATEGORIES[0]]
    splits = assign_splits(merged + later, QUOTAS, seed=1)
    for name in ("test", "validation"):
        picked = Counter(f.category for f in merged if splits[f.family_id] == name)
        assert set(picked.values()) == {QUOTAS[name] // len(CATEGORIES)}


def test_assigned_families_keep_their_split():
    current = assign_splits(families(), QUOTAS, seed=1)
    assert assign_splits(families(), QUOTAS, seed=2, current=current) == current


def test_a_held_family_moves_to_reserve_and_its_category_replaces_it():
    before = assign_splits(families(), QUOTAS, seed=1)
    held = next(f for f in families() if before[f.family_id] == "test")
    after = assign_splits(families(), QUOTAS, seed=1, current=before, held={held.family_id})
    changed = {f for f in before if before[f] != after[f]} - {held.family_id}
    assert after[held.family_id] == "reserve"
    assert [(f.split("-")[0], after[f]) for f in changed] == [(held.category, "test")]


def full_bank():
    splits = assign_splits(families(), QUOTAS, seed=1)
    return [row(f.family_id, GOOD, splits[f.family_id], category=f.category) | {"hold": ""}
            for f in families()]


def test_category_coverage_counts_only_the_motion_each_family_uses():
    rows = full_bank()
    moved = [r for r in rows if r["split"] == "test" and r["category"] == "health"]
    for r in moved:  # their first motion is now filed elsewhere
        r["category"] = "work"
    rows.append(row("extra", GOOD, "test", moved[0]["family_id"], "health") | {"hold": ""})
    assert check_bank(rows) == ["test is missing categories: health"]


def test_a_held_family_outside_reserve_is_reported():
    rows = full_bank()
    used = next(r for r in rows if r["split"] == "train")
    used["hold"] = "weak"
    assert check_bank(rows) == [f"family {used['family_id']} is held but assigned to train"]
