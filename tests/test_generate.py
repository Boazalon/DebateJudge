import json

import pytest
from pilot_fakes import FAMILY, FakeTeacher, debate_reply, judge_reply

from debatejudge.dataset import load_split
from debatejudge.generate import (
    FLAWS,
    JUDGE_PROMPT,
    SHORTFALLS,
    WRITER_PROMPT,
    LEDGER_PATH,
    MAX_ATTEMPTS,
    MAX_COST,
    GenerationError,
    estimate_cost,
    generate_example,
    make_blueprint,
    pilot_blueprints,
    run_generation,
    select_families,
    writer_version,
)
from debatejudge.prompt import SYSTEM_PROMPT_PATH as STUDENT_PROMPT
from debatejudge.teacher import BudgetExhausted, Unavailable


def blueprint(winner="A"):
    return make_blueprint(FAMILY, winner, seed=1)


def test_a_blueprint_is_reproducible_and_keeps_the_intended_winner():
    assert blueprint("B") == blueprint("B")
    assert blueprint("B").intended_winner == "B"
    assert blueprint().flaw and blueprint().margin in ("clear", "close")


def test_writer_and_judge_are_separate_requests_and_the_judge_sees_no_blueprint(tmp_path):
    client = FakeTeacher(debate_reply(), judge_reply("A"))
    plan = blueprint("B")
    example = generate_example(client, plan, log=tmp_path / "log.jsonl")

    (writer, writer_options), (judge, judge_options) = client.calls
    assert plan.flaw in writer[-1]["content"]
    assert len(judge) == 2
    assert set(json.loads(judge[-1]["content"])) == {"motion", "turns"}
    seen_by_judge = json.dumps(judge)
    assert plan.flaw not in seen_by_judge and "intended" not in seen_by_judge.lower()
    assert (writer_options["reasoning"], judge_options["reasoning"]) == (False, True)
    assert example.review_status == "pending"
    assert example.writer["request_id"] != example.judge["request_id"]
    assert example.judge["prompt_version"] and example.writer["provider"] == "PrimeIntellect"


def test_a_disagreement_is_kept_for_review(tmp_path):
    client = FakeTeacher(debate_reply(), judge_reply("A"))
    example = generate_example(client, blueprint("B"), log=tmp_path / "log.jsonl")
    assert (example.judge_agrees, example.expected["winner"]) == (False, "A")
    assert example.blueprint["intended_winner"] == "B"
    assert example.review_status == "pending"


@pytest.mark.parametrize("bad", [
    "not json",
    debate_reply(words=(40, 60, 60, 60)),
    debate_reply(words=(100, 60, 100, 60)),  # one side far longer than the other
    json.dumps({"turns": ["As instructed, " + "reason " * 60] * 4}),
])
def test_a_bad_debate_is_retried_with_the_broken_rule(tmp_path, bad):
    client = FakeTeacher(bad, debate_reply(), judge_reply())
    generate_example(client, blueprint(), log=tmp_path / "log.jsonl")
    assert len(client.calls) == 3
    assert "broke these rules" in client.calls[1][0][-1]["content"]


def test_a_judgement_that_is_not_strictly_valid_is_retried(tmp_path):
    client = FakeTeacher(debate_reply(), "```json\n" + judge_reply() + "\n```", judge_reply())
    generate_example(client, blueprint(), log=tmp_path / "log.jsonl")
    assert len(client.calls) == 3


def test_a_response_is_retried_at_most_twice_even_across_runs(tmp_path):
    log = tmp_path / "log.jsonl"
    client = FakeTeacher("no", "no", "no", debate_reply())
    with pytest.raises(GenerationError):
        generate_example(client, blueprint(), log=log)
    assert len(client.calls) == 3
    again = FakeTeacher(debate_reply(), judge_reply())
    with pytest.raises(GenerationError):
        generate_example(again, blueprint(), log=log)
    assert again.calls == []


@pytest.mark.parametrize("stop", [Unavailable("rate limit"), BudgetExhausted("cap")])
def test_a_stopped_run_resumes_without_duplicating_or_losing(tmp_path, stop):
    log, path = tmp_path / "log.jsonl", tmp_path / "pilot.jsonl"
    plans = [blueprint("A"), blueprint("B")]
    first = FakeTeacher(debate_reply("a"), judge_reply("A"), debate_reply("b"), stop)
    with pytest.raises(type(stop)):
        run_generation(first, plans, log=log, path=path)
    assert [e.example_id for e in load_split(path)] == ["pilot-m001-A"]

    second = FakeTeacher(judge_reply("B"))
    assert run_generation(second, plans, log=log, path=path) == []
    assert len(second.calls) == 1  # the paid debate b is reused
    assert [e.example_id for e in load_split(path)] == ["pilot-m001-A", "pilot-m001-B"]


