"""The follow-up experiment: frozen inputs, bounded stages and predefined criteria (offline)."""

import json
import shutil
from pathlib import Path

import pytest
from pilot_fakes import FakeTeacher, debate_reply, judge_reply

from debatejudge import experiment as ex
from debatejudge.dataset import Example, blind_id, load_split, save_split
from debatejudge.review import Files
from debatejudge.schema import validate_debate

REAL = Path(__file__).resolve().parents[1] / "data"


def pilot_example(example_id: str) -> Example:
    turns = [{"speaker": s, "text": f"{example_id} turn{n} " + "reason " * 60}
             for n, s in enumerate("ABAB", 1)]
    return Example(
        example_id=example_id, family_id=example_id.split("-")[1], category="c", split="train",
        debate={"motion": "Schools should abolish all forms of homework.", "turns": turns},
        blueprint={"intended_winner": "A"}, expected={}, judge_output={}, judge_agrees=True,
        writer={}, judge={})


@pytest.fixture
def paths(tmp_path):
    paths = ex.Paths(tmp_path)
    ids = [f"pilot-{f}-{w}" for f in ("m001", "m019", "m033", "m060", "m114", "m147")
           for w in "AB"]
    save_split(paths.pilot, [pilot_example(i) for i in ids])
    for name in ex.EVIDENCE:
        if not (tmp_path / name).exists():
            (tmp_path / name).write_text("evidence\n", encoding="utf-8")
    shutil.copy(REAL / "exp1_controls.jsonl", paths.controls)
    ex.freeze(paths)
    return paths


def give_old_verdicts(paths, winner="A"):
    for item in ex.old_items(paths):
        Files(paths.pilot).record_verdict(item, winner, "reason")


def give_new_verdicts(paths, overrides=()):
    planned = {b.example_id: b.intended_winner for b in ex.new_blueprints()}
    for item in ex.new_items(paths):
        winner = planned[item.example_id]
        if item.example_id in overrides:
            winner = "A" if winner == "B" else "B"
        Files(paths.new).record_verdict(item, winner, "reason")


def assess_all(paths, stage, passed=True):
    for name in ex.assessment_ids(paths, stage):
        ex.assess(paths, stage, blind_id(name), passed, "checked", "tester")


def control_script():
    winners = {c["example_id"]: c["expected_winner"] for c in ex.load_controls_from(REAL)}
    return [judge_reply(winners[call.example_id]) for call in ex.calls("controls")]


def writer_script():
    return [debate_reply(f"new{n}") for n in range(6)]


def pass_controls_and_rejudge(paths):
    give_old_verdicts(paths)
    ex.run_stage(FakeTeacher(*control_script()), paths, "controls")
    assess_all(paths, "controls")
    ex.run_stage(FakeTeacher(*[judge_reply("A")] * 6), paths, "rejudge")
    assess_all(paths, "rejudge")


# Frozen inputs

def test_controls_are_valid_debates_that_differ_only_in_t4():
    rebuttal, new_argument = ex.load_controls_from(REAL)
    for control in (rebuttal, new_argument):
        validate_debate(control["debate"])
    assert rebuttal["debate"]["motion"] == new_argument["debate"]["motion"]
    assert rebuttal["debate"]["turns"][:3] == new_argument["debate"]["turns"][:3]
    assert rebuttal["debate"]["turns"][3] != new_argument["debate"]["turns"][3]
    assert (rebuttal["expected_winner"], new_argument["expected_winner"]) == ("B", "A")


def test_planned_calls_fit_the_approved_limits():
    assert sum(len(ex.calls(s)) for s in ex.STAGES) == 26
    assert (ex.MAX_ATTEMPTS, ex.MAX_COST) == (32, 0.07)
    assert ex.worst_case() <= ex.MAX_COST


def test_new_debates_are_balanced_and_use_train_families():
    blueprints = ex.new_blueprints()
    assert len({b.example_id for b in blueprints}) == 6
    assert all(b.example_id.startswith("exp1-") for b in blueprints)
    assert sorted(b.intended_winner for b in blueprints) == list("AAABBB")


def test_old_items_are_the_six_announced_ids(paths):
    real = {blind_id(e.example_id) for e in load_split(REAL / "pilot.jsonl")}
    assert set(ex.OLD_IDS) <= real
    assert len(ex.OLD_IDS) == 6


def test_freeze_happens_once(paths):
    with pytest.raises(ValueError, match="already frozen"):
        ex.freeze(paths)


@pytest.mark.parametrize("name", ["exp1_controls.jsonl", "pilot.jsonl", "stage3_usage.jsonl"])
def test_a_changed_input_stops_the_experiment(paths, name):
    give_old_verdicts(paths)
    with (paths.data / name).open("a", encoding="utf-8") as file:
        file.write("\n")
    teacher = FakeTeacher(*control_script())
    with pytest.raises(ValueError, match="frozen"):
        ex.run_stage(teacher, paths, "controls")
    assert not teacher.calls


def test_a_changed_criterion_stops_the_experiment(paths, monkeypatch):
    give_old_verdicts(paths)
    monkeypatch.setitem(ex.REQUIRED_AGREEMENT, "rejudge", 3)
    with pytest.raises(ValueError, match="frozen"):
        ex.run_stage(FakeTeacher(), paths, "controls")


# Gates

def test_no_inference_before_the_six_old_verdicts(paths):
    teacher = FakeTeacher(*control_script())
    with pytest.raises(ValueError, match="verdict"):
        ex.run_stage(teacher, paths, "controls")
    assert not teacher.calls


