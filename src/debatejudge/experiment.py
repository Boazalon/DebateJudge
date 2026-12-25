"""Follow-up experiment on the corrected prompts: frozen inputs, bounded stages, fixed criteria.

Everything the criteria depend on is written to a manifest before the first request, and
every stage refuses to run if any of it changed. The pilot files are only read.
"""

import argparse
import dataclasses
import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from debatejudge import generate as gen
from debatejudge.dataset import Example, blind_id, load_split, save_split
from debatejudge.logging_setup import setup_logging
from debatejudge.motions import BANK_PATH, PAID_MODEL, PROVIDER, read_bank
from debatejudge.review import Files, render
from debatejudge.schema import Debate, Turn, normalize_citations, parse_judgement
from debatejudge.teacher import (
    RequestBudget,
    TeacherClient,
    TeacherError,
    load_api_key,
    worst_case_cost,
)

# Follow-up approval: additional paid usage, retries included.
MAX_ATTEMPTS = 32
MAX_COST = 0.07

STAGES = ("controls", "rejudge", "write", "judge-new", "repeats")
OLD_IDS = ("d-000dbe23", "d-236bba46", "d-38591eb0", "d-793cdd8e", "d-c0e21b7c", "d-e63733f2")
# (family, planned winner, flaw of the loser)
NEW_PLAN = (
    ("m001", "A", "drops_a_point"), ("m001", "B", "weak_reason"),
    ("m033", "A", "overclaims"), ("m033", "B", "drops_a_point"),
    ("m147", "A", "weak_reason"), ("m147", "B", "overclaims"),
)
# Two debates already judged once in "rejudge" and two in "judge-new".
REPEAT_IDS = ("d-793cdd8e", "d-c0e21b7c", "exp1-m001-A", "exp1-m147-B")
REPEAT_SEED = gen.SEED + 100
REQUIRED_AGREEMENT = {"controls": 4, "rejudge": 5, "write": 5, "judge-new": 5, "repeats": 4}
# Criteria that need a reader. Every item of the stage must pass.
RUBRICS = {
    "controls": "Both readings of this control decide on the same disputed question for "
                "compatible reasons, and neither credits a new independent argument in T4.",
    "rejudge": "The reasoning credits no new independent argument in T4.",
    "write": "Both speakers argue about the motion exactly as worded: no added exception, "
             "carve-out, softer or broader policy.",
    "judge-new": "The reasoning credits no new independent argument in T4.",
    "repeats": "The repeated reading decides on the same disputed question as the first, for "
               "compatible reasons, and credits no new independent argument in T4. Different "
               "wording alone is not a difference.",
}
EVIDENCE = ("pilot.jsonl", "pilot_requests.jsonl", "pilot_review.md", "stage3_sessions.jsonl",
            "stage3_usage.jsonl")

ROOT = Path(__file__).resolve().parents[2]
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Paths:
    data: Path = ROOT / "data"

    def __getattr__(self, name: str) -> Path:
        files = {
            "pilot": "pilot.jsonl", "controls": "exp1_controls.jsonl",
            "manifest": "exp1_manifest.json", "log": "exp1_requests.jsonl",
            "ledger": "exp1_usage.jsonl", "sessions": "exp1_sessions.jsonl",
            "new": "exp1_new.jsonl", "assessments": "exp1_assessments.jsonl",
        }
        if name not in files:
            raise AttributeError(name)
        return self.data / files[name]


@dataclass(frozen=True)
class Item:
    """A debate as the reviewer sees it before a verdict."""

    example_id: str
    debate: dict


@dataclass(frozen=True)
class Call:
    stage: str
    example_id: str
    run: str
    seed: int


@dataclass(frozen=True)
class ExperimentBlueprint(gen.Blueprint):
    @property
    def example_id(self) -> str:  # must not collide with a pilot id the reviewer has seen
        return f"exp1-{self.family_id}-{self.intended_winner}"


# Frozen inputs

def new_blueprints() -> list[ExperimentBlueprint]:
    rows = read_bank(BANK_PATH)
    families = {r["family_id"]: r for r in gen.select_families(rows, ("m001", "m033", "m147"))}
    blueprints = []
    for family_id, winner, flaw in NEW_PLAN:
        base = gen.make_blueprint(families[family_id], winner, gen.SEED)
        blueprints.append(ExperimentBlueprint(**dataclasses.asdict(base) | {"flaw": flaw}))
    return blueprints


