"""The repair batch and the choice of reviewed debates that enter the train set (offline)."""

import json
from collections import Counter

import pytest
from pilot_fakes import FakeTeacher, debate_reply, judge_reply
from test_batch import accept_all, generated, judge_all, planned, replies

from debatejudge import batch
from debatejudge import generate as gen
from debatejudge.dataset import load_split
from debatejudge.generate import PILOT_FAMILIES
from debatejudge.motions import BANK_PATH, CATEGORIES, read_bank
from debatejudge.review import Files, ReviewDecision


@pytest.fixture(scope="module")
def rows():
    return read_bank(BANK_PATH)


@pytest.fixture
def prompts(tmp_path, monkeypatch):
    """Stand-ins for the two repaired prompts, which need their own approval."""
    writer, judge = tmp_path / "writer_v2.txt", tmp_path / "judge_v2.txt"
    writer.write_text("repaired writer prompt", encoding="utf-8")
    judge.write_text("repaired judge prompt", encoding="utf-8")
    monkeypatch.setattr(batch, "WRITER_V2", writer)
    monkeypatch.setattr(batch, "JUDGE_V2", judge)
    return writer, judge


def second(tmp_path, rows):
    paths = batch.Paths(tmp_path, 2)
    batch.freeze(paths, rows)
    assert batch.run_batch(FakeTeacher(*replies(20)), rows, paths) == []
    return paths


# The plan

def test_the_repair_batch_takes_ten_new_families_one_per_category(rows):
    plans = batch.second_batch(rows)
    families = {p.family_id for p in plans}
    assert len(plans) == 20 and len(families) == 10
    assert not families & {p.family_id for p in batch.first_batch(rows)}
    assert not families & set(PILOT_FAMILIES)
    assert {p.category for p in plans} == set(CATEGORIES)
    for family in families:
        assert {p.intended_winner for p in plans if p.family_id == family} == {"A", "B"}


