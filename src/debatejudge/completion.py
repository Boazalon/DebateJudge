"""The completion plan: the debates still missing for 100 / 20 / 30 (docs/plan.md).

Train is the unused part of the plan frozen for batch 1. Validation and test get spare debates,
and their planned winners are shuffled: they are reviewed in generation order, so a winner that
alternated with the place would not stay hidden.
"""

import argparse
import dataclasses
import hashlib
import json
import logging
import random
from datetime import datetime, timezone
from pathlib import Path

from debatejudge import batch
from debatejudge import generate as gen
from debatejudge.dataset import Example, blind_id, check_split, load_split
from debatejudge.logging_setup import setup_logging
from debatejudge.motions import (
    BANK_PATH,
    PAID_MODEL,
    PROVIDER,
    find_leaks,
    read_bank,
    representatives,
)
from debatejudge.schema import Debate, Turn
from debatejudge.teacher import (
    RequestBudget,
    TeacherClient,
    TeacherError,
    load_api_key,
    worst_case_cost,
)

# Approved on 2026-12-26, retries included.
MAX_ATTEMPTS = 400
MAX_COST = 0.40

CONFIG = "generation_config_completion.json"
LEDGER = "completion_usage.jsonl"
SESSIONS = "completion_sessions.jsonl"
# The generated file of every new part. The reserve is generated only if train falls short.
FILES = {"train": "train_b3.jsonl", "validation": "validation_b3.jsonl",
         "test": "test_b3.jsonl", "train_reserve": "train_b4.jsonl"}
SPLITS = ("train", "validation", "test")
EARLIER_TRAIN = ("pilot.jsonl", "train.jsonl", "train_b2.jsonl")
# Every file whose debates may reach a split, with that split.
SOURCES = {"train": (*EARLIER_TRAIN, FILES["train"], FILES["train_reserve"]),
           "validation": (FILES["validation"],), "test": (FILES["test"],)}

USED_TRAIN = 2 * batch.FIRST_BATCH  # debates of the frozen train plan that batches 1 and 2 took
EXTRA = {"validation": 4, "test": 6}  # spare held-out debates, from reserve families
RESERVE_FAMILIES = 5
# Reserve families left out, because their arguments could be reused in another split.
TOO_CLOSE = frozenset({
    "m007",  # free higher education: word overlap with m015, which is in validation
    "m024",  # genetic enhancement: the arguments of m058 (embryo screening, train) transfer
    "m059",  # mental health campaigns: word overlap with m057, which is in validation
})
# Train families that never had a debate and fill the last spare test places.
UNUSED_TRAIN_IN_TEST = ("m095", "m017")
# Generated, then found too close to another split: kept on disk, never reviewed or exported.
EXCLUDED = frozenset({
    "m017",  # autonomous weapons (test): word overlap with m091, autonomous transport (train)
})

logger = logging.getLogger(__name__)


# The plan

def _shuffled(items: list, label: str) -> list:
    ordered = list(items)
    random.Random(f"{batch.SEED}:completion:{label}").shuffle(ordered)
    return ordered


def _extra_families(rows: list[dict]) -> dict[str, list[dict]]:
    families = representatives(rows)
    eligible = [f for f in families if f["split"] == "reserve" and f["family_id"] not in TOO_CLOSE
                and f["review_status"] == "accepted" and not f.get("hold")]
    chosen = _shuffled(eligible, "extra")[:sum(EXTRA.values()) - len(UNUSED_TRAIN_IN_TEST)]
    chosen += [f for f in families if f["family_id"] in UNUSED_TRAIN_IN_TEST]
    return {"validation": chosen[:EXTRA["validation"]], "test": chosen[EXTRA["validation"]:]}