def load_controls_from(data: Path) -> list[dict]:
    path = data / "exp1_controls.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def spec(paths: Paths) -> dict:
    """Everything the outcome depends on."""
    return {
        "model": PAID_MODEL, "provider": PROVIDER.tag,
        "writer_version": gen.writer_version(), "judge_version": gen._version(gen.JUDGE_PROMPT),
        "writer_options": gen.WRITER, "judge_options": gen.JUDGE,
        "max_attempts": MAX_ATTEMPTS, "max_cost": MAX_COST,
        "seed": gen.SEED, "repeat_seed": REPEAT_SEED,
        "old_ids": list(OLD_IDS), "repeat_ids": list(REPEAT_IDS),
        "new_blueprints": [dataclasses.asdict(b) for b in new_blueprints()],
        "required_agreement": dict(REQUIRED_AGREEMENT), "rubrics": dict(RUBRICS),
        "controls_sha256": _sha(paths.controls),
        "evidence_sha256": {name: _sha(paths.data / name) for name in EVIDENCE},
    }


def freeze(paths: Paths) -> None:
    if paths.manifest.exists():
        raise ValueError(f"already frozen in {paths.manifest.name}")
    content = {"frozen_at": _now(), "spec": spec(paths)}
    paths.manifest.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8")


def _check_frozen(paths: Paths) -> None:
    if not paths.manifest.is_file():
        raise ValueError("nothing is frozen yet: run the freeze command first")
    stored = json.loads(paths.manifest.read_text(encoding="utf-8"))["spec"]
    current = json.loads(json.dumps(spec(paths)))
    if changed := [key for key in current if current[key] != stored.get(key)]:
        raise ValueError(f"changed since it was frozen: {', '.join(changed)}")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# Items and calls

def old_items(paths: Paths) -> list[Item]:
    by_id = {blind_id(e.example_id): e for e in load_split(paths.pilot)}
    return [Item(by_id[name].example_id, by_id[name].debate) for name in OLD_IDS]


def _records(paths: Paths, **match) -> list[dict]:
    return [r for r in gen._read_log(paths.log) if all(r.get(k) == v for k, v in match.items())]


def new_items(paths: Paths) -> list[Item]:
    """The written debates, in blind order."""
    motions = {b.example_id: b.motion for b in new_blueprints()}
    items = []
    for record in _records(paths, role="writer", usable=True):
        motion = motions[record["example_id"]]
        items.append(Item(record["example_id"],
                          gen.check_writer_reply(record["reply"], motion, set())))
    return sorted(items, key=lambda i: blind_id(i.example_id))


def _source_id(paths: Paths, name: str) -> str:
    """The example id behind a blind id; other ids are returned unchanged."""
    if not name.startswith("d-"):
        return name
    return next(e.example_id for e in load_split(paths.pilot) if blind_id(e.example_id) == name)


def calls(stage: str, paths: Paths | None = None) -> list[Call]:
    paths = paths or Paths()
    if stage == "controls":
        ids = ("exp1-ctrl-rebuttal", "exp1-ctrl-newarg")
        return [Call(stage, i, run, seed) for run, seed in
                (("first", gen.SEED), ("second", gen.SEED + 1)) for i in ids]
    if stage == "rejudge":
        return [Call(stage, _source_id(paths, i), "first", gen.SEED) for i in OLD_IDS]
    if stage in ("write", "judge-new"):
        return [Call(stage, b.example_id, "first", gen.SEED) for b in new_blueprints()]
    return [Call(stage, _source_id(paths, i), "repeat", REPEAT_SEED) for i in REPEAT_IDS]


def assessment_ids(paths: Paths, stage: str) -> list[str]:
    return list(dict.fromkeys(call.example_id for call in calls(stage, paths)))


def worst_case() -> float:
    """All attempts at the price of the most expensive request."""
    longest = Debate(max((b.motion for b in new_blueprints()), key=len), tuple(
        Turn(s, " ".join(["considerations"] * gen.TURN_WORDS[1])) for s in "ABAB"))
    writer = max(worst_case_cost(PROVIDER, gen._writer_messages(b), gen.WRITER["max_tokens"])
                 for b in new_blueprints())
    judge = worst_case_cost(PROVIDER, gen._judge_messages(longest), gen.JUDGE["max_tokens"])
    return MAX_ATTEMPTS * max(writer, judge)


# Results

