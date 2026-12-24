import json
import re

import pytest

from debatejudge.schema import ValidationError, parse_judgement, validate_debate


def words(n: int, word: str = "word") -> str:
    return " ".join([word] * n)


def debate_data() -> dict:
    return {
        "motion": "High schools should start no earlier than 9:00 a.m.",
        "turns": [{"speaker": s, "text": words(60)} for s in "ABAB"],
    }


def output_data(**changes) -> dict:
    data = {
        "decisive_clash": "Whether a later start actually increases how long students sleep.",
        "reasoning": "A says later starts add sleep [T1]. B argues students would go to bed later [T2].",
        "winner": "B",
    }
    return data | changes


# --- input: valid ---


def test_valid_debate_is_accepted():
    debate = validate_debate(debate_data())
    assert debate.motion.startswith("High schools")
    assert [t.speaker for t in debate.turns] == ["A", "B", "A", "B"]


@pytest.mark.parametrize("count", [50, 110])
def test_turn_length_limits_are_inclusive(count):
    data = debate_data()
    data["turns"][0]["text"] = words(count)
    validate_debate(data)


@pytest.mark.parametrize("count", [5, 25])
def test_motion_length_limits_are_inclusive(count):
    validate_debate(debate_data() | {"motion": words(count)})


# --- input: invalid, one broken rule each ---


def rejected(data, rule: str):
    with pytest.raises(ValidationError, match=rule):
        validate_debate(data)


def with_turn(index: int, **changes) -> dict:
    data = debate_data()
    data["turns"][index] |= changes
    return data


def test_three_turns_are_rejected():
    data = debate_data()
    del data["turns"][3]
    rejected(data, "exactly 4 turns")


def test_order_abba_is_rejected():
    data = debate_data()
    for turn, speaker in zip(data["turns"], "ABBA"):
        turn["speaker"] = speaker
    rejected(data, "A, B, A, B")


@pytest.mark.parametrize("count", [49, 111])
def test_turn_outside_word_limits_is_rejected(count):
    rejected(with_turn(2, text=words(count)), "T3.*50 to 110 words")


@pytest.mark.parametrize("count", [4, 26])
def test_motion_outside_word_limits_is_rejected(count):
    rejected(debate_data() | {"motion": words(count)}, "motion.*5 to 25 words")


def test_turn_without_latin_letters_is_rejected():
    rejected(with_turn(0, text=words(60, "שלום")), "T1.*English")


def test_motion_without_latin_letters_is_rejected():
    rejected(debate_data() | {"motion": words(6, "שלום")}, "motion.*English")


# --- input: malformed and incomplete ---


@pytest.mark.parametrize("data", [None, [], "debate", 7])
def test_non_object_input_is_rejected(data):
    rejected(data, "object")


@pytest.mark.parametrize("key", ["motion", "turns"])
def test_missing_top_level_key_is_rejected(key):
    data = debate_data()
    del data[key]
    rejected(data, key)


def test_extra_top_level_key_is_rejected():
    rejected(debate_data() | {"winner": "A"}, "winner")


@pytest.mark.parametrize("key", ["speaker", "text"])
def test_turn_missing_key_is_rejected(key):
    data = debate_data()
    del data["turns"][1][key]
    rejected(data, "T2")


def test_turn_with_extra_key_is_rejected():
    rejected(with_turn(1, note="x"), "T2")


@pytest.mark.parametrize("turns", [None, "ABAB", {}])
def test_turns_that_are_not_a_list_are_rejected(turns):
    rejected(debate_data() | {"turns": turns}, "4 turns")


def test_turn_that_is_not_an_object_is_rejected():
    data = debate_data()
    data["turns"][0] = "text"
    rejected(data, "T1")


@pytest.mark.parametrize("text", [None, 5, ["a"]])
def test_non_string_turn_text_is_rejected(text):
    rejected(with_turn(0, text=text), "T1.*string")


def test_non_string_motion_is_rejected():
    rejected(debate_data() | {"motion": None}, "motion.*string")


# --- output: valid ---


def test_bare_valid_json_is_strictly_valid():
    parsed = parse_judgement(json.dumps(output_data()))
    assert parsed.strict_valid
    assert parsed.errors == []
    assert parsed.value.winner == "B"


