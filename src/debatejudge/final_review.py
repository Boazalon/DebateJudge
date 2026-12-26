"""The final review, in generation order, until each split has enough approved debates.

Train takes one pass: check the debate, then accept, correct or reject. Validation and test take
the reviewer's own verdict first, without AI help. A skipped debate stays undecided and blocks
the export, so that no held-out example is passed over for being hard.
"""

import argparse
import hashlib
import logging
from collections import Counter
from pathlib import Path

from debatejudge.completion import EXCLUDED, SOURCES, isolation
from debatejudge.dataset import Example, load_split, save_split
from debatejudge.logging_setup import setup_logging
from debatejudge.review import HELD_OUT, ROOT, Files, _ask_decision, render

QUOTAS = {"train": 100, "validation": 20, "test": 30}
BALANCE = (0.4, 0.6)  # share of either winner; reported, a label is never changed for it
APPROVED = ("accepted", "corrected")

log = logging.getLogger(__name__)


def in_order(files: Files) -> list[Example]:
    """The examples with their decisions applied, in generation order."""
    current = {e.example_id: e for e in files.examples()}
    return [current[e.example_id] for e in load_split(files.source)]


def _all(data: Path, split: str) -> list[tuple[Files, Example]]:
    return [(files, example) for name in SOURCES[split]
            for files in [Files(data / name)] for example in in_order(files)
            if example.family_id not in EXCLUDED]


def _collect_verdict(files: Files, example: Example, ai: str) -> bool:
    """The blind step. False if the reviewer skips."""
    print(render(example, None))
    winner = input("winner [A/B], s to skip, q to quit: ").strip().upper()
    if winner == "Q":
        raise KeyboardInterrupt
    if winner == "S":
        return False
    files.record_verdict(example, winner, input("reason: "), ai=ai)
    return True


def _decide(files: Files, example: Example, ai: str, blind_first: bool) -> Example:
    """Ask until the example is decided or skipped, and return it as it is then."""
    while True:
        try:
            if blind_first and not files.verdict_for(example):
                if not _collect_verdict(files, example, ai):
                    return example
            print(render(example, files.verdict_for(example), files.edited(example),
                         one_pass=not blind_first))
            decision = _ask_decision(example, ask_t4=False)
            if decision is None:
                return example
            files.decide(example, decision, ai, one_pass=not blind_first)
            return next(e for e in files.examples() if e.example_id == example.example_id)
        except ValueError as failure:
            print(f"not saved: {failure}")


def review(data: Path, split: str, ai: str) -> None:
    blind_first = split in HELD_OUT
    if blind_first and ai.strip().lower() != "none":
        raise ValueError(f"{split} labels must be made without AI help: pass --ai none")
    approved = 0
    try:
        for files, example in _all(data, split):
            if approved >= QUOTAS[split]:
                break
            if example.review_status == "pending":
                print(f"\n--- {split}: {approved} of {QUOTAS[split]} approved ---")
                example = _decide(files, example, ai, blind_first)
            approved += example.review_status in APPROVED
    except (KeyboardInterrupt, EOFError):
        print()
    print(f"{split}: {approved} of {QUOTAS[split]} approved")


def take(data: Path, split: str) -> list[Example]:
    """The first approved debates of a split, up to its quota."""
    chosen = []
    for _, example in _all(data, split):
        if len(chosen) == QUOTAS[split]:
            break
        if example.review_status == "pending":
            raise ValueError(f"{split}: an undecided debate comes before the quota is reached")
        if example.review_status in APPROVED:
            chosen.append(example)
    if len(chosen) < QUOTAS[split]:
        raise ValueError(f"{split}: {len(chosen)} of {QUOTAS[split]} approved")
    return chosen


def _balance(examples: list[Example]) -> str:
    winners = Counter(e.expected["winner"] for e in examples)
    share = winners["A"] / len(examples) if examples else 0
    inside = BALANCE[0] <= share <= BALANCE[1]
    return f"A {winners['A']}, B {winners['B']}" + ("" if inside else " (outside 40-60%)")


def status(data: Path) -> None:
    for split, quota in QUOTAS.items():
        examples = [e for _, e in _all(data, split)]
        approved = [e for e in examples if e.review_status in APPROVED]
        counts = Counter(e.review_status for e in examples)
        print(f"{split}: {len(approved)} of {quota} approved, {counts['pending']} pending, "
              f"{counts['rejected']} rejected; {_balance(approved)}")


def export(data: Path, out: Path) -> None:
    """Write the three splits. Nothing is written unless all of them are ready."""
    splits = {split: take(data, split) for split in QUOTAS}
    if problems := isolation([e for examples in splits.values() for e in examples]):
        raise ValueError("; ".join(problems))
    for split, examples in splits.items():
        path = out / f"{split}.jsonl"
        save_split(path, examples)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        by_model = sum(e.note.startswith("AI review") for e in examples)
        print(f"{split}: {len(examples)}, {_balance(examples)}, AI-reviewed {by_model}, "
              f"sha256 {digest}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m debatejudge.final_review",
        description="Review until 100 train, 20 validation and 30 test debates are approved.")
    parser.add_argument("command", choices=[*QUOTAS, "status", "export"])
    parser.add_argument("--ai", help="AI help with this review; 'none' for validation and test")
    arguments = parser.parse_args(argv)
    if arguments.command in QUOTAS and not arguments.ai:
        parser.error("state the AI help: --ai none, or --ai \"<tool and use>\"")
    setup_logging()
    data = ROOT / "data"
    try:
        if arguments.command == "status":
            status(data)
        elif arguments.command == "export":
            export(data, data / "splits")
        else:
            review(data, arguments.command, arguments.ai)
    except (ValueError, OSError) as failure:
        log.error("not done: %s", failure)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