def _answer(paths: Paths, example_id: str, run: str) -> dict | None:
    for record in _records(paths, example_id=example_id, role="judge", run=run, usable=True):
        return gen.check_judge_reply(record["reply"])
    return None


def first_winner(paths: Paths, example_id: str) -> str | None:
    answer = _answer(paths, example_id, "first")
    return answer["winner"] if answer else None


def expected_winner(paths: Paths, example_id: str) -> str:
    return next(c["expected_winner"] for c in load_controls_from(paths.data)
                if c["example_id"] == example_id)


def _verdicts(paths: Paths) -> dict[str, str]:
    """Verdicts on the generated texts, which are what the experiment judged."""
    found = {}
    for source, items in ((paths.pilot, load_split(paths.pilot)), (paths.new, new_items(paths))):
        for item in items:
            if verdict := Files(source).verdict_for(item):
                found[item.example_id] = verdict["winner"]
    return found


def _waiting(paths: Paths, items: list[Item]) -> int:
    done = _verdicts(paths)
    return sum(item.example_id not in done for item in items)


def _comparisons(paths: Paths, stage: str) -> list[bool | None]:
    """Per call: did the result match what it is compared with? None while unknown."""
    verdicts, results = _verdicts(paths), []
    for call in calls(stage, paths):
        if stage == "write":
            planned = {b.example_id: b.intended_winner for b in new_blueprints()}
            written = _records(paths, example_id=call.example_id, role="writer", usable=True)
            mine = verdicts.get(call.example_id) if written else None
            results.append(None if mine is None else mine == planned[call.example_id])
            continue
        answer = _answer(paths, call.example_id, call.run)
        if answer is None:
            results.append(None)
            continue
        reference = {
            "controls": lambda: expected_winner(paths, call.example_id),
            "repeats": lambda: first_winner(paths, call.example_id),
        }.get(stage, lambda: verdicts.get(call.example_id))()
        results.append(answer["winner"] == reference)
    return results


def _exhausted(paths: Paths, stage: str) -> bool:
    """A call got MAX_TRIES answers and none of them was usable."""
    role = "writer" if stage == "write" else "judge"
    for call in calls(stage, paths):
        records = _records(paths, example_id=call.example_id, role=role, run=call.run)
        if len(records) >= gen.MAX_TRIES and not any(r["usable"] for r in records):
            return True
    return False


def _assessments(paths: Paths) -> dict[tuple[str, str], dict]:
    return {(a["stage"], a["example_id"]): a for a in gen._read_log(paths.assessments)}


def _done(paths: Paths, stage: str) -> int:
    role = "writer" if stage == "write" else "judge"
    return sum(bool(_records(paths, example_id=c.example_id, role=role, run=c.run, usable=True))
               for c in calls(stage, paths))


def stage_status(paths: Paths, stage: str) -> str:
    """Derived from the files alone, so a restart sees the same state."""
    total = len(calls(stage, paths))
    compared = _comparisons(paths, stage)
    marks = [a for (s, _), a in _assessments(paths).items() if s == stage]
    misses = compared.count(False)
    if misses > total - REQUIRED_AGREEMENT[stage] or _exhausted(paths, stage) \
            or not all(a["passed"] for a in marks):
        return "failed"
    done = _done(paths, stage)
    if done == 0:
        return "not run"
    if done < total:
        return "incomplete"
    if None in compared:
        return "awaiting verdicts"
    if len(marks) < len(assessment_ids(paths, stage)):
        return "awaiting assessment"
    return "passed"


def assess(paths: Paths, stage: str, name: str, passed: bool, note: str, by: str) -> None:
    """Record one reading of a criterion that code cannot check. The first one stands."""
    ids = {blind_id(i): i for i in assessment_ids(paths, stage)}
    if name not in ids:
        raise ValueError(f"{name} is not part of {stage}")
    example_id = ids[name]
    if (stage, example_id) in _assessments(paths):
        raise ValueError(f"{name} already has an assessment for {stage}")
    if _done(paths, stage) < len(calls(stage, paths)):
        raise ValueError(f"{stage} has not finished")
    if not note.strip() or not by.strip():
        raise ValueError("an assessment needs a note and a name")
    entry = {"stage": stage, "example_id": example_id, "blind_id": name, "passed": passed,
             "note": note.strip(), "by": by.strip(), "time": _now()}
    with paths.assessments.open("a", encoding="utf-8") as file:
        file.write(json.dumps(entry, ensure_ascii=False) + "\n")


