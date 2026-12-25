"""The full dataset: a plan frozen before generation, bounded batches and fixed criteria.

Each batch has its own files, frozen settings and limits. Batch 2 tests the repaired writer
prompt with the judge prompt unchanged; the repaired judge is measured apart (rejudge.py).
Nothing printed before the review says which side any debate was planned to win.
"""

import argparse
import dataclasses
import hashlib
import json
import logging
import math
import random
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from debatejudge import generate as gen
from debatejudge.dataset import Example, check_split, load_split
from debatejudge.logging_setup import setup_logging
from debatejudge.motions import (
    BANK_PATH,
    CATEGORIES,
    PAID_MODEL,
    PROVIDER,
    find_leaks,
    read_bank,
    representatives,
)
from debatejudge.review import Files
from debatejudge.schema import Debate, Turn
from debatejudge.teacher import (
    RequestBudget,
    TeacherClient,
    TeacherError,
    load_api_key,
    worst_case_cost,
)

# Approval of the first batch: paid usage within these limits, retries included.
MAX_ATTEMPTS = 60
MAX_COST = 0.06

SEED = 20261226
TRAIN_PER_CATEGORY = 5
FIRST_BATCH = 20  # debates: one train family of each category, both sides
HELD_OUT = ("validation", "test")
# Cross-split word overlaps the reviewer read and judged different (docs/motion_review.md).
REVIEWED_PAIRS = frozenset({("m018", "m135"), ("m059", "m120")})

# Batch 2: the writer prompt changes, and the flaws that worked in batch 1 are planned more often
# while every flaw stays. Both prompts need approval before they exist.
WRITER_V2 = Path(__file__).resolve().parents[2] / "prompts" / "writer_v2.txt"
JUDGE_V2 = Path(__file__).resolve().parents[2] / "prompts" / "judge_v2.txt"
SECOND_BATCH_MIX = (  # per planned winner: the two debates of a family take neighbouring entries
    "weak_reason", "overclaims", "wrong_target", "weak_reason", "overclaims",
    "drops_a_point", "weak_reason", "overclaims", "wrong_target", "no_weighing")

# Fixed before the first request. All must hold before more of the dataset is approved.
CRITERIA = {
    "before_review": {
        "generated": FIRST_BATCH,
        "writer_first_try_min": 16,
        "turn_opening_repeats_max": 4,  # of 80 turns that start with the same three words
    },
    "after_review": {
        "verdict_matches_plan_min": 16,       # of 20 own verdicts
        "opposite_winners_min": 8,            # of 10 families
        "debates_replaced_or_edited_max": 2,  # of 20
        "length_shortcut_range": [0.3, 0.7],  # wide for 20; the full set must reach 0.4-0.6
    },
}

# The criteria of the follow-up experiment for the corrected prompts (stages write and
# judge-new, at least 5 of 6). Reported beside the ones above; added after the batch
# was generated and before any verdict on it, so they are not part of the frozen settings.
PREVIOUS_MATCH_SHARE = 5 / 6  # own verdict against the plan, and the judge against own verdict
# The other two allow no case at all: a changed motion scope, credit for a new T4 argument.

# For batch 2, the strictest threshold of the three sets of criteria for each subject.
CRITERIA_2 = {
    "before_review": CRITERIA["before_review"],
    "after_review": {
        "verdict_matches_plan_min": 17,
        "opposite_winners_min": 8,
        "debates_replaced_or_edited_max": 2,
        "length_shortcut_range": [0.4, 0.6],
        "also_required": "no change of motion scope, the judge agrees in at least 5 of 6, "
                         "no credit for a new T4 argument",
    },
}
BATCH_CRITERIA = {1: CRITERIA, 2: CRITERIA_2}
# Which results of batch 2 measure the judge that produced it, not the writer or the data.
JUDGE_RESULTS = ("judge_matches_your_verdict", "new_t4_credit")