def test_flaws_that_worked_are_used_more_and_every_flaw_stays(rows):
    plans = batch.second_batch(rows)
    assert Counter(p.flaw for p in plans) == {
        "weak_reason": 6, "overclaims": 6, "wrong_target": 4,
        "drops_a_point": 2, "no_weighing": 2}
    for flaw, count in Counter(p.flaw for p in plans).items():
        sides = Counter(p.intended_winner for p in plans if p.flaw == flaw)
        assert sides == {"A": count // 2, "B": count // 2}
    pairs = [(a.flaw, b.flaw) for a, b in zip(plans[::2], plans[1::2])]
    assert all(a != b for a, b in pairs)


def test_the_longer_side_is_balanced_against_the_planned_winner(rows):
    plans = batch.second_batch(rows)
    assert Counter((p.intended_winner, p.longer) for p in plans) == {
        (winner, longer): 5 for winner in "AB" for longer in "AB"}
    assert Counter(p.margin for p in plans) == {"clear": 10, "close": 10}


# Freezing and generation

@pytest.mark.parametrize("missing", [0, 1])
def test_the_repair_batch_waits_for_both_repaired_prompts(tmp_path, rows, prompts, missing):
    prompts[missing].unlink()
    with pytest.raises(ValueError, match=prompts[missing].name):
        batch.freeze(batch.Paths(tmp_path, 2), rows)


def test_only_the_writer_changes_in_the_repair_batch(tmp_path, rows, prompts):
    paths = batch.Paths(tmp_path, 2)
    batch.freeze(paths, rows)
    client = FakeTeacher(debate_reply(), judge_reply())
    with pytest.raises(batch.TeacherError):
        batch.run_batch(client, rows, paths)
    writer, judge = client.calls[0][0], client.calls[1][0]
    assert writer[0]["content"] == "repaired writer prompt"
    assert json.loads(writer[1]["content"])["longer"] == batch.second_batch(rows)[0].longer
    assert judge[0]["content"].startswith("You judge a short debate")
    old = gen._writer_messages(batch.first_batch(rows)[0])
    assert "longer" not in json.loads(old[1]["content"]) and old[0] != writer[0]


def test_the_repair_batch_has_its_own_files_and_leaves_the_first_alone(tmp_path, rows, prompts):
    first = generated(tmp_path, rows)
    before = {p: p.read_bytes() for p in tmp_path.glob("*") if p.is_file()}
    paths = second(tmp_path, rows)
    assert paths.train.name == "train_b2.jsonl" and paths.config != first.config
    assert paths.ledger != first.ledger and paths.log != first.log
    assert all(path.read_bytes() == content for path, content in before.items())
    assert len(load_split(paths.train)) == 20


def test_an_outline_next_to_the_turns_is_ignored(tmp_path, rows, prompts):
    paths = batch.Paths(tmp_path, 2)
    batch.freeze(paths, rows)
    reply = json.dumps({"outline": ["A1: T2"], **json.loads(debate_reply())})
    with pytest.raises(batch.TeacherError):
        batch.run_batch(FakeTeacher(reply, judge_reply()), rows, paths)
    assert len(load_split(paths.train)) == 1


def test_a_turn_copied_from_the_first_batch_is_a_structure_problem(tmp_path, rows, prompts):
    generated(tmp_path, rows)
    paths = second(tmp_path, rows)  # the fake teacher repeats the same turns
    assert not batch.checks_before_review(paths, rows)["structure"].passed


# Review results

def test_the_repair_batch_is_held_to_the_strictest_thresholds(tmp_path, rows, prompts):
    paths = second(tmp_path, rows)
    other = {"A": "B", "B": "A"}
    missed = {p.example_id for p in batch.second_batch(rows)[:4]}
    accept_all(judge_all(paths, lambda e: other[planned(e)] if e.example_id in missed
                         else planned(e)))
    results = batch.checks_after_review(paths)
    assert results["verdict_matches_plan"].required == "at least 17"
    assert not results["verdict_matches_plan"].passed
    assert results["longer_side_wins"].required == "40% to 60%"
    assert {"motion_scope_changes", "judge_matches_your_verdict", "new_t4_credit"} <= set(results)
    assert "judge_agrees_with_you" not in results


def test_the_first_batch_keeps_its_own_criteria(tmp_path, rows):
    paths = generated(tmp_path, rows)
    judge_all(paths, planned)
    results = batch.checks_after_review(paths)
    assert results["verdict_matches_plan"].required == "at least 16"
    assert results["judge_agrees_with_you"].required == "reported only"


def test_the_effect_of_the_flaw_mix_alone_is_reported(tmp_path, rows, prompts):
    first = generated(tmp_path, rows)
    other = {"A": "B", "B": "A"}
    judge_all(first, lambda e: other[planned(e)] if e.blueprint["flaw"] == "drops_a_point"
              else planned(e))
    plans = batch.second_batch(rows)
    # Two of the 20 planned debates use the one flaw that never worked here.
    assert batch.mix_baseline(first, plans) == pytest.approx(18.0)


# Selection

def test_opposite_winners_enter_and_a_second_debate_of_one_side_waits(tmp_path, rows):
    paths = generated(tmp_path, rows)
    plans = batch.first_batch(rows)
    pair, same, dropped = plans[0:2], plans[2:4], plans[4]

    def verdict(example):
        return same[1].intended_winner if example.example_id == same[0].example_id \
            else planned(example)

    files = judge_all(paths, verdict)
    for example in files.examples():
        if example.example_id == dropped.example_id:
            files.decide(example, ReviewDecision("rejected", "scope"), ai="none")
        elif verdict(example) != example.judge_output["winner"]:
            files.decide(example, ReviewDecision(
                "corrected", "note", {**example.expected, "winner": verdict(example)}), ai="none")
        else:
            files.decide(example, ReviewDecision("accepted"), ai="none")
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}

    groups = {example_id: group for example_id, group, _ in batch.select_train(tmp_path)}
    assert [groups[p.example_id] for p in pair] == ["train", "train"]
    assert [groups[p.example_id] for p in same] == ["reserve", "train"]
    assert groups[dropped.example_id] == "rejected"
    assert Counter(groups.values()) == {"train": 18, "reserve": 1, "rejected": 1}
    assert {p: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_selection_waits_for_every_verdict_and_skips_undecided_debates(tmp_path, rows):
    paths = generated(tmp_path, rows)
    with pytest.raises(ValueError, match="20"):
        batch.select_train(tmp_path)
    judge_all(paths, planned)
    assert {group for _, group, _ in batch.select_train(tmp_path)} == {"undecided"}


def test_reviewed_history_is_only_added_to(tmp_path, rows):
    paths = generated(tmp_path, rows)
    files = judge_all(paths, planned)
    accept_all(files)
    verdicts, decisions = files.verdicts.read_bytes(), files.decisions.read_bytes()
    batch.select_train(tmp_path)
    example = Files(paths.train).examples()[0]
    files.decide(example, ReviewDecision("rejected", "second look"), ai="none")
    assert files.verdicts.read_bytes() == verdicts
    assert files.decisions.read_bytes().startswith(decisions)


def test_matches_are_split_by_the_planned_winner(tmp_path, rows):
    paths = generated(tmp_path, rows)
    judge_all(paths, lambda _: "B")  # half of the debates were planned for each side
    assert batch.side_rates(paths) == {"all": (10, 20), "planned A": (0, 10),
                                       "planned B": (10, 10)}
