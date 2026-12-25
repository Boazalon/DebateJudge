"""A verdict and a judgement belong to one version of a debate, and history is kept."""

import dataclasses
import json

import pytest
from pilot_fakes import turn
from test_dataset import FIRST, SECOND, prepared, reviewed, run

from debatejudge.dataset import content_version, load_split, save_split
from debatejudge.review import Files


def lines(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def decisions(path):
    return lines(path.with_name("p_decisions.jsonl"))


def verdict(path, name, winner="B"):
    return run(path, "verdict", name, "--winner", winner, "--reason", "r")


def edit(tmp_path, path, name=SECOND):
    texts = tmp_path / "turns.json"
    texts.write_text(json.dumps([turn(f"new{n}") for n in range(4)]))
    return run(path, "edit", name, "--turns", str(texts), "--note", "scope fix")


def judgement(tmp_path, winner="A"):
    file = tmp_path / "expected.json"
    file.write_text(json.dumps({
        "decisive_clash": "Whether homework improves learning enough to justify the lost time.",
        "reasoning": "A gives a mechanism for the harm [T1]. B never answers it [T2].",
        "winner": winner}))
    return str(file)


def example(path, example_id="pilot-m001-B"):
    return next(e for e in Files(path).examples() if e.example_id == example_id)


def test_the_version_depends_only_on_the_debate():
    debate = {"motion": "m", "turns": [{"speaker": "A", "text": "x"}]}
    reordered = {"turns": [{"text": "x", "speaker": "A"}], "motion": "m"}
    assert content_version(debate) == content_version(reordered)
    assert content_version(debate) != content_version(debate | {"motion": "n"})


def test_editing_returns_the_example_to_pending_without_a_verdict(tmp_path, capsys):
    path = prepared(tmp_path)
    original = path.read_bytes()
    assert verdict(path, SECOND) == 0
    assert run(path, "accept", SECOND) == 0
    assert edit(tmp_path, path) == 0
    assert reviewed(path)["pilot-m001-B"].review_status == "pending"
    assert Files(path).verdict_for(example(path)) is None
    capsys.readouterr()
    run(path, "show", SECOND)
    shown = capsys.readouterr().out
    assert "new0" in shown and "Planned" not in shown and "Expected output" not in shown
    assert path.read_bytes() == original


def test_an_edited_debate_needs_a_new_verdict_before_its_judgement(tmp_path):
    path = prepared(tmp_path)
    verdict(path, SECOND)
    edit(tmp_path, path)
    correction = ["correct", SECOND, "--note", "n", "--expected", judgement(tmp_path)]
    assert run(path, *correction) == 1
    assert run(path, "accept", SECOND) == 1
    assert verdict(path, SECOND, "A") == 0
    # The stored judgement still belongs to the earlier text.
    assert run(path, "accept", SECOND) == 1
    assert run(path, *correction) == 0
    assert reviewed(path)["pilot-m001-B"].review_status == "corrected"


def test_a_correction_cannot_carry_new_turns_and_a_judgement_at_once(tmp_path):
    path = prepared(tmp_path)
    verdict(path, SECOND)
    texts = tmp_path / "turns.json"
    texts.write_text(json.dumps([turn(f"new{n}") for n in range(4)]))
    with pytest.raises(SystemExit):
        run(path, "correct", SECOND, "--note", "n", "--expected", judgement(tmp_path),
            "--turns", str(texts))


def test_every_verdict_and_decision_is_preserved(tmp_path):
    path = prepared(tmp_path)
    verdict(path, SECOND, "B")
    run(path, "accept", SECOND)
    first_text = example(path).debate
    edit(tmp_path, path)
    verdict(path, SECOND, "A")

    verdicts = lines(path.with_name("p_verdicts.jsonl"))
    assert [v["winner"] for v in verdicts] == ["B", "A"]
    assert verdicts[0]["debate"] == first_text
    history = decisions(path)
    assert [h["action"] for h in history] == ["accepted", "edited"]
    assert history[1]["before"]["debate"] == first_text
    assert history[1]["after"]["debate"] != first_text
    source = next(e for e in load_split(path) if e.example_id == "pilot-m001-B")
    assert Files(path).verdict_for(source)["winner"] == "B"


def test_ai_assistance_is_recorded_as_given(tmp_path):
    path = prepared(tmp_path)
    verdict(path, FIRST)
    assert run(path, "--ai", "drafted by a model", "accept", FIRST) == 0
    verdict(path, SECOND)
    run(path, "accept", SECOND)
    assert [h["ai_assistance"] for h in decisions(path)] == ["drafted by a model", "not stated"]


def test_check_reports_examples_that_are_not_approved(tmp_path, capsys):
    path = prepared(tmp_path)
    verdict(path, FIRST)
    verdict(path, SECOND)
    run(path, "accept", FIRST)
    capsys.readouterr()
    assert run(path, "check") == 1
    assert f"{SECOND} is not approved (pending)" in capsys.readouterr().out


@pytest.mark.parametrize("split", ["validation", "test"])
def test_held_out_labels_refuse_ai_assistance(tmp_path, split):
    path = prepared(tmp_path)
    save_split(path, [dataclasses.replace(e, split=split) for e in load_split(path)])
    assert verdict(path, SECOND) == 1  # not stated is not the same as none
    assert run(path, "--ai", "ChatGPT", "verdict", SECOND, "--winner", "B", "--reason", "r") == 1
    assert run(path, "--ai", "none", "verdict", SECOND, "--winner", "B", "--reason", "r") == 0
    assert run(path, "accept", SECOND) == 1
    assert run(path, "--ai", "none", "accept", SECOND) == 0
