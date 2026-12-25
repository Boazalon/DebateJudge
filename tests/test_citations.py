import json

import pytest

from debatejudge.schema import normalize_citations, parse_judgement


def judgement(reasoning: str) -> str:
    return json.dumps({"decisive_clash": "Whether the benefit outweighs the cost.",
                       "reasoning": reasoning, "winner": "B"})


@pytest.mark.parametrize("grouped", [
    "[T1, T3]", "[T1,T3]", "[T1; T3]", "[T1 and T3]", "[T1 & T3]", "[T1, 3]", "[T1, T3, and T3]"])
def test_grouped_citations_are_expanded_the_same_way_every_time(grouped):
    expanded = normalize_citations(f"A says so {grouped}.")
    assert expanded.startswith("A says so [T1] [T3]") and "," not in expanded


@pytest.mark.parametrize("text", ["A says [T1] [T3].", "A says [T1-T3].", "A says [1, 3]."])
def test_other_text_is_left_alone(text):
    assert normalize_citations(text) == text


def test_content_is_checked_but_the_format_stays_invalid():
    raw = "A claims a harm [T1, T3]. B answers it [T2]."
    parsed = parse_judgement(judgement(raw))
    assert parsed.errors == ["citations must be written separately, like [T1] [T3]"]
    assert parsed.strict_valid is False
    assert parsed.value.reasoning == raw  # the model's own words are kept


def test_a_grouped_citation_does_not_hide_a_missing_turn():
    parsed = parse_judgement(judgement("A claims a harm [T1, T5]. B answers it [T2]."))
    assert "citation [T5] does not exist" in parsed.errors