def test_surrounding_whitespace_stays_strictly_valid():
    assert parse_judgement(f"\n  {json.dumps(output_data())}\n").strict_valid


@pytest.mark.parametrize(
    "template", ["```json\n{}\n```", "Here is my verdict:\n{}", "{}\nDone."]
)
def test_wrapped_json_parses_but_is_not_strictly_valid(template):
    parsed = parse_judgement(template.replace("{}", json.dumps(output_data())))
    assert parsed.value.winner == "B"
    assert not parsed.strict_valid


def test_clock_abbreviation_does_not_split_a_sentence():
    reasoning = "A wants a 9:00 a.m. start for sleep [T1]. B says bedtimes just shift [T2]."
    assert parse_judgement(json.dumps(output_data(reasoning=reasoning))).strict_valid


def test_citations_after_the_period_are_not_extra_sentences():
    reasoning = "One. [T1] Two. [T2] Three. [T3] Four. [T4]"
    assert parse_judgement(json.dumps(output_data(reasoning=reasoning))).strict_valid


def test_citations_do_not_count_toward_the_word_limit():
    reasoning = f"Word {words(43)} [T1]. Word {words(45)} [T2]."
    assert parse_judgement(json.dumps(output_data(reasoning=reasoning))).strict_valid


# --- output: rule violations keep the value, so content can still be scored ---


@pytest.mark.parametrize(
    "changes, rule",
    [
        ({"confidence": 0.9}, "exactly the keys"),
        ({"reasoning": "A is right [T1]. A is clear [T3]."}, "from B"),
        ({"reasoning": "B is right [T2]. B is clear [T4]."}, "from A"),
        ({"reasoning": "A spoke [T1]. B spoke [T2] and [T5]."}, r"\[T5\]"),
        ({"reasoning": f"Word {words(44)} [T1]. Word {words(45)} [T2]."}, "90 words"),
        ({"reasoning": "A and B differ [T1] [T2]."}, "2 to 4 sentences"),
        ({"reasoning": "One [T1]. Two [T2]. Three. Four. Five."}, "2 to 4 sentences"),
        ({"decisive_clash": "The amount of sleep."}, "Whether"),
        ({"decisive_clash": f"Whether {words(25)}."}, "25 words"),
        ({"decisive_clash": "Whether sleep rises. Whether grades rise."}, "one sentence"),
    ],
)
def test_rule_violation_is_reported(changes, rule):
    parsed = parse_judgement(json.dumps(output_data(**changes)))
    assert not parsed.strict_valid
    assert any(re.search(rule, e) for e in parsed.errors), parsed.errors
    assert parsed.value.winner == "B"


def test_wrong_key_order_keeps_the_value_but_is_not_strictly_valid():
    data = output_data()
    reordered = {key: data[key] for key in ("winner", "decisive_clash", "reasoning")}
    parsed = parse_judgement(json.dumps(reordered))
    assert not parsed.strict_valid
    assert parsed.errors == [
        "keys must be in the order decisive_clash, reasoning, winner"
    ]
    assert parsed.value == parse_judgement(json.dumps(data)).value


# --- output: unusable, no value and no exception ---


@pytest.mark.parametrize(
    "text",
    [
        "",
        "B wins.",
        json.dumps(output_data())[:-20],
        "[1, 2]",
        "null",
        json.dumps(output_data(winner="C")),
        json.dumps(output_data(winner=None)),
        json.dumps(output_data(reasoning=["a"])),
        json.dumps(output_data(decisive_clash="")),
        json.dumps({"winner": "A"}),
        '{"winner": "A", ' + json.dumps(output_data())[1:],
        json.dumps(output_data()) + json.dumps(output_data(winner="A")),
        "[" * 100_000,
        '{"winner": ' + "[" * 100_000,
    ],
    ids=[
        "empty", "no-json", "cut-off", "array", "null", "winner-C", "winner-null",
        "reasoning-list", "empty-clash", "missing-fields", "duplicate-key",
        "two-answers", "deep-array", "deep-nested",
    ],
)
def test_unusable_output_has_no_value(text):
    parsed = parse_judgement(text)
    assert parsed.value is None
    assert not parsed.strict_valid
    assert parsed.errors