ROOT = Path(__file__).resolve().parents[2]
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Paths:
    data: Path = ROOT / "data"
    number: int = 1

    @property
    def _suffix(self) -> str:
        return "" if self.number == 1 else f"_b{self.number}"

    @property
    def train(self) -> Path:
        return self.data / f"train{self._suffix}.jsonl"

    @property
    def log(self) -> Path:
        return self.data / f"train{self._suffix}_requests.jsonl"

    @property
    def ledger(self) -> Path:
        return self.data / f"batch{self.number}_usage.jsonl"

    @property
    def sessions(self) -> Path:
        return self.data / f"batch{self.number}_sessions.jsonl"

    @property
    def config(self) -> Path:
        return self.data / f"generation_config{self._suffix}.json"


@dataclass(frozen=True)
class DatasetBlueprint(gen.Blueprint):
    data_split: str

    @property
    def split(self) -> str:
        return self.data_split

    @property
    def example_id(self) -> str:
        return f"{self.split}-{self.family_id}-{self.intended_winner}"


@dataclass(frozen=True)
class RepairBlueprint(DatasetBlueprint):
    longer: str  # the side asked to use more words, balanced against the planned winner

    @property
    def writer_prompt(self) -> Path:
        return WRITER_V2

    @property
    def writer_extras(self) -> dict:
        return {"longer": self.longer}


# The plan

def _shuffled(families: list[dict], label: str) -> list[dict]:
    ordered = sorted(families, key=lambda f: f["family_id"])
    random.Random(f"{SEED}:{label}").shuffle(ordered)
    return ordered


def train_families(rows: list[dict]) -> list[dict]:
    """Five new train families per category, in rounds that each hold every category."""
    pools = {category: [] for category in CATEGORIES}
    for family in representatives(rows):
        if (family["split"] == "train" and family["review_status"] == "accepted"
                and not family.get("hold") and family["family_id"] not in gen.PILOT_FAMILIES):
            pools[family["category"]].append(family)
    for category, pool in pools.items():
        if len(pool) < TRAIN_PER_CATEGORY:
            raise ValueError(f"{category} has only {len(pool)} new train families")
        pools[category] = _shuffled(pool, category)
    return [pools[category][n] for n in range(TRAIN_PER_CATEGORY) for category in CATEGORIES]


def _blueprint(family: dict, winner: str, flaw: str, margin: str, split: str) -> DatasetBlueprint:
    return DatasetBlueprint(family["family_id"], family["category"], family["motion"], winner,
                            flaw, margin, SEED, split)


def train_blueprints(families: list[dict]) -> list[DatasetBlueprint]:
    """Both sides of every family. Weaknesses and margins rotate instead of being drawn, so
    that each batch is balanced; the shift per round keeps a category from repeating one."""
    plans = []
    for index, family in enumerate(families):
        round_, place = divmod(index, len(CATEGORIES))
        for side, winner in enumerate("AB"):
            flaw = gen.FLAWS[(place + round_ + 2 * side) % len(gen.FLAWS)]
            margin = ("clear", "close")[(round_ + place + side) % 2]
            plans.append(_blueprint(family, winner, flaw, margin, "train"))
    return plans


