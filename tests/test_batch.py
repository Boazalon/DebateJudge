"""The full-dataset plan, the first batch and the criteria fixed before it."""

import dataclasses
import json
from collections import Counter

import pytest
from pilot_fakes import FakeTeacher, debate_reply, judge_reply

from debatejudge import batch
from debatejudge.dataset import blind_id, load_split
from debatejudge.generate import FLAWS, PILOT_FAMILIES, generate_example
from debatejudge.motions import BANK_PATH, CATEGORIES, read_bank
from debatejudge.review import Files, ReviewDecision, blind_walk
from debatejudge.review import main as review


@pytest.fixture(scope="module")
def rows():
    return read_bank(BANK_PATH)


@pytest.fixture(scope="module")
def families(rows):
    return batch.train_families(rows)


def test_fifty_new_train_families_cover_every_category_equally(rows, families):
    ids = [f["family_id"] for f in families]
    assert len(set(ids)) == 50 and not set(ids) & set(PILOT_FAMILIES)
    assert all(f["split"] == "train" and f["review_status"] == "accepted" for f in families)
    assert Counter(f["category"] for f in families) == {c: 5 for c in CATEGORIES}
    for start in range(0, 50, 10):
        assert {f["category"] for f in families[start:start + 10]} == set(CATEGORIES)
    assert batch.train_families(rows) == families


def test_train_pairs_are_planned_with_opposite_winners_and_balanced_flaws(families):
    plans = batch.train_blueprints(families)
    assert len(plans) == 100
    assert [p.example_id for p in plans[:2]] == [
        f"train-{families[0]['family_id']}-A", f"train-{families[0]['family_id']}-B"]
    for start in range(0, 100, 20):
        part = plans[start:start + 20]
        assert Counter((p.intended_winner, p.flaw) for p in part) == {
            (winner, flaw): 2 for winner in "AB" for flaw in FLAWS}
        assert Counter(p.margin for p in part) == {"clear": 10, "close": 10}
    for category in CATEGORIES:  # no category is tied to one kind of weakness
        assert {p.flaw for p in plans if p.category == category} == set(FLAWS)


