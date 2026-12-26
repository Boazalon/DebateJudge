"""The completion plan: the remaining debates, split isolation and the checks."""

import dataclasses
import json
from collections import Counter

import pytest
from pilot_fakes import FakeTeacher, debate_reply, judge_reply

from debatejudge import batch, completion
from debatejudge.dataset import load_split, save_split
from debatejudge.generate import PILOT_FAMILIES
from debatejudge.motions import BANK_PATH, read_bank


@pytest.fixture(scope="module")
def rows():
    return read_bank(BANK_PATH)


@pytest.fixture(scope="module")
def plan(rows):
    return completion.plan(rows)


def _families(blueprints):
    return {b.family_id for b in blueprints}


def test_plan_has_the_approved_sizes(plan):
    assert {name: len(blueprints) for name, blueprints in plan.items()} == {
        "train": 60, "validation": 24, "test": 36, "train_reserve": 10}


def test_train_is_the_unused_part_of_the_frozen_plan(rows, plan):
    assert plan["train"] == batch.full_plan(rows)["train"][40:]


def test_every_family_lives_in_one_split_counting_the_earlier_data(rows, plan):
    earlier = set(PILOT_FAMILIES) | _families(batch.full_plan(rows)["train"][:40])
    train = earlier | _families(plan["train"]) | _families(plan["train_reserve"])
    held_out = [_families(plan["validation"]), _families(plan["test"])]
    assert not (train & held_out[0] or train & held_out[1] or held_out[0] & held_out[1])
    assert not _families(plan["train_reserve"]) & (earlier | _families(plan["train"]))


def test_held_out_has_one_debate_per_family_and_bank_families_come_first(rows, plan):
    for split, original in (("validation", 20), ("test", 30)):
        blueprints = plan[split]
        assert len(_families(blueprints)) == len(blueprints)
        assert all(b.split == split for b in blueprints)
        bank = {r["family_id"] for r in rows if r["split"] == split}
        assert _families(blueprints[:original]) == bank
        winners = [b.intended_winner for b in blueprints]
        assert Counter(winners[:original]) == {"A": original // 2, "B": original // 2}
        # the review goes in this order, so the place must not give the winner away
        assert winners != [("A", "B")[n % 2] for n in range(len(winners))]


def test_extra_held_out_families_are_approved_reserve_families(rows, plan):
    extras = _families(plan["validation"][20:]) | _families(plan["test"][30:])
    bank = {r["family_id"]: r for r in rows}
    assert len(extras) == 10
    assert all(bank[f]["split"] == "reserve" and not bank[f]["hold"]
               for f in extras - set(completion.UNUSED_TRAIN_IN_TEST))
    assert all(bank[f]["split"] == "train" for f in completion.UNUSED_TRAIN_IN_TEST)


def test_reserve_families_too_close_to_another_split_are_left_out(plan):
    used = set().union(*(_families(blueprints) for blueprints in plan.values()))
    assert not used & {"m007", "m024", "m059"}


def test_changed_plan_is_refused_after_freezing(tmp_path, rows):
    completion.freeze(tmp_path, rows)
    completion.check_frozen(tmp_path, rows)
    config = tmp_path / completion.CONFIG
    content = json.loads(config.read_text())
    content["plan_sha256"] = "0" * 64
    config.write_text(json.dumps(content))
    with pytest.raises(ValueError, match="plan_sha256"):
        completion.check_frozen(tmp_path, rows)


def test_run_writes_each_split_to_its_own_file(tmp_path, rows, monkeypatch):
    completion.freeze(tmp_path, rows)
    small = {name: blueprints[:1] for name, blueprints in completion.plan(rows).items()}
    monkeypatch.setattr(completion, "plan", lambda rows: small)
    monkeypatch.setattr(completion, "check_frozen", lambda *a: None)
    replies = [r for n in range(3) for r in (debate_reply(f"d{n}"), judge_reply())]

    assert completion.run(FakeTeacher(*replies), rows, tmp_path, completion.SPLITS) == []

    for split, name in completion.FILES.items():
        expected = [] if split == "train_reserve" else [small[split][0].example_id]
        assert [e.example_id for e in load_split(tmp_path / name)] == expected


def _example(rows, tmp_path, blueprint, prefix):
    from debatejudge.generate import generate_example

    client = FakeTeacher(debate_reply(prefix), judge_reply())
    return generate_example(client, blueprint, log=tmp_path / f"{prefix}.log")


def test_a_family_in_two_splits_is_reported(tmp_path, rows, plan):
    train = _example(rows, tmp_path, plan["train"][0], "one")
    test = dataclasses.replace(_example(rows, tmp_path, plan["test"][0], "two"),
                               family_id=train.family_id)
    save_split(tmp_path / completion.FILES["train"], [train])
    save_split(tmp_path / completion.FILES["test"], [test])

    problems = completion.isolation_problems(tmp_path)

    assert problems == [f"family {train.family_id} is in test and train"]


def test_a_turn_shared_by_two_files_is_reported(tmp_path, rows, plan):
    train = _example(rows, tmp_path, plan["train"][0], "same")
    test = dataclasses.replace(_example(rows, tmp_path, plan["test"][0], "other"),
                               debate=train.debate)
    save_split(tmp_path / completion.FILES["train"], [train])
    save_split(tmp_path / completion.FILES["test"], [test])

    assert any("turn" in p for p in completion.isolation_problems(tmp_path))
