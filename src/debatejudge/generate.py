"""Pilot debates: a blueprint from our code, a writer request and a blind judge request."""

import argparse
import hashlib
import json
import logging
import random
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from debatejudge.dataset import Example, blind_id, load_split, save_split
from debatejudge.logging_setup import setup_logging
from debatejudge.motions import (
    BANK_PATH,
    PAID_MODEL,
    PROVIDER,
    read_bank,
    representatives,
)
from debatejudge.prompt import build_messages
from debatejudge.schema import (
    GROUPED_CITATION_ERROR,
    TURN_WORDS,
    Debate,
    Turn,
    ValidationError,
    normalize_citations,
    parse_judgement,
    validate_debate,
)
from debatejudge.teacher import (
    RequestBudget,
    TeacherClient,
    TeacherError,
    load_api_key,
    worst_case_cost,
)

# Stage 3 approval: paid usage within these limits, retries included.
MAX_ATTEMPTS = 32
MAX_COST = 0.10

# Six approved train families, one per category.
PILOT_FAMILIES = ("m001", "m019", "m033", "m060", "m114", "m147")
SEED = 20261225
MAX_TRIES = 3  # one request and at most two retries of a failing response
MAX_SIDE_GAP = 0.15
WRITER = {"reasoning": False, "max_tokens": 1200, "temperature": 1.0}
JUDGE = {"reasoning": True, "max_tokens": 6000, "temperature": 0.2}  # includes reasoning tokens

FLAWS = ("drops_a_point", "weak_reason", "no_weighing", "wrong_target", "overclaims")

# What the writer must show, by flaw and losing side. A has no reply after T4, so a flaw
# of B must already be visible in T2; a flaw of A can be answered in T4.
SHORTFALLS = {
    "drops_a_point": {
        "A": "B gives two separate reasons in T2. T3 answers only one and never mentions or "
             "implies an answer to the other. T4 points out that it still stands.",
        "B": "A gives two separate reasons in T1. T2 answers only one. T3 points out that the "
             "other stands. T4 still gives no answer to it, not even indirectly.",
    },
    "weak_reason": {
        "A": "A's main claim in T1 and T3 is only asserted or repeated: no mechanism, example or "
             "consequence shows why it is true. T2 asks for that reason and T3 does not give it.",
        "B": "B's main claim in T2 and T4 is only asserted or repeated: no mechanism, example or "
             "consequence shows why it is true. T3 asks for that reason and T4 does not give it.",
    },
    "no_weighing": {
        "A": "T1 and T3 list benefits but never compare them with B's harm. B compares the two "
             "impacts in T2 or T4 and gives a reason why its own matters more.",
        "B": "T2 and T4 list harms but never compare them with A's benefit: no size, likelihood, "
             "reversibility or who is affected. A compares the two in T3 and gives a reason.",
    },
    "wrong_target": {
        "A": "T3 rebuts a claim that B did not make and leaves B's actual main argument "
             "unanswered. T4 points out the difference.",
        "B": "T2 rebuts a claim that A did not make and leaves A's actual main argument "
             "unanswered. T3 points out the difference. T4 does not repair it.",
    },
    "overclaims": {
        "A": "T1 and T3 claim a total or certain effect that A's own reason supports only partly. "
             "T2 or T4 shows the gap, and A never narrows the claim or closes the gap.",
        "B": "T2 claims a total or certain effect that B's own reason supports only partly. "
             "T3 shows the gap, and T4 repeats the claim without closing it.",
    },
}
GIVEAWAYS = ("as instructed", "blueprint", "intended winner", "i concede", "i cannot answer",
             "i have no answer", "i lose", "my opponent wins")

ROOT = Path(__file__).resolve().parents[2]
WRITER_PROMPT = ROOT / "prompts" / "writer.txt"
JUDGE_PROMPT = ROOT / "prompts" / "judge.txt"
DATA_PATH = ROOT / "data" / "pilot.jsonl"
LOG_PATH = ROOT / "data" / "pilot_requests.jsonl"
LEDGER_PATH = ROOT / "data" / "stage3_usage.jsonl"
SESSIONS_PATH = ROOT / "data" / "stage3_sessions.jsonl"