def _held_out(rows: list[dict], split: str) -> list[batch.DatasetBlueprint]:
    by_family = {f["family_id"]: f for f in representatives(rows)}
    bank = [by_family[b.family_id] for b in batch.held_out_blueprints(rows, split)]
    plans = []
    for part, families in (("bank", bank), ("extra", _extra_families(rows)[split])):
        winners = _shuffled(["A", "B"] * (len(families) // 2), f"{split}:{part}")
        for family, winner in zip(families, winners, strict=True):
            n = len(plans)
            plans.append(batch.DatasetBlueprint(
                family["family_id"], family["category"], family["motion"], winner,
                gen.FLAWS[n % len(gen.FLAWS)], ("clear", "close")[n % 2], batch.SEED, split))
    return plans


def _reserve(rows: list[dict]) -> list[batch.DatasetBlueprint]:
    """Unused train families, one per category, both sides."""
    taken = {f["family_id"] for f in batch.train_families(rows)} | set(gen.PILOT_FAMILIES)
    taken.update(UNUSED_TRAIN_IN_TEST)
    unused = [f for f in representatives(rows)
              if f["split"] == "train" and f["review_status"] == "accepted"
              and not f.get("hold") and f["family_id"] not in taken]
    per_category = {f["category"]: f for f in _shuffled(unused, "reserve")}
    return batch.train_blueprints(list(per_category.values())[:RESERVE_FAMILIES])


def plan(rows: list[dict]) -> dict[str, list[batch.DatasetBlueprint]]:
    return {"train": batch.full_plan(rows)["train"][USED_TRAIN:],
            "validation": _held_out(rows, "validation"),
            "test": _held_out(rows, "test"),
            "train_reserve": _reserve(rows)}


# Freezing

def _settings(rows: list[dict]) -> dict:
    """Everything the generation depends on. Planned winners appear only inside a hash."""
    blueprints = plan(rows)
    serialized = {name: [dataclasses.asdict(b) for b in part]
                  for name, part in blueprints.items()}
    return {
        "model": PAID_MODEL, "provider": PROVIDER.tag, "seed": batch.SEED,
        "writer_prompt": "prompts/writer.txt", "writer_version": gen.writer_version(),
        "judge_prompt": "prompts/judge.txt", "judge_version": gen._version(gen.JUDGE_PROMPT),
        "writer_options": gen.WRITER, "judge_options": gen.JUDGE,
        "families": {name: list(dict.fromkeys(b.family_id for b in part))
                     for name, part in blueprints.items()},
        "plan_sha256": hashlib.sha256(
            json.dumps(serialized, sort_keys=True).encode()).hexdigest(),
        "max_attempts": MAX_ATTEMPTS, "max_cost": MAX_COST,
    }


def freeze(data: Path, rows: list[dict]) -> None:
    config = data / CONFIG
    if config.exists():
        raise ValueError(f"already frozen in {CONFIG}")
    content = {"frozen_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               **_settings(rows)}
    data.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8")


def check_frozen(data: Path, rows: list[dict]) -> None:
    config = data / CONFIG
    if not config.is_file():
        raise ValueError("nothing is frozen yet: run the freeze command first")
    frozen = json.loads(config.read_text(encoding="utf-8"))
    current = json.loads(json.dumps(_settings(rows)))
    if changed := [key for key, value in current.items() if frozen.get(key) != value]:
        raise ValueError(f"changed since {CONFIG} was frozen: {', '.join(changed)}")


# Generation

def run(client, rows: list[dict], data: Path, names: tuple[str, ...]) -> list[str]:
    """Generate what is missing of these parts. Returns the ids that failed."""
    check_frozen(data, rows)
    blueprints, failed = plan(rows), []
    for name in names:
        stem = Path(FILES[name]).stem
        logger.info("generating %s: %d debates", name, len(blueprints[name]))
        failed += gen.run_generation(client, blueprints[name], path=data / FILES[name],
                                     log=data / f"{stem}_requests.jsonl")
    return failed


def estimate_cost(blueprints: list[batch.DatasetBlueprint]) -> float:
    """Upper bound in dollars without retries. The budget reserves each attempt anyway."""
    longest = Debate(max((b.motion for b in blueprints), key=len), tuple(
        Turn(s, " ".join(["considerations"] * 110)) for s in "ABAB"))
    writer = max(worst_case_cost(PROVIDER, gen._writer_messages(b), gen.WRITER["max_tokens"])
                 for b in blueprints)
    judge = worst_case_cost(PROVIDER, gen._judge_messages(longest), gen.JUDGE["max_tokens"])
    return round(len(blueprints) * (writer + judge), 6)


# Checks. Nothing here says which side any debate was planned to win.

def isolation(examples: list[Example]) -> list[str]:
    """Families and turns that reach more than one place."""
    splits: dict[str, set[str]] = {}
    turns: dict[str, str] = {}
    problems = []
    for example in examples:
        splits.setdefault(example.family_id, set()).add(example.split)
        for turn in example.debate["turns"]:
            if turns.setdefault(turn["text"], example.example_id) != example.example_id:
                problems.append(f"a turn of {blind_id(example.example_id)} repeats another debate")
    return [f"family {family} is in {' and '.join(sorted(names))}"
            for family, names in splits.items() if len(names) > 1] + problems


def isolation_problems(data: Path) -> list[str]:
    examples = [e for names in SOURCES.values() for name in names
                for e in load_split(data / name)]
    return isolation(examples)


def _structure(data: Path, name: str) -> list[str]:
    examples = load_split(data / FILES[name])
    problems = check_split(examples)
    if name.startswith("train"):  # a train family no longer needs a pair with opposite winners
        problems = [p for p in problems if not p.startswith("family ")]
    for example in examples:  # the id ends with the planned winner
        problems = [p.replace(example.example_id, blind_id(example.example_id))
                    for p in problems]
    return problems


def similar_motions(rows: list[dict], data: Path) -> list[str]:
    """Motions of different splits that share rare words and were not judged different yet."""
    split_of = {e.family_id: e.split for names in SOURCES.values() for name in names
                for e in load_split(data / name) if e.family_id not in EXCLUDED}
    used = [row | {"split": split_of[row["family_id"]]} for row in representatives(rows)
            if row["family_id"] in split_of]
    return [f"{leak.id_a} ~ {leak.id_b} ({leak.score})" for leak in find_leaks(used)
            if leak.cross_split and (leak.id_a, leak.id_b) not in batch.REVIEWED_PAIRS]


def check(rows: list[dict], data: Path) -> bool:
    blueprints, passed = plan(rows), True
    for name in SPLITS:
        count, planned = len(load_split(data / FILES[name])), len(blueprints[name])
        problems = _structure(data, name)
        print(f"{name}: {count} of {planned} generated, structure problems: {problems or 'none'}")
        passed &= count == planned and not problems
    for title, found in (("split isolation", isolation_problems(data)),
                         ("similar motions across splits", similar_motions(rows, data))):
        print(f"{title}: {found or 'none'}")
        passed &= not found
    return passed


# Command line

def _run_command(rows: list[dict], data: Path, reserve: bool) -> int:
    check_frozen(data, rows)
    names = ("train_reserve",) if reserve else SPLITS
    blueprints = [b for name in names for b in plan(rows)[name]]
    bound = estimate_cost(blueprints)
    logger.info("%d debates, worst case without retries $%.4f, cap $%.2f",
                len(blueprints), bound, MAX_COST)
    if bound > MAX_COST:
        logger.error("the worst case without retries is above the cap; nothing was sent")
        return 1
    budget = RequestBudget(data / LEDGER, MAX_ATTEMPTS, max_cost=MAX_COST)
    client = TeacherClient(load_api_key(batch.ROOT / ".env"), budget, model=PAID_MODEL,
                           allow_paid=True, provider=PROVIDER)
    gen.record_session(client, "before", data / SESSIONS)
    try:
        failed = run(client, rows, data, names)
    finally:
        gen.record_session(client, "after", data / SESSIONS)
        logger.info("attempts %d/%d, spent $%.6f of $%.2f", budget.used, MAX_ATTEMPTS,
                    budget.spent, MAX_COST)
    logger.info("finished, failed examples: %d", len(failed))
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m debatejudge.completion")
    parser.add_argument("command", choices=["freeze", "run", "check"])
    parser.add_argument("--reserve", action="store_true",
                        help="run: the spare train debates, only if train falls short of 100")
    arguments = parser.parse_args(argv)
    setup_logging()
    data = batch.ROOT / "data"
    try:
        rows = read_bank(BANK_PATH)
        if arguments.command == "freeze":
            freeze(data, rows)
            print(f"frozen in {data / CONFIG}")
            return 0
        if arguments.command == "run":
            return _run_command(rows, data, arguments.reserve)
        return 0 if check(rows, data) else 1
    except (TeacherError, ValueError) as failure:
        logger.error("%s: %s", type(failure).__name__, failure)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
