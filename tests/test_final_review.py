"""The final review: one pass for train, blind first for validation and test."""

import dataclasses
import json

import pytest
from pilot_fakes import judge_reply, turn

from debatejudge import final_review as final
from debatejudge.dataset import Example, load_split, save_split
from debatejudge.review import Files, ReviewDecision


def example(split: str, number: int, **changes) -> Example:
    judgement = json.loads(judge_reply())
    debate = {"motion": "Schools should abolish all forms of homework.",
              "turns": [{"speaker": s, "text": turn(f"{split}{number}{n}")}
                        for n, s in enumerate("ABAB")]}
    made = Example(
        example_id=f"{split}-m{number:03}-A", family_id=f"m{number:03}", category="education",
        split=split, debate=debate,
        blueprint={"intended_winner": "A", "flaw": "weak_reason", "margin": "clear"},
        expected=judgement, judge_output=judgement, judge_agrees=True,
        writer={"prompt_version": "w"}, judge={"prompt_version": "j"})
    return dataclasses.replace(made, **changes)


def answers(monkeypatch, *replies):
    queue = list(replies)
    monkeypatch.setattr("builtins.input", lambda prompt="": queue.pop(0))
    return queue


@pytest.fixture
def quotas(monkeypatch):
    monkeypatch.setitem(final.QUOTAS, "train", 2)
    monkeypatch.setitem(final.QUOTAS, "validation", 1)
    monkeypatch.setitem(final.QUOTAS, "test", 1)


def test_train_is_decided_in_one_pass_and_stops_at_the_quota(tmp_path, monkeypatch, quotas):
    save_split(tmp_path / "pilot.jsonl", [example("train", 1, review_status="accepted")])
    source = tmp_path / "train_b2.jsonl"
    save_split(source, [example("train", n) for n in (2, 3, 4)])
    left = answers(monkeypatch, "r", "off topic", "a", "a")

    final.review(tmp_path, "train", ai="none")

    statuses = [e.review_status for e in final.in_order(Files(source))]
    assert statuses == ["rejected", "accepted", "pending"] and left == ["a"]
    assert not Files(source).verdicts.exists()


def test_one_pass_is_refused_for_held_out_data(tmp_path):
    save_split(tmp_path / "test_b3.jsonl", [example("test", 1)])
    files = Files(tmp_path / "test_b3.jsonl")

    with pytest.raises(ValueError, match="own verdict"):
        files.decide(files.examples()[0], ReviewDecision("accepted"), "none", one_pass=True)


def test_held_out_shows_nothing_of_the_labels_before_the_verdict(
        tmp_path, monkeypatch, capsys, quotas):
    source = tmp_path / "test_b3.jsonl"
    save_split(source, [example("test", 1), example("test", 2)])
    replies = iter(["B", "B answers it", "a"])
    shown = []

    def read(prompt=""):
        shown.append(capsys.readouterr().out)
        return next(replies)

    monkeypatch.setattr("builtins.input", read)
    final.review(tmp_path, "test", ai="none")

    assert "Planned" not in shown[0] and "reasoning" not in shown[0]
    assert "Planned" in shown[2]
    assert Files(source).verdicts.read_text().count("\n") == 1
    assert [e.review_status for e in final.in_order(Files(source))] == ["accepted", "pending"]


def test_held_out_refuses_ai_help_before_anything_is_shown(tmp_path, capsys):
    save_split(tmp_path / "test_b3.jsonl", [example("test", 1)])

    with pytest.raises(ValueError, match="without AI"):
        final.review(tmp_path, "test", ai="claude")

    assert capsys.readouterr().out == ""


def test_export_takes_the_first_approved_in_generation_order(tmp_path, quotas):
    save_split(tmp_path / "train_b2.jsonl",
               [example("train", n, review_status=s)
                for n, s in ((1, "rejected"), (2, "accepted"), (3, "corrected"),
                             (4, "accepted"))])
    save_split(tmp_path / "validation_b3.jsonl", [example("validation", 5,
                                                          review_status="accepted")])
    save_split(tmp_path / "test_b3.jsonl", [example("test", 6, review_status="accepted")])

    final.export(tmp_path, tmp_path / "splits")

    assert [e.family_id for e in load_split(tmp_path / "splits" / "train.jsonl")] == [
        "m002", "m003"]


def test_export_refuses_to_pass_over_an_undecided_debate(tmp_path, quotas):
    save_split(tmp_path / "test_b3.jsonl",
               [example("test", 1), example("test", 2, review_status="accepted")])

    with pytest.raises(ValueError, match="undecided"):
        final.take(tmp_path, "test")


def test_export_refuses_a_family_in_two_splits(tmp_path, monkeypatch, quotas):
    monkeypatch.setitem(final.QUOTAS, "train", 1)
    save_split(tmp_path / "pilot.jsonl", [example("train", 1, review_status="accepted")])
    for split, name, number in (("validation", "validation_b3", 2), ("test", "test_b3", 1)):
        save_split(tmp_path / f"{name}.jsonl",
                   [example(split, number, review_status="accepted")])

    with pytest.raises(ValueError, match="m001 is in test and train"):
        final.export(tmp_path, tmp_path / "splits")

    assert not (tmp_path / "splits").exists()


def test_an_excluded_family_never_reaches_the_review_or_a_split(tmp_path, quotas):
    save_split(tmp_path / "test_b3.jsonl",
               [example("test", 17), example("test", 2, review_status="accepted")])

    assert [e.family_id for e in final.take(tmp_path, "test")] == ["m002"]