def test_reviewed_examples_are_never_overwritten(tmp_path):
    log, path = tmp_path / "log.jsonl", tmp_path / "pilot.jsonl"
    run_generation(FakeTeacher(debate_reply(), judge_reply()), [blueprint()], log=log, path=path)
    path.write_text(path.read_text().replace('"pending"', '"accepted"'))
    client = FakeTeacher()
    run_generation(client, [blueprint()], log=log, path=path)
    assert client.calls == [] and load_split(path)[0].review_status == "accepted"


def test_a_limit_stops_after_that_many_new_examples(tmp_path):
    client = FakeTeacher(debate_reply("a"), judge_reply())
    run_generation(client, [blueprint("A"), blueprint("B")], log=tmp_path / "l",
              path=tmp_path / "p", limit=1)
    assert len(load_split(tmp_path / "p")) == 1


def test_a_failed_example_does_not_block_the_others(tmp_path):
    client = FakeTeacher("no", "no", "no", debate_reply("b"), judge_reply("B"))
    failed = run_generation(client, [blueprint("A"), blueprint("B")], log=tmp_path / "l",
                       path=tmp_path / "p")
    assert failed == ["pilot-m001-A"]
    assert [e.example_id for e in load_split(tmp_path / "p")] == ["pilot-m001-B"]


def test_a_debate_that_repeats_an_earlier_one_is_rejected(tmp_path):
    client = FakeTeacher(debate_reply("a"), judge_reply(), debate_reply("a"),
                         debate_reply("b"), judge_reply("B"))
    run_generation(client, [blueprint("A"), blueprint("B")], log=tmp_path / "l", path=tmp_path / "p")
    assert len(client.calls) == 5


def row(family_id, split, status="accepted", category="education"):
    return {"motion_id": family_id, "family_id": family_id, "category": category,
            "motion": "Schools should abolish all forms of homework.", "split": split,
            "review_status": status, "note": "", "hold": ""}


@pytest.mark.parametrize("bad", [row("m003", "test"), row("m003", "validation"),
                                 row("m003", "reserve"), row("m003", "train", "pending")])
def test_only_approved_train_families_can_be_selected(bad):
    with pytest.raises(ValueError, match="m003"):
        select_families([row("m001", "train"), bad], ("m001", "m003"))


def test_the_pilot_is_twelve_debates_with_opposite_winners():
    families = [FAMILY | {"family_id": f"m{n}"} for n in range(6)]
    plans = pilot_blueprints(families)
    assert len(plans) == 12
    for family in families:
        winners = {p.intended_winner for p in plans if p.family_id == family["family_id"]}
        assert winners == {"A", "B"}


def test_the_worst_case_of_every_allowed_attempt_fits_the_approved_cap():
    families = [FAMILY | {"family_id": f"m{n}"} for n in range(6)]
    estimate = estimate_cost(pilot_blueprints(families))
    assert estimate[f"{MAX_ATTEMPTS}_attempts_max"] <= MAX_COST == 0.10
    assert MAX_ATTEMPTS == 32 and LEDGER_PATH.name == "stage3_usage.jsonl"


GROUPED = judge_reply().replace("[T1]", "[T1, T3]")


def test_a_grouped_citation_is_normalized_without_another_request(tmp_path):
    log = tmp_path / "log.jsonl"
    client = FakeTeacher(debate_reply(), GROUPED)
    example = generate_example(client, blueprint(), log=log)
    assert len(client.calls) == 2
    assert "[T1] [T3]" in example.expected["reasoning"]
    assert "[T1, T3]" in example.judge_output["reasoning"]
    assert example.judge["strict_valid"] is False
    assert json.loads(log.read_text().splitlines()[-1])["reply"] == GROUPED


def test_a_change_to_the_shortfall_instructions_changes_the_writer_version(monkeypatch):
    before = writer_version()
    monkeypatch.setitem(SHORTFALLS["weak_reason"], "A", "something else")
    assert writer_version() != before


def test_every_flaw_says_where_it_must_show_for_either_loser():
    assert set(SHORTFALLS) == set(FLAWS)
    for flaw in SHORTFALLS.values():
        assert "T1" in flaw["A"] or "T3" in flaw["A"]
        assert "T2" in flaw["B"]  # A can only answer what B shows before T3


def test_the_prompts_state_the_scope_and_rebuttal_rules():
    writer, judge = (p.read_text() for p in (WRITER_PROMPT, JUDGE_PROMPT))
    for prompt in (writer, judge):
        assert "exactly as worded" in prompt
    rule = "A new independent argument in T4 gets no credit"
    assert rule in judge and rule in STUDENT_PROMPT.read_text()
    assert "assertion without a reason" in judge
