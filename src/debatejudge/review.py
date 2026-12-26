"""Human review of each debate and its expected judgement.

The review is blind first: nothing that reveals a winner is shown for an example until the
reviewer has recorded an own verdict on it. A verdict belongs to one version of a debate: an
edited debate waits for a new one. The generated file is never written; decisions go to a copy
next to it, and every verdict and decision is also appended to a history that is never rewritten.
"""

import argparse
import dataclasses
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from debatejudge.dataset import (
    Example,
    blind_id,
    check_split,
    content_version,
    load_split,
    save_split,
)
from debatejudge.logging_setup import setup_logging
from debatejudge.schema import OUTPUT_KEYS, parse_judgement, validate_debate

ROOT = Path(__file__).resolve().parents[2]
DATA_PATH = ROOT / "data" / "pilot.jsonl"

NOT_STATED = "not stated"
# Their labels are the reference of the final comparison: the reviewer's alone.
HELD_OUT = ("validation", "test")
# What a speaker did to the motion, by the key the reviewer types.
SCOPES = {"k": "kept", "n": "narrowed", "w": "widened"}

log = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _append(path: Path, entry: dict) -> None:
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _require_independence(example, ai: str, delegated: bool = False) -> None:
    """Held-out labels are the reviewer's alone, unless the owner handed the review to a model;
    then the model is named."""
    if delegated:
        if ai.strip().lower() in ("", "none", NOT_STATED):
            raise ValueError("a delegated review names the model that made it")
        return
    split = getattr(example, "split", "train")  # experiment items have no split
    if split in HELD_OUT and ai.strip().lower() != "none":
        raise ValueError(f"{split} labels must be made without AI help: pass --ai none")


@dataclass(frozen=True)
class ReviewDecision:
    status: str  # accepted, corrected, rejected or edited
    note: str = ""
    expected: dict | None = None  # the corrected judgement, all three keys
    turns: list[str] | None = None  # corrected turn texts
    new_t4_credit: bool | None = None  # the judge's answer credits a new argument from T4


def apply_review(example: Example, decision: ReviewDecision) -> Example:
    """The reviewed example. Provenance and the judge's own answer stay as they were."""
    changes = decision.expected is not None or decision.turns is not None
    if decision.status not in ("accepted", "corrected", "rejected", "edited"):
        raise ValueError(f"unknown status {decision.status}")
    if decision.status != "accepted" and not decision.note.strip():
        raise ValueError(f"a {decision.status} example needs a note")
    if (decision.status in ("corrected", "edited")) != changes:
        raise ValueError("a correction or an edit, and only these, carry new content")
    # New turns make the stored judgement stale, so the two are never changed together.
    if (decision.status == "edited") != (decision.turns is not None):
        raise ValueError("turns change only through an edit, and the judgement only afterwards")

    # An edited debate has no approved judgement yet.
    status = "pending" if decision.status == "edited" else decision.status
    updated = {"review_status": status, "note": decision.note.strip()}
    if decision.expected is not None:
        parsed = parse_judgement(json.dumps(decision.expected, ensure_ascii=False))
        if not parsed.strict_valid:
            raise ValueError("; ".join(parsed.errors))
        updated["expected"] = {key: decision.expected[key] for key in OUTPUT_KEYS}
    if decision.turns is not None:
        debate = {"motion": example.debate["motion"],
                  "turns": [{"speaker": s, "text": t} for s, t in zip("ABAB", decision.turns)]}
        if len(decision.turns) != 4:
            raise ValueError("a debate needs exactly 4 turns")
        validate_debate(debate)
        updated["debate"] = debate
    return dataclasses.replace(example, **updated)


