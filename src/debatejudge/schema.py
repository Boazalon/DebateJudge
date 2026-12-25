"""Input and output contracts of the judge (docs/design.md, sections 4 and 5)."""

import json
import re
from dataclasses import dataclass

SPEAKER_ORDER = ["A", "B", "A", "B"]
MOTION_WORDS = (5, 25)
TURN_WORDS = (50, 110)
CLASH_MAX_WORDS = 25
REASONING_MAX_WORDS = 90
REASONING_SENTENCES = (2, 4)
OUTPUT_KEYS = ("decisive_clash", "reasoning", "winner")
GROUPED_CITATION_ERROR = "citations must be written separately, like [T1] [T3]"

_LATIN = re.compile(r"[A-Za-z]")
_CITATION = re.compile(r"\s*\[T(\d+)\]")
# "[T1, T3]" and the like. Ranges such as [T1-T3] are ambiguous and stay as they are.
_GROUPED = re.compile(r"\[T\d+(?:\s*(?:,\s*and\b|,|;|&|\band\b)\s*T?\d+)+\]")
# A sentence ends at .!? only when a capital or digit follows, so "9:00 a.m. start" stays whole.
_SENTENCE_END = re.compile(r"""[.!?]["')\]]*\s+(?=["'(]?[A-Z0-9])""")


class ValidationError(ValueError):
    """A debate breaks an input rule; the message names the rule."""


@dataclass(frozen=True)
class Turn:
    speaker: str
    text: str


@dataclass(frozen=True)
class Debate:
    motion: str
    turns: tuple[Turn, ...]


@dataclass(frozen=True)
class Judgement:
    decisive_clash: str
    reasoning: str
    winner: str


@dataclass(frozen=True)
class ParsedJudgement:
    value: Judgement | None
    strict_valid: bool
    errors: list[str]


def _require_keys(data: object, keys: tuple[str, ...], where: str) -> None:
    if not isinstance(data, dict):
        raise ValidationError(f"{where} must be an object")
    if missing := [key for key in keys if key not in data]:
        raise ValidationError(f"{where} is missing: {', '.join(missing)}")
    if extra := [str(key) for key in data if key not in keys]:
        raise ValidationError(f"{where} has unexpected keys: {', '.join(extra)}")


def _require_text(value: object, limits: tuple[int, int], where: str) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"{where} must be a string")
    if not _LATIN.search(value):
        raise ValidationError(f"{where} must be in English")
    low, high = limits
    if not low <= (count := len(value.split())) <= high:
        raise ValidationError(f"{where} must have {low} to {high} words, got {count}")
    return value


def validate_debate(data: dict) -> Debate:
    """Return the debate, or raise ValidationError naming the first broken rule."""
    _require_keys(data, ("motion", "turns"), "debate")
    motion = _require_text(data["motion"], MOTION_WORDS, "motion")

    raw_turns = data["turns"]
    if not isinstance(raw_turns, list) or len(raw_turns) != len(SPEAKER_ORDER):
        raise ValidationError("a debate needs exactly 4 turns")
    for number, turn in enumerate(raw_turns, 1):
        _require_keys(turn, ("speaker", "text"), f"T{number}")
    if [turn["speaker"] for turn in raw_turns] != SPEAKER_ORDER:
        raise ValidationError("speakers must be in the order A, B, A, B")

    turns = tuple(
        Turn(turn["speaker"], _require_text(turn["text"], TURN_WORDS, f"T{number}"))
        for number, turn in enumerate(raw_turns, 1)
    )
    return Debate(motion, turns)


class _Object(dict):
    """A decoded JSON object that remembers whether a key was repeated."""

    def __init__(self, pairs: list[tuple[str, object]]):
        super().__init__(pairs)
        self.has_duplicate_keys = len(self) != len(pairs)


def _find_objects(text: str) -> list[tuple[_Object, str]]:
    """Every top-level JSON object in the text, with the exact substring it came from."""
    decoder = json.JSONDecoder(object_pairs_hook=_Object)
    found = []
    start = text.find("{")
    while start != -1:
        try:
            value, end = decoder.raw_decode(text, start)
        except (ValueError, RecursionError):
            end = start + 1
        else:
            found.append((value, text[start:end]))
        start = text.find("{", end)
    return found


def normalize_citations(text: str) -> str:
    """Grouped citations written out one by one: "[T1, T3]" becomes "[T1] [T3]"."""
    return _GROUPED.sub(lambda m: " ".join(f"[T{n}]" for n in re.findall(r"\d+", m[0])), text)


def _count_sentences(text: str) -> int:
    return len(_SENTENCE_END.split(_CITATION.sub("", text).strip()))


def _rule_errors(value: Judgement) -> list[str]:
    errors = []
    clash, reasoning = value.decisive_clash, normalize_citations(value.reasoning)
    if reasoning != value.reasoning:  # a format error; the content rules see the expansion
        errors.append(GROUPED_CITATION_ERROR)

    if not clash.startswith("Whether "):
        errors.append('decisive_clash must start with "Whether"')
    if len(clash.split()) > CLASH_MAX_WORDS:
        errors.append(f"decisive_clash is longer than {CLASH_MAX_WORDS} words")
    if _count_sentences(clash) != 1:
        errors.append("decisive_clash must be one sentence")

    if len(_CITATION.sub("", reasoning).split()) > REASONING_MAX_WORDS:
        errors.append(f"reasoning is longer than {REASONING_MAX_WORDS} words")
    low, high = REASONING_SENTENCES
    if not low <= _count_sentences(reasoning) <= high:
        errors.append(f"reasoning must have {low} to {high} sentences")

    cited = [int(number) for number in _CITATION.findall(reasoning)]
    errors += [f"citation [T{n}] does not exist" for n in cited if not 1 <= n <= 4]
    for speaker, turns in (("A", {1, 3}), ("B", {2, 4})):
        if not turns.intersection(cited):
            errors.append(f"reasoning cites no turn from {speaker}")
    return errors


def _unusable(reason: str) -> ParsedJudgement:
    return ParsedJudgement(value=None, strict_valid=False, errors=[reason])


def parse_judgement(text: str) -> ParsedJudgement:
    """Parse model output without raising.

    `value` is set whenever one unambiguous answer can be extracted, even if it
    breaks a length or citation rule, so that content and format are scored
    separately. `strict_valid` means bare JSON that follows every rule.
    """
    answers = [(obj, raw) for obj, raw in _find_objects(text) if "winner" in obj]
    if not answers:
        return _unusable("no JSON object with a winner")
    data, raw = answers[0]
    if any(obj.has_duplicate_keys for obj, _ in answers):
        return _unusable("a key is repeated")
    if any(obj != data for obj, _ in answers):
        return _unusable("more than one different answer")
    if not all(isinstance(data.get(key), str) and data[key].strip() for key in OUTPUT_KEYS):
        return _unusable("all three fields must be non-empty strings")
    if data["winner"] not in ("A", "B"):
        return _unusable('winner must be "A" or "B"')

    value = Judgement(data["decisive_clash"], data["reasoning"], data["winner"])
    errors = []
    if raw != text.strip():
        errors.append("output is not bare JSON")
    if set(data) != set(OUTPUT_KEYS):
        errors.append(f"output must have exactly the keys {', '.join(OUTPUT_KEYS)}")
    elif tuple(data) != OUTPUT_KEYS:
        errors.append(f"keys must be in the order {', '.join(OUTPUT_KEYS)}")
    errors += _rule_errors(value)
    return ParsedJudgement(value=value, strict_valid=not errors, errors=errors)