logger = logging.getLogger(__name__)


class GenerationError(RuntimeError):
    """One example kept failing the automatic checks."""


@dataclass(frozen=True)
class Blueprint:
    family_id: str
    category: str
    motion: str
    intended_winner: str
    flaw: str
    margin: str
    seed: int

    @property
    def example_id(self) -> str:
        return f"pilot-{self.family_id}-{self.intended_winner}"

    @property
    def split(self) -> str:
        return "train"

    @property
    def writer_prompt(self) -> Path:
        return WRITER_PROMPT

    @property
    def writer_extras(self) -> dict:
        """Further fields of the writer request, for blueprints that plan more."""
        return {}


def make_blueprint(family: dict, intended_winner: str, seed: int) -> Blueprint:
    generator = random.Random(f"{seed}:{family['family_id']}:{intended_winner}")
    return Blueprint(family["family_id"], family["category"], family["motion"], intended_winner,
                     generator.choice(sorted(FLAWS)), generator.choice(("clear", "close")), seed)


def select_families(rows: list[dict], ids: tuple[str, ...]) -> list[dict]:
    """The requested families, only if each is an approved train family."""
    by_family = {row["family_id"]: row for row in representatives(rows)}
    chosen = []
    for family_id in ids:
        row = by_family.get(family_id)
        if row is None or row["split"] != "train" or row["review_status"] != "accepted":
            raise ValueError(f"{family_id} is not an approved train family")
        chosen.append(row)
    return chosen


def pilot_blueprints(families: list[dict], seed: int = SEED) -> list[Blueprint]:
    return [make_blueprint(family, winner, seed) for family in families for winner in "AB"]