@dataclass(frozen=True)
class Files:
    source: Path  # as generated, read only

    @property
    def reviewed(self) -> Path:
        return self.source.with_name(f"{self.source.stem}_reviewed.jsonl")

    @property
    def verdicts(self) -> Path:
        return self.source.with_name(f"{self.source.stem}_verdicts.jsonl")

    @property
    def decisions(self) -> Path:
        return self.source.with_name(f"{self.source.stem}_decisions.jsonl")

    def examples(self) -> list[Example]:
        """The generated examples with the review decisions applied, in blind order."""
        decided = {e.example_id: e for e in load_split(self.reviewed)}
        current = [decided.get(e.example_id, e) for e in load_split(self.source)]
        return sorted(current, key=lambda e: blind_id(e.example_id))

    def verdict_for(self, example) -> dict | None:
        """The verdict on this text of the debate; the first one stands."""
        if not self.verdicts.is_file():
            return None
        version = content_version(example.debate)
        for line in self.verdicts.read_text(encoding="utf-8").splitlines():
            entry = json.loads(line)
            if entry["example_id"] == example.example_id \
                    and content_version(entry["debate"]) == version:
                return entry
        return None

    def recorded(self) -> dict[str, dict]:
        """Verdicts on the current text of each example."""
        found = {e.example_id: self.verdict_for(e) for e in self.examples()}
        return {example_id: verdict for example_id, verdict in found.items() if verdict}

    def edited(self, example: Example) -> bool:
        """Whether the debate differs from the generated one."""
        source = {e.example_id: e.debate for e in load_split(self.source)}
        return example.debate != source[example.example_id]

    def record_verdict(self, example, winner: str, reason: str, clash: str = "",
                       ai: str = NOT_STATED, scope: str | None = None,
                       delegated: bool = False) -> None:
        """Append the reviewer's own verdict. A later one on the same text is not blind."""
        if self.verdict_for(example):
            raise ValueError(f"{blind_id(example.example_id)} already has a verdict")
        if winner not in ("A", "B") or not reason.strip():
            raise ValueError("a verdict needs a winner (A or B) and a reason")
        if scope is not None and scope not in SCOPES.values():
            raise ValueError(f"the motion scope is one of {', '.join(SCOPES.values())}")
        _require_independence(example, ai, delegated)
        _append(self.verdicts, {
            "example_id": example.example_id, "blind_id": blind_id(example.example_id),
            "winner": winner, "reason": reason.strip(), "decisive_clash": clash.strip(),
            "motion_scope": scope,
            "debate": example.debate, "version": content_version(example.debate),
            "ai_assistance": ai.strip() or NOT_STATED, "time": _now()})

    def decide(self, example: Example, decision: ReviewDecision, ai: str = NOT_STATED,
               one_pass: bool = False, delegated: bool = False) -> None:
        """Apply one decision and keep what was there before.

        A train example may be decided in one pass, without an own verdict before it.
        """
        verdict = self.verdict_for(example)
        if verdict is None and not (one_pass and example.split == "train"):
            raise ValueError("record your own verdict on this text first")
        if decision.status == "accepted" and example.review_status == "pending" \
                and self.edited(example):
            raise ValueError("the stored judgement is of the earlier text; write a correction")
        _require_independence(example, ai, delegated)
        reviewed = apply_review(example, decision)
        _append(self.decisions, {
            "example_id": example.example_id, "action": decision.status,
            "note": reviewed.note, "ai_assistance": ai.strip() or NOT_STATED,
            "new_t4_credit": decision.new_t4_credit,
            "verdict": verdict and {k: verdict.get(k) for k in ("winner", "reason", "time")},
            "before": dataclasses.asdict(example), "after": dataclasses.asdict(reviewed),
            "time": _now()})
        self.store(reviewed)

    def store(self, reviewed: Example) -> None:
        """Save one decision into the copy, keeping the generation order."""
        current = {e.example_id: e for e in self.examples()} | {reviewed.example_id: reviewed}
        save_split(self.reviewed, [current[e.example_id] for e in load_split(self.source)])
        log.info("%s is now %s", blind_id(reviewed.example_id), reviewed.review_status)


def _debate_lines(example: Example) -> list[str]:
    words = [len(t["text"].split()) for t in example.debate["turns"]]
    lines = [f"**Motion:** {example.debate['motion']}",
             f"**Words:** A {words[0] + words[2]}, B {words[1] + words[3]}"]
    return lines + [f"**T{n} {t['speaker']}** ({words[n - 1]}): {t['text']}"
                    for n, t in enumerate(example.debate["turns"], 1)]