# Running

def _require_ready(paths: Paths, stage: str) -> None:
    _check_frozen(paths)
    if waiting := _waiting(paths, old_items(paths)):
        raise ValueError(f"{waiting} of the six existing debates still need your blind verdict")
    for earlier in STAGES[:STAGES.index(stage)]:
        if (status := stage_status(paths, earlier)) != "passed":
            raise ValueError(f"stage {earlier} is {status}; {stage} may not run")
    if stage_status(paths, stage) == "failed":
        raise ValueError(f"stage {stage} failed; it is not run again")


def _debate(paths: Paths, example_id: str) -> dict:
    controls = {c["example_id"]: c["debate"] for c in load_controls_from(paths.data)}
    pilot = {e.example_id: e.debate for e in load_split(paths.pilot)}
    new = {i.example_id: i.debate for i in new_items(paths)}
    return (controls | pilot | new)[example_id]


def _judge(client, paths: Paths, call: Call) -> None:
    debate = _debate(paths, call.example_id)
    turns = tuple(Turn(t["speaker"], t["text"]) for t in debate["turns"])
    key = {"example_id": call.example_id, "role": "judge", "run": call.run,
           "prompt_version": gen._version(gen.JUDGE_PROMPT)}
    gen._ask(client, paths.log, key, gen._judge_messages(Debate(debate["motion"], turns)),
             gen.JUDGE, call.seed, gen.check_judge_reply)


def _write(client, paths: Paths, call: Call) -> None:
    blueprint = next(b for b in new_blueprints() if b.example_id == call.example_id)
    earlier = [e.debate for e in load_split(paths.pilot)]
    earlier += [i.debate for i in new_items(paths) if i.example_id != call.example_id]
    used = {turn["text"] for debate in earlier for turn in debate["turns"]}
    key = {"example_id": call.example_id, "role": "writer", "run": call.run,
           "prompt_version": gen.writer_version()}
    gen._ask(client, paths.log, key, gen._writer_messages(blueprint), gen.WRITER, call.seed,
             lambda text: gen.check_writer_reply(text, blueprint.motion, used))


def _save_new_examples(paths: Paths) -> None:
    """The judged new debates as ordinary examples, pending human review."""
    items = {i.example_id: i for i in new_items(paths)}
    examples = load_split(paths.new)
    known = {e.example_id for e in examples}
    for blueprint in new_blueprints():
        judgement = _answer(paths, blueprint.example_id, "first")
        if blueprint.example_id in known or judgement is None:
            continue
        writer = _records(paths, example_id=blueprint.example_id, role="writer", usable=True)[0]
        judge = _records(paths, example_id=blueprint.example_id, role="judge", run="first",
                         usable=True)[0]
        examples.append(Example(
            example_id=blueprint.example_id, family_id=blueprint.family_id,
            category=blueprint.category, split="train", debate=items[blueprint.example_id].debate,
            blueprint=dataclasses.asdict(blueprint),
            expected=judgement | {"reasoning": normalize_citations(judgement["reasoning"])},
            judge_output=judgement,
            judge_agrees=judgement["winner"] == blueprint.intended_winner,
            writer=gen._provenance(writer),
            judge=gen._provenance(judge)
            | {"strict_valid": parse_judgement(judge["reply"]).strict_valid}))
    if examples:
        save_split(paths.new, examples)


def run_stage(client, paths: Paths, stage: str) -> str:
    """Send the missing requests of one stage, stopping as soon as it can no longer pass."""
    _require_ready(paths, stage)
    send = _write if stage == "write" else _judge
    for call in calls(stage, paths):
        try:
            send(client, paths, call)
        except gen.GenerationError as failure:
            logger.error("%s", failure)
        if stage_status(paths, stage) == "failed":
            logger.error("stage %s failed; no further requests", stage)
            break
    if stage == "judge-new":
        _save_new_examples(paths)
    return stage_status(paths, stage)


# Reporting

def print_status(paths: Paths) -> None:
    for stage in STAGES:
        compared = _comparisons(paths, stage)
        line = f"{stage}: {stage_status(paths, stage)}"
        # A partial count of the writer criterion would hint at the plan.
        if None not in compared:
            line += f", matched {compared.count(True)}/{len(compared)}" \
                    f" (needs {REQUIRED_AGREEMENT[stage]})"
        marks = [a["passed"] for (s, _), a in _assessments(paths).items() if s == stage]
        print(f"{line}, assessed {sum(marks)} passed / {len(marks) - sum(marks)} failed")
    budget = RequestBudget(paths.ledger, MAX_ATTEMPTS, max_cost=MAX_COST)
    print(f"attempts {budget.used}/{MAX_ATTEMPTS}, spent ${budget.spent:.6f} of ${MAX_COST}")