def held_out_blueprints(rows: list[dict], split: str) -> list[DatasetBlueprint]:
    """One debate per family, half planned for each side."""
    families = _shuffled([f for f in representatives(rows) if f["split"] == split], split)
    return [_blueprint(family, "AB"[n % 2], gen.FLAWS[(n // 2) % len(gen.FLAWS)],
                       ("clear", "close")[(n // 2) % 2], split)
            for n, family in enumerate(families)]


def full_plan(rows: list[dict]) -> dict[str, list[DatasetBlueprint]]:
    return {"train": train_blueprints(train_families(rows))} | {
        split: held_out_blueprints(rows, split) for split in HELD_OUT}


def first_batch(rows: list[dict]) -> list[DatasetBlueprint]:
    return full_plan(rows)["train"][:FIRST_BATCH]


def second_batch(rows: list[dict]) -> list[RepairBlueprint]:
    """Both sides of the next family of every category."""
    families = train_families(rows)[FIRST_BATCH // 2:FIRST_BATCH]
    plans = []
    for index, family in enumerate(families):
        for side, winner in enumerate("AB"):
            flaw = SECOND_BATCH_MIX[(index + side) % len(SECOND_BATCH_MIX)]
            margin = ("clear", "close")[(index + side) % 2]
            longer = winner if index % 2 == 0 else "AB"[1 - side]
            plans.append(RepairBlueprint(family["family_id"], family["category"],
                                         family["motion"], winner, flaw, margin, SEED, "train",
                                         longer))
    return plans


def batch_plan(rows: list[dict], number: int) -> list[DatasetBlueprint]:
    return {1: first_batch, 2: second_batch}[number](rows)


# Freezing

def _hash(plan) -> str:
    return hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()


def _repair_settings(rows: list[dict]) -> dict:
    """Both repaired prompts are frozen, so that the judge cannot be tuned on the new batch."""
    for prompt in (WRITER_V2, JUDGE_V2):
        if not prompt.is_file():
            raise ValueError(f"{prompt.name} does not exist yet: the repaired prompt needs "
                             "approval")
    plan = second_batch(rows)
    return {
        "batch": 2, "model": PAID_MODEL, "provider": PROVIDER.tag, "seed": SEED,
        "writer_version": gen.writer_version(WRITER_V2),
        "judge_version": gen._version(gen.JUDGE_PROMPT),
        "judge_repair_version": gen._version(JUDGE_V2),
        "writer_options": gen.WRITER, "judge_options": gen.JUDGE,
        "families": list(dict.fromkeys(b.family_id for b in plan)),
        "plan_sha256": _hash([dataclasses.asdict(b) for b in plan]),
        "max_attempts": MAX_ATTEMPTS, "max_cost": MAX_COST,
        "criteria": CRITERIA_2,
    }


def _settings(rows: list[dict], number: int = 1) -> dict:
    """Everything the batch depends on. Planned winners appear only inside a hash."""
    if number != 1:
        return _repair_settings(rows)
    plan = full_plan(rows)
    serialized = {split: [dataclasses.asdict(b) for b in blueprints]
                  for split, blueprints in plan.items()}
    selected = {split: list(dict.fromkeys(b.family_id for b in blueprints))
                for split, blueprints in plan.items()}
    return {
        "model": PAID_MODEL, "provider": PROVIDER.tag, "seed": SEED,
        "writer_version": gen.writer_version(), "judge_version": gen._version(gen.JUDGE_PROMPT),
        "writer_options": gen.WRITER, "judge_options": gen.JUDGE,
        "families": selected,
        "first_batch_families": selected["train"][:FIRST_BATCH // 2],
        "plan_sha256": _hash(serialized),
        "max_attempts": MAX_ATTEMPTS, "max_cost": MAX_COST,
        "criteria": CRITERIA,
    }


def freeze(paths: Paths, rows: list[dict]) -> None:
    if paths.config.exists():
        raise ValueError(f"already frozen in {paths.config.name}")
    content = {"frozen_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               **_settings(rows, paths.number)}
    paths.data.mkdir(parents=True, exist_ok=True)
    paths.config.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8")


def check_frozen(paths: Paths, rows: list[dict]) -> None:
    if not paths.config.is_file():
        raise ValueError("nothing is frozen yet: run the freeze command first")
    frozen = json.loads(paths.config.read_text(encoding="utf-8"))
    current = json.loads(json.dumps(_settings(rows, paths.number)))
    if changed := [key for key, value in current.items() if frozen.get(key) != value]:
        raise ValueError(f"changed since {paths.config.name} was frozen: {', '.join(changed)}")


# Generation

def run_batch(client, rows: list[dict], paths: Paths) -> list[str]:
    """Generate what is missing of one batch. Returns the ids that failed."""
    check_frozen(paths, rows)
    return gen.run_generation(client, batch_plan(rows, paths.number), log=paths.log,
                              path=paths.train)


def estimate_cost(blueprints: list[DatasetBlueprint]) -> dict:
    """Upper bounds in dollars. The budget itself reserves each attempt before sending it."""
    longest = Debate(max((b.motion for b in blueprints), key=len), tuple(
        Turn(s, " ".join(["considerations"] * 110)) for s in "ABAB"))
    writer = max(worst_case_cost(PROVIDER, gen._writer_messages(b), gen.WRITER["max_tokens"])
                 for b in blueprints)
    judge = worst_case_cost(PROVIDER, gen._judge_messages(longest), gen.JUDGE["max_tokens"])
    return {
        "writer_request_max": round(writer, 6),
        "judge_request_max": round(judge, 6),
        "no_retries_max": round(len(blueprints) * (writer + judge), 6),
        "approved_cap": MAX_COST,
    }


# Checks

@dataclass(frozen=True)
class Result:
    value: str
    required: str
    passed: bool


def _words(example: Example) -> list[int]:
    return [len(turn["text"].split()) for turn in example.debate["turns"]]


def _first_tries(paths: Paths) -> int:
    """Examples whose first writer reply passed the automatic checks."""
    first: dict[str, bool] = {}
    for record in gen._read_log(paths.log):
        if record["role"] == "writer":
            first.setdefault(record["example_id"], record["usable"])
    return sum(first.values())


def checks_before_review(paths: Paths, rows: list[dict]) -> dict[str, Result]:
    """Checks that say nothing about who wins."""
    limits = BATCH_CRITERIA[paths.number]["before_review"]
    examples = load_split(paths.train)
    budget = RequestBudget(paths.ledger, MAX_ATTEMPTS, max_cost=MAX_COST)

    # Pair rules compare winners, so only the rest of the split rules apply here.
    problems = [p for p in check_split(examples) if not p.startswith("family ")]
    earlier = [paths.data / "pilot.jsonl"] + [Paths(paths.data, n).train
                                              for n in range(1, paths.number)]
    used = {turn["text"] for path in earlier for e in load_split(path)
            for turn in e.debate["turns"]}
    problems += ["a turn repeats an earlier debate" for e in examples
                 for turn in e.debate["turns"] if turn["text"] in used]

    openings = Counter(" ".join(turn["text"].lower().split()[:3])
                       for e in examples for turn in e.debate["turns"])
    most = max(openings.values(), default=0)

    selected = {f["family_id"] for f in train_families(rows)}
    used_rows = [r for r in representatives(rows)
                 if r["family_id"] in selected or r["split"] in HELD_OUT]
    leaks = sum(leak.cross_split and (leak.id_a, leak.id_b) not in REVIEWED_PAIRS
                for leak in find_leaks(used_rows))

    first_tries = _first_tries(paths)
    results = {
        "generated": Result(f"{len(examples)} of {limits['generated']}", "all",
                            len(examples) == limits["generated"]),
        "attempts": Result(str(budget.used), f"at most {MAX_ATTEMPTS}",
                           budget.used <= MAX_ATTEMPTS),
        "cost": Result(f"${budget.spent:.6f}", f"at most ${MAX_COST}", budget.spent <= MAX_COST),
        "writer_first_try": Result(f"{first_tries} of {limits['generated']}",
                                   f"at least {limits['writer_first_try_min']}",
                                   first_tries >= limits["writer_first_try_min"]),
        "structure": Result(f"{len(problems)} problems", "none", not problems),
        "turn_openings": Result(f"most repeated: {most}",
                                f"at most {limits['turn_opening_repeats_max']}",
                                most <= limits["turn_opening_repeats_max"]),
        "unreviewed_similar_motions_across_splits": Result(str(leaks), "none", leaks == 0),
    }
    if asked := [(e, _words(e)) for e in examples if "longer" in e.blueprint]:
        followed = sum((w[0] + w[2] > w[1] + w[3]) == (e.blueprint["longer"] == "A")
                       and w[0] + w[2] != w[1] + w[3] for e, w in asked)
        results["longer_side_as_asked"] = Result(f"{followed} of {len(asked)}",
                                                 "reported only", True)
    return results


def _shortcut(picks: list[tuple[int, int, str]], limits: list[float]) -> Result:
    """How often the side with the larger number won, over the debates where they differ."""
    low, high = limits
    differing = [(a, b, winner) for a, b, winner in picks if a != b]
    wins = sum(winner == ("A" if a > b else "B") for a, b, winner in differing)
    required = f"{low:.0%} to {high:.0%}"
    if not differing:
        return Result("no debate differs", required, True)
    return Result(f"{wins} of {len(differing)}", required,
                  low <= wins / len(differing) <= high)


def _all_verdicts(files: Files, examples: list[Example]) -> dict[str, dict]:
    verdicts = {e.example_id: files.verdict_for(e) for e in examples}
    if waiting := sum(v is None for v in verdicts.values()):
        raise ValueError(f"{waiting} debates still need your own verdict")
    return verdicts


def checks_after_review(paths: Paths) -> dict[str, Result]:
    """Checks on the reviewer's own verdicts on the generated texts."""
    limits, files = BATCH_CRITERIA[paths.number]["after_review"], Files(paths.train)
    examples = load_split(paths.train)
    verdicts = _all_verdicts(files, examples)
    winners = {example_id: verdict["winner"] for example_id, verdict in verdicts.items()}

    families: dict[str, set[str]] = {}
    for example in examples:
        families.setdefault(example.family_id, set()).add(winners[example.example_id])
    matches = sum(winners[e.example_id] == e.blueprint["intended_winner"] for e in examples)
    agreed = sum(winners[e.example_id] == e.judge_output["winner"] for e in examples)
    opposite = sum(len(sides) == 2 for sides in families.values())
    replaced = {entry["example_id"] for entry in gen._read_log(files.decisions)
                if entry["action"] in ("edited", "rejected")}

    words = [(_words(e), winners[e.example_id]) for e in examples]
    bounds = limits["length_shortcut_range"]
    results = {
        "verdict_matches_plan": Result(f"{matches} of {len(examples)}",
                                       f"at least {limits['verdict_matches_plan_min']}",
                                       matches >= limits["verdict_matches_plan_min"]),
        "opposite_winners": Result(f"{opposite} of {len(families)}",
                                   f"at least {limits['opposite_winners_min']}",
                                   opposite >= limits["opposite_winners_min"]),
        "debates_replaced_or_edited": Result(
            f"{len(replaced)} of {len(examples)}",
            f"at most {limits['debates_replaced_or_edited_max']}",
            len(replaced) <= limits["debates_replaced_or_edited_max"]),
        "longer_side_wins": _shortcut([(w[0] + w[2], w[1] + w[3], x) for w, x in words],
                                      bounds),
        "longer_closing_turn_wins": _shortcut([(w[2], w[3], x) for w, x in words], bounds),
        "judge_agrees_with_you": Result(f"{agreed} of {len(examples)}", "reported only", True),
    }
    if paths.number > 1:  # required from batch 2 on, not only reported
        del results["judge_agrees_with_you"]
        strict = previous_criteria(paths)
        results |= {name: strict[name]
                    for name in ("motion_scope_changes", *JUDGE_RESULTS)}
    return results


def flaw_rates(paths: Paths) -> dict[str, tuple[int, int]]:
    """By planned flaw: verdicts equal to the planned winner, and debates."""
    examples = load_split(paths.train)
    verdicts = _all_verdicts(Files(paths.train), examples)
    rates: dict[str, tuple[int, int]] = {}
    for example in examples:
        matched, total = rates.get(example.blueprint["flaw"], (0, 0))
        won = verdicts[example.example_id]["winner"] == example.blueprint["intended_winner"]
        rates[example.blueprint["flaw"]] = (matched + won, total + 1)
    return rates


def mix_baseline(reference: Paths, blueprints: list[DatasetBlueprint]) -> float:
    """Matches expected if nothing but the mix of flaws changed since the reference batch."""
    rates = flaw_rates(reference)
    return sum(rates[b.flaw][0] / rates[b.flaw][1] for b in blueprints)


def side_rates(paths: Paths) -> dict[str, tuple[int, int]]:
    """Verdicts equal to the planned winner: overall, and by the side that was planned."""
    examples = load_split(paths.train)
    verdicts = _all_verdicts(Files(paths.train), examples)
    rates = {}
    for name, sides in (("all", "AB"), ("planned A", "A"), ("planned B", "B")):
        chosen = [e for e in examples if e.blueprint["intended_winner"] in sides]
        rates[name] = (sum(verdicts[e.example_id]["winner"] == e.blueprint["intended_winner"]
                           for e in chosen), len(chosen))
    return rates


def select_train(data: Path) -> list[tuple[str, str, str]]:
    """Which reviewed debates enter the train set, one per winner and family. Reads only."""
    approved, rows = {}, {}
    for number in BATCH_CRITERIA:
        files = Files(Paths(data, number).train)
        if not files.source.is_file():
            continue
        _all_verdicts(files, load_split(files.source))  # choosing by winner needs them all
        for example in files.examples():
            if example.review_status == "rejected":
                rows[example.example_id] = ("rejected", example.note)
            elif example.review_status not in ("accepted", "corrected"):
                rows[example.example_id] = ("undecided", "no approved judgement yet")
            else:
                key = (example.family_id, example.expected["winner"])
                missed = example.expected["winner"] != example.blueprint["intended_winner"]
                approved.setdefault(key, []).append((missed, example.example_id))
    for candidates in approved.values():
        (_, chosen), *others = sorted(candidates)
        rows[chosen] = ("train", "approved")
        for _, example_id in others:
            rows[example_id] = ("reserve", "approved, but its family already has this winner")
    return [(example_id, *rows[example_id]) for example_id in sorted(rows)]


def _t4_answers(files: Files, examples: list[Example]) -> dict[str, bool]:
    """The first recorded answer about each generated debate and its original judgement."""
    generated = {e.example_id: e.debate for e in examples}
    answers: dict[str, bool] = {}
    for entry in gen._read_log(files.decisions):
        example_id, credit = entry["example_id"], entry.get("new_t4_credit")
        if credit is not None and entry["before"]["debate"] == generated[example_id]:
            answers.setdefault(example_id, credit)
    return answers


def previous_criteria(paths: Paths) -> dict[str, Result]:
    """The follow-up experiment's criteria, on the reviewer's verdicts on the generated texts."""
    files, examples = Files(paths.train), load_split(paths.train)
    verdicts = _all_verdicts(files, examples)
    total = len(examples)
    needed = math.ceil(total * PREVIOUS_MATCH_SHARE)

    def matching(expected_winner) -> Result:
        count = sum(verdicts[e.example_id]["winner"] == expected_winner(e) for e in examples)
        return Result(f"{count} of {total}", f"at least {needed} of {total}", count >= needed)

    scopes = Counter(v.get("motion_scope") for v in verdicts.values())
    scope_value = f"{scopes['narrowed']} narrowed, {scopes['widened']} widened"
    if scopes[None]:
        scope_value += f", {scopes[None]} not recorded"

    t4 = _t4_answers(files, examples)
    t4_value = f"{sum(t4.values())} of {len(t4)}"
    if missing := total - len(t4):
        t4_value += f", {missing} not recorded"

    return {
        "verdict_matches_plan": matching(lambda e: e.blueprint["intended_winner"]),
        "motion_scope_changes": Result(scope_value, "none", scopes["kept"] == total),
        "judge_matches_your_verdict": matching(lambda e: e.judge_output["winner"]),
        "new_t4_credit": Result(t4_value, "none", len(t4) == total and not any(t4.values())),
    }


def print_results(results: dict[str, Result]) -> None:
    for name, result in results.items():
        print(f"{'pass' if result.passed else 'FAIL'}  {name}: {result.value} "
              f"(required: {result.required})")


# Command line

def _report_groups(paths: Paths) -> dict[str, dict[str, Result]]:
    if paths.number == 1:
        return {"Follow-up experiment criteria (write, judge-new)": previous_criteria(paths),
                "This batch's criteria": checks_after_review(paths)}
    results = checks_after_review(paths)
    return {
        "Writer and data": {n: r for n, r in results.items() if n not in JUDGE_RESULTS},
        "The judge that produced the batch (prompt unchanged)":
            {n: results[n] for n in JUDGE_RESULTS},
    }


def _print_mix(rows: list[dict], paths: Paths) -> None:
    print("\nMatches by planned winner (this batch, batch 1)")
    earlier = side_rates(Paths(paths.data, 1))
    for name, (matched, total) in side_rates(paths).items():
        before = earlier[name]
        print(f"  {name}: {matched}/{total} ({matched / total:.0%}), "
              f"{before[0]}/{before[1]} ({before[0] / before[1]:.0%})")
    reference = flaw_rates(Paths(paths.data, 1))
    print("\nMatches by flaw (this batch, batch 1)")
    for flaw, (matched, total) in flaw_rates(paths).items():
        before = reference[flaw]
        print(f"  {flaw}: {matched}/{total}, {before[0]}/{before[1]}")
    expected = mix_baseline(Paths(paths.data, 1), batch_plan(rows, paths.number))
    print(f"  the flaw mix alone, at batch 1 rates: {expected:.1f} of {FIRST_BATCH}")


def _run_command(rows: list[dict], paths: Paths) -> int:
    check_frozen(paths, rows)
    estimate = estimate_cost(batch_plan(rows, paths.number))
    print(json.dumps(estimate, indent=2))
    if estimate["no_retries_max"] > MAX_COST:
        logger.error("the worst case without retries is above the cap; nothing was sent")
        return 1
    budget = RequestBudget(paths.ledger, MAX_ATTEMPTS, max_cost=MAX_COST)
    client = TeacherClient(load_api_key(ROOT / ".env"), budget, model=PAID_MODEL,
                           allow_paid=True, provider=PROVIDER)
    gen.record_session(client, "before", paths.sessions)
    try:
        failed = run_batch(client, rows, paths)
    finally:
        gen.record_session(client, "after", paths.sessions)
        logger.info("attempts %d/%d, spent $%.6f of $%.2f", budget.used, MAX_ATTEMPTS,
                    budget.spent, MAX_COST)
    print(f"examples: {len(load_split(paths.train))}/{FIRST_BATCH}, failed: {len(failed)}")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m debatejudge.batch")
    parser.add_argument("command", choices=["freeze", "run", "check", "report", "select"],
                        help="check: before your review; report and select: after all your "
                             "verdicts")
    parser.add_argument("--batch", type=int, choices=sorted(BATCH_CRITERIA), default=1)
    arguments = parser.parse_args(argv)
    command = arguments.command
    setup_logging()
    paths = Paths(number=arguments.batch)
    try:
        rows = read_bank(BANK_PATH)
        if command == "select":
            chosen = select_train(paths.data)
            for example_id, group, reason in chosen:
                print(f"{group:9}  {example_id}  {reason}")
            print(dict(Counter(group for _, group, _ in chosen)))
            return 0
        if command == "freeze":
            freeze(paths, rows)
            print(f"frozen in {paths.config}")
            return 0
        if command == "run":
            return _run_command(rows, paths)
        if command == "check":
            groups = {"Before review": checks_before_review(paths, rows)}
        else:
            groups = _report_groups(paths)
        for title, results in groups.items():
            print(f"\n{title}")
            print_results(results)
        if command == "report" and paths.number > 1:
            _print_mix(rows, paths)
        return 0 if all(r.passed for g in groups.values() for r in g.values()) else 1
    except (TeacherError, ValueError) as failure:
        logger.error("%s: %s", type(failure).__name__, failure)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
