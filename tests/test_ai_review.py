"""The AI-assisted review: batches for a reviewing model, a blind gate and one import."""

import json

import pytest
from pilot_fakes import judge_reply
from test_final_review import example

from debatejudge import ai_review, final_review
from debatejudge.dataset import blind_id, load_split, save_split
from debatejudge.final_review import in_order
from debatejudge.review import Files

JUDGE = "Claude Opus 5.6"
CHECKER = "Claude Sonnet 5.6"


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


def write(path, entries):
    path.write_text("".join(json.dumps(e) + "\n" for e in entries))


@pytest.fixture
def data(tmp_path):
    save_split(tmp_path / "train_b3.jsonl", [example("train", n) for n in (1, 2, 3)])
    save_split(tmp_path / "test_b3.jsonl", [example("test", n) for n in (4, 5)])
    ai_review.prepare(tmp_path)
    return tmp_path


def out(data):
    return data / ai_review.FOLDER


def signed(data, name, model):
    """Record which model wrote a results file."""
    path = out(data) / ai_review.REVIEWERS
    models = json.loads(path.read_text()) if path.is_file() else {}
    path.write_text(json.dumps(models | {name: model}))


def blind_verdicts(data, winner="A"):
    items = lines(out(data) / "blind_01.jsonl")
    write(out(data) / "blind_01.results.jsonl",
          [{"id": i["id"], "winner": winner, "reason": "T2 is never answered"} for i in items])
    signed(data, "blind_01.results.jsonl", JUDGE)


def decisions(data, name, **change):
    items = lines(out(data) / name)
    entries = [{"id": i["id"], "action": "accept", "note": "checked", "confidence": "high"}
               | change for i in items]
    write(out(data) / name.replace(".jsonl", ".results.jsonl"), entries)
    signed(data, name.replace(".jsonl", ".results.jsonl"), CHECKER)


def test_blind_input_holds_the_debate_and_nothing_that_names_a_winner(data):
    items = lines(out(data) / "blind_01.jsonl")

    assert [set(i) for i in items] == [{"id", "motion", "turns"}] * 2
    assert not list(out(data).glob("labels_*"))


def test_train_input_has_the_expected_output_but_not_the_plan(data):
    items = lines(out(data) / "train_01.jsonl")

    assert [set(i) for i in items] == [{"id", "motion", "turns", "expected"}] * 3


def test_labels_appear_only_after_every_blind_verdict(data):
    with pytest.raises(ValueError, match="blind"):
        ai_review.reveal(data)
    assert not list(out(data).glob("labels_*"))

    blind_verdicts(data)
    ai_review.reveal(data)

    assert [set(i) for i in lines(out(data) / "labels_01.jsonl")] == [{"id", "expected"}] * 2


def test_a_verdict_changed_after_the_reveal_is_refused(data):
    blind_verdicts(data)
    ai_review.reveal(data)
    blind_verdicts(data, winner="B")
    decisions(data, "labels_01.jsonl")
    decisions(data, "train_01.jsonl")

    with pytest.raises(ValueError, match="changed after"):
        ai_review.plan_import(data)


def test_held_out_winner_must_stay_the_blind_one(data):
    blind_verdicts(data, winner="B")  # the stored label says A
    ai_review.reveal(data)
    decisions(data, "labels_01.jsonl")
    decisions(data, "train_01.jsonl")

    with pytest.raises(ValueError, match="blind winner"):
        ai_review.plan_import(data)


def test_one_bad_line_means_nothing_is_imported(data):
    blind_verdicts(data)
    ai_review.reveal(data)
    decisions(data, "labels_01.jsonl")
    decisions(data, "train_01.jsonl", action="correct", expected={"winner": "A"})

    with pytest.raises(ValueError):
        ai_review.import_results(data)

    assert not (data / "train_b3_reviewed.jsonl").exists()
    assert not (data / "test_b3_verdicts.jsonl").exists()


def test_import_records_the_review_as_ai_assisted_and_keeps_the_originals(data):
    blind_verdicts(data)
    ai_review.reveal(data)
    decisions(data, "labels_01.jsonl")
    fixed = json.loads(judge_reply("B"))
    decisions(data, "train_01.jsonl", action="correct", expected=fixed)
    original = (data / "train_b3.jsonl").read_bytes()

    ai_review.import_results(data)

    assert (data / "train_b3.jsonl").read_bytes() == original
    train = in_order(Files(data / "train_b3.jsonl"))
    assert all(e.review_status == "corrected" and e.expected["winner"] == "B" for e in train)
    assert all(e.note == f"AI review ({CHECKER}): checked" for e in train)
    test = in_order(Files(data / "test_b3.jsonl"))
    assert [e.review_status for e in test] == ["accepted", "accepted"]
    assert all(e.note == f"AI review ({CHECKER}; blind verdict by {JUDGE}): checked"
               for e in test)
    for name, model in (("test_b3_verdicts", JUDGE), ("test_b3_decisions", CHECKER)):
        assert {e["ai_assistance"] for e in lines(data / f"{name}.jsonl")} == {
            f"AI review by {model}, no human review"}


def test_a_results_file_without_a_named_model_is_refused(data):
    blind_verdicts(data)
    ai_review.reveal(data)
    decisions(data, "labels_01.jsonl")
    decisions(data, "train_01.jsonl")
    (out(data) / ai_review.REVIEWERS).write_text("{}")

    with pytest.raises(ValueError, match="no model is recorded"):
        ai_review.plan_import(data)


def test_the_sample_lists_the_doubtful_reviews_first(data):
    blind_verdicts(data)
    ai_review.reveal(data)
    decisions(data, "labels_01.jsonl")
    items = lines(out(data) / "train_01.jsonl")
    entries = [{"id": i["id"], "action": "accept", "note": "ok", "confidence": "high"}
               for i in items]
    entries[2] |= {"action": "reject", "note": "incoherent turn", "confidence": "low"}
    write(out(data) / "train_01.results.jsonl", entries)
    signed(data, "train_01.results.jsonl", CHECKER)

    summary = ai_review.check(data)

    sample = (out(data) / "sample.md").read_text()
    assert sample.index(entries[2]["id"]) < sample.index(entries[0]["id"])
    assert "train: 2 accept, 0 correct, 1 reject" in summary
    assert blind_id(load_split(data / "train_b3.jsonl")[0].example_id) in sample


def test_export_says_how_many_reviews_were_ai_assisted(data, monkeypatch, capsys):
    save_split(data / "validation_b3.jsonl",
               [example("validation", 6, review_status="accepted")])
    blind_verdicts(data)
    ai_review.reveal(data)
    decisions(data, "labels_01.jsonl")
    decisions(data, "train_01.jsonl")
    ai_review.import_results(data)
    for split, quota in (("train", 3), ("validation", 1), ("test", 2)):
        monkeypatch.setitem(final_review.QUOTAS, split, quota)

    final_review.export(data, data / "splits")

    printed = capsys.readouterr().out
    assert "test: 2, " in printed and "AI-reviewed 2" in printed
    assert "AI-reviewed 0" in printed