def test_stages_run_in_order_and_wait_for_assessment(paths):
    give_old_verdicts(paths)
    with pytest.raises(ValueError, match="controls"):
        ex.run_stage(FakeTeacher(), paths, "rejudge")
    ex.run_stage(FakeTeacher(*control_script()), paths, "controls")
    assert ex.stage_status(paths, "controls") == "awaiting assessment"
    with pytest.raises(ValueError, match="controls"):
        ex.run_stage(FakeTeacher(), paths, "rejudge")
    assess_all(paths, "controls")
    assert ex.stage_status(paths, "controls") == "passed"


def test_a_wrong_control_stops_at_once(paths):
    give_old_verdicts(paths)
    first = ex.calls("controls")[0]
    wrong = "A" if ex.expected_winner(paths, first.example_id) == "B" else "B"
    teacher = FakeTeacher(judge_reply(wrong), judge_reply(), judge_reply(), judge_reply())
    ex.run_stage(teacher, paths, "controls")
    assert len(teacher.calls) == 1
    assert ex.stage_status(paths, "controls") == "failed"
    with pytest.raises(ValueError, match="failed"):
        ex.run_stage(FakeTeacher(), paths, "controls")


def test_a_failed_assessment_blocks_the_next_stage(paths):
    give_old_verdicts(paths)
    ex.run_stage(FakeTeacher(*control_script()), paths, "controls")
    assess_all(paths, "controls", passed=False)
    assert ex.stage_status(paths, "controls") == "failed"
    with pytest.raises(ValueError, match="controls"):
        ex.run_stage(FakeTeacher(), paths, "rejudge")


def test_an_assessment_cannot_be_changed(paths):
    give_old_verdicts(paths)
    ex.run_stage(FakeTeacher(*control_script()), paths, "controls")
    assess_all(paths, "controls", passed=False)
    with pytest.raises(ValueError, match="already"):
        assess_all(paths, "controls")


def test_two_disagreements_stop_the_rejudge(paths):
    give_old_verdicts(paths, "A")
    ex.run_stage(FakeTeacher(*control_script()), paths, "controls")
    assess_all(paths, "controls")
    teacher = FakeTeacher(*[judge_reply("B")] * 6)
    ex.run_stage(teacher, paths, "rejudge")
    assert len(teacher.calls) == 2
    assert ex.stage_status(paths, "rejudge") == "failed"


def test_an_unusable_answer_three_times_fails_the_stage(paths):
    give_old_verdicts(paths)
    teacher = FakeTeacher("no", "no", "no")
    ex.run_stage(teacher, paths, "controls")
    assert ex.stage_status(paths, "controls") == "failed"


def test_a_finished_stage_sends_nothing_again(paths):
    give_old_verdicts(paths)
    ex.run_stage(FakeTeacher(*control_script()), paths, "controls")
    teacher = FakeTeacher()
    ex.run_stage(teacher, paths, "controls")
    assert not teacher.calls


def test_new_judging_waits_for_verdicts_on_the_new_debates(paths):
    pass_controls_and_rejudge(paths)
    ex.run_stage(FakeTeacher(*writer_script()), paths, "write")
    assess_all(paths, "write")
    assert ex.stage_status(paths, "write") == "awaiting verdicts"
    teacher = FakeTeacher()
    with pytest.raises(ValueError, match="write"):
        ex.run_stage(teacher, paths, "judge-new")
    assert not teacher.calls


def test_writer_missing_the_plan_fails(paths):
    pass_controls_and_rejudge(paths)
    ex.run_stage(FakeTeacher(*writer_script()), paths, "write")
    assess_all(paths, "write")
    give_new_verdicts(paths, overrides=[b.example_id for b in ex.new_blueprints()][:2])
    assert ex.stage_status(paths, "write") == "failed"


def test_a_complete_run_keeps_new_examples_pending_and_evidence_unchanged(paths):
    before = {name: (paths.data / name).read_bytes() for name in ex.EVIDENCE}
    pass_controls_and_rejudge(paths)
    ex.run_stage(FakeTeacher(*writer_script()), paths, "write")
    assess_all(paths, "write")
    give_new_verdicts(paths)
    planned = {b.example_id: b.intended_winner for b in ex.new_blueprints()}
    script = [judge_reply(planned[c.example_id]) for c in ex.calls("judge-new")]
    ex.run_stage(FakeTeacher(*script), paths, "judge-new")
    assess_all(paths, "judge-new")
    repeats = [judge_reply(ex.first_winner(paths, c.example_id)) for c in ex.calls("repeats", paths)]
    teacher = FakeTeacher(*repeats)
    ex.run_stage(teacher, paths, "repeats")
    assess_all(paths, "repeats")

    assert [ex.stage_status(paths, s) for s in ex.STAGES] == ["passed"] * 5
    examples = load_split(paths.new)
    assert len(examples) == 6
    assert {e.review_status for e in examples} == {"pending"}
    assert before == {name: (paths.data / name).read_bytes() for name in ex.EVIDENCE}
    seeds = {options["seed"] for _, options in teacher.calls}
    assert seeds == {ex.REPEAT_SEED}


def test_status_reveals_nothing_about_new_debates_before_verdicts(paths, capsys):
    pass_controls_and_rejudge(paths)
    ex.run_stage(FakeTeacher(*writer_script()), paths, "write")
    ex.print_status(paths)
    ex.print_stage(paths, "write")
    shown = capsys.readouterr().out
    assert "exp1-m" not in shown and "Planned" not in shown


def test_requests_and_verdicts_live_in_their_own_files(paths):
    give_old_verdicts(paths)
    ex.run_stage(FakeTeacher(*control_script()), paths, "controls")
    records = [json.loads(line) for line in paths.log.read_text().splitlines()]
    assert len(records) == 4
    assert paths.log.name == "exp1_requests.jsonl"
    assert paths.ledger.name == "exp1_usage.jsonl"