def _read_prompt(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip()


def _version(path: Path) -> str:
    return hashlib.sha256(_read_prompt(path).encode()).hexdigest()[:12]


def writer_version(prompt: Path | None = None) -> str:
    """The shortfall instructions are part of the writer prompt, so they are versioned with it."""
    text = _read_prompt(prompt or WRITER_PROMPT) + json.dumps(SHORTFALLS, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _writer_messages(blueprint: Blueprint) -> list[dict]:
    loser = "B" if blueprint.intended_winner == "A" else "A"
    request = {
        "motion": blueprint.motion,
        "winner": blueprint.intended_winner,
        "loser": loser,
        "shortfall": SHORTFALLS[blueprint.flaw][loser],
        "shortfall_type": blueprint.flaw,
        "margin": blueprint.margin,
    } | blueprint.writer_extras
    return [{"role": "system", "content": _read_prompt(blueprint.writer_prompt)},
            {"role": "user", "content": json.dumps(request, ensure_ascii=False)}]


def _judge_messages(debate: Debate) -> list[dict]:
    """The same debate payload the student will see, under the judge's instructions."""
    user = build_messages(debate)[-1]
    return [{"role": "system", "content": _read_prompt(JUDGE_PROMPT)}, user]


def check_writer_reply(text: str, motion: str, used_turns: set[str]) -> dict:
    """The debate of one writer reply. Raises ValueError naming the broken rule."""
    body = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    data = json.loads(body)
    turns = data.get("turns") if isinstance(data, dict) else None
    if not isinstance(turns, list) or len(turns) != 4:
        raise ValidationError("the reply needs a list of exactly 4 turns")
    debate = {"motion": motion,
              "turns": [{"speaker": s, "text": t} for s, t in zip("ABAB", turns)]}
    validate_debate(debate)

    a, b = (len(turns[i].split()) + len(turns[i + 2].split()) for i in (0, 1))
    if abs(a - b) / max(a, b) > MAX_SIDE_GAP:
        raise ValidationError(f"A has {a} words and B has {b}; they may differ by at most 15%, "
                              f"with each turn {TURN_WORDS[0]} to {TURN_WORDS[1]} words")
    lowered = " ".join(turns).lower()
    if found := [p for p in GIVEAWAYS if re.search(rf"\b{p}\b", lowered)]:
        raise ValidationError(f"giveaway phrase: {', '.join(found)}")
    if len(set(turns)) < 4 or used_turns.intersection(turns):
        raise ValidationError("a turn repeats another turn")
    return debate


def check_judge_reply(text: str) -> dict:
    """The model's own answer. Grouped citations alone are not worth another request."""
    parsed = parse_judgement(text)
    if parsed.value is None or set(parsed.errors) - {GROUPED_CITATION_ERROR}:
        raise ValidationError("; ".join(parsed.errors))
    return asdict(parsed.value)


def _read_log(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _ask(client, log_path: Path, key: dict, messages: list[dict], options: dict, seed: int,
         check) -> tuple[object, dict]:
    """A checked reply, taken from the log if it is there, else requested and logged.

    Failed replies count across runs, so a restart does not buy new retries.
    """
    earlier = [r for r in _read_log(log_path) if all(r.get(k) == v for k, v in key.items())]
    for record in earlier:
        if record["usable"]:
            try:
                return check(record["reply"]), record
            except ValueError as failure:
                logger.warning("stored reply of %s no longer passes: %s",
                               blind_id(key["example_id"]), failure)

    failures = [r for r in earlier if not r["usable"]]
    while len(failures) < MAX_TRIES:
        sent = list(messages)
        if failures:
            sent += [
                {"role": "assistant", "content": failures[-1]["reply"]},
                {"role": "user", "content": "Your reply broke these rules: "
                 f"{failures[-1]['error']}. Reply again with the whole JSON object."}]
        attempt_seed = seed + len(failures)
        reply = client.complete(sent, seed=attempt_seed, **options)
        try:
            value, error = check(reply.text), None
        except ValueError as failure:
            value, error = None, str(failure)
        record = key | {
            "usable": error is None, "error": error, "seed": attempt_seed, **options,
            "request_id": reply.request_id, "model": reply.model, "provider": reply.provider,
            "prompt_tokens": reply.prompt_tokens, "completion_tokens": reply.completion_tokens,
            "cost": reply.cost, "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "messages": sent, "reply": reply.text,
        }
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")
        if error is None:
            return value, record
        logger.warning("%s %s reply rejected: %s",
                       blind_id(key["example_id"]), key["role"], error)
        failures.append(record)
    raise GenerationError(f"{blind_id(key['example_id'])}: the {key['role']} reply failed "
                          f"{MAX_TRIES} times: "
                          f"{failures[-1]['error']}")


def _provenance(record: dict) -> dict:
    return {k: v for k, v in record.items()
            if k not in ("messages", "reply", "usable", "error", "example_id", "role")}


def generate_example(client, blueprint: Blueprint, *, log: Path,
                     used_turns: set[str] = frozenset()) -> Example:
    """Write one debate and have it judged blind. The result is pending human review."""
    key = {"example_id": blueprint.example_id, "role": "writer",
           "prompt_version": writer_version(blueprint.writer_prompt)}
    debate, writer = _ask(
        client, log, key, _writer_messages(blueprint), WRITER, blueprint.seed,
        lambda text: check_writer_reply(text, blueprint.motion, used_turns))

    # Only the debate goes to the judge: no blueprint, id or writer output besides the turns.
    turns = tuple(Turn(t["speaker"], t["text"]) for t in debate["turns"])
    key = {"example_id": blueprint.example_id, "role": "judge",
           "prompt_version": _version(JUDGE_PROMPT), "debate_request_id": writer["request_id"]}
    judgement, judge = _ask(client, log, key, _judge_messages(Debate(debate["motion"], turns)),
                            JUDGE, blueprint.seed, check_judge_reply)

    return Example(
        example_id=blueprint.example_id, family_id=blueprint.family_id,
        category=blueprint.category, split=blueprint.split, debate=debate, blueprint=asdict(blueprint),
        expected=judgement | {"reasoning": normalize_citations(judgement["reasoning"])},
        judge_output=judgement,
        judge_agrees=judgement["winner"] == blueprint.intended_winner,
        writer=_provenance(writer),
        judge=_provenance(judge) | {"strict_valid": parse_judgement(judge["reply"]).strict_valid})


def run_generation(client, blueprints: list[Blueprint], *, log: Path, path: Path,
              limit: int | None = None) -> list[str]:
    """Generate the missing examples and save after each one. Returns the ids that failed.

    Existing examples, reviewed or not, are never rewritten. A rate limit or an exhausted
    budget propagates; running again continues from the files.
    """
    order = {b.example_id: n for n, b in enumerate(blueprints)}
    examples = load_split(path)
    done = {e.example_id for e in examples}
    failed, added = [], 0
    for blueprint in blueprints:
        if blueprint.example_id in done:
            continue
        if added == limit:
            break
        used = {turn["text"] for e in examples for turn in e.debate["turns"]}
        try:
            example = generate_example(client, blueprint, log=log, used_turns=used)
        except GenerationError as failure:
            logger.error("%s", failure)
            failed.append(blueprint.example_id)
            continue
        examples.append(example)
        examples.sort(key=lambda e: order.get(e.example_id, len(order)))
        save_split(path, examples)
        added += 1
    return failed


def estimate_cost(blueprints: list[Blueprint]) -> dict:
    """Upper bounds in dollars, computed from the real prompts and the longest legal debate."""
    longest = Debate(max((b.motion for b in blueprints), key=len), tuple(
        Turn(s, " ".join(["considerations"] * TURN_WORDS[1])) for s in "ABAB"))
    writer = max(worst_case_cost(PROVIDER, _writer_messages(b), WRITER["max_tokens"])
                 for b in blueprints)
    judge = worst_case_cost(PROVIDER, _judge_messages(longest), JUDGE["max_tokens"])
    return {
        "writer_request_max": round(writer, 6),
        "judge_request_max": round(judge, 6),
        f"{len(blueprints)}_examples_no_retries_max": round(len(blueprints) * (writer + judge), 6),
        f"{MAX_ATTEMPTS}_attempts_max": round(MAX_ATTEMPTS * max(writer, judge), 6),
        "approved_cap": MAX_COST,
    }


def record_session(client: TeacherClient, moment: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"moment": moment, "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
             "account": client.account_status()}
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(entry) + "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m debatejudge.generate")
    parser.add_argument("command", choices=["estimate", "run"])
    parser.add_argument("--limit", type=int, help="generate at most this many new examples")
    arguments = parser.parse_args(argv)
    setup_logging()
    try:
        families = select_families(read_bank(BANK_PATH), PILOT_FAMILIES)
        blueprints = pilot_blueprints(families)
        estimate = estimate_cost(blueprints)
        print(json.dumps(estimate, indent=2))
        if arguments.command == "estimate":
            return 0
        if estimate[f"{MAX_ATTEMPTS}_attempts_max"] > MAX_COST:
            logger.error("the worst case is above the approved cap; nothing was sent")
            return 1

        budget = RequestBudget(LEDGER_PATH, MAX_ATTEMPTS, max_cost=MAX_COST)
        client = TeacherClient(load_api_key(ROOT / ".env"), budget, model=PAID_MODEL,
                               allow_paid=True, provider=PROVIDER)
        record_session(client, "before", SESSIONS_PATH)
        try:
            failed = run_generation(client, blueprints, log=LOG_PATH, path=DATA_PATH,
                               limit=arguments.limit)
        finally:
            record_session(client, "after", SESSIONS_PATH)
            logger.info("attempts %d/%d, spent $%.6f of $%.2f", budget.used, MAX_ATTEMPTS,
                     budget.spent, MAX_COST)

        examples = load_split(DATA_PATH)
        print(f"examples: {len(examples)}/{len(blueprints)}, "
              f"failed: {[blind_id(i) for i in failed] or 'none'}")
        print(f"judge disagreements: {sum(not e.judge_agrees for e in examples)}")
        print("review blind first: python -m debatejudge.review blind")
        return 1 if failed else 0
    except (TeacherError, ValueError) as failure:
        logger.error("%s: %s", type(failure).__name__, failure)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
