"""Motion bank: generation in small batches, splits and leakage checks."""

import argparse
import csv
import json
import logging
import math
import random
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path

from debatejudge.logging_setup import setup_logging
from debatejudge.schema import MOTION_WORDS
from debatejudge.teacher import (
    Provider,
    RequestBudget,
    TeacherClient,
    TeacherError,
    load_api_key,
)

CATEGORIES = (
    "education", "technology", "environment", "health", "economy",
    "transport and cities", "law and justice", "work", "culture and media",
    "government and society",
)
QUOTAS = {"train": 75, "validation": 20, "test": 30}
FIELDS = ("motion_id", "family_id", "category", "motion", "split", "review_status", "note", "hold")
SEED = 20261224
PER_BATCH = 16
DAILY_LIMIT = 50

# Paid usage is approved for stage 2 only, within these limits (retries included).
MAX_ATTEMPTS = 16
MAX_COST = 0.10
PAID_MODEL = "google/gemma-4-31b-it"
PROVIDER = Provider("primeintellect/fp8", "PrimeIntellect", 0.097, 0.163)

ROOT = Path(__file__).resolve().parents[2]
PROMPT_PATH = ROOT / "prompts" / "motions.txt"
BANK_PATH = ROOT / "data" / "motions.csv"
BATCH_LOG_PATH = ROOT / "data" / "motion_batches.jsonl"
LEDGER_PATH = ROOT / "data" / "api_usage.jsonl"

# Words that say how a policy acts, not what it acts on. They would cause false matches.
STOPWORDS = frozenset("""a an the of to in on for from by with and or be is are should must would
their its all more than as at not no only every any ban banned require required allow allowed
abolish replace introduce mandatory government governments national""".split())

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Family:
    family_id: str
    category: str


@dataclass(frozen=True)
class Leak:
    id_a: str
    id_b: str
    score: float
    cross_split: bool


def parse_motion_batch(text: str) -> list[str]:
    """The motions of one reply that satisfy the input rules. Raises ValueError if unusable."""
    body = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    data = json.loads(body)
    motions = data.get("motions") if isinstance(data, dict) else None
    if not isinstance(motions, list):
        raise ValueError('the reply has no "motions" list')
    low, high = MOTION_WORDS
    kept = [m.strip() for m in motions
            if isinstance(m, str) and low <= len(m.split()) <= high and re.search("[A-Za-z]", m)]
    if len(kept) < len(motions):
        log.warning("dropped %d motions that break the input rules", len(motions) - len(kept))
    return kept