def render(example: Example, verdict: dict | None, edited: bool = False,
           one_pass: bool = False) -> str:
    """One example as Markdown. Without a verdict, only the debate and a blind id, unless a
    train example is reviewed in one pass."""
    name = blind_id(example.example_id)
    if verdict is None and not (one_pass and example.split == "train"):
        return "\n\n".join([f"## {name}", *_debate_lines(example)]) + "\n"

    if edited and example.review_status == "pending":
        return "\n\n".join([
            f"## {name} (edited) — pending", *_debate_lines(example),
            f"**Your blind verdict:** {verdict['winner']} — {verdict['reason']}",
            "No judgement of this text yet: the stored one judged the earlier version.",
        ]) + "\n"

    plan, expected = example.blueprint, example.expected
    judged = " (on the earlier text)" if edited else ""
    agrees = "agree" if example.judge_agrees else "**DISAGREE**"
    lines = [
        f"## {name} = {example.example_id} ({example.category}) — {example.review_status}",
        *_debate_lines(example),
        *([f"**Your blind verdict:** {verdict['winner']} — {verdict['reason']}"]
          if verdict else []),
        f"**Planned:** {plan['intended_winner']} wins, loser {plan['flaw']}, {plan['margin']}",
        f"**Blind judge{judged}:** {example.judge_output['winner']} wins — planned vs judge: "
        f"{agrees}",
        "\n".join([
            "**Expected output**",
            f"- clash: {expected['decisive_clash']}",
            f"- reasoning: {expected['reasoning']}",
            f"- winner: **{expected['winner']}**",
        ]),
    ]
    if example.note:
        lines.append(f"**Note:** {example.note}")
    return "\n\n".join(lines) + "\n"


def _yes_no(answer: str) -> bool | None:
    return {"y": True, "yes": True, "n": False, "no": False}.get(answer.strip().lower())


def _ask_decision(example: Example, ask_t4: bool = True) -> ReviewDecision | None:
    """One decision from the keyboard; None skips the example."""
    choice = input("[a]ccept, [c]orrect, [r]eject, [s]kip, [q]uit: ").strip().lower()
    if choice == "q":
        raise KeyboardInterrupt
    if choice not in ("a", "c", "r"):
        return None
    credit = None
    if ask_t4:
        answer = input("does the judge's reasoning credit a new argument from T4? [y/n]: ")
        if (credit := _yes_no(answer)) is None:
            raise ValueError("answer y or n about T4")
    if choice == "a":
        return ReviewDecision("accepted", new_t4_credit=credit)
    if choice == "r":
        return ReviewDecision("rejected", input("note: "), new_t4_credit=credit)
    labels = {"winner": "winner (A/B)", "decisive_clash": "clash", "reasoning": "reasoning"}
    expected = dict(example.expected)
    for key, label in labels.items():
        if value := input(f"{label}, Enter keeps: ").strip():
            expected[key] = value
    return ReviewDecision("corrected", input("note: "), expected, new_t4_credit=credit)


def blind_walk(files: Files, ai: str = NOT_STATED) -> None:
    """Collect an own verdict for every example that has none. Nothing else is shown."""
    done = files.recorded()
    waiting = [e for e in files.examples() if e.example_id not in done]
    for number, example in enumerate(waiting, 1):
        print(f"\n--- {number}/{len(waiting)} ---\n{render(example, None)}")
        try:
            winner = input("winner [A/B], s to skip, q to quit: ").strip().upper()
            if winner == "Q":
                return
            if winner != "S":
                reason = input("reason: ")
                key = input("did a speaker change the motion? [k]ept, [n]arrowed, [w]idened: ")
                if (scope := SCOPES.get(key.strip().lower())) is None:
                    raise ValueError("answer k, n or w about the motion")
                files.record_verdict(example, winner, reason, ai=ai, scope=scope)
        except ValueError as failure:
            print(f"not saved: {failure}")
        except (KeyboardInterrupt, EOFError):
            return


def walk(files: Files, ai: str = NOT_STATED) -> None:
    """Decide on each pending example that already has a verdict."""
    done = files.recorded()
    pending = [e for e in files.examples()
               if e.review_status == "pending" and e.example_id in done]
    for number, example in enumerate(pending, 1):
        print(f"\n--- {number}/{len(pending)} ---\n{render(example, done[example.example_id], files.edited(example))}")
        try:
            decision = _ask_decision(example)
            if decision:
                files.decide(example, decision, ai)
        except ValueError as failure:
            print(f"not saved, still pending: {failure}")
        except (KeyboardInterrupt, EOFError):
            return