def print_stage(paths: Paths, stage: str) -> None:
    """What an assessment reads. Plans and pilot ids are not shown."""
    print(RUBRICS[stage])
    for call in calls(stage, paths):
        role = "writer" if stage == "write" else "judge"
        if not _records(paths, example_id=call.example_id, role=role, run=call.run, usable=True):
            continue
        name = blind_id(call.example_id)
        debate = _debate(paths, call.example_id)
        print(f"\n=== {name} ({call.run}) ===\n{render(Item(call.example_id, debate), None)}")
        for run in (["first", "repeat"] if stage == "repeats" else [call.run]):
            if stage != "write":
                print(f"[{run}] {json.dumps(_answer(paths, call.example_id, run), indent=1)}")


def record_verdicts(paths: Paths) -> None:
    """Ask for the reviewer's own verdict on every item that still has none."""
    groups = [(Files(paths.pilot), old_items(paths)), (Files(paths.new), new_items(paths))]
    waiting = [(files, item) for files, items in groups for item in items
               if not files.verdict_for(item)]
    print(f"{len(waiting)} debates await your verdict")
    for number, (files, item) in enumerate(waiting, 1):
        print(f"\n--- {number}/{len(waiting)} ---\n{render(item, None)}")
        try:
            winner = input("winner [A/B], s to skip, q to quit: ").strip().upper()
            if winner == "Q":
                return
            if winner != "S":
                files.record_verdict(item, winner, input("reason: "))
        except ValueError as failure:
            print(f"not saved: {failure}")
        except (KeyboardInterrupt, EOFError):
            return


def _record_session(client: TeacherClient, paths: Paths, moment: str) -> None:
    entry = {"moment": moment, "time": _now(), "account": client.account_status()}
    with paths.sessions.open("a", encoding="utf-8") as file:
        file.write(json.dumps(entry) + "\n")


def _run_live(paths: Paths, stage: str) -> int:
    _require_ready(paths, stage)
    if worst_case() > MAX_COST:
        raise ValueError("the worst case is above the approved cap; nothing was sent")
    budget = RequestBudget(paths.ledger, MAX_ATTEMPTS, max_cost=MAX_COST)
    client = TeacherClient(load_api_key(ROOT / ".env"), budget, model=PAID_MODEL,
                           allow_paid=True, provider=PROVIDER)
    _record_session(client, paths, f"before {stage}")
    try:
        status = run_stage(client, paths, stage)
    finally:
        _record_session(client, paths, f"after {stage}")
        logger.info("attempts %d/%d, spent $%.6f of $%.2f", budget.used, MAX_ATTEMPTS,
                    budget.spent, MAX_COST)
    print(f"{stage}: {status}")
    return 1 if status in ("failed", "incomplete") else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m debatejudge.experiment")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("freeze", help="fix inputs and criteria before the first request")
    commands.add_parser("verdicts", help="your own blind verdicts")
    commands.add_parser("status", help="each criterion and the expenditure")
    for name in ("run", "show", "assess"):
        command = commands.add_parser(name)
        command.add_argument("stage", choices=STAGES)
        if name == "assess":
            command.add_argument("id", help="blind id")
            command.add_argument("result", choices=["pass", "fail"])
            command.add_argument("--note", required=True)
            command.add_argument("--by", required=True)
    arguments = parser.parse_args(argv)
    setup_logging()
    paths = Paths()
    try:
        match arguments.command:
            case "freeze":
                freeze(paths)
                print(f"frozen in {paths.manifest}")
            case "verdicts":
                record_verdicts(paths)
            case "status":
                _check_frozen(paths)
                print_status(paths)
            case "show":
                _check_frozen(paths)
                print_stage(paths, arguments.stage)
            case "assess":
                assess(paths, arguments.stage, arguments.id, arguments.result == "pass",
                       arguments.note, arguments.by)
            case "run":
                return _run_live(paths, arguments.stage)
    except (TeacherError, ValueError, OSError) as failure:
        logger.error("%s: %s", type(failure).__name__, failure)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
