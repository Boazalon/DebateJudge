import dataclasses

import pytest
from pilot_fakes import FAMILY, FakeTeacher, debate_reply, judge_reply

from debatejudge.dataset import blind_id, check_split, load_split, save_split
from debatejudge.generate import generate_example, make_blueprint
from debatejudge.review import ReviewDecision, apply_review, main


def make(tmp_path, intended="A", judged="A", prefix="a"):
    client = FakeTeacher(debate_reply(prefix), judge_reply(judged))
    return generate_example(client, make_blueprint(FAMILY, intended, 1),
                            log=tmp_path / f"log-{intended}.jsonl")


def test_examples_survive_a_round_trip(tmp_path):
    examples = [make(tmp_path)]
    save_split(tmp_path / "p.jsonl", examples)
    assert load_split(tmp_path / "p.jsonl") == examples
    assert load_split(tmp_path / "missing.jsonl") == []


def test_a_clean_pair_has_no_problems(tmp_path):
    pair = [make(tmp_path), make(tmp_path, "B", "B", "b")]
    assert check_split(pair) == []


def test_problems_are_named(tmp_path):
    good, same_winner = make(tmp_path), make(tmp_path, "B", "A", "b")
    assert any("same expected winner" in p for p in check_split([good, same_winner]))
    assert any("duplicate id" in p for p in check_split([good, good]))
    short = dataclasses.replace(good, debate={"motion": FAMILY["motion"], "turns": []})
    assert any("4 turns" in p for p in check_split([short]))
    wordy = dataclasses.replace(good, expected=good.expected | {"winner": "C"})
    assert any("winner" in p for p in check_split([wordy]))


def test_held_out_splits_need_one_debate_per_family_not_a_pair(tmp_path):
    single = dataclasses.replace(make(tmp_path), split="test")
    assert check_split([single]) == []
    second = dataclasses.replace(make(tmp_path, "B", "B", "b"), split="test")
    assert any("expected 1" in p for p in check_split([single, second]))


def test_accepting_keeps_the_judgement(tmp_path):
    example = make(tmp_path)
    reviewed = apply_review(example, ReviewDecision("accepted"))
    assert (reviewed.review_status, reviewed.expected) == ("accepted", example.expected)


def test_a_correction_changes_the_expected_output_but_not_the_provenance(tmp_path):
    example = make(tmp_path, "B", "A")
    fixed = example.expected | {
        "winner": "B", "reasoning": "B answers the harm claim [T2]. A never replies [T3]."}
    reviewed = apply_review(example, ReviewDecision("corrected", "judge misread T2", fixed))
    assert reviewed.expected == fixed
    assert reviewed.judge_output == example.expected
    assert (reviewed.judge_agrees, reviewed.note) == (False, "judge misread T2")


@pytest.mark.parametrize("decision", [
    ReviewDecision("corrected", "", {}),
    ReviewDecision("corrected", "note"),
    ReviewDecision("rejected"),
    ReviewDecision("maybe"),
    ReviewDecision("accepted", expected={"winner": "B"}),
    ReviewDecision("corrected", "note", {"winner": "B"}),
])
def test_an_incomplete_decision_is_refused(tmp_path, decision):
    with pytest.raises(ValueError):
        apply_review(make(tmp_path), decision)


def prepared(tmp_path):
    """Two pending examples, the second with a judge that disagrees."""
    path = tmp_path / "p.jsonl"
    save_split(path, [make(tmp_path), make(tmp_path, "B", "A", "b")])
    return path


def run(path, *arguments):
    return main(["--file", str(path), *arguments])


def reviewed(path):
    return {e.example_id: e for e in load_split(path.with_name("p_reviewed.jsonl"))}


FIRST, SECOND = blind_id("pilot-m001-A"), blind_id("pilot-m001-B")
SECRETS = ("pilot-", "DISAGREE", "Planned", "Blind judge", "Expected output",
           "outweighs", "Whether homework", "overclaims", "weak_reason", "no_weighing",
           "wrong_target", "drops_a_point")


@pytest.mark.parametrize("command", [["list"], ["show", SECOND], ["check"], ["sheet"]])
def test_nothing_reveals_the_answer_before_a_verdict(tmp_path, capsys, caplog, command):
    path = prepared(tmp_path)
    if command == ["sheet"]:
        command += ["--out", str(tmp_path / "sheet.md")]
    run(path, *command)
    shown = capsys.readouterr().out + caplog.text
    if command[0] == "sheet":
        shown += (tmp_path / "sheet.md").read_text()
    assert not [word for word in SECRETS if word in shown]


def test_blind_ids_are_stable_and_carry_no_winner():
    assert FIRST != SECOND and FIRST == blind_id("pilot-m001-A")
    assert FIRST.startswith("d-") and "pilot" not in FIRST


@pytest.mark.parametrize("command", [["accept", SECOND], ["reject", SECOND, "--note", "x"]])
def test_no_decision_before_a_verdict(tmp_path, command):
    path = prepared(tmp_path)
    assert run(path, *command) == 1
    assert not path.with_name("p_reviewed.jsonl").exists()


def test_the_verdict_unblinds_and_cannot_be_changed(tmp_path, capsys):
    path = prepared(tmp_path)
    assert run(path, "verdict", SECOND, "--winner", "B", "--reason", "A never answers") == 0
    assert run(path, "verdict", SECOND, "--winner", "A", "--reason", "changed my mind") == 1
    capsys.readouterr()
    run(path, "show", SECOND)
    shown = capsys.readouterr().out
    assert "pilot-m001-B" in shown and "DISAGREE" in shown and "Your blind verdict:** B" in shown
    run(path, "show", FIRST)
    assert "Planned" not in capsys.readouterr().out


@pytest.mark.parametrize("verdict", [["--winner", "C", "--reason", "x"],
                                     ["--winner", "A", "--reason", "  "]])
def test_an_incomplete_verdict_is_refused(tmp_path, verdict):
    path = prepared(tmp_path)
    try:
        assert run(path, "verdict", FIRST, *verdict) == 1
    except SystemExit as stop:
        assert stop.code == 2
    assert not path.with_name("p_verdicts.jsonl").exists()


def test_decisions_go_to_a_copy_and_the_original_is_untouched(tmp_path):
    path = prepared(tmp_path)
    original = path.read_bytes()
    run(path, "verdict", SECOND, "--winner", "B", "--reason", "r")
    assert run(path, "reject", SECOND, "--note", "weak") == 0
    assert path.read_bytes() == original
    assert [e.review_status for e in reviewed(path).values()] == ["pending", "rejected"]


def test_blind_then_walk(tmp_path, monkeypatch, capsys):
    path = prepared(tmp_path)
    original = path.read_bytes()
    answers = iter(["A", "B never answers", "k", "B", "A never answers", "k"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert run(path, "blind") == 0
    assert "pilot-" not in capsys.readouterr().out
    order = sorted(["pilot-m001-A", "pilot-m001-B"], key=blind_id)
    edits = {"pilot-m001-A": ["a", "n"], "pilot-m001-B": [
        "c", "n", "B", "", "B answers the harm [T2]. A never replies [T3].", "why"]}
    answers = iter([line for i in order for line in edits[i]])
    assert run(path, "walk") == 0
    result = reviewed(path)
    assert result["pilot-m001-A"].review_status == "accepted"
    assert result["pilot-m001-B"].expected["winner"] == "B"
    assert path.read_bytes() == original