def _find(examples: list[Example], name: str) -> Example:
    for example in examples:
        if name in (example.example_id, blind_id(example.example_id)):
            return example
    raise ValueError(f"no example {name}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m debatejudge.review")
    parser.add_argument("--file", type=Path, default=DATA_PATH, help="generated examples")
    parser.add_argument("--ai", default=NOT_STATED,
                        help="AI help with what this command records")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("blind", help="step 1: your own verdict, with everything else hidden")
    commands.add_parser("walk", help="step 2: accept, correct or reject, one by one")
    commands.add_parser("list", help="one line per example")
    commands.add_parser("check", help="run the automatic checks, after all verdicts")
    sheet = commands.add_parser("sheet", help="write all examples to a Markdown file")
    sheet.add_argument("--out", type=Path, help="default: <file>_sheet.md")
    for name in ("show", "verdict", "accept", "correct", "reject", "edit"):
        command = commands.add_parser(name)
        command.add_argument("id", help="blind id")
        if name == "verdict":
            command.add_argument("--winner", required=True, choices=["A", "B"])
            command.add_argument("--reason", required=True)
            command.add_argument("--clash", default="")
            command.add_argument("--scope", choices=list(SCOPES.values()),
                                 help="what a speaker did to the motion")
        if name in ("accept", "correct", "reject", "edit"):
            command.add_argument("--t4-credit", choices=["yes", "no"],
                                 help="the judge's answer credits a new argument from T4")
        if name in ("correct", "reject", "edit"):
            command.add_argument("--note", required=True)
        if name == "correct":
            command.add_argument("--expected", type=Path, required=True,
                                 help="JSON file with the judgement")
        if name == "edit":
            command.add_argument("--turns", type=Path, required=True,
                                 help="JSON file with a list of 4 texts")
    arguments = parser.parse_args(argv)
    setup_logging()

    files = Files(arguments.file)
    examples = files.examples()
    if not examples:
        log.error("no examples in %s", arguments.file)
        return 1
    try:
        return _run(arguments, files, examples)
    except (ValueError, OSError) as failure:
        log.error("not done: %s", failure)
        return 1


def _run(arguments: argparse.Namespace, files: Files, examples: list[Example]) -> int:
    command, done = arguments.command, files.recorded()
    if command == "blind":
        blind_walk(files, arguments.ai)
    elif command == "walk":
        walk(files, arguments.ai)
    elif command == "list":
        for e in examples:
            if e.example_id not in done:
                print(f"{blind_id(e.example_id)} awaiting your blind verdict")
                continue
            if e.review_status == "pending" and files.edited(e):
                print(f"{blind_id(e.example_id)} edited, pending: you "
                      f"{done[e.example_id]['winner']}, no judgement of this text yet")
                continue
            print(f"{blind_id(e.example_id)} = {e.example_id} {e.review_status}: you "
                  f"{done[e.example_id]['winner']}, planned {e.blueprint['intended_winner']}, "
                  f"expected {e.expected['winner']}")
    elif command == "check":
        # Family checks compare winners, so they would reveal them.
        if waiting := sum(e.example_id not in done for e in examples):
            print(f"checks: hidden until every example has a verdict ({waiting} left)")
            return 1
        problems = check_split(examples)
        problems += [f"{blind_id(e.example_id)} is not approved ({e.review_status})"
                     for e in examples if e.review_status not in ("accepted", "corrected")]
        print("checks:", problems or "none")
        return 1 if problems else 0
    elif command == "sheet":
        out = arguments.out or files.source.with_name(f"{files.source.stem}_sheet.md")
        text = "\n".join(render(e, done.get(e.example_id), files.edited(e)) for e in examples)
        out.write_text("# Review sheet\n\nEdits here are not read.\n\n" + text, encoding="utf-8")
        print(f"wrote {out}")
    else:
        example = _find(examples, arguments.id)
        if command == "show":
            print(render(example, done.get(example.example_id), files.edited(example)))
        elif command == "verdict":
            files.record_verdict(example, arguments.winner, arguments.reason, arguments.clash,
                                 arguments.ai, arguments.scope)
        else:
            read = lambda p: json.loads(p.read_text(encoding="utf-8")) if p else None
            status = {"accept": "accepted", "correct": "corrected", "reject": "rejected",
                      "edit": "edited"}
            files.decide(example, ReviewDecision(
                status[command], getattr(arguments, "note", ""),
                read(getattr(arguments, "expected", None)),
                read(getattr(arguments, "turns", None)),
                _yes_no(arguments.t4_credit or "")), arguments.ai)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
