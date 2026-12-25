"""Debate examples on disk and the checks on a split (docs/design.md, section 8)."""

import hashlib
import json
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

from debatejudge.schema import ValidationError, parse_judgement, validate_debate

REVIEW_STATUSES = ("pending", "accepted", "corrected", "rejected")


@dataclass(frozen=True)
class Example:
    example_id: str
    family_id: str
    category: str
    split: str
    debate: dict  # the model input: motion and turns
    blueprint: dict  # what the writer was asked for; the judge never sees it
    expected: dict  # the training target; a review may change it
    judge_output: dict  # the blind judge's answer, never changed
    judge_agrees: bool
    writer: dict  # provenance of the request
    judge: dict
    review_status: str = "pending"
    note: str = ""
    alternative_clashes: list = field(default_factory=list)


def blind_id(example_id: str) -> str:
    """A stable name for review. The example id itself ends with the planned winner."""
    return "d-" + hashlib.sha256(f"blind:{example_id}".encode()).hexdigest()[:8]


def content_version(debate: dict) -> str:
    """Identifies the text that a verdict or a judgement was given on."""
    canonical = json.dumps(debate, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode()).hexdigest()[:12]


def load_split(path: Path) -> list[Example]:
    if not path.is_file():
        return []
    return [Example(**json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines()]


def save_split(path: Path, examples: list[Example]) -> None:
    """Replace the file in one step, so that an interruption cannot truncate it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        "".join(json.dumps(asdict(e), ensure_ascii=False) + "\n" for e in examples),
        encoding="utf-8")
    temporary.replace(path)


def check_split(examples: list[Example]) -> list[str]:
    """Broken rules of a split; an empty list means it is valid.

    Train families come in pairs with opposite winners, held-out families have one debate.
    """
    problems = [f"duplicate id {i}" for i, n in Counter(e.example_id for e in examples).items()
                if n > 1]
    debates = Counter(json.dumps(e.debate, sort_keys=True) for e in examples)
    problems += ["duplicate debate" for n in debates.values() if n > 1]

    for example in examples:
        try:
            validate_debate(example.debate)
        except ValidationError as failure:
            problems.append(f"{example.example_id}: {failure}")
        parsed = parse_judgement(json.dumps(example.expected, ensure_ascii=False))
        problems += [f"{example.example_id}: {error}" for error in parsed.errors]
        if example.review_status not in REVIEW_STATUSES:
            problems.append(f"{example.example_id}: unknown status {example.review_status}")

    for role in ("writer", "judge"):
        versions = {getattr(e, role)["prompt_version"] for e in examples}
        if len(versions) > 1:
            problems.append(f"mixed {role} prompt versions: {', '.join(sorted(versions))}")

    families: dict[str, list[Example]] = {}
    for example in examples:
        families.setdefault(example.family_id, []).append(example)
    for family_id, pair in families.items():
        if pair[0].split != "train":
            if len(pair) != 1:
                problems.append(f"family {family_id} has {len(pair)} debates, expected 1")
            continue
        if len(pair) != 2:
            problems.append(f"family {family_id} has {len(pair)} debates, expected 2")
            continue
        if {e.blueprint["intended_winner"] for e in pair} != {"A", "B"}:
            problems.append(f"family {family_id} was not planned with opposite winners")
        if len({e.expected.get("winner") for e in pair}) != 2:
            problems.append(f"family {family_id} has the same expected winner twice")
    return problems
