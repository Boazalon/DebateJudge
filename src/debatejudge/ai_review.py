"""AI-assisted review of the remaining debates, by a model in a separate session.

The reviewing model reads batch files and writes results files; nothing changes in the data until
`import` is run. Validation and test are judged blind: the file with their labels is written only
after every blind verdict is in, and a verdict changed after that is refused. This is recorded as
AI review, never as a human one.
"""

import argparse
import hashlib
import json
import logging
import random
from collections import Counter
from pathlib import Path

from debatejudge.dataset import blind_id
from debatejudge.final_review import APPROVED, _all
from debatejudge.logging_setup import setup_logging
from debatejudge.review import HELD_OUT, ROOT, ReviewDecision, _debate_lines, apply_review

FOLDER = "ai_review"
BATCH = 20
SAMPLE = 12
HASH = "blind.sha256"
REVIEWERS = "reviewers.json"  # results file name -> the model that wrote it
ACTIONS = {"accept": "accepted", "correct": "corrected", "reject": "rejected"}

log = logging.getLogger(__name__)


def _read(path: Path) -> list[dict]:
    if not path.is_file():
        raise ValueError(f"{path.name} is missing")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _write(path: Path, entries: list[dict]) -> None:
    path.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries),
                    encoding="utf-8")


def _results_of(batch: Path) -> Path:
    return batch.with_name(f"{batch.stem}.results.jsonl")


def _batches(folder: Path, kind: str) -> list[Path]:
    return sorted(p for p in folder.glob(f"{kind}_*.jsonl") if not p.stem.endswith(".results"))


def _examples(data: Path) -> dict:
    """Every debate of the splits by blind id, with its files and its split."""
    return {blind_id(example.example_id): (files, example)
            for split in ("train", *HELD_OUT) for files, example in _all(data, split)}


def _item(name: str, example) -> dict:
    return {"id": name, "motion": example.debate["motion"], "turns": example.debate["turns"]}


def prepare(data: Path) -> None:
    """Write the batch files of everything that nobody has decided or judged yet."""
    folder = data / FOLDER
    if folder.exists():
        raise ValueError(f"{folder} already exists")
    waiting = {name: example for name, (files, example) in _examples(data).items()
               if example.review_status == "pending" and not files.verdict_for(example)}
    train = [_item(name, e) | {"expected": e.expected}
             for name, e in waiting.items() if e.split == "train"]
    # Sorted by blind id, so that validation and test are mixed and the order says nothing.
    held_out = [_item(name, e) for name, e in sorted(waiting.items()) if e.split in HELD_OUT]
    folder.mkdir(parents=True)
    for kind, items in (("train", train), ("blind", held_out)):
        for start in range(0, len(items), BATCH):
            _write(folder / f"{kind}_{start // BATCH + 1:02}.jsonl", items[start:start + BATCH])
    log.info("%d train and %d held-out debates to review", len(train), len(held_out))


def _paired(batch: Path) -> list[tuple[dict, dict]]:
    """Each item of a batch with its result; every id exactly once."""
    items, results = _read(batch), _read(_results_of(batch))
    if Counter(i["id"] for i in items) != Counter(r.get("id") for r in results):
        raise ValueError(f"{_results_of(batch).name} must hold each id of {batch.name} once")
    by_id = {r["id"]: r for r in results}
    return [(item, by_id[item["id"]]) for item in items]


def _blind_verdicts(folder: Path) -> dict[str, dict]:
    verdicts = {}
    for batch in _batches(folder, "blind"):
        if not _results_of(batch).is_file():
            raise ValueError(f"the blind verdicts of {batch.name} are not written yet")
        for _, result in _paired(batch):
            if result.get("winner") not in ("A", "B") or not result.get("reason", "").strip():
                raise ValueError(f"blind {result['id']}: a winner (A or B) and a reason")
            verdicts[result["id"]] = result
    return verdicts


def _blind_hash(folder: Path) -> str:
    digest = hashlib.sha256()
    for batch in _batches(folder, "blind"):
        digest.update(_results_of(batch).read_bytes())
    return digest.hexdigest()


def reveal(data: Path) -> None:
    """Fix the blind verdicts, then write the labels to check them against."""
    folder = data / FOLDER
    if (folder / HASH).exists():
        raise ValueError("already revealed")
    _blind_verdicts(folder)
    examples = _examples(data)
    (folder / HASH).write_text(_blind_hash(folder) + "\n", encoding="utf-8")
    for batch in _batches(folder, "blind"):
        _write(batch.with_name(batch.name.replace("blind", "labels")),
               [{"id": i["id"], "expected": examples[i["id"]][1].expected} for i in _read(batch)])


def _model(folder: Path, batch: Path) -> str:
    path = folder / REVIEWERS
    models = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    name = _results_of(batch).name
    if not models.get(name):
        raise ValueError(f"no model is recorded for {name} in {REVIEWERS}")
    return models[name]