def test_held_out_splits_have_one_debate_per_family_and_balanced_plans(rows):
    plan = batch.full_plan(rows)
    for split, size in (("validation", 20), ("test", 30)):
        plans = plan[split]
        assert len({p.family_id for p in plans}) == len(plans) == size
        assert Counter(p.intended_winner for p in plans) == {"A": size // 2, "B": size // 2}
        assert all(p.split == split and p.example_id.startswith(f"{split}-") for p in plans)
    ids = [{p.family_id for p in plans} for plans in plan.values()]
    assert not (ids[0] & ids[1] or ids[0] & ids[2] or ids[1] & ids[2])


def test_the_first_batch_is_twenty_train_debates(rows):
    plans = batch.first_batch(rows)
    assert plans == batch.full_plan(rows)["train"][:20]
    assert len({p.category for p in plans}) == 10


def test_the_split_of_a_blueprint_reaches_the_example(rows, tmp_path):
    plan = batch.full_plan(rows)["validation"][0]
    client = FakeTeacher(debate_reply(), judge_reply())
    example = generate_example(client, plan, log=tmp_path / "log.jsonl")
    assert (example.split, example.blueprint["data_split"]) == ("validation", "validation")


def test_the_worst_case_without_retries_fits_the_cap(rows):
    estimate = batch.estimate_cost(batch.first_batch(rows))
    assert estimate["no_retries_max"] <= batch.MAX_COST == 0.06
    assert batch.MAX_ATTEMPTS == 60


# Freezing

def test_nothing_runs_before_the_plan_is_frozen(tmp_path, rows):
    client = FakeTeacher()
    with pytest.raises(ValueError, match="freeze"):
        batch.run_batch(client, rows, batch.Paths(tmp_path))
    assert client.calls == []


def test_a_change_to_the_criteria_after_freezing_stops_the_run(tmp_path, rows, monkeypatch):
    paths = batch.Paths(tmp_path)
    batch.freeze(paths, rows)
    with pytest.raises(ValueError, match="already"):
        batch.freeze(paths, rows)
    monkeypatch.setitem(batch.CRITERIA["after_review"], "verdict_matches_plan_min", 10)
    with pytest.raises(ValueError, match="criteria"):
        batch.run_batch(FakeTeacher(), rows, paths)


def test_the_frozen_file_holds_the_families_but_no_planned_winner(tmp_path, rows):
    paths = batch.Paths(tmp_path)
    batch.freeze(paths, rows)
    config = json.loads(paths.config.read_text())
    assert [len(config["families"][s]) for s in ("train", "validation", "test")] == [50, 20, 30]
    assert len(config["first_batch_families"]) == 10
    assert "intended_winner" not in paths.config.read_text()


# The batch and its checks

def replies(count, opening=None):
    script = []
    for n in range(count):
        turns = json.loads(debate_reply(f"d{n}t"))["turns"]
        if opening:
            turns = [f"{opening} d{n}t{i} " + " ".join(["reason"] * 56) for i in range(4)]
        script += [json.dumps({"turns": turns}), judge_reply("AB"[n % 2])]
    return script


def generated(tmp_path, rows, **options):
    paths = batch.Paths(tmp_path)
    batch.freeze(paths, rows)
    assert batch.run_batch(FakeTeacher(*replies(20, **options)), rows, paths) == []
    return paths


def test_the_batch_is_generated_once(tmp_path, rows):
    paths = generated(tmp_path, rows)
    assert [e.example_id for e in load_split(paths.train)] == [
        p.example_id for p in batch.first_batch(rows)]
    client = FakeTeacher()
    assert batch.run_batch(client, rows, paths) == [] and client.calls == []


def test_the_checks_before_review_pass_on_a_clean_batch(tmp_path, rows):
    results = batch.checks_before_review(generated(tmp_path, rows), rows)
    assert all(r.passed for r in results.values()), results
    assert results["generated"].value == "20 of 20"


def test_a_stock_opening_and_a_writer_retry_are_counted(tmp_path, rows):
    paths = batch.Paths(tmp_path)
    batch.freeze(paths, rows)
    batch.run_batch(FakeTeacher("no", *replies(20, opening="While this matters,")), rows, paths)
    results = batch.checks_before_review(paths, rows)
    assert not results["turn_openings"].passed
    assert results["writer_first_try"].value == "19 of 20"


def test_a_missing_example_fails_the_checks(tmp_path, rows):
    paths = batch.Paths(tmp_path)
    batch.freeze(paths, rows)
    with pytest.raises(batch.TeacherError):
        batch.run_batch(FakeTeacher(*replies(3)), rows, paths)
    assert not batch.checks_before_review(paths, rows)["generated"].passed


def judge_all(paths, winners, scope="kept"):
    files = Files(paths.train)
    for example in files.examples():
        files.record_verdict(example, winners(example), "reason", ai="none", scope=scope)
    return files


def accept_all(files, new_t4_credit=False):
    for example in files.examples():
        files.decide(example, ReviewDecision("accepted", new_t4_credit=new_t4_credit), ai="none")


def planned(example):
    return example.blueprint["intended_winner"]


def test_results_that_depend_on_the_winner_wait_for_every_verdict(tmp_path, rows):
    paths = generated(tmp_path, rows)
    files = Files(paths.train)
    files.record_verdict(files.examples()[0], "A", "reason")
    with pytest.raises(ValueError, match="19"):
        batch.checks_after_review(paths)


def test_verdicts_that_follow_the_plan_pass(tmp_path, rows):
    paths = generated(tmp_path, rows)
    judge_all(paths, planned)
    results = batch.checks_after_review(paths)
    assert results["verdict_matches_plan"].value == "20 of 20"
    assert results["opposite_winners"].value == "10 of 10"
    assert results["debates_replaced_or_edited"].passed
    assert results["longer_side_wins"].passed  # all sides have equal length here


def test_one_winner_for_everything_fails_without_being_changed(tmp_path, rows):
    paths = generated(tmp_path, rows)
    judge_all(paths, lambda _: "A")
    results = batch.checks_after_review(paths)
    assert not results["verdict_matches_plan"].passed
    assert results["opposite_winners"].value == "0 of 10"
    assert {e.expected["winner"] for e in load_split(paths.train)} == {"A", "B"}


def test_rejected_debates_are_counted_from_the_history(tmp_path, rows):
    paths = generated(tmp_path, rows)
    files = judge_all(paths, planned)
    for example in files.examples()[:3]:
        files.decide(example, ReviewDecision("rejected", "narrows the motion"), ai="none")
    result = batch.checks_after_review(paths)["debates_replaced_or_edited"]
    assert (result.value, result.passed) == ("3 of 20", False)


def test_a_longer_side_that_always_wins_is_reported(tmp_path, rows):
    paths = batch.Paths(tmp_path)
    batch.freeze(paths, rows)
    script = []
    for n in range(20):
        lengths = (66, 60, 66, 60) if n % 2 == 0 else (60, 66, 60, 66)
        script += [debate_reply(f"d{n}t", lengths), judge_reply("AB"[n % 2])]
    batch.run_batch(FakeTeacher(*script), rows, paths)
    judge_all(paths, planned)  # the plan alternates A, B like the longer side
    results = batch.checks_after_review(paths)
    assert results["longer_side_wins"].value == "20 of 20"
    assert not results["longer_side_wins"].passed
    assert not results["longer_closing_turn_wins"].passed


def test_no_output_names_a_winner_before_review(tmp_path, rows, capsys):
    paths = generated(tmp_path, rows)
    batch.print_results(batch.checks_before_review(paths, rows))
    shown = capsys.readouterr().out
    assert "plan" not in shown and "winner" not in shown
    assert not [e for e in load_split(paths.train) if blind_id(e.example_id) in shown]


# The criteria of the previous plan, kept next to the ones of this batch

def test_a_clean_review_meets_the_previous_criteria_too(tmp_path, rows):
    paths = generated(tmp_path, rows)
    accept_all(judge_all(paths, planned))
    results = batch.previous_criteria(paths)
    assert {name: r.value for name, r in results.items()} == {
        "verdict_matches_plan": "20 of 20",
        "motion_scope_changes": "0 narrowed, 0 widened",
        "judge_matches_your_verdict": "20 of 20",
        "new_t4_credit": "0 of 20",
    }
    assert all(r.passed for r in results.values())


def test_sixteen_matches_pass_this_batch_but_not_the_previous_plan(tmp_path, rows):
    paths = generated(tmp_path, rows)
    other = {"A": "B", "B": "A"}
    missed = {p.example_id for p in batch.first_batch(rows)[:4]}
    judge_all(paths, lambda e: other[planned(e)] if e.example_id in missed else planned(e))
    assert batch.checks_after_review(paths)["verdict_matches_plan"].passed
    previous = batch.previous_criteria(paths)
    assert previous["verdict_matches_plan"].required == "at least 17 of 20"
    assert not previous["verdict_matches_plan"].passed
    assert not previous["judge_matches_your_verdict"].passed


def test_scope_changes_and_t4_credit_are_counted(tmp_path, rows):
    paths = generated(tmp_path, rows)
    files = Files(paths.train)
    scopes = ["narrowed", "narrowed", "widened"] + ["kept"] * 17
    for example, scope in zip(files.examples(), scopes):
        files.record_verdict(example, planned(example), "reason", ai="none", scope=scope)
    first, *others = files.examples()
    files.decide(first, ReviewDecision("accepted", new_t4_credit=True), ai="none")
    for example in others:
        files.decide(example, ReviewDecision("accepted", new_t4_credit=False), ai="none")
    results = batch.previous_criteria(paths)
    assert results["motion_scope_changes"].value == "2 narrowed, 1 widened"
    assert results["new_t4_credit"].value == "1 of 20"
    assert not results["motion_scope_changes"].passed and not results["new_t4_credit"].passed


def test_what_was_not_recorded_never_passes(tmp_path, rows):
    paths = generated(tmp_path, rows)
    judge_all(paths, planned, scope=None)
    results = batch.previous_criteria(paths)
    assert results["motion_scope_changes"].value == "0 narrowed, 0 widened, 20 not recorded"
    assert results["new_t4_credit"].value == "0 of 0, 20 not recorded"
    assert not results["motion_scope_changes"].passed and not results["new_t4_credit"].passed


def test_the_blind_step_asks_about_the_motion(tmp_path, rows, monkeypatch, capsys):
    paths = generated(tmp_path, rows)
    files = Files(paths.train)
    answers = iter(["A", "reason", "n", "B", "reason", "?", "q"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    blind_walk(files, "none")
    assert [v["motion_scope"] for v in files.recorded().values()] == ["narrowed"]
    assert "not saved" in capsys.readouterr().out


def test_the_scope_and_t4_answers_can_be_given_as_options(tmp_path, rows):
    paths = generated(tmp_path, rows)
    files = Files(paths.train)
    name = blind_id(files.examples()[0].example_id)
    base = ["--file", str(paths.train), "--ai", "none"]
    assert review(base + ["verdict", name, "--winner", "A", "--reason", "r",
                          "--scope", "widened"]) == 0
    assert review(base + ["accept", name, "--t4-credit", "yes"]) == 0
    assert files.verdict_for(files.examples()[0])["motion_scope"] == "widened"
    assert json.loads(files.decisions.read_text())["new_t4_credit"] is True


def test_the_previous_criteria_also_wait_for_every_verdict(tmp_path, rows):
    with pytest.raises(ValueError, match="20"):
        batch.previous_criteria(generated(tmp_path, rows))