def _normalized(motion: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", motion.lower()))


def add_motions(rows: list[dict], motions: list[str], category: str) -> list[dict]:
    """Append motions that are not exact duplicates, each as its own unreviewed family."""
    rows = list(rows)
    seen = {_normalized(row["motion"]) for row in rows}
    for motion in motions:
        if _normalized(motion) in seen:
            log.warning("skipped duplicate motion: %s", motion)
            continue
        seen.add(_normalized(motion))
        number = f"m{len(rows) + 1:03d}"
        rows.append({"motion_id": number, "family_id": number, "category": category,
                     "motion": motion, "split": "", "review_status": "pending", "note": "", "hold": ""})
    return rows


def assign_splits(families: list[Family], quotas: dict[str, int], seed: int, *,
                  current: dict[str, str] | None = None,
                  held: set[str] = frozenset()) -> dict[str, str]:
    """One split per family id. Existing assignments stay; only open places are filled.

    Places go to the category that has the fewest families in that split. Held families
    and everything left over are reserve.
    """
    unique: dict[str, str] = {}
    for family in families:
        unique.setdefault(family.family_id, family.category)  # its debates use the first motion
    free = {f: c for f, c in unique.items() if f not in held}
    if len(free) < (needed := sum(quotas.values())):
        raise ValueError(f"need at least {needed} families, have {len(free)}")

    splits = {f: name for f, name in (current or {}).items() if f in free and name in quotas}
    pools: dict[str, list[str]] = {}
    for family_id, category in sorted(free.items()):
        if family_id not in splits:
            pools.setdefault(category, []).append(family_id)
    generator = random.Random(seed)
    for category in sorted(pools):
        generator.shuffle(pools[category])

    for name in sorted(quotas, key=quotas.get):  # smallest first, so each gets every category
        counts = Counter(free[f] for f, assigned in splits.items() if assigned == name)
        for _ in range(quotas[name] - counts.total()):
            open_categories = [c for c in sorted(pools) if pools[c]]
            if not open_categories:
                raise ValueError(f"no family left to fill {name}")
            category = min(open_categories, key=lambda c: counts[c])
            splits[pools[category].pop()] = name
            counts[category] += 1
    return {family_id: splits.get(family_id, "reserve") for family_id in unique}


def representatives(rows: list[dict]) -> list[dict]:
    """The first motion of every family, the only one that becomes a debate."""
    first: dict[str, dict] = {}
    for row in rows:
        first.setdefault(row["family_id"], row)
    return list(first.values())


def _content_words(motion: str) -> Counter:
    words = (w for w in re.findall(r"[a-z]+", motion.lower()) if w not in STOPWORDS)
    stems = (w[:-3] + "y" if w.endswith("ies") else w.removesuffix("s") for w in words)
    return Counter(stems)


def find_leaks(rows: list[dict], threshold: float = 0.35) -> list[Leak]:
    """Pairs from different families whose motions share rare words. A human decides."""
    words = [_content_words(row["motion"]) for row in rows]
    frequency = Counter(word for counts in words for word in counts)

    def vector(counts: Counter) -> dict[str, float]:
        weighted = {w: n * math.log(1 + len(rows) / frequency[w]) for w, n in counts.items()}
        norm = math.hypot(*weighted.values()) or 1.0
        return {w: value / norm for w, value in weighted.items()}

    vectors = [vector(counts) for counts in words]
    leaks = []
    for (i, a), (j, b) in combinations(enumerate(rows), 2):
        if a["family_id"] == b["family_id"]:
            continue
        score = sum(value * vectors[j].get(word, 0) for word, value in vectors[i].items())
        if score >= threshold:
            cross = a["split"] != b["split"]
            leaks.append(Leak(a["motion_id"], b["motion_id"], round(score, 2), cross))
    return sorted(leaks, key=lambda leak: -leak.score)


def check_bank(rows: list[dict]) -> list[str]:
    """Broken rules of the bank; an empty list means the structure is valid."""
    problems = []
    splits: dict[str, set[str]] = {}
    for row in rows:
        splits.setdefault(row["family_id"], set()).add(row["split"])
    problems += [f"family {f} is in two splits" for f, names in splits.items() if len(names) > 1]
    used = representatives(rows)
    problems += [f"family {r['family_id']} is held but assigned to {r['split']}"
                 for r in used if r.get("hold") and r["split"] != "reserve"]
    counts = Counter(r["split"] for r in used)
    for name, quota in QUOTAS.items():
        if counts[name] != quota:
            problems.append(f"{name} has {counts[name]} families, expected {quota}")
        missing = set(CATEGORIES) - {r["category"] for r in used if r["split"] == name}
        if missing:
            problems.append(f"{name} is missing categories: {', '.join(sorted(missing))}")
    return problems


def _messages(category: str, per_batch: int, earlier: list[dict]) -> list[dict]:
    used = "\n".join(f"- {row['motion']}" for row in earlier) or "(none yet)"
    request = f"Category: {category}\nNumber of motions: {per_batch}\n\nAlready used:\n{used}"
    return [{"role": "system", "content": PROMPT_PATH.read_text(encoding="utf-8").strip()},
            {"role": "user", "content": request}]


def _category_count(rows: list[dict], category: str) -> int:
    return sum(row["category"] == category for row in rows)


def _add_up_to(rows: list[dict], reply: str, category: str, per_batch: int) -> list[dict]:
    """Add motions from one reply until the category is full. Earlier rows never change."""
    missing = per_batch - _category_count(rows, category)
    grown = add_motions(rows, parse_motion_batch(reply), category)
    return grown[:len(rows) + max(missing, 0)]


def generate_bank(client, rows: list[dict], batches, per_batch: int, *, log: Path,
                  limit: int | None = None) -> list[dict]:
    """Replay stored replies in order, then ask once per category for its missing motions."""
    records = []
    if log.is_file():
        records = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    for record in records:
        if record["usable"]:
            rows = _add_up_to(rows, record["reply"], record["category"], per_batch)

    sent = 0
    for category in batches:
        missing = per_batch - _category_count(rows, category)
        if missing <= 0:
            continue
        if sent == limit:
            break
        messages = _messages(category, missing, rows)
        seed = SEED + len(records) + sent
        reply = client.complete(messages, reasoning=False, seed=seed)
        sent += 1
        try:
            motions, failure = parse_motion_batch(reply.text), None
        except ValueError as error:
            motions, failure = [], error
        record = {
            "category": category, "usable": bool(motions), "requested": missing, "seed": seed,
            "temperature": 1.0, "reasoning": False, "request_id": reply.request_id,
            "model": reply.model, "provider": reply.provider, "cost": reply.cost,
            "prompt_tokens": reply.prompt_tokens, "completion_tokens": reply.completion_tokens,
            "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "messages": messages, "reply": reply.text,
        }
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("a", encoding="utf-8") as file:
            file.write(json.dumps(record, ensure_ascii=False) + "\n")
        if not motions:
            raise TeacherError(f"unusable reply for {category}: {failure or 'no valid motion'}")
        rows = _add_up_to(rows, reply.text, category, per_batch)
    return rows


def read_bank(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def write_bank(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _with_splits(rows: list[dict]) -> list[dict]:
    families = [Family(row["family_id"], row["category"]) for row in rows]
    used = representatives(rows)
    splits = assign_splits(families, QUOTAS, SEED,
                           current={r["family_id"]: r["split"] for r in used},
                           held={r["family_id"] for r in used if r.get("hold")})
    return [row | {"split": splits[row["family_id"]]} for row in rows]


def _client() -> TeacherClient:
    budget = RequestBudget(LEDGER_PATH, MAX_ATTEMPTS, DAILY_LIMIT, max_cost=MAX_COST)
    return TeacherClient(load_api_key(ROOT / ".env"), budget, model=PAID_MODEL,
                         allow_paid=True, provider=PROVIDER)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m debatejudge.motions")
    parser.add_argument("command", choices=["quota", "generate", "split", "check"])
    parser.add_argument("--limit", type=int, help="send at most this many requests")
    arguments = parser.parse_args(argv)
    command = arguments.command
    setup_logging()
    try:
        if command == "quota":
            print(json.dumps(_client().account_status(), indent=2))
            return 0

        rows = read_bank(BANK_PATH)
        if command == "generate":
            if any(row["review_status"] != "pending" or row["note"] or row.get("hold")
                   or row["family_id"] != row["motion_id"] for row in rows):
                log.error("%s holds review work and will not be overwritten", BANK_PATH.name)
                return 1
            try:
                generate_bank(_client(), [], CATEGORIES, PER_BATCH, log=BATCH_LOG_PATH,
                              limit=arguments.limit)
            finally:
                # Keep whatever was generated, also when a later batch failed.
                rows = generate_bank(None, [], [], PER_BATCH, log=BATCH_LOG_PATH)
                if rows:
                    write_bank(BANK_PATH, rows)
                log.info("saved %d motions", len(rows))
        complete = all(_category_count(rows, c) == PER_BATCH for c in CATEGORIES)
        if command == "split" or (command == "generate" and complete):
            rows = _with_splits(rows)
            write_bank(BANK_PATH, rows)

        print(f"motions: {len(rows)}, families: {len({r['family_id'] for r in rows})}")
        print("per category:", {c: _category_count(rows, c) for c in CATEGORIES})
        print("families per split:",
              dict(Counter(r["split"] or "unassigned" for r in representatives(rows))))
        assigned = any(row["split"] for row in rows)
        problems, leaks = check_bank(rows) if assigned else [], find_leaks(rows)
        print("problems:", problems or "none")
        print(f"similar pairs to review: {len(leaks)}")
        by_id = {row["motion_id"]: row for row in rows}
        for leak in leaks:
            a, b = by_id[leak.id_a], by_id[leak.id_b]
            flag = "CROSS-SPLIT" if leak.cross_split else "same split"
            print(f"  {leak.score} {flag}: {a['motion_id']} [{a['split']}] {a['motion']}"
                  f" | {b['motion_id']} [{b['split']}] {b['motion']}")
        return 1 if problems else 0
    except (TeacherError, ValueError) as failure:
        log.error("%s: %s", type(failure).__name__, failure)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