def plan_import(data: Path) -> list[tuple]:
    """Validate every result and return what an import would record. Changes nothing."""
    folder = data / FOLDER
    if not (folder / HASH).is_file():
        raise ValueError("the labels were not revealed yet")
    if (folder / HASH).read_text(encoding="utf-8").strip() != _blind_hash(folder):
        raise ValueError("a blind verdict was changed after the labels were revealed")
    verdicts, examples = _blind_verdicts(folder), _examples(data)
    judges = {item["id"]: _model(folder, batch)
              for batch in _batches(folder, "blind") for item in _read(batch)}
    planned, problems = [], []
    for batch in _batches(folder, "train") + _batches(folder, "labels"):
        pairs, checker = _paired(batch), _model(folder, batch)
        for item, result in pairs:
            name = item["id"]
            files, example = examples[name]
            try:
                action, note = result.get("action"), result.get("note", "").strip()
                if action not in ACTIONS or not note or result.get("confidence") not in (
                        "low", "high"):
                    raise ValueError("needs action, note and confidence (low or high)")
                if example.review_status != "pending":
                    raise ValueError(f"is already {example.review_status}")
                if (action == "correct") != ("expected" in result):
                    raise ValueError("a correction, and only it, carries the expected output")
                judge = judges.get(name)
                by = checker + (f"; blind verdict by {judge}" if judge else "")
                decision = ReviewDecision(ACTIONS[action], f"AI review ({by}): {note}",
                                          result.get("expected"))
                reviewed = apply_review(example, decision)
                verdict = verdicts[name] if example.split in HELD_OUT else None
                if (verdict and action != "reject"
                        and reviewed.expected["winner"] != verdict["winner"]):
                    raise ValueError("the expected winner must be the blind winner; correct or "
                                     "reject")
                planned.append((files, example, decision, verdict, result, reviewed, judge, checker))
            except ValueError as failure:
                problems.append(f"{batch.stem} {name}: {failure}")
    if problems:
        raise ValueError("; ".join(problems))
    return planned


def check(data: Path) -> str:
    """Summarize the results and write a sample for the owner to read. Imports nothing."""
    planned = plan_import(data)
    lines = []
    for split in ("train", *HELD_OUT):
        chosen = [p for p in planned if p[1].split == split]
        counts = Counter(p[4]["action"] for p in chosen)
        approved = [p[5] for p in chosen if p[5].review_status in APPROVED]
        approved += [e for _, e in _all(data, split) if e.review_status in APPROVED]
        winners = Counter(e.expected["winner"] for e in approved)
        lines.append(f"{split}: {counts['accept']} accept, {counts['correct']} correct, "
                     f"{counts['reject']} reject; approved after import {len(approved)} "
                     f"(A {winners['A']}, B {winners['B']})")

    # Doubtful reviews first, then changes, then a fixed random draw of the accepted ones.
    shuffled = sorted(planned, key=lambda p: p[4]["id"])
    random.Random(0).shuffle(shuffled)
    shuffled.sort(key=lambda p: (p[4]["confidence"] != "low", p[4]["action"] == "accept"))
    sample = []
    for _, example, _, verdict, result, reviewed, judge, checker in shuffled[:SAMPLE]:
        block = [f"## {result['id']} ({example.split}): {result['action']}, "
                 f"confidence {result['confidence']}", f"**Checked by:** {checker}",
                 *_debate_lines(example),
                 f"**Note:** {result['note']}"]
        if verdict:
            block.append(f"**Blind verdict ({judge}):** {verdict['winner']}, "
                         f"{verdict['reason']}")
        block.append(f"**Before:** {json.dumps(example.expected, ensure_ascii=False)}")
        if result["action"] == "correct":
            block.append(f"**After:** {json.dumps(reviewed.expected, ensure_ascii=False)}")
        sample.append("\n\n".join(block))
    (data / FOLDER / "sample.md").write_text(
        "# AI review: sample to check\n\n" + "\n\n".join(sample) + "\n", encoding="utf-8")
    return "\n".join(lines)


def import_results(data: Path) -> None:
    """Record the results through the review tool. Nothing is recorded if any is invalid."""
    planned = plan_import(data)
    for files, example, decision, verdict, _, _, judge, checker in planned:
        label = f"AI review by {checker}, no human review"
        if verdict:
            files.record_verdict(example, verdict["winner"], verdict["reason"],
                                 ai=f"AI review by {judge}, no human review", delegated=True)
            files.decide(example, decision, label, delegated=True)
        else:
            files.decide(example, decision, label, one_pass=True)
    log.info("imported %d AI reviews", len(planned))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m debatejudge.ai_review")
    parser.add_argument("command", choices=["prepare", "reveal", "check", "import"])
    arguments = parser.parse_args(argv)
    setup_logging()
    data = ROOT / "data"
    try:
        if arguments.command == "prepare":
            prepare(data)
        elif arguments.command == "reveal":
            reveal(data)
        elif arguments.command == "check":
            print(check(data))
        else:
            import_results(data)
    except (ValueError, OSError) as failure:
        log.error("not done: %s", failure)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
